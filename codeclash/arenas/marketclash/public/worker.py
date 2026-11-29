"""Only generic policy loading and byte transport live in the trading container."""

import os
import struct
import sys

from sandbox import policy_worker


class Connection:
    def __init__(self):
        self.reader = os.fdopen(os.dup(0), "rb", buffering=0)
        self.writer = os.fdopen(os.dup(1), "wb", buffering=0)

    def recv_bytes(self):
        header = self.reader.read(4)
        if len(header) != 4:
            raise EOFError
        size = struct.unpack("!I", header)[0]
        data = bytearray()
        while len(data) < size:
            part = self.reader.read(size - len(data))
            if not part:
                raise EOFError
            data.extend(part)
        return bytes(data)

    def send_bytes(self, data):
        packet = memoryview(struct.pack("!I", len(data)) + data)
        while packet:
            packet = packet[os.write(self.writer.fileno(), packet) :]


if __name__ == "__main__":
    conn = Connection()
    # Policy print/debug output must not corrupt its observation/action channel.
    debug = os.open("/tmp/policy-output.log", os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    os.dup2(debug, 1)
    os.dup2(debug, 2)
    os.close(debug)
    name, path, seed, memory = sys.argv[1:]
    policy_worker(conn, name, path, int(seed), int(memory))
