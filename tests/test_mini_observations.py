"""Exercise native model creation and API preparation without Docker or network calls."""

import copy
import json
import logging
import shlex
import socket
import sys
from types import SimpleNamespace

import pytest
import yaml
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import make_output

from codeclash import REPO_DIR
from codeclash.agents import minisweagent as native


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")

    def forbidden(*args, **kwargs):
        raise AssertionError("This regression test must not use the network")

    monkeypatch.setattr(socket.socket, "connect", forbidden)


def run_player(tmp_path, monkeypatch, model_class, text, *, template=None, failure=None):
    source = tmp_path / "terminal.txt"
    source.write_text(text)
    command = shlex.join([sys.executable, "-c", "from pathlib import Path; import sys; "
                         "sys.stdout.write(Path(sys.argv[1]).read_text())", str(source)])
    model_config = {"model_class": model_class, "model_name": "openai/gpt-5"}
    if template is not None:
        model_config["observation_template"] = template
    original = copy.deepcopy(model_config)
    get_model = native.get_model
    prepared_requests = []

    def offline_model(*, config):
        model = get_model(config=config)
        replies = iter([
            make_output("Emit terminal output.", [{"command": command, "tool_call_id": "probe"}], cost=0),
            make_output("Submit.", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], cost=0),
        ])

        def query(messages):
            prepared_requests.append(model._prepare_messages_for_api(messages))
            if failure is not None and len(prepared_requests) == 2:
                raise failure
            return next(replies)

        monkeypatch.setattr(model, "query", query)
        return model

    monkeypatch.setattr(native, "get_model", offline_model)
    monkeypatch.setattr(native, "copy_to_container", lambda *args: None)
    player = object.__new__(native.MiniSWEAgent)
    profile = yaml.safe_load((REPO_DIR / "configs/mini/default.yaml").read_text())
    player.config = {"no_internet": False, "config": {
        "agent": {**profile, "step_limit": 30, "cost_limit": 1}, "model": model_config}}
    player.environment = LocalEnvironment(cwd=str(tmp_path))
    player.name = "output-probe"
    player.logger = logging.getLogger("offline-output-regression")
    player.logger.disabled = True
    player._metadata = {"agent_stats": {}}
    player.game_context = SimpleNamespace(
        log_local=tmp_path, log_env=tmp_path / "container-logs", round=1,
        to_template_vars=lambda: {"game_description": "Offline regression test.", "working_dir": str(tmp_path)},
    )
    (tmp_path / "players/output-probe").mkdir(parents=True)
    if failure is None:
        player.run()
    else:
        with pytest.raises(RuntimeError, match="Agent output-probe failed"):
            player.run()
    assert model_config == original
    record = json.loads((tmp_path / "players/output-probe/output-probe_r1.traj.json").read_text())
    observation = next(m for m in record["messages"] if m.get("role") == "tool")
    wire = next(m for m in prepared_requests[-1] if m.get("role") == "tool")
    assert observation["extra"]["raw_output"] == text
    assert "extra" not in wire
    return player, record, wire["content"]


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
@pytest.mark.parametrize("size", [0, 12, 9999, 10000, 10001, 20000, 9 * 1024 * 1024])
def test_native_creation_clips_observation_but_saves_raw_output(tmp_path, monkeypatch, model_class, size):
    text = ("H" * 5000 + "M" * max(size - 10000, 0) + "T" * 5000)[:size]
    player, record, content = run_player(tmp_path, monkeypatch, model_class, text)
    # Fail compactly on the old unbounded template, without printing megabytes.
    assert content.count("M") == 0
    body = json.loads(content.partition("</limit_note>")[2])
    assert body["returncode"] == 0
    if size < 10000:
        assert body["output"] == text
    else:
        assert body["output_head"] == text[:5000]
        assert body["output_tail"] == text[-5000:]
        assert body["elided_chars"] == size - 10000
        assert body["warning"]
    assert record["info"]["exit_status"] == "Submitted"
    assert player._metadata["agent_stats"][1]["api_calls"] == 2
    assert record["info"]["config"]["agent"]["step_limit"] == 30
    assert record["info"]["config"]["agent"]["cost_limit"] == 1


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
def test_explicit_observation_template_is_respected(tmp_path, monkeypatch, model_class):
    text = "X" * 20000
    _, _, content = run_player(tmp_path, monkeypatch, model_class, text,
                               template="<custom>{{ output.output }}</custom>")
    assert content == "<custom>" + text + "</custom>"


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
def test_unicode_and_exception_details_survive_serialization(tmp_path, monkeypatch, model_class):
    text = ('汉字"\\\n' * 3000)
    player, _, content = run_player(tmp_path, monkeypatch, model_class, text)
    body = json.loads(content.partition("</limit_note>")[2])
    assert body["output_head"] == text[:5000]
    assert body["output_tail"] == text[-5000:]
    assert body["elided_chars"] == len(text) - 10000
    messages = player.agent.model.format_observation_messages(
        {"extra": {"actions": [{"tool_call_id": "error"}]}},
        [{"output": "partial", "returncode": -1, "exception_info": "command timed out"}],
    )
    assert json.loads(messages[0]["content"]) == {
        "output": "partial", "returncode": -1, "exception_info": "command timed out"}


def test_context_error_is_not_a_successful_submission(tmp_path, monkeypatch):
    from minisweagent.models.openrouter_model import OpenRouterAPIError

    _, record, _ = run_player(tmp_path, monkeypatch, "openrouter", "small output",
                             failure=OpenRouterAPIError("HTTP 400: total text input size exceeds 8 MB"))
    assert record["info"]["exit_status"] == "OpenRouterAPIError"
    assert record["info"]["submission"] == ""
