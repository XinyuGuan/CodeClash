import json
import shlex
import subprocess
from pathlib import Path

import pytest

from codeclash.arenas.arena import CodeArena, RoundStats
from codeclash.arenas.marketclash.marketclash import (
    CRASH_SCORE,
    ROUND_SEED_BASE,
    SEED_FILE,
    MarketClashArena,
    market_file,
    market_params,
    round_seed,
)
from codeclash.constants import RESULT_TIE

from .conftest import MockEnvironment, MockPlayer

ARENA_DIR = Path(__file__).resolve().parents[2] / "codeclash" / "arenas" / "marketclash"

VALID_TRADER = "def on_step(obs):\n    return []\n"


def make_arena(game: dict | None = None) -> MarketClashArena:
    arena = MarketClashArena.__new__(MarketClashArena)
    arena.submission = "trader.py"
    arena.log_env = Path("/logs")
    arena.config = {"game": {"name": "MarketClash", "information_mode": "full", "sims_per_round": 3, **(game or {})}}
    arena.environment = MockEnvironment()
    arena.logger = type("Logger", (), {"info": lambda self, msg: None, "error": lambda self, msg: None})()
    return arena


def trader_outputs(content: str, *, compile_rc: int = 0, import_rc: int = 0, import_output: str = "") -> dict:
    return {
        "test -f trader.py && echo exists": {"output": "exists\n", "returncode": 0},
        "cat trader.py": {"output": content, "returncode": 0},
        "python -m py_compile trader.py": {"output": "SyntaxError" if compile_rc else "", "returncode": compile_rc},
        "python - <<'PY'": {"output": import_output, "returncode": import_rc},
    }


class TestMarketClashValidation:
    def test_valid_trader(self, mock_player_factory):
        player = mock_player_factory(
            name="Alice", files={"trader.py": VALID_TRADER}, command_outputs=trader_outputs(VALID_TRADER)
        )

        valid, error = make_arena().validate_code(player)

        assert valid is True
        assert error is None

    def test_missing_file(self, mock_player_factory):
        player = mock_player_factory(name="Alice", files={})

        valid, error = make_arena().validate_code(player)

        assert valid is False
        assert "not found" in error

    def test_syntax_error(self, mock_player_factory):
        player = mock_player_factory(
            name="Alice",
            files={"trader.py": "def on_step(:\n"},
            command_outputs=trader_outputs("def on_step(:\n", compile_rc=1),
        )

        valid, error = make_arena().validate_code(player)

        assert valid is False
        assert "syntax error" in error

    def test_missing_on_step(self, mock_player_factory):
        content = "def decide(obs):\n    return []\n"
        player = mock_player_factory(
            name="Alice",
            files={"trader.py": content},
            command_outputs=trader_outputs(content, import_rc=1, import_output="on_step function not found"),
        )

        valid, error = make_arena().validate_code(player)

        assert valid is False
        assert "Could not import or call `on_step`" in error

    def test_validation_calls_on_step_with_sample_observation(self, mock_player_factory):
        player = mock_player_factory(
            name="Alice", files={"trader.py": VALID_TRADER}, command_outputs=trader_outputs(VALID_TRADER)
        )

        make_arena().validate_code(player)

        script = next(c for c in player.environment._executed_commands if c.startswith("python - <<'PY'"))
        assert "module.on_step({" in script
        assert "'best_bid': 9995" in script

    def test_validation_timeout(self):
        class TimeoutEnvironment(MockEnvironment):
            def execute(self, cmd: str, cwd: str | None = None, timeout: int | None = None):
                if cmd.startswith("python - <<'PY'"):
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)
                return super().execute(cmd, cwd=cwd, timeout=timeout)

        player = MockPlayer("Alice", TimeoutEnvironment(files={"trader.py": VALID_TRADER}))

        valid, error = make_arena().validate_code(player)

        assert valid is False
        assert "`on_step` validation exceeded 10s timeout" in error


class TestMarketClashResults:
    def write_results(self, tmp_log_dir: Path, payload: dict) -> None:
        round_dir = tmp_log_dir / "rounds" / "1"
        round_dir.mkdir(parents=True)
        (round_dir / "market_results.json").write_text(json.dumps(payload))

    def test_parse_winner(self, tmp_log_dir):
        arena = make_arena()
        arena.log_local = tmp_log_dir
        self.write_results(
            tmp_log_dir,
            {"average_scores": {"Alice": 12.5, "Bob": -3.25}, "details": ['{"player": "Alice", "mean_pnl": 12.5}']},
        )
        agents = [MockPlayer("Alice"), MockPlayer("Bob")]
        stats = RoundStats(round_num=1, agents=agents)

        arena.get_results(agents, 1, stats)

        assert stats.winner == "Alice"
        assert stats.scores == {"Alice": 12.5, "Bob": -3.25}
        assert stats.player_stats["Bob"].score == -3.25
        assert stats.details == ['{"player": "Alice", "mean_pnl": 12.5}']

    def test_parse_tie(self, tmp_log_dir):
        arena = make_arena()
        arena.log_local = tmp_log_dir
        self.write_results(tmp_log_dir, {"average_scores": {"Alice": 1, "Bob": 1}})
        agents = [MockPlayer("Alice"), MockPlayer("Bob")]
        stats = RoundStats(round_num=1, agents=agents)

        arena.get_results(agents, 1, stats)

        assert stats.winner == RESULT_TIE

    def test_missing_results_file_penalizes_all_players(self, tmp_log_dir):
        arena = make_arena()
        arena.log_local = tmp_log_dir
        agents = [MockPlayer("Alice"), MockPlayer("Bob")]
        stats = RoundStats(round_num=1, agents=agents)

        arena.get_results(agents, 1, stats)

        assert stats.winner == RESULT_TIE
        assert stats.scores == {"Alice": CRASH_SCORE, "Bob": CRASH_SCORE}
        assert "missing MarketClash result file" in stats.details[0]


class TestMarketClashExecution:
    def test_execute_round_passes_args(self):
        arena = make_arena({"n_steps": 200, "decision_timeout": 0.1, "background": "noise=4,mm=1", "mark": "last"})

        arena.execute_round([MockPlayer("Alice"), MockPlayer("Bob")])

        write_seed, cmd = arena.environment._executed_commands
        assert write_seed.startswith("umask 077 && ") and write_seed.endswith(f"> {SEED_FILE}")
        assert "python run_market.py" in cmd
        assert f"--seed-file {SEED_FILE}" in cmd and "--seed " not in cmd
        assert "--isolate-bots" in cmd
        assert "--sims 3" in cmd
        assert "--steps 200" in cmd
        assert "--decision-timeout 0.1" in cmd
        assert "--background noise=4,mm=1" in cmd
        assert "--mark last" in cmd
        assert "--output /logs/market_results.json" in cmd
        assert "--agent Alice=/Alice/trader.py" in cmd
        assert "--agent Bob=/Bob/trader.py" in cmd
        assert "--reveal-fundamental" not in cmd
        # The default market version is v2.
        assert "--market-params" in cmd and '"belief_impact": 0.8105' in cmd and '"kappa": 0.0' in cmd

    def test_market_versions_and_overrides(self):
        v1 = make_arena({"market": "v1"})
        v1.execute_round([MockPlayer("Alice")])
        # Explicit even for v1, since the runner's own default is the workspace's market_params.json.
        assert "--market-params '{}'" in v1.environment._executed_commands[1]

        merged = market_params("v2", {"traders": {"mm": {"size": 3}}})
        assert merged["traders"]["mm"] == {"belief_impact": 0.8105, "flow_persistence": 0.1364, "size": 3}
        assert merged["fundamental"] == {"kappa": 0.0}
        with pytest.raises(ValueError, match="Unknown market version"):
            market_params("v9")

    def test_workspace_simulates_the_default_market(self):
        # Agents' local runs use runtime/market_params.json; it must be the market the arena plays by default.
        shipped = (ARENA_DIR / "runtime" / "market_params.json").read_text()
        assert shipped == market_file(market_params(MarketClashArena.default_args["market"]))

    def test_workspace_simulates_the_tournament_market(self, monkeypatch):
        # Another market's file is committed into each new workspace; the default's leaves nothing to commit.
        monkeypatch.setattr(CodeArena, "get_environment", lambda self, branch_name=None: MockEnvironment())
        (cmd,) = make_arena({"market": "v1"}).get_environment("player")._executed_commands

        assert cmd.startswith(f"printf '%s' {shlex.quote(market_file({}))} > market_params.json && git add ")
        assert "&& (git diff --cached --quiet || git commit -q -m 'Tournament market')" in cmd
        assert "cp README.md docs/rules.md" in cmd

    def test_round_seeds_come_from_the_tournament_seed(self):
        arena = make_arena({"seed": 7, "reveal_fundamental": True})

        arena.execute_round([MockPlayer("Alice")])
        arena.execute_round([MockPlayer("Alice")])

        commands = arena.environment._executed_commands
        assert f"printf '%d' {round_seed('7', 0)} " in commands[0]
        assert f"printf '%d' {round_seed('7', 1)} " in commands[2]
        assert "--reveal-fundamental" in commands[1]

    def test_round_seeds_do_not_reveal_later_rounds(self):
        seeds = [round_seed("secret", r) for r in range(5)]
        steps = {b - a for a, b in zip(seeds, seeds[1:])}

        assert all(ROUND_SEED_BASE <= s < 2 * ROUND_SEED_BASE for s in seeds)
        assert len(steps) == len(seeds) - 1
        assert round_seed("other", 0) != seeds[0]

    def test_missing_tournament_seed_is_drawn_at_random(self):
        first, second = make_arena(), make_arena()

        assert first._get_tournament_seed() != second._get_tournament_seed()
        assert first._get_tournament_seed() == first._get_tournament_seed()


def test_arena_workspace_image_validation_and_legacy_defaults(monkeypatch):
    from codeclash.arenas.arena import CodeArena
    from codeclash.arenas.marketclash.runtime.multi_asset_spec import LEGACY_MULTI_IMAGE, MULTI_IMAGE, MarketSpec
    from tests.arenas.conftest import MockEnvironment, MockPlayer
    from tests.arenas.test_marketclash import make_arena, trader_outputs
    from tests.arenas.test_marketclash_multi import pair

    arena = make_arena({"market": "multi-pair-v1"})
    assert arena.image_name == LEGACY_MULTI_IMAGE
    assert make_arena({"market": "multi-pair-v2"}).image_name == MULTI_IMAGE
    assert make_arena().image_name == "codeclash/marketclash"
    monkeypatch.setattr(CodeArena, "get_environment", lambda *args: MockEnvironment())
    command = arena.get_environment()._executed_commands[0]
    assert "cp multi/README.md README.md" in command and "cp multi/trader.py trader.py" in command
    content = "def on_step(obs): return []"
    player = MockPlayer("bot", MockEnvironment(command_outputs=trader_outputs(content)))
    assert arena.validate_code(player) == (True, None)
    script = player.environment._executed_commands[-1]
    assert "'symbols':" in script and "'conversions':" in script
    # Execute the actual generated validation script against a multi-only policy.
    spec = MarketSpec(pair())
    assert spec.validation_observation()["symbols"]["A"]["position"] == 0
