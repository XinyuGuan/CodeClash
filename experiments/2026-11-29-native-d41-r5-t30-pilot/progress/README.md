# Native pilot progress

Observed: **2026-11-29 13:50:35 PST**. This is a saved observation, not a live dashboard.

Both native CLI services started at **2026-11-29 13:35:14 PST** on the 16-core server. Each runs four agents for five development rounds. Both have completed round 1 and entered round 2.

| Run | Service | Completed development rounds | Current development round | Calls recorded | Native recorded cost ($) |
|---|---|---:|---:|---:|---:|
| d41-s5-r05-t30-rep01 | active | 1 / 5 | 2 | 183 | 0.137370 |
| d41-s5-r05-t30-rep02 | active | 1 / 5 | 2 | 165 | 0.125661 |

## First-round execution

All eight agents made real DeepSeek V4.1 Flash calls through DeepInfra and produced changed trader code. All eight submissions were accepted. Each program executed **32,000 decisions**, with **zero errors, zero timeouts and nonzero fills**.

| Run | alpha | beta | gamma | delta |
|---|---:|---:|---:|---:|
| d41-s5-r05-t30-rep01 | +8.38 | +10.80 | +148.58 | -10.84 |
| d41-s5-r05-t30-rep02 | -3.73 | +54.05 | -1.23 | +27.05 |

Scores above are mean daily profit in dollars over the 32 training days of round 1; they are development scores.

Round 2 uses the original developer containers. Every agent has its own round-1 conversation and feedback available. Native Git tags have been exported for 16 snapshots: eight initial programs and eight round-1 programs. The five-round trials are still running.

Round 0 made no model calls. All eight starter programs executed 32,000 decisions with zero errors/timeouts; zero initial profit was expected because the starter returns no actions.

Native internet-off events were recorded for all developer containers. No API-key environment variables or Docker socket were present. At this observation, the data disk had 290.82 GiB free and the system disk had 24.76 GiB free.

[Machine-readable progress](latest.json) · [Deployment versions](../analysis/deployment.json) · [Startup checks](../analysis/startup-audit.json) · [Round-one evidence](../analysis/round-one-audit.json) · [Code snapshots](../analysis/code-snapshots.json)

Refresh from the local checkout (read-only):

```bash
ssh do-cloud python3 - < experiments/2026-11-29-native-d41-r5-t30-pilot/scripts/status.py
```

Export existing native Git tags to immutable code archives on the server:

```bash
ssh do-cloud python3 - < experiments/2026-11-29-native-d41-r5-t30-pilot/scripts/export_tags.py
```

These operator scripts read native records; they do not schedule development, resume a run or change feedback. Full raw logs and code archives remain under `/data/marketclash-native/2026-11-29-d41-r5-t30/`. The other 198 grid runs have not been launched.
