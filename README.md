# OCI sandbox startup demo

Compare a warm-pool sandbox with a cold sandbox by running the same Python sales analysis in each. The app uploads a synthetic CSV, executes the analysis, downloads and verifies the report, then stops and deletes the sandbox.

Provision the projects and warm pool once. Create sandboxes when there is work to run; they expire and are not part of permanent setup.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and an OCI profile in `~/.oci/config` with permission to read project/pool configuration and create, use, stop, and delete sandboxes. `uv run` installs the script's declared dependencies automatically; no virtual environment setup is needed.

1. Copy the example settings:

   ```bash
   cp settings.example.json settings.json
   ```

2. Set `profile`, `region`, `warm_project_id`, `cold_project_id`, and `warm_pool` in `settings.json`. Leave `model` empty unless using the optional AI explanation.

   Need projects? Follow [Create projects and a warm pool with uvx](docs/cli-setup.md). The guide also updates `settings.json` and includes deletion commands.

3. Run the comparison:

   ```bash
   uv run app.py --mode both --repeat 3
   ```

For individual runs:

```bash
uv run app.py --mode warm
uv run app.py --mode cold
```

With no `--mode`, `USE_WARM_POOL` near the top of `app.py` selects the mode. `--help` lists all options.

## Resource setup

| Resource | Warm | Cold |
| --- | --- | --- |
| Project | Sandboxes enabled | Sandboxes enabled |
| Named pool | MANAGED, SMALL, capacity at least 1 | None |
| Default warm capacity | Zero in the documented setup | Zero required |
| Sandbox per task | Python 3.11 / SMALL, named pool requested | Python 3.11 / SMALL, no pool |

Cold needs a separate project: omitting the pool name alone does not prevent OCI from matching an eligible warm pool. The app validates both configurations and checks each sandbox's reported pool binding.

If you already have a warm project, this alternative creates or reuses a cold project named `sandbox-demo-cold-baseline` in the same compartment and saves its ID:

```bash
uv run app.py --setup-cold
```

Project creation requires additional permission. The cold project and warm pool remain after tests; [delete them explicitly](docs/cli-setup.md#delete-the-warm-pool-and-both-projects) when finished. Warm capacity and sandbox use incur applicable OCI charges.

## Results

Each run saves its report, resource IDs, timings, and cleanup status in `results/<run>/`. The cumulative timing log is `results/timings.csv`.

- `ready_s`: create request through first observed RUNNING state.
- `sandbox_workflow_s`: create, wait, upload, execute, download, and verify.
- Authentication, configuration validation, project provisioning, and cleanup are excluded from these measurements.

The comparison alternates run order and reports median startup times. `--pause 15` is the default gap between runs. A pool binding confirms pool selection, but does not prove a prewarmed instance was used.

See [measurement details](docs/benchmark.md) and [verified live results](VERIFICATION.md).

## Optional AI explanation

The analysis is fixed Python code; AI can optionally explain the computed report. Set `model` to a Responses-compatible model available in your region and supply its API key through your environment:

```bash
# zsh: prompt without echoing the key
read -s 'OCI_GENAI_API_KEY?GenAI API key: '
export OCI_GENAI_API_KEY
uv run app.py --mode warm --ai
```

The model receives only the computed report. Both modes invoke it using `warm_project_id`; its response time is recorded separately from sandbox execution. Without `--ai`, the app makes no model calls. This step requires a model and key with invocation permission and was not part of the latest verification.

## Authentication and cleanup

`auth` defaults to `api_key`. For an OCI session profile, set it to `security_token` and refresh expired sessions through your normal OCI authentication workflow. Credentials are never copied into the sandbox.

Each test sandbox has a ten-minute expiration and is stopped/deleted in a `finally` block. If cleanup fails, the app prints its ID; check `results/<run>/run.json` and use the [sandbox deletion commands](docs/cli-setup.md#delete-a-sandbox-after-its-task). If creation fails before an ID is returned, inspect the project's sandbox list for `sales-demo-warm` or `sales-demo-cold`.

`settings.json`, `.env`, and generated results are ignored by Git. Commit only the example settings with placeholders.

## References

- [OCI sandbox creation and pool matching](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/generative-ai-sandbox/sandbox/create.html)
- [OCI sandbox Python SDK example](https://docs.oracle.com/en-us/iaas/Content/generative-ai/create-sandbox.htm)
- [OCI sandbox files](https://docs.oracle.com/en-us/iaas/Content/generative-ai/sandbox-files.htm)
- [OCI Responses API setup](https://docs.oracle.com/en-us/iaas/Content/generative-ai/get-started-agents.htm)
