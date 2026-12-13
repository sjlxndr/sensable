# SPDX-License-Identifier: Apache-2.0
"""`sensable serve` stops cleanly: an open event stream does not hold the stop, a request that
never returns is cancelled after SHUTDOWN_GRACE, and a server that did not start exits 3.
Spec: docs/specs/resource-limits.md, In scope items 1 to 3."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, site_config
from .transports import TRANSPORTS


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# A site config naming no panel kind or designation type, so the test runs with every kind
# folder deleted (.github/kind-removal).
SITE = """\
site: {name: Test Site, timezone: UTC}
auth:
  users: [{email: admin@example.com, roles: [admin]}]
"""


def _serve(tmp_path: Path, port: int) -> subprocess.Popen[str]:
    (tmp_path / "users").mkdir(exist_ok=True)
    (tmp_path / "sensable.yaml").write_text(SITE)
    env = {
        **os.environ,
        "SENSABLE_CONFIG_FILE": str(tmp_path / "sensable.yaml"),
        "SENSABLE_DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path}/s.db",
        "SENSABLE_USERS_DIR": str(tmp_path / "users"),
        "SENSABLE_STATIC_DIR": "",
        "SENSABLE_AUTH_VERIFIER": "lan-only",
    }
    env.pop("SENSABLE_TEST_DATABASE_URL", None)
    return subprocess.Popen(  # noqa: S603 - this interpreter and the package's own command
        [sys.executable, "-m", "sensable", "serve", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_healthy(port: int, proc: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        assert proc.poll() is None, proc.communicate()[0]
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(0.2)
    pytest.fail("sensable serve did not become healthy")


def _records(output: str) -> list[dict]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def test_an_open_event_stream_does_not_hold_the_stop(tmp_path: Path) -> None:
    port = _free_port()
    proc = _serve(tmp_path, port)
    stream = None
    try:
        _wait_healthy(port, proc)
        stream = socket.create_connection(("127.0.0.1", port))
        stream.sendall(b"GET /api/v1/events HTTP/1.1\r\nHost: localhost\r\n\r\n")
        stream.settimeout(5)
        got = b""
        while b"retry: 5000" not in got:
            chunk = stream.recv(4096)
            assert chunk, got
            got += chunk
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        try:
            output, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("sensable serve was still running 10 s after SIGTERM")
        assert time.monotonic() - start < 10
    finally:
        if stream is not None:
            stream.close()
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    records = _records(output)
    msgs = [r["msg"] for r in records]
    assert "Sensable parked" in msgs, output
    assert [r for r in records if r["level"] in ("error", "critical")] == []


async def test_a_request_that_never_returns_is_cancelled_and_the_teardown_runs(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    app = create_app(
        settings, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )

    async def hang() -> None:
        await asyncio.Event().wait()

    from sensable.__main__ import SHUTDOWN_GRACE, build_server

    app.add_api_route("/hang", hang)
    port = _free_port()
    server = build_server(app, "127.0.0.1", port)
    assert server.config.timeout_graceful_shutdown == SHUTDOWN_GRACE == 5
    caplog.set_level(logging.INFO, logger="sensable")
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn's Server offers no event to wait on
        await asyncio.sleep(0.05)
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"GET /hang HTTP/1.1\r\nHost: localhost\r\nX-Test-User: admin@example.com\r\n\r\n")
    await writer.drain()
    await asyncio.sleep(0.5)
    server.should_exit = True  # what uvicorn's SIGTERM handler sets
    await asyncio.wait_for(task, timeout=15)
    writer.close()
    assert "Sensable parked" in [r.getMessage() for r in caplog.records]


def test_a_server_that_did_not_start_exits_3(tmp_path: Path) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        proc = _serve(tmp_path, int(taken.getsockname()[1]))
        try:
            output, _ = proc.communicate(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    assert proc.returncode == 3, output
