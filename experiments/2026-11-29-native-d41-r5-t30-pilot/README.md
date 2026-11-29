# Native CodeClash: two D41 R5/T30 runs

Prepared 2026-11-29 on `codex/marketclash-native-rebuild` after the native scaffold regression checks.
These are two real-model runs on the 16-core server, not a launch of the remaining grid.

**Both trials completed successfully on 2026-11-29.** Elapsed times: 55m33s and 59m30s. All 40 developed programs passed validation and executed without errors or timeouts. See [final results](results/summary.json) and the [completion record](progress/README.md).

| Setting | Value |
|---|---|
| Players | alpha, beta, gamma, delta; four independent DeepSeek V4.1 Flash coding agents |
| Provider | OpenRouter, DeepInfra FP8 only, no fallback; reasoning low |
| Development | Five native rounds; at most 30 calls and $1 per player per round |
| Market | S5: A/B conversion plus C1/C2/C3; original 105 background traders |
| Scoring | 32 new days per round, 1,000 steps per day, native four-player competition |
| Initialization | Native round 0; no model editing |
| Information | `market` public interface, `transparent: false`, native internet-off editing |
| Parallelism | Two independent CLI processes on the primary server |
| Retention | Native changes, dialogue, scores, Git round tags; developer containers kept for export |

The retired R2/R3 runner used 32 days with two identity arrangements. This native pilot uses
32 ordinary four-player days and does not reproduce that custom identity-swapping evaluator.
Do not combine old-runner results with this pilot. The 200-run grid can retain these two
R5/T30 repetitions if the frozen configuration and procedure remain unchanged.

Each YAML contains the resolved upstream development prompts. The only agent-limit overrides
are `step_limit: 30` and `cost_limit: 1.0`. No additional sampling, output-token or cumulative
budget limits are introduced. Mini model-default templates are loaded by the native adapter.

Run from the repository root with its locked Python environment:

```bash
codeclash run experiments/2026-11-29-native-d41-r5-t30-pilot/configs/d41-s5-r05-t30-rep01.yaml --output-dir /data/marketclash-native/2026-11-29-d41-r5-t30/runs/d41-s5-r05-t30-rep01 --keep-containers
codeclash run experiments/2026-11-29-native-d41-r5-t30-pilot/configs/d41-s5-r05-t30-rep02.yaml --output-dir /data/marketclash-native/2026-11-29-d41-r5-t30/runs/d41-s5-r05-t30-rep02 --keep-containers
```

On the server these run as separate transient systemd services, without automatic restart or
boot enablement. They use the existing root-readable OpenRouter environment file; the key is
not copied into the checkout or developer containers. Logs and temporary files are on `/data`.
[Manifest](manifest.json) records semantic run IDs and configuration checksums.
[Progress](progress/README.md) records live observations and measured resource use.

## Deployment evidence

The server runs source commit `1b98c2c`. Python 3.11.18 and mini-SWE-agent 2.4.2 are recorded
in [deployment.json](analysis/deployment.json), together with all installed package versions,
configuration hashes and the built market-image ID. The host lacked a C compiler, so pinned
`cdifflib==1.2.9` was built in the existing `python:3.11` image and installed as a wheel;
other packages came from `uv sync --frozen --no-dev --no-install-package cdifflib`.

[scripts/launch.sh](scripts/launch.sh) contains the exact two transient service commands.
It is an operator script invoking `codeclash run`, not an alternative agent loop. Existing
launch markers prevent accidental duplicate launches. [scripts/status.py](scripts/status.py)
reads progress; [scripts/export_tags.py](scripts/export_tags.py) exports committed code using
`git archive` and records semantic snapshot IDs. Neither modifies training state.
