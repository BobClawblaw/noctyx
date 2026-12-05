# Site config reference

Everything that varies between sites lives in one JSON file, the site config. It holds the hosts, the NAS,
schedules, retention, backup policy, the HF (Hugging Face) mirror, recipe slots and catalog, the assistant's LLM
endpoint, console defaults and path overrides.

Its path is `NOCTYX_CONFIG` (default `/etc/noctyx/site.json`).
[`examples/site.example.json`](../../examples/site.example.json) is a starting point.

This page lists every block and every key the code reads, with its default. **required** marks a key with no
default: the commands that use it fail without it. A name in angle brackets, such as `<etc>` or `<state>`, stands
for the directory of that name in [paths](#paths).

Related pages: [install](install.md) · [accounts](accounts.md) · [console](console.md) · [upgrade](upgrade.md).

**Who writes the file.** `sudo noctyx init` writes it from questions (see [install](install.md)). Running `init`
again edits the file:

- an existing site's values are the defaults;
- its storage, repositories and host entries are kept;
- new nodes only add.

Editing by hand is optional. A few commands, and the console actions that call them, rewrite *one* top-level block
in place and leave the rest of the file byte for byte:

| Command | Block |
|---|---|
| `init` | the whole file, keeping what exists (see above) |
| `schedule-set` | `schedule` |
| `policy-set` | `backup_policy`, `retention`, `hf_mirror` |
| `assistant-set` | `assistant` |
| `heal-set` | `heal` |
| `checkpoint-set` | `checkpoints` |
| `signals-set` | `signals` |
| `console-set` | `console` |
| `recipe-catalog` | `recipes.catalog` |
| `recipe-adopt` | `recipes.slots.<slot>.adopt` (and its `conflicts`) |
| `hygiene-set` | `hygiene` |

A block that is missing is inserted just before `"schedule": {`, or last in the file when there is none. Every
rewrite:

- first keeps the file as it was in `<state>/config-history`
  ([checkpoints](checkpoints.md#the-site-configs-history));
- is re-parsed before an atomic replace;
- keeps the file's owner and mode;
- is written to the audit log.

**Its mode.** `noctyx setup owner` makes the file `0640 root:<repo_owner>`. The directory service (the head's HTTPS
service for the inventory and the throughput probe) runs as the repository owner, the user that owns the
repository files, and reads the config. The file holds no secrets: keys and logins live in `repo_keys`,
`repo_creds` and `llm_keys`. Do not make it `0600`, because the directory service then fails to start. `init` and
the commands above keep the mode and group a rewrite finds.

## Top level

| Key | Meaning | Default |
|---|---|---|
| `version` | config format version (not read yet) | `1` |
| `server` | the head node, NAS endpoint, ports, ssh, TLS | **required** |
| `spindles` | backup targets (storage devices) by name | `{}` |
| `repositories` | restic repositories | **required** |
| `hosts` | every node | **required** |
| `profiles` | what a backup profile includes | **required** for backups |
| `schedule` | how often each profile runs | none (nothing is scheduled) |
| `retention` | snapshots kept | **required** for `prune` |
| `verification` | `verify` settings | optional |
| `network` | throughput floor and status notes | **required** for `status` and `backup` |
| `backup_policy` | Docker volumes, database dumps, extra excludes | see [backup_policy](#backup_policy) |
| `common_exclusions_extra` | extra lines appended to the baseline exclusion list (e.g. this site's separate mount points) | `[]` |
| `hf_mirror` | Hugging Face mirror | see [hf_mirror](#hf_mirror) |
| `assistant` | the LLM the console asks | off |
| `heal` | what self-repair may do on its own | see [heal](#heal) |
| `hygiene` | which housekeeping items the daily run fixes on its own | see [hygiene](#hygiene) |
| `checkpoints` | checkpoints before changes and apt | see [checkpoints](#checkpoints) |
| `signals` | the thresholds of the early warnings | see [signals](#signals) |
| `recipes` | GPU slots and the recipe catalog | none |
| `console` | display defaults for every browser | `{}` |
| `restic_version` | restic release put on recovery sticks, shown in About | `"0.19.1"` |
| `paths` | overrides of file, unit and user names | `{}` (see [paths](#paths)) |

## server

| Key | Meaning | Default |
|---|---|---|
| `hostname` | the head's name (status, directory, About) | **required** |
| `address` | the head's IP. Nodes reach the directory service and mirror here | **required** |
| `ui_port` | console HTTPS port | `20996` |
| `directory_port` | directory service HTTPS port (inventory, throughput probe) | **required** (example `20999`) |
| `discovery_udp_port` | UDP discovery for recovery media | **required** (example `20997`) |
| `rest_port` | repository endpoint (rest-server) port | **required** (example `20998`) |
| `rest_host` | where the endpoint runs. Set and ≠ `address` means the NAS, which `nas-rest` manages | `address` |
| `repo_root` | the directory on the head that holds the repositories (on the NAS mount) | **required** |
| `nas_name` | the NAS's name: its lock key and its TLS name | the spindle whose `mount` holds `repo_root`, else `"nas"` |
| `nas_ssh.user`, `.host`, `.dir` | ssh login to the NAS, and the directory (under its home) for the endpoint | **required** for `nas-rest` |
| `nas_ssh.repo_root` | the NAS's own path to `repo_root` (what the endpoint serves there) | **required** for `nas-rest deploy` |
| `repo_owner_uid` | uid for `noctyx setup owner` to give the repository owner (match the NAS user over NFS; `init` asks for it with an NFS share) | Linux: the next system uid; macOS: a free uid below 500 (hidden, like other daemons') |
| `ssh.user` | ssh user on the nodes (needs passwordless sudo) | **required** |
| `ssh.key` | root's private key used for every ssh | **required** (example `/root/.ssh/id_ed25519`) |
| `tls.cert`, `tls.key` | server certificate and key (console, directory) | **required** |
| `tls.ca` | CA certificate that nodes trust | **required** |
| `tls.san` | extra names for `noctyx setup tls` to put in the certificate, e.g. `["DNS:head-01.lan"]` | `[]` |
| `console_auth` | `false` leaves the console open (see [accounts](accounts.md)). `init` asks; a re-run keeps the site's value | `true` |
| `hot_root` | a second repository tier, shown in capacity and Storage Tiers | none |

## spindles

`{name: {...}}`. A spindle is one storage target. Its name is the lock that serialises writers, so only one
backup writes to it at a time. An entry whose name starts with `_` (e.g. `"_comment": "..."`) is a comment and is
skipped.

| Key | Meaning | Default |
|---|---|---|
| `mount` | where it is mounted on the head (a local spindle: the directory itself) | **required** |
| `kind` | `local` or `nas`, written by `init` for you to read; the code does not use it | none |
| `share` | the NAS share to mount at `mount`, below. Without it the spindle is a local directory | none |

**`share`** (written by `init` when you choose `nfs` or `smb`):

| Key | Meaning | Default |
|---|---|---|
| `proto` | `nfs` or `smb` | **required** |
| `server` | the NAS's address or name | **required** |
| `path` | NFS: the export (`/volume1/backups`). SMB: the share, optionally `/folder` | **required** |
| `user` | SMB: the NAS account | none |
| `options` | mount options in place of the defaults | NFS: `resvport,hard` on macOS, `hard,_netdev` on Linux |

`sudo noctyx setup mount` does the following:

- It mounts every share that is not mounted, and creates every local spindle's directory.
- Then it makes `repo_root` and the HF store, and checks that the repository owner can write them.

How a share is mounted depends on its protocol and the platform:

- **NFS** (both platforms): `mount -t nfs -o <options> server:path mount`. The NAS checks the writer's uid, so set
  `server.repo_owner_uid` to the uid the NAS lets write.
- **SMB on macOS**: `mount_smbfs`, run as the repository owner. (smbfs files belong to whoever mounted the share,
  and the endpoint runs as that user.) It asks for the share's password on the terminal.
- **SMB on Linux**: `mount -t cifs` with a credentials file `<etc>/smb-<spindle>.cred` (0600; the password is asked
  once). The files are owned by the repository owner.

On Linux the command prints the `/etc/fstab` line that mounts the share at boot. A Mac has no such line. After a
reboot, run `sudo noctyx setup mount` again (`noctyx setup verify` reports a share that is not mounted).

## repositories

A list of `{ "id": "gpu-01" }`. Several hosts can share one repository (cross-host dedup). Each host names its
repository in `hosts[].repo`. The example's `spindle` key is not read. A host's spindle comes from
`hosts[].spindle`.

## hosts

| Key | Meaning | Default |
|---|---|---|
| `name` | host name used everywhere | **required** |
| `address` | IP or DNS name used for ssh and scraping | **required** for backups |
| `arch` | `x86_64` / `aarch64` | **required** |
| `repo` | repository id. Without one the host is monitored only | none |
| `os` | `linux`, or `macos` | `linux` |
| `enabled` | `false` hides the host from everything | `true` |
| `backup` | `false` monitors without backing up | `true` |
| `local` | `true` for the head itself: Noctyx runs its commands here instead of over ssh to its own address (backups, facts, the agent install, version checks) | `false` |
| `spindle` | spindle lock its backups take | `nas_name` |
| `ssh_user` | overrides `server.ssh.user` for this host | `server.ssh.user` |
| `boot`, `root_disk`, `lvm`, `vg`, `lv`, `restore_template` | bare-metal restore facts written to the directory inventory | none |
| `used_gb` | shown by `noctyx hosts` | none |
| `enrolling` | `true` while `noctyx enrol` (the console's **add machine**) is bringing the host in: the scheduler takes no backup of it. The last step removes the key | absent |

**Only Linux hosts are backed up.** A host with `"os": "macos"` is always monitored only, whatever its `repo` or
`backup` say:

- Noctyx shows its facts, live metrics, LLM servers and Time Machine status.
- It never gets a restic backup. A Mac has Time Machine, and the agent is a Linux one.
- `backup`, `install-agent` and `policy-apply` skip it.

A Mac can still be the head: `init` writes its own entry with `"local": true` and `"backup": false`. A Linux head's
entry gets `"local": true` and its own repository (unless you answer no, or pass `--no-head-backup`).

## links

Machines cabled to each other, written by `noctyx link-join` (the console's **join**) from what the machines
report, and read by `noctyx links --check`:

```json
"links": {
  "studio-pair": { "kind": "thunderbolt-rdma", "members": ["mac-1", "mac-2"],
                   "expect": { "ports": 2, "speed_gbit": 80 },
                   "addresses": { "mac-1": ["198.51.100.1", "203.0.113.1"], "mac-2": ["198.51.100.2", "203.0.113.2"] } }
}
```

`expect` is what the link looked like when it was joined; a check that finds fewer active ports, a lower speed,
RDMA off or no answer across a cable reports the link as degraded. `addresses` are each member's addresses on
the link, for whatever serves across it.

## profiles

`{name: {"paths": [...]}}`. `install-agent --profile NAME` writes the profile's `paths` to the node. The default
profile is `system` (`["/"]`). A profile can ship its own exclusion list as `<etc>/exclusions-<profile>.conf`,
which then replaces the common one. The example's `description` and `exclusions` keys are not read.

`init` adds two profiles when they are missing:

- `system`: `/`, scheduled nightly 01:00–07:00.
- `config`: `/etc` and `/usr/local/etc`. Configuration only, a first backup in seconds, unscheduled.

Before you add anything to a quick profile, check its size (`du -sh`): a home directory can hold hundreds of GB of
models.

## schedule

| Key | Meaning | Default |
|---|---|---|
| `tick_minutes` | how often the tick timer fires (rounded up to a divisor of 60; `install-head --apply` after changing it), and the grace period when judging "late" | `15` |
| `retry_after` | wait after a failed attempt | `"1h"` |
| `defaults` | `{profile: {"every": "24h", "window": "01:00-07:00"}}` for every host | `{}` |
| `hosts` | `{host: {profile: {...} or null}}`: a host's overrides. `null` disables that profile there | `{}` |

Durations take `s`, `m`, `h`, `d` and `w`. A window is `HH:MM-HH:MM` (it may wrap midnight) or absent for any
time. `tick` compares it with the head's **local** clock. Edit the block with `schedule-set` (`--every` 15m..90d):

```bash
sudo noctyx schedule-set --profile system --every 1d --window 01:00-07:00   # fleet default
sudo noctyx schedule-set --profile system --host gpu-02 --every 6h          # one host
sudo noctyx schedule-set --profile system --host gpu-02 --reset             # back to the default
sudo noctyx schedule-set --profile system --host gpu-02 --disable
```

## retention

| Key | Meaning | Default |
|---|---|---|
| `daily`, `weekly`, `monthly` | `restic forget --keep-*` per host and tags, each 0..999 (not all 0) | **required** |
| `keep_2nd_last_monthly` | noted but not enforced (restic has no equivalent) | `false` |

`noctyx prune` is a dry run. `prune --apply` (the monthly timer) runs check → forget → prune → check.

## verification

| Key | Meaning | Default |
|---|---|---|
| `read_data_subset` | the share of pack data `noctyx verify` has each host's agent read back (`--subset` overrides) | `"2%"` |
| `restore_rehearsal` | how often each host proves a restore ([`noctyx rehearse`](restore.md#rehearse-a-restore)): `daily`, `weekly`, `monthly`, or `off` | `"monthly"` |

## network

| Key | Meaning | Default |
|---|---|---|
| `min_throughput_mbit` | a backup refuses to start below this measured rate | `40` |
| `expected_client_to_server_mbit` | the speed the path should reach. `status` prints it beside each host's newest reading and names the hosts below half of it | none |
| `degraded`, `degraded_reason`, `measured_ts`, `measured_client_to_server_mbit` | a hand-written note `status` prints with its date. `status` says the note is out of date once every reading of the last week is within 20% of the expected speed | none |


## backup_policy

What each backup covers. A host override in `hosts` replaces the boolean values and adds to the lists. Edit the
block on the console's Configuration page or with `policy-set`, then push it to the nodes with `policy-apply`.

| Key | Meaning | Default |
|---|---|---|
| `docker_volumes` | back up `/var/lib/docker/volumes` (image layers stay excluded) | `true` |
| `db_dumps` | dump discovered databases before each `system` backup | `true` |
| `exclude` | extra restic patterns. `!pattern` re-includes | `[]` |
| `skip_dumps` | discovered database ids not to dump | `[]` |
| `sqlite` | extra SQLite files (absolute paths) to copy safely | `[]` |
| `hosts` | `{host: {any of the above}}` | `{}` |

```bash
sudo noctyx policy-show --host gpu-01      # the files policy-apply would write
sudo noctyx policy-set --json '{"policy": {"db_dumps": true, "exclude": ["/srv/scratch/**"]}}'
sudo noctyx policy-apply                   # [--host NAME] [--no-scan]
```

## hf_mirror

| Key | Meaning | Default |
|---|---|---|
| `store` | model store (put it on the NAS). The server serves `<store>/hub` | `/srv/noctyx/hf-mirror` |
| `port` | mirror HTTP port (`HF_ENDPOINT=http://<head>:<port>`) | `20995` |
| `harvest` | the nightly harvest copies new model files in from the hosts | `true` |
| `scan_roots` | where to look for HF caches on each host. A Mac is scanned from the ssh user's home unless this is set | `["/"]` |
| `exclude_hosts` | hosts not harvested | `[]` |
| `bwlimit_mb` | MB/s per copy, 0 = unlimited (0..10000) | `0` |
| `skip` | extra paths never scanned (the NAS mount is always skipped) | `[]` |

## assistant

The OpenAI-compatible endpoint the console asks to explain hygiene findings, triage alerts and write the
morning brief. It only produces text and never runs anything.

| Key | Meaning | Default |
|---|---|---|
| `enabled` | use the assistant | off when absent (the console reads a missing key as off) |
| `url` | base URL ending in `/v1` | none |
| `model` | served model id. Empty = the endpoint's first | `""` |
| `timeout_seconds` | 5..600 | `60` (`init` writes `120`) |
| `fallback` | when `url` does not answer, ask any LLM server `llm-discover` found | `true` |
| `key_host` | name of a key file in `llm_keys`. Set the key on the console or in `init`, never here | none |
| `ask_prompt` | Ask Noctyx's system prompt, replacing the built-in one ([what it may use](assistant.md#what-ask-is-told)) | `""` (the built-in) |
| `ask_notes` | text added after Ask's system prompt, under "Notes from this site's admins" (at most 4,000 characters) | `""` |

`noctyx init` writes this block first, before anything else. It finds and tests an endpoint. A key you type goes
to `<llm_keys>/assistant` (0600) with `"key_host": "assistant"`. See [the assistant](assistant.md).

```bash
sudo noctyx assistant-set --json '{"enabled": true, "url": "http://192.0.2.21:8000/v1", "timeout_seconds": 60}'
```

## heal

What `noctyx heal` may repair on its own ([self-repair](self-repair.md)). Every key is optional.

| Key | Meaning | Default |
|---|---|---|
| `auto` | repair; `false`: check and report only | `true` |
| `budget_per_hour` | repairs across the fleet in any hour (1..100) | `10` |
| `freeze_after` | failed repairs in a row that stop every repair until `noctyx heal --unfreeze` (1..20) | `3` |
| `disk_pct` | a root filesystem fuller than this gets the disk playbook (50..99) | `92` |
| `playbooks` | `{playbook: "on" \| "shadow" \| "off"}` for `service`, `exporter`, `dropin`, `textfile`, `rules`, `disk`, `units`, `nas`, `backups`, `slots`, `upgrades` | all `on` |
| `restart_units` | failed units it may restart: names or shell patterns (4+ letters), never the units it never restarts | `[]` |
| `restart_slots` | recipe slots it may start again after 15 minutes down | `[]` |
| `upgrades.auto` | automatic upgrades to Noctyx's pin | `false` |
| `upgrades.window` | when, `HH:MM-HH:MM` in the head's local time (may wrap midnight) | `"03:00-05:00"` |
| `upgrades.components` | some of `node_exporter`, `prometheus`, `alertmanager` | all three |
| `upgrades.major` | also a new major version | `false` |
| `upgrades.soak_minutes` | the wait after one machine's upgrade before the next (0..10080) | `60` |

```json
"heal": {
  "restart_units": ["nginx.service"],
  "restart_slots": ["rtx5090"],
  "upgrades": { "auto": true, "window": "03:00-05:00", "components": ["node_exporter"] }
},
```

```bash
sudo noctyx heal-set --json '{"playbooks": {"disk": "shadow"}, "budget_per_hour": 5}'
```

## hygiene

| Key | Meaning | Default |
|---|---|---|
| `auto` | the manual [hygiene](hygiene.md#what-the-daily-run-fixes) items the daily run fixes on its own: any of `journal`, `docker-images`, `apt-autoremove`, `old-kernels`. Set with `noctyx hygiene-set` | `[]` |

## checkpoints

When a machine gets a checkpoint (a restic snapshot) before something changes it ([checkpoints](checkpoints.md)).
Every key is optional.

| Key | Meaning | Default |
|---|---|---|
| `before_changes` | a Noctyx change waits for a checkpoint of its machine | `true` |
| `before_apt` | the apt hook on the nodes takes one before packages change (put on or off by `checkpoint-set`) | `true` |
| `max_age_hours` | a system snapshot this recent is the checkpoint (0..168) | `6` |
| `timeout_minutes` | how long a change waits for a new one (1..240) | `45` |
| `apt_timeout_minutes` | how long apt waits for one (1..120) | `20` |
| `require` | a change whose checkpoint cannot be made does not run | `false` |

```bash
sudo noctyx checkpoint-set --json '{"max_age_hours": 2, "require": true}'
```

## signals

The thresholds of the [early warnings](signals.md). Every key is optional. `noctyx heal` renders them into the
alert rules.

| Key | Default |
|---|---|
| `full_within_days` | `7` |
| `growth_gb_per_hour` | `200` |
| `nfs_slow_ratio` | `0.25` |
| `nfs_op_seconds` | `0.5` |
| `endpoint_seconds` | `2` |
| `ssh_failed_per_15m` | `20` |
| `fabric_retransmits_per_second` | `1` |

```bash
sudo noctyx signals-set --json '{"growth_gb_per_hour": 500}'
```

## recipes

| Key | Meaning | Default |
|---|---|---|
| `root` | checkout directory on a slot's head (`~` = the slot user's home) | `paths.recipe_root` |
| `hf_mirror` | give deployments `HF_ENDPOINT` pointing at the mirror | `true` |
| `answer_check_every` | how often the repair loop asks each slot's model the fixed prompts ([recipes](recipes.md#does-it-still-answer-the-same)): a duration, or `"off"` | `"1h"` |
| `harness_dir` | a recipe-harness checkout whose `stats/` rank discovered recipes by measured speed | `/srv/recipe-harness` |
| `auto_draft` | adapter drafts the nightly run asks the assistant for ([recipes](recipes.md#nightly)); `0`: none | `2` |
| `auto_prepare` | catalog recipes the nightly run prepares ahead (`true` = 1); runs their build steps unattended | `0` |
| `slots` | `{slot: {...}}`, below | `{}` |
| `catalog` | `{name: {...}}`, below | `{}` |

**`slots.<name>`.** A slot is one GPU box, or the head plus worker of a tensor-parallel (TP) pair.

| Key | Meaning | Default |
|---|---|---|
| `head` | host that runs the deployment unit | **required** |
| `worker` | second host of a TP pair | none |
| `port` | port the model serves on | **required** |
| `lock` | GPU lock file on the head | `paths.gpu_lock` |
| `health_timeout_s` | how long a new deployment has to answer `/health` and `/v1/models` | `1800` (the unit's start timeout is this plus 300) |
| `settle_s` | pause between stop and start | `5` |
| `gpu_idle_check` | after stopping, wait until `nvidia-smi` shows no compute process | `false` |
| `conflicts` | other systemd units stopped before a switch | `[]` |
| `adopt` | `{"unit": ..., "name": ..., "models": [...]}`: the service that served before Noctyx, treated as the current deployment; `noctyx recipe-adopt` writes it | none |
| `deploy` | `false` makes the slot watch-only: reported, never switched | `true` |
| `env` | environment for every deployment | `{}` |
| `script_env` | `.env` values for `script` recipes | `{}` |
| `cluster` | `[cluster]` values written into a `spark` recipe's `cluster.toml` (plus `port`) | `{}` |

**`catalog.<name>`** (name: lowercase, digits, `.`, `-`, up to 48 characters):

| Key | Meaning | Default |
|---|---|---|
| `repo` | `https://` or `ssh://` git URL | **required** |
| `kind` | `spec` (`recipe.toml` `[deploy]` spec v0), `spark` (`python3 -m spark up/down`), `systemd` (`setup.sh` + `serve.sh`), `script` (`start.sh` + `stop.sh`) | **required** |
| `ref` | branch, tag or commit | `"main"` |
| `slots` | slots it may run on | **required** |
| `env` | `UPPER_CASE` environment | `{}` |
| `overrides` | extra `cluster.toml` sections (`spark`) | `{}` |
| `prepare` | one-line build and download command (`script`), run before the switch; `false` runs nothing | `scripts/prepare.sh`, if `start.sh` uses it |

```bash
sudo noctyx recipe-catalog --name my-model --json '{"repo": "https://github.com/example/recipe.git", "kind": "systemd", "slots": ["gpu"]}'
noctyx recipe-status
sudo noctyx recipe-deploy --slot gpu --recipe my-model           # prints the plan; --yes does it
```

## backup_targets

Optional secondary 3-2-1 backup targets. Copy to one with `noctyx copy --target NAME`, or from
**Configuration › Secondary backup targets**:

```json
"backup_targets": {
  "offsite-s3": {"kind": "s3", "endpoint": "https://s3.us-west-004.backblazeb2.com", "bucket": "my-cluster-backups", "region": "us-west-004", "prefix": "prod"},
  "offsite-b2": {"kind": "b2", "bucket": "my-b2-bucket"},
  "usb": {"kind": "local", "path": "/mnt/usb/noctyx", "mount": "/mnt/usb"}
}
```

Supported kinds: `local`, `rest`, `s3`, `b2`, `sftp`. Keep credentials in root-only
`<etc>/target-creds/<name>.env` files (or a custom `credentials_file` path), never in `site.json`.

## alerting

Optional channels that route alerts to external services. `noctyx setup alerting` / `noctyx alerting-apply`
renders them into `alertmanager.yml`, on both Linux (systemd) and macOS (launchd). Every alert still goes to the
local console webhook first (`continue: true`).

```json
"alerting": {
  "repeat_interval": "6h",
  "channels": {
    "phone": {"kind": "ntfy", "url": "https://ntfy.sh/my-cluster", "token_file": "/etc/noctyx/alert-keys/ntfy.tok", "min_severity": "critical"},
    "ops": {"kind": "slack", "webhook_url_file": "/etc/noctyx/alert-keys/slack.url", "channel": "#alerts", "min_severity": "warning"}
  }
}
```

Supported channel kinds: `ntfy`, `pushover`, `slack`, `telegram`, `webhook`, `email`. `min_severity` is `all`, `warning`, or `critical`.

## console

```json
"console": {"settings": {"mode": "dark", "theme": "noctyx", "tunit": "C"}}
```

These are the display defaults for every browser that has no settings of its own:

| Key | Values |
|---|---|
| `mode` | `dark`, `light`, `system` |
| `theme` | `noctyx`, `ember`, `mono`, `github`, `catppuccin`, `phosphor`, `p1green`, `p3amber`, `nixie`, `synthwave`, `arctic`, `redops`, `aurora`, `outrun`, `lcd`, `custom` |
| `tunit` | `F` or `C` |
| `custom` | `#rrggbb` for any of `bg`, `panel`, `text`, `muted`, `accent`, `line`, `ok`, `warn`, `bad` |
| `fx` | the [Phosphor effects](console.md#display-settings): `glow` (`off`, `soft`, `normal`, `bright`), `scan` (`off`, `kiosk`, `all`), and `vignette`, `grain`, `beam`, `flicker`, `fringe` (`off` or `on`) |
| `kiosk` | what the [kiosk](console.md#kiosk-kiosk) shows: `alerts` and `backups` (`0` off, `2` a page of its own), `rotation` and `dense` (`true` or `false`), `fit` (`shrink` or `scroll`), `cols` (`0` for auto, up to `8`) |

Set them with `sudo noctyx console-set --json '{"theme": "ember", "mode": "system", "tunit": "C"}'` or the
console's **save as site default** button. Each save replaces the whole `settings` object. See
[the console tour](console.md#display-settings).

## paths

Every file, directory, unit and user name Noctyx touches has a default in
[`src/noctyx/paths.py`](../../src/noctyx/paths.py). The `paths` block overrides any of them. Unknown keys are
ignored. A `NOCTYX_PATH_<NAME>` environment variable overrides both the default and the block
(`NOCTYX_PATH_UNIT_PREFIX=...`).

```bash
noctyx paths     # {"config": ..., every effective path}
```

| Key | Default | Used for |
|---|---|---|
| `etc` | `/etc/noctyx` | users.json, session.key, htpasswd, exclusions |
| `state` | `/etc/noctyx/state` | scheduler, recipe and discovery state |
| `locks` | `/var/lock/noctyx` | spindle and slot locks |
| `job_logs` | `/var/log/noctyx/jobs` | detached jobs' logs |
| `audit` | `/var/lib/noctyx/audit.jsonl` | audit log |
| `console_state` | `/var/lib/noctyx-console` | console caches, per-user settings |
| `tls` | `/etc/noctyx/tls` | `ca.crt`, `ca.key` |
| `repo_keys` | `/etc/noctyx/repo-keys` | `<repo>.key` |
| `repo_creds` | `/etc/noctyx/repo-creds` | `<prefix><repo>.pass` |
| `llm_keys` | `/etc/noctyx/llm-keys` | assistant keys |
| `ui_token` | `/etc/noctyx/ui-token` | console bearer token |
| `nas_rest` | `/etc/noctyx/nas-rest` | the NAS endpoint's TLS material |
| `alert_env` | `/etc/noctyx/alert-channel.env` | optional external alert channel |
| `unit_prefix` | `noctyx` | head units and job units |
| `recipe_unit_prefix` | `noctyx-recipe` | `<prefix>-<slot>.service` |
| `repo_owner` | `noctyx` | user owning repository files |
| `repo_dir_prefix` | `nx-` | `<repo_root>/<prefix><repo>/<repo>`, and the endpoint login |
| `recipe_root` | `~/.local/share/noctyx/recipes` | recipe checkouts |
| `gpu_lock` | `/var/lock/noctyx-gpu.lock` | a slot's default GPU lock |
| `mirror_unit` | `noctyx-hf-mirror` | the mirror's service name |
| `restore_script` | `""` (the packaged one) | what `/api/v1/restore-script` serves |
| `iso_dir`, `vmtest_dir`, `rehearsal_dir` | `/srv/noctyx/isos`, `/srv/noctyx/vmtest`, `/var/tmp/noctyx-rehearsal` | recovery media and rehearsals |
| `stick_label`, `live_label` | `NOCTYX`, `NOCTYXLIVE` | recovery stick partitions |
| `prom_node_targets`, `prom_llm_targets` | `/etc/prometheus/noctyx-targets.json`, `/etc/prometheus/llm-targets.json` | Prometheus file_sd |
| `prom_job_console`, `prom_job_nodes` | `noctyx`, `noctyx-nodes` | Prometheus job names |
| `prom_config` | `/etc/prometheus/prometheus.yml` | the head's Prometheus config (`noctyx setup metrics` writes it) |
| `prom_data` | `/var/lib/noctyx/prometheus` | its data (30 days) |
| `am_config`, `am_data` | `/etc/prometheus/alertmanager.yml`, `/var/lib/noctyx/alertmanager` | Alertmanager config and state (Linux + macOS) |
| `textfile_dir` | `/var/lib/noctyx/textfile` | the head exporter's textfile collector directory |
| `textfile_name`, `textfile_unit` | `noctyx.prom`, `noctyx-node-textfile` | node collector |
| `metric_prefix` | `noctyx` | the start of every metric name Noctyx makes |
| `launchd_prefix` | `dev.noctyx` | launchd labels on a Mac head: `<prefix>.console`, `.rest-server`, `.tick` … in `/Library/LaunchDaemons` |
| `agent_bin`, `dumps_bin` | `/usr/local/bin/noctyx-agent`, `/usr/local/bin/noctyx-dumps` | on every node |
| `node_etc`, `node_lib` | `/etc/noctyx`, `/var/lib/noctyx` | on every node |
| `result_token` | `NOCTYX_RESULT` | the agent's result line |
| `snapshot_tag` | `noctyx` | tag on every snapshot |
| `agent_unit` | `noctyx-backup` | node-local unit |

[Upgrading](upgrade.md#migrating-from-an-earlier-layout) explains how to use this block to adopt an existing
layout.
