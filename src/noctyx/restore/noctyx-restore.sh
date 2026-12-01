#!/bin/bash
# Noctyx restore engine — run from the bootable restore volume on a bare machine.
#
# STATUS: restored machines end to end in drills on 2026-12-01, all virtual, all Ubuntu 24.04's cloud layout (GPT:
#         /, an ESP as partition 15, /boot as partition 16), onto blank disks, each booting from those disks alone
#         with its files matching the original's: x86_64 UEFI; x86_64 BIOS with a second disk (a data filesystem
#         and swap: rebuilt, kept and skipped); aarch64 UEFI (emulated).
#         NOT yet run on a physical machine. LVM is refused. Try it on a machine you can afford to lose before you
#         rely on it there.
#
# Flow:
#   discover server → trust CA → get inventory → pick host → get key → pick
#   snapshot → rebuild partition table from the captured sfdisk dump → make each
#   filesystem again with the UUID and label it had → restic restore → put back the
#   directories a backup leaves out → chroot: grub-install + initramfs + efibootmgr →
#   unmount → reboot.
#
# Usage:
#   noctyx-restore.sh --host node1 [--snapshot latest|ID] [--disk /dev/nvme0n1]
#                 [--key-file PATH] [--dry-run] [--yes] [--reboot]
#                 [--data-disk NAME=/dev/sdb]... [--skip-data]
#   --disk is where the disk that held / is rebuilt. A machine that also used filesystems on other disks needs a
#   word about each: --data-disk rebuilds one (wiping the device named), --skip-data restores without those not
#   found on this machine. A disk whose filesystems are still here is left alone without being asked.
set -uo pipefail

SERVER="${NX_SERVER:-}"            # empty → discovery
DIR_URL="${NX_DIR_URL:-}"
MNT=/mnt/restore
WORK=/tmp/nx-restore
DISK="" HOST="" SNAP="latest" KEY_FILE="${NX_KEY_FILE:-}" DRY="" ASSUME=no REBOOT=no LIST=""
DATA_DISKS=() SKIP_DATA=no

# --list hosts|snapshots: machine-readable answers for the recovery menu
# (noctyx-menu.sh). Data on stdout, everything human on stderr, nothing written.
log(){ if [[ -n $LIST ]]; then printf '[noctyx-restore] %s\n' "$*" >&2
       else printf '\n\033[1m[noctyx-restore]\033[0m %s\n' "$*"; fi; }
die(){ printf '\n\033[31m[noctyx-restore FATAL]\033[0m %s\n' "$*" >&2; exit 1; }
run(){ if [[ -n $DRY ]]; then echo "DRY: $*"; else "$@"; fi; }

# Everything this run mounts lives in a mount namespace of its own. The live system's services (logind, networkd,
# fwupd…) each keep a private copy of the mount table; a mount made here would otherwise show up in theirs and keep
# the disk busy after this script let go, so a second attempt could not repartition it. It also means every mount
# is gone when the script ends, however it ends.
if [[ -z ${NX_RESTORE_NS:-} ]] && command -v unshare >/dev/null && [[ " $* " != *" --list "* ]]; then
  exec env NX_RESTORE_NS=1 unshare --mount --propagation private -- /bin/bash "$0" "$@"
fi

while [[ $# -gt 0 ]]; do case $1 in
  --host) HOST=$2; shift 2;;
  --snapshot) SNAP=$2; shift 2;; --disk) DISK=$2; shift 2;;
  --key-file) KEY_FILE=$2; shift 2;; --server) SERVER=$2; shift 2;;
  --dry-run) DRY=1; shift;; --yes) ASSUME=yes; shift;; --reboot) REBOOT=yes; shift;;
  --list) LIST=$2; shift 2;;
  --data-disk) DATA_DISKS+=("$2"); shift 2;; --skip-data) SKIP_DATA=yes; shift;;
  *) die "unknown argument: $1";; esac; done

# restic is NOT in the Ubuntu live image: the stick carries the pinned binary per
# arch next to this script. grub-install and efibootmgr are NOT needed here —
# they run inside the restored system's chroot (step 10), which has its own.
HERE=$(cd "$(dirname "$0")" && pwd)
RARCH=$(uname -m | sed 's/aarch64/arm64/;s/x86_64/amd64/')
# Into the live root's overlay, NOT /run: /run is mounted noexec on 24.04
# ("Permission denied", VM test 2026-10-11).
if [[ -r $HERE/bin/restic-$RARCH ]] && ! command -v restic >/dev/null; then
  install -m 0755 "$HERE/bin/restic-$RARCH" /usr/local/bin/restic \
    || die "could not install restic from the stick into /usr/local/bin"
fi
# started by systemd (the recovery menu) there is no $HOME, and restic refuses to
# run without a cache dir ("neither $XDG_CACHE_HOME nor $HOME are defined")
export HOME=${HOME:-/root}
for t in restic sfdisk wipefs mkfs.ext4 mkfs.vfat blkid curl python3 nc; do
  command -v "$t" >/dev/null || die "restore volume is missing '$t' — this image is incomplete"
done

# ── 1. find the server ────────────────────────────────────────────────
# Broadcast probe first (this LAN is flat L2), then a static fallback. The
# restore volume must work on the worst day, which includes "the DHCP server
# you were relying on is on the machine that died".
if [[ -z $SERVER ]]; then
  log "discovering Noctyx server (UDP broadcast :20997)…"
  for i in 1 2 3; do
    REPLY=$(printf 'NX_DISCOVER?' | timeout 4 nc -u -b -w2 -p 40000 255.255.255.255 20997 2>/dev/null)
    [[ -n $REPLY ]] && break
    sleep 1
  done
  [[ -n $REPLY ]] || die "no Noctyx server found. Bring the network up (ip link set <if> up; dhclient) and/or pass --server <ip>. Discovery is UDP/20997 broadcast."
  # Take the URLs from the reply. Hardcoding a port here is how a port migration
  # silently breaks every existing restore volume.
  SERVER=$(printf '%s' "$REPLY" | python3 -c 'import json,sys; print(json.load(sys.stdin)["address"])' 2>/dev/null)
  DIR_URL=$(printf '%s' "$REPLY" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("directory_url",""))' 2>/dev/null)
  REST_URL_DISC=$(printf '%s' "$REPLY" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("rest_url",""))' 2>/dev/null)
fi
: "${DIR_URL:=https://$SERVER:20999}"   # static fallback, last resort
: "${REST_URL_DISC:=https://$SERVER:20998}"
log "server: $DIR_URL"

# ── 2. trust ──────────────────────────────────────────────────────────
mkdir -p "$WORK"
curl -fsSk "$DIR_URL/api/v1/ca" -o "$WORK/ca.crt" || die "could not fetch CA from $DIR_URL"
CURL=( curl --fail --silent --show-error --cacert "$WORK/ca.crt" )

# ── 3. inventory ─────────────────────────────────────────────────────
"${CURL[@]}" "$DIR_URL/api/v1/hosts" -o "$WORK/hosts.json" || die "could not fetch host inventory"
get_host_field(){ python3 - "$WORK/hosts.json" "$HOST" "$1" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); h=[x for x in d["hosts"] if x["name"]==sys.argv[2]]
if not h: sys.exit("host not in inventory")
print(h[0].get(sys.argv[3]) or "")
PY
}

if [[ $LIST == hosts ]]; then
  # name arch repo root_disk template macs(comma)
  python3 - "$WORK/hosts.json" <<'PY'
import json,sys
for h in json.load(open(sys.argv[1]))["hosts"]:
    print("\t".join([h["name"], h.get("arch",""), h.get("repo",""), h.get("root_disk") or "",
                     h.get("restore_template") or "", ",".join(h.get("macs") or [])]))
PY
  exit 0
fi
[[ -n $HOST ]] || { log "known hosts:"; python3 -c 'import json;print("  "+"  ".join(h["name"] for h in json.load(open("'"$WORK"'/hosts.json"))["hosts"]))'; die "--host is required"; }

REPO=$(get_host_field repo); ARCH=$(get_host_field arch); BOOT=$(get_host_field boot)
TPL=$(get_host_field restore_template); ROOTDISK_GUESS=$(get_host_field root_disk)
LVMV=$(get_host_field lvm); VG=$(get_host_field vg); LV=$(get_host_field lv)
[[ -n $REPO ]] || die "host '$HOST' not found in inventory"
log "restoring $HOST: repo=$REPO arch=$ARCH boot=$BOOT template=$TPL lvm=$LVMV"

if [[ -z $LIST ]] && [[ $TPL == gpt-esp-boot-lvm || $LVMV == True ]]; then
  die "LVM restore (template=$TPL) is Phase 5 and NOT implemented here. This engine
     currently rebuilds the plain GPT+ESP+ext4 layout used by the four aarch64
     clients. Refusing to guess at LVM on a machine you are about to wipe."
fi
# The firmware that started this restore volume is the one that will start the rebuilt disk, so the boot mode is
# read here, not from the inventory (a site that never set `boot` for a host has none there).
if [[ -d /sys/firmware/efi ]]; then FW=uefi; else FW=bios; fi
if [[ -n $BOOT && $BOOT != None && $BOOT != "$FW"* ]]; then
  log "note: the inventory says boot=$BOOT; this machine booted in $FW mode, which is what will be installed"
fi

DISK=${DISK:-$ROOTDISK_GUESS}
if [[ -z $LIST ]]; then
[[ -n $DISK ]] || die "--disk required (inventory had no root_disk)"
[[ -b $DISK ]] || die "$DISK is not a block device on this machine"
fi

# ── 4. the key ────────────────────────────────────────────────────────
# Never served by the directory service. Either on the restore volume (so the
# operator can rebuild a node without typing 44 characters) or typed in.
if [[ -z $KEY_FILE ]]; then
  # this stick's layout first, then an older stick's (cm-keys/)
  for c in /keys/$REPO.key /run/nx-keys/$REPO.key /mnt/nx-keys/$REPO.key "$HERE/keys/$REPO.key" \
           /cm-keys/$REPO.key /run/cm-keys/$REPO.key /mnt/cm-keys/$REPO.key "$HERE/cm-keys/$REPO.key"; do
    [[ -r $c ]] && KEY_FILE=$c && break
  done
fi
if [[ -n $KEY_FILE && -r $KEY_FILE ]]; then
  log "using repo key from $KEY_FILE"
else
  log "repo key for '$REPO' is required and is NOT downloadable from the server."
  read -rs -p "  paste key (input hidden): " k; echo
  printf '%s' "$k" > "$WORK/key"; KEY_FILE="$WORK/key"; unset k
fi

# The scheme STAYS. `rest:<head>:20998/...` fails with "first path segment
# in URL cannot contain colon" — the rest: backend wants rest:https://host:port/
# and a rehearsal dry-run caught it before a restore attempt ever did.
# Two DIFFERENT secrets, routinely confused:
#   repo encryption key  -> --password-file  (what decrypts the data)
#   REST basic-auth pass -> what the HTTP endpoint accepts
# AND, verified against 0.19.1 the hard way (401 on a rehearsal dry-run):
# the rest: backend does NOT read REST_USER/REST_PASSWORD env vars — the
# endpoint credential must be embedded in the location URL. Clients get this
# right via --repository-file; the restore engine previously set env vars and
# silently 401'd. Location file written 0600 under $WORK (0700 dir), not -r.
export REST_USER="@REPO_DIR_PREFIX@$REPO"
REST_PASSWORD=""
for c in "/creds/@REPO_DIR_PREFIX@$REPO.pass" "/run/nx-creds/@REPO_DIR_PREFIX@$REPO.pass" "$HERE/creds/@REPO_DIR_PREFIX@$REPO.pass" \
         "/cm-creds/@REPO_DIR_PREFIX@$REPO.pass" "/run/cm-creds/@REPO_DIR_PREFIX@$REPO.pass" "$HERE/cm-creds/@REPO_DIR_PREFIX@$REPO.pass"; do
  [[ -r $c ]] && REST_PASSWORD=$(cat "$c") && break
done
if [[ -z $REST_PASSWORD ]]; then
  echo "  REST basic-auth password for user '@REPO_DIR_PREFIX@$REPO' (separate from the repo key):"
  read -rs -p "  > " REST_PASSWORD; echo
  [[ -n $REST_PASSWORD ]] || die "no REST password; cannot talk to the repository endpoint"
fi
umask 077
printf 'rest:https://@REPO_DIR_PREFIX@%s:%s@%s/@REPO_DIR_PREFIX@%s/%s' "$REPO" "$REST_PASSWORD" \
  "${REST_URL_DISC#https://}" "$REPO" "$REPO" > "$WORK/repo-location"
RESTIC=( restic --cacert "$WORK/ca.crt" --password-file "$KEY_FILE"
         --repository-file "$WORK/repo-location" )

# ── 5. pick a snapshot ────────────────────────────────────────────────
log "reading snapshots for host $HOST…"
"${RESTIC[@]}" snapshots --host "$HOST" --json > "$WORK/snaps.json" 2>"$WORK/snaps.err" \
  || die "could not list snapshots: $(tail -2 "$WORK/snaps.err" | tr '\n' ' ')"
if [[ $LIST == snapshots ]]; then
  # short_id time(UTC, to the minute) profile size_processed
  python3 - "$WORK/snaps.json" <<'PY'
import json,sys
for x in reversed(json.load(open(sys.argv[1]))):
    prof = next((t[8:] for t in x.get("tags") or [] if t.startswith("profile-")), "?")
    gb = (x.get("summary") or {}).get("total_bytes_processed", 0) / 1e9
    print(f'{x["short_id"]}\t{x["time"][:16].replace("T", " ")}\t{prof}\t{gb:.0f} GB')
PY
  exit 0
fi
if [[ $SNAP == latest ]]; then
  SNAP=$(python3 -c 'import json;s=[x for x in json.load(open("'"$WORK"'/snaps.json")) if "profile-system" in (x.get("tags") or [])];print(s[-1]["short_id"] if s else "")')
  [[ -n $SNAP ]] || die "no snapshots exist for host '$HOST'"
fi
DESC=$(python3 -c 'import json;s=json.load(open("'"$WORK"'/snaps.json"));m=[x for x in s if x["short_id"].startswith("'"$SNAP"'")];print(m[-1]["time"][:19] if m else "?")')
log "snapshot $SNAP  taken $DESC"

# ── 6. what was on the machine ───────────────────────────────────────
# The partition tables and filesystems come from the snapshot's captured fsmeta, not from a
# template. A machine restored to a subtly different layout than it was backed
# up with is the difference between "it came back" and "it came back wrong".
log "extracting captured filesystem metadata…"
SNAP_FULL=$(python3 -c 'import json;s=json.load(open("'"$WORK"'/snaps.json"));m=[x for x in s if x["short_id"].startswith("'"$SNAP"'")];print(m[-1]["id"])')
mkdir -p "$WORK/meta"
"${RESTIC[@]}" restore "$SNAP_FULL" --target "$WORK/meta" \
  --include '@NODE_LIB@/fsmeta' 2>/dev/null || true
# The agent backs up the TIMESTAMPED capture dir; the `current` symlink is not a
# backup target and is NOT in the snapshot. Matching '*fsmeta/current' made a
# real rehearsal fail here: the metadata was in the snapshot all along under its
# timestamp, the engine just couldn't see it. Match any capture dir, prefer the
# newest, and require it to actually contain the partition dump.
META=""
for d in $(find "$WORK/meta" -path '*fsmeta/*' -type d 2>/dev/null | sort -r); do
  compgen -G "$d/partitions/*.sfdisk" > /dev/null && META=$d && break
done
[[ -n $META ]] || die "no captured fsmeta with a partition dump in this snapshot — cannot rebuild the partition table faithfully"

# The plan comes from the capture (lsblk.txt, blkid.txt), because a blank disk has no filesystems to look at.
# One line per filesystem that was mounted or was swap: disk partition-number fstype uuid label mountpoint.
# The disk that held / is the one --disk rebuilds; its lines come first. Every filesystem is made again with the
# UUID and label it had, so fstab, grub.cfg and the initramfs in the snapshot still name the right devices.
PLAN="$WORK/fs.plan"; : > "$PLAN"; SRCDISK=""
if [[ -r $META/lsblk.txt ]]; then
  SRCDISK=$(python3 - "$META" "$PLAN" <<'PY'
import re, sys, pathlib
meta, plan = pathlib.Path(sys.argv[1]), sys.argv[2]
rows = [dict(re.findall(r'(\w+)="([^"]*)"', l)) for l in (meta / "lsblk.txt").read_text().splitlines()]
labels = {}
if (meta / "blkid.txt").exists():
    for l in (meta / "blkid.txt").read_text().splitlines():
        dev, _, rest = l.partition(":")
        m = re.search(r'(?<!PART)LABEL="([^"]*)"', rest)
        if m:
            labels[dev.strip()] = m.group(1)
root = next((r for r in rows if r.get("MOUNTPOINT") == "/"), None)
disks = sorted((r["NAME"] for r in rows if r.get("TYPE") == "disk"), key=len, reverse=True)
def disk_of(name):
    return next((d for d in disks if name.startswith(d) and name != d), None)
rootdisk = disk_of(root["NAME"]) if root else None
if not rootdisk:
    sys.exit(0)
out = []
for r in rows:
    n, mp, fs = r["NAME"], r.get("MOUNTPOINT") or "", r.get("FSTYPE") or ""
    d = disk_of(n)
    if r.get("TYPE") != "part" or not d or not fs:
        continue
    if d != rootdisk and not (mp.startswith("/") or fs == "swap"):
        continue                      # another disk's filesystem that this system did not use
    num = re.search(r"(\d+)$", n).group(1)
    path = r.get("PATH") or "/dev/" + n
    out.append((d != rootdisk, len(mp) if mp.startswith("/") else 9999, " ".join(
        [d, num, fs, r.get("UUID") or "-", (labels.get(path) or "-").replace(" ", "\\x20"),
         mp if mp.startswith("/") else "-"])))
open(plan, "w").write("".join(l + "\n" for *_, l in sorted(out)))
print(rootdisk)
PY
)
fi
partof() { if [[ $1 =~ [0-9]$ ]]; then echo "${1}p$2"; else echo "$1$2"; fi; }
part() { partof "$DISK" "$1"; }

# Filesystems on OTHER disks than the one that held / (a data disk, a second swap). Each such disk is one of:
#   rebuilt   --data-disk NAME=/dev/X was given: its table and filesystems are made again, like the root disk's
#   kept      its filesystems are on this machine already (found by UUID): left alone, their files not restored
#   skipped   --skip-data: not here and not rebuilt; its files are not restored and its fstab lines get `nofail`
# Anything else stops here, before a single byte is written: a machine whose fstab waits for a missing disk does
# not boot, and the files of a missing disk would otherwise fill up /.
declare -A DMAP=() DSTATE=()
for m in "${DATA_DISKS[@]}"; do
  [[ $m == *=/dev/* ]] || die "--data-disk wants NAME=/dev/DEVICE (the disk's name when it was backed up, and where to rebuild it), got '$m'"
  DMAP[${m%%=*}]=${m#*=}
done
OTHER=$(awk -v r="$SRCDISK" '$1!=r{print $1}' "$PLAN" | sort -u)
for d in "${!DMAP[@]}"; do
  grep -qx "$d" <<<"$OTHER" || die "--data-disk $d=…: the backup has no disk '$d' with filesystems in use (it has: ${OTHER//$'\n'/ })"
done
MISSING=""
for d in $OTHER; do
  if [[ -n ${DMAP[$d]:-} ]]; then
    dev=${DMAP[$d]}
    [[ -n $DRY || -b $dev ]] || die "--data-disk $d=$dev: $dev is not a block device on this machine"
    [[ $dev != "$DISK" ]] || die "--data-disk $d=$dev is the disk --disk rebuilds"
    [[ -r $META/partitions/$d.sfdisk ]] || die "the backup has no partition table for $d, so it cannot be rebuilt"
    DSTATE[$d]=rebuilt; continue
  fi
  here=yes
  while read -r _ _ _ uuid _ _; do
    [[ $uuid != - ]] && blkid -U "$uuid" >/dev/null 2>&1 || here=no
  done < <(awk -v d="$d" '$1==d' "$PLAN")
  if [[ $here == yes ]]; then DSTATE[$d]=kept
  elif [[ $SKIP_DATA == yes ]]; then DSTATE[$d]=skipped
  else MISSING+=" $d"; fi
done
if [[ -n $MISSING ]]; then
  echo
  echo "  This machine also used filesystems on other disks, and they are not here:"
  for d in $MISSING; do awk -v d="$d" '$1==d{printf "    %s partition %s  %s  %s\n", $1, $2, $3, ($6=="-"?"(swap)":$6)}' "$PLAN"; done
  echo "  Choose for each disk:"
  echo "    --data-disk NAME=/dev/DEVICE   make its partitions and filesystems again on that device (it is wiped)."
  echo "                                   Files this snapshot holds for it are restored; data kept in another"
  echo "                                   backup profile comes back afterwards with \`noctyx restore\`."
  echo "    --skip-data                    restore without them: their files are not restored, and their fstab"
  echo "                                   lines get \`nofail\` so the machine boots."
  die "nothing was written. Disks to decide on:$MISSING"
fi

# ── 6b. confirm the destructive part ──────────────────────────────────
echo
echo "  ═══════════════════════════════════════════════════════════"
echo "  About to DESTROY and rebuild:  $DISK"
for d in "${!DSTATE[@]}"; do
  case ${DSTATE[$d]} in
    rebuilt) echo "  and DESTROY and rebuild:       ${DMAP[$d]}   (was $d)";;
    kept)    echo "  left alone:                    $d's filesystems, found on this machine";;
    skipped) echo "  skipped:                       $d (not restored; nofail in fstab)";;
  esac
done
echo "  Host being restored:           $HOST"
echo "  Snapshot:                      $SNAP ($DESC)"
echo "  Partitioning:                  replay of the captured sfdisk dump"
[[ -n $DRY ]] && echo "  MODE: DRY RUN — nothing will be written"
echo "  ═══════════════════════════════════════════════════════════"
lsblk "$DISK" 2>/dev/null | sed 's/^/    /'
for d in "${!DSTATE[@]}"; do [[ ${DSTATE[$d]} == rebuilt ]] && lsblk "${DMAP[$d]}" 2>/dev/null | sed 's/^/    /'; done
if [[ $ASSUME != yes && -z $DRY ]]; then
  printf "\n  Type the device name to continue (e.g. %s): " "$DISK"
  read -r ack; [[ $ack == "$DISK" ]] || die "confirmation mismatch, nothing was written"
fi

# ── 7. rebuild the disks ──────────────────────────────────────────────
# replay_table SRCNAME DEVICE: the captured table of SRCNAME onto DEVICE.
replay_table() {
  local sd=$1 dev=$2 m
  log "replaying partition table from $(basename "$sd") onto $dev"
  # a second attempt after a failed one: let go of whatever the first left mounted from this disk
  if [[ -z $DRY ]]; then
    for m in $(lsblk -nrpo MOUNTPOINT "$dev" | grep . | sort -r); do umount -R "$m" 2>/dev/null || umount -l "$m"; done
  fi
  run wipefs -a -q "$dev"
  # The dump names the old disk and its size. Keep each partition's NUMBER (fstab, grub and the plan above count
  # on it: a cloud image's ESP is partition 15) and name it on this disk instead.
  if [[ -n $DRY ]]; then echo "DRY: sfdisk -f -Wnever $dev < $sd"
  else grep -vE '^(device|first-lba|last-lba):' "$sd" | sed -E "s|^/dev/[^ :]*[^0-9 :]([0-9]+) *:|$(partof "$dev" '')\\1 :|" \
         | sfdisk -f -Wnever -wnever "$dev" >/dev/null \
         || die "could not write the captured partition table onto $dev (is it smaller than the original?)"
  fi
  run partprobe "$dev" ; run udevadm settle
}
SD=""
[[ -n $SRCDISK && -r $META/partitions/$SRCDISK.sfdisk ]] && SD="$META/partitions/$SRCDISK.sfdisk"
[[ -n $SD ]] || SD=$(ls "$META"/partitions/*.sfdisk 2>/dev/null | head -1)
[[ -n $SD ]] || die "no .sfdisk capture found under $META/partitions"
if [[ -z $DRY ]]; then umount -R "$MNT" 2>/dev/null; swapoff -a 2>/dev/null; fi
replay_table "$SD" "$DISK"
for d in "${!DSTATE[@]}"; do
  [[ ${DSTATE[$d]} == rebuilt ]] && replay_table "$META/partitions/$d.sfdisk" "${DMAP[$d]}"
done

PRESERVED=no
NOT_RESTORED=()        # mount points whose files stay out of the restore (a kept or skipped disk)
NOFAIL_MP=() NOFAIL_UUID=()
if [[ -s $PLAN ]]; then
  PRESERVED=yes
  log "filesystems, as they were (disk partition type uuid label mountpoint):"
  sed 's/^/    /' "$PLAN"
  grep -q ' /$' "$PLAN" || die "the capture has no / on $SRCDISK"
  umask 022          # the mount points made below are ordinary directories (the key files above wanted 077)
  run mkdir -p "$MNT"
  while read -r src num fs uuid label mp; do
    if [[ $src == "$SRCDISK" ]]; then dev=$(part "$num")
    elif [[ ${DSTATE[$src]} == rebuilt ]]; then dev=$(partof "${DMAP[$src]}" "$num")
    else
      [[ $mp == /* ]] && NOT_RESTORED+=("$mp")
      if [[ ${DSTATE[$src]} == skipped ]]; then
        [[ $mp == /* ]] && NOFAIL_MP+=("$mp"); [[ $uuid != - ]] && NOFAIL_UUID+=("$uuid")
      fi
      continue
    fi
    label=${label//\\x20/ }
    [[ -n $DRY || -b $dev ]] || die "$dev is missing after partitioning"
    args=()
    case $fs in
      ext4|ext3|ext2) [[ $uuid != - ]] && args+=(-U "$uuid"); [[ $label != - ]] && args+=(-L "$label")
                      run mkfs."$fs" -q -F "${args[@]}" "$dev" ;;
      vfat) [[ $uuid != - ]] && args+=(-i "${uuid//-/}"); [[ $label != - ]] && args+=(-n "$label")
            run mkfs.vfat -F 32 "${args[@]}" "$dev" >/dev/null ;;
      swap) [[ $uuid != - ]] && args+=(-U "$uuid"); [[ $label != - ]] && args+=(-L "$label")
            run mkswap -q "${args[@]}" "$dev" ;;
      *) die "the $fs filesystem on $src partition $num ($mp) is not one this engine makes (ext2/3/4, vfat, swap)" ;;
    esac || die "could not make the $fs filesystem on $dev"
    if [[ $mp == /* ]]; then
      run mkdir -p "$MNT$mp"
      run mount "$dev" "$MNT$mp" || die "could not mount $dev at $MNT$mp"
    fi
  done < <(awk '{print ($6=="-" ? 9999 : length($6)), $0}' "$PLAN" | sort -s -n -k1,1 | cut -d" " -f2-)   # parents first
  ESPP=$(awk -v r="$SRCDISK" '$1==r && $6=="/boot/efi"{print $2}' "$PLAN"); [[ -n $ESPP ]] && ESPP=$(part "$ESPP")
  ROOTP=$(part "$(awk -v r="$SRCDISK" '$1==r && $6=="/"{print $2}' "$PLAN")")
  log "root=$ROOTP esp=${ESPP:-none}"
else
# An older capture without lsblk.txt: look at the fresh table instead (root = the first ext4, ESP = the first vfat).
if [[ -n $DRY ]]; then
  log "DRY: would derive root/ESP from the fresh table; simulating gpt-esp-ext4 naming"
  ROOTP="${DISK}p2"; ESPP="${DISK}p1"
else
ROOTP=$(lsblk -npo NAME,PARTLABEL,FSTYPE "$DISK" | awk '$3=="ext4"{print $1; exit}')
ESPP=$(lsblk -npo NAME,FSTYPE "$DISK" | awk '$2=="vfat"{print $1; exit}')
[[ -n $ROOTP && -n $ESPP ]] || die "after partitioning, expected an ext4 and a vfat partition on $DISK; found: $(lsblk -npo NAME,FSTYPE "$DISK" | tr '\n' ' ')"
fi
log "root=$ROOTP esp=$ESPP"

run mkfs.ext4 -q -F "$ROOTP"
run mkfs.vfat -F 32 "$ESPP"
run mkdir -p "$MNT"
run mount "$ROOTP" "$MNT"
run mkdir -p "$MNT/boot/efi"
run mount "$ESPP" "$MNT/boot/efi"
fi

# ── 8. restore the data ───────────────────────────────────────────────
log "restoring snapshot into $MNT (this is the long part)…"
EXC=(); for m in "${NOT_RESTORED[@]}"; do EXC+=(--exclude "$m"); log "not restoring $m (its disk is ${DSTATE[$(awk -v m="$m" '$6==m{print $1}' "$PLAN")]})"; done
run "${RESTIC[@]}" restore "$SNAP_FULL" --target "$MNT" --delete "${EXC[@]}" 2>&1 | tail -5
[[ -n $DRY ]] || {
  # --delete above is scoped to $MNT only, and $MNT is a filesystem we just made.
  # Anything already there would have been destroyed by the mkfs before it.
  :
}

# ── 8b. what the backup leaves out on purpose ────────────────────────
# The exclusion list drops the kernel's and the scratch directories (and what was in them), so a restored tree has
# no /tmp or /var/tmp, and update-initramfs below fails without /var/tmp. Put the skeleton back with its usual modes.
if [[ -z $DRY ]]; then
  log "recreating the directories a backup leaves out (/proc /sys /dev /run /tmp /var/tmp /mnt /media /srv)…"
  install -d -m 0555 "$MNT/proc" "$MNT/sys"
  install -d -m 0755 "$MNT/dev" "$MNT/run"
  install -d -m 1777 "$MNT/tmp" "$MNT/var/tmp"
  for d in mnt media srv var/cache/apt/archives/partial var/lib/apt/lists/partial var/log/journal; do
    [[ -e $MNT/$d ]] || install -d -m 0755 "$MNT/$d"
  done
  [[ -e $MNT/var/run || -L $MNT/var/run ]] || ln -s /run "$MNT/var/run"
  for m in "${NOT_RESTORED[@]}"; do [[ -e $MNT$m ]] || install -d -m 0755 "$MNT$m"; done
fi

# ── 9. fstab: rewrite UUIDs, because we just re-made every filesystem ──
if [[ $PRESERVED == yes && ${#NOFAIL_MP[@]} -eq 0 && ${#NOFAIL_UUID[@]} -eq 0 ]]; then
  log "fstab left as it was: every filesystem has its old UUID and label"
elif [[ $PRESERVED == yes ]]; then
  log "fstab: nofail for the filesystems of the skipped disk(s), so the machine boots without them"
  [[ -n $DRY ]] || python3 - "$MNT/etc/fstab" "${NOFAIL_MP[*]}" "${NOFAIL_UUID[*]}" <<'PY'
import sys
path, mps, uuids = sys.argv[1], sys.argv[2].split(), sys.argv[3].split()
out = []
for l in open(path).read().splitlines():
    f = l.split()
    if len(f) >= 4 and not f[0].startswith("#") and (f[1] in mps or any(u in f[0] for u in uuids)):
        if "nofail" not in f[3].split(","):
            f[3] += ",nofail,x-systemd.device-timeout=10s"
            l = "\t".join(f)
            print("   ", l)
    out.append(l)
open(path, "w").write("\n".join(out) + "\n")
PY
else
log "rewriting fstab with the new UUIDs…"
NEWROOT=$(blkid -s UUID -o value "$ROOTP"); NEWESP=$(blkid -s UUID -o value "$ESPP")
fi
if [[ -z $DRY && $PRESERVED != yes ]]; then
  cp "$MNT/etc/fstab" "$WORK/fstab.orig"
  python3 - "$MNT/etc/fstab" "$NEWROOT" "$NEWESP" <<'PY'
import re,sys
path,root,esp=sys.argv[1],sys.argv[2],sys.argv[3]
lines=open(path).read().splitlines()
out=[]
for l in lines:
    if not l.strip() or l.lstrip().startswith("#"): out.append(l); continue
    f=l.split()
    if len(f)<3: out.append(l); continue
    if f[1]=="/":           f[0]=f"UUID={root}"
    elif f[1]=="/boot/efi": f[0]=f"UUID={esp}"
    elif f[1]=="/boot" and f[2]=="ext4": f[0]=f"UUID={root}"
    out.append("\t".join(f))
open(path,"w").write("\n".join(out)+"\n")
print("  fstab rewritten:")
for l in out:
    if l.strip() and not l.lstrip().startswith("#"): print("   ",l)
PY
fi

# ── 10. bootloader ────────────────────────────────────────────────────
log "reinstalling the bootloader ($FW) from inside the restored system…"
if [[ -z $DRY ]]; then
  for d in dev sys proc run; do run mount --rbind "/$d" "$MNT/$d"; run mount --make-rslave "$MNT/$d"; done
  if [[ $FW == uefi ]]; then
    [[ -n $ESPP ]] || die "this machine boots UEFI, but the snapshot has no /boot/efi filesystem to boot from"
    TARGET=$( [[ $ARCH == aarch64 ]] && echo arm64-efi || echo x86_64-efi )
    [[ -d $MNT/usr/lib/grub/$TARGET ]] || die "grub modules for $TARGET absent from the restored system"
    # --no-nvram: the entry is written below, with the disk and partition as they are on THIS machine
    chroot "$MNT" grub-install --target="$TARGET" --efi-directory=/boot/efi --boot-directory=/boot \
          --bootloader-id=ubuntu --no-nvram || die "grub-install failed"
    # the firmware's fallback path, for a board that forgets its boot entries (or was swapped)
    if ! ls "$MNT"/boot/efi/EFI/[Bb][Oo][Oo][Tt]/[Bb][Oo][Oo][Tt]*.[Ee][Ff][Ii] >/dev/null 2>&1; then
      chroot "$MNT" grub-install --target="$TARGET" --efi-directory=/boot/efi --boot-directory=/boot --removable --no-nvram \
        || log "WARNING: could not write the fallback loader (EFI/BOOT)"
    fi
  else
    [[ -d $MNT/usr/lib/grub/i386-pc ]] || die "this machine boots in BIOS mode, but the restored system has no BIOS grub (grub-pc)"
    chroot "$MNT" grub-install --target=i386-pc --boot-directory=/boot "$DISK" || die "grub-install failed"
  fi
  chroot "$MNT" update-initramfs -u -k all || log "WARNING: initramfs rebuild failed — node may not boot"
  chroot "$MNT" update-grub || log "WARNING: update-grub failed"

  if [[ $FW == uefi ]]; then
  # Write an EFI boot entry. Names differ per distro; try the common ones.
  # the ESP's partition number, from its device name (sda1 -> 1, nvme0n1p2 -> 2): not always the first
  ESPN=${ESPP##*[!0-9]}
  DISKP="$DISK" ESPN="${ESPN:-1}" chroot "$MNT" sh -c '
    for f in EFI/ubuntu/shimaa64.efi EFI/ubuntu/shimx64.efi EFI/ubuntu/grubaa64.efi EFI/ubuntu/grubx64.efi EFI/BOOT/BOOTAA64.EFI EFI/BOOT/BOOTX64.EFI; do
      if [ -f "/boot/efi/$f" ]; then
        efibootmgr -c -d "$DISKP" -p "$ESPN" -L Ubuntu -l "\\$f" >/dev/null && { echo "  efibootmgr entry created for $f"; exit 0; }
      fi
    done
    echo "  WARNING: no boot entry written — the firmware will use the fallback loader (EFI/BOOT), or needs one set by hand"'
  fi
else
  log "DRY: would run grub-install for $FW"
fi

# ── 11. clean shutdown of the mount tree ──────────────────────────────
log "syncing and unmounting…"
run sync
run umount -R "$MNT" 2>/dev/null || run umount -R -l "$MNT" 2>/dev/null
run sync

log "RESTORE COMPLETE for $HOST (snapshot $SNAP, taken $DESC)"
echo "  Remove the restore volume, then reboot."
echo "  If it does not come up, the two things to check first are the EFI boot"
echo "  order and whether update-initramfs actually succeeded above."
[[ $REBOOT == yes ]] && { echo "  rebooting in 10s (Ctrl-C to stop)"; sleep 10; reboot; }
exit 0
