"""Run policies in separate containers, reusing the engine's controller semantics."""

import os
import select
import struct
import subprocess
import time
from pathlib import Path

from market.sandbox import MAX_MESSAGE_BYTES, PolicyController


class PipeConnection:
    def __init__(self, process):
        self.process = process
        self.buffer = bytearray()
        self.eof = False

    def _ready(self):
        if len(self.buffer) < 4:
            return False
        size = struct.unpack("!I", self.buffer[:4])[0]
        return size > MAX_MESSAGE_BYTES or len(self.buffer) >= size + 4

    def poll(self, timeout=0):
        deadline = time.monotonic() + timeout
        while not self._ready() and not self.eof:
            if not select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                return False
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                self.eof = True
            self.buffer.extend(chunk)
        return True

    def recv_bytes(self, maxlength=MAX_MESSAGE_BYTES):
        if len(self.buffer) < 4:
            raise EOFError
        size = struct.unpack("!I", self.buffer[:4])[0]
        if size > maxlength:
            raise OSError("policy response exceeds message limit")
        if len(self.buffer) < size + 4:
            raise EOFError
        data = bytes(self.buffer[4 : size + 4])
        del self.buffer[: size + 4]
        return data

    def send_bytes(self, data):
        packet = memoryview(struct.pack("!I", len(data)) + data)
        while packet:
            written = os.write(self.process.stdin.fileno(), packet)
            packet = packet[written:]

    def close(self):
        self.process.stdin.close()
        self.process.stdout.close()


class ProcessHandle:
    def __init__(self, process):
        self.process = process

    def join(self, seconds=None):
        try:
            self.process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            pass

    def is_alive(self):
        return self.process.poll() is None

    def terminate(self):
        self.process.terminate()

    def kill(self):
        self.process.kill()


class ContainerPolicyController(PolicyController):
    containers = {}
    diagnostic_root = None
    day_numbers = {}

    def __init__(self, player_name, path, *, seed, timeout, max_errors, memory_mb=1024, uid=None):
        self.player_name = player_name
        self.timeout, self.max_errors = max(timeout, 0.001), max(max_errors, 1)
        self.disabled = False
        self.decisions = self.timeouts = self.skipped_steps = self.errors = 0
        self.error_samples = []
        self._next_request_id = 0
        self._awaiting = self._late = None
        self.container = self.containers[player_name]
        process = subprocess.Popen(
            [
                "docker",
                "exec",
                "-i",
                "-u",
                "65534:65534",
                self.container,
                "python",
                "-u",
                "/opt/marketclash/worker.py",
                player_name,
                path,
                str(seed),
                str(memory_mb),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self.process, self._conn = ProcessHandle(process), PipeConnection(process)
        day = self.day_numbers.get(player_name, 0)
        self.day_numbers[player_name] = day + 1
        self.diagnostic = Path(self.diagnostic_root) / player_name / f"day_{day}.txt"
        self.diagnostic.parent.mkdir(parents=True, exist_ok=True)
        if not self._conn.poll(60):
            self._fail("bot import exceeded 60s timeout")
        else:
            message = self._recv()
            if message is not None and "startup_error" in message:
                self._fail(f"startup error: {message['startup_error']}\n{message.get('traceback', '')}")

    def close(self):
        try:
            super().close()
        finally:
            # End this trading day's processes. Developer containers are never touched.
            cleanup = """import os, signal
for name in os.listdir('/proc'):
    if name.isdigit():
        try:
            if os.stat('/proc/' + name).st_uid == 65534:
                os.kill(int(name), signal.SIGKILL)
        except (FileNotFoundError, ProcessLookupError):
            pass
"""
            subprocess.run(
                ["docker", "exec", "-u", "0", self.container, "python", "-c", cleanup], check=True, capture_output=True
            )
            subprocess.run(
                ["docker", "cp", f"{self.container}:/tmp/policy-output.log", str(self.diagnostic)],
                capture_output=True,
                check=False,
            )
