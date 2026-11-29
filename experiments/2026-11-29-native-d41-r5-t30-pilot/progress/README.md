# Native pilot progress

**Both authorized trials completed successfully.** Observed: **2026-11-29 14:36:22 PST**.

Both services started at **2026-11-29 13:35:14 PST** on the 16-core server. Each completed four agents × five development rounds and all six 32-day evaluations, including the initial round 0.

| Run | Completed development rounds | Finished | Elapsed wall time | API calls | Provider-recorded cost ($) |
|---|---:|---|---|---:|---:|
| d41-s5-r05-t30-rep01 | 5 / 5 | 14:30:47 PST | 55m 33s | 599 | 0.479242 |
| d41-s5-r05-t30-rep02 | 5 / 5 | 14:34:43 PST | 59m 30s | 598 | 0.481327 |

Total: **1197 model calls, $0.960569** in API-returned usage records. Both services deactivated successfully; neither trial was resumed or restarted.

## Final execution checks

- All **40 developed programs** passed native submission validation. Each executed 32,000 decisions; **1,280,000 decisions, zero execution errors and zero timeouts** in total. The eight initial programs also completed without errors/timeouts.
- All **40 development conversations** have terminal statuses (`Submitted` or the configured `LimitsExceeded`). Of these, **38 used all 30 calls**; the other two used 29 and 28. Every assistant response has usage and provider cost, with DeepInfra as the only recorded provider.
- All **48 native Git code snapshots** are exported: eight initial programs plus 40 developed programs. The snapshot index records player, round, Git commit, archive hash and trader hash.
- All **12 round log archives** were opened successfully; each contains 32 day-result files. There were no host ERROR/CRITICAL log entries, development-test service-error files or OOM-killed developer containers in the final audit.
- mini-SWE-agent normally stops its containers on exit. The export helper can read their retained Git objects with `docker cp`; it does not restart agent processes. This is an operator-only export change, not a training change.

The current pilot's files were preserved during cleanup of the retired custom-runner batches. The remaining 198 grid runs have **not** been launched.

## Development scores

Mean daily profit in dollars over the 32 training days of each round:

| Run | Round | alpha | beta | gamma | delta |
|---|---:|---:|---:|---:|---:|
| d41-s5-r05-t30-rep01 | 1 | +8.38 | +10.80 | +148.58 | -10.84 |
| d41-s5-r05-t30-rep01 | 2 | +76.82 | +17.66 | +16.07 | +228.08 |
| d41-s5-r05-t30-rep01 | 3 | +60.52 | +11.13 | +88.96 | +229.13 |
| d41-s5-r05-t30-rep01 | 4 | +226.48 | +76.38 | +80.64 | +471.39 |
| d41-s5-r05-t30-rep01 | 5 | +269.87 | +49.15 | +18.63 | +373.04 |
| d41-s5-r05-t30-rep02 | 1 | -3.73 | +54.05 | -1.23 | +27.05 |
| d41-s5-r05-t30-rep02 | 2 | +14.44 | +39.82 | +24.72 | +39.00 |
| d41-s5-r05-t30-rep02 | 3 | +13.86 | +34.99 | -11.45 | +25.14 |
| d41-s5-r05-t30-rep02 | 4 | +15.23 | +12.18 | +17.92 | +14.67 |
| d41-s5-r05-t30-rep02 | 5 | +11.18 | +17.76 | +56.56 | +41.33 |

Each round uses new days and contemporaneous opponents. These are the completed pilot's development scores; cross-market frozen-code evaluation has not run.

## Records

[Final results](../results/summary.json) · [Machine-readable status](latest.json) · [Final execution health](../analysis/progress-health.json) · [Completion times and archive checks](../analysis/completion-audit.json) · [All code snapshots](../analysis/code-snapshots.json) · [Deployment versions](../analysis/deployment.json) · [Startup checks](../analysis/startup-audit.json) · [First-round evidence](../analysis/round-one-audit.json)

Full raw logs, retained developer containers and code archives are on the server under `/data/marketclash-native/2026-11-29-d41-r5-t30/`.

Read native status:

```bash
ssh do-cloud python3 - < experiments/2026-11-29-native-d41-r5-t30-pilot/scripts/status.py
```

Export committed Git tags, including from normally stopped containers:

```bash
ssh do-cloud python3 - < experiments/2026-11-29-native-d41-r5-t30-pilot/scripts/export_tags.py
```

These operator scripts do not schedule development, resume a run or change feedback.
