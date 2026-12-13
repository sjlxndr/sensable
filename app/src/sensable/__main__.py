# SPDX-License-Identifier: Apache-2.0
"""``sensable`` command: ``serve`` (default) and admin helpers."""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import uvicorn
    from fastapi import FastAPI

# How long a stop waits for requests still running before cancelling them and tearing down
# (docs/specs/resource-limits.md). compose.yaml's stop_grace_period for the app covers this plus
# drain_grace_seconds.
SHUTDOWN_GRACE = 5


def build_server(app: FastAPI, host: str, port: int) -> uvicorn.Server:
    """The server `sensable serve` runs. Its shutdown first ends every `/api/v1/events` stream,
    as a demotion does: uvicorn waits for open connections before the lifespan teardown, and a
    stream otherwise stays open until the client goes."""
    import uvicorn

    class Server(uvicorn.Server):
        async def shutdown(self, sockets: Any = None) -> None:
            svc = app.state.svc
            if svc is not None:
                svc.bus.close()
            await super().shutdown(sockets)

    return Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            log_config=None,
            proxy_headers=False,
            server_header=False,
            timeout_graceful_shutdown=SHUTDOWN_GRACE,
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sensable")
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", help="run the web app (default)")
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104 - inside the container network
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("schema", help="print the JSON Schema for config/sensable.yaml")
    st = sub.add_parser("setup", help="validate config, generate secrets, render service configs")
    st.add_argument("--root", default=".", help="repository root (default: current directory)")
    st.add_argument("--check", action="store_true", help="validate only, writing nothing")
    sub.add_parser("healthcheck", help="exit 0 if /healthz answers (for container health checks)")
    sub.add_parser("role", help="print this container's blue/green role and readiness")
    sub.add_parser(
        "migration-pending",
        help="print whether the image's migrations are 'pending', 'current' or 'ahead' of the database",
    )
    rp = sub.add_parser(
        "render-pomerium",
        help="keep Pomerium's config rendered from setup's base and Sensable's users",
    )
    rp.add_argument("--base", default="/base", help="directory holding base.json")
    rp.add_argument("--users", default="/users", help="directory holding users.json")
    rp.add_argument("--out", default="/pomerium", help="directory to write config.yaml in")
    rp.add_argument(
        "--check", action="store_true", help="exit 0 if config.yaml is current, without writing"
    )
    args = parser.parse_args(argv)

    if args.cmd == "schema":
        import json

        from .config import site_config_schema
        from .designations.kind import installed as installed_types
        from .panels.kind import installed as installed_kinds

        schema = site_config_schema(installed_kinds(), installed_types())
        print(json.dumps(schema, indent=2))
        return 0
    if args.cmd == "setup":
        from pathlib import Path

        from .setup import run

        return run(Path(args.root).resolve(), check=args.check)
    if args.cmd == "render-pomerium":
        import signal
        from pathlib import Path

        from . import logs, pomerium

        logs.setup("INFO")
        dirs = Path(args.base), Path(args.users), Path(args.out)
        if args.check:
            return 0 if pomerium.current(*dirs) else 1
        # As a container's PID 1 an unhandled SIGTERM is ignored until Docker kills it.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        return pomerium.run(*dirs)
    if args.cmd == "healthcheck":
        import urllib.request

        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=3) as r:
                return 0 if r.status == 200 else 1
        except OSError:
            return 1
    if args.cmd == "role":
        # The readiness/role probe ./sensable polls through `docker compose exec` during a handoff.
        # Prints `role=<role> ready=<0|1> echo=<observed active_color>`; exit 0 when the server
        # answered, 1 when it is unreachable. The echo lets ./sensable confirm the container has
        # observed the active_color value it just wrote, closing the sub-poll stale-read window
        # (docs/specs/blue-green-standup.md).
        import json
        import urllib.error
        import urllib.request

        try:
            try:
                resp = urllib.request.urlopen("http://127.0.0.1:8000/readyz", timeout=5)
                code, body = resp.status, resp.read()
            except urllib.error.HTTPError as exc:  # 503 while not active, or not yet ready
                code, body = exc.code, exc.read()
        except OSError:
            print("role=unreachable ready=0")
            return 1
        try:
            doc = json.loads(body)
            role, ec = doc.get("role", "unknown"), doc.get("echo", "unknown")
        except ValueError:
            role, ec = "unknown", "unknown"
        print(f"role={role} ready={1 if code == 200 else 0} echo={ec}")
        return 0
    if args.cmd == "migration-pending":
        import asyncio

        from sqlalchemy.ext.asyncio import create_async_engine

        from .config import Settings
        from .storage import migrate

        async def _check() -> str:
            engine = create_async_engine(Settings().database_url)
            try:
                return await migrate.classify(engine)
            finally:
                await engine.dispose()

        # fresh/behind: a cutover would upgrade; at-head: current; ahead: a newer image migrated it,
        # so a cutover leaves the schema as-is (skip-upgrade-when-ahead).
        report = {"fresh": "pending", "behind": "pending", "at-head": "current", "ahead": "ahead"}
        print(report[asyncio.run(_check())])
        return 0

    from . import logs
    from .api.app import create_app
    from .config import Settings

    settings = Settings()
    logs.setup(settings.log_level)
    build_server(
        create_app(settings),
        host=getattr(args, "host", "0.0.0.0"),  # noqa: S104
        port=getattr(args, "port", 8000),
    ).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
