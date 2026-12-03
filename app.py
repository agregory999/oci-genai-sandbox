# /// script
# requires-python = ">=3.11"
# dependencies = ["oci==2.193.0", "openai>=2,<3"]
# ///
"""Local CSV analyst and OCI sandbox startup benchmark. Run: uv run app.py."""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import time
import uuid
from pathlib import Path

import oci
from oci.generative_ai import GenerativeAiClient
from oci.generative_ai import models as cp
from oci.generative_ai_sandbox import GenerativeAiSandboxClient
from oci.generative_ai_sandbox import models as dp

# Comment this line out to run without a warm pool; or use --mode cold.
USE_WARM_POOL = True
USE_AI_SUMMARY = False  # Or pass --ai and set OCI_GENAI_API_KEY + model in settings.json.

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "settings.json"


def clients(settings):
    config = oci.config.from_file(profile_name=settings["profile"])
    config["region"] = settings["region"]
    kwargs = {"timeout": (10, 60)}
    if settings.get("auth", "api_key") == "security_token":
        token = Path(config["security_token_file"]).expanduser().read_text().strip()
        key = oci.signer.load_private_key_from_file(config["key_file"], config.get("pass_phrase"))
        kwargs["signer"] = oci.auth.signers.SecurityTokenSigner(token, key)
    elif settings.get("auth", "api_key") != "api_key":
        raise ValueError("auth must be api_key or security_token")
    control = GenerativeAiClient(config, **kwargs)
    sandbox = GenerativeAiSandboxClient(
        config,
        service_endpoint=f'https://inference.generativeai.{settings["region"]}.oci.oraclecloud.com',
        **kwargs,
    )
    return control, sandbox


def wait_for(getter, target, timeout=300):
    deadline = time.perf_counter() + timeout
    while True:
        item = getter().data
        if item.lifecycle_state == target:
            return item
        if item.lifecycle_state in {"FAILED", "DELETED"}:
            raise RuntimeError(f"Resource entered {item.lifecycle_state}")
        if time.perf_counter() >= deadline:
            raise TimeoutError(f"Timed out waiting for {target}; last state={item.lifecycle_state}")
        time.sleep(0.25)  # Same polling interval for both modes.


def setup_cold(settings, control):
    """Create a reusable baseline project; never change the user's existing pool."""
    if settings.get("cold_project_id"):
        print("Cold project is already configured:", settings["cold_project_id"])
        return
    source = control.get_generative_ai_project(settings["warm_project_id"]).data
    name = "sandbox-demo-cold-baseline"
    matches = oci.pagination.list_call_get_all_results(
        control.list_generative_ai_projects, source.compartment_id, display_name=name,
    ).data
    items = matches.items if not isinstance(matches, list) else matches
    active = [p for p in items if p.lifecycle_state == "ACTIVE"]
    if len(active) > 1:
        raise RuntimeError("Multiple baseline projects found; set cold_project_id explicitly.")
    if active:
        project = active[0]
        print("Reusing baseline project:", project.id)
    else:
        config = cp.SandboxConfig(
            is_enabled=True,
            sandbox_outbound_networking_config=source.sandbox_config.sandbox_outbound_networking_config,
        )
        project = control.create_generative_ai_project(cp.CreateGenerativeAiProjectDetails(
            compartment_id=source.compartment_id,
            display_name=name,
            description="Local sandbox timing demo: no warm capacity. Safe to delete after testing.",
            sandbox_config=config,
        )).data
        # Persist immediately so an interrupted wait doesn't lose the resource ID.
        settings["cold_project_id"] = project.id
        SETTINGS.write_text(json.dumps(settings, indent=2) + "\n")
        print("Created baseline project:", project.id, flush=True)
        wait_for(lambda: control.get_generative_ai_project(project.id), "ACTIVE")
    settings["cold_project_id"] = project.id
    SETTINGS.write_text(json.dumps(settings, indent=2) + "\n")
    print("Cold baseline configured. Project provisioning is excluded from benchmark timings.")


def validate_mode(settings, control, mode):
    project_id = settings["warm_project_id"] if mode == "warm" else settings.get("cold_project_id")
    if not project_id:
        raise ValueError("Run: uv run app.py --setup-cold")
    project = control.get_generative_ai_project(project_id).data
    if project.lifecycle_state != "ACTIVE" or not project.sandbox_config.is_enabled:
        raise ValueError("Selected project must be ACTIVE with sandboxes enabled.")
    pools = oci.pagination.list_call_get_all_results(control.list_sandbox_warm_pools, project_id).data
    items = pools.items if not isinstance(pools, list) else pools
    if mode == "warm":
        pool = next((p for p in items if p.name == settings["warm_pool"]), None)
        if pool is None or pool.lifecycle_state != "ACTIVE":
            raise ValueError("Configured warm pool must exist and be ACTIVE.")
        if pool.type != "MANAGED" or pool.shape != "SMALL":
            raise ValueError("This comparison requires a MANAGED SMALL pool matching the cold runtime.")
        if pool.desired_capacity < 1:
            raise ValueError("Warm pool target is zero; increase it before benchmarking.")
        print(f"Pool target: {pool.desired_capacity}; ACTIVE does not guarantee a ready member.")
    else:
        config = project.sandbox_config.warm_pool_config
        if config and any(getattr(config, f"{size}_count", 0) or 0 for size in ("small", "medium", "large")):
            raise ValueError("Cold project has nonzero default warm capacity.")
        if any((p.desired_capacity or 0) > 0 for p in items):
            raise ValueError("Cold project has a pool with warm capacity; use a project with none.")
    return project_id


def ai_summary(settings, report):
    from openai import OpenAI
    if not os.environ.get("OCI_GENAI_API_KEY") or not settings.get("model"):
        raise ValueError("For --ai, export OCI_GENAI_API_KEY and set model in settings.json.")
    with OpenAI(
        api_key=os.environ["OCI_GENAI_API_KEY"],
        project=settings["warm_project_id"],
        base_url=f'https://inference.generativeai.{settings["region"]}.oci.oraclecloud.com/openai/v1',
        timeout=90, max_retries=0,
    ) as model:
        return model.responses.create(
            model=settings["model"], store=False,
            instructions="Explain this computed sales report in three concise bullets. Distinguish percentage growth from absolute change. Use only supplied values.",
            input=json.dumps(report),
        ).output_text


def run_once(settings, control, client, mode, use_ai):
    project_id = validate_mode(settings, control, mode)
    timings = {}
    sbx_id = None
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    folder = ROOT / "results" / f"{run_id}-{mode}"
    folder.mkdir(parents=True)
    metadata = {"run": run_id, "mode": mode, "project_id": project_id, "timings": timings}
    start = time.perf_counter()
    try:
        options = {"display_name": f"sales-demo-{mode}", "expires_in_minutes": 10,
                   "runtime": "python-3.11", "shape": "SMALL"}
        if mode == "warm":
            options["warmpool_name"] = settings["warm_pool"]
        print(f"Creating {mode} sandbox...", flush=True)
        created = client.create_sandbox(project_id, dp.CreateSandboxDetails(**options),
                                        retry_strategy=oci.retry.NoneRetryStrategy()).data
        sbx_id = created.id
        metadata["sandbox_id"] = sbx_id
        (folder / "run.json").write_text(json.dumps(metadata, indent=2))
        timings["create_api_s"] = time.perf_counter() - start
        ready = wait_for(lambda: client.get_sandbox(sbx_id), "RUNNING")
        timings["ready_s"] = time.perf_counter() - start
        metadata["warmpool_name"] = ready.warmpool_name
        print(f"RUNNING in {timings['ready_s']:.3f}s; pool={ready.warmpool_name or 'none'}", flush=True)
        if mode == "warm" and ready.warmpool_name != settings["warm_pool"]:
            raise RuntimeError("Unexpected warm pool binding.")
        if mode == "cold" and ready.warmpool_name:
            raise RuntimeError("Cold run selected a pool; discard this timing and inspect baseline project.")
        began = time.perf_counter()
        for name in ("sales.csv", "analyze_sales.py"):
            with (ROOT / name).open("rb") as stream:
                client.write_sandbox_file(sbx_id, f"/workspace/{name}", stream)
        timings["upload_s"] = time.perf_counter() - began
        began = time.perf_counter()
        result = client.run_sandbox_command_and_wait(sbx_id, dp.RunSandboxCommandDetails(
            command="python3 /workspace/analyze_sales.py", timeout="PT1M",
        )).data
        timings["analysis_s"] = time.perf_counter() - began
        if result.output.exit_code != 0:
            raise RuntimeError(result.output.stderr)
        report = json.loads(result.output.stdout)
        # Independently verify the returned file matches execution output.
        downloaded = client.read_sandbox_file(sbx_id, "/workspace/report.json").data.content
        if json.loads(downloaded) != report:
            raise RuntimeError("Downloaded report differs from command output.")
        (folder / "report.json").write_bytes(downloaded)
        timings["sandbox_workflow_s"] = time.perf_counter() - start
        print(json.dumps(report, indent=2))
        if use_ai:
            began = time.perf_counter()
            summary = ai_summary(settings, report)
            timings["ai_summary_s"] = time.perf_counter() - began
            (folder / "summary.txt").write_text(summary + "\n")
            print("\nAI summary:\n" + summary)
        timings["total_before_cleanup_s"] = time.perf_counter() - start
        metadata["status"] = "passed"
    except BaseException as error:
        metadata["status"] = "failed"
        metadata["error_type"] = type(error).__name__
        raise
    finally:
        if sbx_id:
            try:
                print("Stopping and deleting test sandbox...", flush=True)
                current = client.get_sandbox(sbx_id).data
                if current.lifecycle_state not in {"STOPPED", "FAILED", "DELETED"}:
                    client.stop_sandbox(sbx_id, dp.StopSandboxDetails(is_force=False))
                    wait_for(lambda: client.get_sandbox(sbx_id), "STOPPED", timeout=120)
                if current.lifecycle_state != "DELETED":
                    client.delete_sandbox(sbx_id)
                metadata["cleanup"] = "delete_requested"
            except Exception as cleanup_error:  # noqa: BLE001 - preserve the original failure during best-effort cleanup
                metadata["cleanup"] = "failed"
                print(f"Cleanup failed for {sbx_id}: {type(cleanup_error).__name__}. Inspect it in OCI; expiration is 10 minutes.")
        (folder / "run.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print("\nTiming (seconds; cleanup excluded)")
    for label, elapsed in timings.items():
        print(f"  {label:26} {elapsed:8.3f}")
    print("Saved:", folder)
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["warm", "cold", "both"])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--pause", type=float, default=15, help="Seconds between runs to allow pool replenishment; not a readiness guarantee")
    parser.add_argument("--setup-cold", action="store_true")
    parser.add_argument("--ai", action="store_true")
    args = parser.parse_args()
    if args.repeat < 1 or args.pause < 0:
        parser.error("repeat must be positive and pause must be nonnegative")
    if not SETTINGS.exists():
        parser.error("Copy settings.example.json to settings.json and set your project/profile.")
    settings = json.loads(SETTINGS.read_text())
    control, client = clients(settings)
    if args.setup_cold:
        setup_cold(settings, control)
        return
    use_ai = args.ai or USE_AI_SUMMARY
    if use_ai and (not os.environ.get("OCI_GENAI_API_KEY") or not settings.get("model")):
        parser.error("For AI, set model in settings.json and export OCI_GENAI_API_KEY.")
    mode = args.mode or ("warm" if globals().get("USE_WARM_POOL", False) else "cold")
    modes = ["warm", "cold"] if mode == "both" else [mode]
    for selected in modes:
        validate_mode(settings, control, selected)  # Fail before starting either mode.
    results = []
    for index in range(args.repeat):
        # Alternate order to reduce systematic first-run bias.
        order = modes if index % 2 == 0 else list(reversed(modes))
        for selected in order:
            if results:
                print(f"\nWaiting {args.pause:g}s between runs...", flush=True)
                time.sleep(args.pause)
            results.append(run_once(settings, control, client, selected, use_ai))
    print("\nStartup comparison (create request through observed RUNNING)")
    for selected in modes:
        times = [r["timings"]["ready_s"] for r in results if r["mode"] == selected]
        print(f"  {selected}: n={len(times)}, median={statistics.median(times):.3f}s, min={min(times):.3f}s, max={max(times):.3f}s")
    path = ROOT / "results" / "timings.csv"
    rows = [{"run": r["run"], "mode": r["mode"], **r["timings"]} for r in results]
    fields = ["run", "mode", "create_api_s", "ready_s", "upload_s", "analysis_s", "sandbox_workflow_s", "ai_summary_s", "total_before_cleanup_s"]
    with path.open("a", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        if stream.tell() == 0:
            writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
