# SPDX-License-Identifier: Apache-2.0
"""``sensable`` command: ``serve`` (default) and admin helpers."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sensable")
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", help="run the web app (default)")
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104 - inside the container network
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("check-config", help="validate the site config and exit")
    sub.add_parser("schema", help="print the JSON Schema for config/sensable.yaml")
    st = sub.add_parser("setup", help="validate config, generate secrets, render service configs")
    st.add_argument("--root", default=".", help="repository root (default: current directory)")
    sub.add_parser("healthcheck", help="exit 0 if /healthz answers (for container health checks)")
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
    if args.cmd == "check-config":
        from .config import Settings, load_site_config

        s = Settings()
        try:
            cfg = load_site_config(s.config_file)
        except Exception as exc:
            print(f"config error: {exc}", file=sys.stderr)
            return 1
        print(
            f"ok: {len(cfg.auth.users)} users, {len(cfg.locations)} locations, "
            f"{len(cfg.alerts.rules)} rules"
        )
        return 0
    if args.cmd == "setup":
        from pathlib import Path

        from .setup import run

        return run(Path(args.root).resolve())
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

    import uvicorn

    from . import logs
    from .api.app import create_app
    from .config import Settings

    settings = Settings()
    logs.setup(settings.log_level)
    uvicorn.run(
        create_app(settings),
        host=getattr(args, "host", "0.0.0.0"),  # noqa: S104
        port=getattr(args, "port", 8000),
        log_config=None,
        proxy_headers=False,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
