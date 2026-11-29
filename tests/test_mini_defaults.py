"""Offline regression for native mini error feedback, budgets and per-step saving."""

import copy
import json
import logging
import socket
from pathlib import Path
from types import SimpleNamespace

import litellm
import minisweagent
import pytest
import yaml
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.openrouter_model import OpenRouterAuthenticationError

from codeclash import REPO_DIR
from codeclash.agents import minisweagent as native


def response(command=None, *, finish_reason="tool_calls", arguments=None, name="bash", cost=0.126):
    calls = [] if command is None and arguments is None else [{
        "id": "offline-call", "type": "function", "function": {
            "name": name, "arguments": arguments if arguments is not None else json.dumps({"command": command}),
        },
    }]
    return {
        "choices": [{"finish_reason": finish_reason,
                     "message": {"role": "assistant", "content": "Offline response", "tool_calls": calls}}],
        "usage": {"cost": cost, "prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
    }


@pytest.fixture
def offline_player(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")

    def no_network(*args, **kwargs):
        raise AssertionError("This regression must not call a model API")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    get_model = native.get_model
    copied = []
    monkeypatch.setattr(native, "copy_to_container", lambda env, src, dst: copied.append((src, dst)))

    def make(replies, *, model_class="openrouter", model_overrides=None, agent_overrides=None,
             name="player-alpha", round_num=1, before_query=None):
        requests = []
        traces = []
        path = tmp_path / "players" / name / f"{name}_r{round_num}.traj.json"
        pending = iter(replies)

        def model_factory(*, config):
            model = get_model(config=config)

            def query(messages, **kwargs):
                requests.append(copy.deepcopy(messages))
                traces.append(json.loads(path.read_text()) if path.exists() else None)
                if before_query is not None:
                    before_query(len(requests), path)
                reply = next(pending)
                return litellm.ModelResponse(**reply) if model_class == "litellm" else reply

            monkeypatch.setattr(model, "_query", query)
            if model_class == "litellm":
                # Provider billing is outside this offline test; parsing and the agent loop stay native.
                monkeypatch.setattr(model, "_calculate_cost", lambda reply: {"cost": 0.126})
            return model

        monkeypatch.setattr(native, "get_model", model_factory)
        player = object.__new__(native.MiniSWEAgent)
        profile = yaml.safe_load((REPO_DIR / "configs/mini/default.yaml").read_text())
        player.config = {"no_internet": False, "config": {
            "agent": {**profile, "cost_limit": 1, **(agent_overrides or {})},
            "model": {"model_class": model_class, "model_name": "openai/gpt-5", **(model_overrides or {})},
        }}
        original = copy.deepcopy(player.config)
        player.environment = LocalEnvironment(cwd=str(tmp_path))
        player.name = name
        player.logger = logging.getLogger("offline-mini-defaults")
        player.logger.disabled = True
        player._metadata = {"agent_stats": {}}
        player.game_context = SimpleNamespace(
            log_local=tmp_path, log_env=tmp_path / "container-logs", round=round_num,
            to_template_vars=lambda: {"game_description": "Offline regression.", "working_dir": str(tmp_path)},
        )
        return SimpleNamespace(player=player, path=path, requests=requests, traces=traces,
                               original=original, copied=copied)

    return make


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
@pytest.mark.parametrize(("bad", "expected"), [
    (response(finish_reason="length"), "reached the output token limit"),
    (response(finish_reason="stop"), 'Arguments: {"command": "your_command_here"}'),
    (response(arguments='{"command":'), "Respond more concisely"),
    (response("true", name="unknown", finish_reason="stop"), "Unknown tool 'unknown'"),
])
def test_native_error_feedback_recovers_to_submission(offline_player, model_class, bad, expected):
    case = offline_player([bad, response("echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")], model_class=model_class)
    case.player.run()
    feedback = case.requests[1][-1]
    assert feedback["role"] == "user" and expected in feedback["content"]
    trace = json.loads(case.path.read_text())
    errors = [m for m in trace["messages"] if m.get("extra", {}).get("interrupt_type") == "FormatError"]
    assert len(errors) == 1 and "response" in errors[0]["extra"]
    assert trace["info"]["exit_status"] == "Submitted"
    assert trace["info"]["model_stats"]["api_calls"] == 2
    assert case.traces[1]["messages"][-1]["content"] == feedback["content"]
    assert case.player.config == case.original


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
def test_custom_error_template_takes_precedence(offline_player, model_class):
    template = "custom recovery: {{ error }}"
    case = offline_player([response(finish_reason="stop"), response("echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")],
                          model_class=model_class, model_overrides={"format_error_template": template})
    case.player.run()
    assert case.requests[1][-1]["content"].startswith("custom recovery: No tool calls")
    assert case.player.agent.model.config.format_error_template == template
    assert case.player.config == case.original


@pytest.mark.parametrize("model_class", ["openrouter", "litellm"])
@pytest.mark.parametrize(("step_limit", "cost_limit"), [(20, 1), (40, 2)])
def test_budget_notes_and_live_trajectories(offline_player, model_class, step_limit, cost_limit):
    case = offline_player([response("printf first"), response("printf second"),
                           response("echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")],
                          model_class=model_class,
                          agent_overrides={"step_limit": step_limit, "cost_limit": cost_limit})
    case.player.run()
    assert case.traces[0] is None
    for index, cost in [(1, 0.13), (2, 0.25)]:
        trace = case.traces[index]
        assert trace["info"]["model_stats"]["api_calls"] == index
        assert trace["info"]["exit_status"] == ""
        content = case.requests[index][-1]["content"]
        assert content.startswith(f"<limit_note>This is the output of step {index} ({step_limit} limit).")
        assert f"You've used {cost} USD ({float(cost_limit)} USD limit).</limit_note>" in content
        assert json.loads(content.partition("</limit_note>")[2])["output"] == ["first", "second"][index - 1]
    final = json.loads(case.path.read_text())
    assert final["info"]["exit_status"] == "Submitted"
    assert final["info"]["model_stats"]["api_calls"] == 3
    assert final["info"]["config"]["agent"]["output_path"] == str(case.path)
    assert case.copied[-1] == (case.path, case.player.game_context.log_env / "edits" / case.path.name)
    assert case.player.config == case.original


def test_player_and_round_trajectories_do_not_overwrite(offline_player):
    saved = {}
    for name, round_num in [("player-alpha", 1), ("player-alpha", 2), ("player-beta", 1)]:
        case = offline_player([response("printf record"), response("echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")],
                              name=name, round_num=round_num)
        case.player.run()
        assert case.traces[0] is None
        saved[case.path] = case.path.read_bytes()
        assert all(path.read_bytes() == content for path, content in saved.items())
    assert len(saved) == 3


def test_partial_trajectory_exists_before_failure_and_failure_is_preserved(offline_player):
    def fail_on_second_query(n, path):
        if n == 2:
            partial = json.loads(path.read_text())
            assert partial["info"]["model_stats"]["api_calls"] == 1
            assert partial["messages"][-1]["extra"]["raw_output"] == "saved"
            raise OpenRouterAuthenticationError("Offline simulated authentication failure")

    case = offline_player([response("printf saved")], before_query=fail_on_second_query)
    with pytest.raises(RuntimeError, match="Agent player-alpha failed"):
        case.player.run()
    final = json.loads(case.path.read_text())
    assert final["info"]["exit_status"] == "OpenRouterAuthenticationError"
    assert final["info"]["submission"] == ""


def test_repeated_format_errors_keep_native_exit_status(offline_player):
    case = offline_player([response(finish_reason="stop")] * 3)
    case.player.run()
    final = json.loads(case.path.read_text())
    assert final["info"]["exit_status"] == "RepeatedFormatError"
    assert final["info"]["model_stats"]["api_calls"] == 3
    assert len(case.requests) == 3


def test_templates_match_pinned_upstream_and_old_budget_note():
    official = yaml.safe_load((Path(minisweagent.__file__).parent / "config/mini.yaml").read_text())["model"]
    actual = yaml.safe_load((REPO_DIR / "configs/mini/model_defaults.yaml").read_text())
    assert actual["format_error_template"] == official["format_error_template"]
    # Exact note from CodeClash d77984c^:configs/mini/default.yaml; render only when agent counters are available.
    prefix = (
        "{% if n_model_calls is defined -%}\n"
        "<limit_note>This is the output of step {{n_model_calls}} ({{step_limit}} limit). "
        "You've used {{model_cost | round(2)}} USD ({{cost_limit}} USD limit).</limit_note>\n"
        "{% endif %}\n"
    )
    assert actual["observation_template"] == prefix + official["observation_template"]
