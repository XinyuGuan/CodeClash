"""MarketClash Arena for CodeClash.

Submitted bots trade one synthetic asset in a limit order book alongside background traders
(noise traders, market makers, momentum, fundamental and informed traders). The score is PnL.
"""

import hashlib
import json
import secrets
import shlex
import subprocess
from pathlib import Path

from codeclash.agents.player import Player
from codeclash.arenas.arena import CodeArena, RoundStats
from codeclash.arenas.marketclash.runtime.multi_asset_spec import LEGACY_MULTI_IMAGE, MarketSpec, image_for_params
from codeclash.constants import RESULT_TIE
from codeclash.utils.environment import assert_zero_exit_code

RESULTS_JSON = "market_results.json"
CRASH_SCORE = -1_000_000.0
ROUND_SEED_BASE = 1_000_000_000
"""Tournament day seeds lie in [1e9, 2e9), disjoint from the evaluation seeds of tools/evaluate.py."""
SEED_FILE = "/root/.marketclash_seed"
"""How the round seed reaches the runner: bots run as `nobody` and could read a command line."""


MARKETS_DIR = Path(__file__).resolve().parent / "markets"
"""Market versions: markets/<name>.json holds a version's parameters; v1 is the engine's defaults."""
MARKET_FILE = "market_params.json"
"""The workspace's market parameters, which agents' local runs simulate (runtime/README.md)."""


def _merge(base: dict, overrides: dict) -> dict:
    merged = dict(base)
    for key, value in overrides.items():
        merged[key] = _merge(merged.get(key, {}), value) if isinstance(value, dict) else value
    return merged


def market_params(market: str, overrides: dict | None = None) -> dict:
    """Parameters of a named market version, with `overrides` merged on top."""
    if market == "v1":
        params = {}
    else:
        path = MARKETS_DIR / f"{market}.json"
        if not path.exists():
            raise ValueError(f"Unknown market version {market!r}; see {MARKETS_DIR}")
        params = json.loads(path.read_text())
    return _merge(params, overrides or {})


def market_file(params: dict) -> str:
    """Contents of the workspace's market_params.json for `params`, in the format the runtime ships."""
    return json.dumps(params, indent=1, sort_keys=True) + "\n"


def round_seed(tournament_seed: str, round_idx: int) -> int:
    """Base seed of a round's trading days.

    Hash-derived, so the seeds of past rounds (which agents see in the logs) do not reveal future rounds.
    The simulator is in every agent's workspace, so a known seed would mean a known future market.
    """
    digest = hashlib.sha256(f"{tournament_seed}:{round_idx}".encode()).digest()
    return ROUND_SEED_BASE + int.from_bytes(digest[:8], "big") % ROUND_SEED_BASE


VALIDATION_OBSERVATION = {
    "step": 0,
    "n_steps": 1000,
    "best_bid": 9995,
    "best_ask": 10005,
    "bids": [[9995, 5], [9990, 3]],
    "asks": [[10005, 5], [10010, 2]],
    "last_price": 10000,
    "trades": [[10000, 1, "buy"]],
    "position": 0,
    "cash": 0,
    "open_orders": [],
    "fills": [],
    "limits": {"max_position": 50, "max_order_qty": 10, "max_orders_per_step": 10, "max_open_orders": 20},
}


class MarketClashArena(CodeArena):
    name: str = "MarketClash"
    submission: str = "trader.py"
    description: str = """MarketClash is a synthetic equity market. Your bot trades one asset in a limit order book
(continuous double auction, price-time priority) against the other submitted bots and a population of
background traders: zero-intelligence noise traders, market makers, momentum traders, fundamental traders
and a few informed traders. The asset has a hidden fundamental value that moves randomly and occasionally jumps.

Your bot is a Python file named `trader.py` that defines:

    def on_step(observation: dict) -> list[dict]

It is called once per simulated step with the order book, recent public trades, your position, cash,
open orders and fills, and returns actions such as
{"type": "limit", "side": "buy", "price": 10045, "qty": 2} (add "ioc": true for immediate-or-cancel),
{"type": "market", "side": "sell", "qty": 1},
{"type": "cancel", "order_id": 17} or {"type": "cancel_all"}. Prices are integer ticks (1 tick = $0.01).

Each round simulates several trading days. A day's score is your PnL: cash plus inventory valued at the
fundamental value at the close. The round score is your mean daily PnL. See README.md for the full rules.
"""
    default_args: dict = {
        "information_mode": "market",  # public rules + host-side tests; full preserves the migration baseline
        "n_steps": 1000,
        "seed": None,  # tournament seed, never shown to agents; None draws a random one (logged host-side)
        "decision_timeout": 0.05,
        "max_policy_errors": 25,
        "memory_mb": 1024,
        "background": "noise=10,mm=2,momentum=3,fundamental=5,informed=1",
        "mark": "fundamental",
        "reveal_fundamental": False,
        "market": "v2",  # market version, see markets/README.md (v1: the C6 tournament's market)
        "market_params": None,  # overrides on top of the market version, see runtime/market/simulation.py
        "validation_timeout": 10,
        "timeout": 1800,
    }
    _rounds_executed: int = 0
    _tournament_seed: str | None = None

    def _multi_spec(self):
        params = market_params(self._game_arg("market"), self._game_arg("market_params"))
        return MarketSpec(params) if "symbols" in params else None

    @property
    def image_name(self):
        if self._game_arg("information_mode") == "market":
            from codeclash.arenas.marketclash.public.service import image_tag

            return image_tag()
        spec = self._multi_spec()
        return image_for_params(spec.params) if spec else super().image_name

    def build_image(self):
        if self._game_arg("information_mode") == "market":
            from codeclash.arenas.marketclash.public.service import build_image

            with CodeArena._build_lock:
                build_image()
            return
        if self.image_name == LEGACY_MULTI_IMAGE:
            result = subprocess.run(["docker", "image", "inspect", LEGACY_MULTI_IMAGE], capture_output=True)
            if result.returncode:
                raise RuntimeError(
                    "Restore the frozen multi-v1 image from experiment archives; do not rebuild it with new source"
                )
            return
        if self._multi_spec():
            from codeclash.arenas.marketclash.images import build_multi_image

            with CodeArena._build_lock:
                build_multi_image()
            return
        super().build_image()

    def __init__(self, config, **kwargs):
        mode = config["game"].get("information_mode", "market")
        if mode not in ("market", "full"):
            raise ValueError("information_mode must be market or full")
        if mode == "market" and config.get("tournament", {}).get("transparent", False):
            raise ValueError("market information mode uses private codebases; transparent requires full mode")
        params = market_params(config["game"].get("market", "v2"), config["game"].get("market_params"))
        if "symbols" in params:
            if mode == "market" and image_for_params(params) == LEGACY_MULTI_IMAGE:
                raise ValueError("Historical multi-v1 requires information_mode=full and its frozen image")
            MarketSpec(params)
            self.description = (Path(__file__).parent / "runtime/multi/README.md").read_text()
        super().__init__(config, **kwargs)
        self._metadata["information_mode"] = mode
        if mode == "market":
            from codeclash.arenas.marketclash.public.workspace import rules_for, rules_text

            self.description = rules_text(rules_for(self))

    def _game_arg(self, key: str):
        return getattr(self, "game_config", {}).get(key, self.default_args[key])

    def get_environment(self, branch_name: str | None = None):
        if self._game_arg("information_mode") == "market":
            from codeclash.arenas.marketclash.public.workspace import create_environment

            return create_environment(self, branch_name)
        environment = super().get_environment(branch_name)
        # The image ships the default market's parameters. Another market's are committed before any
        # agent turn, so agents test locally in the market they are scored in, and the file belongs to
        # the starting codebase rather than to an agent's changes.
        params = market_params(self._game_arg("market"), self._game_arg("market_params"))
        cmd = (
            f"printf '%s' {shlex.quote(market_file(params))} > {MARKET_FILE} && git add {MARKET_FILE}"
            " && (git diff --cached --quiet || git commit -q -m 'Tournament market')"
        )
        if "symbols" in params:
            cmd += (
                " && cp multi/README.md README.md && cp multi/trader.py trader.py"
                " && git add README.md trader.py && git commit -q -m 'Multi-asset workspace'"
            )
        cmd += (
            " && mkdir -p docs && cp README.md docs/rules.md && git add docs/rules.md"
            " && (git diff --cached --quiet || git commit -q -m 'Market rules')"
        )
        assert_zero_exit_code(environment.execute(cmd), logger=self.logger)
        return environment

    def feedback_dir(self, round_num: int, player_name: str) -> Path:
        if self._game_arg("information_mode") == "full":
            return super().feedback_dir(round_num, player_name)
        from codeclash.arenas.marketclash.public.feedback import write_feedback
        from codeclash.arenas.marketclash.public.workspace import rules_for

        return write_feedback(
            self.log_round(round_num),
            self.log_local / "feedback" / str(round_num) / player_name,
            player_name,
            rules_for(self),
        )

    def copy_logs_from_env(self, round_num: int) -> None:
        if self._game_arg("information_mode") == "full":
            super().copy_logs_from_env(round_num)
            return
        import shutil

        destination = self.log_round(round_num)
        destination.mkdir(parents=True, exist_ok=True)
        for path in self._pending_round_output.iterdir():
            shutil.move(str(path), destination / path.name)
        self._pending_round_output.rmdir()

    def end(self, cleanup: bool = False):
        if hasattr(self, "_public_service"):
            self._public_service.close()
        super().end(cleanup)

    def _get_tournament_seed(self) -> str:
        if self._tournament_seed is None:
            configured = self._game_arg("seed")
            self._tournament_seed = str(configured) if configured is not None else secrets.token_hex(16)
            self.logger.info(f"Tournament seed (host-side only): {self._tournament_seed}")
        return self._tournament_seed

    def validate_code(self, agent: Player) -> tuple[bool, str | None]:
        quoted_submission = shlex.quote(self.submission)
        file_check = agent.environment.execute(f"test -f {quoted_submission} && echo exists")
        if "exists" not in file_check["output"]:
            return False, f"Submission file `{self.submission}` not found in the workspace root"

        content = agent.environment.execute(f"cat {quoted_submission}")["output"]
        if not content.strip():
            return False, f"`{self.submission}` is empty"

        syntax_check = agent.environment.execute(f"python -m py_compile {quoted_submission}")
        if syntax_check["returncode"] != 0:
            return False, f"Python syntax error in `{self.submission}`:\n{syntax_check['output']}"

        spec = self._multi_spec()
        observation = spec.validation_observation(self._game_arg("n_steps")) if spec else VALIDATION_OBSERVATION
        validation_timeout = int(self._game_arg("validation_timeout"))
        try:
            import_check = agent.environment.execute(
                "python - <<'PY'\n"
                "import importlib.util\n"
                f"spec = importlib.util.spec_from_file_location('submission_trader', {self.submission!r})\n"
                "module = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(module)\n"
                "assert hasattr(module, 'on_step'), 'on_step function not found'\n"
                "assert callable(module.on_step), 'on_step must be callable'\n"
                f"result = module.on_step({observation!r})\n"
                "assert result is None or isinstance(result, (list, dict)), "
                "'on_step must return a list of actions, a dict or None'\n"
                "PY",
                timeout=validation_timeout,
            )
        except subprocess.TimeoutExpired:
            return False, f"`on_step` validation exceeded {validation_timeout}s timeout"
        if import_check["returncode"] != 0:
            return False, f"Could not import or call `on_step` from `{self.submission}`:\n{import_check['output']}"

        return True, None

    def execute_round(self, agents: list[Player]) -> None:
        seed = round_seed(self._get_tournament_seed(), self._rounds_executed)
        self._rounds_executed += 1
        self.logger.info(f"Round seed: {seed}")
        if self._game_arg("information_mode") == "market":
            from codeclash.arenas.marketclash.public.service import execute
            from codeclash.arenas.marketclash.public.workspace import execution_config

            self._pending_round_output = self.log_local / "market-executions" / f"round-{self._rounds_executed}"
            submissions = {a.name: (self.environment.container_id, f"/{a.name}", self.submission) for a in agents}
            execute(
                execution_config(self),
                submissions,
                self._pending_round_output,
                seed=seed,
                sims=self.game_config["sims_per_round"],
                image=self.environment.config.image,
            )
            return
        assert_zero_exit_code(
            self.environment.execute(f"umask 077 && printf '%d' {seed} > {SEED_FILE}"), logger=self.logger
        )

        agent_args = []
        for agent in agents:
            agent_args.extend(["--agent", f"{agent.name}=/{agent.name}/{self.submission}"])

        cmd = [
            "python",
            "run_market.py",
            "--sims",
            str(self.game_config["sims_per_round"]),
            "--steps",
            str(self._game_arg("n_steps")),
            "--seed-file",
            SEED_FILE,
            "--isolate-bots",
            "--decision-timeout",
            str(self._game_arg("decision_timeout")),
            "--max-policy-errors",
            str(self._game_arg("max_policy_errors")),
            "--memory-mb",
            str(self._game_arg("memory_mb")),
            "--background",
            str(self._game_arg("background")),
            "--mark",
            str(self._game_arg("mark")),
            "--output",
            str(self.log_env / RESULTS_JSON),
            *agent_args,
        ]
        if self._game_arg("reveal_fundamental"):
            cmd.append("--reveal-fundamental")
        # Always explicit: without it the runner falls back to the workspace's market_params.json.
        params = market_params(self._game_arg("market"), self._game_arg("market_params"))
        cmd += ["--market-params", json.dumps(params, sort_keys=True)]
        full_cmd = " ".join(shlex.quote(part) for part in cmd)
        self.logger.info(f"Running game: {full_cmd}")
        try:
            response = self.environment.execute(full_cmd, timeout=int(self._game_arg("timeout")))
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("MarketClash round timed out") from exc
        assert_zero_exit_code(response, logger=self.logger)

    def get_results(self, agents: list[Player], round_num: int, stats: RoundStats):
        result_file = self.log_round(round_num) / RESULTS_JSON
        if not result_file.exists():
            self.logger.error(f"Missing result file: {result_file}")
            stats.winner = RESULT_TIE
            for agent in agents:
                stats.scores[agent.name] = CRASH_SCORE
                stats.player_stats[agent.name].score = CRASH_SCORE
                stats.details.append(
                    json.dumps(
                        {
                            "player": agent.name,
                            "score": CRASH_SCORE,
                            "status": "error",
                            "error": f"missing MarketClash result file: {result_file}",
                        },
                        sort_keys=True,
                    )
                )
            return

        with open(result_file) as f:
            result = json.load(f)

        scores = {agent.name: 0.0 for agent in agents}
        for player, score in result.get("average_scores", {}).items():
            if player in scores:
                scores[player] = float(score)

        stats.scores = scores
        stats.details = result.get("details", [])
        for player, score in scores.items():
            stats.player_stats[player].score = score

        if not scores:
            stats.winner = RESULT_TIE
            return

        top_score = max(scores.values())
        winners = [player for player, score in scores.items() if score == top_score]
        stats.winner = winners[0] if len(winners) == 1 else RESULT_TIE
