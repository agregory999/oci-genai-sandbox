# Live verification

Verified December 3, 2026 in Ashburn (`us-ashburn-1`) after deleting the manually created projects and recreating both projects and the named warm pool with OCI CLI 3.97.1 through `uvx`.

```bash
uv run app.py --mode both --repeat 3
```

All six runs used Python 3.11 / SMALL with the same synthetic CSV and analysis program.

| Measurement | Warm pool selected | Cold, no pool |
| --- | ---: | ---: |
| Successful runs | 3 / 3 | 3 / 3 |
| Median startup | 0.875 s | 6.178 s |
| Startup range | 0.748–1.363 s | 6.022–6.790 s |

All six reports matched the local expected analysis. Each warm sandbox reported `warm-pool-1`; each cold sandbox reported no pool. Every test sandbox was confirmed deleted afterward. Both replacement projects remained ACTIVE with no customer sandboxes; the old projects were confirmed DELETED.

The warm configuration was a MANAGED SMALL pool with desired capacity 1. Both projects had zero default warm counts, and cold had no named pool. The API accepted project creation with `warmPoolConfig` omitted; explicitly sending that field produced HTTP 400 despite its presence in the CLI-generated schema. The [CLI guide](docs/cli-setup.md) uses the accepted payload.

These are client-observed timings from three runs per mode, not service guarantees. Pool binding does not prove an idle prewarmed instance was adopted. See [measurement details](docs/benchmark.md) for exclusions and interpretation.

Optional model narration was not invoked in this verification. Raw run artifacts and provisioning records remain under the locally ignored `results/` directory.
