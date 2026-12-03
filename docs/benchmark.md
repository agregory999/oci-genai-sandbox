# Benchmark measurements

[Back to README](../README.md)

| Field | Measurement |
| --- | --- |
| `create_api_s` | SDK create request until initial response |
| `ready_s` | Create request through first observed RUNNING state |
| `upload_s` | Upload CSV and analysis program |
| `analysis_s` | Command request through completed output |
| `sandbox_workflow_s` | Create, wait, upload, execute, download and verify |
| `ai_summary_s` | Optional model response, measured separately |
| `total_before_cleanup_s` | Workflow including optional AI, excluding cleanup |

Client authentication, validation, initial project provisioning, uv dependency setup and cleanup are outside the reported workflow timer. Network/API latency and client polling are included; these are application-observed timings, not service-internal measurements. `ready_s` includes `create_api_s`; do not add them together.

Results are saved per run under `results/`, with a cumulative `results/timings.csv`. `--mode both --repeat 3` alternates which mode runs first and reports medians. `--pause 15` is the default gap between runs; increase it if the warm pool needs more time to replenish. An ACTIVE pool and positive idle target do not establish runtime readiness, and a pool binding does not prove a prewarmed instance was used. Treat these as warm-pool-selected versus no-pool observations, not guaranteed warm-hit traces. Repeat measurements and inspect the pool in OCI before comparing.

Each run creates a sandbox and incurs applicable OCI charges. Sandboxes expire after ten minutes as a fallback if cleanup is interrupted. If creation fails after the service accepts it but before the client receives the ID, inspect the selected project's sandbox list for an orphan named `sales-demo-warm` or `sales-demo-cold`.
