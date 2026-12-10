# SPDX-License-Identifier: Apache-2.0
"""The build ref the UI stamps in the corner: ./sensable computes it (tested in test_sensable.py),
compose passes it as a build arg to both colors, and the Dockerfile's web stage hands it to Vite."""

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _config(tmp_path: Path, env_extra: dict[str, str]) -> dict:
    shutil.copy2(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    for stub in ("secrets/pomerium.env", "data/app.env"):
        (tmp_path / stub).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / stub).touch()
    (tmp_path / ".env").write_text("")
    out = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "blue",
            "--profile",
            "green",
            "config",
            "--format",
            "json",
        ],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], **env_extra},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def test_both_colors_receive_the_build_ref_arg(tmp_path: Path):
    conf = _config(tmp_path, {"SENSABLE_BUILD_REF": "v9.9.9-2-gdeadbee"})
    for name in ("app-blue", "app-green"):
        args = conf["services"][name]["build"]["args"]
        assert args["SENSABLE_BUILD_REF"] == "v9.9.9-2-gdeadbee"


def test_the_build_ref_defaults_to_unknown(tmp_path: Path):
    conf = _config(tmp_path, {})
    assert conf["services"]["app-blue"]["build"]["args"]["SENSABLE_BUILD_REF"] == "unknown"


def test_dockerfile_web_stage_hands_the_ref_to_vite():
    # Textual: the property is the wiring in the Dockerfile. Building the web stage to prove the ref
    # reaches the bundle needs Docker and an npm ci (minutes), and the env-to-bundle step is Vite's,
    # exercised by every real image build; this pins that the Dockerfile declares and forwards the arg.
    web = (ROOT / "app" / "Dockerfile").read_text().split("AS web", 1)[1].split("AS build", 1)[0]
    assert "ARG SENSABLE_BUILD_REF" in web
    assert 'VITE_BUILD_REF="$SENSABLE_BUILD_REF" npm run build' in web
