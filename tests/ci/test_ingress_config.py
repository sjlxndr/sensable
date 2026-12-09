# SPDX-License-Identifier: Apache-2.0
"""The ingress config template and compose posture (docs/specs/blue-green-standup.md, criteria 8
and 11). The real `nginx -t` runs in e2e; these are the Docker-free checks."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_template_carries_the_required_directives() -> None:
    t = (ROOT / "deploy" / "ingress" / "nginx.conf.template").read_text()
    assert "resolver 127.0.0.11 valid=10s;" in t
    assert "worker_shutdown_timeout 30s;" in t
    assert "proxy_read_timeout 1h;" in t
    assert "proxy_buffering off;" in t
    assert "client_max_body_size 25m;" in t
    assert 'proxy_set_header Connection "";' in t
    # the upstream is a server-written color, with no request header or path feeding it
    assert "set $upstream app-@@COLOR@@:8000;" in t
    assert "proxy_pass http://$upstream;" in t


def test_template_adds_no_forwarded_or_real_ip_trust() -> None:
    t = (ROOT / "deploy" / "ingress" / "nginx.conf.template").read_text()
    assert "real_ip" not in t
    assert "X-Forwarded" not in t
    assert "$http" not in t  # nothing client-controlled flows into the upstream name


def test_compose_ingress_publishes_no_host_port_and_sits_on_edge() -> None:
    doc = yaml.safe_load((ROOT / "compose.yaml").read_text())
    ingress = doc["services"]["ingress"]
    assert "ports" not in ingress
    assert ingress["networks"] == ["edge"]


def test_compose_each_color_mounts_active_color_read_only() -> None:
    doc = yaml.safe_load((ROOT / "compose.yaml").read_text())
    for color in ("app-blue", "app-green"):
        volumes = doc["services"][color]["volumes"]
        assert "./data/deploy:/deploy:ro" in volumes


def test_compose_pomerium_depends_on_the_ingress() -> None:
    doc = yaml.safe_load((ROOT / "compose.yaml").read_text())
    assert "ingress" in doc["services"]["pomerium"]["depends_on"]
    assert "app" not in doc["services"]["pomerium"]["depends_on"]
