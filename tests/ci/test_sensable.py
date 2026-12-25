# SPDX-License-Identifier: Apache-2.0
"""The `./sensable` blue/green verbs, driven against a fake `docker`
(docs/specs/blue-green-standup.md, acceptance criteria 5, 9, 10, 11).

The fake records every `docker` call and answers `compose exec ... sensable role` from the
active_color file, so it mimics the app watchers reacting instantly: brief-pause has two settled
roles, so a color is active when it is the active color and parked otherwise, and every role report
carries the echo (the observed active_color, or `none` when it is neutral) that ./sensable matches.
FAKE_STUCK_COLOR names a color that never promotes (stays parked), for the abort path;
FAKE_WONT_PARK names a color that will not stand down during a quiesce, for the hard-stop path.
"""

from __future__ import annotations

import os
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

FAKE_DOCKER = r"""#!/usr/bin/env bash
work="$FAKE_WORK"
ac() { tr -d '[:space:]' < "$work/data/deploy/active_color" 2>/dev/null || echo blue; }
printf 'VERSION=%s PROFILES=%s AC=%s ARGS=%s\n' "${SENSABLE_VERSION-<unset>}" "${COMPOSE_PROFILES:-}" "$(ac)" "$*" >> "$FAKE_DOCKER_LOG"
# What a client reads its options from (docs/specs/hardening-items.md, criterion 4).
case "$*" in *mosquitto_pub*) cat > "$FAKE_DOCKER_STDIN" ;; esac
# Record the build ref compose would stamp, so a test can check ./sensable computed it.
case "$*" in *" build "*|*" build") printf 'BUILD_REF=%s\nREVISION=%s\n' "${SENSABLE_BUILD_REF:-}" "${SENSABLE_REVISION:-}" >> "$FAKE_DOCKER_LOG" ;; esac

case "$*" in
  "compose version --short") echo 2.40.0 ;;
  "compose config --quiet") ;;
  "compose ps -q app-blue") echo cid-blue ;;
  "compose ps -q app-green") echo cid-green ;;
  # backup's look at what is running; FAKE_RUNNING_FAIL fails it, a step backup never wraps in die.
  "compose ps --services --status running")
    [[ -n "${FAKE_RUNNING_FAIL:-}" ]] && { echo "cannot connect to the Docker daemon" >&2; exit 1; } ;;
  # FAKE_RENDERER: the project has a pomerium-render container (running or stopped).
  "compose ps -aq pomerium-render")
    [[ -n "${FAKE_PS_FAIL:-}" ]] && { echo "invalid compose project" >&2; exit 1; }
    [[ -n "${FAKE_RENDERER:-}" ]] && echo cid-render ;;
esac
# FAKE_RENDER_FAIL makes bringing the renderer up fail, as Compose does on a missing image.
if [[ "$*" == "compose up -d --no-deps pomerium-render" && -n "${FAKE_RENDER_FAIL:-}" ]]; then
  echo "Error response from daemon: no such image" >&2; exit 1
fi

# The first-rollout query for the pre-blue/green `app` container, by its Compose labels. Anchored at
# the end so service=app does not also match service=app-blue / service=app-green, and the project
# must be sensable (compose.yaml's `name:`), so a wrong compose_project default matches nothing here.
if [[ "$*" == *"--filter label=com.docker.compose.service=app" ]]; then
  [[ "$*" == *"project=sensable "* && -n "${FAKE_LEGACY_APP:-}" ]] && echo "$FAKE_LEGACY_APP"
  exit 0
fi
# standup's lookup of the active color's container by its Compose labels. Like Docker, the label
# query alone also finds a one-off `compose run` container; excluding those leaves the stack's own.
# Only project sensable (compose.yaml's `name:`) has containers. FAKE_NO_CONTAINER names a color
# with no container at all; FAKE_LOOKUP_FAIL fails the query.
if [[ "$1 $2" == "ps -aq" && "$*" == *"label=com.docker.compose.service=app-"* ]]; then
  [[ -n "${FAKE_LOOKUP_FAIL:-}" ]] && { echo "cannot connect to the Docker daemon" >&2; exit 1; }
  [[ "$*" == *"label=com.docker.compose.project=sensable "* ]] || exit 0
  all="$*"; svc="${all##*label=com.docker.compose.service=}"; svc="${svc%% *}"; color="${svc#app-}"
  [[ "$color" == "${FAKE_NO_CONTAINER:-}" ]] && exit 0
  echo "cid-$color"
  [[ "$*" == *"label=com.docker.compose.oneoff=False"* ]] || echo "cid-$color-oneoff"
  exit 0
fi
# The image a container runs; FAKE_INSPECT_FAIL fails it.
if [[ "$1 $2 $3" == "inspect --format {{.Image}}" ]]; then
  [[ -n "${FAKE_INSPECT_FAIL:-}" ]] && { echo "Error: No such object: $4" >&2; exit 1; }
  [[ $# -eq 4 && "$4" == cid-* ]] || { echo "Error: unexpected inspect: $*" >&2; exit 1; }
  echo "sha256:img-${4#cid-}"; exit 0
fi
# FAKE_IMAGE_MISSING: `docker image inspect` finds no image. FAKE_PULL_FAIL fails a pull, by
# `docker pull` or `docker compose pull`, as Docker does for a tag the registry lacks.
if [[ "$1 $2" == "image inspect" && -n "${FAKE_IMAGE_MISSING:-}" ]]; then
  echo "Error response from daemon: No such image: $3" >&2; exit 1
fi
if [[ ( "$1" == pull || "$1 $2" == "compose pull" ) && -n "${FAKE_PULL_FAIL:-}" ]]; then
  echo "Error response from daemon: manifest unknown" >&2; exit 1
fi
# FAKE_TAG_FAIL fails `docker tag`.
if [[ "$1" == tag && -n "${FAKE_TAG_FAIL:-}" ]]; then
  echo "Error response from daemon: no such image" >&2; exit 1
fi
# The ingress reload; FAKE_RELOAD_FAIL makes it fail so the restore path can be tested.
if [[ "$*" == *"ingress nginx "*"-s reload"* ]]; then
  [[ -n "${FAKE_RELOAD_FAIL:-}" ]] && exit 1
  exit 0
fi

# compose exec -T app-<color> sensable <role|migration-pending>
if [[ "$1 $2 $3" == "compose exec -T" ]]; then
  svc="$4"; sub="$6"
  color="${svc#app-}"
  cur="$(ac)"; fecho="$cur"; case "$cur" in blue|green) ;; *) fecho=none ;; esac
  if [[ "$sub" == role ]]; then
    # A color that will not stand down during a quiesce keeps reporting a transitional stopping.
    if [[ "$color" == "${FAKE_WONT_PARK:-}" && "$color" != "$cur" ]]; then
      echo "role=stopping ready=0 echo=$fecho"; exit 0
    fi
    # A color that never promotes stays parked even when the file names it.
    if [[ "$color" == "${FAKE_STUCK_COLOR:-}" ]]; then echo "role=parked ready=0 echo=$fecho"; exit 0; fi
    if [[ "$color" == "$cur" ]]; then echo "role=active ready=1 echo=$fecho"
    else echo "role=parked ready=0 echo=$fecho"; fi
  elif [[ "$sub" == migration-pending ]]; then
    # FAKE_MIGRATION=fail: the question itself fails, as an exec into a broken container does.
    [[ "${FAKE_MIGRATION:-}" == fail ]] && { echo "exec failed" >&2; exit 1; }
    echo "${FAKE_MIGRATION:-current}"
  fi
fi
exit 0
"""


def _repo(tmp_path: Path, env: str = "COMPOSE_PROFILES=dev\n") -> Path:
    work = tmp_path / "work"
    (work / "config").mkdir(parents=True)
    (work / "config" / "sensable.yaml").write_text("site:\n  name: t\n")
    (work / ".env").write_text(env)
    (work / "secrets").mkdir()
    (work / "secrets" / "mqtt_zigbee2mqtt.txt").write_text("pw\n")
    (work / "data" / "deploy").mkdir(parents=True)
    (work / "data" / "deploy" / "active_color").write_text("blue\n")
    (work / "data" / "ingress").mkdir(parents=True)
    # the ingress template the wrapper substitutes on cutover
    tmpl = work / "deploy" / "ingress"
    tmpl.mkdir(parents=True)
    (tmpl / "nginx.conf.template").write_text(
        (ROOT / "deploy" / "ingress" / "nginx.conf.template").read_text()
    )
    (work / "data" / "ingress" / "nginx.conf").write_text("set $upstream app-blue:8000;\n")
    return work


def _tag(work: Path, *tags: str) -> Path:
    """Make `work` a git checkout whose HEAD carries `tags`, whatever the developer's git config."""
    git = ["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    git += ["-c", "tag.gpgSign=false", "-c", "commit.gpgSign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "c"], check=True)
    for t in tags:
        subprocess.run([*git, "tag", t], check=True)
    return work


def run(work: Path, *args: str, **extra: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = work / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    log = work / "docker.log"
    log.write_text("")
    # ./sensable cd's to its own dir; copy it into the work tree so it operates there.
    script = work / "sensable"
    if not script.exists():
        script.write_text((ROOT / "sensable").read_text())
        script.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "FAKE_DOCKER_LOG": str(log),
        "FAKE_DOCKER_STDIN": str(work / "docker.stdin"),
        "FAKE_WORK": str(work),
        "SENSABLE_CUTOVER_TIMEOUT": "2",
        "SENSABLE_POLL_INTERVAL": "0.1",
        **extra,
    }
    r = subprocess.run(
        [str(script), *args], cwd=work, env=env, capture_output=True, text=True, check=False
    )
    return r, log.read_text().splitlines()


def calls(lines: list[str]) -> list[str]:
    return [ln.split("ARGS=", 1)[1] for ln in lines if "ARGS=" in ln]


def calls_with_ac(lines: list[str]) -> list[tuple[str, str]]:
    out = []
    for ln in lines:
        if "ARGS=" in ln:
            ac = ln.split("AC=", 1)[1].split(" ARGS=", 1)[0]
            out.append((ac, ln.split("ARGS=", 1)[1]))
    return out


# ---- criterion 10: #150, config from .env ----
def test_pair_uses_the_app_env_base_topic(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    # cmd_pair reads the Zigbee2MQTT base topic setup wrote to data/app.env (docs/specs/transports.md).
    (work / "data" / "app.env").write_text(
        'SENSABLE_TRANSPORTS=["zigbee2mqtt"]\nSENSABLE_ZIGBEE2MQTT_BASE_TOPIC=zt\n'
    )
    r, lines = run(work, "pair", "30")
    assert r.returncode == 0, r.stderr
    (pub,) = [c for c in calls(lines) if "mosquitto_pub" in c]
    assert "zt/bridge/request/permit_join" in pub
    # The password reaches the client on stdin, never in an argv `ps` shows.
    assert "-o /dev/stdin" in pub and "-P" not in pub.split() and "pw" not in pub.split()
    assert (work / "docker.stdin").read_text() == "-u zigbee2mqtt\n-P pw\n"


def test_build_stamps_the_checkouts_version_tag(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    # A git checkout with a tag at HEAD: ./sensable stamps that tag as the build ref, which compose
    # then passes to the image build (web VersionStamp.svelte shows it).
    git_env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    subprocess.run(["git", "init", "-q"], cwd=work, env=git_env, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        cwd=work,
        env=git_env,
        check=True,
    )
    subprocess.run(["git", "tag", "v3.2.1"], cwd=work, env=git_env, check=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=work,
        env=git_env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    r, lines = run(work, "build")
    assert r.returncode == 0, r.stderr
    assert "BUILD_REF=v3.2.1" in lines
    # The full commit, for the image's org.opencontainers.image.revision label (release-0.1.0.md).
    assert f"REVISION={head}" in lines


def test_build_outside_a_git_checkout_stamps_revision_unknown(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    # Stop git's search at tmp_path, so a temp dir inside some other checkout still counts as none.
    r, lines = run(work, "build", GIT_CEILING_DIRECTORIES=str(tmp_path))
    assert r.returncode == 0, r.stderr
    assert "REVISION=unknown" in lines


def test_setup_uses_the_env_image_and_version(tmp_path: Path) -> None:
    # version-from-checkout.md criterion 5: a locally built image's tag comes from the shell.
    work = _repo(tmp_path, "COMPOSE_PROFILES=dev\nSENSABLE_IMAGE=myimg\n")
    r, lines = run(
        work, "check", SENSABLE_VERSION="v9"
    )  # check runs the image, nothing destructive
    assert r.returncode == 0, r.stderr
    assert any("myimg:v9" in c for c in calls(lines))


# ---- renderer-follows-setup.md: setup brings pomerium-render onto the image it ran ----
RENDER_UP = "compose up -d --no-deps pomerium-render"


def test_setup_brings_the_renderer_onto_its_image(tmp_path: Path) -> None:
    # Criterion 1: after setup has run in the image, an existing renderer is brought up on it, so
    # an old renderer does not write setup's new config back.
    work = _repo(tmp_path)
    r, lines = run(work, "setup", FAKE_RENDERER="1")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    setup_at = next(
        i for i, c in enumerate(cs) if c.startswith("run ") and c.endswith(" setup --root /work")
    )
    assert RENDER_UP in cs
    assert setup_at < cs.index(RENDER_UP)


def test_setup_and_up_create_no_renderer_before_the_first_up(tmp_path: Path) -> None:
    # Criterion 2: with no renderer container, setup creates none and exits 0, and so does up.
    work = _repo(tmp_path)
    r, lines = run(work, "setup")
    assert r.returncode == 0, r.stderr
    assert not any("up" in c and "pomerium-render" in c for c in calls(lines))
    r, lines = run(work, "up")
    assert r.returncode == 0, r.stderr
    assert any("compose up -d --remove-orphans" in c for c in calls(lines))


def test_setup_fails_when_the_renderer_cannot_come_up(tmp_path: Path) -> None:
    # Criterion 3: a failed renderer up is reported, not swallowed.
    work = _repo(tmp_path)
    r, _ = run(work, "setup", FAKE_RENDERER="1", FAKE_RENDER_FAIL="1")
    assert r.returncode != 0
    assert "no such image" in r.stderr


def test_setup_fails_when_it_cannot_ask_for_the_renderer(tmp_path: Path) -> None:
    # A failed `compose ps` is an error, not "no renderer": setup must not exit 0 with the renderer
    # left on its old image.
    work = _repo(tmp_path)
    r, lines = run(work, "setup", FAKE_PS_FAIL="1")
    assert r.returncode != 0
    assert RENDER_UP not in calls(lines)


def test_switches_and_check_leave_the_renderer_alone(tmp_path: Path) -> None:
    # Criterion 4: standup, cutover and check name no pomerium-render, so no switch rewrites
    # Pomerium's config (blue-green-standup.md).
    for i, args in enumerate([("standup", "green"), ("cutover", "green"), ("check",)]):
        work = _repo(tmp_path / str(i))
        r, lines = run(work, *args, FAKE_RENDERER="1")
        assert r.returncode == 0, (args, r.stderr)
        assert not any("pomerium-render" in c for c in calls(lines)), args


# ---- criterion 9/11: up preserves profiles and removes orphans ----
def test_up_preserves_operator_profiles_and_removes_orphans(tmp_path: Path) -> None:
    work = _repo(tmp_path, "COMPOSE_PROFILES=dev,timescale\n")
    r, lines = run(work, "up")
    assert r.returncode == 0, r.stderr
    up = next(ln for ln in lines if "ARGS=compose up -d --remove-orphans" in ln)
    profiles = up.split("PROFILES=", 1)[1].split(" AC=", 1)[0].split(",")
    assert {"dev", "timescale", "blue"} <= set(profiles)


# ---- criterion 9: standup, retire, status ----
def test_standup_brings_up_only_the_idle_color_and_reports_migration(tmp_path: Path) -> None:
    work = _repo(tmp_path)  # active blue
    r, lines = run(work, "standup", "green", FAKE_MIGRATION="pending")
    assert r.returncode == 0, r.stderr
    assert any("compose up -d --no-deps app-green" in c for c in calls(lines))
    assert not any("app-blue" in c and "up -d" in c for c in calls(lines))
    assert "migration" in r.stdout.lower()


# ---- standup-keeps-previous-image.md ----
def _index(cs: list[str], needle: str) -> int:
    return next(i for i, c in enumerate(cs) if needle in c)


def test_standup_tags_the_active_colors_image_before_it_builds(tmp_path: Path) -> None:
    # Criteria 1 and 5: the stack's own container only, tagged before the build.
    work = _repo(tmp_path)  # active blue
    r, lines = run(work, "standup", "green")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert "tag sha256:img-blue sensable:local-previous" in cs, cs
    assert _index(cs, "tag sha256:img-blue") < _index(cs, "compose build app-green")
    assert "tagged app-blue's image as sensable:local-previous" in r.stdout


def test_standup_names_the_tag_after_the_app_image(tmp_path: Path) -> None:
    # Criterion 2.
    work = _repo(tmp_path, "COMPOSE_PROFILES=dev\nSENSABLE_IMAGE=myimg\n")
    r, lines = run(work, "standup", "green", SENSABLE_VERSION="v9")
    assert r.returncode == 0, r.stderr
    assert "tag sha256:img-blue myimg:v9-previous" in calls(lines)


def test_standup_without_an_active_container_tags_nothing(tmp_path: Path) -> None:
    # Criterion 3.
    work = _repo(tmp_path)  # active blue
    r, lines = run(work, "standup", "green", FAKE_NO_CONTAINER="blue")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert not [c for c in cs if c.startswith("tag ")], cs
    assert "app-blue has no container; sensable:local-previous left as it was" in r.stdout
    assert any("compose up -d --no-deps app-green" in c for c in cs)


def test_standup_stops_before_the_build_when_tagging_fails(tmp_path: Path) -> None:
    # Criterion 4, and Behavior 1's failed lookup.
    for switch in ("FAKE_TAG_FAIL", "FAKE_INSPECT_FAIL", "FAKE_LOOKUP_FAIL"):
        work = _repo(tmp_path / switch)
        r, lines = run(work, "standup", "green", **{switch: "1"})
        assert r.returncode != 0, switch
        assert not [c for c in calls(lines) if "build" in c], (switch, calls(lines))


def test_retire_removes_the_idle_color_only(tmp_path: Path) -> None:
    work = _repo(tmp_path)  # active blue
    r, lines = run(work, "retire", "green")
    assert r.returncode == 0, r.stderr
    assert any("compose rm -sf app-green" in c for c in calls(lines))


def test_retire_refuses_the_active_color(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    r, _ = run(work, "retire", "blue")
    assert r.returncode != 0
    assert "active" in r.stderr.lower()


# ---- criterion 5: cutover ordering and abort ----
def test_cutover_quiesces_then_promotes_then_switches(tmp_path: Path) -> None:
    work = _repo(tmp_path)  # active blue -> green
    r, lines = run(work, "cutover", "green")
    assert r.returncode == 0, r.stderr
    assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"
    assert "app-green" in (work / "data" / "ingress" / "nginx.conf").read_text()
    pairs = calls_with_ac(lines)
    cs = [c for _, c in pairs]
    reload_at = next(i for i, c in enumerate(cs) if "ingress nginx" in c and "-s reload" in c)
    # Quiesce first: the old color is probed for parked while the file reads neutral, before anything
    # else. Reordering (promoting the target before the old color is confirmed parked) fails this.
    blue_parked_at = next(
        i
        for i, (ac, c) in enumerate(pairs)
        if ac == "none" and "exec -T app-blue sensable role" in c
    )
    green_active_at = next(
        i
        for i, (ac, c) in enumerate(pairs)
        if ac == "green" and "exec -T app-green sensable role" in c and i < reload_at
    )
    assert blue_parked_at < green_active_at < reload_at


def test_cutover_aborts_by_standing_the_target_down_first(tmp_path: Path) -> None:
    work = _repo(tmp_path)  # active blue; green never promotes
    r, lines = run(work, "cutover", "green", FAKE_STUCK_COLOR="green")
    assert r.returncode != 0
    assert (work / "data" / "deploy" / "active_color").read_text() == "blue\n"  # restored
    cs = calls(lines)
    assert not any("ingress nginx" in c and "-s reload" in c for c in cs)  # traffic never moved
    # The abort stands the target down THROUGH the neutral value before bringing the old color back:
    # there is a green role probe taken while the file reads neutral. Skipping the stand-down removes
    # it, so two colors could write at once (the failure criterion 5 names).
    pairs = calls_with_ac(lines)
    assert any(ac == "none" and "exec -T app-green sensable role" in c for ac, c in pairs), (
        "abort did not stand the target down through the neutral value before restoring the old color"
    )


def test_standup_refuses_the_already_active_color(tmp_path: Path) -> None:
    # Criterion 10: standup refuses the active color, since there is no idle color to stand up.
    work = _repo(tmp_path)  # active blue
    r, _ = run(work, "standup", "blue")
    assert r.returncode != 0
    assert "already the active color" in (r.stderr + r.stdout)


def test_up_writes_back_the_recovered_color_on_neutral(tmp_path: Path) -> None:
    # Criterion 10: an interrupted cutover left active_color neutral; `up` recovers the color the
    # ingress still names and writes it back, so the container does not stay parked forever.
    work = _repo(tmp_path)
    (work / "data" / "deploy" / "active_color").write_text("none\n")  # interrupted cutover
    (work / "data" / "ingress" / "nginx.conf").write_text("set $upstream app-green:8000;\n")
    r, _ = run(work, "up")
    assert r.returncode == 0, r.stderr
    assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"


def test_up_removes_the_legacy_app_before_starting_a_color(tmp_path: Path) -> None:
    # Criterion 12: the one-time upgrade removes the pre-blue/green `app` container before a color
    # starts, so the old writer is gone before the new one (no two-writer overlap).
    work = _repo(tmp_path)
    r, lines = run(work, "up", FAKE_LEGACY_APP="old-app-cid")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    stop_at = next(i for i, c in enumerate(cs) if "stop old-app-cid" in c)
    rm_at = next(i for i, c in enumerate(cs) if "rm -f old-app-cid" in c)
    up_at = next(i for i, c in enumerate(cs) if "compose up -d --remove-orphans" in c)
    assert stop_at < rm_at < up_at  # the old container is stopped and removed before a color starts


def test_cutover_reload_failure_restores_the_ingress_and_aborts(tmp_path: Path) -> None:
    # Criterion 5c: a failed ingress reload aborts, and the ingress config file is restored to the old
    # color so it matches the still-running nginx (a later restart must not load a parked color).
    work = _repo(tmp_path)  # active blue -> green
    r, _ = run(work, "cutover", "green", FAKE_RELOAD_FAIL="1")
    assert r.returncode != 0
    assert (work / "data" / "deploy" / "active_color").read_text() == "blue\n"  # restored
    ingress = (work / "data" / "ingress" / "nginx.conf").read_text()
    assert "app-blue" in ingress and "app-green" not in ingress  # file matches the running nginx


def test_cutover_fails_loudly_when_the_ingress_template_is_missing(tmp_path: Path) -> None:
    # set_ingress_color runs with errexit disabled (called as `if ! set_ingress_color`); a failed
    # render must abort the cutover, not report success and leave an empty ingress config.
    work = _repo(tmp_path)
    (work / "deploy" / "ingress" / "nginx.conf.template").unlink()
    r, _ = run(work, "cutover", "green")
    assert r.returncode != 0
    cfg = work / "data" / "ingress" / "nginx.conf"
    assert (not cfg.exists()) or cfg.read_text().strip()  # never clobbered to empty


def test_cutover_abort_restarts_a_hard_stopped_old_color(tmp_path: Path) -> None:
    # Criterion 5b: when the quiesce hard-stopped the old color and the target then fails to promote,
    # the abort `docker compose start`s the old color before resettling it active.
    work = _repo(tmp_path)  # active blue; blue will not park, green never promotes
    r, lines = run(
        work,
        "cutover",
        "green",
        FAKE_WONT_PARK="blue",
        FAKE_STUCK_COLOR="green",
        SENSABLE_QUIESCE_TIMEOUT="1",
    )
    assert r.returncode != 0
    assert (work / "data" / "deploy" / "active_color").read_text() == "blue\n"  # restored
    cs = calls(lines)
    assert any("compose stop app-blue" in c for c in cs)  # quiesce hard-stopped old
    assert any("compose start app-blue" in c for c in cs)  # abort brought it back


def test_cutover_hard_stops_an_old_color_that_will_not_park(tmp_path: Path) -> None:
    # Quiesce timeout (criterion 5): a color that never reports settled parked is stopped with
    # `docker compose stop` as the hard confirm, and the cutover then completes to the target.
    work = _repo(tmp_path)  # active blue -> green; blue refuses to stand down
    r, lines = run(work, "cutover", "green", FAKE_WONT_PARK="blue", SENSABLE_QUIESCE_TIMEOUT="1")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert any("compose stop app-blue" in c for c in cs)  # hard confirm
    assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"
    assert "app-green" in (work / "data" / "ingress" / "nginx.conf").read_text()


# ---- cutover backs up before a migration (docs/specs/cutover-backup.md) ----
def _archives(work: Path) -> list[Path]:
    return sorted((work / "backups").glob("sensable-*.tar.gz"))


def _archived_color(archive: Path) -> str:
    with tarfile.open(archive) as t:
        f = t.extractfile("data/deploy/active_color")
        assert f is not None
        return f.read().decode()


def _backup_ps(c: str) -> bool:
    return c == "compose ps --services --status running"


def test_cutover_backs_up_before_the_quiesce_when_the_target_will_migrate(tmp_path: Path) -> None:
    # Criterion 1.
    work = _repo(tmp_path)  # active blue -> green
    r, lines = run(work, "cutover", "green", FAKE_MIGRATION="pending")
    assert r.returncode == 0, r.stderr
    assert "migration pending for green: backing up first" in r.stdout
    archives = _archives(work)
    assert len(archives) == 1
    assert _archived_color(archives[0]) == "blue\n"  # taken while the old color was active
    assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"
    pairs = calls_with_ac(lines)
    backup_at = next(i for i, (_, c) in enumerate(pairs) if _backup_ps(c))
    neutral_at = next(i for i, (ac, _) in enumerate(pairs) if ac == "none")
    assert backup_at < neutral_at
    assert all(ac == "blue" for ac, _ in pairs[:neutral_at])


def test_cutover_backs_up_when_it_cannot_ask_about_migrations(tmp_path: Path) -> None:
    # Criterion 2.
    work = _repo(tmp_path)
    r, _ = run(work, "cutover", "green", FAKE_MIGRATION="fail")
    assert r.returncode == 0, r.stderr
    assert "could not check migrations for green: backing up first" in r.stdout
    assert len(_archives(work)) == 1


def test_cutover_takes_no_backup_when_the_target_will_not_migrate(tmp_path: Path) -> None:
    # Criterion 3.
    for i, answer in enumerate(["current", "ahead"]):
        work = _repo(tmp_path / str(i))
        r, lines = run(work, "cutover", "green", FAKE_MIGRATION=answer)
        assert r.returncode == 0, (answer, r.stderr)
        assert _archives(work) == [], answer
        assert not any(_backup_ps(c) for c in calls(lines)), answer
        assert "migration-pending" in " ".join(calls(lines)), answer  # it did ask
        assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"


def test_cutover_stops_before_the_quiesce_when_the_backup_fails(tmp_path: Path) -> None:
    # Criterion 4: the failing step calls no die, so only errexit can stop the cutover.
    work = _repo(tmp_path)
    r, lines = run(work, "cutover", "green", FAKE_MIGRATION="pending", FAKE_RUNNING_FAIL="1")
    assert r.returncode != 0
    assert "cannot connect to the Docker daemon" in r.stderr
    assert (work / "data" / "deploy" / "active_color").read_text() == "blue\n"
    assert "app-blue" in (work / "data" / "ingress" / "nginx.conf").read_text()
    assert not any(ac == "none" for ac, _ in calls_with_ac(lines))
    assert _archives(work) == []


def test_cutover_backup_opt_out(tmp_path: Path) -> None:
    # Criterion 5.
    work = _repo(tmp_path / "off")
    r, lines = run(work, "cutover", "green", FAKE_MIGRATION="pending", SENSABLE_CUTOVER_BACKUP="0")
    assert r.returncode == 0, r.stderr
    assert not any("migration-pending" in c for c in calls(lines))
    assert _archives(work) == []
    assert (work / "data" / "deploy" / "active_color").read_text() == "green\n"

    work = _repo(tmp_path / "bad")
    r, lines = run(work, "cutover", "green", FAKE_MIGRATION="pending", SENSABLE_CUTOVER_BACKUP="no")
    assert r.returncode != 0
    assert "SENSABLE_CUTOVER_BACKUP" in r.stderr
    assert calls(lines) == ["compose version --short"]


# ---- release-images.md: an install that opts in to the published image pulls it ----
PUBLISHED = "COMPOSE_PROFILES=dev\nSENSABLE_IMAGE=ghcr.io/sjlxndr/sensable\n"


def _published(tmp_path: Path, *tags: str) -> Path:
    """An install opted in to the published image, in a checkout at `tags` (v0.2.0 by default)."""
    return _tag(_repo(tmp_path, PUBLISHED), *(tags or ("v0.2.0",)))


def _builds(cs: list[str]) -> list[str]:
    return [c for c in cs if c.startswith("compose build")]


def _pulls(cs: list[str]) -> list[str]:
    return [c for c in cs if c.startswith(("pull ", "compose pull"))]


def test_standup_pulls_a_published_image_rather_than_building(tmp_path: Path) -> None:
    # Criterion 4.
    work = _published(tmp_path)
    r, lines = run(work, "standup", "green")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert _pulls(cs) == ["compose pull app-green"], cs
    assert not _builds(cs), cs
    assert _index(cs, "compose pull app-green") < _index(cs, "compose up -d --no-deps app-green")


def test_setup_pulls_a_missing_published_image_rather_than_building(tmp_path: Path) -> None:
    # Criterion 4.
    work = _published(tmp_path)
    r, lines = run(work, "setup", FAKE_IMAGE_MISSING="1")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert _pulls(cs) == ["pull ghcr.io/sjlxndr/sensable:0.2.0"], cs
    assert not _builds(cs), cs


def test_setup_leaves_a_published_image_it_has_alone(tmp_path: Path) -> None:
    work = _published(tmp_path)
    r, lines = run(work, "setup")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert not _pulls(cs) and not _builds(cs), cs


@pytest.mark.parametrize(
    "image",
    ["ghcr.io/x", "docker.io/x", "registry:5000/x", "localhost/x", "localhost:5000/x"],
)
def test_an_image_naming_a_registry_is_pulled(tmp_path: Path, image: str) -> None:
    # Criterion 5.
    env = f"COMPOSE_PROFILES=dev\nSENSABLE_IMAGE={image}\n"
    work = _tag(_repo(tmp_path / "standup", env), "v1.0.0")
    r, lines = run(work, "standup", "green")
    assert r.returncode == 0, r.stderr
    assert _pulls(calls(lines)) == ["compose pull app-green"] and not _builds(calls(lines))
    work = _tag(_repo(tmp_path / "setup", env), "v1.0.0")
    r, lines = run(work, "setup", FAKE_IMAGE_MISSING="1")
    assert r.returncode == 0, r.stderr
    assert _pulls(calls(lines)) == [f"pull {image}:1.0.0"] and not _builds(calls(lines))


@pytest.mark.parametrize("image", [None, "sensable", "myorg/sensable", "my.app"])
def test_any_other_image_is_built_as_before(tmp_path: Path, image: str | None) -> None:
    # Criterion 5.
    env = "COMPOSE_PROFILES=dev\n" + (f"SENSABLE_IMAGE={image}\n" if image else "")
    work = _repo(tmp_path / "standup", env)
    r, lines = run(work, "standup", "green")
    assert r.returncode == 0, r.stderr
    assert _builds(calls(lines)) == ["compose build app-green"] and not _pulls(calls(lines))
    work = _repo(tmp_path / "setup", env)
    r, lines = run(work, "setup", FAKE_IMAGE_MISSING="1")
    assert r.returncode == 0, r.stderr
    assert _builds(calls(lines)) and not _pulls(calls(lines))


def test_a_failed_pull_stops_standup_before_it_starts_the_color(tmp_path: Path) -> None:
    # Criterion 6.
    work = _published(tmp_path)
    r, lines = run(work, "standup", "green", FAKE_PULL_FAIL="1")
    assert r.returncode != 0
    assert "manifest unknown" in r.stderr
    assert not [c for c in calls(lines) if c.startswith("compose up")], calls(lines)


def test_a_failed_pull_stops_setup_before_it_runs_the_image(tmp_path: Path) -> None:
    # Criterion 6.
    work = _published(tmp_path)
    r, lines = run(work, "setup", FAKE_IMAGE_MISSING="1", FAKE_PULL_FAIL="1")
    assert r.returncode != 0
    assert "manifest unknown" in r.stderr
    assert not [c for c in calls(lines) if c.startswith("run ")], calls(lines)


def test_build_builds_a_published_image_too(tmp_path: Path) -> None:
    # Criterion 5: `./sensable build` is the way to build, whatever the image is named.
    work = _published(tmp_path)
    r, lines = run(work, "build", "app-blue")
    assert r.returncode == 0, r.stderr
    assert _builds(calls(lines)) == ["compose build app-blue"] and not _pulls(calls(lines))


# ---- version-from-checkout.md: a published image's version is the checkout's release tag ----
def _versions(lines: list[str]) -> set[str]:
    """The SENSABLE_VERSION each Compose call after the version check saw."""
    return {
        ln.split("VERSION=", 1)[1].split(" ", 1)[0]
        for ln in lines
        if " ARGS=compose " in ln and not ln.endswith("ARGS=compose version --short")
    }


@pytest.mark.parametrize(
    ("tags", "version"),
    [
        (("v1.0.0",), "1.0.0"),
        (("v1.0.0-rc.1",), "1.0.0-rc.1"),
        (("v1.0.0-rc.1", "v1.0.0"), "1.0.0"),
        (("v1.0.0-rc.2", "v1.0.0-rc.10"), "1.0.0-rc.10"),
    ],
)
def test_a_published_image_takes_the_checkouts_release_tag(
    tmp_path: Path, tags: tuple[str, ...], version: str
) -> None:
    # Criterion 1.
    work = _published(tmp_path / "standup", *tags)
    r, lines = run(work, "standup", "green")
    assert r.returncode == 0, r.stderr
    assert "compose pull app-green" in calls(lines)
    assert _versions(lines) == {version}, lines
    work = _published(tmp_path / "up", *tags)
    r, lines = run(work, "up")
    assert r.returncode == 0, r.stderr
    assert "compose up -d --remove-orphans" in calls(lines)
    assert _versions(lines) == {version}, lines
    work = _published(tmp_path / "setup", *tags)
    r, lines = run(work, "setup", FAKE_IMAGE_MISSING="1")
    assert r.returncode == 0, r.stderr
    cs = calls(lines)
    assert f"pull ghcr.io/sjlxndr/sensable:{version}" in cs, cs
    assert any(
        c.startswith("run ") and f"ghcr.io/sjlxndr/sensable:{version} setup" in c for c in cs
    )


EVERY_VERB = [
    ("setup",),
    ("check",),
    ("up",),
    ("standup", "green"),
    ("cutover", "green"),
    ("retire", "green"),
    ("status",),
    ("logs",),
    ("down",),
    ("backup",),
    ("build",),
    ("restart",),
    ("restore", "x.tar.gz"),
    ("pair",),
    ("sim", "list"),
]
ONLY_PREFLIGHT = ["compose version --short"]


@pytest.mark.parametrize("verb", EVERY_VERB, ids=lambda v: v[0])
@pytest.mark.parametrize(
    ("tags", "said"),
    [
        ((), "check out the release's tag"),
        (("v1.0",), "check out the release's tag"),
    ],
    ids=["untagged", "not-a-release-tag"],
)
def test_a_published_image_off_a_release_tag_is_refused(
    tmp_path: Path, verb: tuple[str, ...], tags: tuple[str, ...], said: str
) -> None:
    # Criterion 2.
    work = _tag(_repo(tmp_path, PUBLISHED), *tags)
    r, lines = run(work, *verb)
    assert r.returncode != 0
    assert said in r.stderr, r.stderr
    assert calls(lines) == ONLY_PREFLIGHT


@pytest.mark.parametrize("verb", [("help",), ("ca",)], ids=lambda v: v[0])
def test_help_and_ca_run_off_a_release_tag(tmp_path: Path, verb: tuple[str, ...]) -> None:
    # Criterion 2: these two read nothing of the image.
    work = _tag(_repo(tmp_path, PUBLISHED + "SENSABLE_VERSION=1.0.0\n"))
    r, _ = run(work, *verb)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("verb", EVERY_VERB, ids=lambda v: v[0])
def test_a_published_image_outside_a_git_checkout_shows_gits_error(
    tmp_path: Path, verb: tuple[str, ...]
) -> None:
    # Criterion 2: git's own error, not "check out the release's tag".
    work = _repo(tmp_path, PUBLISHED)
    r, lines = run(work, *verb, GIT_CEILING_DIRECTORIES=str(tmp_path))
    assert r.returncode != 0
    assert "not a git repository" in r.stderr, r.stderr
    assert "check out the release's tag" not in r.stderr
    assert calls(lines) == ONLY_PREFLIGHT


@pytest.mark.parametrize("verb", EVERY_VERB, ids=lambda v: v[0])
def test_a_published_image_refuses_a_version_from_the_shell(
    tmp_path: Path, verb: tuple[str, ...]
) -> None:
    # Criterion 3.
    work = _published(tmp_path, "v1.0.0")
    r, lines = run(work, *verb, SENSABLE_VERSION="1.0.0")
    assert r.returncode != 0
    assert "SENSABLE_VERSION" in r.stderr, r.stderr
    assert calls(lines) == ONLY_PREFLIGHT
    r, lines = run(work, *verb, SENSABLE_VERSION="")
    assert r.returncode != 0
    assert "SENSABLE_VERSION" in r.stderr, r.stderr
    assert calls(lines) == ONLY_PREFLIGHT


@pytest.mark.parametrize("verb", EVERY_VERB, ids=lambda v: v[0])
@pytest.mark.parametrize(
    "line",
    [
        "SENSABLE_VERSION=1.0.0",
        "SENSABLE_VERSION_BLUE=1.0.0",
        "SENSABLE_VERSION_GREEN=1.0.0",
        "SENSABLE_VERSION=",
        "export SENSABLE_VERSION=1.0.0",
    ],
)
@pytest.mark.parametrize("image", ["ghcr.io/sjlxndr/sensable", "sensable"])
def test_dotenv_may_not_name_the_version(
    tmp_path: Path, verb: tuple[str, ...], line: str, image: str
) -> None:
    # Criterion 4.
    env = f"COMPOSE_PROFILES=dev\nSENSABLE_IMAGE={image}\n{line}\n"
    work = _tag(_repo(tmp_path, env), "v1.0.0")
    r, lines = run(work, *verb)
    assert r.returncode != 0
    assert line.split("=", 1)[0].removeprefix("export ") in r.stderr, r.stderr
    assert calls(lines) == ONLY_PREFLIGHT


def test_compose_has_one_version_for_both_colors() -> None:
    # Criterion 6, checked as text: the property is which variables compose.yaml names.
    text = (ROOT / "compose.yaml").read_text()
    assert "SENSABLE_VERSION_BLUE" not in text and "SENSABLE_VERSION_GREEN" not in text
