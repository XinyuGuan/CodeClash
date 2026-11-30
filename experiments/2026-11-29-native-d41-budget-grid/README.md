# Native D41 budget grid — 2026-11-29

The authorized grid contains **200 trajectories**: R = 5, 10, 15, 20, 25;
T = 20, 25, 30, 35, 40; eight independent repetitions per setting.
Two completed native R5/T30 pilots count toward this grid. The retired custom-runner data is excluded.

At 2026-11-29 23:16:42 UTC (15:16:42 PST), 12 further trajectories started concurrently on
168.144.61.52. Their exact IDs are recorded in `first-batch.json`.
These are full R5 trajectories from the grid, not extra pilots. The twelve all finished
by 2026-11-29 16:38:37 PST (64.7–81.9 minutes each). At that checkpoint: 14 total completed,
40 queued and 146 other configurations prepared but unscheduled. The explicit R25 queue
starts only after all twelve current runs finish, then fills free slots up to twelve.

## Dispatch order — authorized 2026-11-29

Finish all twelve current trajectories first. Then automatically dispatch exactly these
40 runs in FIFO order, with at most twelve active trajectories on the primary server:

| Priority | Rounds | Maximum interactions per player per round | Repetitions |
| --- | ---: | ---: | ---: |
| 1 | 25 | 40 | 8 |
| 2 | 25 | 35 | 8 |
| 3 | 25 | 30 | 8 |
| 4 | 25 | 25 | 8 |
| 5 | 25 | 20 | 8 |

`queue.json` contains every semantic run ID and the twelve-run dependency barrier.
The first new wave is eight R25/T40 runs plus the first four R25/T35 runs. Groups may
overlap: as slots free, launch the next listed run. Other 146 pending runs are excluded.
Failed trajectories are recorded and hold new dispatch; they are never silently resumed,
restarted, or counted as successful. The operator dispatcher is not the retired custom
training runner: every trajectory still invokes the same native `codeclash run` CLI.

## Frozen training settings

- Four persistent native CodeClash developer containers: alpha, beta, gamma, delta.
- `deepseek/deepseek-v4.1-flash`, OpenRouter, only `deepinfra/fp8`, no fallback, low reasoning.
- Native prompts and validation; $1 per player per round, T is the maximum interaction count.
- `multi-s5-v2`, 32 fresh days per round, 1000 steps per day, fundamental settlement.
- `information_mode: market`, `transparent: false`, editing internet disabled.
- Initial round 0 followed by R development rounds; retained native Git history and round tags.
- No changes to the market engine, agent loop, prompts, model output settings or native retry policy.

Each new config was parsed and compared with the validated pilot. The only changed fields
were tournament rounds, each player's step_limit, and the run's seed. The subsequently
authorized decision-timeout amendment below applies only to unstarted trajectories. Config hashes are in
`manifest.json`. The deployed source remains the validated pilot source at commit `1b98c2c`;
later local commits only add experiment/operator records.

## Commands and storage

Server base: `/data/marketclash-native/2026-11-29-d41-budget-grid`.
The launch script is an operator wrapper around independent `codeclash run` processes;
it does not implement training, round transitions, workspace restore, or model calls.

```sh
systemctl status marketclash-native-long-queue.service
cat /data/marketclash-native/2026-11-29-d41-budget-grid/operator/queue-status.json
python3 /data/marketclash-native/2026-11-29-d41-budget-grid/scripts/status.py
```

The generic grid-order launcher is disabled while this explicit queue is enabled.
The dispatcher polls every 30 seconds and uses a lock to prevent duplicate dispatchers.
Per-run services keep `Restart=no`; the dispatcher and runs have no boot enablement.
Launch intent is recorded before systemd submission, so interruption cannot silently
start the same trajectory twice. To pause future dispatch without stopping training,
create `operator/queue-paused`; remove that file to allow dispatch again.

The new API key is stored only at `/opt/marketclash-native/credentials.env` (root, mode 0600)
and is passed to host CLI processes. It is absent from these files and developer containers.

Before the twelve-run launch, the primary had 16 vCPU, about 61 GiB available memory,
289 GiB free on `/data`, and 23 GiB free on `/`. Containerd snapshots were on `/`.

Before long runs start, `prepare_storage.py` runs only with no active native training
services and no running Docker/containerd tasks. It copies `/var/lib/containerd` to
`/data/marketclash-native/containerd` with owners, modes, hardlinks, ACLs and xattrs;
verifies the copy by content checksums; changes only the containerd root; and checks
container/image inventories plus an unprivileged runtime. The original data remains
for rollback. This follows [Docker's containerd storage guidance](https://docs.docker.com/engine/daemon/#configure-the-data-directory-location).
The user explicitly authorized this storage migration and verified archive cleanup on
2026-11-29. No active trajectory is moved, paused or restored. A systemd mount dependency prevents
containerd starting against an absent data disk.

`archive_completed.py` runs only after a native trajectory has terminated with every
round recorded and its five containers stopped. It exports every player's native Git
round tag, complete stopped-container filesystems, and the complete host run records.
Compressed streams are checked against their original byte hashes; the host tar is
also compared against the original files. Only then are those five stopped containers
removed and redundant feedback, development-test files and large `changes_r*.json`
files compacted into the archive. Conversations, metadata, round scores, native round
archives and host logs remain directly readable. Full copies and checksums are under
`archives/<run_id>/`; per-round code archives and their index are under `snapshots/<run_id>/`.
No checkpoint is ever restored into a training container by these scripts.

New dispatch waits if disk free space is below 20 GiB on `/data` or 5 GiB on `/`.
These are storage checks between trajectories, not changes to model budgets or stopping
rules inside a trajectory. Queue/operator failures are written to `operator/queue-status.json`.

Validation: 14 operator tests passed, including an end-to-end Linux fixture using fake
Docker/systemd and real Git/tar to check round snapshots, verified archival, preservation
of conversations/unrelated files, and repeat-safe cleanup. No model calls were used.

The previous pilots took 55m33s and 59m30s at two-way concurrency. They do not establish the
runtime at twelve-way concurrency; actual batch throughput will be recorded here.

## Verified startup

At 2026-11-29T23:20:52.299854+00:00, all 12 services were active; all 48 developer agents had
received model responses (316 calls recorded). All twelve initial round-0
evaluations had completed 32 days with zero trading errors and zero timeouts.
No MarketClash service error logs or host orchestration errors were observed.

## First twelve completed

All twelve trajectories completed five rounds and exited normally. This batch recorded
6,984 model calls and $5.399899 provider-reported cost. It produced 240 developed player
versions (288 snapshots including round 0). Full snapshot export verification is performed
by the archival stage. Eight trading-decision timeouts and one syntax-invalid submission
were recorded; the latter player passed validation in the following two rounds.
Per-run timings, usage and round scores are in `results/first-batch-summary.json`.
The queue is archiving the completed runs before the authorized idle storage migration.


## Decision-timeout amendment — 2026-11-29

The user authorized increasing the trading decision deadline by at least 10×, up to 100×.
All 186 unstarted configurations now use **5.0 seconds** instead of 0.05 seconds (100×),
including all forty queued R25 runs. All fourteen completed configurations and their
results retain the original 0.05-second setting. Each manifest run records its own timeout;
the top-level game settings describe the current settings for unstarted trajectories.
This is a wall-clock maximum, not a fixed sleep: an earlier response proceeds immediately.
The same configured timeout reaches official games, `market-test`, and public rules through
the existing MarketClash interfaces. No training engine or agent prompt code was changed.
Config hashes and the exact affected IDs are in `analysis/decision-timeout-amendment.json`.

The first twelve archives finished verification (288 round snapshots). Before any R25
launch, storage preparation encountered five stale containerd tasks marked `STOPPED`.
The original check mistakenly counted any task entry as running. It now reads task status,
permits stopped entries, and still blocks running, paused, unknown or malformed entries.
No live training was interrupted by this correction.


At 2026-11-29 16:59:36 PST, storage migration passed checksum, inventory and
unprivileged execution checks. The first twelve R25 runs then started: eight T40 and
four T35. Actual execution JSON files for all twelve confirm a 5.0-second decision
limit. The snapshot in `progress/timeout-5s-startup.json` records twelve active services,
matching config hashes and no host ERROR/CRITICAL records at observation time.
Sixteen operator unit tests passed locally and on the server after the correction.
Status at this checkpoint: 14 completed, 12 running, 28 queued, 146 unscheduled.
