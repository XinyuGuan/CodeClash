"""Stream host-side round records without loading complete diffs into memory."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from codeclash.utils.environment import _SECRET_ENV_VARS, redact_secrets

CHUNK_SIZE = 64 * 1024
# Framework file transfers are separate from the agent's shell-action timeout.
RECORD_COMMAND_TIMEOUT = 300
CODE_EXTENSIONS = (".py", ".js", ".ts", ".java", ".cpp", ".c", ".h", ".hpp",
                   ".php", ".rb", ".go", ".rs", ".kt", ".swift", ".md", ".txt", ".sh", ".red")


def stream_command(environment, command: str, output: Path) -> int:
    """Use the same Docker/interpreter settings, with stdout directed to a file."""
    config = environment.config
    args = [config.executable, "exec", "-w", config.cwd]
    for key in config.forward_env:
        if (value := os.getenv(key)) is not None:
            args.extend(["-e", f"{key}={value}"])
    for key, value in config.env.items():
        args.extend(["-e", f"{key}={value}"])
    args.extend([environment.container_id, *config.interpreter, command])
    try:
        with output.open("wb") as destination:
            result = subprocess.run(args, stdout=destination, stderr=subprocess.STDOUT,
                                    timeout=max(RECORD_COMMAND_TIMEOUT, config.timeout))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Round-record command timed out; partial output retained at {output}") from None
    return result.returncode


def require_success(environment, command: str, output: Path) -> None:
    code = stream_command(environment, command, output)
    if code:
        with output.open("rb") as file:
            preview = file.read(2048).decode("utf-8", errors="replace")
        raise RuntimeError(f"Round-record command exited {code}; full output retained at {output}:\n"
                           + redact_secrets(preview))


def modified_code_paths(diff: Path) -> list[str]:
    """Match native text-file selection, including diffs with huge single-line JSON."""
    paths = []
    current = None
    binary = False
    start_of_line = True
    with diff.open(encoding="utf-8", errors="replace") as file:
        while chunk := file.readline(CHUNK_SIZE):
            if start_of_line:
                if chunk.startswith("diff --git "):
                    if current and not binary:
                        paths.append(current)
                    match = re.match(r"diff --git a/(.+) b/(.+)", chunk.rstrip("\n"))
                    current = match.group(2) if match and match.group(2).endswith(CODE_EXTENSIONS) else None
                    binary = False
                elif chunk.startswith("Binary files ") or chunk.strip() == "GIT binary patch":
                    binary = True
            start_of_line = chunk.endswith("\n")
    if current and not binary:
        paths.append(current)
    return list(dict.fromkeys(paths))


def redacted_chunks(file):
    """Keep secret redaction correct even when a secret crosses a chunk boundary."""
    secrets = [os.getenv(key) for key in _SECRET_ENV_VARS if os.getenv(key)]
    overlap = max(map(len, secrets), default=1) - 1
    pending = ""
    while chunk := file.read(CHUNK_SIZE):
        pending += chunk
        cut = max(0, len(pending) - overlap)
        while True:
            previous = cut
            for secret in secrets:
                pos = pending.find(secret, max(0, cut - len(secret) + 1))
                if 0 <= pos < cut < pos + len(secret):
                    cut = pos
            if cut == previous:
                break
        yield redact_secrets(pending[:cut])
        pending = pending[cut:]
    yield redact_secrets(pending)


def write_json_string(output, path: Path) -> None:
    output.write('"')
    # Universal-newline conversion and replacement decoding match DockerEnvironment.execute.
    with path.open(encoding="utf-8", errors="replace") as file:
        for chunk in redacted_chunks(file):
            output.write(json.dumps(chunk)[1:-1])
    output.write('"')


def write_round_changes(environment, *, round: int, initial_tag: str, previous_tag: str,
                        current_tag: str, destination: Path) -> None:
    """Keep the native JSON fields and complete contents; publish only a complete record."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".changes_r{round}-", dir=destination.parent))
    full = work / "full.diff"
    incremental = work / "incremental.diff"
    content = work / "file-content.txt"
    check = work / "file-check.txt"
    pending = work / "record.json"
    try:
        require_success(environment, "git diff " + shlex.quote(initial_tag + ".." + current_tag), full)
        require_success(environment, "git diff " + shlex.quote(previous_tag + ".." + current_tag), incremental)
        with pending.open("w", encoding="utf-8") as output:
            output.write('{\n  "round": ' + str(round) + ',\n  "full_diff": ')
            write_json_string(output, full)
            output.write(',\n  "incremental_diff": ')
            write_json_string(output, incremental)
            output.write(',\n  "modified_files": {')
            for index, path in enumerate(modified_code_paths(full)):
                output.write((",\n" if index else "\n") + "    " + json.dumps(redact_secrets(path)) + ": ")
                if stream_command(environment, "ls -la -- " + shlex.quote(path), check):
                    output.write('""')
                    continue
                require_success(environment, "cat -- " + shlex.quote(path), content)
                write_json_string(output, content)
            output.write('\n  },\n  "timestamp": ' + str(int(time.time())) + "\n}\n")
        pending.replace(destination)
    except BaseException:
        # Keep partial files for diagnosis, but never publish a partial successful record.
        raise
    else:
        shutil.rmtree(work)
