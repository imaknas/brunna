# brunna and the other agent workspaces: Paseo, Orca, T3 Code

Status (12-02): researched from each app's own documentation, then measured on macOS: Paseo 0.18.2, Orca 1.4.285 and
T3 Code 0.1.13, each against an onboarded scratch project that is not sandboxed, and Paseo and Orca against one that
is. Nothing is built.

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
checkout's `.agent-memory` and the runtime's local-only files linked in, its own settings file written, memory pulled,
and the project's open letters and rules block printed. It finds the project from the `.git` pointer files
(`bin/gitdirs.py`), not from where the folder is, and it hangs off Claude Code's user-level settings, so it fires in
any linked worktree a Claude Code session starts in.

**Measured, 12-02**, with the Claude Code login of the test machine expired: its start hook runs before the login is
used, so the hooks and the links are measured; a whole conversation turn, and the prompt and stop hooks, are not.

| | Paseo | Orca | T3 Code |
|---|---|---|---|
| Where the worktree is | `$PASEO_HOME/worktrees/<hash>/<slug>/` | `~/orca/workspaces/<repo>/<name>` | `$T3CODE_HOME/worktrees/<project>/<branch>-<hash>` |
| Branch | the name given | the name given, prefixed with the git user name (`<git-user>/<name>`) | the name given |
| Claude Code started by the app loads the user-level hooks | yes (`paseo run`) | yes (`orca worktree create --agent claude`, a terminal) | yes (`t3 thread start --provider claudeAgent`) |
| `.agent-memory`, rules file and settings file in place after start | yes | yes | yes |
| `merge-branch` from it | merged into main | merged into main | not run |
| `prune-worktrees` (dry run) lists it | yes; keeps it while a process has its cwd there | same | not run |
| Deleting it | main's `.agent-memory`, `CLAUDE.local.md` and settings untouched (`workspace archive`, `worktree archive`) | same (`worktree rm --force`) | not run |
| Deleting a worktree that holds an unmerged commit | folder removed, branch and commit kept, though the help says the branch goes too | folder removed, branch and commit kept, with `--delete-branch` too | not run |
| What the app did to the main checkout | nothing | nothing | nothing |

The start hook was also run by hand in an Orca worktree with a letter waiting for the project: it printed the letter
and the rules block, as in Claude Code's own worktrees. The platform's nightly cleanup (`worktrees.auto_prune`) touches
only a runtime's own worktree folder, so these worktrees are never removed by it; `prune-worktrees` run by a person
lists them and removes merged, clean ones.

**What goes wrong when a repo tells the app to copy brunna's files.** Paseo and Orca both copy what a repo-root
`.worktreeinclude` lists, and both honour `.git/info/exclude`, where brunna keeps its ignores. If it lists
`CLAUDE.local.md` or `.claude/settings.local.json`, the worktree gets regular-file copies. The start hook then does not
link `CLAUDE.local.md` (the file exists), so it stays a copy that `sync-local-setup` never updates; the settings file is
rewritten by the hook, so that one heals. So: **do not list brunna's local-only files in `.worktreeinclude`** (no
project rule says so yet, see Open; the files are what `hub-runtime local-ignores` lists). Orca's other route, `worktree.sharedDirectories` in
`orca.yaml`, symlinks directories: listing `.agent-memory` there gave the worktree the same link the hook makes (the file
was read from the working tree, uncommitted). Harmless, and not needed.

**Not Claude Code.** `worktree-memory.sh` is installed only for Claude Code (its header says so). A Codex or OpenCode
session in these apps' worktrees gets no memory link and no rules file from it, as in any worktree such a runtime
makes; the mailbox is then only the MCP server's.

### Sandboxed projects: not just unsupported, a session there is not sandboxed

A project with `enforce.sandbox` has its worktrees made by the platform as the project, inside its folder
(`session_worktree.py`, `git-broker.md` r3 B-1): a tool that runs `git worktree add` as the owner can be made to write
anywhere the project can move a link (measured 11-14: 2,920 files into a folder the project could not write). Paseo and
Orca both run git as the owner and put the worktree outside the project.

**Measured, 12-02**: a project onboarded with `--sandbox` (an agent session may do that), its settings rendered with
`brunna config apply` (the sandbox is in the project's `.claude/settings.local.json`). A worktree made in it by Paseo or
by Orca, outside the project's folder, then got the start hook run: it ended with no output and no link. In
`worktree-memory.sh` the scope check passes, and the next line exits because the worktree is not under the project's
folder. The worktree has **no `.claude/settings.local.json` at all**, so a Claude Code session started there has no
sandbox, no deny rules and none of the platform's hooks, and gets no memory, no mail and no rules block. (The same is
true of any worktree the owner makes by hand outside a sandboxed project; these apps make it one click.)

The route exists on one side only: Paseo's plugin hooks (`worktree.create.before`, and `registerWorktreeManager` in its
plugin reference) can replace how a worktree is made. A Paseo plugin that hands creation to the platform would be the
`worktree_maker` port of a runtime (`runtime_ports`) written for an app instead of a coding agent. Putting Paseo's
`worktrees.root` inside the project's folder would only move the worktree: git still runs as the owner there, which is
the race the platform closes. Orca documents no hook on worktree creation or removal. Until a route exists the rule is:
**a sandboxed project's sessions use its coding agent's own worktree mode, not these apps'** (the app can still show
its agents). Nothing enforces that today; a check the platform could add is in Open.

## Layer 2: a panel

What each app lets a third party draw:

- **Paseo**: a plugin system. `paseo-plugin.json` with `index.client.tsx` and `index.server.ts`; client calls such as
  `addSidebarView`, `addWorkspacePanel`, `addSidebarFooterItem`; `notifications.send({ title, body, key, open })`, sent
  to the desktop, web and mobile clients alike (deduplicated by key for 60 seconds, ten burst, one per six seconds);
  `paseo plugin add owner/slug` from a reviewed registry or `git:owner/repo`. Server code runs unsandboxed, as the
  daemon's user, on the daemon's machine (the hub machine here), which is where `brunna glance` already is. Client
  code is React Native, not a native toolkit as in herdr. Whether a server plugin may run a program, and how it
  schedules one, is not documented, and was not tried.
- **Orca**: plugins are a folder with `orca-plugin.json` (`manifestVersion: 2`, `execution`, `contributes.panels`,
  `capabilities`, `main`), loaded with `orca plugin dev load <dir>` (`orca plugin validate|inspect|check|install|
  dev request|shot`). A panel is TSX with no build step against Orca's own components (`Stack`, `Row`, `Text`,
  `Button`…, state as `atom`s), not React. `execution` is `sandboxed-ui`, or `trusted-worker`, which Orca describes as
  running the plugin's own code in a separate Node.js process on the host "with your user account's access to that
  machine", reached from the panel by `plugin.request` and answered in `worker/main.mjs`. So a worker can run
  `brunna glance --json`; a probe plugin that does so validated and inspected clean. **It was not run**: loading it
  needs an explicit `--approve <fingerprint>`, and Orca's own output says to confirm that with the user first. Still
  unknown: a timer for a 60-second poll and a way to raise a notification (neither is in any example read), and how a
  plugin is published to the catalog (a "Publish a plugin" link, not followed).
- **T3 Code**: none. The only customisation is custom CSS in a theme. Its third-party surfaces are an MCP endpoint
  (OAuth), the `t3` CLI (`t3 thread list|show|start|send`, `--json`) and MCP Events webhooks that send *out* from T3.

Fit: **Paseo** is the closest to the herdr mod and goes further: a phone gets the panel and the toast for something
that needs the owner. **Orca** has the same shape and its worker can run the program; polling and notifying are open.
**T3 Code** can have layer 1 only.

The panel stays what the herdr one is: a thin client of `brunna glance --json` (`glance.v1`) that runs only `brunna`,
under `integrations/<app>/`. `tests/test_mods.py` is herdr's; each app adds its own class there, as
`agent-surface.md` step 3 does for Claude Code.

## Layer 3: the app as a session host

All three have a way to list live sessions and to send into one, as herdr's `hc` does:

| | list | send | wait |
|---|---|---|---|
| Paseo | `paseo ls --json`, `-a -g` | `paseo send <id> "…" --behavior steer\|interrupt\|queue` (into the agent's conversation) | `paseo wait <id>` |
| Orca | `orca terminal list --json` (each terminal has `agentIdentity` and the worktree's path), `orca worktree ps --json` | `orca terminal send --terminal <h> --text … --enter` (typed into the terminal) | `orca terminal wait --for tui-idle` |
| T3 Code | `t3 thread list --json` | `t3 thread send <id> "…" --wait` (into the thread) | `--wait`, exit 2 when waiting for input |

Only the listing of Orca's terminals was run (it showed the Claude Code terminal Orca started, with its folder and
`agentIdentity: claude`). The rule of `herdr.md` phase 2 holds for all: the text is the fixed notice and nothing from a
letter, sent only to an idle agent whose runtime brunna itself has checked. Paseo and T3 Code send into an agent's
conversation, so the herdr hazard (a prompt that has fallen back to a shell, where the text would run as a command)
does not apply to them as it does to Orca's terminal send. Still only on demand, as phase 2 was.

## Found on the way

- A `claude` that exits while its SessionEnd hook runs (the expired login made it exit at once) left
  `agent-hub-op.lock` in the project's memory worktree, and every later memory sync waited 30 seconds and gave up; the
  next session start printed the warning with the `rmdir` to run. Not specific to these apps; it is what an aborted
  hook leaves.
- Orca adds the user's home folder as a project the first time it opens. Its own default.

## What was not measured

- A whole conversation turn in any app (the login on the test machine had expired), the prompt and stop hooks, and the
  waiter.
- T3 Code's `merge-branch`, cleanup and delete, and T3 Code in a sandboxed project.
- Paseo's plugin API (a server plugin running a program; a toast), and Orca's timer and notification.
- The apps on Linux. `bin/linux-test` has a container, but a run would need a brunna instance, Claude Code and each app
  inside it; not tried.
- Orca could not be started from an agent session on the test machine: its process stopped in the dynamic loader before
  its own code ran, from `open` too, until the owner opened it from the desktop. A test of it needs the owner at the
  machine once.

## Decided and open

- Nothing is built, as with herdr: the reason to support an app is its users' reach.
- Order if built: **Paseo** panel first (the plugin runs on the hub machine; the phone is the new reach), the rule for
  `.worktreeinclude` in the project rules, then Orca once its worker's timer and notification are known, then T3 Code's
  layer 1 notes only.
- Open: **sandboxed projects**. The session in a worktree outside the project has no sandbox. A guard would be
  `worktree-memory.sh` saying so (one line printed into the session, and an alert) instead of exiting silently, and
  `render-project-settings` or doctor listing a sandboxed project's worktrees that are outside its folder. Whether
  brunna should own a Paseo worktree-manager plugin so that Paseo is one app they can use.
- Open: what the project rules say about these apps' worktrees (`.worktreeinclude`, the sandbox rule above).
- Open: the owner's decision on adding GitHub topics or a mods listing for Paseo, as `herdr-mod` was for herdr.
- Open: the aborted-hook lock (a stale `agent-hub-op.lock` that nothing clears), if it should be cleared by the next
  sync once no process holds it.

Sources, all read 12-02: Paseo docs (`paseo.sh/llms.txt`, its worktrees, plugin reference, plugin hooks, CLI and SDK
pages); Orca's repository README and `orca.dev/docs` (CLI reference, worktree model, hooks, notifications) and its
`examples/plugins/`; T3 Code's repository README, `AGENTS.md` and `docs/user/*`.
