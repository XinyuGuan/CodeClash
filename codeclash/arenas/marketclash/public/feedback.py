"""Market-owned public rules and per-player feedback; raw results stay on the host."""

import copy
import json
from pathlib import Path

from codeclash.arenas.marketclash.runtime.multi_asset_spec import MarketSpec

SUMMARY_FIELDS = {
    "mean_pnl",
    "std_pnl",
    "sharpe",
    "pnl_by_day",
    "mean_max_drawdown",
    "mean_abs_final_position",
    "days_disabled",
    "orders",
    "rejected",
    "fills",
    "volume",
    "stp_intercepts",
    "decisions",
    "timeouts",
    "skipped_steps",
    "errors",
    "error_samples",
    "reject_samples",
    "conversions",
    "conversion_fees",
}
ACCOUNT_FIELDS = {
    "pnl",
    "final_position",
    "max_drawdown",
    "orders",
    "rejected",
    "fills",
    "volume",
    "stp_intercepts",
    "decisions",
    "timeouts",
    "skipped_steps",
    "errors",
    "disabled",
    "error_samples",
    "reject_samples",
    "equity_curve",
    "fill_log",
    "conversions",
    "conversion_fees",
}


def select(data, fields):
    return {k: copy.deepcopy(data[k]) for k in sorted(fields) if k in data}


def public_rules(params, *, steps, mark, decision_timeout, max_policy_errors, memory_mb):
    if "symbols" in params:
        spec = MarketSpec(params)
        symbols, conversions, limits = list(spec.symbols), list(spec.conversions.values()), spec.limits
    else:
        symbols, conversions = ["asset"], []
        limits = {"max_position": 50, "max_order_qty": 10, "max_orders_per_step": 10, "max_open_orders": 20}
    return {
        "schema": "market-rules-v1",
        "symbols": symbols,
        "multi_asset": "symbols" in params,
        "conversions": copy.deepcopy(conversions),
        "limits": copy.deepcopy(limits),
        "steps": steps,
        "mark": mark,
        "ticks_per_dollar": 100,
        "book_depth": 5,
        "decision_timeout": decision_timeout,
        "max_policy_errors": max_policy_errors,
        "memory_mb": memory_mb,
        "score": "mean daily cash plus inventory at the declared closing marks",
        "competition_feedback": "all submitted players' round scores and winner; individual accounts remain private",
        "development_test": "your submitted program against background traders, with fresh development days",
    }


def write_feedback(raw: Path, destination: Path, player: str, rules: dict):
    """Construct from allowed fields, never copy/filter an entire raw log tree."""
    destination.mkdir(parents=True, exist_ok=True)
    result_path = raw / "market_results.json"
    result = json.loads(result_path.read_text()) if result_path.exists() else {}
    summary = select(result.get("players", {}).get(player, {}), SUMMARY_FIELDS)
    public = {
        "schema": "market-feedback-v1",
        "rules": rules,
        "player": player,
        "players": {player: summary},
        "average_scores": result.get("average_scores", {}),
    }
    native = raw / "results.json"
    if native.exists():
        stats = json.loads(native.read_text())
        public["competition"] = select(stats, {"round_num", "winner", "scores"})
        public["submission"] = select(
            stats.get("player_stats", {}).get(player, {}), {"valid_submit", "invalid_reason", "score"}
        )
    (destination / "market_results.json").write_text(json.dumps(public, indent=2) + "\n")
    for path in sorted((raw / "days").glob("day_*.json")):
        day = json.loads(path.read_text())
        visible = select(day, {"n_steps", "mark", "mark_price", "prices", "trades"})
        visible["bots"] = {player: select(day.get("bots", {}).get(player, {}), ACCOUNT_FIELDS)}
        closing_path = raw / "closing_accounts" / path.name
        if closing_path.exists():
            closing = json.loads(closing_path.read_text()).get(player, {})
            visible["closing_observation"] = closing.get("closing_observation")
            visible["bots"][player]["fill_log"] = closing.get("fill_log", [])
        for key in ("conversions", "rejects"):
            visible[key] = [e for e in day.get(key, []) if e.get("participant") == player]
        out = destination / "days" / path.name
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(visible) + "\n")
    for path in sorted((raw / "diagnostics" / player).glob("day_*.txt")):
        target = destination / "diagnostics" / path.name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(path.read_bytes())
    return destination
