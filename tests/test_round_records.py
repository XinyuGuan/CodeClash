import io
import json
import logging
import subprocess
from types import SimpleNamespace

import pytest
from rich.console import Console

from codeclash.agents import change_record as records
from codeclash.tournaments.utils.git_utils import extract_modified_code_file_paths_from_diff, filter_git_diff
from codeclash.utils.log import RichFormatter


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True)


@pytest.fixture
def history(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "offline@example.invalid")
    git(root, "config", "user.name", "Offline fixture")
    (root / "trader.py").write_text("def on_step(obs): return []\n")
    (root / "deleted.txt").write_text("old\n")
    (root / "binary.py").write_bytes(b"old\x00data")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    git(root, "tag", "round-0")
    (root / "trader.py").write_text("def on_step(obs):\n    # 中文\n    return []\n")
    (root / "README_agent.md").write_text('Notes: "quote", \\slash, 中文.\n')
    (root / "market.json").write_text(json.dumps({"ticks": "x" * (2 * 1024 * 1024)}))
    (root / "deleted.txt").unlink()
    (root / "binary.py").write_bytes(b"new\x00data")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    git(root, "tag", "round-1")
    (root / "trader.py").write_text("def on_step(obs):\n    # 中文第二轮\n    return []\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "second")
    git(root, "tag", "round-2")
    return root


def local_stream(root):
    def execute(_environment, command, output):
        with output.open("wb") as file:
            return subprocess.run(["bash", "-c", command], cwd=root,
                                  stdout=file, stderr=subprocess.STDOUT, timeout=30).returncode
    return execute


def write_record(history, destination, monkeypatch):
    monkeypatch.setattr(records, "stream_command", local_stream(history))
    monkeypatch.setattr(records.time, "time", lambda: 123456)
    records.write_round_changes(None, round=2, initial_tag="round-0", previous_tag="round-1",
                                current_tag="round-2", destination=destination)


def test_complete_native_json_contents_match_real_git(history, tmp_path, monkeypatch):
    destination = tmp_path / "out/changes_r2.json"
    write_record(history, destination, monkeypatch)
    actual = json.loads(destination.read_text())
    full = git(history, "diff", "round-0..round-2")
    incremental = git(history, "diff", "round-1..round-2")
    paths = extract_modified_code_file_paths_from_diff(filter_git_diff(full))
    expected_files = {p: (history / p).read_text() if (history / p).exists() else "" for p in paths}
    assert actual == {"round": 2, "full_diff": full, "incremental_diff": incremental,
                      "modified_files": expected_files, "timestamp": 123456}
    assert "market.json" not in actual["modified_files"]
    assert "binary.py" not in actual["modified_files"]
    assert not list(destination.parent.glob(".changes_r*"))


def test_failed_file_read_retains_evidence_and_never_replaces_record(history, tmp_path, monkeypatch):
    destination = tmp_path / "changes_r2.json"
    destination.write_text('{"previous":true}')
    execute = local_stream(history)

    def failing(env, command, output):
        if command.startswith("cat -- trader.py"):
            output.write_text("failure details")
            return 7
        return execute(env, command, output)

    monkeypatch.setattr(records, "stream_command", failing)
    with pytest.raises(RuntimeError, match="exited 7"):
        records.write_round_changes(None, round=2, initial_tag="round-0", previous_tag="round-1",
                                    current_tag="round-2", destination=destination)
    assert json.loads(destination.read_text()) == {"previous": True}
    work, = tmp_path.glob(".changes_r2-*")
    assert (work / "full.diff").stat().st_size > 2 * 1024 * 1024
    assert (work / "file-content.txt").read_text() == "failure details"


def test_json_chunk_escaping_newlines_and_secret_boundaries(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "CHUNK_SIZE", 8)
    monkeypatch.setenv("GITHUB_TOKEN", "TOKEN-CROSSES-BOUNDARY")
    text = 'aaaaaaaTOKEN-CROSSES-BOUNDARY中文"\\\r\nend'
    path = tmp_path / "source"
    path.write_bytes(text.encode())
    output = io.StringIO()
    records.write_json_string(output, path)
    assert json.loads(output.getvalue()) == 'aaaaaaa<REDACTED_GITHUB_TOKEN>中文"\\\nend'


def test_diff_scanner_does_not_confuse_large_line_content_with_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "CHUNK_SIZE", 128)
    diff = tmp_path / "large.diff"
    diff.write_text("diff --git a/data.json b/data.json\n+" + "x" * 2048 +
                    "diff --git a/false.py b/false.py\n" +
                    "diff --git a/real.py b/real.py\n+pass\n" +
                    "diff --git a/binary.py b/binary.py\nBinary files a/binary.py and b/binary.py differ\n")
    assert records.modified_code_paths(diff) == ["real.py"]


def test_console_is_bounded_but_file_log_preserves_entire_error(tmp_path):
    target = tmp_path / "full.log"
    logger = logging.Logger("round-record-test", level=logging.DEBUG)
    log_file = logging.FileHandler(target)
    console_text = io.StringIO()
    stream = logging.StreamHandler(console_text)
    stream.setFormatter(RichFormatter(Console(width=100, color_system=None)))
    logger.addHandler(log_file)
    logger.addHandler(stream)
    message = "FIRST\n" + "x" * (2 * 1024 * 1024) + "\nLAST"
    logger.error(message)
    log_file.close()
    assert target.read_text() == message + "\n"
    assert len(console_text.getvalue()) < 20000
    assert "FIRST" in console_text.getvalue() and "LAST" in console_text.getvalue()
    assert "console preview" in console_text.getvalue()


def test_console_traceback_is_also_bounded():
    logger = logging.Logger("exception-test", level=logging.DEBUG)
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(RichFormatter(Console(width=100, color_system=None)))
    logger.addHandler(handler)
    try:
        raise RuntimeError("q" * (2 * 1024 * 1024))
    except RuntimeError:
        logger.exception("Failure")
    assert len(output.getvalue()) < 20000
    assert "RuntimeError" in output.getvalue()


def test_record_transfer_timeout_does_not_change_agent_timeout(tmp_path, monkeypatch):
    config = SimpleNamespace(executable="docker", cwd="/workspace", forward_env=[], env={},
                             interpreter=["bash", "-lc"], timeout=30)
    environment = SimpleNamespace(container_id="offline-id", config=config)

    def timeout(args, **kwargs):
        assert kwargs["timeout"] == 300
        kwargs["stdout"].write(b"partial bytes")
        raise subprocess.TimeoutExpired(args, 300)

    monkeypatch.setattr(records.subprocess, "run", timeout)
    target = tmp_path / "partial.diff"
    with pytest.raises(RuntimeError, match="partial output retained"):
        records.stream_command(environment, "git diff round-0..round-1", target)
    assert target.read_bytes() == b"partial bytes"
    assert environment.config.timeout == 30
