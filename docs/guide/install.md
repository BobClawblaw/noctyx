# Installing Noctyx

This page takes a new site from nothing to a verified head node. The head node (the head, for short) is the one
machine that runs Noctyx's services: the orchestrator, the console, the directory service, the Hugging Face mirror,
the repository endpoint and the timers. A node is a Linux machine the head backs up. Backups are restic snapshots,
and each node sends them to its repository through the repository endpoint (a rest-server).

The head runs on **Linux** (systemd) or **macOS** (launchd). The machine you install on decides which, and the same
commands work on both. You run three commands:

1. `noctyx init` writes the site config by asking questions.
2. `noctyx setup all` sets the head up step by step.
3. `noctyx setup verify` proves it works end to end.

If you only want to look around first, run the [demo](#demo-mode). It needs no configuration and changes nothing.

Related pages: [site config reference](site-config.md) · [accounts](accounts.md) · [console tour](console.md) ·
[upgrading](upgrade.md) · [troubleshooting](troubleshooting.md).

## Platforms

| Role | Linux | macOS |
|---|---|---|
| Head node (console, orchestrator, endpoint, timers) | yes: systemd units | yes: launchd daemons |
| Backed-up node (the agent, restic snapshots) | yes | **no**: a Mac is monitored only |
| Monitored machine (facts, metrics, LLM servers) | yes | yes |

Noctyx backs up **Linux** machines only. A Mac has Time Machine, so Noctyx never installs the agent on one. It
reports a Mac's status instead: vitals, GPU, LLM servers and, for a Mac head, its Time Machine destination and last
backup.

## Requirements

**Head node:**

| Need | Linux | macOS |
|---|---|---|
| Service manager | systemd | launchd (built in) |
| Python ≥ 3.11, standard library only | the distribution's `python3`; on Debian and Ubuntu also `apt install python3-venv` | Homebrew's (`brew install python`); macOS's own `/usr/bin/python3` is too old |
| `openssl`, `htpasswd` | `apt install openssl apache2-utils` | ship with macOS |
| `ssh`, `curl` | `apt install openssh-client curl` | ship with macOS |
| restic, rest-server | `noctyx setup tools` installs them | `noctyx setup tools` installs them |
| Storage for the repositories | a local disk, or a NAS share over NFS or SMB | the same |

You do not install restic (0.19.1) and rest-server (0.14.0) by hand. `noctyx setup tools` downloads the pinned
releases for this machine into `/usr/local/bin`. It refuses any download whose SHA-256 does not match the sum pinned
in [`components.py`](../../src/noctyx/components.py).

**Nodes** (Linux machines that are backed up):

- The head reaches the node over ssh as `server.ssh.user` (or the host's `ssh_user`) with the head's root key, and
  that user has passwordless `sudo -n` there.
- The node is Debian/Ubuntu style: `install-agent` installs restic with `apt-get` if it is missing (after an
  `apt-get update` if the node has never run one) and trusts the CA with `update-ca-certificates`.
- The node has systemd and `curl`. Before every backup the orchestrator measures the path with curl.

## 1. Install the package

Install into its own virtual environment, from a checkout or from a release's wheel. The services run the Python
interpreter that ran the setup.

```bash
git clone https://github.com/BobClawblaw/noctyx.git /opt/noctyx-src
sudo python3 -m venv /opt/noctyx                     # macOS: sudo /opt/homebrew/bin/python3 -m venv /opt/noctyx
sudo /opt/noctyx/bin/pip install /opt/noctyx-src
sudo ln -sf /opt/noctyx/bin/noctyx /usr/local/bin/noctyx
noctyx --version
```

To install a release instead of a checkout, download `noctyx-<version>-py3-none-any.whl` and `SHA256SUMS` from the
[releases page](https://github.com/BobClawblaw/noctyx/releases), check the file with `sha256sum -c`, and give the
wheel to `pip install` in place of `/opt/noctyx-src`.

`noctyx` with no arguments prints the banner and the command list. `noctyx -h` lists every orchestrator command.

macOS's `sudo` runs with a `PATH` that leaves out `/usr/local/bin`. Noctyx adds `/usr/local/bin` (and Homebrew's
`/opt/homebrew/bin` on a Mac) to its own `PATH` when it starts, so every step finds what `setup tools` installed.
Over a non-interactive ssh session, call it by its full path: `sudo /usr/local/bin/noctyx …`.

## 2. Write the site config: `noctyx init`

```bash
sudo noctyx init
```

`init` writes the site config (`NOCTYX_CONFIG`, default `/etc/noctyx/site.json`) from a few questions with
defaults. Press Enter to take the `[default]`. It asks, in this order:

1. **The assistant**, an LLM that helps with the rest of the install. It comes first so it can help with
   everything after it.
   - `init` looks for OpenAI-compatible servers (vLLM, SGLang, llama.cpp, MTPLX, TensorFold, Ollama, LM Studio). It
     looks on the usual ports of this machine, its LAN address and any machines you name.
   - It lists what answers, and tests the one you pick with a short completion.
   - It asks for an API key (hidden) and stores it 0600 in the `llm_keys` directory.
   - From then on, answering **`?`** to any question asks the assistant about it, with this machine's facts.
   - `none` skips the assistant: setup works without one.
2. **This machine**: its short name, its LAN address and the console port.
   - The address is detected. Use the wired address: nodes reach the head on it and its certificate names it.
   - `init` checks that the console port is free.
3. **Storage**: where the repositories and the model mirror live.

   | Choice | You give | Defaults |
   |---|---|---|
   | `local` | a directory (an external disk is fine) | `/Library/Noctyx` (macOS), `/srv/noctyx` (Linux) |
   | `nfs` | NAS address, export path, mount point, a folder on the share, the uid the NAS lets write | mount at `/Volumes/noctyx-nas` (macOS), `/mnt/noctyx-nas` (Linux) |
   | `smb` | NAS address, share (and folder), NAS user, mount point, a folder on the share | the same mount points |

   Repositories go in `<base>/repos` and the mirror in `<base>/hf-mirror`. For NFS, `init` shows the NAS's exports
   (`showmount -e`) and records the uid in `server.repo_owner_uid`. An NFS share checks the writer's uid, so match
   the NAS user that owns the folder.
4. **Machines**: what Noctyx backs up.
   - A **Mac head** is monitored, not backed up. `init` names its Time Machine destination if it has one.
   - A **Linux head** can back itself up. `init` asks, because the head holds the keys and the site config.
   - **Linux nodes**, one per line as `NAME ADDRESS`. Each gets its own repository.
   - If root's ssh key (`server.ssh.key`) is missing, `init` makes one. It prints the line to add to each node's
     `authorized_keys`, for the user the head logs in as. That user needs passwordless sudo there.
   - `init` sets up two profiles. A profile is a named set of paths to back up:
     - `system`: `/`, nightly 01:00–07:00
     - `config`: `/etc` and `/usr/local/etc`, a quick first backup
5. **The console**: sign-in on or off, and the first admin account. `init` asks for the password twice; it must
   have 10+ characters.

At the end `init` prints the next commands and offers to run `noctyx setup all`.

### In a browser: `noctyx init --web`

```bash
sudo noctyx init --web            # --port N for another port than 20992
```

This is the same setup as a web page, with the assistant beside every step.

- `init --web` prints a one-time link (`https://<this machine>:20992/?t=…`). Opening it sets a cookie in that
  browser, and only that browser gets in.
- The page uses the site's certificate once `setup tls` has made one. Before that it uses a self-signed
  certificate made for this run, so the browser warns once.
- **Finish** spends the link and stops the page. The console takes over.

The page works like this:

1. **The assistant** first, in a form. The page looks for LLM servers (as `init` does). You pick one or type a
   URL, and the page tests and saves it. The assistant must support OpenAI tool calls (vLLM, SGLang, llama.cpp,
   TensorFold and Ollama do, with a model that was trained for them).
2. **Then you talk to it.** It looks before it proposes, and these lookups run as soon as it asks:
   - it reads the site config
   - it scans this machine's `/24` for machines with SSH or a node_exporter
   - it probes a machine (SSH login with the head's key, arch, OS, passwordless sudo)
   - it lists a NAS's NFS exports
   - it reads this guide
3. **Every change is a proposal**: setting up the head, the storage, sign-in, adding a machine, running a
   `noctyx setup` step, installing the agent or a node's metrics.
   - A proposal shows its values and the assistant's reason. You can change any value, then approve or reject it.
   - Only an approved proposal runs, and it runs the same code as `noctyx init` and `noctyx setup`.
   - Setup steps and installs run as jobs whose output shows live. When one fails, the assistant reads the output
     and says what to fix.
4. **Passwords never reach the LLM.** The first admin's password and an SMB share's password (Linux heads) go into
   forms in the side panel. You type escrow's passphrase in a terminal: `sudo noctyx setup escrow`.

The side panel shows:

- where the site stands (assistant, head, storage, sign-in, the head's setup steps, the machines)
- the head's public key, with the exact line to authorise it on a node
- a **by hand** form for each change, for when you would rather not ask

A Mac added as a machine is monitored, never backed up. Its metrics are installed over SSH from the head (it needs
Homebrew).

The assistant only reaches what its tools reach: no shell, and nothing outside this list. Every argument (names,
addresses, paths, ports) is checked before it touches anything.

**Re-running `init`** edits the existing config: its values are the defaults. A site that is already set up keeps
the following, unless you change them in the answers:

- its storage (spindles, `repo_root`, the mirror store); a spindle is one storage target
- every repository
- every host entry as it is
- its assistant and its sign-in setting

New nodes are only added. `init --assistant-only` sets up just the LLM link, and works before there is a config.

**Without questions** (scripts, ssh): `init --yes` takes the flags, then the detected values and defaults.

| Flag | |
|---|---|
| `--assistant URL`, `--model ID`, `--scan ADDR …` | the LLM endpoint (`http://host:port/v1`), its model, more machines to look on. A key comes from the `NOCTYX_ASSISTANT_KEY` environment variable, never a flag. |
| `--hostname`, `--address`, `--ui-port` | this machine |
| `--storage local\|nfs\|smb`, `--path DIR` | the storage; `--path` for local |
| `--nas-server`, `--nas-path`, `--nas-user`, `--mount DIR`, `--subdir DIR`, `--owner-uid UID` | a NAS share |
| `--node NAME=ADDRESS` (repeatable), `--ssh-user USER`, `--no-head-backup` | the machines |
| `--no-auth`, `--admin NAME`, `--admin-password-stdin` | the console |
| `--setup` | then run `noctyx setup all` |

```bash
sudo noctyx init --yes --assistant http://192.0.2.21:8000/v1 --storage nfs --nas-server 192.0.2.5 \
  --nas-path /volume1/backups --owner-uid 1026 --node gpu-01=192.0.2.21 --node gpu-02=192.0.2.22 --ssh-user ops \
  --admin alice --admin-password-stdin < password.txt
```

`noctyx paths` prints every file, unit and user name Noctyx will use. The [site config reference](site-config.md)
describes every key, for anything `init` does not ask.

### The config file's mode

`setup owner` makes the config `0640 root:<repo_owner>`, because the directory service runs as the repository
owner and reads it. The config holds no secrets: keys, logins and the CA key live apart, root-only. Do not make it
0600, or the directory service cannot start. Re-running `init` keeps the file's owner and mode.

## 3. Set up the head: `noctyx setup`

```bash
sudo noctyx setup              # where the site is, and the next step
sudo noctyx setup all          # every step in order; stops at the first that fails
sudo noctyx setup <step>       # one step
```

```text
  ✓ assistant http://192.0.2.21:8000/v1 qwen
  ✓ tools     restic 0.19.1, rest-server 0.14.0, openssl, htpasswd
  ✓ owner     the repository owner noctyx
  ✓ mount     storage: nas 192.0.2.5:/volume1/backups at /mnt/noctyx-nas
  ✓ tls       the site CA and the head's certificate
  ✓ repos     repositories (2/2 made)
  ✓ endpoint  the repository endpoint https://192.0.2.10:20998
  ✓ units     the head's services (console, directory, mirror, timers)
  ✓ metrics   Prometheus on 127.0.0.1:9090: the console's live numbers
  · escrow    an escrow bundle of the keys

next: sudo noctyx setup escrow      (or every remaining step: sudo noctyx setup all)
```

- You can re-run every step: it keeps what exists.
- `setup all` skips the steps that are already done. To re-run one on purpose: `sudo noctyx setup <step>`.
- `escrow` asks for a passphrase, so `setup all` skips it outside a terminal. Run it yourself.

### What each step does

Names in angle brackets, such as `<etc>` and `<repo_keys>`, are the site's paths. `noctyx paths` prints them.

| Step | Linux | macOS |
|---|---|---|
| `tools` | Installs restic and rest-server, pinned and checked, into `/usr/local/bin`. Checks `openssl`, `htpasswd`, `ssh`, `curl`. An existing binary is kept (`--force` replaces it). | the same, Darwin builds |
| `owner` | Creates the system user `repo_owner` (`useradd --system`) and the directories it needs, and sets the config's mode. Details below. | the same user made with `dscl`: hidden, no login shell, uid below 500 unless `server.repo_owner_uid` pins it |
| `mount` | Mounts each spindle that names a `share`, then creates `repo_root` and the mirror store. Details below. | NFS with `resvport`; SMB with `mount_smbfs`. Details below. |
| `tls` | Makes a 10-year CA and the head's certificate (825 days), with key identifiers. The CA goes into the system trust store (`update-ca-certificates`). | the same; the CA is **not** put in the System keychain (see [macOS](#macos-specifics)) |
| `repos` | Per repository: its key, its endpoint login, a bcrypt `htpasswd` line, and `restic init` as `repo_owner`. | the same |
| `endpoint` | Runs rest-server on the head as `repo_owner` (`<unit_prefix>-rest-server.service`), `--private-repos --append-only`. With the endpoint on the NAS, `noctyx nas-rest deploy` instead. | the same, as a launchd daemon |
| `units` | Installs the head's services and timers ([below](#the-heads-services)). | the same, as launchd daemons |
| `metrics` | Installs Prometheus, Alertmanager and the head's own exporter ([below](#metrics-noctyx-setup-metrics)). | the same |
| `privacy` | (nothing to do) | Full Disk Access for the daemons that read the repositories ([below](#full-disk-access-noctyx-setup-privacy)) |
| `escrow` | Writes an encrypted bundle of the keys to `<etc>/escrow/`. Details below. | the same |

`setup owner` creates, besides the user:

- `<etc>` (0750, group `repo_owner`)
- `<repo_keys>` and `<repo_creds>` (0700)
- `<state>`, the log and state directories
- the config's mode, 0640

`setup mount` works on each spindle (storage target) that names a `share`:

- **Linux, NFS:** `mount -t nfs`.
- **Linux, SMB:** `mount -t cifs` with a 0600 credentials file. The password is asked once.
- **Linux:** it prints the share's `/etc/fstab` line.
- **macOS, NFS:** mounted with `resvport`.
- **macOS, SMB:** `mount_smbfs`, mounted **as** `repo_owner`, because smbfs files belong to whoever mounted the
  share. `mount_smbfs` asks the password itself.
- It then creates `repo_root` and the mirror store, owned by `repo_owner`, and checks that user can write them.

`setup tls`:

- The certificate names `server.address`, `server.hostname`, `localhost` and `127.0.0.1`, plus anything in
  `server.tls.san` (e.g. `["DNS:head-01.lan"]`).
- Re-running renews a certificate with under 30 days left, or one made before Noctyx added key identifiers.
  Python 3.13 and later verify certificates strictly and refuse a chain without them.
- Re-running **keeps the CA**. `--force` replaces the CA, and then you must re-install every node.

`setup escrow`: **without the keys every backup is unreadable.**

- The bundle holds every key, login, the TLS material, htpasswd and the site config. It is encrypted (AES-256,
  PBKDF2 200 000 rounds) and written to `<etc>/escrow/`.
- The passphrase is asked twice and stored nowhere.
- Keep the bundle off this machine and off the NAS.
- Check it opens somewhere else:
  `openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in noctyx-keys-<date>.tar.gz.enc | tar tz`.
- The checklist flags keys made after the newest bundle.

### When a step fails: the assistant

A step that fails prints the error, then asks the site's assistant what went wrong. The assistant gets the error,
this machine's platform and service manager, and this install guide. The step prints its answer:

```text
  ✗ endpoint: noctyx-rest-server.service: endpoint https://192.0.2.10:20998 DOWN
  ┌ assistant (qwen)
  │ …
  └ (NOCTYX_NO_ASSIST=1 turns this off)
```

`noctyx ask "QUESTION"` asks it anything about the install. Pipe a log in with `… | noctyx ask`.

### The endpoint on the NAS

When `server.rest_host` is set and differs from `server.address`, the endpoint runs on the NAS instead. To set
that up:

1. Set `server.nas_ssh.repo_root` to the NAS's own path to the same directory as `repo_root`
   (e.g. `/volume1/backups/noctyx`).
2. Install the rest-server build for the NAS's CPU at `/usr/local/bin/rest-server` on the head.
3. Deploy it:

```bash
sudo noctyx nas-rest deploy    # a certificate for the NAS from the CA, the binary, run.sh, htpasswd -> ~/<nas_ssh.dir>
sudo noctyx nas-rest status    # start | stop | restart | status
```

`setup endpoint` runs `nas-rest deploy` itself when the endpoint is on the NAS. Every `tick` (the scheduler run)
and every backup checks the endpoint and restarts it over ssh if it is down. So it comes back after a NAS reboot
without a boot task.

### The head's services

`setup units` (or `noctyx install-head --apply`) installs them. `noctyx install-head` alone prints what it would
write: systemd units on Linux, the launchd property lists made from the same units on macOS.

| Service (prefix `noctyx`) | What it runs |
|---|---|
| `console` | the web console on `server.ui_port`, as root |
| `directory` | the directory and discovery service (`directory_port` TCP, `discovery_udp_port` UDP), as `repo_owner` |
| `hf-mirror` | the Hugging Face mirror on `hf_mirror.port`, as `repo_owner` |
| `tick` | `noctyx tick` every 15 minutes: runs the backups that are due |
| `nightly` | 07:30 daily: HF harvest, recipe discovery, `noctyx versions`, a restore rehearsal on the hosts that are due one, what is new in the logs. On Sundays also a prune dry run and a verify. |
| `hygiene` | 06:45 daily: `hygiene --fix auto` (the auto tier, and the site's [`hygiene.auto`](hygiene.md#what-the-daily-run-fixes) items) |
| `retention` | 08:00 on the 1st of each month: `prune --apply`, gated by `restic check` |
| `heal` | `noctyx heal` every 5 minutes, first 5 minutes after boot: repairs what Noctyx manages ([self-repair](self-repair.md)) |

Where they are installed:

- **Linux:** `/etc/systemd/system/<unit_prefix>-<name>.service` (and `.timer`)
- **macOS:** `/Library/LaunchDaemons/<launchd_prefix>.<name>.plist`, e.g. `dev.noctyx.console`

A re-run restarts nothing whose definition did not change. The console's sign-in setting comes from
`server.console_auth`, see [accounts](accounts.md).

To change the console port, set `server.ui_port` (default `20996`) and run `setup units` again. The
`NOCTYX_CONSOLE_PORT` environment variable overrides it for a one-off run.

### Metrics: `noctyx setup metrics`

The console's live numbers (temperatures, power, tokens/s, sparklines) come from a Prometheus on
`127.0.0.1:9090`. `setup metrics` installs one when the head has none:

| Piece | Where |
|---|---|
| Prometheus (pinned, checked) | `/usr/local/bin/prometheus`, config `/etc/prometheus/prometheus.yml` (`paths.prom_config`), data `paths.prom_data` (30 days), as `repo_owner` |
| Alertmanager (pinned, checked) | `/usr/local/bin/alertmanager` on `127.0.0.1:9093`, loopback only, config `paths.am_config`, data `paths.am_data`, as `repo_owner` |
| the head's own node_exporter | `127.0.0.1:20994`, loopback only, as `repo_owner` |
| the textfile collector, every 15 s, as root | GPU, power and LLM-server numbers: `node-textfile.sh` (NVIDIA, Docker) on Linux, `mac-textfile.sh` (powermetrics) on macOS |
| LLM discovery, every 5 min | finds LLM servers and keeps the node-exporter targets file current |

The generated `prometheus.yml` loads Noctyx's alert rules and scrapes:

- the console
- the head's exporter
- every node's exporter (targets in `paths.prom_node_targets`, TLS and basic auth with
  `/etc/prometheus/node-exporter.pass`)
- the LLM servers

Things to know:

- The file starts with `# managed by noctyx setup metrics`. `setup metrics` refuses to overwrite a `prometheus.yml`
  that is not its own unless `--force`.
- A head that **already runs a Prometheus** keeps it: `setup metrics` prints the scrape jobs to add to it instead.
- On Apple silicon, `brew install macmon` adds CPU and GPU temperatures (powermetrics has none).
- Re-runs restart nothing unless something changed. `--force` re-downloads the binaries.

## 4. Verify: `noctyx setup verify`

```bash
sudo noctyx setup verify             # every check, then a backup + restore round trip
sudo noctyx setup verify --no-canary # the checks only
```

| Section | Checks |
|---|---|
| site | the config, that `repo_owner` can read it, the head's host entry, that the assistant answers |
| tools | restic, rest-server, openssl, htpasswd |
| storage | the owner, each spindle mounted (or present), `repo_root` writable by the owner |
| tls | the CA, the certificate (30+ days), its chain, that it names the head's address, its key identifiers |
| repositories | the endpoint is up, it can read the repositories, each repository opens through it with its key and login; on macOS, Full Disk Access for Noctyx's Python |
| services | console, directory, mirror and rest-server running; the timers scheduled; the console, directory and mirror answer |
| metrics | Prometheus answers; every scrape target is up |
| keys | an escrow bundle newer than every key |
| hosts | each node reachable with the agent installed; a Mac head's Time Machine (a destination, a backup in the last two days) |
| round trip | 1 MiB of random data backed up through the endpoint, restored, compared byte for byte, then the snapshot forgotten on the head |

On a new site, run it once now and again after step 5. Until the nodes have their agent, the `hosts` checks fail
with *reachable, no agent*, a node's metrics scrape is down, and `verify` exits 1. The round trip at the end still
proves the head: it runs through the endpoint on the head itself.

`✓` passes, `✗` fails, and `!` is a warning (the assistant, escrow, Time Machine, LLM scrapes). With failures,
`verify` exits 1 and asks the assistant about them.

## 5. Add the nodes

Nodes are Linux machines. On each node:

1. Authorise the head's root key (`server.ssh.key`) for `server.ssh.user` (`init` printed the line).
2. Give that user passwordless sudo.

Then, on the head:

```bash
sudo noctyx install-agent --host gpu-01            # one node
sudo noctyx install-agent                          # every Linux host Noctyx backs up
sudo noctyx install-agent --host gpu-01 --profile config   # the node's own backup unit runs this profile
```

A node you add after the first setup is added from the console (**Machines → ＋ add machine**) or with one command,
`sudo noctyx enrol --name gpu-09 --address 192.0.2.29`, which runs every step below in order and can be run again
after a failure (see [Console](console.md#adding-a-machine)). By hand, it needs two steps before the agent, both on the head:

```bash
sudo noctyx init --yes --node gpu-09=192.0.2.29    # add it to the site config (or re-run `sudo noctyx init`)
sudo noctyx setup repos                            # make its repository and key
```

`install-agent` skips a macOS host: Macs are monitored, never backed up. A host entry with `"local": true` (the
head itself) is installed with the same commands run locally, without ssh to its own address.

For each node, `install-agent`:

1. installs restic if it is missing
2. installs the agent (`agent_bin`, default `/usr/local/bin/noctyx-agent`)
3. installs the CA into `<node_etc>/tls/ca.crt` and the system trust store
4. pipes the repository key, the endpoint password and the repository URL through stdin into root-only files, so
   none of them appear on a command line
5. writes `client.conf`, the exclusions and the paths of every profile in the site config, so a backup of any
   profile works
6. adds a `noctyx-backup.service`
7. proves the repository opens with a `restic snapshots` unlock test
8. runs `policy-apply` for that host: per-host exclusions, Docker volumes and database dumps, as the site's
   `backup_policy` says (both on by default; `noctyx policy-set` changes them)

When it has gone through its hosts, it rewrites the directory service's host list (`noctyx directory`), so the
[recovery stick](restore.md#rebuild-a-node-bare-metal-the-recovery-stick) knows a node from the day it is added.

`--with-client-timer` adds a nightly timer on the node itself. That timer bypasses the head's per-spindle lock.
Leave it off so the head schedules backups.

## 6. First backup

Start small. The `config` profile (`/etc`, `/usr/local/etc`) takes seconds. Before backing up anything bigger,
check its size on the node (`sudo du -sh <path>`): a home directory can hold hundreds of GB of models.

```bash
sudo noctyx hosts                                    # what the config says
sudo noctyx probe --host gpu-01                      # measured Mbit/s on the real path
sudo noctyx backup --host gpu-01 --profile config --dry-run
sudo noctyx backup --host gpu-01 --profile config
sudo noctyx snapshots --host gpu-01
```

- `backup` runs as a detached job: a transient systemd unit on Linux, its own session with a pid file next to its
  log on macOS. The command follows the job's log, so stopping the command does not stop the job.
- Add `--foreground` to run it in-process, or `--no-follow` to start it and return.
- A backup refuses to start if the probe fails or measures below `network.min_throughput_mbit` (default 40).
  `--force-low-net` overrides this.
- After the first backup, `noctyx tick --dry-run` shows what the schedule will run next, and `noctyx setup verify`
  runs every check with the node included.

## 7. Keep it current: `noctyx versions`

```bash
sudo noctyx versions                 # every machine
sudo noctyx versions --host gpu-01   # one machine
sudo noctyx versions --refresh       # ask GitHub for the latest releases now (otherwise cached a day)
```

```text
gpu-01
  ✓ restic         0.19.1         pin 0.19.1    latest 0.19.1    current
  ↑ node_exporter  1.7.0          pin —         latest 1.12.1    1.12.1 released (apt manages it)
  ✓ agent          25d3e6609bb7   pin —         latest —         current

to upgrade (apt takes what the distro carries, which can lag the upstream release):
  gpu-01       node_exporter  sudo apt-get install --only-upgrade prometheus-node-exporter   (on gpu-01)
```

`noctyx versions` covers every critical component on every machine: Noctyx itself, restic, rest-server,
Prometheus, node_exporter and the agent. The agent is compared by hash with the one this Noctyx would install. For
each component it shows:

- the installed version
- Noctyx's pin (the version Noctyx installs)
- the latest upstream release
- where the binary came from
- the command that upgrades it on that machine

Noctyx's pin applies to what Noctyx installed itself in `/usr/local/bin`. A binary that apt or Homebrew manages is
compared with upstream and upgraded by its package manager. A Mac runs nothing Noctyx installs, so it has no rows.

The nightly run refreshes these versions. You see them in three places:

- The console exports `noctyx_component_behind` and `noctyx_component_upgrade_available` per host and component
  (with the upgrade command as a label).
- The alert rules `ComponentBehind`, `ComponentUpgradeAvailable` and `VersionsUnknown` (not checked for three
  days) notify on them.
- Each machine report has a **Components** table.

## macOS specifics

| | |
|---|---|
| Services | launchd daemons `/Library/LaunchDaemons/<launchd_prefix>.<name>.plist` (`dev.noctyx.console`, `dev.noctyx.rest-server`, …), made from the same unit templates as on Linux: the same command, user, environment, restart policy and schedule |
| Logs | `/var/log/noctyx/<label>.log`, e.g. `sudo tail -50 /var/log/noctyx/dev.noctyx.rest-server.log` |
| Control | `sudo launchctl print system/dev.noctyx.console` (state, pid, last exit code); `sudo launchctl kickstart -k system/dev.noctyx.console` restarts it |
| Repository owner | a hidden system user made with `dscl` (no login shell; uid below 500, or `server.repo_owner_uid`) |
| Detached jobs | their own session, the pid in `<job_logs>/<job>.log.pid`, instead of `systemd-run` |
| Backups | none: Time Machine backs the Mac up; `setup verify` and the machine report show its destination and last backup |

### Full Disk Access: `noctyx setup privacy`

macOS's privacy system (TCC) protects network shares, external disks and people's own folders from background
processes. A launchd daemon cannot ask for access. Without it, every read of an NFS or SMB share, or of a disk
under `/Volumes`, fails with "operation not permitted". When the repositories are off the Mac's own data volume,
two binaries need **Full Disk Access**:

| Binary | Why |
|---|---|
| `/usr/local/bin/rest-server` | the endpoint reads and writes the repositories |
| the real Python executable behind `/opt/noctyx`, e.g. `/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/bin/python3.14` | the scheduler, retention, mirror and console, and the restic they run |

Only a person at the Mac can grant it: System Settings › Privacy & Security › Full Disk Access › +, then switch each
on (⌘⇧G in the file picker takes a path). `sudo noctyx setup privacy` helps:

1. It prints the exact paths.
2. It opens that pane on the Mac's screen and shows both binaries in Finder.
3. It waits, then restarts the services.
4. It proves access from the context that matters: an authenticated read through the endpoint, and a throwaway
   launchd job reading the share with Noctyx's Python.

A check from Terminal or ssh would prove nothing about the daemons.

A Homebrew update of Python changes the path in the Cellar, and the grant no longer applies. `setup verify` reports
it ("full disk access") and `setup privacy` shows the new path.

### The CA and the System keychain

`setup tls` does not add the site CA to the System keychain. macOS takes a trust setting there only from someone at
the screen, and unattended it adds the certificate untrusted. Noctyx passes the CA to every client explicitly, so
it does not need the keychain. For browsers and curl on the Mac, run once in Terminal:

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain /etc/noctyx/tls/ca.crt
```

## The directory service

`noctyx-directory` gives recovery media and the orchestrator a read-only, unauthenticated view of the site. It
never serves keys. Its endpoints are:

- `/health`
- `/api/v1/hosts`
- `/api/v1/ca`
- `/api/v1/probe?bytes=N` (the throughput probe every backup runs first)
- `/api/v1/restore-script`
- `/api/v1/snapshots/<host>`

It also answers UDP discovery broadcasts on `discovery_udp_port`. Regenerate the inventory it serves after you
change hosts:

```bash
sudo noctyx directory --regen
curl --cacert /etc/noctyx/tls/ca.crt https://192.0.2.10:20999/health
```

## Ports

| Port | |
|---|---|
| 20996 TCP | the console (`server.ui_port`) |
| 20998 TCP | the repository endpoint (`server.rest_port`) |
| 20999 TCP | the directory service (`server.directory_port`) |
| 20997 UDP | restore discovery (`server.discovery_udp_port`) |
| 20995 TCP | the HF mirror (`hf_mirror.port`) |
| 20994 TCP, loopback | the head's own node_exporter (`setup metrics`) |
| 9090 TCP, loopback | Prometheus (`setup metrics`; `NOCTYX_PROM` points the console elsewhere) |
| 9093 TCP, loopback | Alertmanager (`setup metrics`, or `setup alerting` for Alertmanager alone; Linux and macOS) |
| 20991 TCP, loopback | the trial Prometheus, only while an [upgrade trial](upgrade.md) runs |
| 20993 TCP, loopback | the demo |
| 20992 TCP | the setup page, only while `noctyx init --web` runs |

## Optional: more metrics, alerting, recovery media

Each of these is a script rendered for your site and run as root with `noctyx tool NAME`:

| Tool | Does | Platform |
|---|---|---|
| `install-node-metrics [--host NAME]` | node_exporter with TLS and basic auth on each Linux node, a GPU/Docker textfile collector, and Prometheus file_sd targets; with the Prometheus of `setup metrics` it only reloads it (the job is already there) | Linux nodes, from a Linux or macOS head |
| `install-mac-metrics NAME` | a Mac (host with `os: macos`) on the dashboard: node_exporter and the powermetrics collector | a Mac monitored from another head (a Mac head's own numbers come from `setup metrics`) |
| `install-alerting` | for a head that keeps its own Prometheus from the distribution's packages: installs the `prometheus-alertmanager` package, adds Noctyx's alert rules and the console scrape job to `/etc/prometheus/prometheus.yml`, and writes `/etc/prometheus/alertmanager.yml`. A head set up with `setup metrics` does not need it: use `noctyx setup alerting` and `noctyx alerting-set` there | Linux head (apt) |
| `install-llm-monitoring` | the `llm-discover` timer and a Prometheus `llm` job | Linux head (`setup metrics` does both, on either platform) |
| `build-stick`, `build-stick-single`, `make-restore-usb`, `vm-boot-test`, `rehearse-head` | recovery media and rehearsals | Linux |

## Packaging & least-privilege nodes (0.9.6+)

- **Debian `.deb` node agent package** (pure stdlib; builds on Linux or macOS):
  ```bash
  noctyx build-deb --out noctyx-agent.deb [--scoped-sudo-user ops] [--allow-reboot] [--allow-recipes]
  ```
  The package holds the agent, the database dump hook, the baseline exclusion list, the needrestart guard, the
  backup unit and, with `--scoped-sudo-user`, the sudo rule below. It depends on Ubuntu's `restic` package.
  It holds no key, password or address: `noctyx install-agent --host NAME` from the head still enrols the node
  (and replaces the packaged agent and exclusion list with the ones rendered for your site).
- **Scoped `/etc/sudoers.d/noctyx`** (replaces blanket `NOPASSWD: ALL` for the head's SSH user on Linux nodes):
  ```bash
  noctyx sudoers --host gpu-01 [--allow-reboot] [--allow-recipes] | ssh gpu-01 'sudo install -m 0440 /dev/stdin /etc/sudoers.d/noctyx && sudo visudo -cf /etc/sudoers.d/noctyx'
  ```
  The rule is for everyday running, not for setting a node up. With only this rule on a node:

  | Works | Needs full `sudo` for the head's ssh user while it runs |
  |---|---|
  | `backup`, `snapshots`, `verify`, `rehearse`, `probe`, `hygiene` (the report), `log-digest`, the scheduled `tick`, and the node's line in `setup verify` | `install-agent`, `policy-apply` (and so a `policy-set` change reaching the node) |

  Those are the commands checked on a node set up this way (1.0.0, in a VM). Anything else that changes the node
  (`upgrade`, `hygiene --fix`, checkpoints, recipes beyond `--allow-recipes`) was not checked under the rule:
  expect it to need full sudo. So: enrol the node with full sudo, switch to the scoped rule, and give full sudo
  back for the minutes an `install-agent` or `policy-apply` takes.
- **External phone/chat alerting (Linux & macOS):**
  ```bash
  sudo noctyx alerting-set --json '{"repeat_interval":"6h","channels":{"phone":{"kind":"ntfy","url":"https://ntfy.sh/my-cluster","min_severity":"critical"}}}'
  sudo noctyx setup alerting        # installs pinned Alertmanager + renders alertmanager.yml + starts systemd/launchd
  sudo noctyx alerting-test         # fires a synthetic NoctyxTestAlert to confirm delivery
  ```

## Demo mode

```bash
noctyx demo               # http://127.0.0.1:20993
noctyx demo --port 8080
```

The demo runs the console on bundled sample data (a scrubbed real site). It serves plain HTTP on loopback only,
with sign-in off. It is read-only: every POST is refused. Its state lives in a temporary directory, and it never
reads or writes the real site's config, state, audit log or token.
