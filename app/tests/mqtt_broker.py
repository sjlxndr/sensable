# SPDX-License-Identifier: Apache-2.0
"""A minimal MQTT 3.1.1 broker for connection tests: one client at a time.

It answers CONNECT, SUBSCRIBE and PINGREQ, takes PUBLISH, and sends a test's messages to the
client. Like Mosquitto with a password file, it refuses a CONNECT whose username or password is
not the one it was given (CONNACK return code 5), so a test cannot pass on a client that sent the
wrong credentials.
"""

from __future__ import annotations

import asyncio
import ssl
import struct
from dataclasses import dataclass, field


def _length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _string(b: bytes, at: int) -> tuple[bytes, int]:
    (n,) = struct.unpack_from("!H", b, at)
    return b[at + 2 : at + 2 + n], at + 2 + n


@dataclass
class Broker:
    username: str
    password: str
    tls: ssl.SSLContext | None = None
    port: int = 0
    connects: list[tuple[str, str, str]] = field(default_factory=list)
    """(client ID, username, password) of each CONNECT, accepted or not."""
    subscriptions: list[str] = field(default_factory=list)
    published: list[tuple[str, bytes]] = field(default_factory=list)
    _server: asyncio.Server | None = None
    _writer: asyncio.StreamWriter | None = None
    subscribed: asyncio.Event = field(default_factory=asyncio.Event)

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=self.tls)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._writer is not None:
            self._writer.close()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def send(self, topic: str, payload: bytes, retain: bool = False) -> None:
        """A QoS 0 PUBLISH to the connected client, with the retain flag when ``retain``."""
        assert self._writer is not None, "no client connected"
        t = topic.encode()
        body = struct.pack("!H", len(t)) + t + payload
        self._writer.write((b"\x31" if retain else b"\x30") + _length(len(body)) + body)
        await self._writer.drain()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        try:
            while True:
                head = await reader.readexactly(1)
                n, shift = 0, 0
                while True:
                    (b,) = await reader.readexactly(1)
                    n |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                body = await reader.readexactly(n)
                kind = head[0] >> 4
                if kind == 1 and not self._connect(body, writer):
                    break
                if kind == 3:
                    self._publish(head[0], body, writer)
                elif kind == 8:
                    self._subscribe(body, writer)
                elif kind == 12:
                    writer.write(b"\xd0\x00")
                elif kind == 14:
                    break
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    def _connect(self, body: bytes, writer: asyncio.StreamWriter) -> bool:
        _, at = _string(body, 0)
        flags = body[at + 1]
        client, at = _string(body, at + 4)
        user = password = b""
        if flags & 0x80:
            user, at = _string(body, at)
        if flags & 0x40:
            password, at = _string(body, at)
        self.connects.append((client.decode(), user.decode(), password.decode()))
        ok = user.decode() == self.username and password.decode() == self.password
        writer.write(b"\x20\x02\x00" + (b"\x00" if ok else b"\x05"))
        return ok

    def _publish(self, head: int, body: bytes, writer: asyncio.StreamWriter) -> None:
        topic, at = _string(body, 0)
        qos = (head >> 1) & 3
        if qos:
            (pid,) = struct.unpack_from("!H", body, at)
            at += 2
            writer.write(b"\x40\x02" + struct.pack("!H", pid))
        self.published.append((topic.decode(), body[at:]))

    def _subscribe(self, body: bytes, writer: asyncio.StreamWriter) -> None:
        (pid,) = struct.unpack_from("!H", body, 0)
        at, granted = 2, b""
        while at < len(body):
            topic, at = _string(body, at)
            granted += bytes([body[at] & 3])
            at += 1
            self.subscriptions.append(topic.decode())
        writer.write(b"\x90" + _length(2 + len(granted)) + struct.pack("!H", pid) + granted)
        self.subscribed.set()
