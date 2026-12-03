# Provision and delete OCI resources

[Back to README](../README.md)

These commands use OCI CLI 3.97.1 through `uvx` and Ashburn (`us-ashburn-1`, IAD). Use your own profile and compartment OCID. Prerequisites: `uv`, `jq`, `python3`, and working credentials in `~/.oci/config`. Run from the repository root in bash or zsh. Copy `settings.example.json` to `settings.json` if it does not exist. Run the sections in order, and stop if a command fails. Commands create billable OCI resources; the named warm pool retains capacity until deleted.

```bash
DEMO_COMPARTMENT='YOUR_COMPARTMENT_OCID'
DEMO_REGION='us-ashburn-1'
DEMO_PROFILE='DEFAULT'
DEMO_ENDPOINT="https://inference.generativeai.${DEMO_REGION}.oci.oraclecloud.com"

oci_demo() {
  uvx --from 'oci-cli==3.97.1' oci \
    --profile "$DEMO_PROFILE" --auth api_key --region "$DEMO_REGION" "$@"
}

# Control-plane creation is asynchronous. Fail on terminal errors or timeout.
wait_project_active() {
  local project_id="$1" state attempt
  for attempt in {1..120}; do
    state=$(oci_demo generative-ai generative-ai-project get \
      --generative-ai-project-id "$project_id" \
      --query 'data."lifecycle-state"' --raw-output) || return 1
    case "$state" in
      ACTIVE) return 0 ;;
      FAILED|DELETED|DELETING) echo "Project entered $state" >&2; return 1 ;;
    esac
    sleep 5
  done
  echo 'Timed out waiting for ACTIVE' >&2
  return 1
}
```

### Create both projects and the warm pool

Provision the projects and warm pool once. Do not create a customer sandbox during setup: it expires, so create it only when there is work to run. The warm pool maintains reusable capacity for later sandbox creation.

Both projects enable sandboxes and managed outbound networking with `ALLOW_ALL`, matching the original manual setup. Omitting `warmPoolConfig` gives both projects zero default warm counts; only the warm project gets the explicit named pool. Do not send `warmPoolConfig` in the create payload: the tested API rejects it even though CLI 3.97.1 includes it in its generated schema. Do not rerun creation blindly after an interruption: the files under `results/cli-provision/` retain the created IDs for recovery.

```bash
mkdir -p results/cli-provision
cat > results/cli-provision/sandbox-config.json <<'JSON'
{
  "isEnabled": true,
  "sandboxOutboundNetworkingConfig": {
    "networkMode": "MANAGED",
    "networkPolicy": {"mode": "ALLOW_ALL"}
  }
}
JSON

oci_demo generative-ai generative-ai-project create \
  --compartment-id "$DEMO_COMPARTMENT" --display-name sandbox-warm \
  --description 'Sandbox with Warm Pool' \
  --sandbox-config file://results/cli-provision/sandbox-config.json \
  > results/cli-provision/warm-project.json
WARM_PROJECT_ID=$(jq -er '.data.id' results/cli-provision/warm-project.json)
wait_project_active "$WARM_PROJECT_ID"

oci_demo generative-ai generative-ai-project create \
  --compartment-id "$DEMO_COMPARTMENT" --display-name sandbox-cold \
  --description 'No Warm Pool' \
  --sandbox-config file://results/cli-provision/sandbox-config.json \
  > results/cli-provision/cold-project.json
COLD_PROJECT_ID=$(jq -er '.data.id' results/cli-provision/cold-project.json)
wait_project_active "$COLD_PROJECT_ID"

oci_demo generative-ai sandbox-warm-pool create \
  --project-id "$WARM_PROJECT_ID" --name warm-pool-1 \
  --type MANAGED --shape SMALL --desired-capacity 1 \
  --wait-for-state SUCCEEDED --wait-interval-seconds 5 \
  > results/cli-provision/warm-pool.json
oci_demo generative-ai sandbox-warm-pool get \
  --project-id "$WARM_PROJECT_ID" --name warm-pool-1
```

Check that both project waits succeeded and the pool reports `ACTIVE` before continuing. Work-request `SUCCEEDED` and pool `ACTIVE` describe provisioning, and do not guarantee that an idle runtime is ready.

### Update settings.json and test

This preserves existing fields such as `model`, and backs up the prior settings. If starting from scratch, first run `cp settings.example.json settings.json`.

```bash
cp settings.json results/cli-provision/settings.before.json
python3 - "$WARM_PROJECT_ID" "$COLD_PROJECT_ID" "$DEMO_PROFILE" "$DEMO_REGION" <<'PYSETTINGS'
import json
import sys
from pathlib import Path
path = Path('settings.json')
settings = json.loads(path.read_text())
settings.update(warm_project_id=sys.argv[1], cold_project_id=sys.argv[2],
                profile=sys.argv[3], region=sys.argv[4], auth='api_key',
                warm_pool='warm-pool-1')
path.write_text(json.dumps(settings, indent=2) + '\n')
PYSETTINGS
uv run app.py --mode both --repeat 3
```

The test creates its own short-lived sandboxes, verifies the analysis and pool binding, and stops/deletes those sandboxes. You do not need to create a persistent customer sandbox before running it.

### On demand only: create individual sandboxes via CLI

Skip this section when running `app.py`, which owns sandbox creation and cleanup. For a separate CLI task, create a sandbox when that task begins and delete it when finished. Sandbox operations use the inference endpoint explicitly. The following creates ten-minute Python 3.11 / SMALL sandboxes in the configured projects. Use `app.py` for comparable startup timings.

```bash
mkdir -p results/cli-provision
WARM_PROJECT_ID=$(jq -er '.warm_project_id' settings.json)
COLD_PROJECT_ID=$(jq -er '.cold_project_id' settings.json)

oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox create \
  --project-id "$WARM_PROJECT_ID" --display-name cli-demo-warm \
  --runtime python-3.11 --shape SMALL --expires-in-minutes 10 \
  --warmpool-name warm-pool-1 \
  > results/cli-provision/warm-sandbox.json
WARM_SANDBOX_ID=$(jq -er '.data.id' results/cli-provision/warm-sandbox.json)

oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox create \
  --project-id "$COLD_PROJECT_ID" --display-name cli-demo-cold \
  --runtime python-3.11 --shape SMALL --expires-in-minutes 10 \
  > results/cli-provision/cold-sandbox.json
COLD_SANDBOX_ID=$(jq -er '.data.id' results/cli-provision/cold-sandbox.json)

oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox get \
  --sandbox-id "$WARM_SANDBOX_ID"
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox get \
  --sandbox-id "$COLD_SANDBOX_ID"
```

Poll `get` until `lifecycle-state` is `RUNNING` (or use `create --wait-for-state RUNNING`, whose wait output should not be used to recover the original create response). Warm should report `warmpool-name: warm-pool-1`; cold should report no pool.

### Delete a sandbox after its task

List sandboxes in either project, then stop and delete the sandbox you no longer need. If it has already expired and GET returns 404, no deletion is needed. Skip `stop` for a sandbox already in `STOPPED` or `FAILED` state.

```bash
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox list \
  --project-id "$WARM_PROJECT_ID" --all
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox list \
  --project-id "$COLD_PROJECT_ID" --all

SANDBOX_ID='YOUR_SANDBOX_ID'
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox stop \
  --sandbox-id "$SANDBOX_ID" --is-force false \
  --wait-for-state STOPPED --wait-interval-seconds 2
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox delete \
  --sandbox-id "$SANDBOX_ID" --force
```

### Delete the warm pool and both projects

Run the initial shell setup first. These commands use the project IDs in `settings.json`. Save any sandbox files you need, then remove customer sandboxes using the commands above. The function below checks that both projects have no live customer sandboxes before deleting their pool and projects. This permanently deletes the configured projects.

```bash
delete_demo_projects() {
  local warm_id cold_id project_id sandboxes
  warm_id=$(jq -er '.warm_project_id' settings.json) || return 1
  cold_id=$(jq -er '.cold_project_id' settings.json) || return 1
  for project_id in "$warm_id" "$cold_id"; do
    oci_demo generative-ai generative-ai-project get \
      --generative-ai-project-id "$project_id" || return 1
    sandboxes=$(oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox list \
      --project-id "$project_id" --all) || return 1
    if ! printf '%s\n' "$sandboxes" | jq -e \
      '[.data.items[] | select(."lifecycle-state" != "DELETED")] | length == 0'; then
      echo 'Delete remaining customer sandboxes first.' >&2
      return 1
    fi
  done
  oci_demo generative-ai sandbox-warm-pool delete \
    --project-id "$warm_id" --name warm-pool-1 --force \
    --wait-for-state SUCCEEDED --wait-interval-seconds 5 || return 1
  for project_id in "$warm_id" "$cold_id"; do
    oci_demo generative-ai generative-ai-project delete \
      --generative-ai-project-id "$project_id" --force \
      --wait-for-state SUCCEEDED --wait-interval-seconds 5 || return 1
  done
}
delete_demo_projects
```

If the pool is already deleted, omit its delete command. Cold has no named pool to delete. A deleted project may return `DELETED` or 404. To replace the setup, delete the old resources first, then follow creation and settings update above. The old settings IDs remain invalid until updated.

The installed CLI help and generated JSON schemas are the reference for sandbox options in this pinned version:

```bash
oci_demo generative-ai generative-ai-project create --generate-param-json-input sandbox-config
oci_demo generative-ai sandbox-warm-pool create --help
oci_demo --endpoint "$DEMO_ENDPOINT" generative-ai-sandbox sandbox create --help
```
