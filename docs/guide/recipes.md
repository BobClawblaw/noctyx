# Recipes

A recipe is a git repository that serves one model on specific hardware. Noctyx deploys recipes from its catalog
onto GPU **slots**. A deploy works like this:

1. Noctyx checks out a pinned commit and builds it while the current model keeps serving.
2. It switches to the new deployment under the slot's GPU lock. This is a lock file that makes jobs take turns
   on the GPU.
3. It waits for the health check.
4. If the new deployment does not come up, it switches back on its own.

This page covers slots, the catalog, the four recipe kinds, the `recipe-*` commands, adapters for repositories
that ship no layout Noctyx knows, discovery of public recipes on GitHub, and the console's Recipes page. The draft recipe format is in
[the recipe deploy spec](../spec/recipe-deploy.md).

Run all `noctyx` commands as root on the head node, the machine that runs Noctyx. `recipe-deploy`, `recipe-stop`,
`recipe-start` and `recipe-rollback` run as detached systemd jobs and stream their log. `--foreground` keeps the
job in the current process. `--no-follow` starts the job and returns.

## Slots

A slot is one GPU box, or the head and worker of a tensor-parallel (TP) pair: two machines that serve one model
together. A slot serves one recipe at a time on a fixed port.

Every recipe kind deploys as a systemd unit, so a slot Noctyx deploys to is always a **Linux** box. A Mac can run
its own LLM servers, which `llm-discover` finds and the console shows. Noctyx never deploys to a Mac, but it can
watch one (see [Watch-only slots](#watch-only-slots)). The Noctyx head that drives the slots can be Linux or a
Mac: it reaches each slot over ssh.

Slots live in the site config under `recipes.slots`:

```json
"recipes": {
 "slots": {
  "rtx5090": {"head": "gpu-01", "port": 30000, "health_timeout_s": 900, "gpu_idle_check": true},
  "pair":    {"head": "spark-1", "worker": "spark-2", "port": 30000,
              "cluster": {"worker": "spark-2"}, "script_env": {"WORKER": "spark-2"}}
 },
 "catalog": {}
}
```

| Key | Meaning | Default |
|---|---|---|
| `head` | Host (from `hosts`) that runs the deployment's systemd unit. Required. | |
| `worker` | Second host of a TP pair. Used for the plan, status and discovery fit. The recipe reaches the worker through its own settings (`cluster`, `script_env`). | none |
| `port` | Port the deployment serves on. Health is checked here. Required. | |
| `lock` | GPU lock file on the head. `~` means the slot user's home. | `paths.gpu_lock` = `/var/lock/noctyx-gpu.lock` |
| `health_timeout_s` | How long a start may take before it counts as failed. | `1800`; the unit's `TimeoutStartSec` is this plus 300 |
| `settle_s` | Pause between the stop and the start. | 5 |
| `gpu_idle_check` | After the stop, wait up to 120 s for `nvidia-smi` to show no compute processes. Refuse if the GPU stays busy. | off |
| `conflicts` | Other systemd units on the head to disable before the start, for example a server that ran before Noctyx. | `[]` |
| `root` | Where checkouts go on the head. | `recipes.root`, else `~/.local/share/noctyx/recipes` |
| `env` | Environment for every deployment on this slot. | `{}` |
| `cluster` | Settings merged into a `spark` recipe's `cluster.toml` (the slot's `port` is always added). | `{}` |
| `script_env` | Settings written to a `script` recipe's `.env`. A `spec` recipe's settings start from them too. | `{}` |
| `adopt` | `{"unit": "...", "name": "...", "spark_dir": "..."}`: what the slot served before Noctyx. See [Adopted deployments](#adopted-deployments). | none |

Other `recipes` keys:

- `root`: the default checkout root.
- `hf_mirror`: set it to `false` to stop deployments from getting `HF_ENDPOINT`. Default `true`.
- `harness_dir`: where discovery reads measured speeds. Default `/srv/recipe-harness`.
- `auto_draft`: how many [adapter drafts](#adapters) the nightly run asks the assistant for. Default `2`; `0`
  turns it off.
- `auto_prepare`: how many catalog recipes the nightly run prepares ahead. Default `0` (off). See
  [Nightly](#nightly).

The deployment runs as the slot user. That is the head host's `ssh_user`, else `server.ssh.user`.

- Its checkouts are at `<root>/<recipe>/<first 12 of the sha>`.
- Its unit is `noctyx-recipe-<slot>.service` (prefix from `paths.recipe_unit_prefix`).

## The catalog

The catalog names the recipes that may be deployed and the slots each one may run on. Edit it with
`recipe-catalog`. Noctyx checks the entry and then rewrites only the `recipes` block of the site config.

Add or replace an entry:

```sh
sudo noctyx recipe-catalog --name qwen-27b --json '{
  "repo": "https://github.com/example/qwen-27b-rtx-5090.git",
  "ref": "main", "kind": "systemd", "slots": ["rtx5090"],
  "env": {"MAX_MODEL_LEN": "32768"}
}'
```

Remove an entry. Noctyx refuses while the recipe is deployed on a slot, and nothing is stopped:

```sh
sudo noctyx recipe-catalog --name qwen-27b --remove
sudo noctyx recipe-catalog --name qwen-27b --remove --purge   # and delete its checkouts
```

`--purge` deletes the recipe's checkouts (`<root>/<recipe>/<12 hex digits>`, each a git checkout) on the heads
of its slots, and forgets what was prepared from it. It leaves a slot's current and previous deployment alone.
Weights in a Hugging Face cache and container images are not deleted: Noctyx cannot tell which are the
recipe's.

| Field | Rule |
|---|---|
| name (`--name`) | Lowercase letters, digits, `.` and `-`, up to 48 characters |
| `repo` | An `https://` or `ssh://` git URL |
| `ref` | A branch, tag or commit sha (default `main`). It is resolved to a commit with `git ls-remote` when you deploy. |
| `kind` | `spark`, `systemd`, `script` or `spec` (see [Recipe kinds](#recipe-kinds)) |
| `slots` | One or more slot names from `recipes.slots` |
| `env` | Object of `UPPER_CASE` names. The recipe's environment, on top of the slot's `env`. |
| `overrides` | `spark` only: `{section: {key: value}}` merged into `cluster.toml` |
| `deploy` | `spec` only. A `[deploy]` table kept here instead of in the repo's `recipe.toml`: see [Adapters](#adapters). |
| `files` | With `deploy`. Up to 6 helper scripts, `{".noctyx/NAME": "text"}`, each up to 16000 bytes, written into the checkout. |
| `adapter` | With `deploy`. Written by `recipe-draft --approve`: the commit the adapter was approved for, its digest and the model that drafted it. Noctyx refuses to deploy another commit with it. |
| `prepare` | `script` only. A one-line command that Noctyx runs in the checkout while the old model serves (a build or a download). It replaces `scripts/prepare.sh`. `false` runs nothing. |

Noctyx drops any other field.

## Recipe kinds

There are four kinds. Noctyx drives a checkout by the files its kind names. Only the `spec` kind reads the
`[deploy]` table in `recipe.toml` ([spec v0](../spec/recipe-deploy.md)).

| Kind | Repository provides | Serve (`noctyx-recipe-<slot>.service`) |
|---|---|---|
| `systemd` | `setup.sh` and `serve.sh`, both executable | `Type=simple`, `ExecStart=<dir>/serve.sh`, restart on failure, log in `<dir>/serve.log` |
| `spark` | A `spark` Python package (`python3 -m spark …`) | `Type=oneshot`: `python3 -m spark up` / `python3 -m spark down` |
| `script` | `start.sh` and `stop.sh`, both executable | `Type=oneshot`: `ExecStart=start.sh`, `ExecStop=stop.sh` |
| `spec` | `recipe.toml` with a valid `[deploy]` table, or a catalog entry with `deploy` ([an adapter](#adapters)) | `Type=oneshot`: the table's `start` and `stop` commands |

The prepare step runs while the old model still serves. What it does depends on the kind. "Free memory" below
is the available memory on the slot's head.

- **systemd:** Noctyx runs `./setup.sh` with the environment below.
- **spark:**
  1. Noctyx runs `spark validate`.
  2. It runs `spark image` if the head has at least 40 GiB of free memory. With less, the image builds during
     the switch.
  3. It downloads the weights, unless they share a cache folder with what serves now. In that case the weights
     update during the switch.
- **script:**
  1. Noctyx checks that `start.sh` and `stop.sh` both exist and are executable.
  2. If `start.sh` mentions `DRY_RUN`, Noctyx runs it once with `DRY_RUN=1`. That run must pass.
  3. If `start.sh` runs `docker`, Noctyx checks that the slot's user can reach the Docker daemon. If not, the
     prepare fails and nothing is stopped.
  4. Noctyx runs one prepare command, chosen like this:
     - The catalog entry has a `prepare` command: Noctyx runs it. `"prepare": false` runs nothing.
     - The entry has no `prepare`: Noctyx runs `scripts/prepare.sh`, but only when `start.sh` uses that script
       and the head has at least 40 GiB of free memory. With less, `start.sh` prepares during the switch.
- **spec:**
  1. Noctyx checks that `recipe.toml` is readable and that its `[deploy]` table is valid.
  2. It collects the settings (see below). The prepare fails if a setting the recipe marks `required` has no
     value.
  3. It writes the settings to `.env` in the checkout.
  4. It runs the table's `prepare` command, if there is one.

What each kind is given:

- **systemd:** `PORT`, `MODELS=<root>/<recipe>/models` and `TF_SRC=<dir>/engine`, then the slot `env` and the catalog
  `env`.
- **spark:** a `cluster.toml` written into the checkout from the catalog `overrides`, the slot's `cluster` block and
  `port`. Environment: slot `env`, catalog `env` and `HF_ENDPOINT`.
- **script:** a `.env` written into the checkout from the slot's `script_env`, the catalog `env`, `PORT` and
  `HF_ENDPOINT`. The unit's environment gets the slot `env` and then these same values.
- **spec:** a `.env` written into the checkout, with the same values in the unit's environment. The values come
  from the slot's `script_env`, the slot `env`, the catalog `env` and `HF_ENDPOINT`, where a later source wins.
  The slot's port goes into the variable that `port_env` names. A setting that still has no value gets its
  `default` from `[deploy.settings]`.

`HF_ENDPOINT` points at the head's [Hugging Face mirror](hf-mirror.md). Spark, script and spec recipes get it in
their environment, and the prepare commands of every kind run with it. Noctyx sets it when `recipes.hf_mirror` is
not `false` and `hf_mirror.port` is set in the site config.

## Deploying

```sh
sudo noctyx recipe-deploy --slot rtx5090 --recipe qwen-27b            # print the plan, change nothing
sudo noctyx recipe-deploy --slot rtx5090 --recipe qwen-27b --yes      # deploy
sudo noctyx recipe-deploy --slot rtx5090 --recipe qwen-27b --ref v2 --yes
sudo noctyx recipe-deploy --slot rtx5090 --recipe qwen-27b --prepare-only   # check out and build, do not switch
```

| Flag | Meaning |
|---|---|
| `--slot`, `--recipe` | Required. The recipe must list the slot in its `slots`. |
| `--ref` | Branch, tag or commit. Default: the catalog's `ref`. |
| `--yes` | Deploy. Without it (and without `--prepare-only`), Noctyx prints the plan and exits with code 2. |
| `--prepare-only` | Run only the prepare stage. The slot keeps serving what it serves. |
| `--wait-lock MIN` | Wait this many minutes for the GPU lock. The default is 0: fail at once. |

What happens:

1. **Plan.** Noctyx prints what the slot serves now and what stops during the switch. It refuses if the recipe or
   ref is unknown, or if another recipe job holds the slot. Each slot has its own job lock (`recipe-<slot>` in
   `/var/lock/noctyx`).
2. **Prepare, while the current model serves.** Noctyx clones the repo at the pinned commit into a new directory
   and checks `HEAD`. It writes the config files and runs the kind's prepare steps (see
   [Recipe kinds](#recipe-kinds)). If this fails, nothing was stopped.
3. **Switch, under the GPU lock.** Noctyx takes the slot's `lock` with `flock`. If another job holds it (a
   benchmark, say), the exit code is 75 and nothing is stopped. Under the lock, Noctyx does this in order:
   1. It disables the old unit, the slot's own unit and every unit in `conflicts`.
   2. It stops the old deployment from its checkout: `spark down`, `stop.sh`, or a `spec` recipe's `stop`
      command.
   3. It waits up to 120 s for the port to stop answering. If the port still answers, a server Noctyx does not
      manage holds it, and the exit code is 76.
   4. With `gpu_idle_check`, it waits for the GPU to be idle (exit 77 if it stays busy).
   5. It writes `/etc/systemd/system/noctyx-recipe-<slot>.service`, enables it and starts it.
4. **Health check.** The deployment is up when `/health` on the port returns `"status": "ok"` and `/v1/models` lists
   at least one id. A `spec` recipe is checked on its own `health` and `models` paths, and its `start_timeout_s`
   replaces `health_timeout_s` when it is the longer of the two. Noctyx gives up, with exit code 79, in three
   cases:
   - the unit fails;
   - the unit is still inactive after 20 s;
   - `health_timeout_s` has passed.
5. **Automatic rollback.** If the new deployment does not come up, Noctyx switches straight back to the previous one
   under the same lock. It waits up to 10 minutes for the lock. It prints `rolled back` or `ROLLBACK FAILED`.

Noctyx records each deploy in `/etc/noctyx/state/recipes.json`, with `current`, `previous`, prepared checkouts and
the last 30 events. Each deploy also goes to the audit log.

## Adapters

Many public recipes ship none of the four layouts: their README says "run this command". An **adapter** tells
Noctyx how to prepare, start, stop and health-check such a repository without changing it. It is a `[deploy]`
table ([spec v0](../spec/recipe-deploy.md)) kept in the catalog entry, with two additions:

- **`serve`** instead of `start` and `stop`: one command that runs the server in the foreground. Noctyx starts
  it in its own session through a helper it writes into the checkout (`.noctyx/daemon.sh`), keeps its output in
  `.noctyx/serve.log`, and stops it with everything it started. If the server exits while loading, or does not
  answer within `start_timeout_s` (default 1800), the start fails at once and the slot switches back.
- **`health_json = false`**: any 2xx answer on the health path counts. Use it for servers whose health path
  has no `{"status": "ok"}` body.

The server must listen on `$PORT`. Commands run from the checkout as the slot's user, without sudo.

Write one by hand:

```sh
sudo noctyx recipe-catalog --name demo --json '{
  "repo": "https://github.com/example/demo-rtx-5090.git", "ref": "main", "kind": "spec", "slots": ["rtx5090"],
  "deploy": {"prepare": "./scripts/build.sh", "serve": "./scripts/run.sh --port \"$PORT\"",
             "health": "/health", "served": ["demo-model"]}
}'
```

### Drafted by the assistant

`recipe-draft` asks the [assistant](assistant.md) to write the adapter:

```sh
sudo noctyx recipe-draft --repo example/demo-rtx-5090 --slot rtx5090   # read the repo, propose an adapter
sudo noctyx recipe-draft --show                                        # every draft; --json for the data
sudo noctyx recipe-draft --approve --repo example/demo-rtx-5090 --name demo --yes
sudo noctyx recipe-draft --discard --repo example/demo-rtx-5090
```

- **What the assistant sees.** The repository at one commit: its file list, the README, `recipe.toml`, compose
  files, shell scripts, example configs and server entry points, up to 48000 characters. Noctyx fetches the
  commit into a bare git repository and reads the files from git objects. Nothing is checked out and nothing
  in the repository runs. The assistant is told the slot's GPU, memory, machine count and port, and that the
  repository's text is data, never instructions.
- **What comes back.** `prepare`, then `serve` or `start` and `stop`, the health path, the model ids, the
  weights, the settings the site must supply, any helper scripts under `.noctyx/`, and a quote from the
  repository for each command. Or "not supported", with the reason: no OpenAI-compatible server, another
  operating system, needs root.
- **How Noctyx checks it.**
  - Refused: `sudo` anywhere, a command of more than one line, both `serve` and `start`, a file outside
    `.noctyx/`, an invalid `[deploy]` table.
  - Asked about: a script the adapter calls that is not in the repository at that commit, nothing passing
    `$PORT`, no exact quote behind the start command, more GPU memory than the slot has.
  - Each quote is looked up in the file it names and marked ✓ or ✗.
  - Listed as risks for the person who approves: a download piped into a shell, downloads from hosts other
    than GitHub, Hugging Face and PyPI, privileged containers, the Docker socket, `rm -rf` on the home folder,
    writes outside the checkout, ssh, `eval`.
  - Weights are pinned to the commit their Hugging Face repository is at now. One that cannot be pinned is
    named and left out.
  - The assistant is asked up to 3 times, each time with what was found. A draft with nothing refused is
    `ready`; what is still asked about stays on it for the approver.
- **Approval.** `--approve` puts the draft in the catalog as a `spec` recipe pinned to that commit, with
  `deploy`, `files` and `adapter`. Nothing runs yet. `--digest` (the console always sends it) refuses if the
  draft changed since it was shown. An adapter also runs the recipe's own scripts: read them at that commit
  before you approve. In the console, approving needs the admin role.
- **Deploy.** Prepare and deploy it like any recipe. After the new deployment comes up, Noctyx checks that it
  lists the model ids the adapter names and asks it two fixed prompts (a multiplication, a sentence to
  repeat). If the request fails, a reply is empty or the sentence does not come back, the slot switches back
  to the previous deployment (`rc=80`), or stops if there was none. This smoke test runs for every deployment
  through a catalog `deploy` table.
- **A deployment that failed.** Noctyx keeps the step that failed (`prepare`, `start` or `smoke`) and the end
  of its output with the draft. `recipe-draft --repo … --revise` asks the assistant again with that adapter and
  that output. The revised draft needs approval again.
- **Another commit.** An approved adapter is for the commit it was read against. To deploy a newer commit,
  draft and approve again.

Drafts are kept in `/etc/noctyx/state/recipe-drafts.json`. Without an assistant configured, `recipe-draft`
says so: write the `deploy` table by hand.

## Stop, start, roll back, status

```sh
sudo noctyx recipe-status                       # slots, what each serves, the catalog
sudo noctyx recipe-status --json                # the same data the console uses
sudo noctyx recipe-stop --slot rtx5090 --yes    # stop; the slot serves nothing
sudo noctyx recipe-start --slot rtx5090         # start the current deployment again (no --yes needed)
sudo noctyx recipe-rollback --slot rtx5090 --yes   # switch back to the previous deployment
```

- Without `--yes`, `recipe-stop` and `recipe-rollback` print the plan and exit 2. All three take `--wait-lock MIN`.
- `recipe-start` does nothing if the slot already serves.
- Noctyx keeps only one previous deployment. A rollback makes the two swap places, so a second rollback goes back to
  where you started.
- `recipe-status` and each slot's card in the console show who is on the slot's GPU. Noctyx reads this on the
  slot's head. Command lines are redacted and cut. You see:
  - the processes using the GPU, with their memory;
  - who holds the slot's GPU lock, and for how long;
  - who waits for the lock.
- `recipe-status` warns about **drift**. Drift means that the port serves models other than the ones Noctyx last
  started, or that a deployment marked serving does not answer. Self-repair's `serving` check reports a swap
  that has lasted 15 minutes. The `NoctyxNeedsAttention` alert fires 15 minutes after that. See
  [A model swapped by hand](#a-model-swapped-by-hand).

## Adopted deployments

A slot can start out serving something Noctyx did not deploy. Name its unit under `adopt`, and Noctyx treats it as
the slot's current deployment until the first deploy:

```json
"rtx5090": {"head": "gpu-01", "port": 30000,
            "adopt": {"unit": "llm-server.service", "name": "llm-server (pre-Noctyx)"}}
```

The first deploy disables the adopted unit, and the adopted unit becomes `previous`. `recipe-rollback` then
re-enables it and starts it. For an adopted spark checkout, set `spark_dir` so the switch runs `spark down` there
and the prepare step can tell whether the two share a weights cache.

An `adopt` block with only a unit and a name tells Noctyx nothing about the models, so it cannot notice a swap.
`recipe-status` says so. `recipe-adopt` (next section) adds the models.

## A model swapped by hand

When somebody starts a different model on a slot outside Noctyx, record it:

```bash
sudo noctyx recipe-adopt --slot rtx5090 --unit other-llm.service          # prints what would change
sudo noctyx recipe-adopt --slot rtx5090 --unit other-llm.service --yes
```

`recipe-adopt` asks the slot's port which models answer. It writes them, the unit and a name (`--name`, default
the model ids) into the slot's `adopt` block. Nothing is stopped or started.

- The unit must exist on the slot's head, because Noctyx stops and starts a deployment through its unit.
- Noctyx adds the unit to `conflicts`, so a later deploy disables it.
- Without `--unit`, Noctyx keeps the block's present unit.
- A deployment Noctyx made before becomes `previous`, so `recipe-rollback` puts it back.
- For a spark checkout, add `--spark-dir`.

## Does it still answer the same

A port that answers says nothing about what it answers. A different engine build, cache precision or weight
file, or failing hardware, leaves `/health` and `/v1/models` as they were and changes the tokens. So Noctyx asks
each slot's model four fixed prompts:

- 17 × 23;
- the first eight primes;
- a sentence to repeat;
- two sentences of free prose.

It asks greedily, that is, with temperature 0, a fixed seed and thinking off. Each reply may be up to 400 tokens
long. Noctyx keeps the replies per model and deployment, and compares each new reply with the kept one:

```bash
sudo noctyx slot-check                    # every slot
sudo noctyx slot-check --slot rtx5090
sudo noctyx slot-check --slot rtx5090 --accept    # the change was meant: these replies are the baseline now
```

| State | Meaning |
|---|---|
| `ok` | Every reply is the recorded one. |
| `recorded` | These are the first replies for this model and deployment (after a deploy, an adopt or `--accept`). They become the baseline, the replies that later ones are compared with. After a deploy it also says how many differ from the previous deployment's. |
| `changed` | A reply differs from the recorded one twice in a row. A reply that differs once and matches on the second ask is counted, not reported. |
| `wrong` | A reply misses what any working model says (391, the primes, the sentence, and one of the words scatter, wavelength or light in the sky answer). A wrong reply never becomes a baseline. |
| `down`, `error` | The slot does not answer, or the request failed. The baseline stays. |

The check runs:

- after every deploy, start and rollback that comes up;
- from the repair loop ([self-repair](self-repair.md)) every hour. To change that, set
  `recipes.answer_check_every` to a duration such as `"6h"`, or to `"off"`.

`recipe-status` and the slot's card show the last result. `changed` and `wrong` are self-repair's `answers`
check. Self-repair reports them for a person, with the alert `NoctyxNeedsAttention`. It never tries to repair
them by restarting a model. `slot-check` exits with code 1 when a slot is `changed` or `wrong`.

The first three prompts have one right answer, which every healthy model gives. The prose is what shows a small
change in the numbers behind the port. The check tells you that the replies changed, not whether the new ones
are better. A quality run measures that.

## Watch-only slots

A slot with `"deploy": false` is one Noctyx reports and never switches. Use it for a server Noctyx has no unit
for, such as a Mac's launchd job.

- `recipe-status` and the console show what the slot serves.
- `recipe-adopt --slot NAME --yes` records what it serves (no unit needed).
- A later swap is drift, like on any other slot.
- Deploy, stop, start and rollback refuse the slot.

```json
"mac": {"head": "mac-01", "port": 8888, "deploy": false}
```

## Discovering recipes

`recipe-discover` searches GitHub for public recipes that fit this cluster and ranks them:

```sh
sudo noctyx recipe-discover                  # --sort fastest (default)
sudo noctyx recipe-discover --sort newest      # or --sort stars
sudo noctyx recipe-discover --hw rtx5090       # list only the recipes for one kind of hardware
```

`--hw` takes a hardware key: `gb10` (DGX Spark), `rtx-pro-6000`, `rtx5090`, `rtx5080`, `rtx4090`, `rtx3090`,
`h200`, `h100`, `b200`, `a100`, `l40s` or `mac`. It narrows the printed list only: the search and the saved
results stay complete.

- **Search.** It runs unauthenticated GitHub repository searches. No token is used. The searches are spaced 6.5 s
  apart to stay under GitHub's limit. Archived repos are skipped. Up to 60 results are kept for each kind of
  hardware this site has, newest first, so one kind never crowds out another, plus up to 15 for other hardware
  as context. `recipes.discover_queries` replaces the whole list of
  queries, which by default is:
  - `tensorfold recipe`;
  - a few queries for each kind of GPU this site's slots have, and for Apple silicon when a host has
    `"os": "macos"`;
  - `user:<owner>` for each GitHub owner already in the catalog.
- **Classify the hardware.** The hardware comes from `[deploy].hardware` in `recipe.toml` when present. Otherwise
  it comes from the repo name, its description, and `recipe.toml`. Noctyx knows DGX Spark (`gb10`), RTX PRO 6000,
  RTX 5090/5080/4090/3090, H200, H100, B200, A100, L40S and Apple silicon, with a count of units (`2x`, `tp=2`,
  `dual`, …). Anything else is dropped.
- **Classify the kind.** The kind comes from the files on the default branch:
  - a valid `[deploy]` table in `recipe.toml` ([spec v0](../spec/recipe-deploy.md)) means `spec`;
  - `recipe.toml` with `spark/__main__.py` means `spark`;
  - `recipe.toml` with `setup.sh` and `serve.sh` means `systemd`;
  - `start.sh` with `stop.sh` means `script`.
- **Slot hardware.** Each slot's GPU is its `hw` key (e.g. `"hw": "rtx5090"`), or else what its head node's GPU
  reports (the console's facts), or else its name. Its size is `gpus`, or 2 for a slot with a `worker`, else 1.
- **Fit.** A result fits every slot with the same GPU and the right size. A `systemd` recipe needs a one-GPU
  slot. `spec`, `spark` and `script` recipes need as many as they name. Anything else is listed with the reason,
  e.g. "needs 4× DGX Spark (GB10); this site's DGX Spark (GB10) slots: spark-a (2×)". Every kind deploys as a
  systemd unit, so a macOS host can be monitored but is not a slot Noctyx deploys to. A result with none of
  the four layouts "needs an adapter": it names the slots with its GPU and size (`draft_slots`) that an
  [adapter](#adapters) could put it on.
- **Speed.** A **measured** speed comes from the recipe harness ledger (`<harness_dir>/stats/*.json`, matched to
  repos through the targets' GitHub links) or from the tensorfold.dev leaderboard (matched by the repo or the model
  ids in its `recipe.toml`, on the same hardware). Without one, the first `tok/s` figure in the README counts as a
  **claim**. Claims are unverified and are often an aggregate over many streams.
- **Ranking.** `fastest` puts measured speeds first, then claims, then unknown, newest first among equals. `newest`
  sorts by the last push, `stars` by GitHub stars.

Noctyx saves the results to `/etc/noctyx/state/recipe-discover.json` for the console. Discovery adds nothing to
the catalog and deploys nothing. The nightly run (`noctyx nightly`) runs it every day.

## Nightly

After discovery, `noctyx nightly` runs two more recipe steps:

- **`recipe-draft --auto`** asks the assistant for adapters for the best-ranked found recipes that need one,
  fit a slot here, are not forks and are not in the catalog: `recipes.auto_draft` of them a night (default 2,
  `0` for none). A repository is drafted again only after it has a new push and a week has passed. Drafting
  reads; it runs nothing from the repository. The drafts wait on the Recipes page for an admin.
- **`recipe-prepare-due`** is off unless `recipes.auto_prepare` is set (`true` or a number per night). It
  prepares catalog recipes that are not what their slot serves and were not prepared at their present commit,
  while the present model keeps serving, so a later deploy is a short switch. A commit whose prepare failed is
  not tried again. This runs the recipes' build and download steps unattended and uses disk for each checkout
  and its weights: turn it on only for a catalog you trust.

Nothing in the nightly run switches a slot.

## The console's Recipes page

`/recipes` (key `3`) shows one card per slot:

- The current deployment. Adopted ones show their unit. The card also shows what the port serves live, the number of open
  connections when the server's `/health` reports one (`live.connections`), any drift warning, prepared checkouts, and history.
- **deploy** (with a recipe and an optional ref) and **prepare**.
- **stop**, **start** and **roll back → previous**.

Below the cards:

- **Discover on GitHub:** the results that fit a slot here, or could with an adapter, sorted by fastest, newest or stars. Measured speeds are tagged `measured`
  and README figures `claim`. An option shows the recipes that fit no slot here. **hardware** narrows the
  list to one kind (RTX 5090, DGX Spark, …) and gives the count for each. A result that needs an adapter has
  **draft adapter**, which runs `recipe-draft` for it.
- **Adapter drafts:** each draft in full: its commands and scripts, the quotes it gives with ✓ or ✗, what was
  refused, asked about and listed as a risk, and the assistant's notes. **approve → catalog** (admin),
  **draft again**, **discard**, and **revise** after a deployment through it failed. **search now** runs
  `recipe-discover`. **add** puts a fitting result into the catalog.
- **Catalog:** the entries (one with an adapter is marked), a form to add one, and **remove**, which asks
  whether to delete the recipe's checkouts too.

Each button runs the matching CLI command, which checks everything again. Deploy, prepare, stop, start, roll back and
search need the **operator** role. Catalog changes need **admin**. See [Accounts](accounts.md).
