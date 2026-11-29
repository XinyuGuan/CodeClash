# MarketClash native integration

## Public market information (default)

`game.information_mode: market` keeps the native CodeClash development loop and
provides a market-owned test service. Developers retain their containers, Git
history, conversations, helper files and normal submission validation.

```bash
codeclash run configs/test/marketclash_multi.yaml
```

Inside the developer workspace:

```bash
market-test trader.py --sims 2 --output local-test
```

The public workspace contains the starter, rules and `market_rules.json`. The
service uses the same configured market as the formal rounds. Development tests
run the submitted workspace against background traders, with separate development
seeds; formal rounds include the native tournament participants. The CLI takes
no private parameter overrides. All generated helper files are copied with the
submission. Market rules, matching, conversion and valuation are unchanged.

The implementation has three responsibilities:

| Owner | Responsibility |
| --- | --- |
| Native CodeClash | Development rounds, models, persistent environments, history, validation and tournament scheduling |
| MarketClash | Public workspaces, local tests, isolated trading execution and per-player feedback |
| Existing runtime | Market generation, matching, background traders, conversion, valuation and full raw results |

The market-specific shared extension is `CodeArena.feedback_dir(round_num, player_name)`,
used by PvP when delivering feedback. Its default returns the original round
directory, so other arenas keep their existing behavior. MarketClash constructs
a public directory from explicitly selected fields. Separately, `MiniSWEAgent`
loads mini-SWE-agent model templates, restores CodeClash's per-step budget reminder,
and enables mini's per-step trajectory saving for PvP and ladder players (see below).

### Information contract

Public: asset names, conversion baskets, fees, limits, step count, execution limits,
settlement rule, public price/trade histories, own fills, closing account and
program diagnostics. Competition scores and winner are explicitly disclosed as
tournament feedback; other participants’ accounts and source code remain private.

Private: generation parameters, exact background composition, internal paths,
seeds and intraday latent values. The current fundamental settlement rule still
reveals the terminal settlement marks and resulting own profit; this change does
not replace that rule with a stock-market closing-price model. Learning market
properties from observations and testing is permitted.

The same feedback function serves development tests and formal rounds. Full
results are retained outside the agent workspace. The service runs on the same
host with local Docker; per-agent request directories keep tests working when
CodeClash disables container networking. Only the public request directory is
mounted into a developer container. Submitted programs execute in separate,
network-isolated trading containers with no engine/configuration or Docker socket.
The market process runs on the host. Trading-process module state resets daily;
workspace files persist within the test/match. Developer containers persist across rounds.

`development-tests/` preserves each test’s raw results and `rounds/` uses the native
round archives. Feedback contains public market data, complete own fill histories
and closing observations without recording every depth snapshot a second time.
The temporary request/response copy is removed after the CLI retrieves its result.

`game.information_mode: full` preserves the original migration behavior, including
the local simulator, full configuration and round logs. Historical multi-v1
requires this mode and its frozen image. The public mode uses private codebases
(`tournament.transparent: false`).

### Native prompt and budget configuration

Use the upstream `codeclash.utils.generate_confs.prompt_game_desc` wrapper with the
arena's short description. The full trading rules remain in workspace documentation;
the prompt does not prescribe a trading strategy or an edit/test sequence. The
upstream system and general development prompts are unchanged. MarketClash's sample
configs explicitly set `tournament.transparent: false`.
An [offline rendered prompt preview](../../../docs/validation/marketclash-prompt-preview.txt)
shows the exact system and initial user messages for the documented example context.

For model players, include `mini/marketclash.yaml` as their agent configuration. It
inherits `mini/default.yaml` and sets the paper's 30-turn / $1-per-agent-per-round
limits. An explicitly selected budget-grid condition may override `step_limit`.
This is a configuration include, not a new training runner. It does not add model
sampling settings, generation-token limits or cumulative spending caps.

`MiniSWEAgent.run()` loads `configs/mini/model_defaults.yaml` before constructing a
model; explicit per-model settings take precedence. It supplies mini-SWE-agent
2.4.2's tool-call error recovery template verbatim. The observation template uses
the same upstream output clipping, prefixed by CodeClash's pre-v2 `<limit_note>`:
current model-call count, configured step limit, recorded spend and cost limit.
The note is rendered when the agent's counters are available. It changes feedback,
not the limits or cost-accounting implementation.

Outputs of at least 10,000 characters expose the first and last 5,000 characters
with an elision count and warning. The full output remains in `extra.raw_output`
in the saved trajectory; model adapters strip `extra` when preparing API messages.
This limits individual observations, not the accumulated conversation. The
[issue draft](../../../docs/issues/mini-v2-output-truncation.md) and
`tests/test_mini_observations.py` document the original reproduction and checks.
The [original verification record](../../../docs/validation/mini-output-truncation.json)
refers to commit `5f6ef51` before the subsequent template additions.

Each agent receives its existing `players/<name>/<name>_r<round>.traj.json` path as
mini's `output_path`. Mini writes the structured conversation after each step;
CodeClash still saves the final record and copies it into `/logs/edits/` at round
end. This uses mini's existing save implementation; it does not restore or resume
interrupted agent runs. File saving is not an atomic checkpoint guarantee.
System/initial prompts, model sampling, budgets, submission and exception handling,
and persistent developer containers remain unchanged.

The [follow-up verification record](../../../docs/validation/mini-native-defaults.json)
and `tests/test_mini_defaults.py` cover error recovery, live trajectory files,
player/round separation, budget notes, explicit template overrides and native exits.
All verification uses offline model responses and makes no paid API calls.

The sample tournaments still use dummy players and small simulation counts. They
are not the 200-trajectory experiment configuration. CodeClash does not specify a
universal simulation count for every arena; formal MarketClash scoring must be
configured separately. No paid training is started by preparing these files.

### Verification

```bash
PYTHONPATH=. python -m pytest tests/arenas/test_marketclash_public.py -q
MARKETCLASH_NATIVE_DOCKER_TEST=1 PYTHONPATH=. python -m pytest tests/arenas/test_marketclash_public.py -q
```

Docker tests use deterministic model responses and no API calls. They exercise
real native rounds in single-asset v2 and S5, concurrent development tests with
network-disconnected developer containers, unchanged container identities, own
history, helper imports, rejected/repaired submissions, information boundaries,
and daily result equality against the original runner. An additional four-trader
S5 case uses the original 0.05-second decision timeout.

The complete market suite passed **106 tests** (including seven Docker cases and
42 frozen replay cases). Both public native cases passed again after the final
image/metadata adjustment. All checks used zero model API calls. See the
[verification record](../../../docs/validation/marketclash-public-interface.json).

## Frozen engine migration

The market runtime, baseline policies and existing market configurations are copied
from the frozen pre-migration source. Their SHA-256 hashes and the extracted test
cases are recorded in `tests/fixtures/marketclash/migration-source.json`. The S5
configuration is copied without parameter changes from that source's market plan.
Reference policies live outside `runtime/` and are not agent workspace files.

The 42 frozen replay cases cover single-asset v1/v2, convertible-pair v2, ETF-basket
v2 and S5; fundamental/last/mid settlement; seeds 17 and 91; and both legacy and
keyed randomness for single-asset markets. Each case has 1,000 steps. Expected
hashes were generated by executing the old runtime, not the migrated runtime.
The hash covers the complete day result, including trades, accounts and valuation.

Run the market migration checks from the repository root:

```bash
python -m pytest tests/arenas/test_marketclash_engine.py tests/arenas/test_marketclash_multi.py tests/arenas/test_marketclash_multi_v2.py tests/arenas/test_marketclash_migration.py -q
```

These checks use deterministic programs and no model API. Historical analysis tools
and the custom training scheduler are not included in this migration.

## Native CodeClash integration

MarketClash is registered as an arena. Use the existing `codeclash run` entrypoint:

```bash
codeclash run configs/test/marketclash_multi.yaml
```

The supplied test configs use dummy players. Model runs should use normal CodeClash
player configurations; this migration adds no training runner or paid experiment.
In `information_mode: full`, the arena supplies the runtime, matching market
parameters, `README.md`, `docs/rules.md` and the appropriate starter `trader.py`,
with all arena round logs. This is the preserved first-stage migration baseline.

`Player`, environment/network helpers, the default agent prompt and dependency
lock remain byte-identical to upstream `f0694c6`. `MiniSWEAgent` has one additional
import and a model-defaults merge at model creation; its development loop and
exception handling are unchanged. The native protection test checks the original
hashes after removing that exact adjustment, the four-line feedback hook, and its
one-line PvP call-site change. Arena registration remains the two-line addition.

### Offline Docker verification

Build a separate image from this checkout, then explicitly enable the native test:

```bash
docker build -t codeclash/marketclash:native-migration-test-20261129 -f codeclash/arenas/marketclash/MarketClash.Dockerfile .
MARKETCLASH_NATIVE_DOCKER_TEST=1 MARKETCLASH_NATIVE_TEST_IMAGE=codeclash/marketclash:native-migration-test-20261129 python -m pytest tests/arenas/test_marketclash_native.py -q
```

The test runs the real native PvP loop, four MiniSWEAgent players, real Docker
terminals and market processes, using mini-SWE-agent's deterministic response
fixture. It blocks HTTP calls and disconnects all five containers from Docker's
bridge. It selects the freshly built image tag without replacing game or agent
execution. On macOS it sets the existing `no_internet=False` option because the
upstream nsenter implementation is Linux-only; isolation for this test is supplied
by the explicit Docker disconnection. It does not test Linux firewall toggling.

For single-asset v2 and five-asset S5, the test runs round zero and two development
rounds. Each player edits code and runs the local simulator. It checks container
identity, `/tmp` persistence, previous round feedback, the previous conversation
(including equality with the host copy), native Git tags and saved changes. One
player deliberately submits syntactically invalid code in round one, is excluded
from that competition, and repairs it in round two. Containers created by the
test are removed even if an assertion fails.

## Verified migration

The engine commit passed 68 tests. After native integration, 89 non-Docker tests
passed; the two explicitly gated Docker cases were run separately and both passed
(the Docker command also reruns the upstream byte-identity check). The native
cases cover 16 developer phases, with zero model API calls. All 42 full-day replay
hashes match the frozen source. The dedicated test containers were removed.

Machine-readable receipts: [migration verification](../../../docs/validation/marketclash-native-migration.json).
