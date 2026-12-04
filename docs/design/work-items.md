# Work items: a plan cut into pieces that sessions take, kept by the platform

> Design r0 (12-04), not built. Asked by the owner (12-04): with several sessions open in one project, work the owner
> adds during a session isn't reliably recorded, and the sessions don't know how to split the work. Plans exist
> (`plan.md`, `roadmap.md`), but they aren't cut into pieces anyone can take. The owner's decisions in that conversation:
> a light list kept by the platform rather than a ticket system like Jira; sessions cut a plan into items themselves,
> and **the owner doesn't review the cut** (reviewing the cut would slow the work): the owner reviews the design, not the items.

## 1. What is missing today

- **Nothing says who is doing what.** The platform knows which sessions run in a project (their process records,
  `.live`, with the folder, the last hook and what each is doing) and the status page computes "two branches change the
  same file", but only the mailbox's routing and the owner's page read them. A session starting work sees neither.
- **A plan file can't carry it.** Each worktree has its own copy of `plan.md`: a box ticked in one is seen by the others
  only after that branch merges, by which time both may have done the same piece, and two sessions ticking boxes
  conflict at merge. Who holds a piece has to live outside the branches, where every session reads the same thing:
  in the platform, as the mailbox does.
- **Work with no commit, or done after another session's note, goes unrecorded.** The notes reminder
  (`memory-nudge.py`) compares the project's newest note with its newest commit, so one session's note silences the
  reminder for every other session's commits, and work that never reaches a commit is never asked about.

## 2. The shape

A **work item** is one piece of a plan that one session can finish and land with one `brunna merge-branch`. Items are
kept per project on the bus (the same append-only log as the mailbox), so every session of the project reads the same
state the moment it changes, whatever worktree it is in.

`plan.md` and `roadmap.md` stay what they are: the narrative, for people, with the reasons. Items point into them; they
never replace them.

The name is **work item** and the command is `brunna work`, not `task`: "task" already means an owner to-do
(`brunna send --type task`, the Principal Handoff Tasks spec), which is the owner's to do. Items are the sessions' to do.
The two never mix: an item that needs the owner raises an owner question or to-do the usual way.

### 2.1 An item

| Field | What it holds |
|---|---|
| `id` | `w<MMDD>-<4 hex>`, unique in the project, given by the platform |
| `title` | one line: what lands when it's done (the way a commit title says what changes) |
| `done` | how a session knows it is finished: a check, a test, an observable result |
| `area` | the paths or globs it is expected to change (optional, used for the overlap warning) |
| `after` | ids it waits for |
| `plan` | where in a plan it comes from, `path#heading` (optional) |
| `origin` | `plan` (cut from a plan), `added` (work the owner added in a session), `merge` (recorded by `merge-branch`, section 5) |
| state | `open`, `taken` (by a session, since when, on which branch), `done` (with the merge report or a note), `dropped` (with why) |

Text limits as for letters (title 200 characters, `done` 1000). At most 300 items not done or dropped per project; past
that `add` is refused with the count, which says the cut is too fine or old items need dropping.

An item's state is the fold of its events, by `seq`. One new bus event type, `work`, with the operation in the payload
(`add`, `edit`, `take`, `release`, `done`, `drop`, `link`); adding a type to the hubbus contract's enum keeps v1.

**Item text is another session's words.** Wherever an item is shown to a session it is marked as data, as a letter is:
it was written by an agent, not said by the owner in this session.

### 2.2 Size

The rule the sessions cut by: **one item = one branch merged once.** Larger than that, split it; a piece that needs
another first gets `after`. Smaller things (a typo, a tweak the owner asks for in passing) are folded into the item the
session already holds and need no item of their own.

## 3. Taking and letting go

- `brunna work take <id>`: the item is now held by this session (`runtime_ports.current_session()`, the same identity
  `brunna send` records), with the branch its folder is on. A session may hold more than one.
- **A take holds while its session is live**, judged as an ack is (`Sessions.live_sessions()`, one `ps`, not the
  records alone). When the session ends (its end hook, or found not live), the item is open again and keeps
  `last: {session, branch, ended}`; whoever takes it next is told that branch may hold work in progress and to look
  before starting. Worktrees are cleaned after 14 days idle, branches are kept, so the work survives.
- **Taking over.** An item held by a live session that has had no hook for `work.takeover_idle_hours` (default 24) can
  be taken with `take --over`. The old holder is told on its next hook that the item moved and to whom. A held item
  can't be taken otherwise; `take` says who holds it and since when.
- `brunna work release <id> --note "where it stands"`: open again, with the note shown to the next taker.
- `after`: `take` of an item whose `after` items aren't done says which are open, and takes it anyway; a session may
  have a reason. Lists put ready items (open, everything in `after` done) first.
- **Overlap warning.** `take` compares the item's `area` with the `area` of every item taken by another live session
  and prints the items and paths that overlap. It warns, never refuses: the merge gate is where conflicts are settled.

Platform runs (the mailbox's headless handler, background forks, lease sessions, event jobs) never take items and
aren't shown them: the MCP tool isn't in `HANDLER_TOOLS`, and the CLI refuses when `HUB_LLM_POINT` is set.

## 4. How a session knows to cut and to take

Three layers, as the mailbox has: the rules say what to do, the platform puts the list in front of the session when it
matters, and the merge gate records what was done whatever the session did.

### 4.1 Rules

The managed block every project's rules file gets (`templates/agent-instructions.md`) gains a short paragraph:

- when a plan with two or more steps is approved, cut it into items before writing code, take the first and start; the
  owner doesn't review the cut;
- before starting work, `brunna work list`; when what the owner asked matches an open item, take it;
- work the owner adds that will land in a merge of its own is an item (`brunna work add --take`);
- finishing: `brunna merge-branch --work <id>`; stopping before it's finished: `brunna work release <id> --note`;
- more work found while doing one: add items for it, don't do it silently inside the current one.

How to cut (size, writing `done` and `area`, `after`) is a rules topic read when needed, `brunna rules work`
(`templates/rules/topics/work.md`), like `brunna rules merge`.

### 4.2 Shown when it matters

Through the neutral lifecycle layer (`bin/hub-event`, a new handler beside `mail`), for every runtime with that event:

1. **Session start** (and after compaction): what this session holds; ready items; items held by other sessions (holder,
   idle time, branch); waiting items as a count. At most 12 lines, the rest as counts and `brunna work list`. A project
   with no items gets one line only when it has none at all yet: "this project keeps no work items yet: cut the next
   approved plan into items (`brunna rules work`)".
2. **After a commit, holding nothing.** The handler that runs the notes reminder after a Bash tool (A8) already sees a
   commit. When this session committed, holds no item and the project has items in use, one line, once per session:
   "this commit isn't under a work item: take one, or `brunna work add --take`".
3. **Told once** when an item this session held was taken over, or when an item it holds had its `after` finished.

Adapter-only reinforcement: Claude Code's plan approval (the hook after the plan-mode exit tool) adds one line, "cut
the approved plan into work items before starting". Codex has no such event; its sessions rely on the rules and the
session-start list. With no hooks at all, the CLI and the MCP tool still work and the rules carry it.

`brunna surface --json` (session-surface.v1) gains an optional `work` field (held ids, ready and taken counts) so a
display adapter can draw it; adding a field keeps v1.

### 4.3 MCP

A `work` tool on the platform's MCP server (`list`, `show`, `add`, `take`, `release`, `drop`, `edit`), for agents that
reach the platform only through MCP. `done` goes through `merge-branch` (section 5) or `brunna work done <id> --note`
for an item that lands no code (a measurement, a decision written down).

## 5. The merge gate records what was done

`brunna merge-branch` is where the record is guaranteed, with no hook and no agent's memory involved:

- **`--work <id>[,<id>]`** marks those items done, linked to the merge's `session.report`. An id that isn't this
  project's, or is held by another live session, is refused before anything is done, as `--question` is.
- **No `--work`, and the session holds items**: the merge is linked to them (`link`), and they stay taken: a merge can
  be part of an item.
- **No `--work`, and the session holds nothing**: the platform adds an item with `origin: merge`, already done: title
  from the note's first line (else the first commit's title), `area` from the merged files, linked to the report. No
  model, no refusal. Work nobody planned is still on the list, so the owner's "added work went unrecorded" has an
  answer even when a session ignored everything above.

A merge is never refused for lacking an item: the gate exists to land tested work, and refusing would only teach
sessions to make empty items.

## 6. Sandboxed projects

A sandboxed project's sessions can't reach the bus. As with mail:

- a new outbox op, `work`, carrying the operation; `hubbus dispatch` applies it as that project, with the session only
  when `own_session` confirms the hooks saw it there, and refuses what it would refuse from the CLI;
- a view, `.git/brunna/work.json`, written back by dispatch beside `inbox.json`, carrying the derived state (taken or
  open, live or not), since the sandbox can't judge liveness;
- an op applied by dispatch lands up to a minute later, so a sandboxed `take` says so, and the list it reads may be a
  minute old. Two sessions taking the same item in that minute: the first applied wins, the other is told on its next
  hook.

## 7. What the owner sees

- The status page: per project, items taken (by whom, how long idle), ready, waiting, done in the last 7 days, and
  items whose holder ended with a branch left behind.
- `brunna glance --json` (glance.v1): an optional per-project `work` count, so the herdr mod and the Claude Code mod can
  show it. Adding a field keeps v1.
- **Not STATE.md.** The nightly STATE.md keeps the owner's to-dos and what the notes say; a second copy of the item list
  there would drift from the live one. (This changes what was said in the conversation of 12-04.) The librarian may be
  given the day's done items as data later, after measuring (step 5).

## 8. Not doing

- priorities, estimates, sprints, people as assignees, boards: the owner has none of these needs, and each would be
  something a session must keep current;
- an external tracker (Jira, GitHub Issues): projects with no remote and sandboxed projects can't reach one, and every
  update would be data sent out. An export can come later if anyone outside needs to see the list;
- the owner reviewing a cut (decided 12-04);
- refusing a merge, a take or a commit for anything about items (sections 3 and 5).

## 9. Steps, each standing on its own

1. **The store.** The `work` event, its fold and limits, `brunna work list|show|add|edit|take|release|done|drop`, liveness
   and takeover, the MCP tool, the sandboxed op and view, the contract change with an example. Tests: liveness ending a
   take, takeover only past the idle limit, a sandboxed op naming another project's session refused, platform runs
   refused, the fold replayed in any order of equal `seq`.
2. **Shown.** The `hub-event` handler (session start, after a commit, told once), the rules paragraph and
   `rules work`, `surface --json`'s field.
3. **The merge gate.** `--work`, `link`, and the `origin: merge` item.
4. **Around it.** The overlap warning, the plan-approval line in the Claude Code adapter, the status page and glance.
5. **Measure for two weeks**, from the bus: how many merges carried `--work`, how many items came from `origin: merge`,
   takeovers, items left taken by sessions that ended. Then decide two things on the numbers: whether the notes
   reminder should become per session (section 1's third point), and whether the librarian reads the done items.
