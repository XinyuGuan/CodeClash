"""Trusted host entrypoint. Market runtime files are unchanged."""

import json
import sys
from pathlib import Path


def main():
    runtime = Path(__file__).resolve().parents[1] / "runtime"
    sys.path.insert(0, str(runtime))
    import run_market

    from codeclash.arenas.marketclash.public.execution import ContainerPolicyController

    job = json.loads(Path(sys.argv[1]).read_text())
    ContainerPolicyController.containers = job["containers"]
    ContainerPolicyController.diagnostic_root = str(Path(job["output"]).parent / "diagnostics")
    run_market.PolicyController = ContainerPolicyController

    def record_closing_accounts(day_class):
        class RecordedDay(day_class):
            days_recorded = 0

            def run(self):
                result = super().run()
                # Record final own-account observations, including fills from the last step.
                accounts = {}
                for player in self.bots:
                    closing = self.observation(player, self._step_trades)
                    closing["step"] = self.n_steps
                    fills = self.fill_log[player] if hasattr(self, "fill_log") else self._bot_fill_log[player]
                    accounts[player] = {"closing_observation": closing, "fill_log": fills}
                path = Path(job["output"]).parent / "closing_accounts" / f"day_{self.days_recorded}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(accounts))
                type(self).days_recorded += 1
                return result

        return RecordedDay

    run_market.TradingDay = record_closing_accounts(run_market.TradingDay)
    run_market.MultiAssetTradingDay = record_closing_accounts(run_market.MultiAssetTradingDay)
    argv = [
        "--sims",
        str(job["sims"]),
        "--steps",
        str(job["steps"]),
        "--seed",
        str(job["seed"]),
        "--decision-timeout",
        str(job["decision_timeout"]),
        "--max-policy-errors",
        str(job["max_policy_errors"]),
        "--memory-mb",
        str(job["memory_mb"]),
        "--background",
        job["background"],
        "--mark",
        job["mark"],
        "--market-params",
        json.dumps(job["market_params"]),
        "--output",
        job["output"],
    ]
    for name, program in job["programs"].items():
        argv.extend(["--agent", f"{name}={program}"])
    if job.get("reveal_fundamental"):
        argv.append("--reveal-fundamental")
    return run_market.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
