# The console

The console is a single web app for watching and running the cluster. It runs on the head node, the machine that
runs Noctyx and manages the others, at `https://<head>:20996` (the port is set by `server.ui_port`). It shows fleet
metrics, LLM throughput, backups, hygiene, recipes, configuration and a wall display. Each panel polls its own
endpoint and repaints itself, so the page never does a full refresh.

This page tours the views, the display settings, keyboard keys and URLs, and the Prometheus endpoint. You can try
everything on sample data with `noctyx demo` ([install](install.md#demo-mode)).

Related pages: [accounts](accounts.md) · [site config](site-config.md) · [install](install.md).

## Navigation

![The header menus](../screenshots/menu.png)

The header has four menus:

- **Monitor**: Dashboard, Machines, Cluster, Self-repair
- **Deploy**: Recipes
- **Configure**: Backups, Retention, Model mirror, Assistant LLM, Self-repair, Checkpoints
- **Kiosk**

The header also shows the page name, the head and node count, the clock, status pills (*backups N/N on schedule*,
alerts) and your sign-in state. Three more controls sit there:

- **Ask** opens a drawer where the assistant answers questions about the site from its own data. It can offer an
  action as a button for you to click (see [Assistant](assistant.md#ask-noctyx)).
- The gear opens the display settings.
- The logo opens About.

A panel whose content is wider than the panel scrolls sideways, with a scrollbar that is always visible. Prose
in a table (an alert's summary and triage) wraps, so the columns after it (*act in*, *silence*) stay in view.

| Key | Goes to |
|---|---|
| `1` | Dashboard `/` |
| `2` | Cluster `/cluster` |
| `3` | Recipes `/recipes` |
| `4` | Configuration `/config` |
| `5` | Kiosk `/kiosk` |
| `6` | Machines `/machines` |
| `Esc` | closes menus and the settings drawer (and the Ask drawer while you type in it) |

Number keys do nothing while you type in a field or hold Ctrl, Alt or Cmd.

## Dashboard (`/`)

![Dashboard](../screenshots/dashboard.png)

The panels sit on a 12-column grid. Drag a panel to reorder it, resize it to change its width or height, and
collapse it with ▾. The layout is saved in the browser. **Reset panel layout** is in the settings drawer.

| Panel | Shows |
|---|---|
| Cluster | fleet tokens/s, running requests, GPU power, tokens generated in 24 h, network, health. One row per node, with a pill for each model it serves ([model pills](#cluster-cluster)) |
| Fleet | a card per node: CPU, GPU, temperature and power, network, memory, disk, VRAM where the GPU has its own, the model it serves (a pill on its own line), uptime, its next scheduled backup |
| Machine Report | the selected node, with tabs **overview, llm, network, storage, gpu, health** (with its ssh logins, RoCE ports and NFS mounts: [early warnings](signals.md)), **backups**, and *backup now* / *verify now* (backed-up hosts only) |
| Storage Tiers | NAS free and used space, size per repository, growth forecast |
| Alerts | firing alerts with LLM triage (when an assistant is configured), and the actions on them listed below the table |
| Morning Brief | the assistant's summary of the fleet |
| Hygiene | housekeeping findings per host, the space each fix frees, fixes you can run |
| Snapshot Browser | browse and search (`*.conf`) any snapshot; operators can download files and directories. Restore to staging or the host |
| Schedule | what is due, late or stale, and when each profile runs next |
| Runs | recent backup, verify and prune runs and their results |
| Jobs / Audit | recent lines of the audit log |
| Network | last measured throughput per host (*probe all*) |
| Console | buttons for status, probe, capacity, snapshots, schedule dry run, hygiene report, backups and more. In token mode, also the token field |

**What you can do in the Alerts panel:**

- Silence any alert for a while.
- On a component alert: *upgrade* the component (or *upgrade all N*, one machine first), *take* a release newer
  than Noctyx's pin, or *skip* that release ([upgrade](upgrade.md#acting-on-a-component-alert)).
- On `NoctyxNeedsAttention`: *repair now*.
- Under an alert that self-repair has a playbook for, read what it did about it ([self-repair](self-repair.md)).

Click a node in Fleet to open its report:

![Machine Report](../screenshots/node.png)

You can link straight to a node, panel and tab with the hash form `/#host=gpu-01&tab=gpu` or `/#panel=schedule`.
A bare `/#gpu-01` selects a host.

**What the report's overview shows:**

- **Vitals, filesystems, block devices:** the host's facts, read over ssh and cached up to 10 minutes. For the
  head, with `"local": true`, they are read on the head itself. They need no Prometheus.
- **Live numbers** (the gauges, sparklines and the llm, network, storage, gpu and health tabs) come from Prometheus
  on `127.0.0.1:9090`. A head without one shows the facts only; `sudo noctyx setup metrics` installs it (see
  [install](install.md)).
- **Components:** every critical component Noctyx tracks on that machine (Noctyx itself, restic, rest-server,
  Prometheus, node_exporter, the agent). For each one it shows the installed version, Noctyx's pin, the latest
  upstream release and its state. The buttons that act on a component
  (see [upgrade](upgrade.md#acting-on-a-component-alert)):
  - *upgrade*, where Noctyx installs it;
  - *take* a release newer than the pin (Prometheus, Alertmanager, node_exporter);
  - *skip* a newer release, and *unskip*;
  - *what X changes*: the release notes in a few lines.

  The table is `noctyx versions`' last run (nightly, or by hand); the line under it says when. See
  [upgrade](upgrade.md#component-versions).
- **A monitored host** (a Mac, or a host with `"backup": false` or no repository) has no *backup now* / *verify now*
  buttons. In place of the snapshots card and the *Noctyx agent* line it shows its own backups. For a Mac these
  are:
  - a **Time Machine** card: the last finished backup, the destination, and *backing up now* while one runs. It
    turns amber when the last backup is more than two days old;
  - a Backups line saying Time Machine backs it up.

  Noctyx never backs a Mac up.

## Machines (`/machines`)

Every machine on one page. A strip on top counts the machines up, the ones that need a look, backups on schedule,
active alerts, tokens per second and the day's self-repairs. Below it is one card per machine, the ones that need a
look first. Each card shows:

- **why it needs a look**, in words, or "all good":
  - red: a backup stale or never made, a machine not answering, a hung or failing NFS mount, a critical alert, a
    problem self-repair left to a person;
  - amber: a late or failed backup, a disk over 85 % or filling within two weeks, a reboot required, components
    behind, failed units, hygiene warnings, a new ssh source address, fabric link errors, a warning alert;
- its **role** (head node, a recipe slot, a pair's head or worker) and system (OS, architecture, uptime,
  containers, updates);
- **vitals** (CPU, load, memory, temperatures) and its **GPU**;
- what it **serves** (model, tokens per second, requests running and waiting, KV cache), or which pair it is the
  worker of;
- **storage**: the root disk, its growth over the last week and when it would be full, and the other disks;
- **backups** per profile, with when the last one ran;
- the **RoCE fabric** (ports up, speed, traffic, errors, retransmits), its **NFS mounts** (the probe's speeds),
  and **ssh** in the last 24 hours ([early warnings](signals.md));
- what **self-repair** left open and the machine's **alerts**.

Click a machine's name, or **open →**, for its own page. The page refreshes every 20 seconds (`GET /api/v1/machines`).

### Adding a machine

**＋ add machine** (an admin's action) asks for the machine's address or name on the network and the login to
use there (the site's ssh user when left empty). **look at it** logs in with the head's key and changes nothing:
it shows the system, the hardware, and whether Noctyx will back the machine up (Linux) or only monitor it (a Mac).
What is missing is named with its fix: passwordless sudo for the login, Homebrew on a Mac. The login is expected
to have passwordless sudo. A machine that does not let the head's own key in yet is still reached when it lets in
a key of the login user or of the site's ssh user from their home on the head (`~/.ssh/id_ed25519` and the like):
the page says so, and adding the machine uses that key once to put the head's key into the login's
`authorized_keys`. When no key is let in, the page shows the head's key line to authorise by hand. When nothing is missing, give it a name and **add to the fleet**.

The machine is written to the site config marked `"enrolling": true` and brought in step by step; this is
`noctyx enrol`, and each step is the command you would run by hand:

| | Linux | Mac |
|---|---|---|
| the head logs in and has sudo | ✓ | ✓ |
| repository, key and endpoint login (`setup repos`; `nas-rest deploy` when the endpoint is on the NAS) | ✓ | |
| backup agent (`install-agent`) | ✓ | |
| exporter, certificate and Prometheus target (`tool install-node-metrics` / `install-mac-metrics`) | ✓ | ✓ |
| the network path to the head, measured (`probe`) | ✓ | |
| what is installed, against the pins (`versions`) | ✓ | ✓ |
| links to other machines | ✓ | ✓ |
| the mark comes off: it is in the fleet | ✓ | ✓ |

A card for the machine shows each step and its result while it runs. The scheduler takes no backup of a machine
that is still being added. A run that stops at a failed step keeps what was done: fix the cause and press **run
again** (`sudo noctyx enrol --host NAME`). **remove** takes the machine out of the site config
(`noctyx host-remove`); its repository and what was installed on it stay. The site config as it was before each
of these is in `noctyx config-history`.

### Links between machines

Machines are added one at a time. Two that are cabled to each other are noticed afterwards: every Mac is asked
for its Thunderbolt ports that carry RDMA, their addresses and the hardware address at the other end, and two
machines whose answers point at each other are a link. It is looked for when a machine is added and with **find
links** (`noctyx links`), and shown as a card: the two machines, the ports on each side and their speed.

**join** records the link under a name in the site config (`links`), with what it looks like now as what to
expect: the number of ports, the speed, and each machine's addresses on the link. A joined link is checked with
every tick (`noctyx links --check`): RDMA enabled on both, every port active, the speed not lower, and an answer
across each cable. Its card says what is wrong, and the alert `MachineLinkDegraded` fires after ten minutes of
it. **forget** stops the checks.

**make it a slot** (`noctyx link-slot --link L --slot S --port P`) makes the two machines of a joined link one
[model slot](recipes.md#slots): the first is the head, the other the worker, on the port the head serves on. On
Macs the slot is [watch-only](recipes.md#watch-only-slots): Noctyx shows what the pair serves, records it with
`recipe-adopt` and says when it changes, and never starts or stops it. A link a slot is made from cannot be
forgotten, and neither machine can be removed, until the slot is taken out.

## Machine (`/machine?host=…`)

One machine, everything at once, with what you can do about it. To walk the fleet, use **‹ ›**, the arrow keys
**← →** or the dropdown, which lists each machine with its status.

- **The header** shows the status, role and addresses. Each reason the machine needs a look follows as a chip that
  scrolls to the details, with the fix where there is one (a backup now, a reboot, repair now).
- **The actions** sit below the header: **backup now**, **verify now**, **checkpoint now**, **repair now**,
  **reboot…** (when it may), **ask about it** (Ask Noctyx, with the question filled in), and links to the
  self-repair log and its snapshots. A started job shows its progress next to them.
- **The sections:**
  - vitals (the last hour);
  - LLM;
  - GPU;
  - storage (filesystems, NVMe health, disk I/O, and when the root disk would be full);
  - network;
  - health, with the fabric, NFS mounts and ssh;
  - backups (schedule, recent snapshots, agent jobs);
  - components (**upgrade**, **take**, **skip**);
  - hygiene (each fix);
  - alerts (**silence** 1 h or 24 h);
  - self-repair (**repair now**);
  - the changes Noctyx made (**undo**);
  - the system (OS, CPU, memory, addresses, disks and serials).

It refreshes every 15 seconds (`GET /api/v1/machine/<host>`). The Machine Report on the dashboard links to it.

## Cluster (`/cluster`)

![Cluster](../screenshots/cluster.png)

Systems only, one dense row per node: gauges, LLM queue and throughput, and the last hour's charts for
CPU/GPU, tokens/s and network. The footer has the fleet totals.

**Model pills.** The model a machine serves is shown as a pill, a small rounded label, beside the machine's name.
You find it in four places: under the name in this page's rows, in the dashboard's Cluster panel, on its own line
in the Fleet cards, and in each kiosk tile's header.

| Pill | Means |
|---|---|
| solid | the machine serves that model |
| dashed | the machine is a tensor-parallel worker: it runs part of a model that another node serves |
| red | the endpoint is not answering |

A machine that serves two models shows two pills. A model that was replaced leaves these views once it is no
longer scraped.

## Recipes (`/recipes`)

![Recipes](../screenshots/recipes.png)

A GPU slot is one GPU machine, or the head and worker of a tensor-parallel pair. A card per slot shows what it
serves, whether it answers, drift between what Noctyx started and what is running, and the deployment history.
From the card you can:

- **deploy**: build and download while the current model keeps serving, then switch
- **prepare**: build only
- **stop**, **start**, **roll back**

Each card also shows:

- who is on the slot's GPU: the processes using it, the lock's holder and anyone waiting for it;
- the slot's answer check: whether its model still answers the fixed prompts as recorded, and when that was last
  asked ([recipes](recipes.md#does-it-still-answer-the-same));
- when the slot serves a model other than the recorded one, the command that records the swap (`recipe-adopt`,
  CLI only);
- on a watch-only slot (one that Noctyx reports but never switches), that it is watch-only.

Below the cards, **Discover on GitHub** searches for public recipes that fit this cluster's hardware. Sort them by
`fastest`, `newest` or `stars`, narrow them to one kind of **hardware** (RTX 5090, DGX Spark, …), and **add** one
to the **Catalog**. For a recipe that ships no layout Noctyx knows, **draft adapter** asks the assistant how to
build, start and stop it; the draft appears under **Adapter drafts**, where an admin approves it into the
catalog. See [Adapters](recipes.md#adapters).

The CLI equivalents are `recipe-deploy`, `recipe-stop`, `recipe-start`, `recipe-rollback`, `recipe-status`,
`recipe-catalog` and `recipe-discover`.

## Self-repair (`/heal`)

What `noctyx heal` found, decided and ran, and the ways back:

- whether repairs are on and whether they are frozen, with **unfreeze** and **repair now**;
- the repairs this hour against the budget;
- the open problems with their state and why. Under each one that is a person's turn, the assistant's
  diagnosis gives a likely cause and a next step ([self-repair](self-repair.md#diagnosis));
- the last day's repairs;
- each playbook's mode;
- the log, newest first. Filter it by machine, playbook or text. Open a run for its steps, and a command for its
  exit code and output;
- **Changes:** every change Noctyx made to a machine, its state (in effect, undone, rolled back), the checkpoint it
  waited for, and **undo** on the newest one in effect (admin);
- **Checkpoints:** each machine's checkpoint snapshots and the changes each was taken before, with
  **checkpoint now**. They load on request, because the page asks every machine's repository;
- **Noctyx itself:** the self-checkpoints, and the `self-rollback` command (not a button: it restarts the console).

See [self-repair](self-repair.md#the-log) and [checkpoints](checkpoints.md).

## Configuration (`/config`)

![Configuration](../screenshots/config.png)

A sticky bar offers **save & apply**, **re-apply**, **dump databases now** and **discard / reload**. Each section
has an anchor that the Configure menu links to:

| Anchor | Section |
|---|---|
| `/config#sec-backups` | All hosts (Docker volumes, database dumps, extra excludes, extra SQLite files) and the per-host table |
| `/config#sec-retention` | daily, weekly and monthly snapshots kept |
| `/config#sec-mirror` | HF mirror status, `HF_ENDPOINT`, atomic write-through toggle (`hf_mirror.write_through`), nightly harvest, hosts to harvest, bandwidth limit, **harvest now** |
| `/config#sec-targets` | secondary 3-2-1 backup targets (S3, Backblaze B2, REST, SFTP, USB) from `backup_targets` in the site config: whether each is ready, **dry run** and **copy now** (`copy --target`) |
| `/config#sec-alerting` | external alert routing (ntfy, Pushover, Slack, Telegram, Email, generic webhook), **save & apply** (`alerting-set` + `setup alerting`) and **send test alert** (`alerting-test`) |
| `/config#sec-assistant` | assistant endpoint, model, timeout, fallback, API key, **test**, **save assistant** |
| `/config#sec-checkpoints` | checkpoints before changes and apt, how recent a snapshot counts, the waits, required or not, **save checkpoints**; the site config's history with what restoring each copy changes, and **restore** |
| `/config#sec-heal` | self-repair: on or report only, repairs per hour, freeze, disk limit, each playbook's mode, units and model servers it may restart, automatic upgrades (off by default), **save self-repair** |

Saving runs the same validated CLI commands (`policy-set`, `alerting-set`, `assistant-set`, `heal-set`,
`checkpoint-set`, `config-restore`). See [the site config](site-config.md#backup_policy). Saving needs the `admin`
role in accounts mode.

## Kiosk (`/kiosk`)

![Kiosk](../screenshots/kiosk.png)

A wall display with no menus and large type: fleet totals in the header and a tile per node.

- It shows one display and stays on it. A site setting can never make it alternate views: the **Rotation**
  setting (`kiosk.rotation`) does not start the alternation, only `?rotation=1` in a browser's URL does (below).
- Every source refreshes together every 10 seconds.
- The wall never dims, flashes or reflows for a slow or failed fetch. It holds its last good frame.

What the kiosk shows is a site setting. Set it in settings › **Kiosk** and save it with *save as site default*, or
use `noctyx console-set`.

**The nodes page.** It never shows alerts. Each node tile shows:

- in its header, the node's name and a pill for each model it serves ([model pills](#cluster-cluster));
- every model it serves, with its own tok/s;
- VRAM, as used / total and as a bar beside the GPU, CPU, memory and temperature bars, on a machine whose GPU has
  its own memory. A unified-memory GPU (a DGX Spark, a Mac) has no VRAM of its own: its GPU memory is the
  machine's memory, which the tile already shows. The Cluster rows, the dashboard's cluster table and the Fleet
  tiles show VRAM for the same machines;
- its 30-minute GPU and CPU traces;
- the space left on each of its own disks, one row per device, `/` first. On a Mac `/` is the data volume. Network
  shares, boot and system volumes, Time Machine snapshots and anything under 5 GB are left out.

**The alerts and backups pages.** **Alerts** and **Backups** are each *Off* (0) or *Page* (2): *Page* adds a page to
the kiosk. (A saved `1` from an older version counts as *Off*.)

| Page | Shows | Exists when |
|---|---|---|
| alerts | alert summaries with their LLM triage | **Alerts** is *Page* |
| backups | per-host backup last run / next due / window | **Backups** is *Page* |

The pages are numbered in that order after the nodes (page 0). With both on, alerts is `?page=1` and
backups is `?page=2`. With only one of them, that one is `?page=1`.

**Fit** chooses the layout:

- `shrink` (the default) sizes everything to exactly one screen, down to scaling the whole view on very small
  displays.
- `scroll` keeps the type full-size, and the node grid scrolls inside its own area.

**Dense header** (`dense`, off by default) adds a fifth number to the header line, the LLM servers that answer
out of those known. Off keeps four numbers in bigger type.

**Grid columns** (`cols`) forces the node grid to that many columns. *Auto* (0, the default) picks the most
columns whose tiles still fit the screen.

**Machines** (`order`, `hide`) sets which machines have a tile and in which order. The list in settings moves a
machine earlier or later with ↑ and ↓ and switches it between *shown* and *hidden*:

- `order` is a list of machine names: they come first on the wall, in that order, and every other machine follows
  in the site's own order. A machine added later therefore appears at the end without anyone editing the list.
- `hide` is a list of machine names left off the wall. The header's fleet totals still count them.
- With more machines than one screen holds, put the ones to see at a glance first and set **Fit** to `scroll`: the
  grid then scrolls through the rest. With `shrink`, every shown machine is on the one screen, smaller.
- A name the site no longer has is ignored.

On the wall itself, a tile can be dragged to another place by its grip (⠿ beside the machine's name, which
appears under the pointer): drop it on a tile's left half to go before that machine, on its right half to go
after. The wall holds still while a tile is dragged. The new order is saved the way the list in settings saves
it, for this browser or your account; *save as site default* in settings › **Kiosk** makes it every wall's. A
wall whose URL names its machines (`?nodes=`) keeps that order and has no grips to drag.

Any wall browser can choose its view in the URL without touching settings:

- `?nodes=gpu-01,gpu-02` shows only those machines, in that order, on this wall.

- `/kiosk?page=1` pins one page (numbered as above) and uses `shrink`.
- `?alerts=2` and `?backups=2` add the two pages (`0` takes one away).
- `?cols=3` sets the grid columns (1 to 8).
- `?dense=1` or `?dense=0` turns the dense header on or off.
- `?fit=shrink` or `?fit=scroll` sets the fit. Any of `?alerts=`, `?backups=`, `?rotation=`, `?page=` and `?cols=`
  switches the fit to `shrink`, so that what it adds stays on one screen, unless the URL also says `?fit=scroll`.
- `?rotation=1` is the one way to get an alternating wall. It moves to the next page every 20 seconds, through
  the pages that exist (nodes, then alerts, then backups). It does nothing together with `?page=` or
  `?fit=scroll`. The URL decides alone: `?rotation=1` alternates whatever the **Rotation** setting says, and the
  setting without it never does. With the setting on, the kiosk uses `shrink` unless the URL says `?fit=scroll`.

## About (`/about`)

![About](../screenshots/about.png)

Shows the version, license (PolyForm Noncommercial 1.0.0), Python and restic versions, this site (head, hosts,
slots, recipes, backup target, console build), the keyboard keys, documentation links and donation details.

## Sign-in (`/login`)

![Sign-in](../screenshots/login.png)

Appears in accounts mode. See [accounts](accounts.md).

## Display settings

![Display settings](../screenshots/settings.png)

Open the drawer with the gear, or go to `/#settings`. Changes apply as you make them. They change how the console
looks, never what it measures or does.

| Setting | Values |
|---|---|
| Mode | Light, Dark, System (follows the OS as it changes) |
| Theme | one of the themes listed under **Themes** below |
| Temperature | °F or °C (readings and alert thresholds stay in °C underneath) |
| Layout | reset panel layout (this browser) |

**Themes:**

| Theme | Look |
|---|---|
| **Noctyx** | navy and neon cyan |
| the **Phosphor** family | instrument-panel themes, described below |
| **Ember** | charcoal and amber |
| **Mono** | grayscale |
| **GitHub** | GitHub Dark/Light Default |
| **Catppuccin** | Mocha/Latte |
| **Custom** | nine colours: background, panels, text, muted text, accent, lines, good, warning, bad. The rest is mixed from them, and the mode follows the background |

The Phosphor family is **Phosphor** itself and these themes:

| Theme | Look |
|---|---|
| **Aurora** | teal, violet and rose under northern lights |
| **Outrun** | sunset over a neon grid |
| **LCD** | a reflective calculator display by day, blue backlight by night: the easiest on the eyes |
| **P1 Green** | green-phosphor CRT |
| **P3 Amber** | amber terminal |
| **Nixie** | neon tubes, green indicator lamps |
| **Synthwave** | magenta, violet, cyan |
| **Arctic** | ice blue and frost |
| **Red Ops** | all red, keeps night vision in a dark room |

Each Phosphor theme is an instrument panel:

- segmented LED meters;
- oscilloscope grids behind every trace;
- LCD numerals with their unlit segments;
- one colour per subsystem everywhere: CPU green, GPU blue, memory violet, network cyan, power yellow, temperature
  amber, LLM magenta;
- disk and temperature meters that run green → amber → red;
- two fonts, Michroma and DSEG7. They ship with the console under the SIL OFL, so nothing loads from the internet;
- a CRT overlay on the dark kiosk.

**Phosphor effects** (settings drawer, Phosphor themes only). They are kept with the other display settings, so
they can be a site default or follow your account:

| Effect | Choices | What it is | Cost |
|---|---|---|---|
| Glow | off, soft, normal, bright | how much meters, traces and numerals bloom | none at rest |
| Scanlines | off, kiosk (default), everywhere | fine CRT lines | one still layer |
| Vignette | on (default), off | darker corners | one still layer |
| Grain | off (default), on | faint film grain | one still layer |
| RGB fringe | off (default), on | colour separation on the big numerals | text shadows, drawn once |
| Beam sweep | off (default), on | a band of light rolling down every 9 s | moves by `transform` on the compositor |
| Flicker | off (default), on | a barely-there phosphor flicker | `opacity` on the compositor |

The cost was measured over 8 s of an idle page in headless Chrome. With all seven effects on (beam and flicker
running), the page did no extra style recalculation or layout, and used about 3 ms more main-thread time than with
none. The two moving effects stop when the system asks for reduced motion.

![Phosphor, the kiosk](../screenshots/phosphor-kiosk.png)

![The Phosphor family: Phosphor, Aurora, Outrun, LCD, P1 Green, P3 Amber, Nixie, Synthwave, Arctic, Red Ops](../screenshots/phosphor-family.jpg)

![Ember, light mode](../screenshots/theme-ember-light.png)

**Where settings are kept**, from the highest priority down:

1. **In this browser.** The default. Stored in localStorage.
2. **In my account.** When you are signed in, *Keep my settings → In my account* stores them on the head so they
   follow you to any browser. See [accounts](accounts.md#display-settings-per-user).
3. **Site defaults.** For every browser without its own settings. Set them with **save as site default** (shown to
   admins, and to everyone in open or token mode) or from the CLI:

   ```bash
   sudo noctyx console-set --json '{"mode": "system", "theme": "noctyx", "tunit": "C"}'
   ```

4. **The shipped look.** Noctyx theme, dark, °F.

**reset** / **use site default** clears this browser's own settings.

## URLs

| URL | What |
|---|---|
| `/` | Dashboard (`#host=…&panel=…&tab=…` to focus) |
| `/machines`, `/machine?host=…`, `/cluster`, `/recipes`, `/heal`, `/config`, `/kiosk`, `/about` | the views above |
| `/#settings` | Dashboard with the settings drawer open |
| `/login` | sign-in (`?next=/path`) |
| `/metrics` | Prometheus exposition, no sign-in |
| `/api/v1/versions` | every critical component per machine: installed, pinned, latest, state, upgrade command |
| `/api/v1/heal` | the repair loop: open problems, the last day's repairs, the changes ledger, the policy in effect |
| `/api/v1/heal/log` | its runs, newest first (`n`, `host`, `check`, `all=1`, `q`, `run`) |
| `/api/v1/machine/<host>` | one machine's page: its summary, every report tab, backups, components, hygiene, alerts, self-repair, changes |
| `/api/v1/machines` | every machine's summary: status and why, vitals, what it serves, storage, backups, signals, alerts |
| `/api/v1/changes` | every change, what is in effect, its checkpoint, whether it can be undone |
| `/api/v1/checkpoints` | each machine's checkpoint snapshots (cached 5 min; `refresh=1`) |
| `/api/v1/config-history` | the site config's kept copies; `diff=NAME` (admin): what restoring one would change |
| `/api/v1/self-checkpoints` | the recorded states of Noctyx itself, and what `self-rollback` would do |
| `/api/v1/alerting` | external Alertmanager receiver configuration (secrets redacted) and `setup alerting` status |
| `/api/v1/targets` | configured secondary 3-2-1 backup targets (credentials redacted) |
| `/api/v1/…` | the JSON the panels read. `POST /api/v1/action` runs actions ([accounts](accounts.md#api-tokens-for-scripts)) |

## Prometheus `/metrics`

The console exports its own state for Prometheus, cached for 30 seconds:

- **backup schedule health:** `noctyx_backup_health_code` (0 ok, 1 late, 2 stale, 3 never), `noctyx_backup_due`
  and the last-success, last-failure and next-due timestamps
- **runs:** `noctyx_run_*`
- **repositories, tiers and spindles:** `noctyx_repo_bytes`, `noctyx_tier_free_bytes`, `noctyx_tier_mounted`,
  `noctyx_spindle_busy`, `noctyx_rest_endpoint_up`
- **NAS RAID:** `noctyx_nas_raid_*` (only when `server.nas_ssh` is set: the RAID state is read over ssh to the NAS)
- **hygiene:** `noctyx_hygiene_items`
- **components:** `noctyx_component_behind` (1: older than Noctyx's pin, or missing) and
  `noctyx_component_upgrade_available` (1: a newer upstream release), each labelled `host`, `component`,
  `installed`, `pinned`, `latest` and `upgrade` (the command); `noctyx_versions_timestamp_seconds`. The alert rules
  `ComponentBehind`, `ComponentUpgradeAvailable` and `VersionsUnknown` (not checked for 3 days) read them
- **self-repair:** `noctyx_heal_problem` (1: broken, and `noctyx heal` cannot repair it; labelled `check`, `host`,
  `what`), `noctyx_heal_repairs_24h`, `noctyx_heal_last_run_timestamp_seconds`, `noctyx_heal_frozen`,
  `noctyx_heal_actions_1h`, `noctyx_heal_auto`; the rules `NoctyxNeedsAttention`, `NoctyxHealFrozen`,
  `NoctyxRepairedItself` and `NoctyxHealNotRunning` read them ([self-repair](self-repair.md))
- **the assistant:** `noctyx_assistant_endpoints_up`, `noctyx_assistant_endpoints`, `noctyx_assistant_preferred_up`,
  `noctyx_assistant_last_asked_timestamp_seconds`, `noctyx_assistant_last_ask_ok`; the rules `AssistantDown` and
  `AssistantOnFallback` read them ([assistant](assistant.md#what-it-does))
- **restore rehearsals:** `noctyx_restore_rehearsal_ok`, `noctyx_restore_rehearsal_timestamp_seconds` and
  `noctyx_restore_rehearsal_overdue`, per host; the rules `RestoreRehearsalFailed` and `RestoreRehearsalOverdue`
  read them ([restore](restore.md#rehearse-a-restore))
- **GPU and temperatures from the node collectors:** `noctyx_gpu_*`, `noctyx_system_temperature_celsius`
- **the NAS endpoint's answer time:** `noctyx_rest_endpoint_seconds`; the node collectors add the NFS probe
  (`noctyx_nfs_probe_*`) and sshd logins (`noctyx_ssh_*`): [early warnings](signals.md)
- **per-source health:** `noctyx_source_ok{source=…}`. A failing source drops its own series and never the whole
  scrape.

Every metric Noctyx makes starts with `paths.metric_prefix` (default `noctyx`). That holds for the console's
`/metrics`, the mirror's, the node collectors' and the alert rules alike. A site that kept older dashboards sets
its old prefix.

Two setup commands wire this up:

- `sudo noctyx setup metrics` writes this scrape job into the Prometheus config it manages. The job is named after
  `prom_job_console` (default `noctyx`), and its target port comes from `server.ui_port`. The same command writes
  the jobs for the head's own exporter, every node's exporter and the LLM servers, and the alert rules.
- `sudo noctyx setup alerting` installs and configures Alertmanager on both Linux (systemd) and macOS (launchd)
  heads. It routes alerts to the console webhook and to any external receivers set in `alerting`.

On a Linux head that already runs Prometheus, `setup metrics` prints the jobs instead, and
`noctyx tool install-alerting` adds this job to `/etc/prometheus/prometheus.yml`:

```yaml
  - job_name: noctyx
    scheme: https
    tls_config:
      ca_file: /etc/prometheus/noctyx-ca.crt
    static_configs:
      - targets: ['127.0.0.1:20996']
```

The job scrapes `127.0.0.1`, so the console's certificate needs `IP:127.0.0.1` in its subjectAltName (`noctyx setup
tls` puts it there). `install-alerting`'s target port is fixed at 20996.

## Config changes

The console re-reads the site config when the file changes (an `init` re-run, `policy-set`, a hand edit). Hosts,
policy and settings apply on the next request, with no restart.

The TLS files and the port are read once at start. After changing them, restart the console:

- on Linux: `sudo systemctl restart <unit_prefix>-console`
- on a Mac: `sudo launchctl kickstart -k system/<launchd_prefix>.console`
