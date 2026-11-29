"""Trusted MarketClash runner: simulates trading days with the submitted bots.

Example (from the workspace root):

    python run_market.py --agent me=trader.py --agent rival=trader.py --sims 2 --output /tmp/mc/results.json
"""

import argparse
import contextlib
import hashlib
import json
import os
import random
import statistics
import sys
from pathlib import Path

from market.background import DEFAULT_BACKGROUND
from market.multi_asset import MultiAssetTradingDay
from market.sandbox import PolicyController
from market.simulation import DEFAULT_LIMITS, MARK_MODES, TradingDay
from multi_asset_spec import MarketSpec

SUMMARY_SAMPLE_LIMIT = 5
DEFAULT_MARKET_PARAMS = Path(__file__).resolve().parent / "market_params.json"
"""The parameters of the arena's market. The runner simulates that market unless --market-params is given."""
BOT_UID_BASE = 60_000
"""As root (inside Docker) each bot runs as its own user, so bots cannot signal or inspect each other."""


def parse_agents(values: list[str]) -> dict[str, str]:
    agents: dict[str, str] = {}
    for value in values:
        name, sep, path = value.partition("=")
        if not sep or not name or not path:
            raise SystemExit(f"--agent expects NAME=PATH, got {value!r}")
        if name in agents:
            raise SystemExit(f"Duplicate agent name {name!r}")
        agents[name] = path
    return agents


def summarize(days: list[dict]) -> dict:
    if days and isinstance(days[0]["final_position"], dict):
        symbols = days[0]["final_position"]
        summary = summarize([{**d, "final_position": 0} for d in days])
        summary["mean_abs_final_position"] = {
            s: round(statistics.fmean(abs(d["final_position"][s]) for d in days), 2) for s in symbols
        }
        summary["conversions"] = sum(d["conversions"] for d in days)
        summary["conversion_fees"] = round(sum(d["conversion_fees"] for d in days), 2)
        return summary
    pnls = [d["pnl"] for d in days]
    mean = statistics.fmean(pnls) if pnls else 0.0
    std = statistics.pstdev(pnls) if len(pnls) > 1 else 0.0
    summary = {
        "mean_pnl": round(mean, 2),
        "std_pnl": round(std, 2),
        "sharpe": round(mean / std, 3) if std > 0 else 0.0,
        "pnl_by_day": pnls,
        "mean_max_drawdown": round(statistics.fmean(d["max_drawdown"] for d in days), 2) if days else 0.0,
        "mean_abs_final_position": round(statistics.fmean(abs(d["final_position"]) for d in days), 2) if days else 0.0,
        "days_disabled": sum(d["disabled"] for d in days),
    }
    for key in (
        "orders",
        "rejected",
        "fills",
        "volume",
        "stp_intercepts",
        "decisions",
        "timeouts",
        "skipped_steps",
        "errors",
    ):
        summary[key] = sum(d[key] for d in days)
    for key in ("error_samples", "reject_samples"):
        summary[key] = [s for d in days for s in d[key]][:SUMMARY_SAMPLE_LIMIT]
    return summary


def main(argv: list[str] | None = None, *, opportunity_probe=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", action="append", default=[], help="NAME=PATH to a trader.py (repeatable)")
    parser.add_argument("--sims", type=int, default=3, help="Number of simulated trading days")
    parser.add_argument("--steps", type=int, default=1000, help="Steps per trading day")
    seed_group = parser.add_mutually_exclusive_group()
    seed_group.add_argument("--seed", type=int, default=0, help="Seed of day 0; day i uses seed + i")
    seed_group.add_argument("--seed-file", help="Read --seed from this file (keeps it off the command line)")
    seed_group.add_argument("--day-seeds-file", help="JSON list of explicit day seeds (trusted caller only)")
    parser.add_argument("--rng-mode", choices=("legacy", "keyed_v1"), default=None)
    parser.add_argument("--audit", action="store_true", help="Include host-side integer account audit")
    parser.add_argument(
        "--isolate-bots",
        action="store_true",
        help="As root, make each bot's directory private to its user during the run (used by the arena)",
    )
    parser.add_argument("--decision-timeout", type=float, default=0.05, help="Seconds per on_step call")
    parser.add_argument("--max-policy-errors", type=int, default=25, help="Errors before a bot is disabled")
    parser.add_argument("--memory-mb", type=int, default=1024, help="Address-space limit per bot (Linux only)")
    parser.add_argument("--background", default=DEFAULT_BACKGROUND, help="Background traders, e.g. noise=10,mm=2")
    parser.add_argument("--mark", choices=MARK_MODES, default="fundamental", help="Closing price for inventory")
    parser.add_argument("--reveal-fundamental", action="store_true", help="Write the fundamental path to day logs")
    parser.add_argument(
        "--market-params",
        default=None,
        help="JSON (or @path to a JSON file) with keyword arguments: "
        '{"fundamental": {...}, "activity": {...}, "traders": {"mm": {...}, ...}}. '
        "Default: market_params.json next to this file, the arena's market",
    )
    parser.add_argument("--output", required=True, help="Path of the results JSON")
    parser.add_argument("--log-dir", default=None, help="Directory for per-day logs (default: <output dir>/days)")
    args = parser.parse_args(argv)

    agents = parse_agents(args.agent)
    if not agents:
        parser.error("at least one --agent is required")
    if args.seed_file:
        args.seed = int(Path(args.seed_file).read_text().strip())
    args.day_seeds = None
    if args.day_seeds_file:
        args.day_seeds = json.loads(Path(args.day_seeds_file).read_text())
        if (
            not isinstance(args.day_seeds, list)
            or not args.day_seeds
            or any(type(s) is not int for s in args.day_seeds)
        ):
            parser.error("day-seeds-file must contain a nonempty list of integers")
        args.sims = len(args.day_seeds)
    market_params = args.market_params
    if market_params is None:
        market_params = f"@{DEFAULT_MARKET_PARAMS}" if DEFAULT_MARKET_PARAMS.exists() else "{}"
    args.market_params = json.loads(
        Path(market_params[1:]).read_text() if market_params.startswith("@") else market_params
    )
    multi = "symbols" in args.market_params
    if multi:
        MarketSpec(args.market_params)
    args.rng_mode = args.rng_mode or ("keyed_v1" if multi else "legacy")
    if multi and args.rng_mode != "keyed_v1":
        parser.error("multi-asset markets require --rng-mode keyed_v1")
    output = Path(args.output)
    log_dir = Path(args.log_dir) if args.log_dir else output.parent / "days"
    log_dir.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Bots run as another user. While the round is played they must not read earlier days' logs, whose day
    # seeds would let a bot replay the remaining days with the simulator in its own directory.
    private = {d: d.stat().st_mode & 0o777 for d in {output.parent, log_dir}}
    for d in private:
        d.chmod(0o700)
    uids = bot_uids(agents)
    try:
        with private_bot_dirs(agents, uids) if args.isolate_bots else contextlib.nullcontext():
            return _run(args, agents, output, log_dir, uids, opportunity_probe=opportunity_probe)
    finally:
        for d, mode in private.items():
            d.chmod(mode)


def bot_uids(agents: dict[str, str]) -> dict[str, int]:
    """Each bot runs as its own user (when the runner is root), so bots cannot signal or inspect each other."""
    return {name: BOT_UID_BASE + i for i, name in enumerate(sorted(agents))}


@contextlib.contextmanager
def private_bot_dirs(agents: dict[str, str], uids: dict[str, int]):
    """As root, make each bot's directory private to its uid while the round runs, then restore it.

    Ownership is changed with lchown and symlinks are never followed, so a submitted symlink cannot hand a
    bot ownership of files outside its directory.
    """
    dirs = {name: Path(path).parent for name, path in agents.items()}
    if os.getuid() != 0 or len(set(dirs.values())) < len(dirs) or any(d.is_symlink() for d in dirs.values()):
        yield
        return
    owners: list[tuple[Path, int, int]] = []
    modes = {directory: directory.stat().st_mode & 0o7777 for directory in dirs.values()}
    try:
        for name, directory in dirs.items():
            for root, subdirs, files in os.walk(directory):
                for entry in (Path(root), *(Path(root, e) for e in subdirs + files)):
                    st = entry.lstat()
                    owners.append((entry, st.st_uid, st.st_gid))
                    os.lchown(entry, uids[name], uids[name])
            directory.chmod(0o700)
        yield
    finally:
        for entry, uid, gid in owners:
            with contextlib.suppress(FileNotFoundError):
                os.lchown(entry, uid, gid)
        for directory, mode in modes.items():
            directory.chmod(mode)


def bot_seed(day_seed: int) -> int:
    """RNG seed handed to the bot processes. A bot can read it, so it must not reveal the day's seed."""
    return int.from_bytes(hashlib.sha256(f"{day_seed}:bot".encode()).digest()[:4], "big")


def _run(
    args: argparse.Namespace,
    agents: dict[str, str],
    output: Path,
    log_dir: Path,
    uids: dict[str, int],
    *,
    opportunity_probe=None,
) -> int:
    days_by_player: dict[str, list[dict]] = {name: [] for name in agents}
    for day_idx in range(args.sims):
        seed = args.day_seeds[day_idx] if args.day_seeds is not None else args.seed + day_idx
        # Bot processes start one after another and the day begins once the last one is ready; under CPU
        # load the newest process is the most likely to miss early deadlines, so the start order varies.
        spawn_order = sorted(agents)
        random.Random(f"{seed}:spawn").shuffle(spawn_order)
        # Every bot gets the same RNG seed for a given day (common random numbers).
        controllers = {
            name: PolicyController(
                name,
                agents[name],
                seed=bot_seed(seed),
                timeout=args.decision_timeout,
                max_errors=args.max_policy_errors,
                memory_mb=args.memory_mb,
                uid=uids[name],
            )
            for name in spawn_order
        }
        try:
            day_type = MultiAssetTradingDay if "symbols" in args.market_params else TradingDay
            extra = {"opportunity_probe": opportunity_probe} if day_type is MultiAssetTradingDay else {}
            day = day_type(
                controllers,
                seed=seed,
                n_steps=args.steps,
                background_spec=args.background,
                mark=args.mark,
                reveal_fundamental=args.reveal_fundamental,
                market_params=args.market_params,
                rng_mode=args.rng_mode,
                audit=args.audit,
                **extra,
            ).run()
        finally:
            for controller in controllers.values():
                controller.close()
        (log_dir / f"day_{day_idx}.json").write_text(json.dumps(day))
        for name in agents:
            days_by_player[name].append(day["bots"][name])
        pnl_line = ", ".join(f"{name}={day['bots'][name]['pnl']:+.2f}" for name in sorted(agents))
        print(f"day {day_idx} (seed {seed}): {pnl_line}", flush=True)

    players = {name: summarize(days) for name, days in days_by_player.items()}
    details = []
    for name, summary in sorted(players.items()):
        brief = {k: v for k, v in summary.items() if k not in ("pnl_by_day", "error_samples", "reject_samples")}
        details.append(json.dumps({"player": name, **brief}, sort_keys=True))
    result = {
        "config": {
            "sims": args.sims,
            "steps": args.steps,
            "seed": args.seed,
            "decision_timeout": args.decision_timeout,
            "max_policy_errors": args.max_policy_errors,
            "background": args.background,
            "mark": args.mark,
            "market_params": args.market_params,
            "limits": MarketSpec(args.market_params).limits if "symbols" in args.market_params else DEFAULT_LIMITS,
        },
        "players": players,
        "average_scores": {name: summary["mean_pnl"] for name, summary in players.items()},
        "details": details,
    }
    if args.rng_mode != "legacy" or args.audit or args.day_seeds is not None:
        result["config"].update(rng_mode=args.rng_mode, audit=args.audit, day_seeds=args.day_seeds)
    output.write_text(json.dumps(result, indent=2))
    print("FINAL_RESULTS")
    for name, summary in sorted(players.items(), key=lambda kv: -kv[1]["mean_pnl"]):
        print(f"{name}: mean_pnl={summary['mean_pnl']:+.2f} std={summary['std_pnl']:.2f} errors={summary['errors']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
