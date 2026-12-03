# Session hosts: Claude Code and herdr as the two first-class integrations

Status (12-03): design, nothing built. The owner's decision (12-03): brunna supports **Claude Code** (a runtime) and
**herdr** (a session host) completely, as the two it is built and measured against; every other agent or workspace app
(Codex, Paseo, Orca, T3 Code, a future terminal manager) joins as an adapter, **with no change to the platform's core**
(open for extension, closed for modification). This document says what "completely" means for each, what the extension
point is, what is measured, and the order of building.

It replaces the guess in `herdr.md` phase 2, which was written before herdr had an agent API (it assumed a `hc` command,
which herdr 0.9.5 does not ship). `workspace-apps.md` keeps the Paseo, Orca and T3 Code findings.

## Two axes, not one

| | What it is | Port | Adapters today |
|---|---|---|---|
| **Runtime** | the coding agent: its hooks, rules file, settings, sessions, wake, login | `runtime_ports.py` | `runtime_claude.py` (complete), `runtime_codex.py`, `runtime_command.py`, `runtime_acp.py` |
| **Session host** | what runs the agent's terminals and shows them: panes, a sidebar, remote machines | none yet | none; `integrations/herdr/` is a display-only panel |

A session in herdr is a Claude Code session in a herdr pane: both axes at once. Today the platform knows the first axis
fully and the second only as a panel that reads `brunna glance`. Everything below is the second axis, built the way the
first one is.

## What herdr 0.9.5 offers (measured 12-03)

A named test session (`herdr --session <name> server`), one workspace, Claude Code started in its pane. The schema is
`herdr api schema --json` (protocol 22; 5 schemas: request, success and error response, event, subscription event).

- **Agents are first-class.** `herdr agent list|get|read|prompt|wait|send-keys|start|explain|rename|focus`, all JSON.
  `agent list` returned, for the Claude Code pane: `agent: claude`, `agent_status` (`idle|working|blocked|done|unknown`),
  `cwd` and `foreground_cwd`, `name`, `pane_id`, `terminal_id`, `workspace_id`, `tab_id`, `revision`,
  `state_change_seq`, `launch_pending`.
- **The text-into-a-shell hazard of `herdr.md` is answered by the app.** `agent prompt` accepts only a recognised live
  agent (not a shell pane), uses the pane's bracketed-paste mode, and refuses an agent that is `blocked` with
  `agent_blocked` before sending a byte. The one it found in the probe was blocked on Claude Code's "trust this folder"
  dialog, and `agent start` said so (`agent_not_ready`) instead of typing into it. `agent prompt --wait` also checks that
  the agent started working (`agent_prompt_stalled`).
- **Detection is the app's, from a manifest it fetches** (`agent explain` showed `manifest: remote:…/claude.toml`, a rule
  and the screen text it matched). A program in a pane can also claim to be an agent: `pane report-agent --source --agent
  --state` and `report-agent-session`. So brunna cannot take "this pane is Claude Code" from herdr alone.
- **Events**: `events.subscribe` / `events.wait`, with `pane.agent_status_changed`, `pane.agent_detected`, `pane.created`,
  `pane.exited`, `workspace.*`, `tab.*`, `worktree.*`.
- **Display and notice**: `pane report-metadata` and `workspace report-metadata` (display-only), `notification show`.
- **Machines**: `--machine <label>` runs any of the above on a saved SSH machine's server, with no open TUI.
- **Worktrees** (12-03 earlier): `worktree create|list|open|remove`; the default root is outside the project.
- **Integrations**: `herdr integration install <claude|codex|…18 tools>` writes a state-reporting hook into the tool's
  own user-level settings (for Claude Code `~/.claude/hooks/herdr-agent-state.sh`). Not run: it is the owner's action on
  the owner's settings (AGENTS.md, user-level tool settings).
- Plugins and mods: `plugin.*` in the API; the panel in `integrations/herdr/` is a mod.

Not measured: `pane process-info`, `events.subscribe` as a stream, `report-metadata` drawn in the sidebar, what the
integration hook does beside brunna's own (below), `--machine` from the hub to another computer, Linux, the sidebar's
create-worktree button.

## What "completely" means

For each, a capability is *done* when it is built, measured against the real tool and held by a test; *open* when not.

| Capability | Claude Code (runtime) | herdr (host) |
|---|---|---|
| Platform tools work inside a session: hooks, mailbox, rules block, `merge-branch` | done (doctor: every feature "can use") | done, measured in the app (`herdr.md`); Linux container check open |
| Platform's own runs (judgment points, jobs, leases) | done | not applicable |
| Sessions known to the platform (live, idle, wake) | done: `sessions` and `wake` ports | **open**: no presence or wake through herdr |
| A panel showing what needs the owner | done: Claude Code mod (`agent-surface.md`) | done: `integrations/herdr/` |
| Sandboxed project: session confined, worktree made by the platform | done | **a gap, said not forbidden** (herdr's worktrees are outside the folder; `workspace-apps.md`) |
| What the tool writes into the owner's own settings is known and tolerated | done: foreign-control check | **open**: the integration hook is unmeasured beside brunna's |
| A new version of the tool is checked before it is used | done: `brunna/update-runtimes`, conformance | **open**: no check that herdr's API still has what the adapter reads |
| Remote use (the hub is another computer) | not applicable | mod prop `machine`; the adapter's `--machine` open |

Claude Code's one open item is not a missing feature: doctor warns that 4 letters in 7 days woke a session that did not
take them (the newest 12-03). That is a behaviour to look at (the wake port, `hub-event.log`), and it is the same
evidence the host's wake would need, so it comes first.

## The extension point

A new port beside `runtime_ports`, modelled on it, so the second axis is extended the same way as the first.

- `bin/session_host_ports.py`: the neutral interface, the capability names, `Unsupported`, loading by name, a feature
  table for doctor. **No tool's name or syntax in it.**
- `bin/session_host_<name>.py`: one adapter per host (`session_host_herdr.py` first; `session_host_fake.py` for tests,
  as `runtime_fake.py`). The only place a host's commands, JSON fields, state names and error codes appear.
- `bin/conformance_session_host_<name>.py`, run by `bin/conformance.py`: what the adapter reads is still there in the
  installed version (the same job `brunna/update-runtimes` does for a runtime).
- `integrations/<app>/`: the panel, unchanged: a client of `glance`, never of the bus.
- Config: `session_hosts` in `brunna.json` (the adapters in use; empty means none, and every feature that needs one says
  so, as `runtime.default: none` does). Not `hosts`, which already names machines.
- Core code asks "which capability, through whom", never "is it herdr". `tests/test_session_host_boundary.py` (like
  `test_runtime_boundary.py`): a host's name, command or state word may appear only in its adapter, its conformance file,
  `integrations/` and docs.

### The port

Capabilities are optional and declared, as a runtime's are (`OPTIONAL`); a host without one is `Unsupported` and the
feature says so.

```
presence   agents(machine=None) -> [HostAgent]     raises HostUnknown when the look fails: never [] for "couldn't look"
           HostAgent = (host_id, kind, cwd, state, machine)
           kind  the host's label for the runtime; the platform maps it to a runtime itself
           state idle | working | blocked | done | unknown (the host's, mapped to these)
wake       can_prompt(host_id) -> bool            would a notice be handed over now
           prompt(host_id, text) -> bool          the fixed notice only; False = refused or not delivered
watch      events(since) -> iterator              state changes, so the platform need not poll
annotate   annotate(target, key, text)            display-only: a count or a line shown beside a pane or workspace
notify     notify(title, body)                    the host's own notification
report     report(target, state, source)          a platform run says "working" in a pane (display)
```

What the core does with them, and the rules that hold whatever the adapter:

1. **Presence** joins the runtime's `live_sessions()`: a pane whose `cwd` maps to a project (by the `.git` pointer
   files, `gitdirs.py`, never by name) and whose foreground process the platform has itself checked to be a known
   runtime counts as a live session of that project. This lets a runtime with no hooks (no `wake` port) be seen at all.
   The host's own `kind` is a hint, never the proof: a program can report any agent.
2. **Wake** is for a session whose runtime has no wake port. Claude Code keeps its own (hook waiter); the host is a
   second route, never a replacement. The text is the fixed notice and nothing from a letter, sent only to an idle
   agent, and the adapter must refuse `blocked` (herdr does) and a shell pane. Same limits per project and per day as
   the runtime's wake (`mailbox.daily_wakes_per_project`).
3. **annotate / notify / report** are display. A failure to draw is logged and ignored; nothing correct depends on them
   (tool neutrality: the platform guarantees its data, the host's features only add).
4. **A host's absence is a state**, not an error: no herdr installed or no server running is "no presence", reported by
   doctor, never a failure of a job.
5. **One host name per fact**: ids are the host's and scoped to a server (`machine` plus `host_id`); the platform stores
   them with the machine they came from.

## Order of building

Each step lands with its test and a note here; each ends where the tool can be measured. Cold review (blind, parallel)
of this design before step 2, and of the code before each merge.

0. **Measure what is left** (a scratch machine, herdr removed after): `pane process-info` (does it give the foreground
   process brunna must check), `events.subscribe` as a stream, `report-metadata` in the sidebar, `integration install
   claude` in a scratch `HOME` and what brunna's foreign-control check says of its hook, `--machine` to another
   computer, Linux in the test container. Also Claude Code's open item above.
1. **The port and a fake**: `session_host_ports.py`, `session_host_fake.py`, the boundary test, the doctor rows
   ("no session host" is a state). No behaviour change.
2. **Presence through herdr** (`session_host_herdr.py`, read only): the status page and `brunna surface` list live panes
   per project; the mailbox counts a host-seen session as live for a runtime with no wake port. Conformance file.
3. **Wake through herdr** for such a runtime, with the gates above. Claude Code's own wake is untouched.
4. **annotate and notify**: a project's open-letter count in herdr's sidebar and an owner item as herdr's notification,
   without the mod (the mod stays for the panel).
5. **report**: the platform's background handlers show as working in a pane when started from one.
6. **herdr's update check**: conformance in the nightly runtimes job's style, so a herdr release that changes the API
   holds the adapter off with an alert rather than reading the wrong fields.

Not on this list on purpose: refusing herdr's worktree creation (it has no veto, and the decision of 12-03 is to say,
not ban), installing herdr's integration hook for the owner (AGENTS.md: user-level settings are the owner's), and any
second host (Paseo, Orca) before the port has run with one.

## Open

- The name `session_hosts` and the adapter file names are the proposal; settle them at step 1.
- Whether the foreground-process check (rule 1) can be made through the host (`process-info`) or must read the process
  table itself; decided by step 0.
- The integration hook's interaction with a sandboxed project (user-level hooks run in the session; what the project's
  rendered settings say of them): step 0.
