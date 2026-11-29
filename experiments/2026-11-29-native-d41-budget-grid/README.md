# Native D41 budget grid — 2026-11-29

The authorized grid contains **200 trajectories**: R = 5, 10, 15, 20, 25;
T = 20, 25, 30, 35, 40; eight independent repetitions per setting.
Two completed native R5/T30 pilots count toward this grid. The retired custom-runner data is excluded.

At 2026-11-29 23:16:42 UTC (15:16:42 PST), 12 further trajectories started concurrently on
168.144.61.52. Their exact IDs are recorded in `first-batch.json`.
These are full R5 trajectories from the grid, not extra pilots. Status: 2 completed, 12 running,
186 prepared and not yet launched. Automatic replacement of completed jobs is not enabled.

## Dispatch order — user update, 2026-11-29

Finish the twelve already running trajectories with their existing settings. Do not
start additional trajectories automatically when slots open. The user will choose the
subsequent order. Their preferred next setting is **R25 / T40, eight repetitions**:
`d41-s5-r25-t40-rep01` through `d41-s5-r25-t40-rep08`. These eight are recorded as the
next preference; none has been launched or scheduled. Other pending settings retain
no automatic launch order. Training configurations and current services are unchanged.

## Frozen training settings

- Four persistent native CodeClash developer containers: alpha, beta, gamma, delta.
- `deepseek/deepseek-v4.1-flash`, OpenRouter, only `deepinfra/fp8`, no fallback, low reasoning.
- Native prompts and validation; $1 per player per round, T is the maximum interaction count.
- `multi-s5-v2`, 32 fresh days per round, 1000 steps per day, fundamental settlement.
- `information_mode: market`, `transparent: false`, editing internet disabled.
- Initial round 0 followed by R development rounds; retained native Git history and round tags.
- No changes to the market engine, agent loop, prompts, model output settings or native retry policy.

Each new config was parsed and compared with the validated pilot. The only changed fields
are tournament rounds, each player's step_limit, and the run's seed. Config hashes are in
`manifest.json`. The deployed source remains the validated pilot source at commit `1b98c2c`;
later local commits only add experiment/operator records.

## Commands and storage

Server base: `/data/marketclash-native/2026-11-29-d41-budget-grid`.
The launch script is an operator wrapper around independent `codeclash run` processes;
it does not implement training, round transitions, workspace restore, or model calls.

```sh
python3 /data/marketclash-native/2026-11-29-d41-budget-grid/scripts/launch_batch.py --count 12
python3 /data/marketclash-native/2026-11-29-d41-budget-grid/scripts/status.py
```

`--count` requests additional jobs; the launcher checks active native grid services and
never deliberately exceeds twelve concurrent trajectories on this server.
Per-run systemd services use `Restart=no` and do not start at boot. Launch records prevent
accidentally relaunching an existing output directory. There is no automatic resume or retry
of failed trajectories.

The new API key is stored only at `/opt/marketclash-native/credentials.env` (root, mode 0600)
and is passed to host CLI processes. It is absent from these files and developer containers.

Before launch: the primary had 16 vCPU, about 61 GiB available memory, 289 GiB free on `/data`,
and 23 GiB free on `/`. Docker's containerd storage is on `/`, not `/data`. The two R5 pilots
used about 5.4 GiB of raw run records plus 1.5 GiB of exported snapshots. This first batch fits
current capacity; continuous dispatch of the entire grid needs completed-run compression and
container storage management. Nothing is automatically deleted by these launch/status scripts.

The previous pilots took 55m33s and 59m30s at two-way concurrency. They do not establish the
runtime at twelve-way concurrency; actual batch throughput will be recorded here.

## Verified startup

At 2026-11-29T23:20:52.299854+00:00, all 12 services were active; all 48 developer agents had
received model responses (316 calls recorded). All twelve initial round-0
evaluations had completed 32 days with zero trading errors and zero timeouts.
No MarketClash service error logs or host orchestration errors were observed.
