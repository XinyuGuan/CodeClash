"""Real Docker/native PvP integration with deterministic, zero-API model responses.

Enable explicitly with MARKETCLASH_NATIVE_DOCKER_TEST=1. Build the image from this
checkout and supply its tag in MARKETCLASH_NATIVE_TEST_IMAGE. This test changes
neither PvpTournament, MiniSWEAgent, Player hooks nor submission validation.
"""

import hashlib
import json
import os
import subprocess
import tarfile

import pytest
import requests
import yaml
from minisweagent.models.test_models import make_output

from codeclash import REPO_DIR
from codeclash.arenas.marketclash.marketclash import MarketClashArena
from codeclash.tournaments.pvp import PvpTournament

FIXTURES = REPO_DIR / "tests/fixtures/marketclash"


def test_shared_native_code_matches_upstream():
    manifest = json.loads((FIXTURES / "native-upstream.json").read_text())
    for name, expected in manifest["files"].items():
        source = (REPO_DIR / name).read_bytes()
        if name == "codeclash/agents/minisweagent.py":
            extension = (
                b'        model_defaults = yaml.safe_load((REPO_DIR / "configs/mini/model_defaults.yaml").read_text())\n'
                b'        model = get_model(config=model_defaults | self.config["config"]["model"])\n'
            )
            assert extension in source and b"import yaml\n" in source
            source = source.replace(b"import yaml\n", b"").replace(
                extension, b'        model = get_model(config=self.config["config"]["model"])\n'
            )
            trajectory_assignment = (
                b'        traj_path = (\n'
                b'            self.game_context.log_local\n'
                b'            / "players"\n'
                b'            / self.name\n'
                b'            / f"{self.name}_r{self.game_context.round}.traj.json"\n'
                b'        )\n'
            )
            autosave = b'**(self.config["config"]["agent"] | {"output_path": traj_path})'
            assert source.count(trajectory_assignment) == 1 and autosave in source
            source = source.replace(trajectory_assignment, b"").replace(autosave, b'**self.config["config"]["agent"]')
            original_assignment = b"".join(b"    " + line for line in trajectory_assignment.splitlines(keepends=True))
            source = source.replace(b"            self.agent.save(traj_path)\n",
                                    original_assignment + b"            self.agent.save(traj_path)\n")
        if name == "codeclash/agents/player.py":
            extension = (
                b'        if isinstance(self.environment, DockerEnvironment):\n'
                b'            destination = self.game_context.log_local / "players" / self.name / f"changes_r{round}.json"\n'
                b'            write_round_changes(\n'
                b'                self.environment, round=round,\n'
                b'                initial_tag=self._get_round_tag_name(0),\n'
                b'                previous_tag=self._get_round_tag_name(round - 1),\n'
                b'                current_tag=self._get_round_tag_name(round), destination=destination,\n'
                b'            )\n'
                b'            self.logger.debug(f"Wrote changes for round {round} to {destination}")\n'
                b'            return\n\n'
            )
            imported = b'from codeclash.agents.change_record import write_round_changes\n'
            assert extension in source and imported in source
            source = source.replace(imported, b"").replace(extension, b"")
        if name == "codeclash/tournaments/pvp.py":
            continuation = (REPO_DIR / "tests/fixtures/marketclash/pvp-continuation.txt").read_bytes()
            original = (REPO_DIR / "tests/fixtures/marketclash/pvp-original-run.txt").read_bytes()
            assert continuation in source
            source = source.replace(continuation, original)
            source = source.replace(b"self.game.feedback_dir(round_num - 1, agent.name)",
                                    b'self.game.log_local / "rounds" / str(round_num - 1)')
        if name == "codeclash/arenas/arena.py":
            extension = (b'    def feedback_dir(self, round_num: int, player_name: str) -> Path:\n'
                         b'        """Agent-visible feedback; arenas may provide a player-specific view."""\n'
                         b'        return self.log_round(round_num)\n\n')
            assert extension in source
            source = source.replace(extension, b"")
        assert hashlib.sha256(source).hexdigest() == expected, name


@pytest.fixture
def tracked_market_containers(monkeypatch):
    created = []
    original = MarketClashArena.get_environment

    def track(*args, **kwargs):
        environment = original(*args, **kwargs)
        created.append(environment)
        return environment

    monkeypatch.setattr(MarketClashArena, "get_environment", track)
    try:
        yield created
    finally:
        for environment in created:
            if environment.container_id:
                subprocess.run(["docker", "rm", "-f", environment.container_id], capture_output=True)
                environment.container_id = None


@pytest.mark.skipif(os.getenv("MARKETCLASH_NATIVE_DOCKER_TEST") != "1", reason="explicit Docker integration opt-in")
@pytest.mark.parametrize("market", ["v2", "multi-s5-v2"])
def test_native_pvp_keeps_history_containers_and_validation(market, tmp_path, monkeypatch, tracked_market_containers):
    def no_http(*args, **kwargs):
        raise AssertionError("Offline integration must not call an HTTP/model API")

    monkeypatch.setattr(requests.sessions.Session, "request", no_http)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    image = os.environ["MARKETCLASH_NATIVE_TEST_IMAGE"]
    monkeypatch.setattr(MarketClashArena, "image_name", property(lambda self: image))
    template = yaml.safe_load((REPO_DIR / "configs/mini/default.yaml").read_text())
    players = []
    for actor in ("p0", "p1", "p2", "p3"):
        action = (FIXTURES / "native_agent_action.py").read_text().replace("__ACTOR__", repr(actor))
        outputs = [
            make_output("Inspect history, edit and run a real local market test.",
                        [{"command": "python - <<'PY'\n" + action + "\nPY"}], cost=0),
            make_output("Submit.", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], cost=0),
        ]
        players.append({
            "agent": "mini", "name": actor, "push": False,
            # Containers are explicitly disconnected below. The host may be macOS,
            # where upstream Linux-only nsenter is unavailable; do not patch it.
            "no_internet": False,
            "config": {
                "agent": {**template, "step_limit": 4, "cost_limit": 1},
                "model": {"model_name": "offline-native-check", "model_class": "deterministic",
                          "outputs": outputs, "cost_per_call": 0},
            },
        })
    config = {
        "tournament": {"rounds": 2, "transparent": False},
        "game": {"name": "MarketClash", "information_mode": "full", "market": market, "sims_per_round": 2,
                 "n_steps": 40, "seed": "native-integration-only", "decision_timeout": 0.5},
        "players": players,
        "prompts": {"game_description": "{{arena_description}}\nRound {{round}} of {{rounds}}."},
    }
    tournament = PvpTournament(config, output_dir=tmp_path / ("native-" + market + "-" + tmp_path.parent.name), keep_containers=True)
    environments = [tournament.game.environment, *(a.environment for a in tournament.agents)]
    ids = {a.name: a.environment.container_id for a in tournament.agents}
    evidence = {"market": market, "model_api_calls": 0, "containers": ids, "receipts": {}}
    try:
        for env in environments:
            subprocess.run(["docker", "network", "disconnect", "bridge", env.container_id],
                           check=True, capture_output=True, text=True)
            networks = json.loads(subprocess.check_output(
                ["docker", "inspect", "--format", "{{json .NetworkSettings.Networks}}", env.container_id], text=True))
            assert networks == {}
        tournament.run()
        assert len(tracked_market_containers) == 5  # One arena + four persistent developer containers.
        for agent in tournament.agents:
            assert agent.environment.container_id == ids[agent.name]
            receipts = []
            for r in (1, 2):
                response = agent.environment.execute(f"cat native-check-round-{r}.json")
                assert response["returncode"] == 0, response
                receipt = json.loads(response["output"])
                assert receipt["local_test_passed"] and receipt["previous_feedback_read"]
                assert ids[agent.name].startswith(receipt["hostname"])
                receipts.append(receipt)
                stats = agent.get_metadata()["agent_stats"][r]
                assert stats["exit_status"] == "Submitted" and stats["api_calls"] == 2
                assert stats["cost"] == 0
                assert (tournament.local_output_dir / "players" / agent.name / f"changes_r{r}.json").exists()
                tag = agent.get_metadata()["round_tags"][r]
                tagged = agent.environment.execute(f"git show {tag}:trader.py")
                assert tagged["returncode"] == 0
            assert receipts[0]["hostname"] == receipts[1]["hostname"]
            assert receipts[1]["own_history_read"] and receipts[1]["outside_workspace_persisted"]
            for r in (1, 2):
                trace = tournament.local_output_dir / "players" / agent.name / f"{agent.name}_r{r}.traj.json"
                saved = agent.environment.execute(f"cat /logs/edits/{trace.name}")
                assert saved["returncode"] == 0
                assert json.loads(saved["output"]) == json.loads(trace.read_text())
            evidence["receipts"][agent.name] = receipts
        rounds = tournament.get_metadata()["round_stats"]
        assert all(p["valid_submit"] for p in rounds[0]["player_stats"].values())
        invalid = rounds[1]["player_stats"]["p3"]
        assert not invalid["valid_submit"] and "syntax" in invalid["invalid_reason"].lower()
        assert all(rounds[1]["player_stats"][p]["valid_submit"] for p in ("p0", "p1", "p2"))
        assert all(p["valid_submit"] for p in rounds[2]["player_stats"].values())
        for r, expected_players in [(0, 4), (1, 3), (2, 4)]:
            with tarfile.open(tournament.local_output_dir / "rounds" / f"round_{r}.tar.gz") as archive:
                result = json.load(archive.extractfile(f"{r}/market_results.json"))
            assert len(result["players"]) == expected_players
            assert all(p["decisions"] == 80 and p["errors"] == 0 for p in result["players"].values())
        evidence["round_stats"] = rounds
        evidence["passed"] = True
        (tournament.local_output_dir / "native-verification.json").write_text(json.dumps(evidence, indent=2) + "\n")
    finally:
        for env in environments:
            subprocess.run(["docker", "rm", "-f", env.container_id], capture_output=True)
            env.container_id = None
