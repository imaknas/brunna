# Work items: a plan cut into pieces that sessions take, kept by the platform

> Design r4 (12-04), not built; paused by the owner on 12-06. Asked by the owner (12-04): with several sessions open in one project, work the owner
> adds during a session isn't reliably recorded, and the sessions don't know how to split the work. Plans exist
> (`plan.md`, `roadmap.md`), but they aren't cut into pieces anyone can take. The owner's decisions in that conversation:
> a light list kept by the platform rather than a ticket system like Jira; sessions cut a plan into items themselves,
> and **the owner doesn't review the cut** (reviewing the cut would slow the work): the owner reviews the design, not
> the items. Also 12-04: the merge gate is not made heavier for this; items read what merges record (section 5).
>
> r4 after four blind reviews and a narrow check (section 10). One question is the owner's (section 6.2); until answered the design
> goes on with the default given there.

## 1. What is missing today

- **Nothing says who is doing what.** The platform knows which sessions run in a project (their process records,
  `.live`, with the folder, the last hook and what each is doing) and the status page computes "two branches change the
  same file", but only the mailbox's routing and the owner's page read them. A session starting work sees neither.
- **A plan file can't carry it.** Each worktree has its own copy of `plan.md`: a box ticked in one is seen by the others
  only after that branch merges, by which time both may have done the same piece, and two sessions ticking boxes
  conflict at merge. Who holds a piece has to live outside the branches, where every session reads the same thing:
  in the platform, as the mailbox does.
- **Work the owner adds in a session can be lost.** Something asked mid-session and never finished (the session was
  compacted, ended, or moved on) leaves no trace unless the agent wrote it down. Merged work is already recorded by git
  and `session.report`; unfinished added work is what goes missing.
- **The notes reminder is per project, not per session.** `memory-nudge.py` compares the project's newest note with the
  commits after it, so one session's note silences the reminder for every other session's commits.
- **Agent to-dos already have a home that drifts.** The librarian writes `[agent]` lines into each STATE.md from the
  notes (dozens in the busiest projects). A second list beside it, with no rule between them, would make two lists that
  are closed at different times.

## 2. The shape

A **work item** is one piece of a plan that one session can finish and land with one `brunna merge-branch`. Items are
kept per project on the bus (the same append-only log as the mailbox), so every session of the project reads the same
state the moment it changes, whatever worktree it is in.

`plan.md` and `roadmap.md` stay what they are: the narrative, for people, with the reasons. Items point into them; they
never replace them.

The name is **work item** and the command is `brunna work`, not `task`: "task" already means an owner to-do
(`brunna send --type task`, the Principal Handoff Tasks spec), which is the owner's to do. Items are the sessions' to do.
An item that needs the owner raises an owner question or to-do the usual way.

**One list for agent work.** In a project that keeps items (it has at least one), items are the list of what agents
have to do. The librarian is given the project's open and recently done items as data and writes no `[agent]` line for
work an item covers; agent-doable work it finds in the notes with no item becomes an item (`origin: notes`), written by
the platform from the judgment point's answer, not a STATE.md line. STATE.md keeps the owner's to-dos and what is
undecided. A project with no items keeps today's `[agent]` lines unchanged. The `[agent]` lines a project already has
when its first item appears stay, and the librarian keeps closing them as today; only new agent work becomes items, so
the old lines age out rather than being converted. `gen-todo`, which collects `[agent]` lines across projects into
`todo.md`, also lists each project's open items, so agent work doesn't drop out of `todo.md`. (Section 9, step 5.)

### 2.1 An item

| Field | What it holds |
|---|---|
| `id` | `w<MMDDhhmm>-<12 hex>`, picked by the command that adds it (as an outbox letter's id is, `outbox_id`), so a sandboxed `add` knows its id at once; 48 random bits make a collision practically nil, and one is refused at apply like any other refused op (section 7) |
| `title` | one line: what lands when it's done (the way a commit title says what changes) |
| `done` | optional: how a session knows it is finished, when that isn't obvious from the title |
| `area` | optional: the paths or globs it is expected to change |
| `after` | ids it waits for |
| `plan` | optional: where in a plan it comes from, `path#heading` |
| `origin` | `plan` (cut from a plan), `added` (work the owner added in a session), `notes` (from the librarian, section 2) |
| state | `open`, `taken` (by a session, since when, on which branch), `done` (by whom, with a note), `dropped` (with why) |

New limits, which nothing on the bus has today: title 200 characters, `done` 1000, note 1000. At most 300 items not
done or dropped per project; past that `add` is refused with the count.

**Item text is a writer's claim.** Wherever an item is shown to a session it is marked as data, as a letter is: it was
written by an agent, not said by the owner. On a runtime whose injected context outranks the user (`LETTERS_AS_NOTICE`,
Codex today) hooks show ids and counts only, never a title or `done`, with a `brunna work list` pointer, as `mail()`
does for letters; and only at the events in `TELLS_ON`.

### 2.2 Size

The rule the sessions cut by: **one item = one branch merged once.** Larger than that, split it; a piece that needs
another first gets `after`. Smaller things (a typo, a tweak the owner asks for in passing) are folded into the item the
session already holds and need no item of their own.

### 2.3 On the bus

One new event type, `work`, with the operation in the payload (`add`, `edit`, `take`, `release`, `done`, `drop`).
Every operation gets its own event id (the table's ids are unique and `publish` drops a repeat silently, so a take,
release and take again must not reuse one). The op's id is picked by the command that issues it and carried with it,
the sandboxed op's file included, in a shape of its own that no other writer uses (`o<MMDDhhmm>-<12 hex>`, refused
otherwise), and stored namespaced as `work:<project>:<op id>`, as the outbox's `publish` op stores `outbox:<project>:…`:
a project can't pre-write an id the platform will use for anything else. Inside the write's `BEGIN IMMEDIATE`, before
the compare-and-set, an op whose namespaced id is already on the bus as this project's `work` event counts as applied,
with no new event. A refusal is recorded under the same id (a `work` event with the refusal, which the fold ignores),
so an op told refused can't be applied later from a file that wasn't removed.

- **Who may write.** Only `brunna work` (CLI, MCP tool, the sandboxed op, section 7) and the librarian's write for
  `origin: notes`, which the platform writes with the project as source; the outbox op refuses `origin: notes`. The
  project is decided by the folder (`project_of`), never by what the call says. Events count only when their source is
  the project (any of its names, as `own_names` sees them for letters, so a renamed project keeps its items). `work` is **not** added to `hubbus publish`'s choices, whose `--source` is free
  (`tests/test_scheduler_events.py` excludes it as it does `message` and `record`), and event jobs can't trigger on it:
  `registry.py` rejects it as a trigger type. An unsandboxed process can already write any project's bus rows; this adds
  nothing to what it can do, and a sandboxed one writes only its own project's.
- **Validated when written, never at replay.** Take, takeover, release and done are compare-and-set: the `ps` lookup
  (liveness) is done before the lock, then the item's current state is checked and the event written inside one
  `BEGIN IMMEDIATE`, as `take_file` does for outbox files. Only validated events are written, so the fold is simply "the
  latest event wins", and replaying it needs no liveness.
- **If the bus is lost.** A corrupt bus is moved aside and a new one started (as for letters); items then vanish until
  the nightly backup's copy is restored (`bin/backup.py restore`), which the status page's red state already prompts.
  Items are longer-lived than most letters, so step 1 adds the restore of the bus to doctor's advice for that case.

## 3. Taking and letting go

- `brunna work take <id>`: the item is now held by this session, with the branch its folder is on. A session may hold
  more than one.
- **A take needs a holder the platform can judge.** The holder is the session's presence id (`Presence.sid`): the
  runtime's session id when there is one, which is also what the platform's MCP server uses when its environment
  carries it, so a session holds under one identity whether it calls the CLI or the MCP tool; an MCP server's `mcp:` id
  only when no runtime session is known, and then only while `mcp_process` finds that very process and its presence row
  names this project. With neither (`runtime.default: none`, a person at a terminal, a session whose hooks never ran)
  `take` is refused with the reason: unlike an ack, a take must be able to end. The same holds inside the sandbox
  (section 7).
- **A take holds while its holder is live.** Checked in this order: a presence row marked ended (`via = 'ended'`, the
  end hook) ends it, whatever `Live` would say; then `Live` (one `ps`, not the records alone), or `mcp_process` for an
  `mcp:` holder. Where `Live` can't judge (a runtime with no sessions port, or the `ps` lookup failing, which counts every
  session live) a take ends at the end hook, by release, or by takeover.
- **When the holder ends**, the item is open again and keeps `last: {session, branch, ended}`. What the next taker is
  told depends on what happened under it (section 5): with merges linked, "merged as …: probably done, check before
  redoing it"; with none, "branch … may hold work in progress: look at it first", or, for a take made in the main
  checkout (branch `main`, which `merge-branch` never merges), "taken in the main checkout: look at its uncommitted
  changes". Worktrees are cleaned after 14 days idle, branches are kept. A session that comes back (a later hook clears
  its end) gets the item back only if nobody took it meanwhile; that is intended.
- **Taking over.** An item held by a holder that has had no hook for `work.takeover_idle_hours` (default 24; a hub.v1
  schema entry), or by an `mcp:` holder whose presence row was pruned (runtime sessions' rows are never pruned), can be
  taken with `take --over`. The old holder is told on its next hook that the item moved and to whom.
- `brunna work release <id> --note "where it stands"`: open again, with the note shown to the next taker.
- `brunna work done <id> [--note]`: by the holder, or by any session of the project: the owner may have told another
  session to finish it. A holder that didn't close it is told on its next hook.
- `after`: `take` of an item whose `after` items aren't done says which are open, and takes it anyway. Lists put ready
  items (open, everything in `after` done) first.
- **Gated sessions** (a sandboxed project's session on a runtime version that failed a safety check) neither take nor
  are shown items: their `work` ops are read past, as their acks are, and nothing is told to them (they get no hooks'
  text at all).
- **Platform runs** (the headless mailbox handler, background forks, lease sessions, event and agent jobs) never take
  items and aren't shown them: the CLI refuses under `hubbus.platform_run()` or in a confined run, and the MCP tool is
  not in `HANDLER_TOOLS`.

### 3.1 Duplicates and overlap (warnings, never refusals)

- `add` prints open items with the same `plan` anchor or an overlapping `area`, so a session about to cut a plan another
  session already cut sees it.
- `take` prints items held by other live sessions whose `area` overlaps this one, and branches of live sessions that
  change files in this item's `area`. The branches' real diffs come from the worktree scan the status page already runs
  each tick (`worktrees.overview()`), which today is only rendered: step 1 keeps its result per project in the
  platform's state, and copies the project's part into the sandboxed view (section 7).
- The merge gate settles real conflicts; none of these refuses anything.

### 3.2 Ageing

Ready items nobody touched for 14 days drop out of the session-start list into a count ("and 9 older ready items"),
still in `brunna work list`. From step 3 (it needs that step's `project_git` op), an item whose `plan` anchor is gone
from the plan file on main is marked "its plan step is gone". Re-cutting a plan heading (adding items with that anchor) lists the heading's open items so the session drops the
ones it replaces.

## 4. How a session knows to cut and to take

Three layers, as the mailbox has: the rules say what to do, the platform puts the list in front of the session when it
matters, and the record of merged work is the platform's whatever the session did (section 5).

### 4.1 Rules

The managed block every project's rules file gets (`templates/agent-instructions.md`) gains a short paragraph:

- when a plan with two or more steps is approved, cut it into items before writing code, take the first and start; the
  owner doesn't review the cut;
- before starting work, `brunna work list`; when what the owner asked matches an open item, take it;
- work the owner adds that will land in a merge of its own is an item (`brunna work add --take`); one that can't be
  finished in this session is still added, untaken;
- after merging, `brunna work done <id>` when the item is finished; stopping before it's finished,
  `brunna work release <id> --note`;
- more work found while doing one: add items for it, don't do it silently inside the current one;
- opening child sessions for parallel work: cut the items first, and put one item's id in each child's prompt for the
  child to take.

How to cut (size, `area`, `after`, `plan`) is a rules topic read when needed, `brunna rules work`
(`templates/rules/topics/work.md`).

### 4.2 Shown when it matters

A new handler, `work`, in the neutral lifecycle layer (`bin/hub-event`). It is in `NOT_IN_FOLDER`: it runs no git and no
script of the folder and reads its state from the bus. The only files of the folder it touches are a sandboxed
session's own pending `work` ops in the outbox, read through `nofollow` and applied as section 7 says (not through
`take_file` as it stands, which refuses and removes any file it can't apply);
never the sandboxed view, which the project can write and which only the CLI inside the sandbox reads. It is in `worktree()`'s step list (linked worktrees, the parallel-session case, don't go through
`HANDLERS`), in `GATED_OFF` and in `worktree()`'s own gated step lists, and checks the platform-run guard itself, as `mail_text` does. It honours `TELLS_ON` and
`LETTERS_AS_NOTICE` (section 2.1).

What triggers the lines is **another live session in the project**, not whether anyone has used items yet: two sessions
that never ran `brunna work` are exactly the case this is for. Defined here rather than borrowed from the mailbox's
`active_sessions`, which counts only sessions seen in the last 5 minutes and drops runtimes that are told only at start:
presence rows under the project's names, not ended, seen within `work.takeover_idle_hours`, live by `Live`, not gated,
not the asking session. An MCP row counts only when no runtime session's presence shares its folder and process, so a
session never sees its own MCP server as another session.

1. **Session start**, when another session of the project is live or the project has items: the other live sessions
   (branch, idle time, the item each holds if any); what this session holds, in full; ready items; waiting and aged
   items as counts. At most 12 lines, the rest as counts and `brunna work list`. With other sessions live and no items:
   "N other sessions are working here (branches …): before starting, cut your work into items or take one
   (`brunna work list`, `brunna rules work`)". **After compaction** only the held items in full and the rest as counts.
   A project with one session and no items gets nothing.
2. **After a commit-like command** (the A8 hook's test, `GIT_WRITE`: a command whose text is a commit or push), when
   this session holds no item and another session of the project is live: one line, once per session, "this session's
   work isn't under a work item while another session is working here: take one, or `brunna work add --take`".
3. **After a merge of this session's** (from the bus, not from the command: the first hook after a `session.report`
   with `merged: true` naming this session, or this session's held items' branch, past the session's own "told up to"
   mark for merge reports, so it is said once): "you hold w…: finished?
   `brunna work done w…`"; and when open items' `area` overlaps the merged files, "did this finish w…?". A merge
   started in the background, or a sandboxed one whose report lands a minute later, is told when the report is there.
   `merge-branch` itself is not changed for this.
4. **Told once**: an item this session held was taken over or closed by another session; an `after` it waited on is
   done; an op of its own was refused at apply (section 7).

Telling "after compaction" from any other start needs the start's kind, which `HubEvent` doesn't carry today and Claude
Code's `parse_event` drops: step 2 adds a neutral `HubEvent.source` (`startup`, `resume`, `compact`, or unknown) and maps
it in each adapter that has it; with it unknown, every start gets the full list.

**Plan approval.** A new neutral event, `plan_approved`, which an adapter declares in `EVENTS_MAPPED` when its tool has
one: Claude Code's hook after the plan-mode exit tool. The handler's line is "cut the approved plan into work items
before starting" (wording in the handler, never in the adapter). Codex has no such event; its sessions rely on the rules.
In linked worktrees Claude Code's hooks are the user-level set, so this line reaches them only after the owner's
`brunna upgrade` brings that set up to date (`user-settings --update`); doctor already says when it is behind. To
measure in step 3 before relying on it: whether Claude Code's hook after the plan-mode exit tool fires only when the
plan is approved.

**Plans changed outside plan mode.** At session start, for each plan file that items point at (`plan`), when the file
changed on main after the newest item cut from it: "plan.md changed after its items were cut: look for steps with no
item". Read through a `project_git` op (the platform runs no git in a project's repo itself).

`brunna surface --json` (session-surface.v1) gains an optional `work` field (held ids, ready and taken counts) for display
adapters, for served sessions only: a sandboxed session's surface stays `served: false, why_not: no_bus_access` with
nothing else, as the contract says. Adding a field keeps v1.

### 4.3 MCP

A `work` tool on the platform's MCP server (`list`, `show`, `add`, `take`, `release`, `done`, `drop`, `edit`), for
agents that reach the platform only through MCP. Its holder is the server's presence id (section 3): the runtime's
session id when its environment carries one, the `mcp:` id otherwise. The tool confirms the holder on every call and
refuses a take when it can't be confirmed live: the server computes its id once, at start, so a runtime that changes a
session's id while the process runs (step 2 measures whether `/clear` does) would otherwise hold under an ended id.

## 5. What merges record, read by items

The merge gate is not made heavier for items (the owner, 12-04). `brunna merge-branch` changes in two small ways, both
for its record, not for items:

- `session.report` gains `session` (`current_session()`, when known); adding a field keeps v1;
- a failed `publish` of `merge.done` or `session.report` is reported (today its exit code is dropped).

Everything else is **derived when read**, with no events written:

Only `session.report`s with `merged: true` and a branch count (the lease runner publishes reports with no branch, which
are handovers, not merges).

- **Merges under an item**: the project's merge reports on the branch the item was taken on, inside the item's window:
  from the take to the item's next `work` event (done, release, takeover or another take), since a holder's end isn't
  recorded with a time of its own (a Desktop worktree branch lives for the whole session and merges
  many times, so a later item on the same branch must not inherit earlier merges). When both are known, the report's
  `session` must be the holder's. Shown with the item, and to whoever takes it next.
- **Merges under no item**: the project's merge reports that no item's window claims. They are listed as
  "merged with no work item" in `brunna work list --done` and on the status page, so merged work nobody planned is
  visible beside the items without anyone writing an item for it.

Because it is derived, a sandboxed project's merge needs nothing more: its reports arrive through the outbox as today,
with their stored ids, and are read the same way. Its report's `session` is the project's own claim, as everything in
its outbox is; it can only misattribute its own merges among its own sessions. And another way of landing work (the background gate, a pull request
path) feeds items as long as it writes the same report.

Whether an item is finished stays the session's word (`brunna work done`): a merge may be part of an item.

## 6. Work the owner added and nobody finished

### 6.1 What the design does without the owner's decision

- The rules (4.1) say to add an item for added work, even one this session can't finish.
- At session start after compaction, one line: "if the owner asked for anything before compaction that isn't done and
  has no item, add it now (`brunna work add`)". The compacted summary is what the session has left; this is a nudge, not
  a guarantee.
- The librarian, nightly, turns agent-doable work it finds in the notes into items (section 2), so what a session wrote
  in its notes but not as an item still reaches the list.
- **Work left with no item**, mechanical, no model and no message text: a linked worktree whose branch has commits not
  on main (or uncommitted changes), that no session is using, and that no open or taken item's branch claims, is shown at
  the next session start in the project and on the status page as "work left with no item: branch …, N commits". The
  data is the worktree scan section 3.1 keeps, which gains a commit count (`rev-list --count base..branch`) in its
  `project_git` op; "no session is using it" is the scan's existing check of processes whose folder is inside it
  (`worktrees._cwds_in_use`). Work left in the main checkout isn't covered. This catches added work that was started and
  abandoned, whatever the agent wrote.

The first three depend on the agent having written something; the fourth catches only work that was started.

### 6.2 For the owner: may a model read the owner's messages to find added work?

The only capture that doesn't depend on the agent is a judgment point at session end (and before compaction) that reads
the owner's own messages in that session (`hublib` already tells real human messages from the rest), the session's
items and its commits, and answers with proposed `origin: added` items, which the platform writes. A session that ended
with no hook is read in the nightly pass. Today the platform deliberately sends no conversation text to a model (the
weekly review sends statistics only), so this is the owner's call:

- **yes**, with the model the platform's judgment points use;
- **local models only**: on a machine with a local provider configured, otherwise off and said so;
- **no**: section 6.1 is all there is.

Until the owner answers, the design builds 6.1 and not this.

## 7. Sandboxed projects

A sandboxed project's sessions can't reach the bus. As with mail:

- a new outbox op, `work`, carrying the operation and the item id the command picked; `hubbus dispatch` applies it as
  that project, validated as the CLI's is (section 2.3);
- **the holder in a sandboxed op is a claim inside the project**: `own_session` confirms only that the hooks saw that
  session there, so any process in the project's sandbox (its services and jobs included) can name one of its sessions.
  That stays inside the project. A runtime session id is confirmed with `own_session`; an `mcp:` id, which `own_session`
  never confirms, with `mcp_process` and a presence row naming this project (the checks the presence op already makes).
  A take whose holder isn't confirmed is refused, never applied with no holder;
- a view, `.git/brunna/work.json`, written back by dispatch beside `inbox.json`, carrying the derived state (taken or
  open, live or not, merges under each, the project's part of the worktree scan), since the sandbox can't judge
  liveness. Only the CLI inside the sandbox reads it;
- **applied at the next hook, not only by dispatch.** Dispatch applies outbox files once a minute, which would let two
  sessions take the first item of a fresh cut and both start. So the `work` handler, which runs outside the sandbox,
  applies this session's pending `work` files at its next hook:
  - it reads the outbox of the project's workspace (`hubconf.workspace(project_of(cwd))`, not the worktree's folder,
    whose `.git` is a file);
  - `work` files are named with a prefix of their own and a hash of the sending session, so the hook opens only this
    session's files, at most 20 per hook, and other sessions' files can't fill that budget;
  - each file is read once, through `nofollow` (no links followed, a regular file only, as `hook_view` already does for
    the mail view), and `take()` is given the allowed ops (`work` only) and the hook's own session, checked on the bytes
    it parsed: a file swapped between a listing and the read can't become a `send` or another session's op. A file
    whose op or session doesn't match is left untouched for dispatch: no refusal, no removal;
  - the hook and dispatch's `take_outboxes` share a per-project outbox lock kept beside `dispatch.lock` in the bus's
    folder (never in the project's folder). Both only try it: the hook, when it is held, leaves the files to dispatch and
    says the op is still queued; dispatch, when it is held, goes on to the next project, so no hook and no project can
    stall another project's dispatch. With the op ids of section 2.3, a file read by both anyway is applied once;
  - after applying, the hook rewrites `work.json` (as `hook_view` rewrites the mail view), so a `release` or `done`
    right after a confirmed take is checked against the new state. It never reads the view as data.

  Which hook: Claude Code's after-tool hook matches only shell commands, so the `brunna work` command's own hook
  confirms it; an MCP `work` call in a sandboxed project waits for the next shell or prompt hook, or for dispatch. On a
  runtime whose after-tool text doesn't reach the model (`TELLS_ON`), the confirmation comes at the next event that
  does. The command itself says the op was queued and when it will be confirmed;
- an op refused at apply (another session took the item first, a collision) is kept for the session that sent it and
  told by its own `work` handler (item 4 of 4.2), not through `outbox_refused`'s `info` letter, whose single delivered
  flag would let any session's hook take it; the `work` op has its own refusal path. An op with no session to keep the
  refusal for (its session isn't confirmed, or the file doesn't parse) is refused through `outbox_refused` as any bad
  outbox file is today. A gated session's ops are read past and it is told nothing (section 3);
- in the same change, the two comments that say hooks read nothing a project can plant are brought up to date
  (`hub-event` above `AS_PROJECT`, and `bus-sender.md` on hooks reading and writing only the bus): reading the project's
  own outbox and view through `nofollow` is what the folder rule allows (projects-and-repos.md section 4).

## 8. What the owner sees

- The status page: per project, items taken (by whom, how long idle), ready, waiting, aged, done in the last 7 days,
  merges with no item, and items whose holder ended with a branch left behind.
- `brunna glance --json` (glance.v1): an optional per-project `work` count, for the herdr and Claude Code mods. Adding a
  field keeps v1.
- STATE.md: no copy of the list (section 2's one-list rule).

## 9. Steps, each standing on its own

0. **Baseline**, before anything is built, for the last 4 weeks, per project: days with two or more sessions working at
   once (from the session records, `bin/sessions.py`: the bus's presence table keeps only each session's last hook);
   pairs of merges from different branches within 24 hours that change the same files (the bus's `session.report`s);
   `[agent]` lines in STATE.md and how long they stay open. Kept in the design, section 1.
1. **The store.** The `work` event and its fold, the compare-and-set writes, ids, limits, `brunna work list|show|add|
   edit|take|release|done|drop`, holders and liveness, takeover, ageing (without the plan check), the warnings of 3.1
   with the worktree scan kept per project, the MCP tool, the sandboxed op and view, refused ops kept for their session,
   the contract and registry changes, `session.report`'s `session` and the checked publish, the derived merge reads,
   doctor's advice for a lost bus. Tests: a take refused with no judgeable holder; a take ending at the end hook even
   where `Live` can't judge; takeover only past the idle limit or for a pruned `mcp:` holder; two takes racing (one wins,
   the other is told); a sandboxed op naming another project's session refused, and an `mcp:` holder confirmed only by
   its process and presence; gated and platform runs read past or refused; `work` refused by `hubbus publish` and as a
   trigger; merges counted only inside an item's window; an op applied twice (the hook and dispatch both reading its
   file) recorded once, and a swapped file refused as anything but its session's `work` op; the fold replayed equals the live state. Nothing tells sessions
   about it yet; it is usable by hand.
2. **Shown and taught.** `HubEvent.source` in `runtime_ports` and the adapters; the `work` handler (triggered by another
   live session; session start, after compaction, after commit-like commands, after a merge seen on the bus, told once,
   applying a sandboxed session's pending ops) with `LETTERS_AS_NOTICE` and `TELLS_ON`; "work left with no item"
   (6.1); the rules paragraph and `rules work`; `surface --json`'s field; the status page; glance; `gen-todo` listing
   open items. To measure here: whether `/clear` or a resume changes a Claude Code session's id while its process runs,
   which would end or orphan a take.
3. **Plans.** The `plan_approved` event and Claude Code's mapping (after measuring that it fires only on approval), the
   "plan changed after its items were cut" check and the "plan step is gone" mark (a new `project_git` op).
4. **Notes per session.** The notes reminder counts per session: a note entry that names the session's item id or
   branch counts for that session, and `memory-nudge` in a linked worktree compares that worktree's branch commits with
   the entries naming it. The rules ask notes to name the item. A main-checkout session with no item keeps today's
   per-project rule.
5. **The librarian and items.** The one-list rule of section 2: the librarian's judgment point gets the items as data
   and answers new agent work as items (`origin: notes`), the platform writing them. A prompt change, so through the
   evals (`bin/evals/e2.py`) before it ships.
6. **Measure, four weeks after step 2**, against step 0's baseline, on outcomes rather than usage: same-file merge
   pairs from different branches (should fall); items done twice or redone after "probably done"; items open over 14
   days; merges with no item in projects with concurrent sessions; added work the owner reports lost (the owner's
   word, asked once at the end of the period, not a review of items). If 6.2 is answered yes, its proposals are counted
   too: how many the sessions had missed.

## 10. Reviews

**r0 → r1 (12-04), two blind reviews**, one against the code, one on whether it solves the owner's problem given how
agents behave. Blocking, all folded in:

- a take with no judgeable holder would have held forever, as an ack with no session does: a take now needs a holder the
  platform can judge (section 3), in the sandbox too (section 7);
- item text in hooks would reach Codex's developer-role context: items follow `LETTERS_AS_NOTICE` and `TELLS_ON` (2.1);
- the guaranteed record covered only merged work, which git already has, not added work left unfinished: section 6,
  with the stronger capture put to the owner (6.2);
- the measurement counted usage, not outcomes, and had no baseline: steps 0 and 6.

Should-fix, folded in: the wiring for linked worktrees, sandboxed projects and gated sessions (4.2, 3); compare-and-set
writes and a replayable fold (2.3); one event id per operation and command-picked item ids (2.1, 2.3); `work` kept out of
`hubbus publish` and event-job triggers (2.3); the merge gate's record for sandboxed projects (section 5, now derived);
a neutral plan event and the worktree caveat (4.2); steps that stand alone (section 9; the rules no longer name a flag a
later step adds); one list with STATE.md's `[agent]` lines (2, step 5); a finished item left taken when `done` is
forgotten (3, 4.2 item 3); `done` by a session other than the holder (3); duplicates (3.1); noise from the "no items yet"
and after-commit lines (4.2); the per-session notes reminder as its own step (step 4); plans changed outside plan mode
(4.2); ageing (3.2); `done` optional; overlap from real diffs (3.1); merges with no item derived rather than written (5);
after compaction, held items only in full (4.2). Nits folded in where they change the text (new limits stated as new,
`platform_run()`, liveness where `Live` can't judge, a resumed session getting its item back, what "after a commit"
means, the surface's sandboxed case, the hub.v1 key).

**r1 → r2 (12-04), a third blind review** against the code and the owner's problem. Blocking, folded in: the lines
fired only once someone held an item, so two sessions that never used items (every project at rollout) were told
nothing; they now fire on another live session in the project (4.2). Should-fix, folded in: the start's kind and a
merge's outcome aren't in the hook event, so 4.2 gains `HubEvent.source` and reads merges from the bus; an ended
presence row ends a take before `Live` is asked; one holder identity across the CLI and MCP, and `mcp:` holders
confirmed without `own_session` in the sandbox; racing sandboxed takes applied by the next hook and refusals kept per
session, not as notices; merges counted inside each item's window and only real merges; the worktree scan kept so
`take` and the view can read it; `gen-todo` and the existing `[agent]` lines; the handler never reads the sandboxed view;
the surface contract kept; "work left with no item" as a mechanical capture (6.1); child sessions in the rules. Nits
folded in: id collisions, gated ops never told, the librarian's writes as the project, the plan check moved to step 3,
the main checkout's take, `mcp:`-only pruning, a sandboxed report's `session` as a claim, a lost bus, renamed projects,
the baseline's source, and two things to measure (the plan hook, session ids after `/clear`).

**r2 → r3 (12-04), a fourth blind review** of r2's new parts. Blocking, folded in: the hook and dispatch could both
apply one sandboxed op file, so ops now carry the id their command picked (applied once), the hook and dispatch share
a per-project outbox lock, and `work` refusals have their own path rather than `outbox_refused`'s letter (section 7,
2.3). Should-fix, folded in: the hook checks the op and session on the bytes it parsed; it rewrites the view after
applying; "another live session" defined directly instead of the mailbox's 5-minute `active_sessions`; the MCP tool
confirms its holder per call; merge windows end at the item's next event; "work left with no item" gets a commit count
and the scan's in-use check, the main checkout excluded. The reviewer found no way for a sandboxed project to act as
another project or outside its own sessions through the hook.

**r3 → r4 (12-04), a narrow fifth check** of r3's fix. It found r3 closed the race, the swapped file, the misdirected
refusals and the stale view, and two new blocking points, folded in: an op id a project picks must have its own shape
and be stored namespaced (`work:<project>:…`), or a project could pre-write ids the platform uses for other events
(2.3); and a hook must leave another session's file untouched rather than refuse and remove it, with the session in the
file name (section 7). Should-fix, folded in: where the lock lives and that dispatch only tries it; refusals recorded
under the op's id; where an op with no confirmable session is refused.

Changed by the owner the same day: r0 had `merge-branch --work` close items and write an item for unplanned merges;
the owner asked whether items need the merge at all, and section 5 now only reads what merges already record.
