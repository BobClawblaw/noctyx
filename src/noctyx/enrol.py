"""Adding a machine to a running site, taking one out, and noticing machines that are cabled to each other.

  noctyx host-probe --address A [--user U]     what the head finds there (nothing is changed)
  noctyx enrol --name N --address A [--user U] add the machine and bring it into the fleet, step by step
  noctyx enrol --host N                        go on where an earlier run stopped
  noctyx host-remove --host N --yes            take it out of the site config (its data stays where it is)
  noctyx links [--check]                       machines linked to each other (Thunderbolt RDMA between Macs)
  noctyx link-join --a N --b M --name L        record a found link: it is then checked and alerted on
  noctyx link-remove --name L
  noctyx link-slot --link L --slot S --port P [--head N]   the linked pair as one model slot (watch-only)

A machine is written to the site config with `"enrolling": true` first. The scheduler leaves such a host
alone, so a half-added machine is not a failed backup; the last step takes the mark away. Every step is one
of the commands a person would run by hand, in the order they need, and its result is kept: a failed run
starts again at the step that failed.

A link is found from what two machines say about themselves, not from a form: each Mac lists its Thunderbolt
ports that carry RDMA, their addresses and the hardware address at the other end, and two machines whose
answers point at each other are a link. Machines are added one at a time; a link is noticed afterwards and
offered, and a joined link is recorded in the site config (`links`) with what it should look like, checked
with the tick, and exported as metrics the `MachineLinkDegraded` alert reads.
"""
import concurrent.futures
import datetime
import ipaddress
import json
import os
import pathlib
import subprocess
import sys
import time

from . import orchestrator as o
from .agent import Bad, USER, _address, _name

P = o.P
ENROL_DIR = o.STATE_DIR / "enrol"
LINKS_FILE = o.STATE_DIR / "links.json"
LINKS_PROM = None                  # tests set it; otherwise links_prom() finds the directory the head's exporter reads
KIND_TB = "thunderbolt-rdma"


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def links_prom():
    """Where the link metrics go: the textfile directory the head's exporter reads. That is the site's
    textfile_dir on a head Noctyx set up, and the node collector's directory on a head whose exporter was there
    before; the one that holds the collector's own file is the one being read."""
    if LINKS_PROM:
        return LINKS_PROM
    dirs = [pathlib.Path(P["textfile_dir"]), pathlib.Path("/var/lib/prometheus/node-exporter")]
    d = next((d for d in dirs if (d / P["textfile_name"]).exists()), None) or next((d for d in dirs if d.is_dir()), dirs[0])
    return d / f"{P['metric_prefix']}-links.prom"


def _user(v, c):
    v = str(v or "").strip() or c["server"]["ssh"]["user"]
    if not USER.match(v):
        raise Bad(f"a login name (a-z, 0-9, _ and -): {v!r}")
    return v


def _ssh(c, user, address, script, timeout=30, key=None, stdin=None):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=accept-new",
                           "-o", "IdentitiesOnly=yes", "-i", key or c["server"]["ssh"]["key"], f"{user}@{address}", script],
                          capture_output=True, text=True, timeout=timeout, input=stdin)


def own_keys(c, user):
    """Private keys of the people who run this site, on the head: the login user's and the site ssh user's.
    A new machine usually already lets one of them in; the head uses it once, to authorise its own key."""
    import pwd
    out = []
    for u in dict.fromkeys([user, c["server"]["ssh"]["user"], os.environ.get("SUDO_USER") or ""]):
        try:
            home = pathlib.Path(pwd.getpwnam(u).pw_dir)
        except (KeyError, TypeError):
            continue
        out += [str(f) for n in ("id_ed25519", "id_ecdsa", "id_rsa") if (f := home / ".ssh" / n).is_file()]
    return [k for k in out if k != c["server"]["ssh"]["key"]]


def authorise(c, user, address, via):
    """Put the head's public key into the login's authorized_keys, logging in with the key `via`. The key
    travels on stdin; a line already there is not added twice."""
    key = head_key(c)
    if not key:
        raise Bad("the head has no ssh key of its own yet (server.ssh.key)")
    r = _ssh(c, user, address, 'umask 077; mkdir -p ~/.ssh && k=$(cat) && { grep -qxF "$k" ~/.ssh/authorized_keys 2>/dev/null '
                               '|| printf "%s\\n" "$k" >> ~/.ssh/authorized_keys; } && chmod 600 ~/.ssh/authorized_keys',
             key=via, stdin=key + "\n")
    if r.returncode != 0:
        raise Bad(f"could not authorise the head's key on {address}: {(r.stderr.strip().splitlines() or ['ssh failed'])[-1][:200]}")
    o.audit("key-authorised", address=address, user=user, via=via)


def head_key(c):
    """The head's public key: the line a new machine authorises for the login user."""
    try:
        return pathlib.Path(c["server"]["ssh"]["key"] + ".pub").read_text().strip()
    except OSError:
        return None


# ── what is at an address ────────────────────────────────────────────────────
PROBE = r'''K=$(uname -s); echo "kernel=$K"; echo "arch=$(uname -m)"; echo "hostname=$(hostname -s)"
if sudo -n true 2>/dev/null; then echo sudo=1; else echo sudo=0; fi
if [ "$K" = Darwin ]; then
  echo "os=macOS $(sw_vers -productVersion)"; echo "mem=$(sysctl -n hw.memsize)"
  echo "cpu=$(sysctl -n machdep.cpu.brand_string)"; echo "model=$(sysctl -n hw.model)"
  if [ -x /opt/homebrew/bin/brew ] || [ -x /usr/local/bin/brew ]; then echo brew=1; else echo brew=0; fi
else
  echo "os=$(. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME")"; echo "mem=$(awk '/MemTotal/{printf "%d", $2*1024}' /proc/meminfo)"
  echo "cpu=$(awk -F': ' '/model name/{print $2; exit}' /proc/cpuinfo)"
  echo "gpu=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | paste -sd, -)"
  if command -v apt-get >/dev/null; then echo apt=1; else echo apt=0; fi
  if command -v python3 >/dev/null; then echo python3=1; else echo python3=0; fi
fi'''


def probe(c, address, user=None):
    """What the head finds at address when it logs in as user with its own key. Changes nothing there.
    -> {ok, login, why, fix, blockers: [...], os, mac, arch, hostname, mem_gb, cpu, gpu, ...}"""
    user = _user(user, c)
    out = {"address": address, "ssh_user": user, "ok": False, "login": False, "blockers": []}
    key = head_key(c)
    try:
        r = _ssh(c, user, address, PROBE)
        if r.returncode != 0:          # the head's own key is not let in yet: one of its people's keys may be
            for k in own_keys(c, user):
                r2 = _ssh(c, user, address, PROBE, key=k)
                if r2.returncode == 0:
                    r, out["via_key"] = r2, k
                    out["note"] = (f"The head's own key is not authorised there yet. {user}'s key on the head is: adding "
                                   f"the machine uses it once to authorise the head's key for {user}.")
                    break
    except subprocess.TimeoutExpired:
        return out | {"why": "ssh timed out", "blockers": ["nothing answered the login in time"]}
    if r.returncode != 0:
        why = (r.stderr.strip().splitlines() or ["ssh failed"])[-1][:200]
        return out | {"why": why, "blockers": [f"the head cannot log in as {user}: {why}"],
                      "fix": f"on that machine, as {user}: add the head's key to ~/.ssh/authorized_keys"
                             + (f"\n{key}" if key else "") + "\n(a Mac also needs Remote Login on, in Sharing)"}
    f = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)
    mac = f.get("kernel") == "Darwin"
    out |= {"login": True, "mac": mac, "os": f.get("os") or f.get("kernel"), "arch": f.get("arch"),
            "hostname": f.get("hostname"), "cpu": (f.get("cpu") or "").strip() or None, "gpu": f.get("gpu") or None,
            "model": f.get("model"), "mem_gb": round(int(f.get("mem") or 0) / 2 ** 30) or None,
            "passwordless_sudo": f.get("sudo") == "1"}
    b = out["blockers"]
    if f.get("kernel") not in ("Darwin", "Linux"):
        b.append(f"{f.get('kernel') or 'this system'} is not one Noctyx manages (Linux and macOS)")
    if not out["passwordless_sudo"]:
        b.append(f"{user} has no passwordless sudo there")
        out["fix"] = f"on that machine: echo '{user} ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/noctyx"
    if mac and f.get("brew") != "1":
        b.append("Homebrew is not installed (the exporter comes from it): https://brew.sh")
    if not mac and f.get("apt") == "0":
        b.append("no apt-get: the agent and the exporter install from Debian or Ubuntu packages")
    if not mac and f.get("python3") == "0":
        b.append("no python3 on the machine (the agent's hooks need it)")
    out["path"] = "monitored" if mac else "backed-up"
    out["ok"] = not b
    out["why"] = "; ".join(b) or None
    return out


# ── the site config's lists (hosts, repositories): one element changes, the rest stays byte for byte ──
def _str_end(t, i):
    j, esc = i + 1, False
    while esc or t[j] != '"':
        esc = not esc and t[j] == "\\"
        j += 1
    return j + 1


def _close(t, i):
    """i at a "[" or "{" -> where its closing bracket is."""
    depth = 0
    while True:
        ch = t[i]
        if ch == '"':
            i = _str_end(t, i)
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1


def _top_list(t, key):
    """Where the "[" of a top-level key's list is, or None."""
    i, depth, want, n = 0, 0, json.dumps(key), len(t)
    while i < n:
        ch = t[i]
        if ch == '"':
            j = _str_end(t, i)
            k = j
            while k < n and t[k] in " \t\r\n":
                k += 1
            if depth == 1 and k < n and t[k] == ":" and t[i:j] == want:
                k += 1
                while t[k] in " \t\r\n":
                    k += 1
                return k if t[k] == "[" else None
            i = j
            continue
        depth += ch in "[{"
        depth -= ch in "]}"
        i += 1
    return None


def _elements(t, i):
    """i at a "[" -> [(start, end)] of its elements."""
    out, k = [], i + 1
    while True:
        while t[k] in " \t\r\n,":
            k += 1
        if t[k] == "]":
            return out
        if t[k] in "[{":
            e = _close(t, k) + 1
        elif t[k] == '"':
            e = _str_end(t, k)
        else:
            e = k
            while t[e] not in ",]\r\n":
                e += 1
        out.append((k, e))
        k = e


def _one_line(v):
    return "{ " + ", ".join(f"{json.dumps(k)}: {json.dumps(x, ensure_ascii=False)}" for k, x in v.items()) + " }"


def edit_list(key, index, value, why):
    """Change the site config's list `key`: index None appends value, value None removes the element at index,
    both given replaces it. Only that element's text changes; checked by parsing before the file is replaced,
    and the file as it was goes to config-history."""
    t = open(o.CFG_PATH).read()
    at = _top_list(t, key)
    if at is None:
        raise RuntimeError(f"the site config has no list {key!r}")
    els = _elements(t, at)
    want = list(json.loads(t)[key])
    if index is None:
        want.append(value)
        if els:
            ls = t.rfind("\n", 0, els[-1][0]) + 1
            pad = t[ls:els[-1][0]] if not t[ls:els[-1][0]].strip() else "    "
            new = t[:els[-1][1]] + ",\n" + pad + _one_line(value) + t[els[-1][1]:]
        else:
            new = t[:at + 1] + "\n    " + _one_line(value) + "\n  " + t[_close(t, at):]
    elif value is None:
        del want[index]
        s, e = els[index]
        if index > 0:
            s = els[index - 1][1]              # with the comma before it
        elif len(els) > 1:
            e = els[1][0]                      # the first: with the comma after it
        new = t[:s] + t[e:]
    else:
        want[index] = value
        new = t[:els[index][0]] + _one_line(value) + t[els[index][1]:]
    o._replace_cfg(new, key, want)
    o.audit("config-list", key=key, why=why)


def _index(c, name):
    return next((i for i, h in enumerate(c["hosts"]) if h.get("name") == name), None)


# ── add, remove ──────────────────────────────────────────────────────────────
def host_add(c, name, address, user=None):
    """Probe, then write the host entry (marked enrolling). -> (entry, probe result). Raises Bad."""
    name, address, user = _name(name), _address(address), _user(user, c)
    if _index(c, name) is not None:
        raise Bad(f"{name} is already in the site")
    if any(h.get("address") == address for h in c["hosts"]):
        raise Bad(f"{address} is already in the site")
    p = probe(c, address, user)
    if not p["login"]:
        raise Bad(f"{p['why']}. {p.get('fix', '')}".strip())
    if not p["ok"]:
        raise Bad(f"not ready: {p['why']}" + (f". {p['fix']}" if p.get("fix") else ""))
    if p.get("via_key"):        # let in by one of the site's people's keys: the head's own key goes in now
        authorise(c, user, address, p["via_key"])
        p = probe(c, address, user)
        if not p["ok"] or p.get("via_key"):
            raise Bad(f"the head's key was added on {address} but its login is still refused: {p.get('why') or 'not accepted'}")
    e = {"name": name, "address": address, "arch": p["arch"] or "x86_64"}
    if p["mac"]:                # a Mac is monitored, never backed up (Time Machine is its backup): no repository
        e |= {"os": "macos", "repo": None, "backup": False, "ssh_user": user}
    else:
        from . import firstrun
        sp = firstrun.spindles(c)
        if not sp:
            raise Bad("the site has no backup storage yet: finish `noctyx setup` first")
        e |= {"repo": name}
        if user != c["server"]["ssh"]["user"]:
            e["ssh_user"] = user
        if not any(r.get("id") == name for r in c.get("repositories") or []):
            edit_list("repositories", None, {"id": name, "spindle": next(iter(sp))}, f"repository for {name}")
    e["enrolling"] = True
    edit_list("hosts", None, e, f"add {name}")
    o.audit("host-added", host=name, address=address, os="macos" if p["mac"] else "linux",
            by=os.environ.get("NOCTYX_BY") or os.environ.get("SUDO_USER"))
    return e, p


def host_remove(c, name):
    """Take a host out of the site config. Its repository, its snapshots and what was installed on it stay."""
    i = _index(c, name)
    if i is None:
        raise Bad(f"{name} is not in the site")
    h = c["hosts"][i]
    if h.get("local") or o.is_head(c, h):
        raise Bad(f"{name} is the head")
    used = [s for s, v in ((c.get("recipes") or {}).get("slots") or {}).items() if name in (v.get("head"), v.get("worker"))]
    if used:
        raise Bad(f"{name} serves in slot {', '.join(used)}: take it out of the slot first")
    joined = [n for n, v in (c.get("links") or {}).items() if name in v.get("members", [])]
    for n in joined:
        link_remove(o.cfg(), n)
    edit_list("hosts", i, None, f"remove {name}")
    (ENROL_DIR / f"{name}.json").unlink(missing_ok=True)
    o.audit("host-removed", host=name, by=os.environ.get("NOCTYX_BY") or os.environ.get("SUDO_USER"))
    left = []
    if h.get("repo"):
        left.append(f"repository {h['repo']} and its snapshots are kept (noctyx prune works on them as before)")
    left.append("what Noctyx installed on the machine (the exporter"
                + (", the agent" if h.get("repo") else "") + ") is still there")
    return left


# ── the steps ────────────────────────────────────────────────────────────────
def _cli(*args):
    return [sys.executable, "-m", "noctyx.cli", *args]


def _call(argv):
    """One of Noctyx's own commands as a child, its output going where ours goes. The child finds the package
    however this process was started (the console runs the orchestrator as a file)."""
    here = str(pathlib.Path(__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": here + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
    sys.stdout.flush()
    return subprocess.call(argv, env=env)


def steps_for(c, h):
    """[(id, title, argv or callable)] in the order a new machine needs them."""
    n = h["name"]
    # a machine known by name (DHCP, several interfaces): its wired address is found and kept first, since the
    # exporter's certificate and the scrape target are made for that address
    named = [] if o._IPV4.match(h.get("address") or "") else [("address", "Its wired address, kept for ssh and scrapes", _step_address)]
    if h.get("os") == "macos":
        return [("login", "The head logs in and has sudo", _step_login), *named,
                ("metrics", "Exporter and GPU collector (Homebrew), certificate, Prometheus target",
                 _cli("tool", "install-mac-metrics", n)),
                ("inventory", "What is installed, against the site's pins", _cli("versions", "--host", n)),
                ("links", "Links to other machines", _step_links),
                ("enable", "In the fleet", _step_enable)]
    return [("login", "The head logs in and has sudo", _step_login), *named,
            ("repository", "Repository, its key and its endpoint login", _step_repo),
            ("agent", "Backup agent, restic, CA, credentials, profiles", _cli("install-agent", "--host", n)),
            ("metrics", "Exporter, certificate, Prometheus target", _cli("tool", "install-node-metrics", "--host", n)),
            ("path", "Network path to the head, measured", _cli("probe", "--host", n)),
            ("inventory", "What is installed, against the site's pins", _cli("versions", "--host", n)),
            ("links", "Links to other machines", _step_links),
            ("enable", "In the fleet: the scheduler takes its first backup", _step_enable)]


OPTIONAL = {"inventory", "links", "path"}          # a failure is shown and the run goes on


def _step_login(c, h):
    p = probe(c, o.addr(h) or h["address"], h.get("ssh_user"))
    return (0 if p["ok"] else 1), (p["why"] or f"{p['os']}, {p['arch']}, {p.get('mem_gb')} GB")


def _step_address(c, h):
    rc = _call([sys.executable, "-m", "noctyx.metrics.llm_discover"])
    ip = o.addr(h)
    if not ip or not o._IPV4.match(ip):
        return 1, f"{h['address']} did not give a wired address (llm-discover exit {rc}): is its Ethernet connected?"
    return 0, ip


def _step_repo(c, h):
    ht = pathlib.Path(P["etc"]) / "htpasswd"
    before = ht.read_bytes() if ht.exists() else b""
    rc = _call(_cli("setup", "repos"))
    if rc:
        return rc, "noctyx setup repos failed"
    if o.rest_on_nas(c) and (ht.read_bytes() if ht.exists() else b"") != before:
        # the endpoint on the NAS reads its own copy of the logins: a restart, so never under a running backup
        busy = o.spindle_holder(h.get("spindle") or o.nas_name(c))
        if busy:
            return 1, f"the new endpoint login waits for the running job to end ({busy.get('what', 'a job')}): run it again then"
        rc = _call(_cli("nas-rest", "deploy"))
        return rc, "endpoint on the NAS redeployed with the new login" if not rc else "noctyx nas-rest deploy failed"
    return 0, "ready"


def _step_links(c, h):
    found = detect(c)
    mine = [l for l in found if h["name"] in l["members"]]
    if not mine:
        return 0, "none found"
    return 0, "; ".join(f"{l['kind']} with {next(m for m in l['members'] if m != h['name'])} "
                        f"({len(l['ports'])} port(s)): join it with noctyx link-join or on the Machines page" for l in mine)


def _step_enable(c, h):
    c = o.cfg()
    i = _index(c, h["name"])
    e = {k: v for k, v in c["hosts"][i].items() if k != "enrolling"}
    if e != c["hosts"][i]:
        edit_list("hosts", i, e, f"{h['name']} enrolled")
    return 0, "monitored" if h.get("os") == "macos" else "monitored, backups scheduled"


def state(name):
    try:
        return json.loads((ENROL_DIR / f"{name}.json").read_text())
    except (OSError, ValueError):
        return None


def _save(st):
    ENROL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ENROL_DIR / f".{st['host']}.tmp"
    tmp.write_text(json.dumps(st, indent=1))
    os.replace(tmp, ENROL_DIR / f"{st['host']}.json")


def enrol(name, say=print):
    """Run the steps a host still needs. -> 0 when it is in the fleet."""
    c = o.cfg()
    i = _index(c, name)
    if i is None:
        raise Bad(f"{name} is not in the site: add it first (noctyx enrol --name {name} --address …)")
    h = c["hosts"][i]
    plan = steps_for(c, h)
    old = {s["id"]: s for s in (state(name) or {}).get("steps", [])}
    st = {"host": name, "started": (state(name) or {}).get("started") or _now(), "done": False,
          "by": os.environ.get("NOCTYX_BY") or os.environ.get("SUDO_USER"),
          "steps": [{"id": sid, "title": title, "state": "ok" if old.get(sid, {}).get("state") == "ok" and sid != "enable"
                     else "pending", "detail": old.get(sid, {}).get("detail") if old.get(sid, {}).get("state") == "ok" else None}
                    for sid, title, _ in plan]}
    _save(st)
    for row, (sid, title, what) in zip(st["steps"], plan):
        if row["state"] == "ok":
            say(f"✓ {title}: done earlier")
            continue
        say(f"\n── {title}")
        row["state"], row["ts"] = "running", _now()
        _save(st)
        try:
            if callable(what):
                rc, detail = what(o.cfg(), h)
            else:
                say("$ noctyx " + " ".join(what[3:]))
                rc, detail = _call(what), None
        except Exception as e:
            rc, detail = 1, f"{type(e).__name__}: {e}"
        row["state"] = "ok" if rc == 0 else ("skipped" if sid in OPTIONAL else "failed")
        row["detail"] = detail or (None if rc == 0 else f"exit {rc}")
        _save(st)
        say(f"{'✓' if rc == 0 else '✗'} {title}" + (f": {row['detail']}" if row["detail"] else ""))
        if row["state"] == "failed":
            o.audit("enrol", host=name, ok=False, step=sid, detail=row["detail"])
            say(f"\n{name} is not in the fleet yet: stopped at “{title}”. Fix that, then run it again "
                f"(sudo noctyx enrol --host {name}); the steps already done are kept.")
            return 1
    st["done"], st["finished"] = True, _now()
    _save(st)
    o.audit("enrol", host=name, ok=True)
    skipped = [r["title"] for r in st["steps"] if r["state"] == "skipped"]
    say(f"\n{name} is in the fleet." + (f" Not done (they can be run later): {'; '.join(skipped)}." if skipped else ""))
    return 0


def pending(c):
    """Hosts still enrolling, each with its steps: what the Machines page shows."""
    out = []
    for h in c["hosts"]:
        if h.get("enrolling"):
            st = state(h["name"]) or {"steps": [], "done": False}
            out.append({"host": h["name"], "address": h.get("address"), "os": h.get("os", "linux"),
                        "started": st.get("started"), "steps": st["steps"]})
    return out


# ── links between machines ───────────────────────────────────────────────────
LINK_PROBE_MAC = r'''echo "rdma $(rdma_ctl status 2>/dev/null | head -1)"
for d in $(ibv_devices 2>/dev/null | awk 'NR>2{print $1}'); do i=${d#rdma_}
  echo "dev $i $(ibv_devinfo -d "$d" 2>/dev/null | awk '/state:/{print $2; exit}') $(ifconfig "$i" 2>/dev/null | awk '/ether /{e=$2} /inet /{a=$2; m=$4} END{print e, a, m}')"
  arp -an -i "$i" 2>/dev/null | awk -v i="$i" '$4 ~ /:/ {gsub(/[()]/, "", $2); print "peer", i, $2, $4}'
done
system_profiler SPThunderboltDataType 2>/dev/null | awk '/Status: Device connected/{c=1} /Speed:/{if(c){print "speed", $2; c=0}}' '''


def _mac_addr(m):
    try:
        return ":".join(f"{int(x, 16):02x}" for x in m.split(":"))
    except ValueError:
        return None


def parse_link_probe(text):
    """-> {rdma: bool, ports: {iface: {state, mac, ip, net, peers: {mac: ip}}}, speeds: [Gb/s]}"""
    out = {"rdma": False, "ports": {}, "speeds": []}
    for l in text.splitlines():
        w = l.split()
        if not w:
            continue
        if w[0] == "rdma":
            out["rdma"] = "enabled" in w[1:]
        elif w[0] == "dev" and len(w) >= 3:
            p = {"state": w[2], "mac": _mac_addr(w[3]) if len(w) > 3 else None, "ip": None, "net": None, "peers": {}}
            if len(w) > 5:
                try:
                    mask = str(ipaddress.ip_address(int(w[5], 16))) if w[5].startswith("0x") else w[5]
                    p["ip"], p["net"] = w[4], str(ipaddress.ip_network(f"{w[4]}/{mask}", strict=False))
                except ValueError:
                    pass
            out["ports"][w[1]] = p
        elif w[0] == "peer" and len(w) == 4 and w[1] in out["ports"] and _mac_addr(w[3]):
            out["ports"][w[1]]["peers"][_mac_addr(w[3])] = w[2]
        elif w[0] == "speed" and len(w) > 1:
            try:
                out["speeds"].append(float(w[1]))
            except ValueError:
                pass
    return out


def match_links(facts):
    """facts: {host: parse_link_probe()} -> the links between them. Two active RDMA ports are one cable when
    either end has seen the other's hardware address, or both hold an address in the same network."""
    found = []
    names = sorted(facts)
    for x, a in enumerate(names):
        for b in names[x + 1:]:
            ports = []
            for ia, pa in facts[a]["ports"].items():
                for ib, pb in facts[b]["ports"].items():
                    if pa["state"] != "PORT_ACTIVE" or pb["state"] != "PORT_ACTIVE":
                        continue
                    seen = (pb["mac"] and pb["mac"] in pa["peers"]) or (pa["mac"] and pa["mac"] in pb["peers"])
                    same = pa["net"] and pa["net"] == pb["net"] and pa["ip"] != pb["ip"]
                    if seen or same:
                        ports.append({"a_if": ia, "a_ip": pa["ip"], "b_if": ib, "b_ip": pb["ip"]})
            if ports:
                sp = sorted(facts[a]["speeds"] + facts[b]["speeds"])
                found.append({"kind": KIND_TB, "members": [a, b], "ports": ports,
                              "rdma": facts[a]["rdma"] and facts[b]["rdma"], "speed_gbit": sp[0] if sp else None})
    return found


def _link_facts(c, h):
    r = o.ssh(c, h, LINK_PROBE_MAC, timeout=40, sudo=False)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "ssh failed").strip()[-160:])
    return parse_link_probe(r.stdout)


def detect(c, save=True):
    """Ask every enabled Mac for its RDMA ports and match them. -> the links found now."""
    macs = [h for h in o.hosts(c) if h.get("os") == "macos" and h.get("address")]
    facts, errors = {}, {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for h, f in zip(macs, [ex.submit(_link_facts, c, h) for h in macs]):
            try:
                facts[h["name"]] = f.result()
            except Exception as e:
                errors[h["name"]] = str(e)[:160]
    found = match_links(facts)
    if save:
        o.STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = LINKS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ts": time.time(), "found": found, "unreachable": errors}, indent=1))
        os.replace(tmp, LINKS_FILE)
    return found


def _joined_name(c, members):
    return next((n for n, v in (c.get("links") or {}).items() if sorted(v.get("members", [])) == sorted(members)), None)


def links_view(c):
    """Found links with whether each is joined, and joined links with their last check: the Machines page."""
    try:
        seen = json.loads(LINKS_FILE.read_text())
    except (OSError, ValueError):
        seen = {"ts": None, "found": [], "unreachable": {}}
    slot_of = {v.get("link"): n for n, v in ((c.get("recipes") or {}).get("slots") or {}).items() if v.get("link")}
    return {"scanned": seen.get("ts"), "unreachable": seen.get("unreachable") or {},
            "found": [l | {"joined": _joined_name(c, l["members"])} for l in seen.get("found", [])],
            "joined": [{"name": n, **v, "check": (seen.get("checks") or {}).get(n), "slot": slot_of.get(n)}
                       for n, v in (c.get("links") or {}).items()]}


def link_join(c, a, b, name):
    """Record the link found between a and b: what it is, how many ports and what speed it should keep."""
    name = _name(name)
    if name in (c.get("links") or {}):
        raise Bad(f"a link named {name} exists")
    if _joined_name(c, [a, b]):
        raise Bad(f"{a} and {b} are already joined as {_joined_name(c, [a, b])}")
    l = next((x for x in detect(c) if sorted(x["members"]) == sorted([a, b])), None)
    if not l:
        raise Bad(f"no link found between {a} and {b} now (noctyx links shows what there is)")
    if not l["rdma"]:
        raise Bad(f"RDMA is not enabled on both of {a} and {b} (rdma_ctl status)")
    a, b = l["members"]
    rec = {"kind": l["kind"], "members": [a, b],
           "expect": {"ports": len(l["ports"]), "speed_gbit": l["speed_gbit"]},
           "addresses": {a: [p["a_ip"] for p in l["ports"]], b: [p["b_ip"] for p in l["ports"]]},
           "joined": _now()}
    o._write_block("links", {**(c.get("links") or {}), name: rec})
    o.audit("link-joined", link=name, members=[a, b], expect=rec["expect"],
            by=os.environ.get("NOCTYX_BY") or os.environ.get("SUDO_USER"))
    return rec


def link_slot(c, link, slot, port, head=None):
    """Make the two machines of a joined link one model slot: head and worker, the port the head serves on.
    The slot is watch-only when its head is not a Linux machine (Noctyx deploys through systemd units): Noctyx
    then shows what it serves, records it with recipe-adopt and says when that changes, and never switches it."""
    l = (c.get("links") or {}).get(link)
    if not l:
        raise Bad(f"no link named {link}")
    slot = _name(slot)
    r = dict(c.get("recipes") or {})
    slots = dict(r.get("slots") or {})
    if slot in slots:
        raise Bad(f"a slot named {slot} exists")
    if type(port) is not int or not 1 <= port <= 65535:
        raise Bad("port: 1 to 65535")
    head = head or l["members"][0]
    if head not in l["members"]:
        raise Bad(f"{head} is not one of {' and '.join(l['members'])}")
    worker = next(m for m in l["members"] if m != head)
    taken = [n for n, v in slots.items() if {head, worker} & {v.get("head"), v.get("worker")}]
    if taken:
        raise Bad(f"{', '.join(taken)} already uses one of these machines")
    by = {h["name"]: h for h in o.hosts(c)}
    if head not in by or worker not in by:
        raise Bad(f"{head} and {worker} must both be in the site")
    rec = {"head": head, "worker": worker, "port": port, "link": link}
    if by[head].get("os", "linux") != "linux":
        rec["deploy"] = False
    slots[slot] = rec
    r["slots"] = slots
    o._write_block("recipes", r)
    o.audit("slot-from-link", slot=slot, link=link, head=head, worker=worker, port=port,
            by=os.environ.get("NOCTYX_BY") or os.environ.get("SUDO_USER"))
    return rec


def link_remove(c, name):
    links = dict(c.get("links") or {})
    if name not in links:
        raise Bad(f"no link named {name}")
    used = [n for n, v in ((c.get("recipes") or {}).get("slots") or {}).items() if v.get("link") == name]
    if used:
        raise Bad(f"slot {', '.join(used)} is made from this link: take the slot out of the site config first")
    del links[name]
    o._write_block("links", links)
    o.audit("link-removed", link=name)


def check(c):
    """Look at every joined link again and say what is wrong with it. Writes the metrics the alert reads.
    -> {name: {ok, why: [...], ports, speed_gbit}}"""
    joined = c.get("links") or {}
    prom = links_prom()
    if not joined:
        prom.unlink(missing_ok=True)
        return {}
    found = {tuple(sorted(l["members"])): l for l in detect(c)}
    try:
        unreachable = json.loads(LINKS_FILE.read_text()).get("unreachable") or {}
    except (OSError, ValueError):
        unreachable = {}
    by_name = {h["name"]: h for h in o.hosts(c)}
    res = {}
    for name, v in joined.items():
        a, b = v["members"]
        l, why = found.get(tuple(sorted(v["members"]))), []
        down = [m for m in (a, b) if m in unreachable or m not in by_name]
        ports = len(l["ports"]) if l else 0
        speed = l["speed_gbit"] if l else None
        want = v.get("expect") or {}
        if down:
            why.append(f"{', '.join(down)} did not answer")
        elif not l:
            why.append("no active RDMA port between them")
        else:
            if ports < (want.get("ports") or 1):
                why.append(f"{ports} of {want['ports']} ports active")
            if want.get("speed_gbit") and speed and speed < want["speed_gbit"]:
                why.append(f"{speed:g} Gb/s, expected {want['speed_gbit']:g}")
            if not l["rdma"]:
                why.append("RDMA is not enabled on both")
            for p in l["ports"]:              # the cable carries traffic, not only a link light
                if p["b_ip"]:
                    r = o.ssh(c, by_name[a], f"ping -c 2 -t 3 {p['b_ip']}", timeout=20, sudo=False)
                    if r.returncode != 0:
                        why.append(f"{a} {p['a_if']} gets no answer from {p['b_ip']}")
        res[name] = {"ok": not why, "why": why, "ports": ports, "speed_gbit": speed, "ts": time.time()}
    pre = P["metric_prefix"]
    lines = [f"# HELP {pre}_link_ok 1: a joined link between two machines has its ports, speed and answers.",
             f"# TYPE {pre}_link_ok gauge", f"# TYPE {pre}_link_ports gauge", f"# TYPE {pre}_link_ports_expected gauge",
             f"# TYPE {pre}_link_speed_gbit gauge"]
    for name, r in res.items():
        v = joined[name]
        lab = f'link="{name}",kind="{v["kind"]}",a="{v["members"][0]}",b="{v["members"][1]}"'
        lines += [f"{pre}_link_ok{{{lab}}} {int(r['ok'])}", f"{pre}_link_ports{{{lab}}} {r['ports']}",
                  f"{pre}_link_ports_expected{{{lab}}} {(v.get('expect') or {}).get('ports') or 0}"]
        if r["speed_gbit"]:
            lines.append(f"{pre}_link_speed_gbit{{{lab}}} {r['speed_gbit']:g}")
    try:
        prom.parent.mkdir(parents=True, exist_ok=True)
        tmp = prom.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, prom)
        seen = json.loads(LINKS_FILE.read_text())
        seen["checks"] = res
        LINKS_FILE.write_text(json.dumps(seen, indent=1))
    except (OSError, ValueError) as e:
        print(f"  (link metrics not written: {e})", file=sys.stderr)
    return res


# ── commands ─────────────────────────────────────────────────────────────────
def _refuse(fn, *a):
    try:
        return fn(*a)
    except Bad as e:
        sys.exit(f"refused: {e}")


def cmd_host_probe(a):
    c = o.cfg()
    p = _refuse(lambda: probe(c, _address(a.address), a.user))
    print(json.dumps(p, indent=1))
    sys.exit(0 if p["ok"] else 1)


def cmd_enrol(a):
    c = o.cfg()
    if a.name:
        if not a.address:
            sys.exit("--name needs --address")
        if _index(c, _refuse(_name, a.name)) is None:
            e, p = _refuse(host_add, c, a.name, a.address, a.user)
            print(f"{e['name']}: {p['os']}, {p['arch']}, {p.get('mem_gb')} GB — added "
                  f"({'monitored, not backed up: a Mac' if p['mac'] else 'to be backed up'})")
        name = _name(a.name)
    elif a.host:
        name = a.host
    else:
        sys.exit("enrol: --name N --address A to add a machine, or --host N to go on with one")
    sys.exit(_refuse(enrol, name))


def cmd_host_remove(a):
    if not a.yes:
        sys.exit(f"this takes {a.host} out of the site config; say --yes")
    for line in _refuse(host_remove, o.cfg(), a.host):
        print(f"  {line}")
    print(f"{a.host} removed (the site config as it was: noctyx config-history)")


def cmd_links(a):
    c = o.cfg()
    if a.check:
        res = check(c)
        for n, r in res.items():
            print(f"  {n:<24} {'ok' if r['ok'] else 'DEGRADED: ' + '; '.join(r['why'])}  "
                  f"({r['ports']} port(s){', %g Gb/s' % r['speed_gbit'] if r['speed_gbit'] else ''})")
        if not res:
            print("  no joined links")
        sys.exit(0 if all(r["ok"] for r in res.values()) else 1)
    found = detect(c)
    v = links_view(c)
    for l in v["found"]:
        a_, b_ = l["members"]
        print(f"  {a_} ⇄ {b_}: {l['kind']}, {len(l['ports'])} port(s)"
              + (f", {l['speed_gbit']:g} Gb/s" if l["speed_gbit"] else "") + ("" if l["rdma"] else ", RDMA off")
              + (f" — joined as {l['joined']}" if l["joined"] else f" — not joined: noctyx link-join --a {a_} --b {b_} --name NAME"))
        for p in l["ports"]:
            print(f"      {a_} {p['a_if']} {p['a_ip'] or '-'}  ⇄  {b_} {p['b_if']} {p['b_ip'] or '-'}")
    if not found:
        print("  no links found between the site's machines")
    for n, why in v["unreachable"].items():
        print(f"  {n}: not asked ({why})")


def cmd_link_join(a):
    rec = _refuse(link_join, o.cfg(), a.a, a.b, a.name)
    print(f"{a.name}: {rec['kind']} between {' and '.join(rec['members'])}, expecting {rec['expect']['ports']} port(s)"
          + (f" at {rec['expect']['speed_gbit']:g} Gb/s" if rec["expect"]["speed_gbit"] else ""))
    check(o.cfg())


def cmd_link_slot(a):
    rec = _refuse(link_slot, o.cfg(), a.link, a.slot, a.port, a.head)
    print(f"{a.slot}: {rec['head']} (head) + {rec['worker']} on port {rec['port']}, from link {a.link}"
          + ("" if rec.get("deploy", True) else " — watch-only: Noctyx reports what it serves and never switches it"))
    print(f"  when it serves, record it: sudo noctyx recipe-adopt --slot {a.slot} --yes")


def cmd_link_remove(a):
    _refuse(link_remove, o.cfg(), a.name)
    check(o.cfg())
    print(f"{a.name}: no longer joined")


def add_parsers(sub):
    hp = sub.add_parser("host-probe", help="what the head finds at an address (changes nothing)")
    hp.add_argument("--address", required=True); hp.add_argument("--user")
    en = sub.add_parser("enrol", help="add a machine and bring it into the fleet, or go on with one")
    en.add_argument("--name"); en.add_argument("--address"); en.add_argument("--user"); en.add_argument("--host")
    hr = sub.add_parser("host-remove", help="take a machine out of the site config")
    hr.add_argument("--host", required=True); hr.add_argument("--yes", action="store_true")
    ln = sub.add_parser("links", help="machines linked to each other (Thunderbolt RDMA between Macs)")
    ln.add_argument("--check", action="store_true", help="check the joined links and write their metrics")
    lj = sub.add_parser("link-join", help="record a found link: it is then checked and alerted on")
    lj.add_argument("--a", required=True); lj.add_argument("--b", required=True); lj.add_argument("--name", required=True)
    lr = sub.add_parser("link-remove", help="forget a joined link"); lr.add_argument("--name", required=True)
    ls = sub.add_parser("link-slot", help="make the two machines of a joined link one model slot")
    ls.add_argument("--link", required=True); ls.add_argument("--slot", required=True)
    ls.add_argument("--port", required=True, type=int); ls.add_argument("--head")


HANDLERS = {"host-probe": cmd_host_probe, "enrol": cmd_enrol, "host-remove": cmd_host_remove, "links": cmd_links,
            "link-join": cmd_link_join, "link-remove": cmd_link_remove, "link-slot": cmd_link_slot}
