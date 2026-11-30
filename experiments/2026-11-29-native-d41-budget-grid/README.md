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
