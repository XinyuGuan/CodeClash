# Native D41 budget grid — 2026-11-29

The planned grid contains **200 trajectories**: R = 5, 10, 15, 20, 25;
T = 20, 25, 30, 35, 40; eight independent repetitions per setting.
All current configurations use a **5.0-second trading decision limit**.

The user requested removal of the fourteen completed R5 runs made under the older
0.05-second limit. Their results, conversations, snapshots, archives and completed-run
index entries were removed from the working dataset. The corresponding planned settings
remain unstarted with the new 5.0-second limit; they have not been added to the active queue.
Git history and the retained containerd storage rollback copy are not rewritten.

Current checkpoint (2026-11-29 22:20 PST): **0 completed under the current protocol,
6 running, 6 failed, 28 queued, 160 unscheduled**. New dispatch is held because of failed runs. Timestamped progress observations are in `progress/`.

## Authorized queue

Exactly forty R25 runs, in this FIFO order, with at most twelve active trajectories on
168.144.61.52:

| Priority | Rounds | Maximum interactions per player per round | Repetitions |
| --- | ---: | ---: | ---: |
| 1 | 25 | 40 | 8 |
| 2 | 25 | 35 | 8 |
| 3 | 25 | 30 | 8 |
| 4 | 25 | 25 | 8 |
| 5 | 25 | 20 | 8 |

The first wave started at approximately 2026-11-29 16:59:36 PST: eight T40 runs and
four T35 runs. Actual execution records for all twelve confirmed the 5.0-second limit.
The old twelve-run completion barrier was satisfied before launch and has now been
removed from `queue.json`, so deleting the old dataset does not block this queue.
Other planned runs remain unscheduled. Failed trajectories hold new dispatch and are
never automatically resumed, restarted, or counted as successful.

## Training settings

- Four persistent native CodeClash developer containers: alpha, beta, gamma, delta.
- `deepseek/deepseek-v4.1-flash`, OpenRouter, only `deepinfra/fp8`, no fallback, low reasoning.
- Native prompts and validation; $1 per player per round, T is a maximum interaction count.
- `multi-s5-v2`, 32 fresh days per round, 1000 steps per day, fundamental settlement.
- `decision_timeout: 5.0` for official games and `market-test`, also stated in public rules.
- `information_mode: market`, `transparent: false`, editing internet disabled.
- Initial round 0 followed by R development rounds; native Git history and round tags.

The five-second limit is a wall-clock maximum, not a fixed delay. Earlier responses
proceed immediately. No training-loop or prompt code changed when the limit increased.
Config hashes and per-run settings are in `manifest.json`; the deployed training source
remains commit `1b98c2c`. The retired custom training runner is not used.

## Commands and storage

Server experiment base: `/data/marketclash-native/2026-11-29-d41-budget-grid`.
The independent native CLI processes use the shared source and virtual environment at
`/data/marketclash-native/2026-11-29-d41-r5-t30/source`. This shared runtime is preserved.

```sh
systemctl status marketclash-native-long-queue.service
cat /data/marketclash-native/2026-11-29-d41-budget-grid/operator/queue-status.json
python3 /data/marketclash-native/2026-11-29-d41-budget-grid/scripts/status.py
```

The dispatcher polls every 30 seconds, uses a lock, records launch intent before systemd
submission, and limits concurrency to twelve. The generic launcher is disabled while
this explicit queue is enabled. Services use `Restart=no` and are not enabled at boot.
Create `operator/queue-paused` to pause future dispatch without interrupting running
trajectories; remove it to allow dispatch again.

The API key remains in the root-only `/opt/marketclash-native/credentials.env`; it is
passed to host CLI processes and is absent from configs and developer containers.

Containerd storage migration to `/data/marketclash-native/containerd` completed before
long-run launch, with content, ownership, permissions, inventory and unprivileged runtime
checks. The previous `/var/lib/containerd` copy remains for storage rollback. Current
training is not paused, restored or moved during completed-run archival.

For completed runs under the current protocol, `archive_completed.py` exports each
player's Git round tags, complete stopped-container filesystems and complete host run
records. After verifying compressed content and comparing the host archive with its
originals, it removes only the completed run's stopped containers and redundant logs.
Conversations, metadata, scores and native round archives remain directly readable;
full copies are under `archives/<run_id>/`, and code archives under `snapshots/<run_id>/`.
No archived checkpoint is restored into a training container.

New dispatch waits below 20 GiB free on `/data` or 5 GiB on `/`. These checks operate
between trajectories and do not alter model budgets or in-trajectory stopping rules.
Sixteen operator unit tests passed after correcting the storage check to distinguish
stopped containerd entries from running tasks. The earlier archive fixture also passed.


## Failure checkpoint — 2026-11-29 22:20 PST

Six trajectories remain active, each with eighteen completed development rounds and
round nineteen in progress: T40 repetitions 01, 04, 05, 07, 08, and T35 repetition 02.
Six others failed: T40 repetition 03 and T35 repetitions 01, 03, 04 after round ten;
T40 repetitions 02 and 06 after round eleven. No trajectory has completed all 25 rounds.

All six first raised errors in native `Player.post_run_hook()` while writing code-change
records. Four failed in `_get_round_diff()` and subsequently received an OOM kill,
confirmed by both systemd and kernel records; their service memory peaks were about
19–50 GiB. Two exited after `_extract_modified_files_from_diff()` reported a failed
command while reading modified file contents. The precise allocation path causing
memory growth has not yet been reproduced. Completed market rounds recorded zero
trading-decision timeouts. At diagnosis, `/data` still had approximately 152 GiB free.

The queue is `held_failed_run`: the other six continue, and the remaining twenty-eight
have not started. No failed trajectory was resumed, retried or deleted, and no training
configuration or runtime implementation was changed during this diagnosis. Evidence is
in `analysis/long-run-failures-20261129.json`. The earlier completion forecast no longer
describes the full forty-run queue while dispatch is held.


## Bookkeeping repair prepared — 2026-11-29

The first failing delta error contained 216,727,553 characters of full Git diff. These
included accumulated local market-test JSON files. Native post-round recording requested
the entire round-zero-to-current diff through the 30-second Docker command API. A failed
command embedded its complete partial output in an exception; console formatting then
laid out the entire error, followed by another exception log at tournament level. Four
processes subsequently received kernel OOM kills. The exact full-size OOM allocation
trace was not replayed on the training server.

The prepared fix is confined to bookkeeping and console rendering:

- Stream complete full/incremental diffs and selected file contents to the existing
  `changes_rN.json` format, with atomic publication. Do not exclude agent-created test
  files or truncate the stored record. Failed extraction retains partial files for diagnosis.
- Give framework record-transfer commands 300 seconds. The agent's terminal-action
  timeout remains 30 seconds; trading decisions remain at 5 seconds. Model budgets,
  prompts, native commits/tags and persistent container lifetimes are unchanged.
- Bound only console rendering to a 12,000-character preview. File log handlers retain
  the original message. The new recording path reports the retained artifact's location
  instead of embedding an arbitrarily large partial diff in an exception.

Validation: 45 tests passed, 2 full-PvP Docker tests skipped in the local pytest run;
separately, two native post-run hooks passed in one disposable offline Docker container,
with the same container retained, round tags 0/1/2 and exact JSON-versus-Git comparisons.
A real-Git fixture with a 128 MiB JSON file produced a complete 256 MiB record with
123.77 MiB peak writer RSS. The whole record was decoded and checked after the RSS
measurement. Benchmarks are under `scripts/benchmark_record_*.py`; measurements and
Docker evidence are in `analysis/postround-recording-fix-validation.json`.

This repair has **not been deployed to formal training**. At 22:42 PST the remaining six
runs had completed round nineteen and were developing round twenty. Their source remains
`1b98c2c`. Failed runs are retained without automatic retries; the 28 pending runs remain held.


## Record fix deployment (2026-11-29)

The validated host-side fix `881b34c` is deployed in an independent server directory,
`/data/marketclash-native/2026-11-29-d41-budget-grid/source-881b34c`.
The dispatcher explicitly sets `PYTHONPATH` to this source for future starts and records
its source version in each new launch marker. All 200 configuration hashes still match
the manifest. The running tournament processes were not restarted or hot-patched.

The only runtime differences from the prior training source are streaming complete round
records, bounding operator-console previews, and giving framework record commands 300 s.
Agent shell commands remain 30 s; trading decisions remain 5 s. Stored records remain
complete. Model, prompts, budgets, rounds, seeds and market settings are unchanged.

`analysis/recovery-files-audit.json` checks all 24 agents in the six interrupted runs:
round tags match HEAD, `trader.py` matches the committed Git blob, and the container's
last-round conversation matches the host copy. `scripts/repair_round_records.py` only
repairs missing host-side `changes_rN.json` files from these original containers; it does
not run agents, change Git commits, score games, or count an interrupted run as complete.
The stopped task's original sleeping containers were started to read their preserved
files; this does not restart its training process.

Deployment evidence is in `analysis/record-fix-deployment.json`; actual record repair
outcomes are in `analysis/round-record-repair.json`. Resuming tournament orchestration
is a separate operation and has not been performed by this record repair script.

The repair finished at 2026-11-29 23:48 PST: 7 missing records were restored and
17 existing records passed JSON/schema validation (24/24 total). Zero model calls were
made. The first real 333 MB record was written with 120.7 MiB process peak RSS before
full-file validation; subsequent process RSS peaks include the deliberate full JSON
validation of prior records. No failed trajectory was marked complete or resumed.


## Native continuation after the six successful runs (2026-11-30)

All six surviving trajectories completed round 25 before recovery work started. Their
results remain intact. The remaining six interrupted runs keep their original Docker
containers, complete filesystems, Git histories, conversations and per-round usage.

The native `PvpTournament.run` accepts an explicit continuation round. Its default path
is unchanged. An already submitted round is scored once without another edit; subsequent
rounds call the original native edit/competition methods. `scripts/resume_native.py`
reattaches host bookkeeping to the original containers. It verifies the score/tag/usage
boundary, current submitted code, last conversation and original market seed sequence.
It neither creates replacement player containers nor replays an incomplete model turn.

The market test service skips requests that already have responses when restarted.
`scripts/drain_background_tests.py` first finishes the background requests that were
already submitted by two interrupted tasks. No model calls are added. Containers may
be restarted only after their only remaining process is the original `sleep 10h`,
renewing their infrastructure lifetime while preserving their filesystems and IDs.

Validation: 55 original/continuation checks passed with two local Docker tests skipped;
seven additional recovery-boundary cases passed. A separate real Docker check with two
native MiniSWE agents and deterministic model responses passed: no HTTP/model calls,
no repeated first-round edits, unchanged configuration, same containers, retained
history/outside-workspace files, and working local tests in the next round. See
`analysis/native-resume-docker-validation.json` and `scripts/validate_native_resume.py`.

Recovery first scores pending rounds with zero model calls, then resumes normal native
training. The six interrupted runs have dispatch priority over the remaining 28; the
configured parallel limit remains 12. Operator recovery records distinguish saved/scored
rounds from fully completed trajectories. Original failures and metadata backups remain.

After the original six runs and their archival completed, the dispatcher was upgraded
under its paused state to the same validated runtime `18c76c7` used for continuation.
Fresh trajectories retain the native default round loop; the parallel limit stays 12.


Recovery and dispatch are active. At the recorded startup check, the 40-run batch has
6 completed/archived runs, 12 running (6 continuations + 6 fresh runs), and 22 pending.
Completed developer rounds were not replayed. Two continuations resumed development
at round 13 and four at round 12, after their pending round scores were recovered.
The next fresh starts are T35 repetitions 05–08 and T30 repetitions 01–02.
See `progress/recovery-startup.json` and `analysis/native-recovery-summary.json`.

The actual continuation launch command is:

```bash
python3 scripts/launch_native_resume.py --base /data/marketclash-native/2026-11-29-d41-budget-grid RUN_ID
```

This explicit command requires successful score-recovery evidence and refuses duplicate
continuation launches. It preserves the original launch marker and adds the runtime
version and continuation round. Ordinary new runs continue through `scripts/dispatch.py`.
