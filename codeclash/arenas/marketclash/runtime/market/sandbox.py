"""Runs one submitted bot in an isolated worker process.

The bot's `on_step(observation)` executes in a child process. Messages cross the process
boundary as JSON bytes (never pickle), so bot code cannot smuggle objects into the runner.
When the runner is root (inside Docker), the worker drops to an unprivileged user of its own before
importing the bot, so the bot cannot write the result logs or signal the runner or the other bots.
"""

import contextlib
import importlib.util
import json
import multiprocessing as mp
import os
import random
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

MAX_MESSAGE_BYTES = 1_000_000
NOBODY_ID = 65534
MAX_ERROR_SAMPLES = 5


def _json_default(value: Any):
    # Lets bots return numpy scalars/arrays without crashing serialization.
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _bot_traceback(exc: BaseException) -> str:
    """Traceback without the worker's own frame, so bots see only their code."""
    frames = traceback.extract_tb(exc.__traceback__)[1:][-5:]
    return "".join(traceback.format_list(frames))


def _restrict_process(memory_mb: int, uid: int) -> None:
    if hasattr(os, "getuid") and os.getuid() == 0:
        os.setgroups([])
        os.setgid(uid)
        os.setuid(uid)
    if memory_mb > 0 and sys.platform.startswith("linux"):
        import resource

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def load_policy_module(player_name: str, path: str):
    agent_dir = str(Path(path).resolve().parent)
    if agent_dir not in sys.path:
        sys.path.insert(0, agent_dir)
    module_name = "marketclash_bot_" + re.sub(r"\W+", "_", player_name)
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load module spec from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "on_step", None)):
        raise RuntimeError(f"{path} must define a callable on_step(observation)")
    return module


def policy_worker(conn, player_name: str, path: str, seed: int, memory_mb: int, uid: int = NOBODY_ID) -> None:
    try:
        _restrict_process(memory_mb, uid)
        random.seed(seed)
        with contextlib.suppress(ImportError):
            import numpy as np

            np.random.seed(seed % 2**32)
        module = load_policy_module(player_name, path)
    except BaseException as exc:
        error = {"startup_error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc(limit=5)}
        conn.send_bytes(json.dumps(error).encode())
        return
    conn.send_bytes(b'{"ready": true}')

    while True:
        try:
            request = json.loads(conn.recv_bytes())
        except (EOFError, OSError, KeyboardInterrupt):
            return
        if request is None:
            return
        request_id = request["request_id"]
        try:
            actions = module.on_step(request["observation"])
            data = json.dumps({"request_id": request_id, "actions": actions}, default=_json_default).encode()
        except BaseException as exc:
            error = {
                "request_id": request_id,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": _bot_traceback(exc),
            }
            data = json.dumps(error).encode()
        conn.send_bytes(data)


class PolicyController:
    """Runner-side handle for one bot worker.

    `send` and `receive` are split so that all bots compute their step in parallel.
    A decision that misses the deadline counts as an error; after `max_errors` errors
    the bot is disabled for the rest of the day.
    """

    def __init__(
        self,
        player_name: str,
        path: str,
        *,
        seed: int,
        timeout: float,
        max_errors: int,
        memory_mb: int = 1024,
        uid: int = NOBODY_ID,
        startup_timeout: float = 60.0,
    ) -> None:
        self.player_name = player_name
        self.timeout = max(float(timeout), 0.001)
        self.max_errors = max(int(max_errors), 1)
        self.disabled = False
        self.decisions = 0
        self.timeouts = 0
        self.skipped_steps = 0
        self.errors = 0
        self.error_samples: list[str] = []
        self._next_request_id = 0
        self._awaiting: int | None = None
        self._late: int | None = None
        """Request that timed out but whose worker may still be computing; its answer is discarded."""

        ctx = mp.get_context("spawn")
        self._conn, child_conn = ctx.Pipe(duplex=True)
        self.process = ctx.Process(
            target=policy_worker, args=(child_conn, player_name, path, seed, memory_mb, uid), daemon=True
        )
        self.process.start()
        child_conn.close()

        # Generous: submissions are already import-checked by the arena's validation, and a stalled VM can
        # delay a fresh interpreter by seconds; failing here would cost the bot a whole trading day.
        if not self._conn.poll(startup_timeout):
            self._fail(f"bot import exceeded {startup_timeout}s timeout")
            return
        message = self._recv()
        if message is not None and "startup_error" in message:
            self._fail(f"startup error: {message['startup_error']}\n{message.get('traceback', '')}")

    # --- Public API ---

    def send(self, observation: dict, step: int) -> None:
        if self.disabled:
            return
        while self._late is not None and self._conn.poll(0):
            message = self._recv()
            if message is None:
                return
            if message.get("request_id") == self._late:
                self._late = None
        if self._late is not None:
            # A timed-out decision is still running: the bot misses this step. Not an error by
            # itself (the timeout already was), so one slow call cannot disable the bot.
            self.skipped_steps += 1
            return
        request_id = self._next_request_id
        self._next_request_id += 1
        try:
            self._conn.send_bytes(json.dumps({"request_id": request_id, "observation": observation}).encode())
        except OSError as exc:
            self._fail(f"step {step}: bot process is gone ({exc})")
            return
        self._awaiting = request_id

    def receive(self, deadline: float, step: int) -> list:
        """Wait (until `deadline`, a time.monotonic() value) for the pending decision."""
        while not self.disabled and self._awaiting is not None:
            if not self._conn.poll(max(deadline - time.monotonic(), 0.0)):
                self._late, self._awaiting = self._awaiting, None
                self.timeouts += 1
                self._record_error(f"step {step}: on_step exceeded {self.timeout}s timeout")
                return []
            message = self._recv()
            if message is None:
                return []
            if message.get("request_id") != self._awaiting:
                continue
            self._awaiting = None
            if "error" in message:
                self._record_error(f"step {step}: {message['error']}\n{message.get('traceback', '')}")
                return []
            self.decisions += 1
            return self._normalize(message.get("actions"), step)
        return []

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._conn.send_bytes(b"null")
        self.process.join(0.2)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(0.2)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
        with contextlib.suppress(Exception):
            self._conn.close()

    def stats(self) -> dict[str, Any]:
        return {
            "decisions": self.decisions,
            "timeouts": self.timeouts,
            "skipped_steps": self.skipped_steps,
            "errors": self.errors,
            "disabled": self.disabled,
            "error_samples": list(self.error_samples),
        }

    # --- Internals ---

    def _recv(self) -> dict | None:
        try:
            return json.loads(self._conn.recv_bytes(MAX_MESSAGE_BYTES))
        except (EOFError, OSError, ValueError) as exc:
            self._fail(f"bot process crashed or sent an invalid message ({type(exc).__name__}: {exc})")
            return None

    def _normalize(self, actions: Any, step: int) -> list:
        if actions is None:
            return []
        if isinstance(actions, dict):
            return [actions]
        if isinstance(actions, list):
            return actions
        self._record_error(f"step {step}: on_step must return a list of actions, a dict or None")
        return []

    def _record_error(self, message: str) -> None:
        self.errors += 1
        if len(self.error_samples) < MAX_ERROR_SAMPLES:
            self.error_samples.append(message)
        if self.errors >= self.max_errors:
            self._fail(f"disabled after {self.errors} errors")

    def _fail(self, message: str) -> None:
        if len(self.error_samples) < MAX_ERROR_SAMPLES:
            self.error_samples.append(message)
        self.disabled = True
        self._awaiting = self._late = None
        self.close()
