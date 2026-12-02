# brunna and the other agent workspaces: Paseo, Orca, T3 Code

Status (12-02): researched from each app's own documentation, and Paseo and Orca measured once on macOS with an
unsandboxed scratch project. Nothing is built. T3 Code was read, not run.

## Why

`herdr.md` gives brunna reach into herdr's users: people who run many agents at once and then lose track of what each
project knows. Three more apps are in the same place: **Paseo** (a daemon that runs agents, with desktop, web and mobile
clients), **Orca** (a desktop IDE for parallel agents, each in its own worktree) and **T3 Code** (a web, desktop and
mobile front end that wraps the agent CLIs). The question was whether brunna works with them the way it does with
herdr, and whether the worktrees they make break anything brunna assumes. The same layers as herdr apply:

1. **brunna's own tools inside the app's sessions**: hooks, the mailbox, the rules block, `merge-branch`.
2. **A panel** reading `brunna glance --json`, the way the herdr mod does.
3. **The app as a session host** (herdr.md phase 2): presence and waking for agents without hooks.

## Layer 1: brunna in their sessions

What the platform assumes of a worktree is in `worktree-memory.sh`: a session in a linked worktree gets the main
checkout's `.agent-memory` and the runtime's local-only files linked in, its own settings file written, memory pulled.
It finds the project from the `.git` pointer files (`bin/gitdirs.py`), not from where the folder is, and it hangs off
Claude Code's user-level settings, so it fires in any linked worktree a Claude Code session starts in.

**Measured, 12-02** (Paseo 0.18.2 with an isolated home, Orca 1.4.285, an onboarded project that is not sandboxed, a
Claude Code whose login had expired: the start hook runs before the login is used, so the hooks and the links are
measured, a whole conversation turn is not):

| | Paseo | Orca |
|---|---|---|
| Where the worktree is | `$PASEO_HOME/worktrees/<hash>/<slug>/`, outside the project | `~/orca/workspaces/<repo>/<name>`, outside the project |
| Branch | the name given | the name given, with the git user name as a prefix (`<git-user>/<name>`) |
| Claude Code started there loads the user-level hooks | yes | yes (started by hand there; Orca's own `--agent` launch was not run) |
| `.agent-memory`, the rules file and the settings file in place after start | yes | yes |
| `brunna merge-branch` from it | merged into main | merged into main |
| `prune-worktrees` (dry run) lists it | yes, and keeps it while a process has its cwd there | same |
| Deleting it (`paseo workspace archive`; `orca worktree rm --force`) | main's `.agent-memory`, `CLAUDE.local.md` and settings untouched | same |
| Deleting a worktree that holds an unmerged commit | `paseo worktree archive` removed the folder and kept the branch and the commit, though its help says it removes the branch too | `orca worktree rm --force --delete-branch` removed the folder and kept the branch and the commit |
| What the app did to the main checkout | nothing (status clean, branch and HEAD only moved by `merge-branch`) | same |

The platform's nightly cleanup (`worktrees.auto_prune`) touches only a runtime's own worktree folder, so these
worktrees are never removed by it; `prune-worktrees` run by a person lists them and removes merged, clean ones.

**One thing that does go wrong.** Both apps copy what a repo-root `.worktreeinclude` lists (Paseo: gitignored files,
copied once at creation; Orca: the same file and the same meaning), and both honour `.git/info/exclude`, where brunna
keeps its ignores. If it lists `CLAUDE.local.md` or `.claude/settings.local.json`, the worktree gets regular-file
copies. The start hook then does not link `CLAUDE.local.md` (the file exists), so it stays a copy that `sync-local-setup`
never updates; the settings file is rewritten by the hook, so that one heals. So: **do not list brunna's local-only
files in `.worktreeinclude`** (no project rule says so yet, see Open; the files are what
`hub-runtime local-ignores` lists). Orca's "Worktree Shared Paths" setting and `worktree.sharedDirectories` in `orca.yaml`
(directories, symlinked) were not measured and have the same caveat.

**Not Claude Code.** `worktree-memory.sh` is installed only for Claude Code (its header says so). A Codex or OpenCode
session in these apps' worktrees gets no memory link and no rules file from it, as in any worktree such a runtime
makes; the mailbox is then only the MCP server's.

### Sandboxed projects: not supported, and why

A project with `enforce.sandbox` has its worktrees made by the platform as the project, inside its folder
(`session_worktree.py`, `git-broker.md` r3 B-1): a tool that runs `git worktree add` as the owner can be made to write
anywhere the project can move a link (measured 11-14: 2,920 files into a folder the project could not write). Paseo and
Orca both run git as the owner and put the worktree outside the project. Whether `worktree-memory.sh` refuses, or
silently gives such a session nothing, was not measured.

The route exists on one side only: Paseo's plugin hooks (`worktree.create.before`, and `registerWorktreeManager` in its
plugin reference) can replace how a worktree is made. A Paseo plugin that hands creation to the platform would be the
`worktree_maker` port of a runtime (`runtime_ports`) written for an app instead of a coding agent. Orca documents no
hook on worktree creation or removal, so there is no route there. Until one exists the rule is: a sandboxed project's
sessions use its coding agent's own worktree mode, not these apps' (and the app can still show its agents).

## Layer 2: a panel

What each app lets a third party draw (from the apps' documentation):

- **Paseo**: a plugin system. `paseo-plugin.json` with `index.client.tsx` and `index.server.ts`; client calls such as
  `addSidebarView`, `addWorkspacePanel`, `addSidebarFooterItem`; `notifications.send({ title, body, key, open })`, sent
  to the desktop, web and mobile clients alike (deduplicated by key for 60 seconds, ten burst, one per six seconds);
  `paseo plugin add owner/slug` from a reviewed registry or `git:owner/repo`. Server code runs unsandboxed, as the
  daemon's user, on the daemon's machine (the hub machine here), which is where `brunna glance` already is. Client
  code is React Native, not a native toolkit as in herdr. Whether a server plugin may run a program, and how it
  schedules one, is not documented.
- **Orca**: a plugin catalog with a Panel type (sidebar or right sidebar), `examples/plugins/` in its repo
  (`hello-worker-panel` and others), and a CLI. The manifest, the panel API and the publishing steps were not read. No
  documented way for a third party to raise a notification (the nearest is `orca worktree set --unread`).
- **T3 Code**: none. The only customisation is custom CSS in a theme. Its third-party surfaces are an MCP endpoint
  (OAuth), the `t3` CLI (`t3 thread list|show|send`, `--json`) and MCP Events webhooks that send *out* from T3.

Fit: **Paseo** is the closest to the herdr mod and goes further: a phone gets the panel and the toast for something
that needs the owner. **Orca** is the same shape if its panel API allows a program to be run, to be read before
building. **T3 Code** can have layer 1 only.

The panel stays what the herdr one is: a thin client of `brunna glance --json` (`glance.v1`) that runs only `brunna`,
under `integrations/<app>/`. `tests/test_mods.py` is herdr's; each app adds its own class there, as
`agent-surface.md` step 3 does for Claude Code.

## Layer 3: the app as a session host

All three have a way to list live sessions and to send into one, as herdr's `hc` does:

| | list | send | wait |
|---|---|---|---|
| Paseo | `paseo ls --json`, `-a -g` | `paseo send <id> "…" --behavior steer\|interrupt\|queue` (into the agent's conversation) | `paseo wait <id>` |
| Orca | `orca terminal list --json`, `orca worktree ps --json` | `orca terminal send --terminal <h> --text … --enter` (typed into the terminal) | `orca terminal wait --for tui-idle` |
| T3 Code | `t3 thread list --json` | `t3 thread send <id> "…" --wait` (into the thread) | `--wait`, exit 2 when waiting for input |

The rule of `herdr.md` phase 2 holds for all: the text is the fixed notice and nothing from a letter, sent only to an
idle agent whose runtime brunna itself has checked. Paseo and T3 Code send into an agent's conversation, so the herdr
hazard (a prompt that has fallen back to a shell, where the text would run as a command) does not apply as it does to
Orca's terminal send. Still only on demand, as phase 2 was.

## What was not measured

- A whole conversation turn in either app (the login on the test machine had expired), the letter hooks (prompt and
  stop) and the waiter.
- Each app's own agent launch (`paseo run`'s Claude agent was started, and failed on the login after the start hook ran;
  Orca's `--agent` was not run).
- A sandboxed project in either app.
- Orca's panel plugin API, T3 Code at all, the apps on Linux.
- Orca could not be started from an agent session on the test machine: its process stopped in the dynamic loader before
  its own code ran, from `open` too, until the owner opened it from the desktop. A test of it needs the owner at the
  machine once.

## Decided and open

- Nothing is built, as with herdr: the reason to support an app is its users' reach.
- Order if built: **Paseo** panel first (the plugin runs on the hub machine; the phone is the new reach), the rule for
  `.worktreeinclude` in the project rules, then Orca once its panel API is read, then T3 Code's layer 1 notes only.
- Open: whether brunna should own a Paseo worktree-manager plugin for sandboxed projects (it would make Paseo the one
  app they can use), and what the project rules say about these apps' worktrees.
- Open: the owner's decision on adding GitHub topics or a mods listing for Paseo, as `herdr-mod` was for herdr.

Sources, all read 12-02: Paseo docs (`paseo.sh/llms.txt`, its worktrees, plugin reference, plugin hooks, CLI and SDK
pages); Orca's repository README and `orca.dev/docs` (CLI reference, worktree model, hooks, notifications, plugins);
T3 Code's repository README, `AGENTS.md` and `docs/user/*`.
