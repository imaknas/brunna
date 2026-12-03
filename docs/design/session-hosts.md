# Session hosts: Claude Code and herdr as the two complete integrations

Status (12-03): design, revised after two blind review rounds (architecture, safety, facts; then a re-review that found
nothing blocking for steps 0 to 4), **step 0 measured** (see "Step 0 results") and **step 1 built** (the port, a fake, the config key, doctor's rows, the conformance form; no behaviour change) and
**step 2 built** (herdr's panes, read only, counted per project) and **step 3 built** (agent panes matched to recorded
sessions, verified from the operating system, shown as counts) and **step 4 built** (open-letter counts and notices
inside herdr, shown where the owner's herdr settings ask) and **step 6's report built** (a background answer to a
session's mail shown on its pane; herdr's worktree events left to the owner). The owner's decision (12-03): brunna supports **Claude Code** (a runtime) and **herdr** (a session host)
completely, as the two it is built and measured against; every other agent or workspace app (Codex, Paseo, Orca, T3
Code, a future terminal manager) joins as an adapter. The aim is that **once the port exists, adding a host or a runtime
edits no core file** (open for extension, closed for modification). Building the port itself does edit core, once, in
the places named under "What the core changes". This document says what "completely" means, what the extension point
is, what is measured, and the order of building.

It replaces the mechanism of `herdr.md` phase 2, written before herdr had an agent API (it assumed a `hc` command;
herdr 0.9.5 has none). Its safety rules stay and are tightened below. `workspace-apps.md` keeps the Paseo, Orca and T3
Code findings.

## Two axes, not one

| | What it is | Port | Adapters today |
|---|---|---|---|
| **Runtime** | the coding agent: hooks, rules file, settings, sessions, wake, login | `runtime_ports.py` | `runtime_claude.py` (complete), `runtime_codex.py`, `runtime_command.py`, `runtime_acp.py` |
| **Session host** | what runs the agent's terminals and shows them: panes, a sidebar, remote machines | none yet | none; `integrations/herdr/` is a display-only panel |

A session in herdr is a Claude Code session in a herdr pane: both axes at once. The platform knows the first axis fully
and the second only as a panel that reads `brunna glance`.

## The principle that shapes everything: a host is a route to a session, not a source of sessions

A session, for the platform, is a record its runtime's hooks wrote (session id, pid, project). Letters, acks, holds and
the daily wake limit are all keyed by that id (`hubbus`: `candidates()` walks the runtime's `open_sessions()`;
`runtime_of(sid)` sends any unknown id to the default runtime). A pane that has no such record is not a session of the
platform, whatever the host says it is running.

So the host never creates sessions or ids. It does two things:

1. **Shows** panes (status page, `brunna surface`, the host's own sidebar), whether or not they are sessions.
2. **Reaches** a session the platform already knows: it joins a pane to an existing session record, and offers a
   second way to wake or tell that same session. Wake keeps its keys (`to_session`, `woken:<sid>`, the ack and hold
   windows), so no new id space and no change to `runtime_of`, `candidates`, `of_project` or `recent_session`.

What this means in practice: for Claude Code the host route **fills the gaps of its own wake** (a session that is not
armed until its first turn, idle more than 14 days, or a background session that has stopped; `WAKE_GAPS`,
`brunna doctor`), and shows panes; it does not make a hookless pane count as live. A runtime that has hooks and a wake
port of its own (Codex) is the same. A runtime with neither (`command`, `acp`) has no sessions port at all today, so it
is not served until it has one. That is a smaller promise than "presence for agents without hooks" in the first draft,
and it is the true one. Whether the wake-gap fill is worth its risk is the owner's call (see Open); display and the
join come first and carry no wake.

### The join: pane to session, verified by the platform

Two routes, both ending in a check the platform makes itself:

- **By identity.** herdr's `AgentInfo` carries `agent_session {source, agent, kind: id|path, value}`, which its Claude
  Code integration hook reports at session start (and on resume, clear, compact, fork). If the value is a session id the
  platform recorded, that is a candidate pane for that session. This needs the owner to have installed herdr's
  integration (the owner's action, never the platform's: user-level settings).
- **By process.** `pane process-info` gives the pane's foreground process; the runtime's own
  `session_process(command)` (the call `runtime_ports.session_runtime` already uses) says whether it is that runtime,
  and the session record's pid (`{runtime, pid, start, cwd, project, …}`, written by the runtime's hook from the
  process it runs in) ties it to a session. This route serves a runtime whose record is one process per session
  (Claude Code); **Codex's records are shared-process records**, so only the identity route can join a Codex session.

Either route yields only a *candidate*. Before anything is typed, the **platform re-checks from the OS process table**, from the
session's own recorded pid (whose start time `running_records` already checks against a reused pid): its controlling
terminal is the terminal that pane holds, it is in that terminal's foreground process group (`tpgid`), and it is not
stopped. That is the check, not "the recorded pid is the pane's foreground process", which a wrapper between the pane
and the agent would defeat; it also catches a Ctrl+Z-suspended agent. The pane-to-terminal link still comes from the
host (so the check is only as good as that link, and step 0 must show herdr exposes a terminal or a foreground pid). A host's `kind`, `agent_status` and `agent_session` are
all claims a program can make (`pane report-agent`, `report-agent-session`); they pick candidates, never authorise.

## What herdr 0.9.5 offers (measured 12-03)

A named test session (`herdr --session <name> server`), one workspace, Claude Code started in its pane. The schema is
`herdr api schema --json` (protocol 22). Facts the saved schema and herdr's own agent guide support; the transcripts of
the probe run itself (the `agent_not_ready` result, the trust dialog, `agent explain`'s manifest line) were seen live and
not kept.

- **Agents are first-class.** `herdr agent list|get|read|prompt|wait|send-keys|start|explain|rename|focus`, all JSON.
  `agent list` returned `agent: claude`, `agent_status` (`idle|working|blocked|done|unknown`), `cwd`, `foreground_cwd`,
  `name`, `pane_id`, `terminal_id`, `workspace_id`, `tab_id`, `revision`, `state_change_seq`, `launch_pending`, and an
  `agent_session` when a hook reported one. Commands take a live name or a pane id, never a terminal id; a pane id
  changes on `pane move`, a name is cleared when the agent exits.
- **`agent prompt`** accepts only a recognised live agent (not a shell pane), honours bracketed paste, refuses a
  `blocked` agent (`agent_blocked`) before sending a byte, and with `--wait` checks the agent started working
  (`agent_prompt_stalled`). In the probe the agent was blocked on Claude Code's "trust this folder" dialog and `agent
  start` said so (`agent_not_ready`). **Not enough on its own**: it pastes the text and presses Enter into the composer, so a
  half-typed message of the owner's has the notice pasted into it and submitted (measured, step 0 results). Its own
  check of the foreground works (a Ctrl+Z-suspended agent is refused: `agent_not_ready`, "no longer the pane foreground
  process"), but that is herdr's judgement, so the platform still checks itself.
- **State is the app's detection, or a program's claim.** Detection is a screen manifest the app fetches (`agent explain`
  names the manifest, the rule and the matched text); a hook or any program may instead report state and take
  authority over the pane (`pane report-agent`, `AgentInfo.screen_detection_skipped`, `pane clear_agent_authority`).
  `idle` and `done` differ only by whether the server has seen the pane. `unknown` means it cannot tell.
- **Events**: `events.subscribe` / `events.wait` (`pane.agent_status_changed`, `pane.agent_detected`, `pane.created`,
  `pane.exited`, `workspace.*`, `tab.*`, `worktree.*`), and `session.snapshot` (one read, with `version` and
  `protocol`).
- **Display and notice**: `pane report-metadata` / `workspace report-metadata` (display-only: tokens, title, state labels,
  `ttl_ms`), `notification show`.
- **Machines**: `--machine <label>` runs any of the above on a saved SSH machine's server, no TUI needed; the remote
  server must already be running, and "a connection failure does not prove a mutation was not applied".
- **Worktrees** (12-03 earlier): `worktree create|list|open|remove` and their events; the default root is outside the
  project.
- **Integrations**: `integration list|install|uninstall` for 17 tools. For Claude Code the install writes
  `hooks/herdr-agent-state.sh` and entries in `settings.json` under the user's Claude config; herdr says Claude Code's
  *state* still comes from screen detection and the hook adds session identity. `integration list` reports
  `not_installed|current|outdated` without installing.
- Plugins (`plugin.*`, the mods of `integrations/herdr/`).

## What "completely" means

*Done* = built, measured against the real tool, held by a test. *Open* = not.

| Capability | Claude Code (runtime) | herdr (host) |
|---|---|---|
| Platform tools work inside a session: hooks, mailbox, rules block, `merge-branch` | done (doctor: every feature available) | **partial**: the start hook was seen firing in herdr 0.1.12 (11-03); the rules block, mail delivery and `merge-branch` there, and everything on 0.9.5, are not measured; the Linux container check is open |
| Platform's own runs (judgment points, jobs, leases) | done | not applicable |
| The platform sees and can reach its sessions | done: `sessions` and `wake` ports | **open**: the join and the second route above |
| A panel showing what needs the owner | done: Claude Code mod (`agent-surface.md`) | done on 0.1.12 (static test plus one real run 11-03); not re-run on 0.9.5 |
| Sandboxed project: session confined, worktree made by the platform | done | **a gap, said not forbidden** (`workspace-apps.md`); herdr's `worktree.*` events could feed the notice sooner than the status page's tick |
| What the tool writes into the owner's settings is known and tolerated | done: foreign-control check | **open**: its integration hook beside brunna's, unmeasured |
| A new version of the tool is checked before it is used | done: `brunna/update-runtimes` (the platform holds the runtime's copy) | **open**: herdr is the owner's own install, so the platform can only switch the adapter's reads off and say so, not hold a version |
| Starting a session for a project inside the host | done: Claude Code is started by the owner | **open, not decided**: `agent start`, `layout.apply` could open a project's session in a pane; no owner need yet |
| Remote use (the hub is another computer) | not applicable | the mod's `machine` prop; presence and wake for remote panes are **not offered** (below) |

Claude Code's one open item was not a missing feature: doctor warned that 4 letters in 7 days woke a session that did
not take them. Step 0 explained it, and it is closed (12-03): see Step 0 results.

## The extension point

A new port beside `runtime_ports`, modelled on it.

- `bin/session_host_ports.py`: the neutral interface, capability names, `Unsupported`, loading by name, a feature table
  for doctor. No tool's name or syntax in it. A registry of adapters by name, as `runtime_ports.RUNTIMES` is, so an
  adapter is added by adding its module and its name there.
- `bin/session_host_<name>.py`: one adapter per host (`session_host_herdr.py` first, `session_host_fake.py` for tests as
  `runtime_fake.py` is). The only place a host's commands, JSON fields, state names and error codes appear.
- `bin/conformance_session_host_<name>.py`: what the adapter reads is still in the installed version. This needs
  `bin/conformance.py` extended (it resolves only a runtime name today, and stores results per runtime and version), and
  its outcome differs from a runtime's: no promote or pin, only "this version fails: the adapter's reads are off and an
  alert says why".
- `integrations/<app>/`: the panel, unchanged: a client of `glance`, never of the bus.
- Config: `session_hosts` in `brunna.json` (adapters in use; empty means none, and every feature that needs one says so,
  as `runtime.default: none` does). Not `hosts`, which names machines. The schema (`hub.v1.schema.json`) declares keys
  explicitly, so this is a schema edit.
- Core code asks "which capability, through whom", never "is it herdr". `tests/test_session_host_boundary.py`, scoped like
  `test_runtime_boundary.py` (code and strings, not comments, so the existing mentions in `glance.py`, `worktrees.py` and
  `gen-status-page.py` stay): a host's name, command or state word appears only in its adapter, its conformance file,
  `integrations/` and docs. The existing test is a line regex over a list of names and cannot tell a docstring from
  code, and `idle`, `done` and `unknown` are the platform's own words too, so the new test lists names and commands
  (not state words) and is checked against the three existing mentions. AGENTS.md's "tool syntax lives only in adapters" list gains `session_host_<name>.py`.

### The port

Capabilities are optional and declared (`OPTIONAL`, as a runtime's); one a host lacks is `Unsupported` and the feature
says so. Names follow the runtime port where the thing is the same.

```
panes      panes(machine=None) -> [HostPane]       what is there; raises HostUnknown when the look fails (never [] for
                                                   "couldn't look"); one atomic read where the host has one
           HostPane = (pane_id, machine, cwd, pid_hint, claimed_kind, claimed_state, claimed_session)
                      every field after pane_id is the host's claim, named so
wake       can_wake(pane_id) -> bool               the same names as the runtime's wake port, so Sessions can delegate
           wake(pane_id, text) -> bool             True = handed over; False = refused or not delivered
watch      events(since) -> iterator               state changes (bounded: see Failure)
annotate   annotate(target, key, text)             display-only
notify     notify(title, body)                     the host's own notice
report     report(target, text)                    display-only text on a pane, through the host's metadata route,
                                                   never its agent-state route (which claims authority over the pane)
```

`claimed_state` maps into the platform's existing `SESSION_STATUSES` (working to busy, blocked to waiting), not a second
vocabulary; a host's `unknown` stays `unknown`, and **for wake `unknown` is not idle** (hubbus counts it idle for routing;
a host wake must not). `HostUnknown` is "unlisted". `pane_id` is re-resolved on every call (it changes on a move; the
adapter never caches it across calls).

### Rules that hold whatever the adapter

1. **Wake needs the platform's own proof, at the moment of sending.** In order: the join (above) names one session of one
   project; the platform re-checks the OS process table that the session's recorded pid is the foreground process of the
   pane's terminal; the host says it is idle (`idle` or `done`, not `unknown`) *and* the platform cross-checks it with the
   host's detection read, since a program can claim `idle`; only then the text is sent. Any step failing sends nothing.
2. **The text is a host notice, not the runtime's wake notice.** `hubbus.wake_notice` names senders and letter ids (checked
   for form, but a sender picks its id), and a runtime delivers it through a channel that is not the owner's words (Claude's
   waiter: a hook error). `agent prompt` types it as the owner's own turn. So a host wake sends a separate fixed line: a
   count and "run brunna inbox", plain text with no backticks or other characters a shell would act on, no sender, no
   id, no project text. Tested by comparing against a letter with a hostile id. Because `hubbus.wake` today passes the
   runtime's notice into `Sessions.wake(sid, text)`, the host route cannot be built behind that signature: it needs the
   count passed through (a signature change, listed below).
2b. **The composer must be empty.** `agent prompt` presses Enter after pasting, so a half-typed message of the owner's
   would be submitted with the notice in it, and any project can cause a wake of another project's session (up to the
   daily limit). Until step 0 shows a way to see that the composer is empty (the host's read of the pane, checked by the
   platform), a host wake is not built.
3. **Confinement as for any wake.** A sandboxed project's session that is not confined has no session record at all
   (`hub-event` writes none: `_confinement`), so it cannot be joined, hence cannot be woken; the host route inherits
   that and adds no case of its own. The per-project daily wake limit (counted per delivered batch, whatever the route)
   and the per-session-per-tick limit are the runtime's, shared, not doubled.
4. **The host's socket is outside every sandbox the platform builds.** True today for the capability, service and pdf
   profiles (outbound Unix sockets denied, but for the platform's own broker sockets and the name resolver) and for a Claude session by default; it is not true if the owner sets
   `allowAllUnixSockets` in their user settings, which the platform copies into a sandboxed session. A conformance probe
   holds it (a sandboxed session cannot reach the socket), and doctor says when it can. An unsandboxed project can
   always reach it, and thereby read and type into every pane: no more than it can do with the owner's terminal today,
   and stated here so nobody adds a host call that assumes otherwise.
5. **Project mapping is by registry path, not by pointer file.** A pane's `cwd` maps to a project through
   `gitdirs.holder(cwd, registry workspaces)`; `.git` pointer files are only a claim about whose repo a folder is
   (`gitdirs.py` says so), and a sandboxed project's agent can write them. Where the `cwd` comes from (the OS, or the
   shell reporting it) is step 0.
6. **Remote panes get display only.** A `--machine` pane's cwd is a path on another computer, which the hub can neither
   resolve to a project nor check against its process table. No join, no wake, until a mapping is designed. The mod's
   `machine` prop (running `glance` there) is unaffected.
7. **Failure is bounded and local.** Every host call has a timeout and a per-tick budget (the existing lookups use 5 to 10
   seconds); `HostUnknown` or a timeout is caught per host and means "no host route this tick", never an exception out of
   dispatch (an exception from `live_sessions`, and from `Tick.can_wake`, stops a project's whole dispatch today, and
   `Tick.send` has no time budget: the host route adds its own). A host never runs inside the dispatch lock longer than
   its budget. `agent prompt --wait` and anything over ssh are not used there. The check and the send are two calls
   (herdr cannot address a pane by terminal id, and a pane id changes on a move), so the adapter re-reads the pane and
   compares its `revision` in the call that sends, and sends nothing if it moved.
8. **Display is best-effort.** annotate, notify and report failing is logged and ignored; nothing correct depends on them.
   What the status page, `glance`, `surface` or the host's sidebar shows about panes is decided per field, since a
   sandboxed project can run `glance` and sees every project: pane names and folders are not shown there, only counts
   per project; so the step-3 join is shown as counts and "ambiguous" or "failed", never which pane. Text sent to
   annotate and notify is built from counts and fixed words, never from a letter.
9. **A host's absence is a state.** No herdr installed, no server running, or a server that cannot be selected, is "no
   host route", reported by doctor, never a failed job.

## Step 0 results (measured 12-03, herdr 0.9.5 and Claude Code 2.1.334, one named herdr session, removed after)

**The Claude Code open item (4 letters woken in 7 days, not taken): explained, from the bus and the code (not a live
reproduction).** The waiter works: in all four, `hub-event.log` shows it ended `woke` (exit 2 with the notice) one second
after the wake was written. What differs is the letters: **all four are `info` letters** (a notice answering a session),
and over the last 7 days' 238 wakes the split is sharp:

| letter type | woken | delivered within 10 s (the wake started a turn) | slower, delivered by the session's next tool hook |
|---|---|---|---|
| request, question | 89 | 89 | 0 |
| info | 118 | 93 | 25 (4 over 5 minutes: the "misses") |
| done | 28 | 24 | 4 |

The notice-wake path in `hubbus` (the `not in ACTIONABLE` branch of dispatch) wakes the session that asked, and its
condition excludes a session that is `waiting` but **not one that is `busy`**; the paths for requests and questions do
not wake a busy session. A busy session receives the notice in its running turn, and the letter reaches it at its next
tool call (`via: post-tool`), which is minutes later when the turn is a long reply (the newest case: the session ran no
tool for 6 minutes). Each such wake also spends one of the project's 12 daily wakes, and the doctor's "woke a session
that did not take it" warning counts any wake whose letter was not told within 5 minutes, so it reports these. So it is
neither a broken waiter nor a changed Claude Code: it is the doctor's definition meeting a wake that was harmless and
unneeded. The sessions' transcripts then confirmed it: in all four the session was inside one long tool call
(`merge-branch`'s tests twice, a 590-second command, a 5-minute wait); Claude Code queued the waiter's notice and showed it
with the post-tool hook's letter the moment the tool returned, and a session mid-tool lists as `busy`. **Closed (owner's
choice, 12-03)**: the notice path wakes only an idle or unknown session, within an hour of the letter instead of five
minutes (`mailbox-session-first.md`, "nor while it is busy").

**Links and claims in herdr** (the join and rules 1, 5):
- `pane process-info` returns `shell_pid`, `foreground_process_group_id` and every foreground process (pid, argv, cwd).
  From these the platform can reach the OS table: `ps` of the shell pid gives the terminal, and the foreground group
  matches `tpgid`. **The terminal link exists.** (Claude Code's foreground group listed nine processes: it, its servers
  and helpers; the session's recorded pid is one of them.)
- `agent list`'s **`cwd` is whatever the shell reported** (OSC 7): a program in the pane printed an escape sequence and
  `cwd` became `/etc` while the shell was in `/private/tmp`. **`foreground_cwd` is the OS's** and stayed right. The
  adapter reads only `foreground_cwd`, or the process's cwd from `process-info`, and rule 5's mapping uses the platform's
  own record of the session's folder first.
- **A shell pane cannot make itself an agent**: `pane report-agent` from a shell pane (both from outside and from inside
  with the pane's own environment) returned success and nothing changed; the pane stayed a non-agent, and `agent prompt` to
  it is `agent_not_found`. **But the session identity is a bare claim**: running the integration hook's script by hand in
  that shell pane set `agent_session` (`claude`, `id`, `abc-123-fake`) on a pane with no agent. So `agent_session` only
  picks candidates, as the join section says, and is never proof.
- **A Ctrl+Z-suspended Claude Code** stays listed as `claude`, `idle`; the OS shows it stopped (`stat T`, `pgid` not
  `tpgid`), `process-info` shows the shell in front, and `agent prompt` is refused (`agent_not_ready`). The OS check of
  rule 1 reaches the same answer by itself.
- **The composer.** With a half-typed draft in an idle Claude Code pane, `agent_status` stayed `idle` and `agent prompt`
  succeeded: the notice went into the owner's draft and was submitted (Claude Code was not logged in, so the reply was an
  error, but the submission happened). The draft is visible only on the screen (`agent read --source detection` shows `❯
  half typed draft…`), and an empty composer shows a *placeholder* in the same place (`❯ Try "fix lint errors"`), so
  telling empty from drafted means knowing every placeholder Claude Code can show. **There is no reliable check**, which
  makes rule 2b unmeetable from the host side. (Claude's own waiter does not have this problem: it ends a hook, not a
  paste.)
- **A daemon finds herdr by session, not by environment.** From an empty environment `herdr agent list` looks only at the
  default session's socket (`~/.config/herdr/herdr.sock`) and reports `server_not_running` while another session runs;
  `herdr session list` lists every session with its state and socket, and `--session <name>` selects one. The adapter
  lists the running sessions and reads each; none running is "no host route".
- **The integration hook** (`integration install claude`, into a scratch `HOME`): it adds one `SessionStart` entry
  (matcher `startup|resume|clear|compact|fork`) *beside* the existing hooks, writes `hooks/herdr-agent-state.sh`, runs
  only when `HERDR_ENV=1` and a socket path are set (so nowhere outside herdr), uses the system `python3`, and reports the
  session id to the socket. It is a user-level hook: sandboxes cannot write user-level settings (`policy.deny_write`), and
  the hook itself runs outside the session's sandbox, so it neither conflicts with the rendered project settings nor
  widens them. Not run on the owner's real settings.
- `events.subscribe` over the socket starts (`subscription_started`) and takes one subscription per `pane_id`; no event
  arrived in the five seconds watched (the state did not change), so a delivered event is not seen.
- `pane report-metadata --source <id> --title …` sets a pane title that `pane get` shows (display only; whether the TUI
  draws it was not looked at).
- The detection manifests are downloaded into herdr's state folder (about 20 tools), from the network, on first run.

**What changes in the design.**
- Rule 2b (empty composer) has no host-side check, so **step 5 (wake through herdr) is dropped from the plan** for Claude
  Code, not just made opt-in; it comes back only if Claude Code or herdr offers a way to know the composer is empty
  (a herdr API, or a runtime signal). The Claude Code gap it would have filled is better closed on the Claude Code side
  (the open item above).
- Steps 2 to 4 (panes, the join, annotate and notify) stand and are what herdr support means for the platform: seeing,
  showing, and telling the owner inside herdr, with nothing typed into a pane.
- Rule 5 and the adapter read only `foreground_cwd` and the process table.

## What the core changes (once)

Not "none" for the first host: these are the edits that make the port, listed so a review can hold them to a minimum.

- **Only if step 5 is reopened:** `runtime_ports.Sessions`: `wake`, `can_wake`, `wake_gap` gain a fallback to the host route for a session whose own wake
  cannot be handed over. Two decisions belong to step 5, not here: what `can_wake` means on the host route (the runtime's
  means "a waiter heartbeats" and ignores busy, which `hubbus` handles later from `session_status`; if the host's included
  "idle", a busy session would stop being a candidate), and that `wake_gap` reports the runtime's gap and the host's
  separately, so a runtime bug stays visible instead of being hidden by the fill.
- **Only if step 5 is reopened:** `hubbus`: `hubbus.wake` passes the notice's inputs, not only its text; `Tick.can_wake` and the send are bounded and
  their exceptions caught per host; the host route is excluded from the notice-wake path (an `info` letter with
  `to_session`) and the held-holder path unless step 5 says otherwise.
- `conformance.py`, `hub.v1.schema.json`, `bin/agenthub` doctor (the feature table), `AGENTS.md`'s adapter list.
- The contracts and surfaces that carry pane counts (`glance.v1`, `session-surface.v1`, the status page), and the
  per-project wake flag of step 5 (a registry field the platform owns: `registry.PLATFORM_OWNED`, never changed by
  `manifest.update`).
- The conformance probe that a sandboxed session cannot reach the host's socket: owned by step 2.
- `alert.py`'s `CHANNELS` is **not** touched: a host's `notify` is display, an owner alert still goes through the alert
  channels. It exists for people who watch the host and want a notice there, without the mod's polling.

## Order of building

Each step ends where the tool can be measured, lands with its test and a note here. Blind review of the code before each
merge.

0. **Measure what is left**: done 12-03, results below. Two things are not measured and move to the steps that need
   them: `--machine` against a second computer (step 1's remote rule stands without it) and Linux in the test container
   (step 2's conformance).
1. **The port and a fake**: `session_host_ports.py`, `session_host_fake.py`, the registry, the config key and schema, the
   boundary test, the doctor rows ("no session host" is a state), the `conformance.py` extension. No behaviour change.
   **Built 12-03.** As built: an adapter is found by its module name (`session_host_<name>.py`) and counts only when its
   `NAME` is that name (a helper module beside them is not one), so a new host edits no file of the port; one that fails
   to load is `BrokenAdapter`, left out of the list and a bad row in doctor, never a crash. `TEST_ONLY` keeps the fake out
   of what doctor offers and refuses it in use. Capabilities are inferred from the functions an adapter has, as a
   runtime's ports are, and a half-implemented one is `MissingFunctions`. A host's version is used only once
   `conformance.py host <name>` recorded a result with no fail or error and at least one check run to a pass
   (`<state>/session-host-conformance/<host>/<version>.json`): unchecked, failed or unreachable, `reads_off` says why
   (kept 60 s, so a tick asks once) and every capability is off. Every call goes through `session_host_ports.call`: only
   the named capability's own functions, bounded by `CALL_TIMEOUT_S` or the caller's deadline, caught per host, an
   adapter's error said by its kind (`HostUnknown`'s text is the adapter's fixed words). Config: `session_hosts`, a list of adapter names. Doctor: one info row when none is in use; per
   host, a bad row for an unknown name, an info row for "no host route now (why)", else its feature table (each feature
   "not built yet" until its step sets `BUILT`). The boundary test looks for a host's use (its command as a list item or
   with a subcommand, its environment variables, its socket), not its name, so the mentions in words stay.
2. **herdr: panes, read only** (`session_host_herdr.py`, `session_host_conformance` with a minimum-version check): counts
   per project on the status page and `surface`. No join, no wake.
   **Built 12-03.** `session_host_herdr.py` reads `herdr session list --json` for the running sessions (a name that could
   be read as an option is skipped) and one `herdr --session <name> api snapshot` each (panes with their agent, agent
   status, reported session identity, and herdr's version), every command with `CALL_TIMEOUT_S` and the caller's
   `HERDR_*` variables dropped; a pane's folder is only `foreground_cwd`; `working`/`blocked`/`idle`/`done`/`unknown`
   map to busy/waiting/idle/idle/unknown; any odd answer, or one session that can't be read, makes the whole look
   `HostUnknown` in fixed words. Remote machines are not read. Checks (`conformance_session_host_herdr.py`):
   `version-floor` (0.9.5, the version measured) and `snapshot-shape` (id, `foreground_cwd`, a known state, the
   snapshot's version the one herdr says, over every running session, and no pane anywhere is an error, never a pass),
   both safety; the platform job `brunna/session-hosts` (every 15 minutes) checks a newly installed version of each
   host in use (`conformance.py hosts`), tries again a version whose checks only erred (a slow or stopping herdr), and
   keeps failing while the installed version hasn't passed. One look at herdr has `CALL_BUDGET_S` (15 s) in all, and
   every herdr command inside it. A pane in a worktree herdr made outside the project's folder counts as outside any
   project (rule 5: no pointer file is read); step 6's worktree events are where such worktrees get mapped. Counts:
   `session_host_ports.pane_counts` maps each pane's folder to the registry workspace holding it (`gitdirs.holder` over
   `hubconf.workspace`), panes and claimed agents per project and outside any; the status page has a section, glance
   carries `session_hosts` (glance.v1) and `brunna surface` the session's own project's `host_panes`
   (session-surface.v1), counts only, read from the status page's last tick (a session never calls the host). Rule 4:
   conformance_claude's sockets check already holds that a sandboxed session can't reach local sockets; doctor warns
   when the owner's own setting opens them (the runtime's `local_sockets_open`) and a sandboxed project exists. Measured
   end to end against herdr 0.9.5 (checks recorded into a scratch state, a pane in a project's folder counted for that
   project). Not measured: herdr on Linux (the tests answer from recorded JSON and run there), and whether herdr's TUI
   draws anything of this (nothing is drawn yet).
3. **The join**: a pane to a session, with the platform's own check, shown (not acted on) in the status page and doctor.
   Where it fails or is ambiguous it says so.
   **Built 12-03.** A new capability, `join` (`pane_shell(pane_id)`: the pid of the shell the host started for the pane;
   herdr's `pane process-info` `shell_pid`). For each pane the host says runs an agent, `session_host_ports.join` takes
   as candidates the session the host claims (`claimed_session`, in each runtime's ids) and every recorded session
   (`runtime_ports.open_sessions`, start times already checked) whose process sits on the pane's terminal; then, from one
   `ps` (`tty`, `pgid`, `tpgid`, `stat`), keeps those whose recorded process is on the terminal the pane's shell holds, in
   its foreground group, and not stopped. One left: joined; more: ambiguous; none: not verified. The pane's shell must be
   a child of the host's own server (the adapter's `server_process(args)`: herdr's is `herdr … server`), so a shell pid
   the host names can't point at another terminal; a recorded process whose start time isn't its record's (a reused
   pid) is no candidate; a session or a terminal two panes share makes both ambiguous; past the caller's deadline the
   join says so (`join_why`) instead of giving partial counts. A Codex session (its records are one shared process) comes
   out ambiguous or unverified here: the identity route alone can't make a join, since every candidate must pass the
   terminal check, so Codex in a host waits for a record of its own per terminal. Nothing is kept between
   looks (a moved pane or a restarted agent is simply joined again), and nothing acts on a join: the status page shows
   matched / ambiguous / not verified per project, glance carries the same counts, doctor one row per host. Measured
   12-03 on herdr 0.9.5 with Claude Code 2.1.334 in a probe pane: joined by the process route alone (herdr's
   integration hook not installed); after Ctrl+Z herdr still said `claude`, `idle` and the platform said not verified. A
   Desktop app session has no terminal and is never joined. Not measured: a session started inside another's terminal
   (ambiguous by design), and a host other than herdr.
4. **annotate and notify**: a project's open-letter count in herdr's sidebar and an owner item as herdr's notification,
   through `report-metadata` and `notification show`.
   **Built 12-03.** `annotate(pane_ids, key, value)` and `notify(title, body)` in the port (an adapter may add `notes()`:
   what the owner sets in the host itself, shown by doctor). Each status page tick, `session_host_ports.display` writes
   each project's open-letter count by the panes of that project (`brunna_mail`, none when there are none), and when
   items needing the owner appeared since the last tick, one notice with their number ("2 new things need you": never an
   item's text or id); the first tick for a host only remembers what is there
   (`<state>/session-hosts/notified.json`). Best effort: what fails is logged, never the page's failure. herdr: a token on
   each workspace holding the project's panes (`workspace report-metadata <w> --source brunna --token brunna_mail=N
   --ttl-ms`, 45 minutes so a count the platform stopped writing goes away; cleared with `--clear-token`), read from the
   pane id's workspace part, which `snapshot-shape` now checks; a notice in every running session
   (`notification show … --sound none`). What herdr shows is the owner's: per herdr's docs (0.9.5) a workspace token is
   drawn in the sidebar only when `[ui.sidebar.spaces] rows` names it (`$brunna_mail`), and notices are off until `[ui.toast]
   delivery` is set (measured: `shown: false, reason: disabled` by default); doctor says both, and the platform never
   edits herdr's settings. Measured on the probe: the token set and cleared, the notice refused while off. Not seen:
   the token drawn in the sidebar (that needs the owner's setting).
   After the code review (same day): `display` works from the tick's own look (`pane_counts(looked=…)`), so the host is
   read once a tick; a part the page couldn't read this tick (the bus, what needs the owner) is left as it was, never
   shown as nothing; what was seen moves on only when the notice was shown or the host's notices are off, so news
   isn't lost to a slow host; the notice goes first; the counts of projects sharing one workspace are added up and a
   workspace set last tick and now at 0 is cleared (annotate takes every project's panes at once and returns the places
   it set); nothing is started past the deadline, every herdr command inside the call's budget; one run at a time (a
   lock), a host no longer in use forgotten (`<state>/session-hosts/shown.json`); what failed is kept for doctor
   (`problems.json`).
5. **Wake through herdr: dropped** (step 0 results: no reliable check that the composer is empty, and typing into a
   draft is the one failure that costs the owner their words). Kept here with its prerequisites in case a way appears:
   rules 1 to 3 and 2b, opt-in per project, the `can_wake` and `wake_gap` decisions above.
6. **report** (a platform run shows in a pane) and **worktree events** feeding the sandboxed-worktree notice.
   **report built 12-03.** `report(pane_id, key, value)`: while the platform answers a session's mail with its context
   in a background fork (a `resume` within `RESUME_TIMEOUT_MIN`, its letter not yet replied to or closed:
   `hubbus status --json`'s `resuming`), the pane joined to that session gets the fixed word `mail` under `brunna_run`
   (herdr: a pane token, `pane report-metadata <pane> --source brunna --token brunna_run=mail --ttl-ms`, never the
   agent-state route), taken away when the fork is done; only joined panes, so a claim alone never earns one. herdr
   draws it on the agent's row where the owner's `[ui.sidebar.agents] rows` name `$brunna_run` (doctor says so).
   Measured on the probe: set and cleared. It shows rarely: a reply to a session that is still open and idle is told
   through the session's own wake first, so a fork with its context runs mostly for a closed session, which has no pane;
   what reaches a live pane is a session the wake couldn't reach. A pane gone since (closed, or moved: its id changes)
   is never written to, its word left to its lifetime; a workspace token likewise, and each place is written on its own
   (herdr answers `workspace_not_found` / `pane_not_found` for one that is gone, measured), so one gone place never stops
   the rest. **Worktree events: not built.** herdr gives them only on its socket
   (`events.subscribe`, no command), so a notice sooner than the status page's tick needs a long-running client of
   herdr's socket protocol as a platform service; the status page already finds a sandboxed project's worktrees outside
   its folder, herdr's included, every tick (`worktrees.outside_its_folder`, 12-03). The gain is minutes, the cost a
   second herdr interface to keep in step with its versions; left for the owner to ask for (Open).

Not on this list on purpose: refusing herdr's worktree creation (no veto exists, and the 12-03 decision is to say, not
ban), installing herdr's integration for the owner, remote presence and wake, starting sessions in panes, and any second
host before the port has run with one.

## Open

- **Step 5 is dropped; the owner may reopen it.** Reopening needs a way to know the composer is empty.
- **herdr's worktree events are not built** (step 6): the status page's tick already says when a sandboxed project's
  worktree is outside its folder; a sooner notice needs a client of herdr's socket as a service. The owner's call.
- **The Claude Code wake misses** are closed (12-03): a notice now wakes only an idle session, within an hour of the
  letter (`mailbox-session-first.md`, "nor while it is busy").
- The name `session_hosts` and the adapter file names are proposals; settle at step 1.
- ~~Whether the join needs herdr's integration hook~~: no, the process route is enough for Claude Code (measured 12-03);
  the hook's identity is only a second candidate.
- ~~The `pane_id` to session binding on a move or restart~~: there is no binding; each look joins afresh (step 3).
