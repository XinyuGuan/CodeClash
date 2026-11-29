"""Body of an offline model's terminal action, executed inside its real container."""

import json
import os
import subprocess
from pathlib import Path

actor = __ACTOR__  # noqa: F821 - the offline fixture substitutes this before execution.
marker = Path("native-round.txt")
round_number = int(marker.read_text()) + 1 if marker.exists() else 1
assert Path("run_market.py").is_file()
assert Path("market/orderbook.py").is_file()
assert Path("README.md").read_text()
assert Path("docs/rules.md").read_text() == Path("README.md").read_text()
params = json.loads(Path("market_params.json").read_text())
feedback = Path(f"/logs/rounds/{round_number - 1}/market_results.json")
assert feedback.is_file(), str(feedback)
assert "players" in json.loads(feedback.read_text())
history = Path(f"/logs/edits/{actor}_r1.traj.json")
temporary = Path(f"/tmp/native-persistence-{actor}")
if round_number == 1:
    assert not history.exists()
    temporary.write_text("kept across rounds")
else:
    assert temporary.read_text() == "kept across rounds"
    previous = json.loads(history.read_text())
    assert previous["info"]["exit_status"] == "Submitted"
    assert "NATIVE_DEV_CHECK_OK" in history.read_text()
    assert all(p.name.startswith(actor + "_") for p in Path("/logs/edits").glob("*.traj.json"))

policy = '''def on_step(obs):
    if obs["step"] % 7:
        return []
    if "symbols" in obs:
        symbol = sorted(obs["symbols"])[0]
        account = obs["symbols"][symbol]
        if account["position"] < obs["limits"]["max_position"][symbol]:
            return [{"type": "market", "symbol": symbol, "side": "buy", "qty": 1}]
    elif obs["position"] < obs["limits"]["max_position"]:
        return [{"type": "market", "side": "buy", "qty": 1}]
    return []
'''
Path("trader.py").write_text(policy)
output = Path(f"local-tests/round-{round_number}/results.json")
subprocess.run(
    ["python", "run_market.py", "--agent", "self=trader.py", "--sims", "1",
     "--steps", "12", "--seed", "17", "--decision-timeout", "0.5",
     "--output", str(output)],
    check=True, capture_output=True, text=True, timeout=20,
)
local = json.loads(output.read_text())
assert local["players"]["self"]["decisions"] == 12
assert local["players"]["self"]["errors"] == 0
assert local["config"]["market_params"] == params
# Deliberate bad submission after a successful local test: native PvP must reject it.
if actor == "p3" and round_number == 1:
    Path("trader.py").write_text("def on_step(:\n")
marker.write_text(str(round_number))
receipt = {
    "actor": actor, "round": round_number, "hostname": os.environ["HOSTNAME"],
    "local_decisions": local["players"]["self"]["decisions"],
    "local_test_passed": True, "previous_feedback_read": True,
    "own_history_read": round_number == 2,
    "outside_workspace_persisted": round_number == 2,
    "deliberate_invalid_submission": actor == "p3" and round_number == 1,
}
Path(f"native-check-round-{round_number}.json").write_text(json.dumps(receipt))
print("NATIVE_DEV_CHECK_OK " + json.dumps(receipt))
