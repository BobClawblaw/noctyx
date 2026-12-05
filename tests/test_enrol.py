"""Adding a machine to a running site (noctyx enrol) and links between machines (noctyx links)."""
import json
import subprocess

import pytest

from noctyx import enrol, orchestrator as o
from noctyx.agent import Bad

HAND = """{
  "server": {"address": "192.0.2.10", "ssh": {"user": "ops", "key": "/root/.ssh/id_ed25519"}},
  "_note": "written by hand: [brackets] and \\"quotes\\" in a comment, a list below",
  "spindles": {"nas": {"mount": "/mnt/nas"}},
  "repositories": [
    { "id": "gpu-01" }
  ],
  "hosts": [
    { "name": "head",   "address": "192.0.2.10", "arch": "x86_64", "repo": "head", "local": true },
    { "name": "gpu-01", "address": "192.0.2.21", "arch": "x86_64", "repo": "gpu-01",   "_note": "aligned, kept" }
  ],
  "schedule": { "tick_minutes": 15 }
}
"""
MAC = {"login": True, "ok": True, "mac": True, "arch": "arm64", "os": "macOS 27.2", "mem_gb": 512, "why": None, "blockers": []}
LINUX = {"login": True, "ok": True, "mac": False, "arch": "aarch64", "os": "Ubuntu 24.04", "mem_gb": 121, "why": None, "blockers": []}


@pytest.fixture
def site(tmp_path, monkeypatch):
    f = tmp_path / "site.json"
    f.write_text(HAND)
    monkeypatch.setattr(o, "CFG_PATH", str(f))
    monkeypatch.setattr(o, "cfg", lambda: json.loads(f.read_text()))
    monkeypatch.setattr(o, "audit", lambda *a, **k: None)
    monkeypatch.setattr(o, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(enrol, "ENROL_DIR", tmp_path / "state" / "enrol")
    monkeypatch.setattr(enrol, "LINKS_FILE", tmp_path / "state" / "links.json")
    monkeypatch.setattr(enrol, "LINKS_PROM", tmp_path / "textfile" / "noctyx-links.prom")
    from noctyx import selfstate
    monkeypatch.setattr(selfstate, "CONFIG_HISTORY", tmp_path / "history")
    monkeypatch.setattr(selfstate, "CONFIG", str(f))
    return f


def test_a_list_edit_changes_one_element_and_keeps_the_rest_byte_for_byte(site):
    before = site.read_text()
    enrol.edit_list("hosts", None, {"name": "mac-1", "address": "mac-1.local", "os": "macos"}, "add")
    added = site.read_text()
    assert [h["name"] for h in json.loads(added)["hosts"]] == ["head", "gpu-01", "mac-1"]
    lines = added.splitlines()
    assert [l for l in before.splitlines() if "gpu-01\", \"address" not in l] == [l for l in lines if "mac-1" not in l and "gpu-01\", \"address" not in l]
    assert lines[lines.index(next(l for l in lines if "mac-1" in l)) - 1].endswith('"_note": "aligned, kept" },')
    enrol.edit_list("hosts", 2, {"name": "mac-1", "address": "mac-1.local", "os": "macos", "x": 1}, "edit")
    assert json.loads(site.read_text())["hosts"][2]["x"] == 1
    enrol.edit_list("hosts", 2, None, "remove")
    assert site.read_text() == before                         # added, then removed: the file as it was
    enrol.edit_list("hosts", 0, None, "remove the first")
    assert [h["name"] for h in json.loads(site.read_text())["hosts"]] == ["gpu-01"]
    assert len(list((site.parent / "history").glob("*.json"))) >= 4      # each state before a rewrite is kept


def test_a_mac_is_added_as_monitored_and_a_linux_machine_gets_a_repository(site, monkeypatch):
    monkeypatch.setattr(enrol, "probe", lambda c, a, u=None: MAC | {"ssh_user": u})
    e, _ = enrol.host_add(o.cfg(), "mac-1", "mac-1.local", "me")
    assert e == {"name": "mac-1", "address": "mac-1.local", "arch": "arm64", "os": "macos", "repo": None,
                 "backup": False, "ssh_user": "me", "enrolling": True}
    monkeypatch.setattr(enrol, "probe", lambda c, a, u=None: LINUX | {"ssh_user": u})
    e, _ = enrol.host_add(o.cfg(), "gpu-02", "192.0.2.22")
    c = o.cfg()
    assert e == {"name": "gpu-02", "address": "192.0.2.22", "arch": "aarch64", "repo": "gpu-02", "enrolling": True}
    assert {"id": "gpu-02", "spindle": "nas"} in c["repositories"] and c["hosts"][-1] == e
    for name, addr, why in (("gpu-02", "192.0.2.30", "already"), ("new", "192.0.2.22", "already"), ("Bad Name", "192.0.2.31", "short name")):
        with pytest.raises(Bad, match=why):
            enrol.host_add(o.cfg(), name, addr)


@pytest.mark.parametrize("p, why", [
    ({"login": False, "ok": False, "why": "Permission denied", "fix": "add the head's key"}, "Permission denied. add the head"),
    ({"login": True, "ok": False, "mac": True, "why": "Homebrew is not installed"}, "not ready: Homebrew"),
])
def test_a_machine_that_is_not_ready_is_not_written(site, monkeypatch, p, why):
    monkeypatch.setattr(enrol, "probe", lambda c, a, u=None: p)
    before = site.read_text()
    with pytest.raises(Bad, match=why):
        enrol.host_add(o.cfg(), "mac-1", "mac-1.local")
    assert site.read_text() == before


def test_the_scheduler_leaves_a_machine_alone_while_it_is_being_added(site, monkeypatch):
    monkeypatch.setattr(enrol, "probe", lambda c, a, u=None: LINUX | {"ssh_user": u})
    enrol.host_add(o.cfg(), "gpu-02", "192.0.2.22")
    c = o.cfg() | {"profiles": {"system": {}}}
    monkeypatch.setattr(o, "effective_schedule", lambda c, n: {"system": {"every": 86400, "window": None}})
    monkeypatch.setattr(o, "_last_snapshots", lambda c: ({}, []), raising=False)
    import inspect
    src = inspect.getsource(o._sched_plan)
    assert 'if h.get("enrolling")' in src and src.index('h.get("enrolling")') < src.index("effective_schedule(c, h[")


def test_enrol_runs_the_steps_in_order_stops_at_a_failure_and_goes_on_from_there(site, monkeypatch):
    monkeypatch.setattr(enrol, "probe", lambda c, a, u=None: MAC | {"ssh_user": u})
    monkeypatch.setattr(enrol, "detect", lambda c, save=True: [])
    monkeypatch.setattr(enrol, "_step_address", lambda c, h: (0, "192.0.2.77"))      # a named machine: its address first
    enrol.host_add(o.cfg(), "mac-1", "mac-1.local", "me")
    ran, fail = [], {"metrics"}
    monkeypatch.setattr(enrol, "_call", lambda argv: (ran.append(argv[3:]), int(argv[3] == "tool" and "metrics" in fail))[1])
    said = []
    assert enrol.enrol("mac-1", said.append) == 1
    assert ran == [["tool", "install-mac-metrics", "mac-1"]]
    st = enrol.state("mac-1")
    assert [(s["id"], s["state"]) for s in st["steps"]] == [("login", "ok"), ("address", "ok"), ("metrics", "failed"), ("inventory", "pending"),
                                                           ("links", "pending"), ("enable", "pending")]
    assert o.cfg()["hosts"][-1]["enrolling"] is True and enrol.pending(o.cfg())[0]["host"] == "mac-1"
    fail.clear()
    monkeypatch.setattr(enrol, "_step_login", lambda c, h: pytest.fail("a step that passed is not run again"))
    monkeypatch.setattr(enrol, "_call", lambda argv: (ran.append(argv[3:]), int(argv[3] == "versions"))[1])
    assert enrol.enrol("mac-1", said.append) == 0             # the inventory failing does not hold a machine back
    assert ran[1:] == [["tool", "install-mac-metrics", "mac-1"], ["versions", "--host", "mac-1"]]
    st = enrol.state("mac-1")
    assert st["done"] and [s["state"] for s in st["steps"]] == ["ok", "ok", "ok", "skipped", "ok", "ok"]
    assert "enrolling" not in o.cfg()["hosts"][-1] and enrol.pending(o.cfg()) == []
    assert [s[0] for s in enrol.steps_for(o.cfg(), {"name": "n", "address": "192.0.2.40"})] == ["login", "repository", "agent", "metrics", "path",
                                                                      "inventory", "links", "enable"]


def test_removing_a_machine_refuses_the_head_and_a_slot_member_and_forgets_its_links(site, monkeypatch):
    c = o.cfg()
    with pytest.raises(Bad, match="is the head"):
        enrol.host_remove(c, "head")
    with pytest.raises(Bad, match="slot a"):
        enrol.host_remove(c | {"recipes": {"slots": {"a": {"head": "gpu-01"}}}}, "gpu-01")
    left = enrol.host_remove(c, "gpu-01")
    assert [h["name"] for h in o.cfg()["hosts"]] == ["head"] and "repository gpu-01" in left[0]


A = """rdma enabled
dev en2 PORT_DOWN 36:9d:61:80:17:c0
dev en3 PORT_ACTIVE 36:9d:61:80:17:c8 198.51.100.1 0xffffff00
peer en3 198.51.100.2 36:d:29:25:8e:8
dev en4 PORT_ACTIVE 36:9d:61:80:17:cc 203.0.113.1 0xffffff00
speed 80
speed 80
"""
B = """rdma enabled
dev en3 PORT_ACTIVE 36:0d:29:25:8e:08 198.51.100.2 0xffffff00
dev en4 PORT_ACTIVE 36:0d:29:25:8e:0c 203.0.113.2 0xffffff00
dev en5 PORT_DOWN 36:0d:29:25:8e:10
speed 80
speed 80
"""
ALONE = "rdma enabled\ndev en3 PORT_DOWN 36:9d:61:80:17:aa\n"


def test_two_macs_whose_ports_point_at_each_other_are_one_link():
    f = {"m1": enrol.parse_link_probe(A), "m2": enrol.parse_link_probe(B), "m3": enrol.parse_link_probe(ALONE)}
    assert f["m1"]["ports"]["en3"]["peers"] == {"36:0d:29:25:8e:08": "198.51.100.2"}      # arp prints 36:d:…:8
    found = enrol.match_links(f)
    assert found == [{"kind": "thunderbolt-rdma", "members": ["m1", "m2"], "rdma": True, "speed_gbit": 80.0, "ports": [
        {"a_if": "en3", "a_ip": "198.51.100.1", "b_if": "en3", "b_ip": "198.51.100.2"},     # seen in arp
        {"a_if": "en4", "a_ip": "203.0.113.1", "b_if": "en4", "b_ip": "203.0.113.2"}]}]     # same network, no arp yet
    assert enrol.match_links({"m1": f["m1"], "m3": f["m3"]}) == []


def _macs(site, monkeypatch, facts):
    c = json.loads(site.read_text())
    c["hosts"] += [{"name": n, "address": f"{n}.local", "arch": "arm64", "os": "macos", "backup": False} for n in ("m1", "m2")]
    site.write_text(json.dumps(c, indent=1))
    monkeypatch.setattr(enrol, "_link_facts", lambda c, h: enrol.parse_link_probe(facts[h["name"]]) if facts[h["name"]]
                        else (_ for _ in ()).throw(RuntimeError("ssh timed out")))
    pings = []
    monkeypatch.setattr(o, "ssh", lambda c, h, cmd, **k: pings.append((h["name"], cmd)) or subprocess.CompletedProcess([], 0, "", ""))
    return pings


def test_a_found_link_is_joined_checked_and_its_loss_is_said(site, monkeypatch):
    facts = {"m1": A, "m2": B}
    pings = _macs(site, monkeypatch, facts)
    with pytest.raises(Bad, match="short name"):
        enrol.link_join(o.cfg(), "m1", "m2", "Not A Name")
    rec = enrol.link_join(o.cfg(), "m2", "m1", "studio-pair")
    assert rec["expect"] == {"ports": 2, "speed_gbit": 80.0} and rec["addresses"] == {"m1": ["198.51.100.1", "203.0.113.1"],
                                                                                   "m2": ["198.51.100.2", "203.0.113.2"]}
    assert o.cfg()["links"]["studio-pair"]["members"] == ["m1", "m2"]
    with pytest.raises(Bad, match="already joined as studio-pair"):
        enrol.link_join(o.cfg(), "m1", "m2", "again")
    res = enrol.check(o.cfg())
    assert res["studio-pair"]["ok"] and [p[1] for p in pings] == ["ping -c 2 -t 3 198.51.100.2", "ping -c 2 -t 3 203.0.113.2"]
    prom = enrol.LINKS_PROM.read_text()
    assert 'noctyx_link_ok{link="studio-pair",kind="thunderbolt-rdma",a="m1",b="m2"} 1' in prom and "noctyx_link_ports_expected" in prom
    v = enrol.links_view(o.cfg())
    assert v["found"][0]["joined"] == "studio-pair" and v["joined"][0]["check"]["ok"]
    # one cable out, the other renegotiated lower
    facts["m1"] = A.replace("dev en4 PORT_ACTIVE", "dev en4 PORT_DOWN").replace("speed 80\nspeed 80", "speed 40")
    res = enrol.check(o.cfg())["studio-pair"]
    assert not res["ok"] and res["why"] == ["1 of 2 ports active", "40 Gb/s, expected 80"]
    assert 'noctyx_link_ok{link="studio-pair",kind="thunderbolt-rdma",a="m1",b="m2"} 0' in enrol.LINKS_PROM.read_text()
    facts["m2"] = None                                        # a machine that does not answer
    assert enrol.check(o.cfg())["studio-pair"]["why"] == ["m2 did not answer"]
    enrol.link_remove(o.cfg(), "studio-pair")
    assert enrol.check(o.cfg()) == {} and not enrol.LINKS_PROM.exists()


def test_the_console_takes_only_checked_values_for_the_new_actions(monkeypatch):
    from noctyx import console as ui
    c = {"hosts": [{"name": "m1"}, {"name": "m2"}, {"name": "off", "enabled": False}], "links": {"pair": {}}}
    monkeypatch.setattr(ui.CM, "cfg", lambda: c)
    ok = ui.valid_params
    assert ok("hostAdd", {"name": "mac-3", "address": "mac-3.local", "user": "me"}) and ok("hostAdd", {"name": "n", "address": "192.0.2.9"})
    for bad in ({"name": "n", "address": "a b"}, {"name": "n; rm", "address": "192.0.2.9"}, {"name": "n", "address": "192.0.2.9", "user": "-oProxyCommand=x"},
                {"name": "n", "address": "$(id)"}):
        assert not ok("hostAdd", bad)
    assert ok("hostEnrol", {"host": "m1"}) and not ok("hostRemove", {"host": "nope"}) and not ok("hostEnrol", {"host": "off"})
    assert ok("linkJoin", {"a": "m1", "b": "m2", "name": "p2"}) and not ok("linkJoin", {"a": "m1", "b": "m1", "name": "p2"})
    assert not ok("linkJoin", {"a": "m1", "b": "m2", "name": "--yes"}) and ok("linkRemove", {"name": "pair"}) and not ok("linkRemove", {"name": "x"})
    assert {"hostAdd", "hostEnrol", "hostRemove", "linkJoin", "linkRemove"} <= ui.ADMIN_ACTIONS
    assert ui.ACTIONS["hostAdd"]({"name": "n", "address": "192.0.2.9", "user": "me"})[1:] == ["enrol", "--name", "n", "--address", "192.0.2.9", "--user", "me"]


def test_the_probe_reads_a_mac_and_names_what_blocks_it(monkeypatch):
    c = {"server": {"ssh": {"user": "ops", "key": "/nonexistent/key"}}}
    out = "kernel=Darwin\narch=arm64\nhostname=studio\nsudo=1\nos=macOS 27.2\nmem=549755813888\ncpu=Apple M5 Ultra\nmodel=Mac17,15\nbrew=0\n"
    seen = []
    monkeypatch.setattr(enrol, "_ssh", lambda c, u, a, s, timeout=30: seen.append((u, a)) or subprocess.CompletedProcess([], 0, out, ""))
    p = enrol.probe(c, "studio.local", "me")
    assert seen == [("me", "studio.local")] and p["mac"] and p["mem_gb"] == 512 and p["login"] and not p["ok"]
    assert p["blockers"] == ["Homebrew is not installed (the exporter comes from it): https://brew.sh"]
    monkeypatch.setattr(enrol, "_ssh", lambda c, u, a, s, timeout=30: subprocess.CompletedProcess([], 0, out.replace("brew=0", "brew=1"), ""))
    assert enrol.probe(c, "studio.local")["ok"] and enrol.probe(c, "studio.local")["ssh_user"] == "ops"
    monkeypatch.setattr(enrol, "_ssh", lambda c, u, a, s, timeout=30: subprocess.CompletedProcess([], 255, "", "ops@x: Permission denied (publickey)."))
    p = enrol.probe(c, "studio.local")
    assert not p["login"] and "authorized_keys" in p["fix"] and "Permission denied" in p["why"]
    with pytest.raises(Bad):
        enrol.probe(c, "studio.local", "-oProxyCommand=x")


def test_a_machine_that_lets_in_a_persons_key_gets_the_heads_key_when_it_is_added(site, monkeypatch, tmp_path):
    (tmp_path / "id.pub").write_text("ssh-ed25519 AAAAhead head\n")
    site.write_text(site.read_text().replace("/root/.ssh/id_ed25519", str(tmp_path / "id")))
    c = o.cfg()
    monkeypatch.setattr(enrol, "own_keys", lambda c, u: ["/keys/me/id_ed25519"])
    out = "kernel=Darwin\narch=arm64\nhostname=studio\nsudo=1\nos=macOS 27.2\nmem=549755813888\nbrew=1\n"
    let_in, calls = {"/keys/me/id_ed25519"}, []

    def ssh(c, user, address, script, timeout=30, key=None, stdin=None):
        key = key or c["server"]["ssh"]["key"]
        calls.append((key, "authorized_keys" in script, stdin))
        if key not in let_in:
            return subprocess.CompletedProcess([], 255, "", "Permission denied (publickey).")
        if "authorized_keys" in script:
            let_in.add(c["server"]["ssh"]["key"])
        return subprocess.CompletedProcess([], 0, out, "")
    monkeypatch.setattr(enrol, "_ssh", ssh)
    p = enrol.probe(c, "studio.local", "me")
    assert p["ok"] and p["via_key"] == "/keys/me/id_ed25519" and "authorise the head's key" in p["note"]
    assert not any(a for _, a, _ in calls)                    # looking changes nothing
    e, p = enrol.host_add(c, "studio", "studio.local", "me")
    assert ("/keys/me/id_ed25519", True, "ssh-ed25519 AAAAhead head\n") in calls      # the key on stdin, through theirs
    assert "via_key" not in p and e["enrolling"] and o.cfg()["hosts"][-1]["name"] == "studio"
    let_in.clear()                                            # no key is let in: said, with the line to add by hand
    p = enrol.probe(c, "other.local", "me")
    assert not p["login"] and "ssh-ed25519 AAAAhead head" in p["fix"]


def test_the_mac_collector_install_makes_its_directory_first():
    sh = (enrol.pathlib.Path(enrol.__file__).parent / "metrics" / "install-mac-metrics.sh").read_text()
    assert "sudo -n mkdir -p /usr/local/bin && sudo -n install -m 0755 /tmp/nx-mac-textfile.sh /usr/local/bin/" in sh


def test_the_mac_exporter_runs_as_a_system_service_where_nobody_is_logged_in():
    sh = (enrol.pathlib.Path(enrol.__file__).parent / "metrics" / "install-mac-metrics.sh").read_text()
    assert 'launchctl print gui/\\$(id -u) >/dev/null 2>&1"; then' in sh              # a desktop session: the user's agent
    daemon = sh[sh.index("no desktop session on this Mac"):]
    assert "<key>UserName</key><string>$USER</string>" in daemon and "launchctl bootstrap system /Library/LaunchDaemons/$L.plist" in daemon
    assert "rm -f ~/Library/LaunchAgents/$L.plist" in daemon                         # never both: they would fight for the port


def test_link_metrics_go_where_the_heads_exporter_reads(tmp_path, monkeypatch):
    own, node = tmp_path / "own", tmp_path / "node"
    monkeypatch.setattr(enrol, "LINKS_PROM", None)
    monkeypatch.setitem(enrol.P, "textfile_dir", str(own))
    real = enrol.pathlib.Path
    monkeypatch.setattr(enrol.pathlib, "Path", lambda p: node if str(p) == "/var/lib/prometheus/node-exporter" else real(p))
    assert enrol.links_prom() == own / "noctyx-links.prom"            # neither exists: the site's own
    own.mkdir(), node.mkdir()
    (node / enrol.P["textfile_name"]).write_text("")                  # the collector writes here: this one is read
    assert enrol.links_prom() == node / "noctyx-links.prom"


def test_a_joined_link_becomes_one_slot_watch_only_on_macs(site, monkeypatch):
    _macs(site, monkeypatch, {"m1": A, "m2": B})
    enrol.link_join(o.cfg(), "m1", "m2", "studio-pair")
    for args, why in ((("nope", "s", 8888), "no link named"), (("studio-pair", "s", 0), "port"), (("studio-pair", "s", "8888"), "port"),
                      (("studio-pair", "S S", 8888), "short name"), (("studio-pair", "s", 8888, "gpu-01"), "not one of")):
        with pytest.raises(Bad, match=why):
            enrol.link_slot(o.cfg(), *args)
    rec = enrol.link_slot(o.cfg(), "studio-pair", "studio", 8888, "m2")
    assert rec == {"head": "m2", "worker": "m1", "port": 8888, "link": "studio-pair", "deploy": False}
    assert o.cfg()["recipes"]["slots"]["studio"] == rec and enrol.links_view(o.cfg())["joined"][0]["slot"] == "studio"
    with pytest.raises(Bad, match="already uses one of these machines"):
        enrol.link_slot(o.cfg(), "studio-pair", "again", 9000)
    with pytest.raises(Bad, match="slot studio is made from this link"):
        enrol.link_remove(o.cfg(), "studio-pair")
    with pytest.raises(Bad, match="serves in slot studio"):
        enrol.host_remove(o.cfg(), "m1")
    from noctyx import console as ui
    monkeypatch.setattr(ui.CM, "cfg", o.cfg)
    assert ui.valid_params("linkSlot", {"link": "studio-pair", "slot": "s2", "port": 9000, "head": "m1"})
    for bad in ({"link": "x", "slot": "s2", "port": 9000}, {"link": "studio-pair", "slot": "s2", "port": "9000"},
                {"link": "studio-pair", "slot": "s2", "port": 9000, "head": "gpu-01"}, {"link": "studio-pair", "slot": "--x", "port": 9000}):
        assert not ui.valid_params("linkSlot", bad)
    assert "linkSlot" in ui.ADMIN_ACTIONS

