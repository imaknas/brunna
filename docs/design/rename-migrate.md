# Finishing the rename on an existing instance

Status (12-08): built (`bin/migrate_names.py`, `bin/migrate_paths.py`, `bin/names_inventory.py`, `bin/repo_names.py`);
where the code differs from the text below is in "As built". Designed after four blind reviews (all their findings
folded in below; the third's on dropping the readers moved that work out of this design, see "Later"). The
owner asked for it on 12-08 ("can't the rename be finished at the root?"). It follows `rename-brunna.md`, whose
releases (v0.6.0, v0.6.1, v0.7.0) are shipped.

## Where it stands

`rename-brunna.md` decided, on 11-02, that **a fresh install is brunna everywhere, and an existing instance keeps every
name a running process might be using**. That was the lesson of seven review rounds: each blocking problem came from
moving something under a process that was still using it (the bus, the v0.5 `upgrade.py`, the window between new code
and a finished migration). So an instance installed before v0.7 still has:

| What | Old name it keeps | Where the name is held |
|---|---|---|
| the instance folder | `~/.agent-hub` | the checkout's `.hub-home` |
| the settings file | `hub.json` | resolved by `hubconf.config_path()` |
| the bus folder | `~/.local/state/agent-hub-bus` | `bus_dir` in the settings file |
| the evals folder | `~/.local/state/agent-hub-evals` | `evals_dir` in the settings file |
| the platform's venv | `~/.local/share/agent-hub/python` | resolved by `bin/py`; every script's shebang in the venv; every unit and rendered command made by a process running on it (`hubconf.launch()` is `sys.executable`) |
| each project's platform folders | `.git/agent-hub/` (outbox, `inbox.json`, caches, test output), each linked worktree's `.git/worktrees/<n>/agent-hub/`, `refs/agent-hub/*` (loose or packed), and the workspace-level `<workspace>/.agent-hub/` (the merge lock, test-runner and hook state) with its line in `.git/info/exclude` | resolved per repo (`names.resolve(<top>, "product", ".{}")` for the workspace-level one) |
| the checkout | `~/agent-hub` | every unit, every project's hook commands, the user-level hooks (Claude Code's worktree hooks, Codex's hooks), the CLI wrappers, the config repo's `core.hooksPath`, every linked worktree's `gitdir` file, the coding agents' records of the folder (Claude Code's `~/.claude/projects/<path>`: transcripts and the auto memory; `~/.claude.json`'s per-folder entry: trust and worktree state), and a mod installed from the checkout as a folder marketplace (`extraKnownMarketplaces` in the user settings, the plugin system's `known_marketplaces.json`) |
| the checkout's origin | `~/git-origin/agent-hub.git` | the checkout's `origin` remote |
| links | `<checkout>/.logs/hubbus.log` → the bus folder, `.state/status/reflect` → the instance's data, every hub worktree's `.agent-memory` and rules file → the main checkout | symlink targets (not file contents) |
| rules files outside the platform's block | e.g. an `@~/.agent-hub/config/AGENTS.local.md` import in the checkout's own rules file | the owner's lines; `sync-local-setup` rewrites only the block |
| the old CLI | `agenthub` wrapper | `~/.local/bin` |
| the MCP registration | `agenthub`, where it was never re-registered | the coding agent's MCP list |
| old env spellings | `AGENT_HUB_*`, `AGENTHUB_*` | the owner's own files (`run:` lines, `services.tsv`, shell lines) and **the platform's own registry entry** (`projects/brunna.yaml`: its lint tier sets `AGENT_HUB_CONFIG`/`AGENT_HUB_STATE`, its tiers read `$AGENTHUB_TIER_CACHE`) |

And the code keeps about 600 old spellings, almost all of them readers of both names (`names.resolve`, `names.env`,
the pairwise unit installer, the scheduler's adoption, the hub's names in both directions). They stay as long as any
instance may carry the old names.

## Goal

After one owner-run command, **every name the platform reads or writes to find something is the new one**: every
path, file name, unit, wrapper, registration and rendered setting. Then the code can drop its readers in a later
release, under a design of its own (see "Later").

What stays, on purpose and for good, because it isn't a name the platform finds anything by:

- **history**: bus events, git history (the config repo's included), digests, review-log, notes, records already sent,
  task keys and party ids filed under the old name, modules' `legacy_name`;
- **external identifiers**: names that live outside this machine and that the platform only quotes, such as a backup
  repository's bucket and path, a GitHub repo's old URL;
- **free text the owner wrote** (comments in the settings file);
- the per-repo lock `agent-hub-op.lock`, until the release that drops the readers (see "Releases").

So the check that says the migration is done is **not** the fresh-install test's text search (a real instance holds
the old name in all of the above): it is a check over the inventory's classes (below), which looks for old names only
where they are names the platform resolves, and which looks for the old venv's path explicitly.

## Why a stop-the-world move works where the in-place one didn't

The earlier versions tried to move names while the platform kept running, under processes of unknown age. This one
moves nothing while anything runs: the command disables every unit (so nothing restarts it, a logout or reboot
included), takes the scheduler's lock, waits until no platform process is left (checked again after the stop), moves,
re-renders everything that names a path **from a fresh process started on the new checkout and venv**, and enables and
starts them again. There is no window in which old code meets new paths. What it costs is a maintenance window of a few
minutes, chosen by the owner, with every session closed.

## The command

`brunna migrate-names [--apply] [--resume] [--rollback] [--finish] [--verify]`, owner-run from a plain terminal (never
from a session: it closes them all and moves the folder a session runs in). Without `--apply` it is a dry run that
changes nothing and prints the whole plan, including every file it would rewrite and why.

It is generic (any instance from v0.6 on), not a script for one machine. It uses what exists where it can:
`runtime_ports.folder_moved` (what `rename-project.sh` uses for the coding agents' records), `project_git` for
anything inside a project's repo, `init --scheduler-only`, `config apply`, `user-settings --update`, `install-cli`,
`setup-python`.

**The journal** (`migrate-names.json`) lives in the state folder of the **user's home, outside every folder that moves**
(a `hubconf` path under the user's state folder, not one built by hand; the watchdog carries an inline copy checked by a test, as `tests/test_name_pairs.py` checks `NAMES`), with each step's state and the old value of everything it rewrote, so an
interrupted run finds it whatever was moved when it stopped.

### 1. Preflight (dry run and `--apply` alike; any failure refuses with the reason)

- The checkout is clean, on main or a release, at a version that has this command.
- **No session is open**: no live session of any runtime in the checkout or any project (`.live` records, the
  runtimes' own session listings), no lease, no headless agent run, no MCP server of the platform's (`brunna mcp`).
- **No process works under a folder that moves or that the platform owns**: `hubconf.process_cwds()` must answer
  (None refuses, as the rebuild does) and show no process whose working directory is under the checkout, the instance,
  any workspace, `services_root`, `memory_copies` or `git_origin`, except the command itself and its ancestors (the
  owner's shell may sit in the checkout; it then gets a line saying to `cd` out afterwards, since its folder is a link
  until `--finish`).
- Every class to move has exactly one spelling present. Both present refuses with both paths, never merges, except
  the stray states `rename-brunna.md` already rules on: an old per-repo or workspace-level folder holding only caches
  (test runs, tier cache) beside the new one is deleted, since caches rebuild, and an old `refs/agent-hub/*` beside the
  same `refs/brunna/*` (written by the current spelling since the switch) is deleted. Anything else in both refuses.
- The target names don't exist, or are exactly what the journal of an interrupted run left.
- **The inventory**: every file that holds an old path or name, read from the instance (config, data, `.state`, the
  names only of secret files), the units, every project's `.claude/` and `.codex/` settings, the platform-owned repos'
  `.git/config` and the checkout's worktree `gitdir` files, the user-level files the platform knows (Claude Code's
  `settings.json`, `.claude.json`, `plugins/known_marketplaces.json`; Codex's `config.toml` and `hooks.json`), the
  wrappers, `services.tsv`, the registry, **every rules file whole** (each name in the adapters' `RULES_FILE_NAMES`,
  in the checkout, its worktrees and every project: lines outside the platform's block are the owner's), each repo's
  `.git/info/exclude`, and **every symlink's target** in the trees it scans (read with readlink, never followed). Each
  hit gets a class:
  - *moved* or *rewritten*: a platform setting, or a file the platform renders or owns;
  - *rebuilt*: a cache or a render, deleted and made again;
  - *owner's*: the owner's own files and the user-level files; shown as a diff, written only on a terminal yes;
  - *history* or *external*: kept (the list above);
  - *unknown*: refuses, with its path, so nothing is left pointing at a folder that moved.

  A secret's content is never read, so a secret that holds a path can't be found: the dry run says so and lists the
  secret files, for the owner to look at.
- Disk: the venv is rebuilt, not moved (its scripts hold absolute shebangs), so the new one needs its size free.

### 2. Stop

- Write the journal with the plan.
- Write the maintenance mark (a `hubconf` path in the user's state folder, outside every moving folder, with an expiry
  of an hour). **The watchdog keeps running**: it is the one unit left loaded, and in the release that ships this
  command it learns to read the mark: while it holds, a stopped scheduler is not alerted; past its expiry, the watchdog
  alerts that a migration was left half-done, naming the journal. The watchdog finds the instance (its settings and its
  alert channel's secret) through `.hub-home`, so the journal also records where the instance is at each moment, and
  the watchdog reads that as its fallback; step 3.4 makes the link before it rewrites the pointer. Its unit is
  re-rendered last, in step 5.
- Disable, then stop, every unit the platform owns except the watchdog (launchd: `launchctl disable` + `bootout`;
  systemd: disable and stop each `.timer` and its `.service`) and every project service and job unit it rendered, in
  that order. Units the platform didn't write are never touched; the inventory lists any of them that names an old
  path, for the owner.
- Take `scheduler.lock` (so a tick that started before the stop is waited for, with a bound of its own: ten minutes),
  and keep it through step 5. The lock is opened close-on-exec today, so across step 4's exec the fd is made
  inheritable and its number passed in the journal; the new process checks it still holds the lock before going on (any subprocess it runs that needs the lock gets the
  fd through `pass_fds`).
- **Wait for detached work.** The scheduler's background jobs and dispatch's triage, fork and route runs start in
  their own session (`setsid`), outlive their unit, release the tick's lock and run in `/`, so a working-directory
  check doesn't see them. The command waits until all of these are gone:
  - every live pid recorded in `.state/runs/*.json` (`pid_alive` and `still_ours`, as the scheduler checks them);
  - every process whose executable or argv names the old venv's interpreter or a script under the checkout;
  - every process holding a file open under a folder that moves (lsof over each tree, the bus database and its
    `-wal`/`-shm` included);
  - and the whole process check from the preflight, repeated.

  Past a bound (fifteen minutes) it names what still runs and rolls back the stop.

### 3. Move (each step journalled; each is a rename on the same file system, so it is reversible)

1. **Per-repo folders.** For each project, the old folder is renamed and its refs moved:
   - `.git/agent-hub` and each linked worktree's `.git/worktrees/<n>/agent-hub` are renamed to `brunna`;
   - `refs/agent-hub/*` move with `git update-ref` (create the new, delete the old), packed refs included.

   - the workspace-level `<workspace>/.agent-hub/` is renamed to `.brunna/`, and its line in `.git/info/exclude` is
     rewritten.

   This runs through `project_git` as the project (a new op), so the platform runs no git of its own in a project's
   repo. A project fenced off its git dir (`enforce.git: platform`) can't write under `.git` as itself, and the git
   broker's writer profile denies exactly this rename (its `<gitdir>/(agent-hub|brunna)` rule) and the broker is
   stopped anyway; so for such a project the op runs with **a profile generated for this one change** (the source and
   target names in that git dir, and its `refs/`, `packed-refs` and `logs/refs/` for the ref moves, nothing else),
   run as the project by the migrator itself. **No links are left for
   per-repo folders**: nothing outside the platform reads them, every platform process is stopped and re-rendered,
   and a fenced git dir must never hold a link. The lock `agent-hub-op.lock` is not touched. The platform's own repos
   (memory bare repos, memory copies, its checkout) are done directly.
2. **The bus folder and the evals folder**: rename each, then set `bus_dir` and `evals_dir` to the new paths.
3. **The settings file**: rename `hub.json` to `brunna.json` in the config repo (`git mv`, committed by
   `commit-hub-files.sh` as every scripted config write is), together with the rewritten path values. **No link is
   left at `hub.json`**: nothing outside the platform reaches the settings file except through `config_path()`, and a
   link would make `resolve_both` see both spellings, which the config check refuses.
4. **The instance folder**: rename `~/.agent-hub` to `~/.brunna`, make the link at the old path at once, journal
   it, then rewrite `.hub-home` (so at no moment is there no way to the instance from the pointer).
5. **The checkout** (only with the owner's yes, see "Decisions"):
   - rename the checkout to its new name, make the link at the old path at once and journal it (the migrator's lazy
     imports and the `brunna` wrapper an owner would use to resume still point there). The new name replaces the old
     product name in the folder's basename only when the basename is exactly the old name (`agent-hub`), in the same
     parent; any other folder name is the owner's and is kept, never a fixed path;
   - `git worktree repair <each worktree's new path>`, so both sides are rewritten: each worktree's `.git` file and
     the main repo's `gitdir` files (repair with no arguments rewrites only the first, and through the link nothing
     would look broken until `--finish`);
   - `runtime_ports.folder_moved` for the checkout and every worktree: the coding agents' records of each folder.
     Claude Code's adapter moves `~/.claude/projects` records today; this release adds its `.claude.json` per-folder
     entry (trust, worktree state); `.claude.json` is a user-level file, so that move is in the owner's class and
     asked on its own terminal yes, as each user-level file is. Codex keeps a per-folder trust entry in its `config.toml` (`[projects."<path>"]`,
     which its adapter already reads and writes for the owner's `--trust`); its adapter gains a `folder_moved` that
     moves it, and since that file is user-level, the move is in the owner's class (a terminal yes).
6. **The checkout's origin** (only with the owner's yes): rename the bare repo, then `git remote set-url origin`.
7. **The venv**: build a new one at a temporary sibling of the new path, running `setup-python` with
   `BRUNNA_PYTHON` set to it and `AGENT_HUB_PYTHON` unset (otherwise it picks the existing old venv, and `names.env`
   reads the old spelling first), check it with `setup-python --check`, then rename it into place. `bin/py` prefers
   the new venv as soon as its interpreter exists, so a half-built one must never sit at the new path; and until the
   journal marks this step done, `--resume` and `--rollback` pin the old venv through `BRUNNA_PYTHON`. The old one
   stays until `--finish`. On Linux, the platform's AppArmor profile is attached to the realpath of the venv's
   interpreter: the preflight compares the two interpreters' realpaths and, if they differ, prints the owner's sudo
   command to update the profile, and `--verify` checks it.

Each moved folder except the settings file, the venv and the per-repo folders is left as a **link to its new place** until `--finish`, as
`rename-project.sh` does, for whatever the inventory couldn't see: a coding agent's app that keeps a session's folder as
it started, the remote machine's scripts, the owner's shell. A link is a safety net, not a way to keep running on old
names: the verification below must pass without following any of them.

### 4. Re-render, from a fresh process

The migrating process was started on the old checkout and venv: its `sys.executable` is the old venv's interpreter, and
`hubconf`'s import-time paths (`ROOT`, `MAIN`, `POINTER`, `STATE`, `LOGS`, `SHARED`, `BUS_DIR`) are the old ones. So
after step 3 it **execs `<new checkout>/bin/brunna migrate-names --resume`** (`bin/brunna` is the shell entry point;
it starts `bin/agenthub` on `bin/py`), and steps 4 and 5 run in that process, on the new venv and the new paths.
**Step 4 writes and never loads**: the renderers run in a write-only mode (unit files, settings, hooks written; no
`bootstrap`, no `systemctl enable --now`), so no unit starts before step 5. Then:

- `install-cli`: the `brunna` wrapper points at the new checkout; the `agenthub` wrapper is removed.
- Units of the other spelling (an old `local.agent-hub-*` label left on some instance) are removed by the migrator
  itself: `init --scheduler-only` skips that removal while the scheduler lock is held, and matches only units naming
  the current checkout.
- `init --scheduler-only` and `config apply`: units, project settings (sandbox paths, hooks), git hooks, rendered
  sandbox profiles. Every unit gets the new venv's interpreter, since `hubconf.launch()` is now that one.
- The config repo's `core.hooksPath` is set to the new checkout's `githooks/config` (today `init` sets it when it
  creates or adopts the config repo, and nothing else does), and every platform-owned repo's `.git/config` from the
  inventory is rewritten.
- Every link from the inventory whose target is under a moved folder is re-pointed at the new path (the hub's
  `.logs/hubbus.log`, `.state/status/reflect`, each hub worktree's `.agent-memory` and rules-file links).
- `sync-local-setup` for every project: rules-file blocks (the marker and the paths), `.agent-memory` links.
- **The owner's class**, each on its own terminal yes, as AGENTS.md requires for user-level settings:
  - `user-settings --update` for each runtime with platform hooks (as `brunna upgrade` already asks);
  - the mod's folder marketplace path in the user settings and in `known_marketplaces.json`;
  - the MCP registration, re-registered as `brunna` (`init --register-mcp`);
  - `services.tsv`, the owner's `run:` lines and shell lines, and the lines outside the platform's block in every
    rules file (an import of the instance's `AGENTS.local.md`: the coding agent drops an import it can't resolve
    without a word), shown as a diff (registry changes go through the config pipeline).

  Anything refused keeps pointing at a link, and `--verify` says so; `--finish` refuses while it does.

### 5. Start and verify

- Enable and load the units explicitly (launchd: `launchctl enable`, then bootstrap; systemd: `systemctl --user
  enable --now`), re-render the watchdog's unit, release `scheduler.lock`, clear the maintenance mark,
  wait for one scheduler tick and the services' health checks.
- `doctor`, then `--verify`: the inventory run again, now required to find no *moved*, *rewritten*, *rebuilt* or
  *owner's* hit (history and external ones are expected), no unit or rendered command naming the old venv's
  interpreter, no worktree `gitdir` naming the old checkout, no symlink whose target names an old path, without
  following links; plus the bus opened at its new path with the open letters still there. A pass writes **the
  migrated stamp** (a `hubconf` path in `.state`: the release and the time), which is what later releases check
  cheaply instead of running the inventory again. A failure says what is left; the journal stays at "verify" and the command
  can be run again.

### `--rollback` and `--resume`

Both first repair the way to the instance and the checkout from the journal (the link at the old path, or
`.hub-home`, whichever a crash in step 3.4 or 3.5 left missing) **before importing `hubconf`**, whose paths are read at
import. When the journal shows step 5 has started the units, both first **redo step 2** (the mark, disable and stop,
the scheduler lock, the wait for detached work) and only then apply the preflight's process check, which would
otherwise refuse on the platform's own running processes; a failed `--verify` is the main case for `--rollback`.

`--rollback` always runs on the old checkout and the old venv: whichever wrapper started it, it re-execs
`<old checkout>/bin/brunna migrate-names --rollback` with `BRUNNA_PYTHON` pinned to the old venv before doing
anything, so it never runs on the venv it is about to delete. `--resume` continues from the first unfinished step, finding the journal in its fixed place. `--rollback` reverses
the done steps in reverse order (each was a rename, a rewritten value with its old value in the journal, or a render
that the old names render back), deletes the new venv (`bin/py` prefers it when both exist), re-renders from a process
on the old checkout and venv, and enables and starts the units. Both run under the same preflight as `--apply`.

### `--finish`

The owner runs it after a verified migration, when nothing has needed a link for a while (the command suggests a
week). It refuses while `--verify` fails, or while a process that started before the migration and names an old path
in its argv or executable still runs (lsof reports resolved paths and access times aren't updated through a link, so
whether a link was followed can't be told; the command says so instead of claiming it). It removes the links and the
old venv, then runs `--verify` again.

### Backups

A restic repository groups snapshots by host and paths, so after the move new snapshots form a new group. Retention
(`--keep-daily` and the rest) counts the days that have snapshots, so a group that gets no new ones keeps its whole
retention for good. The fix is to stop grouping by paths on a migrated instance: from release 1, `backup.py`'s
retention runs with `--group-by host,tags` (every snapshot is already tagged `nightly`), which puts the old and new
snapshots in one group, but only once this instance's migration is verified or finished (the journal's status) or the
migrated stamp is written. Every other instance keeps restic's default grouping, so an owner who hasn't migrated sees
no change in which snapshots are kept. That `forget --prune` can't be undone, so the first run after a migration waits
until `--finish`; until then the old group is simply kept. With the backup module off, nothing is needed.

## Release

**The command** ships in one release: `migrate-names`, the `project_git` op, the watchdog's maintenance mark, Claude
Code's `.claude.json` move and Codex's trust-entry move in `folder_moved`, the write-only mode of the renderers, the
migrated stamp, `backup.py`'s `--group-by host,tags` on a migrated instance, and **the platform's own registry entry moved to `BRUNNA_*`** (its
lint tier's `run:` line and its tiers' tier-cache variable). Nothing changes on an instance until the owner runs the
command. Proof: a test builds a v0.7 instance with old names in a fake HOME (projects, one sandboxed and one fenced off
its git dir, open letters, a registrar task, today's scheduler state, stand-in units including a timer pair, a lease
service, linked worktrees with their own platform folders, a workspace-level platform folder, links into moved
folders, a rules file importing from the instance, a coding agent's records of the checkout, a config repo with its
hooks path), runs the migration, and checks `--verify` plus: every open letter is read at the new bus path, the task
is still bound, no daily job runs twice, exactly one scheduler unit, the sandboxed project's outbox is where its
re-rendered sandbox lets it write, no unit names the old venv. The same test stops at each step (inside 3.4 and 3.7
included, and after step 5 started the units with `--verify` failing) and runs `--resume`, and `--rollback`, from
there.

`init` writes the migrated stamp on a fresh install, and `doctor` runs the inventory once on an instance with no stamp
and writes it on a pass, so a clean instance has one without ever migrating.

## Files the platform doesn't own: the contract

The single source of truth for how the migration treats a file it changes but doesn't own: the user-level settings of
the coding agents (`runtime_ports.settings_files()`, with Claude Code's `~/.claude.json` and Codex's `config.toml`, the
MCP registrations included), the owner's files (config, and the rules files' lines outside the platform's block), and
the projects' own files in the coding agents' folders. One list of them (`migrate_names.unowned_files`) serves the
preflight, the forward run, the rollback and the look after it. The folders, the bus, the repos and the units follow
the rest of this design, not this section.

1. **A private copy, taken once.** Before the migration first writes such a file (or runs a step that may write it:
   `user-settings --update`, the per-folder entries' move, `claude mcp`), it copies the file's bytes into
   `migrate-names-files/` beside the journal (the folder 0700, each copy 0600, named by a hash of the file's path) and
   journals the file: its kind, the copy's name, the hash of the original, the hash it last wrote, the path pairs it
   applied. The journal never holds a file's text, and is itself 0600. A `--resume` takes no copy again: later writes
   only move the "last written" hash.
2. **What the migration last wrote.** For a file it writes itself, the hash it is about to write is recorded (an intent,
   in the copies folder) before the write, so a stop between the write and the journal still counts as its own. Each
   write adds one; they are kept until the journal has taken the hash the step left (saved), then cleared. A file the
   migration makes (none there at its first touch) gets an empty marker in place of a copy, so its writes record
   intents too. The platform's own child (`user-settings --update --every-runtime`) records its intents the same way,
   only when the migration runs it (a variable `_hub` sets): the owner's own run of the same command, after a rollback
   that left something, records none. The hash a step leaves is taken as the migration's own only when it is the one
   the journal had or one of its intents; any other is **changed by someone else**, and stays so: the migration never
   takes an unknown hash for its own. The coding agent's own command (`claude mcp`) records no intent, so a file it
   changes (its hash after the command differs from before) is marked changed: a rollback turns its paths back in
   place, with a note. A file found at neither the original, the last written nor an intent when a later step comes
   to it is marked changed too.
3. **Rollback, per file.**
   - (0) It hashes to the original: clean (restored already, or never written).
   - (a) It hashes to what the migration last wrote (or an intent), and was never marked changed: the private copy is
     written back byte for byte, in the mode the file had, and its hash checked against the original. Equal is clean;
     not equal is left. Just before the write the file is read again: changed since the look, it is looked at again
     (never the copy written over a change). A file the migration made is removed.
   - (b) Anything else (changed since, by the owner or by an app such as Claude Code, which writes `~/.claude.json` as
     it runs): the file is marked changed (saved) first, so that a rollback stopped after the turn-back, whose write
     records an intent like any other, never takes it for the migration's own; then the new paths the migration applied
     to it are turned back in place, its bytes, line endings and encoding otherwise kept (a user-level or tool file
     through the same guarded rewrite as forward: a key or table it would make twice, a file that keeps changing, is
     left; an owner's file read again before its write too), and it is reported as a **note**. In a config file the
     variables' new spelling stays (the platform reads both), and the note says so. An owner's file whose original
     already named a new path isn't turned back blindly: it is left, named; so is an owner's file whose copy is gone.
     Either is done once it names no new path (the owner put it right by hand). The old command's wrapper isn't turned
     back in place: left while another file is there, and written from its copy, in its mode, once its place is empty.
   - (c) The file is a link or gone, or (a) finds its copy gone: left.
   Whatever is left is marked changed (saved): a later write that records an intent (the owner's own command, say)
   never makes it the migration's again, so the look again turns its paths back in place (b) and never writes the
   pre-migration copy over what the owner put there.
   Then the platform's own render runs from the old checkout (`user-settings --update --every-runtime`,
   `sync-local-setup`, `config apply`): what the platform writes in these files is made again, never reversed as text.
   A plain `user-settings --update` (the runtimes' `user_refresh`) writing a file whole writes CRLF only when every
   line of the file ends so (`user_file.line_end`); a file of mixed line ends comes out LF.
   The MCP server is registered again under the old name in the form the owner had (the wrapper under its name, or the
   checkout's script), only where it isn't there already.
4. **Notes and left.** A note is information: the rollback still ends `rolled-back`, exit 0, and prints it. Left is what
   the rollback needed to do and couldn't: `rolled-back-except`, exit 2. `leftovers()`, the look `--rollback` and
   `--verify` take again after one, keeps the same rule by writing only through the same per-file step on each file
   still journalled, where it is now: what can be put back now is (so the look again may write), the notes it finds
   are printed and kept, and what is still left stays on the list. An owner's config file it writes is committed in
   the config repo and `config apply` renders from it, as the rollback does: each is journalled (`recheck_cfg`, saved)
   before it may be written, and a look that finds the list not empty (one stopped between a write and its commit)
   commits and applies it first; then the list is cleared. A file that is gone stays left until it is there again. A
   user-level file that names a new path only as the coding agent's per-folder entries keyed under the new checkout
   (`~/.claude.json`'s entries of sessions opened there after the migration: `folder_moved` from the new checkout to
   the old lists them) gives a note, not left: those entries stay under that path; any other new path in it is left.
   The rollback's own list is that look's: a reason of its first pass that the look in the same run finds put right
   isn't kept. A project whose setup couldn't be rendered (which the look can't find) has `sync-local-setup` run again
   by the look, and only the projects it still fails for stay left.
   `--apply` after `rolled-back-except` is refused until `--verify` turns it into `rolled-back`; a new `--apply` starts
   with an empty copies folder (nothing of an earlier run's, a copy or an intent, is taken for its own).
5. **The preflight refuses, by name, before anything stops or moves**: a user-level file, an owner's config file or a
   project's tool file that is a link (the platform's own links to rules files are links it re-points, not files); a
   file the migration would scan that can't be read; one that isn't UTF-8 text and names an old path in its bytes (as
   UTF-8, UTF-16LE or UTF-16BE: a UTF-16 file, which UTF-8 text with NULs in it may also be), which it could neither
   change nor check (one that names none, a `.DS_Store`, isn't the migration's and is passed over; UTF-8 text with a NUL
   in it is text); any MCP registration under the old name, in any scope (a folder's own, a project's `.mcp.json`),
   that isn't exactly the platform's own: user scope, the old command's wrapper or the checkout's `bin/py` and script,
   then `mcp`, plain text words, no variable at all (an empty `env`, which `claude mcp add` writes, is none), no folder,
   and no key beyond the command and arguments (Codex's `env_vars`, `enabled`, `startup_timeout_sec`,
   `enabled_tools`…; Claude Code's `type: stdio` is its own default). The adapters say which (`env`, `plain`,
   `other_keys`), named by runtime and server, never by its words. The migration reads registrations with its own
   reader, `runtime_ports.mcp_registrations_everywhere(folders)`, never the ordinary one the nightly
   `check-direct-mcp` uses (`mcp_registrations`, unchanged: the user's own settings and the folders it names). Per
   runtime it gives the records and each file it couldn't read (`{file, why, scope}`, scope `user` when the file
   holds the user's own servers), every scope a session may load: Claude Code's user and local entries and the
   `.mcp.json` of the checkout, of each workspace, of the linked worktrees of both, and of every folder above them up
   to and including HOME; Codex's user servers, its profiles' (scope `profile`, the profile's name in its own key,
   no folder), and the `.codex/config.toml` of each folder its config trusts (inside a workspace or not) and of those
   folders (scope `project`). A profile's or a folder's registration under the old name is refused (not the user's);
   each file that can't be read is refused by runtime and file. Wherever the migration reads registrations later
   (the forward move, the tool's commands, the rollback, the look again, the inventory), a runtime whose user
   settings can't be read is never taken for one with nothing registered: forward it is said "can't be read" and
   nothing is run; back, a runtime the migration moved is left by name (kept in the journal), so the rollback can't
   end `rolled-back` over it; the inventory holds it as unknown, which `--verify` doesn't pass. And, as before, a
   user-level or tool file that names a new path already. Nothing of a registration's words is journalled but which
   of those forms it had; the forward move reads the registration again and checks the same record whole
   (variables, folder, other keys, plain words) before it moves it, matched against the checkout's old path or its
   new one (the per-folder entries' step may have rewritten the file first); one that fails by then is left, never
   moved as a guessed form. A write meets a link it wasn't refused for (one made since) and refuses it.
   A worktree's tool file that is a link to the main checkout's file of the same name (`worktree-memory.sh` links a
   worktree's `.claude/settings.local.json` so) isn't refused, only when the main checkout's tool folder is a real
   folder (no link) and the file it names is one the list holds from there (a file, no link): it is handled there,
   and the migration never writes through the link. A link anywhere else, to a file of another name, or to a main
   file that isn't listed, is refused; so is a coding agent's folder that is itself a link, by name. The render
   re-points the platform's links in the linked worktrees' tool folders (as in their tops: `link_folders`) whose
   target names a moved folder (a worktree of the checkout links the checkout's own settings file), each journalled
   with the target it had before it changes; the render back points it at the old path again, and the inventory
   reads the same folders, so `--verify` finds one left and none dangles after `--finish`.
6. **The old command's wrapper** (`~/.local/bin/<old name>`): the render removes it only when `upgrade.own_wrapper` says
   it is install-cli's; any other file there, a link included, is refused by name in the preflight. It is copied before
   it goes, with its mode. The render back writes it from the copy, byte for byte and in that mode, **after** the old
   checkout's `install-cli` has run: install-cli rewrites an old-name wrapper it finds in its own words (and 0755), and
   the copy wins, since the rollback promises the file as it was and the copy is a wrapper of the platform's already
   (it writes over install-cli's, never over a file of someone else's that is there by then, which is left). The
   wrapper in the platform's own folder for services (`hubconf.cli_folder()`) is the platform's: removed and written
   back the same way, without the check.
7. `--finish` deletes the copies; so does a rollback, or a look again, that ends `rolled-back`. One that ends
   `rolled-back-except` keeps them for its look again.

## As built (12-08)

Where the build differs from the text above, and why:

- **Refs and the fenced git dir (3.1).** Refs move by file operations (`bin/repo_names.py`: loose refs renamed, the
  `packed-refs` file rewritten whole, the reflogs moved), not by `git update-ref`, which would run a repo's
  reference-transaction hook. For a project fenced off its git dir (`enforce.git: platform`), the git-dir part is moved
  by the migrator itself (no git, no project code, so no one-off profile, which would have been macOS only); the
  workspace part runs as the project (`project_git.rename_platform_dirs`, the `rename-platform-dirs` op).
- **A new folder that holds only caches gives way.** A fenced project gets `<workspace>/.brunna/tmp` from the renderers
  since the switch, so both spellings are there on a real instance. When the new-spelling folder holds only caches
  (`tmp` and `test` at the workspace level, `cache`, `test-output`, `tmp` in a git dir), it is deleted and the old one
  renamed into its place; anything else in both still refuses, save a fenced project's workspace folder: its live one
  is the new spelling's (`policy.platform_dir`), so an old one beside it holding more than caches is stale, even when the live one holds only caches. It is left
  where it is and said, and the inventory classes it *foreign* (left for the owner to look at, named by `--verify`
  until it is deleted), instead of refusing the whole migration.
- **The settings (3.2, 3.3).** The bus and evals steps rename their folder and rewrite that one value; the settings step
  renames the file (through `commit-hub-files.sh`); each later step that moves a folder (the instance, the checkout,
  the origin) rewrites the values under it right after the move. The render step commits the result. The original text
  is journalled before the first rewrite, but `--rollback` doesn't put it back: it turns the moved paths back in the
  file as it is then (a model `schedulectl` set meanwhile stays), as a new commit.
- **Units.** The write-only mode is the variable `UNITS_WRITE_ONLY` (`hubconf.units_write_only()`), read by
  render-services, `systemd_units` and init's core-unit install; the migrator stops and starts units itself
  (`migrate_names.Units`). Under a HOME that isn't the account's, the migrator only records what it would stop and start
  (`units-simulated.json` in the user state folder) and doesn't wait for a tick: no test ever reaches the account's
  units. A unit of the other spelling is removed in step 4 (its file and its load), never started, and `--rollback`
  doesn't bring it back (it was a second scheduler). A failed `registry check --rebuild`, `init --scheduler-only` or
  `config apply` refuses, so the render stays undone; `--verify` also requires every unit stopped in step 2 to be
  there again. A stop that can't finish (a tick or detached work past its bound) starts the units again and marks the
  migration rolled back, since nothing has moved; a `--rollback` whose stop can't finish starts them again too, on the
  layout as it is (the links keep the old paths working), and can be run again.
- **The re-render (4)** also rebuilds the registry's index (`registry.py check --rebuild`), which names the config
  folder it was built from and otherwise refuses every `config apply` after the instance moved.
- **The inventory reads what it can't pass over.** A file is read whole whatever its size (one that isn't UTF-8 text
  isn't a text the platform writes, and is a hit only when its bytes name an old path: the contract, 5), a link is read through to its file, and a link to nothing or a
  file that can't be read is a hit of its own ("not read"), never skipped; so are a project's git hooks the
  project's job couldn't read. A project's linked worktrees are looked at
  like its main checkout: the coding agents' settings folders, the rules files, the links at the top. A move the owner
  declined (the checkout, the origin) is written into the migrated stamp (`kept_paths`), and `layout()` doesn't plan
  it again: after `--finish`, `--verify`, doctor and `--apply` work from the instance alone.
- **The inventory.** The texts rendered for a runtime's sessions (`.state/rendered-settings/sessions/<project>.<runtime>/
  <sha>.txt`) are history: the record a session that started under one is checked against. The sandbox policy denies
  every entry under `git_origin` by name, the link at the origin's old path included, and that deny is wanted, so
  `--verify` doesn't count the origin's old path while its link stands; `--finish` removes the links, runs `config
  apply`, then verifies. The old venv isn't counted until `--finish` either. Doctor's quick look reads neither the
  user-level files nor the projects' hooks and runs no git (the origin's URL is read from `.git/config`).
- **The owner's class (4)** asks, each on its own terminal yes: the coding agents' per-folder entries (Claude Code's
  `.claude.json`, Codex's trust) through `runtime_ports.folder_moved(..., user_files=True)`; the user-level settings
  through `user-settings --update`, plus any other old path in those files (a folder marketplace) rewritten in place,
  named by file and line only; and each of the owner's own files (config, the lines outside the platform's block of
  every rules file) shown as a diff, with the old variable spellings in config files moved to `BRUNNA_*`. An MCP
  server registered under the old name is registered again under the new one on its own yes, with the tool's own
  commands (`init --register-mcp`'s and `uninstall`'s templates: the new one added first, then the old one removed;
  a rollback puts back only what it moved); a no, or a tool whose command isn't there, leaves it for `--verify` to name.
- **The Linux AppArmor check.** The profile is found under either name (`<product>-userns`, the old file name
  included, since what AppArmor matches is the attached path, not the file's name). Where the restriction is on and a
  profile is installed for another path than the new interpreter's realpath, the dry run and `--apply` print the
  owner's command, and `--verify` counts it (as *unknown*) until it is run. No profile at all is doctor's to say, as
  before the migration.
- **`--resume` and `--rollback`.** `migrate_paths.boot` runs in `bin/agenthub` before hubconf is imported: it repairs
  the link and the pointer from the journal and re-execs onto the right checkout and venv (the old venv for
  `--rollback` and for `--resume` before step 3.7; the new ones after). A resume that doesn't hold the scheduler lock
  (its process died) stops again first; one handed the lock across the exec goes on. `--rollback` undoes the steps that
  need the platform's code (the owner's files, the settings, evals, bus, the repos) where everything is at that moment,
  then the moves by plain renames, then execs the old checkout on the old venv to render back and start. Neither
  re-runs the fresh preflight (the plan is the journal's); both check for open sessions, and the stop waits for every
  process as in step 2.
- **`--resume`, `--rollback`, `--finish` and `--verify`** refuse in a session, a sandbox or a linked worktree, as the
  dry run and `--apply` do. `--verify` and `--finish` refuse on a journal whose step 5 isn't done (`--resume` first):
  a migration verified with its units still stopped would let `--finish` remove the links under it.
- **One run at a time.** Every writing mode holds an exclusive flock on `~/.local/state/brunna/migrate-names.lock`
  for its whole run; its fd crosses the exec as the scheduler lock's does (named in the journal, taken over only when
  in the new process it is that file). The scheduler lock is taken *before* the units are stopped, so a tick that runs
  ends its job instead of being stopped under it.
- **Path overrides.** The preflight refuses while any spelling of `ROOT`, `HOME`, `CONFIG`, `STATE` or `EVALS` is set
  in the environment: the plan is made from the usual places. (`PYTHON` is the migration's own pin.)
- **The settings step** is made again from where any stop left it: the old text journalled first, the new file
  written from it if missing, the old one removed if still there, and both names committed (a deletion not yet
  committed included).
- **Linked worktrees' pointers** (the admin dir's `gitdir`, the top's `.git` file) are rewritten by the migrator
  after `git worktree repair`: a git that still reaches the old path through its link (Linux's) leaves them.
- **The units' start** records what failed in the journal, and `--verify` asks the service manager (`launchctl
  print`; systemd's `ActiveState`/`UnitFileState`) whether each stopped unit is loaded again, not only that its file
  is there.
- **The owner's class, more.** A user-level file that holds the per-folder entries is rewritten without the
  checkout's pair (the per-folder question is its own, and a no holds); no rewrite is written that would make a JSON
  key or a TOML table twice, and a file the coding agent's app writes meanwhile is read again. A config file the
  owner let change (a registry `run:` line, `services.tsv`) is rendered again (`config apply`) before the start.
  A sandboxed project's repo is never run in as the owner: `sync-local-setup` runs only for the others; a sandboxed
  one gets its rules files' platform block rewritten as text, and its own next session runs `sync-local-setup` inside
  its sandbox.
- **The rollback after the render.** The pairs (old place, new place) are journalled when `--rollback` begins
  (`rollback_pairs`): undoing the moves takes them out of `done`, and the render back, the links, the repos' configs
  (each at its old place again), the rules blocks and the user-level files are turned back by those. An owner's file
  is put back as it was only when it is still exactly what the migration wrote (its hash is journalled); one changed
  since gets the moved paths turned back in its current text, shown as a diff and written on its own yes. The migrated
  stamp is deleted before the units start again, and `--apply` doesn't take a stamp for a migration while any folder
  still has to move (a stamp a rollback from before this left). Doctor writes no stamp while a migration is open and
  says so, with `--resume` and `--rollback`. The pairs are made again from `done` whenever no rollback has begun, and
  every way a rollback is given up (its stop refused) drops them with it; `--resume` drops what an abandoned one left;
  open sessions refuse a rollback before anything of it is journalled, so a refused one leaves `--resume` open.
- **A rollback whose stop is refused starts the units again only on a layout they can run on**: the forward run's,
  with no step of it left half done (`doing` other than stop: a folder moved but its settings not yet) and nothing
  undone by a rollback (`rollback_undone`, each undo journalled before it acts). Otherwise the platform stays
  stopped with the maintenance mark, and the refusal says what state it is in and to run `--rollback` again once what
  runs has ended; a rollback that has undone something stays begun (it goes on from there), one that hasn't is given
  up, so `--resume` stays open too: a unit started there would make a fresh bus where the settings point
  while the real one sits at the other path. Before its render the rollback counts the bus's events against the
  count journalled when the migration began (`bus_events`); fewer, or no bus, is a refusal that names both paths,
  never "rolled back".
- **The config repo's `core.hooksPath`**: the repo's own value (`--local`, never a global one) before the render
  (whose `init` sets it too), or that it had none, is journalled when the render begins (`rewrites.hooks_path`), and
  the rollback's render puts exactly that back (or unsets it), the entry kept so a render run again restores it
  again.
- **The maintenance mark is written again at each step and each undo**, so a run longer than its hour (a slow venv
  build) isn't taken by the watchdog for one left half done.
- **Every undo is what the forward run journalled, nothing more.**
  - *The repos (3.1).* `repo_names.move` returns a record of what it moved: each folder by its place (`git:<path in the
    git dir>`, `top`, `wt:<admin name>`, the same whatever the spelling or wherever the repo now is), each ref (moved,
    or dropped as the same in both spellings), the exclude file before and after. The forward run journals the plan's
    record before it moves and the result after (`repos_moved`, one per repo, merged when a step runs again); the
    rollback passes that record (`--only`) and moves exactly it back: a folder or ref that was in the new spelling
    before the migration (most projects on a v0.7 instance have only `.git/brunna`; a fenced project's live
    `<workspace>/.brunna`) is never touched, a dropped ref is written again in the old spelling, and the exclude file
    is put back only when it is still as the move left it. A repo with no record isn't touched at all.
  - *The coding agents' records* of the checkout's folders: the forward run journals each folder whose records it
    moved (`records_moved`); the rollback moves those back, and only those. Records made under the new checkout
    after the migration (a worktree made there since, its sessions) were never journalled and stay under their new
    paths, which no folder has after the rollback: orphaned, not lost; the rollback says so.
  - *The owner's class* when rolling back: by the contract above ("Files the platform doesn't own"), file by file
    from the private copies, then the platform's own render from the old checkout (`user-settings --update
    --every-runtime`, whose check, every runtime's hooks current and trusted, keeps the step on the list until it
    passes). The forward run's `user-settings --update` is journalled as begun before it runs and done only once it
    exits 0 and the hooks are current and trusted, so a `--resume` after a stop inside it runs it again without asking.
    The MCP registration only for the runtimes the forward run moved (`owners.mcp`, journalled before the act) that
    are registered under the new name now; a runtime registered under the new name before the migration is never
    touched, and each runtime leaves the journal only once its own registration is back.
  - The other undos rename a folder from its new path, which the preflight refused to find there before the
    migration (so whatever is there is the migration's), or rewrite links, configs and rules blocks by the journalled
    pairs, whose new paths nothing named before the migration either. The bus and the evals folder go back only to an
    old path that is free (or a link to the moved folder, which gives way): something made there since is a refusal
    that names both paths, checked right after the stop, before anything is undone, so the refusal changes nothing
    (the settings would otherwise already name the occupied path).
- **A rollback never says "rolled back" over what it left.** What its first part left (an owner's file it was told
  no for, `rollback_left`), what its render left, a coding agent's records of the checkout it couldn't move back and
  a unit that didn't start go into one list; with anything on it the status is `rolled-back-except` and the run ends
  with "rolled back, except" and the list, exit 2 (as a failed `--verify`). The list is what was said and
  passed over together with the look `--verify` and `--rollback` then take again on the instance as it is (below).
  Nothing found moves the status to `rolled-back`; otherwise the new list is said, exit 2. Doctor's names row says
  what is left while it is. The instance runs on the old names again, so no migration counts as open
  (`migrate_paths.CLOSED`).
- **A refusal before the rollback's render names the command to run again by its path**, the old checkout's
  `bin/<cli> migrate-names --rollback` (the move's link keeps it working before the checkout is back; the bare name
  may not be on PATH then).
- **Every act is journalled before it is done**, and undoing one that didn't happen does nothing: the units to stop,
  each repo's planned record, the private copy of each file the platform doesn't own (the wrappers among them), the coding agents' records of the
  checkout (`records_moved`) and each of the owner's class's answers (the per-folder entries, the user settings, the
  MCP registration) are saved before the act, so an interruption inside it (Ctrl-C at the next question) leaves what
  the rollback has to undo. The undos look before they act (a folder renamed only from where the move would have put
  it, a record moved only if it is there). The settings step makes the new file from the old one as it is when the
  step runs (the step never changes the old one), never from a copy taken at an earlier step, so an edit the owner
  made between a stop and `--resume` (`schedulectl set-model`) is kept; a step run again after an abandoned rollback
  starts from the file as it is then too. `--finish` journals `finishing`
  before it removes the links and the old venv: from there `--rollback` refuses and `--finish` again goes on, its
  first verify skipped.
- **Every platform module is imported when the command starts**: a step renames the running checkout away from under
  the process (the checkout's own step; an interrupted `--rollback` run again), after which nothing can be imported
  from it (`tests/test_migrate_names_units.py` checks no function imports one).
- **A coding agent's settings file that can't be read** (an unparsable `.claude.json` or Codex `config.toml`) doesn't
  stop the run half-way: `runtime_ports.folder_moved(..., errors=)` collects it per runtime. The dry run and `--apply`
  refuse on it up front (the checkout's entries are looked at in the preflight), and after the move it is left and
  `--verify` names it until the file is put right.
- **The units the owner had stopped.** The first stop asks the service manager about each unit before stopping it;
  one not loaded is journalled (`units_off`) and neither stopped nor started again, by the start or by a rollback (in
  either spelling). Only the first: a later stop (a `--resume`, a `--rollback`) finds labels the write-only render
  wrote and nothing loaded yet, which are the platform's and are started. The test-only simulated manager keeps
  state as one does: every unit file there when the migration first looks is loaded, one written later isn't until it
  is started. `--verify` asks about every unit of the platform's there now, the watchdog included, not only those step
  2 stopped, and a failed start of the watchdog counts as any other.
- **The user-level hooks are looked at wherever they are installed**, not only for the runtimes in use.
  `settings_files()`, the MCP registrations and the coding agents' records already cover every runtime the platform
  knows; `user-settings --update` and `runtime_ports.user_hooks_behind()` covered only `installed()`, so a runtime's
  hooks the owner installed and no longer uses (Codex's) were rewritten by the migration but neither updated nor
  trusted again. `user_hooks_behind()` now goes over every runtime with `user_refresh`, and each such adapter declares
  `user_untrusted()` (Claude Code's says `None`: it has no trust step). The migration runs `user-settings --update
  --every-runtime`, a mode only `migrate-names` uses; `brunna upgrade`'s `--update` is as it was. The preflight
  refuses while any of them is behind or untrusted, naming it, so the hashes after are taken over a clean start; and
  a user-level settings file that already names a new path is refused with the file and the entries (at most 8,
  paths only), saying the platform doesn't clear them.
- **A rollback's end, `--verify` and `--rollback` on `rolled-back-except` take one look** (`leftovers`), so every
  kind on the list is one the look finds again, and a look with nothing changed finds it still:
  - the user-level files (every runtime's `settings_files()`) and the owner's files at their old paths (the journal
    keys them by the new, so they are mapped back), for a new path;
  - the MCP server still under the new name where the migration moved it; the hooks of every runtime, current and
    trusted;
  - the coding agents' records of the checkout, moved back again (`folder_moved(new, old)` over `records_moved`) and
    kept on the list while that fails (`records_left`);
  - what the platform renders and writes, as `--verify` looks at the forward render: `names_inventory.scan(...,
    back=<the new paths' needles>)` reads the same files (the checkout's and its worktrees' configs and links, the
    rules blocks, the rendered state, the units, the wrappers, the projects' tool settings, rules blocks, links and
    hooks) where the rollback put them back, without the forward run's own rules (folders and refs still to move, the
    old command's wrapper, the owner's files) and keeping only the platform's classes. Before this, a failed
    `sync-local-setup` in the render back was said and dropped, and nothing looked at the render back at all;
  - the units, by the check `--verify` makes (`units_not_running`: one stopped for the migration not there again in
    either spelling, one there not running, one whose start failed). The rollback's end and its look again had only
    the second.

  A file the contract journalled is looked at by its record (still left while it is a link, or names a new path); the
  user-level files need no record for that: the preflight refused a migration while any of them named a new path. A
  file that couldn't be read (a rules file, a project's hooks) is `unknown` in the back scan, as it blocks forward,
  never dropped with the owner's class.

  A rollback refused at the folder check with nothing undone is given up (`abandon_rollback`) and says `--resume`
  is open; on a layout the units run on (the forward run complete, or stopped between steps) the units the stop has
  just stopped are started again first (`undo_stop`), since a `--resume` of a finished migration only verifies. On a
  step left half done they stay stopped, as for a refused stop. Doctor's names row says when the journal can't be
  read.
- **The projects' own files in the coding agents' folders.** Only a file the platform renders whole for that project
  is rebuilt: a sandboxed project's Claude Code `settings.local.json` (render-project-settings writes it whole and keeps
  anything else that was in it aside in its saved copies) and Codex session `config.toml` (each adapter's
  `RENDERED_TOOL_FILES_SANDBOXED`; `runtime_ports.rendered_tool_files(sandboxed)`, decided per project). Every other
  file at the top of such a folder is the owner's: a project's own `settings.json`, an unsandboxed project's
  `.codex/config.toml`, and an unsandboxed project's `settings.local.json`, which holds the platform's hooks beside
  the owner's own entries. (Rewriting a sandboxed project's under its renderer was tried: the render back took the
  rewrite for the owner's drift and kept a copy of it, naming the new paths, in its saved copies.) A file partly the platform's is handled as the owner's: the render rewrites the platform's entries first,
  and what still names an old path after it is the owner's, shown by file and line only (it may hold a key), asked
  once, copied privately before it is written (the contract), and rewritten. As for the user-level files, the fresh
  preflight refuses while any of these names a new path already (by file and entry), and one that is a link.
- **A file the inventory couldn't read refuses the migration** before anything moves (an owner's file, a rules file,
  a tool file, a project's hooks the project's job couldn't read): the migration could neither change it nor check it
  after, so it would end unverified. One the platform writes whole is said as such (it could write it, but no check
  could say what it named).
- **The back scan keeps the projects' tool files whatever their class**: an unsandboxed project's
  `settings.local.json` is the owner's class, so a render back whose `sync-local-setup` failed left it naming the new
  paths unseen. The preflight refused while any of these named a new path, so one that does after a rollback is left;
  and a `sync-local-setup` that fails in the render back is on the rollback's list itself, not only said.
- **The service manager's commands** run with a timeout (`UNIT_CMD_TIMEOUT_S`) and a command that is missing or
  doesn't answer is an answer of its own (returncode -1), never a crash, and never read as "not loaded" or "stopped":
  `Units.loaded()` says `None`, the first stop refuses before `units_off` is journalled (read as not loaded, every unit
  was the owner's stopped one: none stopped, none started again), `Units.stop()` refuses when `disable`/`bootout` or
  `systemctl disable`/`stop` doesn't answer, `--verify` counts such a unit as not running, and `Units.pids()` spares
  nothing, so the preflight counts every process.
- **An owner's file changed since the migration** (round 14 replaced the line-by-line machinery: `difflib`
  alignment of the file against its text before, the journalled text itself, the lines a resume kept). Rounds 12 and
  13 kept patching it: a layout the owner's editor or the update gave the file, a stop inside the update, a link, a
  secret word in an MCP registration each needed a special case. The contract keeps the bytes in a private copy and
  decides by hash only: the migration's own write is restored byte for byte; anything else is turned back in place
  and said as a note, which doesn't keep the rollback from `rolled-back`.
- **The MCP registration again after a stop.** A registration under the new name already there isn't made again
  (the tool refuses a name it has), and a removal of one already gone isn't run. The forward run journals which of the platform's
  own forms the old registration had (`owners.mcp_form`: the old command's wrapper, or the checkout's script), never
  its words, and the rollback registers the old name in that form from the old checkout. The
  files holding the coding agents' per-folder entries are journalled (`owners.entry_files`): a `--resume` after the
  entries moved found none pending and rewrote the checkout's paths in the rest of `~/.claude.json` (the MCP
  server's command among them), which a run that didn't stop leaves.
- **Byte for byte.** Every file the migration reads to change or turn back (an owner's, a project's tool file, a
  user-level file, a rules file's block, the platform's own settings, a wrapper) goes through one pair,
  `names_inventory.read_owned` / `write_owned`: strict UTF-8 with the line endings as they are, written back as those
  bytes. The user-level and tool files went through `read_text()`, which turned CRLF into LF both ways, and the
  inventory decoded with `errors="replace"`, so a Latin-1 or Big5 owner's file lost its bytes going forward and the
  journalled text before had lost them too; both still said `rolled-back`. A file that isn't UTF-8 is now unread, and
  the fresh preflight refuses it by name (the rule for a file it can't read). Claude Code's `user_refresh` keeps the
  file's line endings, as Codex's already did. `write_owned` refuses a link (`ELOOP`), never replacing it by a copy
  of what it named.
- **The MCP registration's environment, folder and secrets.** Only user scope is moved, both ways (`mcp_moves`): a
  local or project registration under the old name is the owner's, never moved or made at user scope. A user-scope
  registration under the old name that isn't exactly one of the platform's own forms (any other word, an environment,
  a folder) refuses the migration by runtime and name (`foreign_mcp`), so no word of the owner's, a token say, is ever
  read into the journal (the secret-looking-word heuristic and the "register it without them and name it" path are
  gone). A failed `mcp add|remove` journals the runtime and exit code only; its output is said. The files holding the
  per-folder entries (`owners.entry_files`) are saved in the same save as `folder_entries`, before the entries move.
- **The first stop refused, a unit not started again**: `undo_stop` says each unit that doesn't start, and the journal
  isn't closed as `rolled-back` while one is down (`--rollback` starts it). A `sync-local-setup` that fails in the
  render back is journalled by project and exit code only; its output is said, never journalled.
- **The owner's rules files in linked worktrees** are asked about like the checkout's and each project's: the
  inventory read them, the plan listed them as the owner's, and the render didn't offer them, so `--verify` failed on
  them.
- **`user-settings --update --every-runtime` says what it couldn't do.** An adapter that refused the update (a file it
  won't edit) returns nothing to say, so after each runtime the mode asks `user_hooks_behind([runtime])` and prints a
  ✗ with the reason, exit 1, instead of a ✓; plain `--update` (upgrade's) is unchanged. The preflight's remedy says
  so. An adapter with `user_refresh` and no `user_untrusted` is said as not supported, never an `AttributeError`.
- **The preflight before the stop leaves out the platform's units' processes.** Found by the dry run on the owner's
  instance: every process of a unit (the scheduler's services, the projects' services under `services_root`, the
  runners) works in or runs from a watched folder, so the fresh preflight refused every `--apply`. The service manager
  says each unit's process (`launchctl print`'s pid; systemd's `MainPID` and cgroup), and those, with every process
  under them, aren't counted there; step 2 stops the units and waits for every process as before, and `--resume`
  and `--rollback` spare nothing. The fixture's units are simulated, which is why no test had seen it.
- **The watchdog's alert** for a half-done migration names the command by its full path in the checkout that holds it
  now (the journal's plan, new or old): stopped between the checkout's rename and its link, the command on `PATH`
  points at a folder that isn't there.
- **The runtime ratchet.** `migrate-names`' own `--resume` flag, in `bin/migrate_names.py` and `bin/migrate_paths.py`,
  isn't a coding agent's and is left out of `tests/test_runtime_boundary.py`'s count; the baseline stays.
- **A crash at any point.** `BRUNNA_MIGRATE_CRASH_AT=<n>` with `BRUNNA_MIGRATE_CRASH_LOG=<file>` (`bin/crash_points.py`,
  honoured only under a HOME that isn't the account's, carried across the run's own execs and into the
  `user-settings --update --every-runtime` child, which arms its own file writes) ends the process at once, as a kill
  would, before the n-th journal save, file write, rename, removal or link, call of the platform's own command, or
  call of a tool (a commit, `sync-local-setup`, an MCP registration); a child that reached the n-th ends its parent
  as soon as it returns. One inside another (a save's own write) isn't a point of its own; `0` only counts them.
  `tests/test_migrate_names_faults.py` (slow: `BRUNNA_MIGRATE_FAULTS=all`, or a step) kills a forward `--apply` at
  each point on one fixture (an owner's file and a project's own tool file with CRLF line endings, a user-level file
  with CRLF (Claude Code's folder marketplace), both coding agents' user-level hooks, the
  MCP server registered under the old name through a stand-in `claude` command, units, a bus), each crash checked to
  be the counted run's same point, and then both resumes it (verified, every unit running, the hooks current and
  trusted, the tool file and the MCP registration as the migration makes them) and rolls it back (`rolled-back`, exit
  0, nothing else allowed in this fixture: the folders back, every unit running, the hooks current and trusted, the
  MCP server under the old name with its own command, the tracked files byte for byte as they were, Claude Code's
  `~/.claude.json` by its content since both ways rewrite it as Claude Code writes it). Every third point has the
  owner's edits between the crash and the next run (a line in the owner's file, a key in the tool file: both
  survive; made after the render, whose questions about them were answered, their old paths are the owner's and the
  resume ends unverified naming both files, never rewriting them unasked), every fifth a chain through the resume to
  a rollback; one run answers no to the owner's files. It kills a
  `--rollback` at each of its points, then runs it again. Five fixed points that cover the windows (inside the child
  between Codex's `hooks.json` and `config.toml`, between the MCP registrations, the owner's file's write, the tool
  file's write unjournalled, a link of the render) run in the gate: `tests/test_migrate_names_faults_gate.py`, with an
  owner's file that isn't UTF-8, which the preflight refuses by name.
- **The test's interruptions.** `BRUNNA_MIGRATE_STOP_AT=<step>` (or `settings:written`, `settings:removed`,
  `instance:renamed`, `instance:link`, `checkout:renamed`, `venv:built`) ends the process there, honoured only under a
  HOME that isn't the account's. `tests/migrate_fixture.py` builds the v0.7 instance; `tests/test_migrate_names_e2e.py`,
  `_resume*.py`, `_rollback*.py`, `_rollback_render.py` (links, configs, user files and the stamp after a rollback;
  doctor mid-migration; pairs an abandoned rollback left), `_answers.py` (a no to the checkout or the origin) and `_interrupts.py` (a stop inside the
  settings step, `--verify`/`--finish` before the start, an unreadable `.claude.json`, a unit the owner had stopped, a
  fenced project's stale old folder, a linked worktree's settings) run it; the fixture has a project already on the
  new names (`delta`), which neither the migration nor a rollback may touch, and gives the fenced one a live
  `<workspace>/.brunna`, on macOS and on Linux (`bin/linux-test`), and
  `tests/test_migrate_names_units.py` pins the service-manager commands against a stand-in, the run lock, the path
  overrides, the owner's files and the MCP and AppArmor steps. What the fixture leaves out: a lease service; the
  letters and the owner's task are checked in the bus's own rows, not through `inbox`; the sandboxed project's outbox
  is checked as its moved `.git/brunna` and its re-rendered settings naming the workspace, not as a write from inside
  the sandbox.

## Later: dropping the old names from the code

The owner's goal for this machine is met by the command alone: after it, nothing the platform reads or writes to find
something has an old name. Removing the ~600 old spellings from the code (`rename-brunna.md` step 4 for the writers,
then the readers) is a separate change with its own design, because the third review showed its gating is the hard
part and none of it is needed for the migration. What that design must answer, from the reviews:

- A v0.6/v0.7 `upgrade` can't be changed and goes straight to the newest release, moving the checkout before it execs
  the target's hand-over; a gate only on the source side misses it.
- The hand-over can't "go back to `--from`" when `--from` is `main` (already fast-forwarded) or a tag with no
  `migrate-names`; it must go to the newest release that still reads both spellings.
- A reader-less `migrate-names` can't read an instance it is meant to migrate (`config_path()`, `policy.platform_dir`,
  the old unit labels, the registry all read through the names table).
- Every instance needs the migrated stamp before reader-less code runs, fresh ones included; the watchdog must never
  be refused.
- Writers dropping the project-facing job variables' old spellings breaks project code on any install: a breaking
  change, announced a release before, and gated where an old `upgrade` can't skip it.

## Decisions for the owner

**Answered 12-08:** move the checkout, and rename its origin bare repo. On the owner's machine both steps run; the
command still asks for each on its terminal (another instance's owner may choose otherwise).

- **Move the checkout?** Renaming `~/agent-hub` touches the most: every session's folder, every project's hook
  commands, the user-level hooks, the mod's marketplace, the coding agents' records of the folder, every worktree.
  Without it, the checkout keeps its old folder name, which is a path the owner chose at install, not one the platform
  writes, and `--verify` treats an unmoved checkout as the owner's choice. With it, the instance is fully
  clean. The design supports both; the recommendation is to move it, since the window is the same.
- **Rename the checkout's origin bare repo?** Same choice, smaller: only the checkout's `origin` remote names it.
- **When.** Every session must be closed, this one included, and the command run from a plain terminal on the hub
  machine; the window is a few minutes (stop, renames, the venv rebuild, re-render, one tick, one backup).
- **The remote machine**, if one is still in use: its scripts reach the hub over ssh by the hub's paths, which the
  links keep working until `--finish`; it needs the new `hubpaths.sh` before then.
