"""Script recipes: what prepare runs while the old model still serves."""
import os
import subprocess
import types

import pytest

from noctyx import orchestrator as o
from noctyx import recipes
from test_cluster import cluster  # noqa: F401  (fixture)

SHA = "c" * 40
MIA = 'command -v docker >/dev/null\n./scripts/prepare.sh\ndocker run -d x\n'


def _prepare(monkeypatch, cluster, entry, free=100, fail=None):
    c = cluster.config()
    c["recipes"] = {"slots": {"gpu": {"head": "gpu-03", "port": 30000}},
                    "catalog": {"s": {"repo": "https://example.org/s.git", "kind": "script", "slots": ["gpu"], **entry}}}
    scripts = []

    def stream(c, h, script):
        scripts.append(script)
        return (1 if fail and fail in script else 0), ""
    monkeypatch.setattr(o, "_root_stream", stream)
    monkeypatch.setattr(o, "_home", lambda c, h, user: "/srv/ops")
    monkeypatch.setattr(o, "_resolve_ref", lambda repo, ref: SHA)
    monkeypatch.setattr(o, "_run_on", lambda *a, **k: types.SimpleNamespace(stdout=str(free), returncode=0))
    return (lambda: o.recipe_prepare(c, "gpu", "s")), scripts


def test_prepare_runs_the_recipes_own_prepare(cluster, monkeypatch):
    go, scripts = _prepare(monkeypatch, cluster, {})
    go()
    assert "docker info" in scripts[1] and "./scripts/prepare.sh" in scripts[-1]
    for s in scripts:
        r = subprocess.run(["bash", "-n"], input=s, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_a_head_without_room_prepares_during_the_switch(cluster, monkeypatch, capsys):
    go, scripts = _prepare(monkeypatch, cluster, {}, free=12)
    go()
    assert not any("prepare.sh" in s for s in scripts) and "prepares during the switch" in capsys.readouterr().out


def test_the_catalogs_prepare_wins_and_false_turns_it_off(cluster, monkeypatch):
    go, scripts = _prepare(monkeypatch, cluster, {"prepare": "make image"}, free=1)
    go()
    assert "make image" in scripts[-1] and "prepare.sh" not in scripts[-1]
    go, scripts = _prepare(monkeypatch, cluster, {"prepare": False})
    go()
    assert len(scripts) == 2


@pytest.mark.parametrize("fail,says", [("docker info", "cannot run docker"), ("prepare.sh", "prepare failed")])
def test_a_failed_check_or_prepare_stops_the_deploy(cluster, monkeypatch, fail, says):
    go, _ = _prepare(monkeypatch, cluster, {}, fail=fail)
    with pytest.raises(RuntimeError, match=says):
        go()


@pytest.mark.parametrize("start,info_rc,rc", [(MIA, 1, 20), (MIA, 0, 0), ("sudo -n docker run x\n", 1, 0), ("./serve\n", 1, 0)])
def test_the_docker_check(tmp_path, start, info_rc, rc):
    (tmp_path / "start.sh").write_text(start)
    b = tmp_path / "bin"
    b.mkdir()
    (b / "docker").write_text(f"#!/bin/sh\necho 'permission denied' >&2\nexit {info_rc}\n")
    (b / "docker").chmod(0o755)
    r = subprocess.run(["bash", "-c", recipes._DOCKER_CHECK], cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}"})
    assert r.returncode == rc, r.stdout + r.stderr
    assert ("permission denied" in r.stdout and "usermod -aG docker" in r.stdout) == (rc == 20)


def test_catalog_prepare_is_validated_and_kept(cluster):
    c = {"recipes": {"slots": {"gpu": {"head": "gpu-03", "port": 30000}}, "catalog": {}}}
    e = {"repo": "https://example.org/s.git", "kind": "script", "slots": ["gpu"]}
    for good in ("make image", False):
        assert o.validate_catalog_entry("s", {**e, "prepare": good}, c) == []
    for bad in ("", "a\nb", True, 3):
        assert o.validate_catalog_entry("s", {**e, "prepare": bad}, c)
    assert o.validate_catalog_entry("s", {**e, "kind": "spark", "prepare": "x"}, c)
