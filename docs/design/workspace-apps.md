# brunna and the other agent workspaces: Paseo, Orca, T3 Code

Status (12-02): researched from each app's own documentation, then measured on macOS: Paseo 0.18.2, Orca 1.4.285 and
T3 Code 0.1.13, each against an onboarded scratch project that is not sandboxed, and Paseo and Orca against one that
is. No panel or plugin is built; the one thing the platform does is say it when a sandboxed project's worktree is outside its folder (see Sandboxed projects).

Added 12-03: **herdr itself** has the same sandboxed-project gap, measured on herdr 0.9.5 (see "Sandboxed projects").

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

**herdr has it too (measured 12-03, herdr 0.9.5).** herdr is the app brunna already supports, and it makes worktrees:
a sidebar action on a Git workspace, and `herdr worktree create --cwd <repo> --branch <name>` (`list`, `open`, `remove`
beside it; the CLI needs a running server, which `herdr` or `herdr server` starts). Its default root is
`~/.herdr/worktrees/<repo>/<branch>`, outside the project, the same place the config key `[worktrees] directory`
moves (not tried). Git runs as the owner. It writes **nothing** into `.git/config` (the config of a scratch repo was
identical before and after; Orca and T3 Code write keys there). On a project onboarded with `enforce.sandbox` and its
settings rendered, a worktree made by `herdr worktree create` had a `.git` pointer file and nothing else; Claude Code
started there ran its start hooks, all of which ended with empty output, and still no `.claude` folder appeared. Same
result as Paseo and Orca: no sandbox, no deny rules, no memory, mail or rules block, and no sign of it. A session
that is only opened in the project's own folder (a herdr pane there) has none of this. `herdr worktree remove
--force` took the folder away and left the branch. herdr has no plugin API of the Orca kind; its mods draw a panel,
so there is no veto route, only the rule below. Not measured: the sidebar action and its keybinding (the CLI was
used, and the docs do not say the sidebar goes through the same code), an unsandboxed project in herdr (brunna's hook
is location-independent, as in the other three), Linux.

Two routes exist, one per app, neither built:

- **Orca: a plugin can refuse the creation.** Its plugin typings (not its docs) list hooks a trusted worker answers
  with `{ deny: reason }`: `workspace.create.before`, `agent.launch.before` (and may change its `command` and `env`),
  `agent.prompt.before`, `agent.tool.before`, `terminal.send`. **Measured**: a probe plugin that denies
  `workspace.create.before` for one project made `orca worktree create` in the sandboxed project fail with
  `denied_by_plugin` and the plugin's reason, while the same command in the other project went through. (The event's
  `projectId` is the bare repo id, not `repo:<id>`; the first try matched the wrong form and let the create pass. Only
  the CLI was tried, not the app's own button. The manifest entry takes `onError: "pass"|"deny"`, a veto that fails
  closed.) A guard plugin would take the sandboxed projects from the registry (`brunna` would have to say which, with a
  command that does not exist yet) and could also deny `agent.launch.before` in a worktree that already exists.
- **Paseo: a plugin can replace how the worktree is made.** `worktree.create.before` (it returns a new request, path
  included) and `registerWorktreeManager`, in its plugin reference and hooks pages (not run). A plugin that hands
  creation to the platform would be the `worktree_maker` port of a runtime (`runtime_ports`) written for an app instead
  of a coding agent. Putting Paseo's `worktrees.root` inside the project's folder would only move the worktree: git
  still runs as the owner there, which is the race the platform closes.

Until one is built the rule is: **a sandboxed project's sessions use its coding agent's own worktree mode, not these
apps' (herdr's included)** (the app can still show its agents). That is guidance for the owner and nothing forbids it:
the platform does not stop an app from making the worktree, and no rule file says so, because a session in such a
worktree gets no rules file and the one who clicks "new worktree" reads none. What the platform does instead is **say
it** (decided 12-03, the owner chose this over a ban, which would change how people already work):

- **At the session's start** `worktree-memory.sh` prints one fixed notice in a sandboxed project's worktree that is
  outside its folder: it runs in a sandbox, a session here has none of it and gets no memory, mail or rules, and what
  to do (open the session in the project's own folder, or use the coding agent's own worktree mode). It names only
  the project as the platform knows it, nothing taken from the folder, and still runs and links nothing there.
- **On the status page and in `brunna glance`** a notify-level alert per such project: how many of its worktrees are
  outside its own folder, with the branch names (`worktrees.outside_its_folder`, from the same facts the worktree table
  uses, so no extra git). It stays while the worktree exists and goes with it.

Not done, on purpose: refusing the creation (Orca's plugin would do it; it could be offered as an opt-in), and writing
the sandbox into the outside worktree (the settings are per project folder, and git still ran as the owner when it was
made).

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
  machine", reached from the panel by `plugin.request` and answered in `worker/main.mjs`. Loading one needs an
  explicit `--approve <fingerprint>` of the access it asks for (the owner said yes to the probe). **Measured with a
  probe plugin**: the worker ran `~/.local/bin/brunna glance --json` and returned its counts to `orca plugin dev
  request`; `setInterval` in the worker fires (it is plain Node); `statusBar.update` changed a `contributes.statusBarItems`
  item with no extra capability (a place for "N need you"); `notifications.show` is refused with `capability_denied`
  until the manifest asks for `notifications:show`, which needs a new approval and was **not** granted or tried; the
  panel's TSX was written but not rendered (`orca plugin check|shot` not run). Not followed: how a plugin is published
  to the catalog (a "Publish a plugin" link). The plugin system is off by default (`orca plugin system on`), and all
  of the above ran on the owner's Orca only for the test, then was unloaded and turned off.
- **T3 Code**: none. The only customisation is custom CSS in a theme. Its third-party surfaces are an MCP endpoint
  (OAuth), the `t3` CLI (`t3 thread list|show|start|send`, `--json`) and MCP Events webhooks that send *out* from T3.

Fit: **Paseo** is the closest to the herdr mod and goes further: a phone gets the panel and the toast for something
that needs the owner. **Orca** has the same shape and more than herdr: its worker runs the program, polls, and shows a status bar item, and the
same plugin can veto a worktree for a sandboxed project; a notification needs one more approval.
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
- **The apps write into the project's `.git/config`**, as the owner. Orca wrote `push.autoSetupRemote = true` once and
  `branch.<name>.base = refs/heads/main` for every branch it made; T3 Code wrote `branch.<name>.t3-merge-base = main`;
  Paseo wrote nothing. In the sandboxed project the platform's git-fence reported the Orca keys as not on its harmless
  list (a repo's config is the project's to write and git reads it before anything, so the fence watches it). They are
  harmless in themselves, but a sandboxed project used with Orca will raise that warning on every new branch, and the
  fence's list does not know these tools yet.

## What was not measured

- A whole conversation turn in any app (the login on the test machine had expired), the prompt and stop hooks, and the
  waiter.
- T3 Code's `merge-branch`, cleanup and delete, and T3 Code in a sandboxed project.
- Paseo's plugin API (a server plugin running a program; a toast; its `worktree.create.before`), Orca's notification
  (needs a capability the owner did not grant) and its panel rendered, and a veto from the app's own create button.
- The apps on Linux. `bin/linux-test` has a container, but a run would need a brunna instance, Claude Code and each app
  inside it; not tried.
- Orca could not be started from an agent session on the test machine: its process stopped in the dynamic loader before
  its own code ran, from `open` too, until the owner opened it from the desktop. A test of it needs the owner at the
  machine once.

## Decided and open

- No panel or plugin is built, as with herdr: the reason to support an app is its users' reach.
- Order if built: **Paseo** panel first (the plugin runs on the hub machine; the phone is the new reach), the rule for
  `.worktreeinclude` in the project rules, then Orca (its worker plugin is measured to run brunna, poll, show a status
  item and veto), then T3 Code's layer 1 notes only.
- **Sandboxed projects** (12-03): the two cheapest guards are built, as saying and not as a ban: `worktree-memory.sh`
  prints a notice instead of exiting silently, and the status page and glance list a sandboxed project's worktrees that
  are outside its folder. Open, and an opt-in if built: an Orca guard plugin (measured to work) and a Paseo
  worktree-manager plugin, which would need a way for a client to ask brunna which projects are sandboxed.
- Open: what the project rules say about these apps' worktrees (`.worktreeinclude`). The sandbox guidance is not a
  rule file's business: a session in such a worktree reads none, see Sandboxed projects.
- Open: the owner's decision on adding GitHub topics or a mods listing for Paseo, as `herdr-mod` was for herdr.
- Open: the aborted-hook lock (a stale `agent-hub-op.lock` that nothing clears), if it should be cleared by the next
  sync once no process holds it.

Sources, all read 12-02: Paseo docs (`paseo.sh/llms.txt`, its worktrees, plugin reference, plugin hooks, CLI and SDK
pages); Orca's repository README and `orca.dev/docs` (CLI reference, worktree model, hooks, notifications) and its
`examples/plugins/`; T3 Code's repository README, `AGENTS.md` and `docs/user/*`.
