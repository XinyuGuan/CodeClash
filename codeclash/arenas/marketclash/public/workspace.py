"""Prepare public developer workspaces using normal CodeClash Docker environments."""

import json
import shlex
import tempfile
from pathlib import Path

from codeclash import REPO_DIR
from codeclash.arenas.marketclash.public.feedback import public_rules
from codeclash.arenas.marketclash.public.service import TestService, build_image
from codeclash.utils.environment import ClashDockerEnvironment, assert_zero_exit_code


def execution_config(arena):
    from codeclash.arenas.marketclash.marketclash import market_params

    fields = (
        "decision_timeout",
        "max_policy_errors",
        "memory_mb",
        "background",
        "mark",
        "timeout",
        "reveal_fundamental",
    )
    return {
        **{k: arena._game_arg(k) for k in fields},
        "steps": arena._game_arg("n_steps"),
        "market_params": market_params(arena._game_arg("market"), arena._game_arg("market_params")),
    }


def rules_for(arena):
    config = execution_config(arena)
    return public_rules(
        config["market_params"],
        **{k: config[k] for k in ("steps", "mark", "decision_timeout", "max_policy_errors", "memory_mb")},
    )


DESCRIPTION = """MarketClash is a competitive trading arena. Your program trades assets against other submitted
programs and background traders. Implement on_step(observation) in trader.py. The round score is
mean daily profit: closing cash plus inventory valued at the configured settlement prices.

README.md, docs/rules.md and market_rules.json document the trading rules, assets, conversion
relationships, fees, position limits and settlement method. Development tests are available
through `market-test trader.py`; README.md describes its usage and test participants.
"""


def rules_text(rules):
    return """# MarketClash public trading workspace

Edit `trader.py`, implementing `on_step(obs) -> list[dict]`. Helpers and module state are allowed.
Read `market_rules.json` for the assets, conversion baskets, fees, limits, trading-day length,
execution limits and settlement rule. All players receive the same public market information.
Prices and cash use integer ticks (100 ticks = $1); scores are reported in dollars.
Each day starts with zero cash and positions. Negative cash and short positions are permitted.

## Trading

Each asset has a price-time-priority order book. All programs receive a start-of-step snapshot,
then participants act in randomly ordered turns. Your actions execute in list order. Liquidity
may be consumed before your turn; buy/convert/sell is not an atomic transaction. Self-trades are prevented.

Observations contain step, n_steps, cash, limits and your account's positions, open_orders and fills.
Public fields are best_bid, best_ask, bids, asks (top five price/quantity levels), last_price and
previous-step trades (price, quantity, aggressor side). Missing best prices are null.
In a multi-asset market, per-asset fields are under symbols[asset]; top-level conversions, rejects
and conversion_fills are also provided. In a single-asset market, the fields are top-level.

Actions: {"type":"limit","side":"buy","price":9990,"qty":1},
{"type":"market","side":"sell","qty":1}, {"type":"cancel","order_id":17},
or {"type":"cancel_all"}. Multi-asset orders add "symbol"; cancel_all may select one symbol.
Limit orders may set "ioc":true. Quantities are positive integers. Cancellation of an order
already filled may be rejected normally. Multi-asset rejection feedback describes your previous step.

Multi-asset conversion: {"type":"convert","symbol":"B","side":"buy","qty":1}.
Buy receives target shares and gives the declared basket; sell reverses it. The fixed fee is
charged once per successful request. Short positions and borrowed conversion inputs are permitted.
Each asset must satisfy position + pending buys <= limit and position - pending sells >= -limit.
Failed conversion changes no accounts. max_order_qty applies to orders; max_orders_per_step
and max_open_orders apply across assets. Cancels and conversions count toward the step budget.

## Development tests

Run `market-test trader.py --sims 2 --output local-test`. The service tests your workspace against
background traders in the configured market, with fresh development days. This does not include
the other coding agents' programs; formal rounds include their submissions. Helpers are copied
with your program. Python module state resets each day; workspace files persist within a test/match.
Trading processes are isolated from the market engine. Test feedback includes public observations,
trades, fills, scores and your program's print/debug output. Exact generation parameters are server-side.

## Settlement and feedback

The score is mean daily cash plus inventory at the declared closing marks. The existing
fundamental mode settles at rounded simulated terminal values. ETF fundamental marks are the
weighted sum of the components' rounded marks. Last uses the last trade, or the fundamental mark
if there was no trade. Mid uses the maintained reference midpoint: it updates when the bid/ask
spread is at most 30 ticks and starts at the day's initial reference value.
Terminal marks and your own results are public.
This disclosure does not change the valuation formula. Intraday hidden value paths are not returned.

Formal feedback under /logs/rounds contains public market histories, your own fills, closing account and program diagnostics,
and the competition's round scores/winner. It excludes other accounts, internal parameters and seeds.
Past development conversations remain in /logs/edits. Use normal CodeClash submission when ready.
"""


def create_environment(arena, branch_name):
    with arena._build_lock:
        image = build_image()
    run_args = [] if arena._keep_containers else ["--rm"]
    exchange = None
    if branch_name is not None:
        if not hasattr(arena, "_public_service"):
            base = REPO_DIR / "logs/.market-service"
            base.mkdir(parents=True, exist_ok=True)
            arena._public_exchange_root = Path(tempfile.mkdtemp(prefix="session-", dir=base))
            arena._public_service = TestService(
                execution_config(arena), rules_for(arena), arena.log_local / "development-tests", image
            )
        exchange = Path(tempfile.mkdtemp(prefix="player-", dir=arena._public_exchange_root))
        run_args.extend(["--mount", f"type=bind,src={exchange},dst=/market-service"])
    environment = ClashDockerEnvironment(
        image=image,
        cwd="/workspace",
        env={"PAGER": "cat", "MANPAGER": "cat", "LESS": "-R", "PIP_PROGRESS_BAR": "off", "TQDM_DISABLE": "1"},
        container_timeout="48h",
        logger=arena.logger,
        run_args=run_args,
    )
    branch = branch_name or arena.game_id
    rules = rules_for(arena)
    runtime = Path(__file__).resolve().parents[1] / "runtime"
    starter = runtime / ("multi/trader.py" if rules["multi_asset"] else "trader.py")
    files = {
        "README.md": rules_text(rules),
        "docs/rules.md": rules_text(rules),
        "market_rules.json": json.dumps(rules, indent=2) + "\n",
        "trader.py": starter.read_text(),
    }
    commands = [
        f"git checkout -b {shlex.quote(branch)}",
        "mkdir -p docs",
        'git config --global user.email "player@codeclash.com"',
        'git config --global user.name "Player"',
        "git config --global commit.gpgsign false",
    ]
    commands.extend(f"printf '%s' {shlex.quote(content)} > {shlex.quote(name)}" for name, content in files.items())
    commands.append("git add . && git commit -q -m 'Public market rules and starter'")
    for command in commands:
        assert_zero_exit_code(environment.execute(command), logger=arena.logger)
    if exchange is not None:
        player = branch_name.removeprefix(arena.game_id + ".")
        arena._public_service.register(exchange, environment, player)
    return environment
