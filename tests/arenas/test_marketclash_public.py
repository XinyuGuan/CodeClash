"""Public information contract and real native development with zero model calls."""

import json
import os
import subprocess
import tarfile
from types import SimpleNamespace

import pytest
import requests
import yaml
from minisweagent.models.test_models import make_output

from codeclash import REPO_DIR
from codeclash.arenas.arena import CodeArena
from codeclash.arenas.marketclash.marketclash import MarketClashArena, market_params
from codeclash.arenas.marketclash.public.feedback import public_rules, write_feedback
from codeclash.arenas.marketclash.public.service import TestService
from codeclash.tournaments.pvp import PvpTournament


def rules():
    return public_rules(
        market_params("multi-s5-v2"),
        steps=30,
        mark="fundamental",
        decision_timeout=0.5,
        max_policy_errors=25,
        memory_mb=1024,
    )


def test_public_rules_expose_contract_without_generator_parameters():
    actual = rules()
    assert actual["symbols"] == ["A", "B", "C1", "C2", "C3"]
    assert actual["conversions"][0]["fee"] == 10
    assert actual["limits"]["max_position"]["A"] == 30
    assert actual["mark"] == "fundamental"
    encoded = json.dumps(actual)
    for field in ("belief_impact", "flow_persistence", "kappa", "sigma", "noise=", "same_value_as", "seed"):
        assert field not in encoded


def test_feedback_keeps_own_account_and_competition_scores_only(tmp_path):
    raw = tmp_path / "raw"
    (raw / "days").mkdir(parents=True)
    (raw / "market_results.json").write_text(
        json.dumps(
            {
                "config": {"market_params": {"secret": "CANARY"}, "seed": 123},
                "players": {
                    "alice": {"mean_pnl": 4, "hidden_new_field": "CANARY"},
                    "bob": {"mean_pnl": 8, "error_samples": ["BOB_PRIVATE"]},
                },
                "average_scores": {"alice": 4, "bob": 8},
            }
        )
    )
    (raw / "results.json").write_text(
        json.dumps(
            {
                "round_num": 0,
                "winner": "bob",
                "scores": {"alice": 4, "bob": 8},
                "details": ["CANARY"],
                "player_stats": {"alice": {"valid_submit": True}, "bob": {"invalid_reason": "BOB_PRIVATE"}},
            }
        )
    )
    (raw / "days/day_0.json").write_text(
        json.dumps(
            {
                "seed": 123,
                "background": {"count": 105},
                "fundamental": ["CANARY"],
                "audit": "CANARY",
                "n_steps": 2,
                "mark_price": {"A": 10000},
                "prices": [[9999, 10001, 10000]],
                "trades": [],
                "bots": {
                    "alice": {"pnl": 4, "final_position": {"A": 1}, "hidden": "CANARY"},
                    "bob": {"pnl": 8, "final_position": "BOB_PRIVATE"},
                },
                "rejects": [
                    {"participant": "alice", "reason": "bad order"},
                    {"participant": "bob", "reason": "BOB_PRIVATE"},
                ],
            }
        )
    )
    output = write_feedback(raw, tmp_path / "public", "alice", rules())
    text = "".join(p.read_text() for p in output.rglob("*.json"))
    assert "CANARY" not in text and "BOB_PRIVATE" not in text
    assert '"seed"' not in text and '"config"' not in text and '"background"' not in text
    result = json.loads((output / "market_results.json").read_text())
    assert result["competition"]["scores"] == {"alice": 4, "bob": 8}
    assert set(result["players"]) == {"alice"}
    assert json.loads((output / "days/day_0.json").read_text())["mark_price"] == {"A": 10000}


def test_default_feedback_hook_keeps_other_arenas_unchanged(tmp_path):
    arena = SimpleNamespace(log_round=lambda r: tmp_path / str(r))
    assert CodeArena.feedback_dir(arena, 3, "alice") == tmp_path / "3"


@pytest.mark.parametrize(
    "payload",
    [
        {"program": "../secret", "sims": 1},
        {"program": "/root/secret", "sims": 1},
        {"program": "trader.py", "sims": True},
        {"program": "trader.py", "sims": 0},
        {"program": "trader.py", "sims": 1, "market_params": {}},
    ],
)
def test_test_requests_cannot_choose_private_paths_or_parameters(payload, tmp_path):
    service = TestService({}, {}, tmp_path, "unused")
    assert "error" in service._handle(payload, None, "alice", "test-1-1")


ACTION = """import json, os, subprocess
from pathlib import Path
actor = __ACTOR__
marker = Path("native-round.txt")
r = int(marker.read_text()) + 1 if marker.exists() else 1
assert not Path("market_params.json").exists()
assert not Path("run_market.py").exists()
assert not Path("market").exists()
rules = json.loads(Path("market_rules.json").read_text())
assert rules["steps"] == 30
assert "belief_impact" not in subprocess.check_output(["git", "log", "--all", "-p"], text=True)
feedback = json.loads(Path(f"/logs/rounds/{r-1}/market_results.json").read_text())
assert set(feedback["players"]) == {actor}
assert set(feedback["competition"]["scores"]) == {"alice", "bob"}
assert "config" not in feedback
history = Path(f"/logs/edits/{actor}_r1.traj.json")
persistent = Path("/tmp/persist-native")
if r == 1:
    persistent.write_text("retained")
else:
    assert persistent.read_text() == "retained"
    assert "PUBLIC_NATIVE_OK" in history.read_text()
    assert all(p.name.startswith(actor+"_") for p in history.parent.glob("*.traj.json"))
Path("helper.py").write_text("def actions(obs):\\n    return []\\n")
policy = __POLICY__
Path("trader.py").write_text(policy)
test = subprocess.run(["market-test", "trader.py", "--sims", "2", "--output", f"local-tests/round-{r}"],
                      check=True, capture_output=True, text=True, timeout=180)
result = json.loads(Path(f"local-tests/round-{r}/market_results.json").read_text())
assert result["players"][actor]["decisions"] == 60, result
assert result["players"][actor]["errors"] == 0, result
assert "config" not in result
days = sorted(Path(f"local-tests/round-{r}/days").glob("day_*.json"))
assert len(days) == 2
assert all(json.loads(d.read_text())["closing_observation"]["step"] == 30 for d in days)
assert all("fill_log" in json.loads(d.read_text())["bots"][actor] for d in days)
if actor == "bob" and r == 1:
    Path("trader.py").write_text("def on_step(:\\n")
marker.write_text(str(r))
Path(f"public-receipt-{r}.json").write_text(json.dumps({"hostname":os.environ["HOSTNAME"],
    "tested":True,"history_read":r==2,"round":r}))
print("PUBLIC_NATIVE_OK")
"""

POLICY = """import os
from pathlib import Path
from helper import actions
def on_step(obs):
    assert not Path('/workspace/market_params.json').exists()
    assert not Path('/workspace/market').exists()
    assert not Path('/var/run/docker.sock').exists()
    assert not os.getenv('OPENROUTER_API_KEY')
    assert not os.getenv('GITHUB_TOKEN')
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            cmd = p.read_bytes()
            assert b'run_market.py' not in cmd and b'public.driver' not in cmd
            assert b'--market-params' not in cmd
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            pass
    if obs['step'] == 0:
        marker = Path('trading-day-state.txt')
        marker.write_text(str(int(marker.read_text()) + 1 if marker.exists() else 1))
    return actions(obs)
"""


@pytest.mark.skipif(os.getenv("MARKETCLASH_NATIVE_DOCKER_TEST") != "1", reason="explicit Docker integration opt-in")
@pytest.mark.parametrize("market", ["v2", "multi-s5-v2"])
def test_public_native_pvp_keeps_development_and_hides_internal_configuration(market, tmp_path, monkeypatch):
    def no_http(*args, **kwargs):
        raise AssertionError("Offline verification must not use a model API")

    monkeypatch.setattr(requests.sessions.Session, "request", no_http)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    created = []
    original = MarketClashArena.get_environment

    def tracked(*args, **kwargs):
        env = original(*args, **kwargs)
        created.append(env)
        return env

    monkeypatch.setattr(MarketClashArena, "get_environment", tracked)
    template = yaml.safe_load((REPO_DIR / "configs/mini/default.yaml").read_text())
    players = []
    for actor in ("alice", "bob"):
        action = ACTION.replace("__ACTOR__", repr(actor)).replace("__POLICY__", repr(POLICY))
        players.append(
            {
                "agent": "mini",
                "name": actor,
                "push": False,
                "no_internet": False,
                "config": {
                    "agent": {**template, "step_limit": 4, "cost_limit": 1},
                    "model": {
                        "model_name": "offline-public-check",
                        "model_class": "deterministic",
                        "cost_per_call": 0,
                        "outputs": [
                            make_output(
                                "Develop and test.", [{"command": "python - <<'PY'\n" + action + "\nPY"}], cost=0
                            ),
                            make_output("Submit.", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], cost=0),
                        ],
                    },
                },
            }
        )
    tournament = None
    try:
        tournament = PvpTournament(
            {
                "tournament": {"rounds": 2},
                "game": {
                    "name": "MarketClash",
                    "market": market,
                    "sims_per_round": 2,
                    "n_steps": 30,
                    "decision_timeout": 0.5,
                    "seed": "public-native-test",
                },
                "players": players,
                "prompts": {"game_description": "{{arena_description}}\nRound {{round}}."},
            },
            output_dir=tmp_path / market,
            keep_containers=True,
        )
        ids = {a.name: a.environment.container_id for a in tournament.agents}
        assert tournament.game.image_name == tournament.game.environment.config.image
        assert tournament.game.get_metadata()["information_mode"] == "market"
        for env in created:
            subprocess.run(
                ["docker", "network", "disconnect", "bridge", env.container_id], check=True, capture_output=True
            )
        tournament.run()
        assert len(created) == 3  # Persistent native environments: one arena, two developers.
        for agent in tournament.agents:
            assert agent.environment.container_id == ids[agent.name]
            for r in (1, 2):
                response = agent.environment.execute(f"cat public-receipt-{r}.json")
                assert response["returncode"] == 0, response
                receipt = json.loads(response["output"])
                assert receipt["tested"]
                assert ids[agent.name].startswith(receipt["hostname"])
                assert receipt["history_read"] == (r == 2)
                assert agent.get_metadata()["agent_stats"][r]["api_calls"] == 2
            assert (tournament.local_output_dir / "players" / agent.name / "changes_r2.json").exists()
        rounds = tournament.get_metadata()["round_stats"]
        assert not rounds[1]["player_stats"]["bob"]["valid_submit"]
        assert all(p["valid_submit"] for p in rounds[2]["player_stats"].values())
        for r in (0, 2):
            with tarfile.open(tournament.local_output_dir / "rounds" / f"round_{r}.tar.gz") as archive:
                result = json.load(archive.extractfile(f"{r}/market_results.json"))
                assert result["config"]["market_params"] == market_params(market)
                assert all(p["errors"] == 0 and p["decisions"] == 60 for p in result["players"].values())
        assert not (tournament.game.log_local / "development-tests/service-errors.log").exists()
    finally:
        if tournament and hasattr(tournament.game, "_public_service"):
            tournament.game._public_service.close()
        for env in created:
            subprocess.run(["docker", "rm", "-f", env.container_id], capture_output=True)
            env.container_id = None


@pytest.mark.skipif(os.getenv("MARKETCLASH_NATIVE_DOCKER_TEST") != "1", reason="explicit Docker integration opt-in")
@pytest.mark.parametrize("market", ["v2", "multi-s5-v2"])
def test_isolated_transport_matches_original_daily_results(market, tmp_path):
    import sys

    from codeclash.arenas.marketclash.public.service import build_image, docker, execute

    image = build_image()
    source = docker("run", "-d", "--rm", "--network", "none", image, "sleep", "infinity", text=True).stdout.strip()
    policy = """def on_step(obs):
    if obs['step'] % 7:
        return []
    if 'symbols' in obs:
        return [{'type': 'market', 'symbol': sorted(obs['symbols'])[0], 'side': 'buy', 'qty': 1}]
    return [{'type': 'market', 'side': 'buy', 'qty': 1}]
"""
    params = market_params(market)
    config = {
        "steps": 100,
        "decision_timeout": 0.5,
        "max_policy_errors": 25,
        "memory_mb": 1024,
        "background": MarketClashArena.default_args["background"],
        "mark": "fundamental",
        "market_params": params,
        "timeout": 180,
        "reveal_fundamental": False,
    }
    try:
        docker(
            "exec",
            source,
            "python",
            "-c",
            "from pathlib import Path; Path('trader.py').write_text(" + repr(policy) + ")",
        )
        execute(
            config,
            {name: (source, "/workspace", "trader.py") for name in ("alice", "bob")},
            tmp_path / "isolated",
            seed=17,
            sims=2,
            image=image,
        )
        program = tmp_path / "trader.py"
        program.write_text(policy)
        runtime = REPO_DIR / "codeclash/arenas/marketclash/runtime/run_market.py"
        reference = tmp_path / "reference/market_results.json"
        subprocess.run(
            [
                sys.executable,
                str(runtime),
                "--agent",
                f"alice={program}",
                "--agent",
                f"bob={program}",
                "--sims",
                "2",
                "--steps",
                "100",
                "--seed",
                "17",
                "--decision-timeout",
                "0.5",
                "--market-params",
                json.dumps(params),
                "--output",
                str(reference),
            ],
            check=True,
            capture_output=True,
        )
        for day in (0, 1):
            baseline = json.loads((reference.parent / "days" / f"day_{day}.json").read_text())
            actual = json.loads((tmp_path / "isolated/days" / f"day_{day}.json").read_text())
            assert actual == baseline
    finally:
        subprocess.run(["docker", "rm", "-f", source], capture_output=True)


def test_policy_transport_waits_for_complete_frames(monkeypatch):
    import struct

    monkeypatch.syspath_prepend(str(REPO_DIR / "codeclash/arenas/marketclash/runtime"))
    from codeclash.arenas.marketclash.public.execution import PipeConnection

    read_fd, write_fd = os.pipe()
    reader = os.fdopen(read_fd, "rb", buffering=0)
    conn = PipeConnection(SimpleNamespace(stdout=reader))
    try:
        os.write(write_fd, struct.pack("!I", 5))
        assert not conn.poll(0)
        os.write(write_fd, b"hello")
        assert conn.poll(0.1)
        assert conn.recv_bytes() == b"hello"
        os.write(write_fd, struct.pack("!I", 1_000_001))
        assert conn.poll(0.1)
        with pytest.raises(OSError, match="message limit"):
            conn.recv_bytes()
    finally:
        os.close(write_fd)
        reader.close()


def test_historical_multi_v1_cannot_silently_switch_execution_engine():
    with pytest.raises(ValueError, match="frozen image"):
        MarketClashArena({"game": {"market": "multi-pair-v1"}})


@pytest.mark.skipif(os.getenv("MARKETCLASH_NATIVE_DOCKER_TEST") != "1", reason="explicit Docker integration opt-in")
def test_four_traders_at_original_decision_timeout(tmp_path):
    from codeclash.arenas.marketclash.public.service import build_image, docker, execute

    image = build_image()
    source = docker("run", "-d", "--rm", "--network", "none", image, "sleep", "infinity", text=True).stdout.strip()
    policy = "def on_step(obs):\n    return []\n"
    config = {
        "steps": 500,
        "decision_timeout": 0.05,
        "max_policy_errors": 25,
        "memory_mb": 1024,
        "background": MarketClashArena.default_args["background"],
        "mark": "fundamental",
        "market_params": market_params("multi-s5-v2"),
        "timeout": 180,
        "reveal_fundamental": False,
    }
    try:
        docker(
            "exec",
            source,
            "python",
            "-c",
            "from pathlib import Path; Path('trader.py').write_text(" + repr(policy) + ")",
        )
        execute(
            config,
            {name: (source, "/workspace", "trader.py") for name in ("alice", "bob", "carol", "dave")},
            tmp_path / "match",
            seed=19,
            sims=1,
            image=image,
        )
        result = json.loads((tmp_path / "match/market_results.json").read_text())
        assert all(
            p["decisions"] == 500 and p["timeouts"] == 0 and p["errors"] == 0 for p in result["players"].values()
        ), result["players"]
    finally:
        subprocess.run(["docker", "rm", "-f", source], capture_output=True)

