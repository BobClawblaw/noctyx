#!/usr/bin/env bash
# Noctyx — install/refresh the agent on one node, from the head node.
# Run through `noctyx install-agent --host NAME [--profile P] [--with-client-timer]`, which exports the
# site's paths (NX_*) and renders the agent for this site first.
#
# Secrets never travel on a command line (they would show in every node's `ps`). They are piped through
# stdin into `install`/`tee`, which write them 0600 root.
set -euo pipefail

: "${NOCTYX_CONFIG:?run through noctyx install-agent}" "${NX_AGENT_FILE:?}" "${NX_DUMPS_FILE:?}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CFG=$NOCTYX_CONFIG
SSH_USER=$(python3 -c 'import json,sys;c=json.load(open(sys.argv[1]));print((c.get("server",{}).get("ssh") or c["ssh"])["user"])' "$CFG")
SSH_KEY=$(python3 -c 'import json,sys;c=json.load(open(sys.argv[1]));print((c.get("server",{}).get("ssh") or {}).get("key","/root/.ssh/id_ed25519"))' "$CFG")
HOST=""; PROFILE=system; WITH_TIMER=0

while [[ $# -gt 0 ]]; do case $1 in
  --host) HOST=$2; shift 2;; --profile) PROFILE=$2; shift 2;;
  --with-client-timer) WITH_TIMER=1; shift;; --verify) shift;;
  *) echo "unknown arg: $1" >&2; exit 1;;
esac; done
[[ -n $HOST ]] || { echo "usage: $0 --host NAME [--profile P] [--with-client-timer]" >&2; exit 1; }
# these go into shell commands on the node: plain names and paths only, so none needs quoting there
[[ $PROFILE =~ ^[A-Za-z0-9_-]+$ ]] || { echo "profile '$PROFILE': letters, digits, - and _ only" >&2; exit 1; }
for v in NX_NODE_ETC NX_AGENT_BIN NX_AGENT_UNIT NX_UNIT_PREFIX; do
  [[ ${!v:-} =~ ^[A-Za-z0-9/._@-]+$ ]] || { echo "paths: $v '${!v:-}' has characters a node's shell would split or expand" >&2; exit 1; }
done
[[ $EUID -eq 0 ]] || { echo "run as root (needs $SSH_KEY)" >&2; exit 1; }

read -r ADDR ARCH REPO LOCAL < <(python3 - "$CFG" "$HOST" <<'PY'
import json,sys
cfg=json.load(open(sys.argv[1]))
h=[x for x in cfg["hosts"] if x["name"]==sys.argv[2] and x.get("enabled",True)!=False]
if not h: print("MISSING"); sys.exit(0)
h=h[0]
print(h.get("address") or "MISSING", h["arch"], h["repo"], 1 if h.get("local") else 0)
PY
)
[[ $ADDR == MISSING || -z $ADDR ]] && { echo "host '$HOST' not in $CFG (or has no address)" >&2; exit 1; }

SRV=$(python3 -c 'import json,sys;c=json.load(open(sys.argv[1]));s=c["server"];print(s.get("rest_host") or s["address"],s["rest_port"],s["tls"]["ca"],sep="\t")' "$CFG")
IFS=$'\t' read -r SRV_ADDR SRV_PORT CA_LOCAL <<<"$SRV"
KEY_LOCAL="$NX_REPO_KEYS/$REPO.key"
CREDS_LOCAL="$NX_REPO_CREDS/$NX_REPO_DIR_PREFIX$REPO.pass"
[[ -r $KEY_LOCAL ]]   || { echo "$HOST has no repository yet ($KEY_LOCAL is missing): run \`sudo noctyx setup repos\` first" >&2; exit 1; }
[[ -r $CREDS_LOCAL ]] || { echo "missing $CREDS_LOCAL" >&2; exit 1; }
RU="$NX_REPO_DIR_PREFIX$REPO"                       # the endpoint login, and the repository's directory

E="ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new -i $SSH_KEY $SSH_USER@$ADDR"
# "local": true — the head itself: the same commands run here (as root already), no ssh to its own address
[[ ${LOCAL:-0} == 1 ]] && E="bash -c"
# put <mode> <local-file> <remote-path> — through stdin, so no secret is ever on a command line
# On the head itself a file can already be where it goes (the CA, when the head's and the nodes' config directories
# are the same one): `install` refuses to copy a file onto itself, so leave it.
put() { [[ ${LOCAL:-0} == 1 && $2 -ef $3 ]] && return 0
        $E "sudo -n install -d -o root -g root '$(dirname "$3")' && sudo -n install -m '$1' -o root -g root /dev/stdin '$3'" < "$2"; }
run() { $E "$1"; }

echo "== Noctyx agent install: $HOST ($ADDR, $ARCH, repo=$REPO) =="

# 1. restic present?
run "command -v restic >/dev/null" || {
  echo "  installing restic…"
  # a machine that has never run `apt-get update` (a fresh cloud image) knows no packages: refresh once and retry
  run "sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -q restic >/dev/null 2>&1" \
    || run "sudo -n apt-get update -q >/dev/null && sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -q restic >/dev/null" \
    || { echo "  could not install restic on $HOST with apt: install it there, then run this again" >&2; exit 1; }
}

# 2. agent (rendered for this site by the orchestrator)
put 0755 "$NX_AGENT_FILE" "$NX_AGENT_BIN"
echo "  agent        -> $NX_AGENT_BIN"
# needrestart (apt's "restart services using old libraries") must never restart a backup or copy mid-run
if [[ -n ${NX_NEEDRESTART_FILE:-} ]] && $E "[ -d /etc/needrestart/conf.d ]"; then
  put 0644 "$NX_NEEDRESTART_FILE" "/etc/needrestart/conf.d/$NX_UNIT_PREFIX.conf"
  echo "  needrestart  -> /etc/needrestart/conf.d/$NX_UNIT_PREFIX.conf (never restarts $NX_UNIT_PREFIX-* units)"
fi

# 3. CA (also into the system trust store so curl/python/tooling agree)
put 0644 "$CA_LOCAL" "$NX_NODE_ETC/tls/ca.crt"
run "sudo -n cp $NX_NODE_ETC/tls/ca.crt /usr/local/share/ca-certificates/noctyx-ca.crt && sudo -n update-ca-certificates >/dev/null 2>&1" \
  && echo "  CA           -> $NX_NODE_ETC/tls/ca.crt (+ system trust)"

# 4. repo key + endpoint credential + assembled repository location, root-only. The location embeds the
#    credential, so it is a 0600 file used through restic --repository-file, never -r on a command line.
put 0600 "$KEY_LOCAL"   "$NX_NODE_ETC/repo-password"
put 0600 "$CREDS_LOCAL" "$NX_NODE_ETC/rest-pass"
TMP=$(mktemp); chmod 600 "$TMP"
printf '%s' "rest:https://$RU:$(cat "$CREDS_LOCAL")@$SRV_ADDR:$SRV_PORT/$RU/$REPO" > "$TMP"
put 0600 "$TMP" "$NX_NODE_ETC/repo-url"; rm -f "$TMP"
echo "  key+creds    -> repo-password, rest-pass, repo-url (0600 root)"

# 5. client.conf
$E "sudo -n tee $NX_NODE_ETC/client.conf >/dev/null" <<EOF
# Noctyx node configuration — 0600 root, generated by install-agent.sh
HOST=$HOST
TARGET=$HOST
REPO_ID=$REPO
REST_URL=https://$SRV_ADDR:$SRV_PORT
REST_USER=$RU
PASSWORD_FILE=$NX_NODE_ETC/repo-password
REST_PASS_FILE=$NX_NODE_ETC/rest-pass
CA_FILE=$NX_NODE_ETC/tls/ca.crt
EOF

# 6. exclusions + every profile's include paths, from the site config (the only place a profile is defined), so
#    `noctyx backup --profile P` works for each of them; the unit below runs --profile's. A profile may ship its own
#    exclusion list in the site's etc dir, used INSTEAD of the common one.
put 0644 "${NX_COMMON_FILE:?}" "$NX_NODE_ETC/exclusions-common.conf"

profile_paths() {   # no argument: the names of the site's profiles; a name: its paths
  python3 - "$CFG" "${1:-}" <<'PY'
import json, sys
profiles = json.load(open(sys.argv[1])).get("profiles", {})
if not sys.argv[2]:
    print("\n".join(profiles))
    sys.exit(0)
p = profiles.get(sys.argv[2])
if not p:
    sys.exit(f"profile '{sys.argv[2]}' is not defined in {sys.argv[1]}")
for x in p["paths"]:
    print(x)
PY
}
profile_paths "$PROFILE" >/dev/null || exit 1
for P in $(profile_paths); do
  [[ $P =~ ^[A-Za-z0-9_-]+$ ]] || continue
  [[ -r $NX_ETC/exclusions-$P.conf ]] && put 0644 "$NX_ETC/exclusions-$P.conf" "$NX_NODE_ETC/exclusions-$P.conf"
  run "sudo -n mkdir -p $NX_NODE_ETC/profile-$P.d"
  profile_paths "$P" | $E "sudo -n tee $NX_NODE_ETC/profile-$P.d/paths >/dev/null" \
    || { echo "could not resolve paths for profile '$P'" >&2; exit 1; }
  echo "  profile      -> $P paths: $(profile_paths "$P" | tr '\n' ' ')"
done
# The `system` profile is `/`: /boot and /boot/efi come along because the agent deliberately does NOT
# pass --one-file-system (a --one-file-system "full system backup" quietly omits the bootloader).

# 7. hooks dir
run "sudo -n mkdir -p $NX_NODE_ETC/hooks/pre.d $NX_NODE_ETC/hooks/post.d && sudo -n chmod 750 $NX_NODE_ETC/hooks"

# 8. systemd: service always, timer only if asked for (it bypasses the head's per-spindle lock)
run "sudo -n tee /etc/systemd/system/$NX_AGENT_UNIT.service >/dev/null" <<EOF
[Unit]
Description=Noctyx backup ($PROFILE)

[Service]
Type=oneshot
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
ExecStart=$NX_AGENT_BIN backup --profile $PROFILE
TimeoutStartSec=3d
EOF
if [[ $WITH_TIMER == 1 ]]; then
  run "sudo -n tee /etc/systemd/system/$NX_AGENT_UNIT.timer >/dev/null" <<'EOF'
[Unit]
Description=Nightly Noctyx backup (autonomous)

[Timer]
OnCalendar=*-*-* 02:15:00
RandomizedDelaySec=2400
Persistent=true
AccuracySec=60

[Install]
WantedBy=timers.target
EOF
  run "sudo -n systemctl daemon-reload && sudo -n systemctl enable --now $NX_AGENT_UNIT.timer"
  echo "  timer        -> autonomous nightly (opt-in; bypasses the head's per-spindle lock)"
else
  run "sudo -n systemctl daemon-reload"
  echo "  scheduling   -> by the head node (default), which holds the per-spindle lock"
fi

# 9. prove it: open the repository now, not at restore time
echo "  unlock test…"
if run "sudo -n restic --cacert $NX_NODE_ETC/tls/ca.crt --password-file $NX_NODE_ETC/repo-password --repository-file $NX_NODE_ETC/repo-url --no-cache snapshots >/dev/null 2>&1"; then
  echo "  unlock       -> OK (repository reachable, key correct, TLS trusted)"
else
  echo "  unlock       -> FAILED. In the order that matters:"
  echo "                   1. URL must be /<user>/<repo> — --private-repos refuses anything else"
  echo "                   2. the repository endpoint running? (noctyx nas-rest status)"
  echo "                   3. its htpasswd entry valid?"
  echo "                   4. CA trusted? repository key correct?"
  exit 2
fi

# 10. backup policy: per-profile exclusions, dump hook + config, current agent
"${NX_PY:-python3}" "${NX_ORCH:?}" policy-apply --host "$HOST" || { echo "  policy-apply FAILED" >&2; exit 2; }
echo "== installed: $HOST =="
