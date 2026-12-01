# Upgrading Noctyx

An upgrade has these parts:

1. Replace the package.
2. Re-render the head node's services. The head node (the head, for short) is the machine that runs Noctyx's
   services. They are systemd units on Linux and launchd daemons in `/Library/LaunchDaemons` on a Mac, made from
   the same unit templates.
3. Restart the long-running services.
4. Refresh the node agents if the agent changed. The agent is the program Noctyx installs on each Linux machine it
   backs up (a node).

Rolling back is the same process with the older version.

`noctyx versions` tells you, per machine, which of the components Noctyx depends on are behind, and the command
that upgrades each. This page also covers moving a site from an earlier layout to Noctyx with the `paths` block,
so the directories, agent and unit names stay where they are.

Related pages: [install](install.md) · [site config](site-config.md#paths) · [console](console.md).

## Before you start

```bash
noctyx --version
sudo noctyx self-checkpoint --note "before the upgrade"                 # this Noctyx and its site config, to go back to
sudo cp -a /etc/noctyx/site.json /etc/noctyx/site.json.$(date +%F)    # a hand-made copy too (hand edits are not in its history)
sudo noctyx tick --dry-run                                              # anything due soon?
systemctl list-units 'noctyx-*' --state=running                         # Linux: detached jobs in flight
ls /var/log/noctyx/jobs/*.pid                                           # macOS: a detached job's pid file sits next to its log
```

Long jobs (backups, verifies, prunes, restores, recipe switches) never run inside the console. They are detached
jobs:

- **Linux:** each is its own transient systemd unit (`noctyx-<command>-<target>-<time>-<pid>`).
- **macOS:** each is its own session with a pid file next to its log in `job_logs`.

Restarting the console does not stop them. When the console starts again, it picks up the jobs it was following.
The console's Runs panel shows them on both platforms. Upgrade outside the backup window anyway.

## Upgrade

**1. Get the new code.**

```bash
cd /opt/noctyx-src && git fetch --tags && git checkout <new tag>    # or: git pull
sudo -H /opt/noctyx/bin/pip install /opt/noctyx-src                 # reinstall into the venv
noctyx --version
```

If you installed from a release's wheel instead of a checkout, download the new `noctyx-<version>-py3-none-any.whl`
and `SHA256SUMS` from the [releases page](https://github.com/BobClawblaw/noctyx/releases), check the file with
`sha256sum -c`, and install it over the old one:

```bash
sudo -H /opt/noctyx/bin/pip install --upgrade ./noctyx-<version>-py3-none-any.whl
noctyx --version
```

On a Mac the venv is the one the install made with Homebrew's Python (`/opt/homebrew/bin/python3 -m venv
/opt/noctyx`). The commands are the same.

`pip install` run as root from a checkout leaves a root-owned `build/` and `src/noctyx.egg-info` in it. Remove
them with `sudo rm -rf build src/noctyx.egg-info` before your next `git` command there.

If the services run straight from a checkout (`PYTHONPATH=src`), the `git` step is enough.

**2. Re-render the head node's services.** Compare first, then apply:

```bash
sudo noctyx install-head | less                 # what the new templates render to (plists on a Mac)
sudo noctyx install-head --apply                # the same as: sudo noctyx setup units
```

- **Linux:** writes the units, `daemon-reload`, `enable --now`. Services that are already running keep running the
  old code until step 3.
- **macOS:** a daemon whose plist changed is unloaded, rewritten and loaded again, which restarts it. An unchanged
  one is left alone.

`sudo noctyx setup all` after an upgrade runs only the steps that are not done yet. It reports finished steps and
leaves them alone, so it never restarts every service. Run `setup units` or `setup metrics` by name to re-render
those.

**3. Restart the long-running services.** The timer-driven services (tick, nightly, hygiene, retention) start a
fresh process each run, so they pick up the new code by themselves.

```bash
# Linux
sudo systemctl restart noctyx-console noctyx-directory noctyx-hf-mirror
systemctl status noctyx-console --no-pager
# macOS
for s in console directory hf-mirror; do sudo launchctl kickstart -k system/dev.noctyx.$s; done
sudo launchctl print system/dev.noctyx.console | grep -E 'state|pid'
```

(`noctyx` and `dev.noctyx` are the defaults of `paths.unit_prefix` and `paths.launchd_prefix`.) Open browsers
notice the new console build and reload once on their own.

**4. Refresh the node agents** when the release notes say the agent, the dumps hook or the exclusions changed, or
`noctyx versions` shows an agent as behind:

```bash
sudo noctyx install-agent                       # every Linux host Noctyx backs up; or --host NAME
sudo noctyx policy-apply                        # policy files only
```

**5. Check.**

```bash
sudo noctyx setup verify                        # every check, and a backup+restore round trip (--no-canary skips it)
sudo noctyx versions                            # every component on every machine
```

Then open the console's About page and confirm the version and the console build.

### A Mac head after a Homebrew Python update

Full Disk Access is the macOS permission that lets Noctyx's daemons read a network share or an external disk. It
is granted to the Python binary itself, by its path in Homebrew's Cellar
(`/opt/homebrew/Cellar/python@3.x/<version>/…/bin/python3.x`). A Homebrew update of that Python moves it, and the
grant no longer applies: the scheduler, retention and the mirror lose the NAS share.

- `sudo noctyx setup verify` reports it (*full disk access*).
- `sudo noctyx setup privacy` names the new path to add in System Settings › Privacy & Security › Full Disk
  Access, then proves the grant from launchd.

A new *minor* Python (3.14 → 3.15) removes the interpreter the venv points at. In that case:

1. Make the venv again (`/opt/homebrew/bin/python3 -m venv --clear /opt/noctyx`).
2. Reinstall.
3. Re-grant.

### Certificates made before key identifiers

Python 3.13 and newer verify certificates strictly and refuse a chain without key identifiers. Certificates made
by earlier versions of `noctyx setup tls` lack them. `setup verify` shows it (*strict clients*). `sudo noctyx setup
tls` renews the server certificate under the same CA, so no node needs re-installing.

## Component versions

`noctyx versions` probes every machine (the head locally, the Linux nodes over ssh) for the components Noctyx
depends on. It compares each with Noctyx's pin (the version Noctyx installs) and the latest upstream release:

```bash
sudo noctyx versions                 # every machine
sudo noctyx versions --host gpu-01   # one machine; the others keep their last answer
sudo noctyx versions --refresh       # ask GitHub again now (otherwise once a day)
sudo noctyx versions --json
```

```text
head-01
  ✓ restic         0.19.1         pin 0.19.1    latest 0.19.1    current
  ↑ prometheus     2.45.3         pin —         latest 3.15.1    3.15.1 released (apt manages it)
gpu-01
  ✓ restic         0.19.1         pin 0.19.1    latest 0.19.1    current
  ✗ agent          25d3e6609bb7   pin —         latest —         older than this Noctyx's agent

to upgrade:
  head-01      prometheus     sudo noctyx upgrade --host head-01 --component prometheus
  gpu-01       agent          sudo noctyx install-agent --host gpu-01
```

| Component | Where | Upgraded by |
|---|---|---|
| noctyx | the head | the steps above |
| restic | the head and every Linux node | head: `setup tools --force`; node: `install-agent --host NAME` |
| rest-server | the head (unless the endpoint is on the NAS) | `setup tools --force` |
| prometheus | the head | `noctyx upgrade --host HEAD --component prometheus` (one that came from `setup metrics`: `setup metrics --force`) |
| alertmanager | the head, where it is installed | `noctyx upgrade --host HEAD --component alertmanager` |
| node_exporter | the head and every Linux node | `noctyx upgrade --host NAME --component node_exporter` (a head whose exporter came from `setup metrics`: `setup metrics --force`) |
| agent | every Linux node (compared by hash with the agent this Noctyx renders) | `install-agent --host NAME` |

A component is judged by who installed it:

- One in `/usr/local/bin` was installed by Noctyx and is held to Noctyx's pin (`✗` behind when older).
- One installed by apt (`/usr/bin`) or Homebrew is compared with upstream only, and its upgrade command is that
  package manager's.

The states are:

| State | Meaning |
|---|---|
| `✓` | current |
| `↑` | a newer release is out |
| `✗` | behind or missing |
| `·` | newer than the pin (upgraded by hand) |
| `?` | the machine did not answer |

A Mac head has the head's rows. A Mac that is only monitored runs nothing Noctyx installs, so it has none.

When `setup tools --force` or `setup metrics --force` replaces a binary, it restarts the service that runs it
(`rest-server`, `prometheus`, `node-exporter`), so the new binary is the one running.

**node_exporter from apt.** A Linux distro's archive can lag upstream by years (Ubuntu 24.04 carries 1.7.0), so
`apt-get install --only-upgrade` changes nothing. `noctyx tool install-node-metrics` runs Noctyx's pinned
node_exporter instead, checked against its SHA-256, in `/usr/local/bin/node_exporter`.

- The distro's package stays installed: the same unit, user and `ARGS`.
- A drop-in (`/etc/systemd/system/prometheus-node-exporter.service.d/noctyx.conf`) points the unit at the pinned
  binary.
- The drop-in keeps the two defaults the distro build changes: the systemd collector on, and textfiles read from
  `/var/lib/prometheus/node-exporter`.
- The drop-in turns the cpufreq collector off. In 1.12.1 that collector never returns on a GB10 (DGX Spark), which
  times out every scrape, and Noctyx reads none of its series.
- The drop-in's text is [`metrics/node-exporter.conf`](../../src/noctyx/metrics/node-exporter.conf). `noctyx heal`
  writes it again on any machine where it drifts (see [self-repair](self-repair.md)).
- A machine with the drop-in reads `adopted` in the inventory and is held to the pin.

**Prometheus and Alertmanager from apt.** `noctyx upgrade` takes them over the same way:

- The distro's unit, user, config, data and `ARGS` stay.
- A drop-in (`/etc/systemd/system/prometheus.service.d/noctyx.conf`,
  `…/prometheus-alertmanager.service.d/noctyx.conf`) runs Noctyx's pinned binary from `/usr/local/bin` with the
  paths the distro build had compiled in.
- apt may go on upgrading the package. The drop-in stays.

The first move of a 2.x Prometheus to 3.x runs a **trial** first:

1. **The trial.** The new release runs on `127.0.0.1:20991`, on a copy of the data, for 30 minutes
   (`--shadow-minutes`). It scrapes the same targets with the same rules and sends alerts nowhere. The upgrade
   switches only when all of these hold:
   - every target production scrapes is up there too
   - every rule evaluates
   - the history from before reads the same
   - each job has the same series
2. **The switch.** It stops the old Prometheus, copies its data to `<data>.noctyx-prev`, and starts the new one on
   the same data. 3.x writes data 2.x cannot read, so this copy is the way back. Prometheus is down for the copy
   and its start, about a minute for 2 GB.

Before anything is changed, the upgrade checks three things: the new release accepts the config and rules
(`promtool check config`), it knows every `ARGS` flag, and the disk has room for both copies.

### Every upgrade checks itself and rolls back

`noctyx upgrade` runs each of these as a change with five steps:

1. **Check first.** Nothing is changed when this fails. The checks: the machine answers, the download matches its
   pinned SHA-256, the new release accepts the config, there is room for the copy.
2. **Keep what it replaces.**
   - node_exporter: the binary and drop-in on the machine (`<node_lib>/prev/node_exporter`).
   - Prometheus or Alertmanager: its data beside it (`<data>.noctyx-prev`, with the binaries in
     `<data>.noctyx-prev-bin`).
3. **Change.**
4. **Check the result the way it is used.**
   - **An exporter** is scraped the way Prometheus scrapes it: authenticated, twice, each within 5 s (half
     Prometheus's timeout). It must run the pin. Every collector that answered before must still answer.
     Prometheus's own next scrape of it must be up.
   - **Prometheus** must be ready on the pin. Every target that was up must be up and scraped since the switch.
     Every rule that evaluated must still evaluate. The Alertmanager must still be found. The value an hour back
     must read the same.
   - **Alertmanager** must be ready on the pin, keep its active silences and still be found by Prometheus.
5. **Roll back** when any check fails, an error stops it, or it runs out of time. The console stops an upgrade
   after 90 minutes with SIGTERM, which rolls it back. Then check that what ran before runs again.

After an upgrade:

- Each outcome (`ok`, `refused`, `rolled_back`, `rollback_failed`) goes to the changes ledger
  (`<state>/changes.jsonl`, `GET /api/v1/heal`) and the audit trail.
- Prometheus data written during a failed switch is kept at `<data>.noctyx-failed` for a look.
- The copy kept for the way back stays until the next upgrade replaces it. Delete it by hand to free the space
  sooner.
- Only one change runs at a time on a head.

**Every machine at once.** `--host all` upgrades every machine whose row offers it:

1. One machine goes first and is watched for five minutes (`--soak`).
2. Its checks run again.
3. The rest go one at a time, the head last.

The rollout stops at the first failure, and the machines after it stay as they were:

```bash
sudo noctyx upgrade --host all --component node_exporter
```

In the console, a component alert that more than one machine has carries an **upgrade all N** button that does
this. When an upgrade fails, the console cancels the queued upgrades of the same component, because they would
fail the same way. It says so in each.

### Acting on a component alert

The console's Alerts panel and each machine's Components table carry the buttons. The CLI does the same:

```bash
sudo noctyx upgrade --host gpu-01 --component node_exporter     # Noctyx's own upgrade, then checks gpu-01 again
sudo noctyx versions-skip --host gpu-01 --component node_exporter --release 1.12.1   # stay on what runs
sudo noctyx versions-skip --host all --component prometheus --release 3.15.1         # every host
sudo noctyx versions-skip --host gpu-01 --component node_exporter --undo             # alert on it again
```

- **upgrade** runs the row's Noctyx upgrade (the table above) as a job, checked and rolled back as
  [above](#every-upgrade-checks-itself-and-rolls-back). It then runs `noctyx versions --host` for that machine, so
  the alert clears when the component is current. It needs an admin. Noctyx only ever installs a pinned release,
  so a row it cannot fix says why in place of the button. Those rows are:
  - Noctyx itself (pip)
  - anything Homebrew manages
  - a release of restic or rest-server newer than Noctyx's pin, which arrives with the Noctyx release that moves
    the pin
- **take &lt;release&gt;** appears where Prometheus, Alertmanager or node_exporter has a release newer than
  Noctyx's pin. It moves this site's pin to that release ([below](#a-sites-own-pin)). The row then reads
  `behind` and **upgrade** installs it. It needs an admin.
- **skip** marks that release as skipped (`<state>/version-skips.json`) for that host, or for every host with
  `--host all`. The row reads `skipped`, its alert resolves, and a later release alerts again. It needs an
  operator, like a silence. Unlike a silence it has no end time, and it is tied to the release, not the alert.
- The alert's text names the command that works (`noctyx upgrade …`, or why there is none), not a package
  manager command that would change nothing.

The nightly run refreshes the inventory (`<state>/versions.json`, upstream releases cached in
`<state>/upstream-releases.json`). The console shows it in each machine's Components table and exports it on
`/metrics`. The alert rules `ComponentBehind`, `ComponentUpgradeAvailable` and `VersionsUnknown` notify on it.

**Automatic upgrades.** Self-repair can run these upgrades on its own, inside a nightly window, one machine at a
time. This is **off by default**: turn it on in Configure › Self-repair or with
`noctyx heal-set --json '{"upgrades": {"auto": true}}'`. See
[self-repair](self-repair.md#automatic-upgrades) for the window, the wait between machines, major versions and
what happens after a failure.

**Undoing one later.** Every upgrade waits for a checkpoint of its machine and keeps what it replaced. `noctyx
changes` lists them and `noctyx revert <change>` undoes the newest one in effect
([checkpoints](checkpoints.md#undoing-a-change)).

### What a release changes

For each release a row offers, `noctyx versions` fetches the project's release notes from GitHub once. It then
has the [assistant](assistant.md) (the site's LLM) say in a few lines what could matter to a site that runs the
component the way Noctyx sets it up: removed flags, config or rule syntax, storage format, changed defaults,
security fixes.

- The alert and the Machine Report show it under **what &lt;release&gt; changes**, beside *take* and *skip*, with
  a link to the notes.
- `noctyx versions` prints it under the row.
- It is a model's summary of what the project published. Read the notes themselves before a major upgrade.
- With no assistant the row gets the link and the notes' first lines.
- The notes are kept in `<state>/release-notes.json`.

### A site's own pin

A site can take a newer Prometheus, Alertmanager or node_exporter without waiting for a Noctyx release:

```bash
sudo noctyx versions-pin --component prometheus --version 3.16.0        # prints the release's sums, changes nothing
sudo noctyx versions-pin --component prometheus --version 3.16.0 --yes  # pins it, then checks every machine again
sudo noctyx upgrade --host head --component prometheus                  # installs it, checked and rolled back
sudo noctyx versions-pin                                                # the site's pins
sudo noctyx versions-pin --component prometheus --undo                  # Noctyx's own pin again
```

- Noctyx reads the SHA-256 sums of the release's four platform archives from the release's own `sha256sums.txt`.
  It keeps them with the version in `<state>/version-pins.json`. An upgrade refuses a download that does not match
  them.
- A site pin only moves ahead of Noctyx's own. It stops applying once a Noctyx release pins the same or a newer
  version.
- `--undo` changes the pin, not what is installed. `noctyx revert` undoes an upgrade.
- restic and rest-server keep Noctyx's pin, because they are not installed as a checked change.

**Moving a pin.** The pinned versions and their SHA-256 sums live in
[`src/noctyx/components.py`](../../src/noctyx/components.py). Change a version and its sums (from the release's own
sums file) together, in one commit. Setup refuses a download whose sum does not match. Then run the upgrade command
on each machine.

## Roll back

`noctyx self-rollback` goes back to the Noctyx a self-checkpoint recorded
([checkpoints](checkpoints.md#noctyx-itself)). It restores:

- its git commit (and a `pip install` for an installed Noctyx)
- the head's units, rendered again
- the services, restarted
- with `--config`, its site config

```bash
sudo noctyx self-rollback            # what it would do
sudo noctyx self-rollback --yes
```

To do the same by hand:

```bash
cd /opt/noctyx-src && git checkout <previous tag>
sudo -H /opt/noctyx/bin/pip install /opt/noctyx-src
sudo noctyx install-head --apply
sudo systemctl restart noctyx-console noctyx-directory noctyx-hf-mirror        # macOS: launchctl kickstart -k, as above
sudo noctyx install-agent                       # only if the upgrade refreshed the agents
```

If a newer version added keys to the site config, older versions ignore keys they do not read. Restore the
`site.json` copy you made only if the newer version rewrote a block in a form the older one rejects. State files
(`state`, `console_state`, `audit`) need no conversion.

## Migrating from an earlier layout

A cluster set up by an earlier tool can run Noctyx without moving anything. Every file, directory, unit and user
name Noctyx touches is a key in [`paths`](site-config.md#paths), and the site config's `"paths"` block overrides
any of them. For example, a site whose files lived under `/etc/oldtool`, whose units were called `oldtool-*` and
whose agent was `/usr/local/bin/oldtool-agent`:

```json
"paths": {
  "etc": "/etc/oldtool",
  "state": "/etc/oldtool/state",
  "tls": "/etc/oldtool/tls",
  "repo_keys": "/etc/oldtool/repo-keys",
  "repo_creds": "/etc/oldtool/repo-creds",
  "ui_token": "/etc/oldtool/ui-token",
  "audit": "/var/lib/oldtool/audit.jsonl",
  "unit_prefix": "oldtool",
  "repo_owner": "oldtool",
  "repo_dir_prefix": "ot-",
  "agent_bin": "/usr/local/bin/oldtool-agent",
  "node_etc": "/etc/oldtool",
  "node_lib": "/var/lib/oldtool",
  "result_token": "OLDTOOL_RESULT",
  "snapshot_tag": "oldtool"
}
```

Steps:

1. **Write the block, then check what is in effect.** Every key you leave out keeps the Noctyx default.

   ```bash
   noctyx paths
   ```

2. **Keep copies of the existing units.** `install-head --apply` writes `/etc/systemd/system/<unit_prefix>-*`.
   With the old prefix, it overwrites the old units of the same name.

   ```bash
   sudo mkdir -p /root/units-before-noctyx && sudo cp -a /etc/systemd/system/oldtool-* /root/units-before-noctyx/
   ```

3. **Stop the old tool's timers and services** so that two schedulers never run at once. Then install Noctyx's
   units:

   ```bash
   sudo noctyx install-head                 # read it first
   sudo noctyx install-head --apply
   ```

4. **Check the existing repositories.** Noctyx expects `<repo_root>/<repo_dir_prefix><repo>/<repo>`, keys at
   `<repo_keys>/<repo>.key` and endpoint passwords at `<repo_creds>/<repo_dir_prefix><repo>.pass`. Then confirm
   it can read them:

   ```bash
   sudo noctyx snapshots --limit 5          # through each node's agent
   sudo noctyx tick --dry-run               # read on the head, straight from the repositories
   ```

   The scheduler counts a snapshot towards a profile only if the snapshot carries a `profile-<name>` tag. Hosts
   whose old snapshots lack that tag show as "never" until their first Noctyx backup.

5. **Nodes.** The orchestrator reads the agent's result line by `result_token` (and Noctyx's own, `NOCTYX_RESULT`).
   With the old agent's token in the block, nodes keep their existing agent until you run `install-agent`. That
   command installs the Noctyx agent at `agent_bin`.

6. **Move to Noctyx's own names later.** Do it key by key, or all at once in a window with no backups due. This
   order keeps every step reversible:

   1. Pause the timers, stop the console, directory, mirror and endpoints, and keep a copy of everything named.
   2. Head: move the directories the block names to the defaults, write the site config without the block (or
      with only what differs), rename the repository owner with `usermod -l` and `groupmod -n` (the uid stays,
      so files on the NAS keep their owner), and rename `<repo_creds>/*.pass` and the users in `<etc>/htpasswd`
      to the new `repo_dir_prefix`.
   3. Repositories: rename `repo_root` and each `<repo_dir_prefix><repo>` directory, `noctyx nas-rest deploy` for
      an endpoint on the NAS, and retag the old snapshots (`restic tag --tag OLD --remove OLD --add noctyx`, on
      the repository path as its owner: the endpoint is append-only), so retention keeps one group per host.
   4. `install-head --apply`; remove the old units. Rename Prometheus's job names, rule file, targets file and
      CA file, then reload it; the metric prefix starts new series.
   5. Each node: copy `node_etc` and `node_lib` to the defaults, `install-agent` and
      `noctyx tool install-node-metrics`, then remove the old agent, units and collector file.
   6. Back up every host once, then delete the old copies and resume the timers.

To test without touching the site config, a `NOCTYX_PATH_<NAME>` environment variable overrides a single key
(for example `NOCTYX_PATH_UNIT_PREFIX=oldtool noctyx paths`).
