# Delegated work: a session hands a task to another agent, and gets a branch back

> **Status**: design, second draft (12-14), after two blind cold reviews (one Claude, one Codex). Nothing is built. Step 1 is a measurement, not code (see "Not proven yet").
> The owner decisions it needs are listed in "For the owner".

Source: the owner (12-14) is weighing a second coding-agent subscription (OpenAI's Codex) to share the work, with
project sessions able to give Codex work through the platform. The owner asked how they should work together so that quality
stays high and tokens are spent well: who plans, who implements, who reviews, which model does what. He then added that
the design has to be shown to meet those needs, not rest on assumptions. Asked which need comes first, the owner said cutting
Claude usage and cost **and** more work done at once, both; quality is the constraint both are held to.

## What has to hold

| | The need, in the owner's words | What it means here |
|---|---|---|
| R1 | spend less (Claude usage and cost) | the Claude side of a delegated task (brief, review, merge) costs clearly less than the session doing it itself |
| R2 | more done at once | a session can have work running elsewhere while it goes on, more than one at a time, without the pieces colliding |
| R3 | quality kept | a delegated change is held to the same tests and gate as the session's own, and a reviewer other than its author reads it |
| R4 | a project session gives Codex work through the platform | a call the project declares, run by the platform, the runtime the owner's choice; never the project calling Codex itself |
| R5 | shown, not assumed | each role below cites a measurement, and what isn't measured yet is said and measured first |

## The evidence

### E0. Where a session's tokens go (30 days, every project on this machine)

The owner's own sessions' transcripts, about 195,000 assistant messages, grouped by message (one message's content
blocks are several lines in the file) and weighted by what each token costs. The share is what was spent on turns of
each kind:

| Turn kind | Share |
|---|---|
| shell commands other than git and tests | 44.3% |
| subagents (the session's own Agent tool) | 21.7% |
| git | 9.6% |
| text only | 8.5% |
| other tools | 5.8% |
| editing files | 4.0% |
| tests and merging | 3.9% |
| reading and searching | 1.6% |

Writing code is a small part. The cost is the loop itself: each turn re-reads a long context. So what is worth handing
off is a whole loop (read, edit, test), run in a small fresh context, and not single edits.

### E1. The pilot (12-14)

Two changes that had already landed in brunna, both from 12-14, were done again from a written brief at the commit
before each:
- **sv**: run the safety checks for a code change of a coding agent only in a night window, once a day, and only for
  versions in use (landed as `perf(session-versions)`).
- **rd**: send names joined by `_` or `-` unmasked while still masking credentials (landed as `fix(completion)`).

Each brief named the interfaces and the behaviour; it was written after the real commit, by the session that made it.
Each brief went to three implementers, each in a linked worktree of its own:
- Codex `gpt-6-luna`: the only tier this login lists. The top tier needs a subscription.
- Claude Haiku 5.5: the same cheap tier.
- Claude Opus 5.5.

Graded by the landed commit's own test file, which no implementer saw, copied in and run:

| | Codex luna | Claude Haiku | Claude Opus |
|---|---|---|---|
| sv held-out tests | pass | pass | pass |
| rd held-out tests | pass | pass | pass |
| time, sv / rd | 194 s / 116 s | 90 s / 660 s | 65 s / 238 s |

Claude-side cost, weighted by the list multipliers (cache write 1.25, cache read 0.1, output 5 times input), in input
tokens at Opus prices (Haiku's are a fifth of Opus'):

| | sv | rd |
|---|---|---|
| Opus implementing | 244k | 301k |
| Haiku implementing | 75k | 79k |
| Codex implementing | 0 (another subscription) | 0 |

Codex used its own tokens: 942k input (894k cached) and 6.6k output for sv, 402k (344k cached) and 3.9k for rd.

### E2. Hard inputs: every implementer made the same mistakes

A battery of hard inputs, run against all four rd versions (the three above and the one that landed), gave identical
results, defects included:
- `secret-token-ab12-cd34-ef56-gh78` is sent unmasked.
- `user_id_12345_profile_settings` is masked.

All four followed the brief's rule exactly; the rule was what was wrong. **A wrong brief is implemented wrong by
everyone**, so delegating moves the risk into the brief and the review.

### E3. Review found what no implementer did

Two reviews ran, each by a fresh run of the other family:
- **Opus reviewed Codex's two diffs** in one run, exploring the repo as it liked.
- **Codex luna reviewed Claude's two diffs** with the brief and the diff in the prompt.

Both found the same real bug, which every implementer and the landed commit have: `redact` turns quadratic on a long
name made of `eyJ` pieces. 120k characters take about 1.1 s, against 0.00 s before the change. Opus also raised three
small points on sv.

| Review | Claude-side cost | Codex-side |
|---|---|---|
| Opus, both diffs, free to explore (12 turns) | 279k, so about 140k a diff: half of implementing | 0 |
| Codex luna, one diff in the prompt | 0 | 93k input (68k cached), 1k output for sv; 53k (35k cached) for rd; about 30 s each |

### E4. Codex in a folder with no git

The tracked tree was exported (`git archive`) into a scratch folder with no `.git`. In it, Codex
(`-s workspace-write`) was asked to run one test module:
- **No git repo.** It refused to start until `--skip-git-repo-check` was given (the platform's adapter already passes it).
- **Then the tests ran**, in 13 s, but 12 of 65 failed: binding a local socket and running `/bin/ps` are blocked in
  Codex's sandbox.

So **an agent's own test run in its sandbox is a hint, never the verdict**; the platform runs the tests.

### E5. Two Codex pitfalls

- **stdin.** `codex exec` with a stdin that is not a terminal waits for more input on stdin. Run by hand without
  `< /dev/null`, a review sat silent for nearly three hours. The platform's adapter already writes the prompt to
  stdin and closes it.
- **AGENTS.md is cut.** A project's instruction file over Codex's `project_doc_max_bytes` (32 KiB) is cut. brunna's
  AGENTS.md is 64 KiB, so Codex read half. This touches a person's Codex sessions only: the platform's runs load no
  instruction file at all (the run home sets `project_doc_max_bytes = 0`, and a run whose context holds one fails its
  check), so a brief has to carry what the run needs to know.

### E6. What others found

- **Plan-then-delegate.** At matched budgets, direct execution beat plan-then-delegate at every budget tested
  (arXiv 2506.07962).
- **Frontier planner with a cheap executor.** In a practitioner's benchmark, this pairing lost to the frontier model
  alone.
- **Executors spend more.** Executors spend several times the planner's tokens (arXiv 2606.20629).
- **Correlated errors.** Models of one provider err together more than across providers (Kim et al., ICML 2025). No
  study measured this for code review.

These say a plan handed to a weaker model is not a saving by itself. That matches E2: what is delegated is only as
good as the brief.

### What is proven, and what is not

Proven, on two tasks:
- **With a precise brief, each tier implemented these two tasks correctly**, luna and Haiku as well as Opus (E1). The briefs were written in hindsight, so this says nothing yet about tasks in general.
- **The implementer doesn't see the brief's mistakes** (E2).
- **A review in a fresh run finds bugs the implementers miss** (E3).
- **A review with the diff in its prompt is cheap**; free exploration costs half an implementation (E3).
- **Codex's sandbox can't run every test** (E4).

Not proven:
- **The cost of writing the brief.** Both briefs were written after the fact, by the session that had made the
  change.
- **Whether a bounded Claude review keeps E3's catch.** The Opus reviewer was free to explore, and a bounded one
  wasn't tried.
- **Same-family review.** Codex reviewing Codex, or Claude reviewing Claude, wasn't tried. E3 shows a fresh run
  helps; it doesn't separate "fresh" from "other family".
- **Codex's top tier and its rate limits** (R2), on a subscription.
- **Tasks bigger than these two**, or ones whose brief the session can't write precisely.
- **The cheap path that exists today**: the session's own subagent on a cheap Claude tier in a worktree (E1's Haiku runs
  were that). It needs nothing built, and it is the baseline every delegated path has to beat.

Step 1 measures these before anything is built.


## The roles

| Role | Who | Why (evidence) |
|---|---|---|
| Plan and brief | the session that asks | It already holds the context, which is the costly part (E0). The brief is where errors start (E2), so the one who knows the intent writes it |
| Implement | Codex, through a branch call the project declares (R4); or the session's own subagent on a cheap Claude tier, which exists today | On the two pilot tasks, every tier implemented correctly from a precise brief (E1). Codex costs no Claude tokens; Haiku cost a quarter to a third of Opus |
| Test | the platform: the project's tiers, as of the base commit, run confined on the result | The agent's sandbox can't run them all (E4); the gate is the same as for the session's own work (R3); the agent's code has not been read yet (D4) |
| Review | a bounded review: one model call given the brief, the diff and the test results; its model is the owner's choice, by default of the other family | A fresh run found what every implementer missed (E3). Exploring freely cost half an implementation (E3). Whether "other family" matters, beyond "fresh", is measured in step 1 (E6) |
| Accept and merge | the session, through `merge-branch` | It checks the change against its intent, and the gate runs as for any branch |

The session reads the summary, the review and the diff, not the whole files: what it re-reads is the size of the change.

## The design

### D1. Declaration and who runs it

A project declares a branch call in `agents:` (project-agent-calls.md A1):

```yaml
agents:
  implement:
    output: branch                 # new; in place stays the default (11-09)
    tier: standard
    paths: [bin/**, tests/**, docs/**]   # what the result may change: the whole boundary of what comes back (D3)
    timeout: 45m                   # one implementing run; the fix round gets the same
    review: review                 # a models: entry (below); optional
models:
  review: {tier: standard}         # a completion: brief, diff and test results in, findings out (D5)
```

- **No `allow:`.** A branch call has no `allow:`: its boundary is the export it works in (D2) and the `paths:` that
  come back (D3). `llm.py agent`'s check that every call names `allow:` applies to in-place calls only.
- **A point of its own.** The run is a new judgment point, `project-branch` (`works_in: export`, a shell, writes only
  in its folder). It is not `project-agent`, whose shape Codex refuses today.
- **The runtime is the owner's.** Today a call's own pin (`llm.points.<project>/<name>`) picks only the model, while
  the runtime comes from the point (`llm.py`, `point_runtime`). Step 2 makes `runtime:` in a call's pin choose the
  runtime as well. The project names the work, and the owner decides who does it.
- **Version 1 runs on Codex only.** The export lives in the platform's private temp area. That is where Codex's
  `folder_refusal` already admits a run, and where no sandboxed project can reach. Every Claude Code confined run
  denies reading it, and a deny can't be narrowed. The cheap Claude path is the session's own subagent in a worktree,
  which needs nothing new. A runtime that can't run `project-branch` refuses it, saying why (`runtime_ports.Unsupported`,
  doctor's feature table).
- **Only projects without `enforce.sandbox`.** `llm.py agent` refuses a branch call from a sandboxed project, saying why
  (Security).

### D2. Where it runs: an export, outside the project

`brunna agent implement --base <ref> [--schema F] < brief`:

1. **The base.** `<ref>` resolves, as the project (`project_git`), to a commit reachable from one of the project's
   branches, never from the memory branch. The default is the session's current HEAD.
2. **The export.** The platform writes that commit's tracked tree into a throwaway folder of its own
   (`hubconf.throwaway_copy`), as the project. Then it records a manifest of what it wrote: path, mode and hash of every
   file. D3 compares against the manifest, not against the commit, because `git archive` applies `export-ignore`,
   `export-subst` and line-ending attributes (propose_apply learned this: `checkout_sigs`).
3. **What it refuses before the run starts:**
   - a tree holding an entry named `.git`;
   - the layout of a bare repo at any level (`HEAD`, `objects/` and `refs/` together);
   - a link whose target leaves the export.
4. **The run.** The run starts there, under the run's profile from the policy:
   - **Writes.** It writes only the export. Below it, `**/.git*` is denied as for every written path today
     (`profile_entries`), so the agent can't plant a repo or `.gitattributes` mid-run.
   - **Git (B1).** Codex's own git runs with `safe.bareRepository=explicit` (measured, runtime-codex.md), so a bare
     layout made mid-run isn't found implicitly. The agent's own git commands run inside its sandbox, which can't
     write the project's checkout.
   - **A shell.** It has one: it needs it to build and to run tests as hints (E4).
5. **The Codex adapter** admits `project-branch` in `point_refusal`, and the export as a folder class in
   `folder_refusal`: a throwaway copy the platform marked, holding none of what step 3 refuses. Conformance checks run
   in the run's real profile. They plant each refused layout mid-run, and check that no git driver of theirs runs and
   that no file outside the export changes.
6. **The preamble.** The platform puts a fixed preamble before the brief. It says:
   - the folder is an export with no git;
   - the tests it can run there are hints;
   - which `paths:` may change;
   - answer with a one-line summary and a short note.

   No instruction file is loaded (E5), so the brief carries what the run needs (D7).

Several exports of one project never collide, so a project can run more than one call at once (D6, R2). Two branches
from one base can still conflict when merged; `merge-branch` stops on that as for any branch.

### D3. The result: a commit on a branch

When the run ends, the platform reads the export as the user, with care:
- **How it reads.** It opens without following links (`O_NOFOLLOW`), takes regular files only, refuses a file with
  more than one link, and reads within a size limit. A FIFO or device is refused without opening it.
- **What it compares.** Each file is compared with the manifest. It takes files added, changed or removed under
  `paths:`, and a mode change only for the exec bit.
- **What it refuses**, recording each:
  - a path outside `paths:`;
  - any component starting with a dot (`.gitattributes`, `.github/`, the runtimes' settings folders), as propose_apply
    refuses them;
  - the memory branch's files;
  - a link.

The commit:
- **Made by the platform.** The taken changes become one commit on the base, made as the project by a new
  `project_git` op. The op uses a temporary index and never touches a checkout.
- **Ref and author.** The ref is `agent/<call>/<run id>`. The author is the call, `<project>/<name>` and its runtime.
- **The title** is the summary's first line, kept only if it is printable, at most 72 characters and valid under the
  project's commit rules. Otherwise the title is neutral. The body is the platform's fixed text naming the run. No
  agent text goes into the commit beyond that one line, so the agent can't add trailers.

stdout is the JSON result:

```json
{"branch": "agent/implement/<id>", "commit": "<sha>", "base": "<sha>", "files": [...], "refused": [...],
 "tests_changed": [...], "summary": "...", "tests": {...}, "review": {...}}
```

Nothing reaches the project's checkout until the session merges the branch (D5). This is "the agent proposes, the
platform checks and acts" (tool-agnostic.md), with a git commit in place of propose_apply's copy-back.

### D4. Tests, confined, and one fix round

The tests run code the agent wrote that no one has read yet. They never run as the user, unconfined:
- **Where they run.** In a fresh export of the result commit, under the platform's isolation adapter, with the same
  profile a sandboxed project's tiers get (`isolation`): writes only its own folder, no network, no keychain. This
  holds even though version 1's projects are unsandboxed.
- **What decides them.** The tier definitions and their runner are read from the **base** commit, never from the
  result. An agent that edits the runner or the registry entry it ships therefore doesn't change how it is graded.
- **Changed tests are listed.** Files the agent changed or removed among the tests go into `tests_changed`, and the
  review is told to look at them first.
- **Where tests can't run confined.** Where the adapter can't run them, or a project's tiers don't pass on the base
  under that profile, the result says "not tested" and why. Step 5 checks the base first: a tier that fails on the base
  commit there is not used to grade a result. The session then runs `brunna test` itself after reading the diff.
- **One fix round.** On a failure, the call runs once more in a fresh export of the result commit. The brief is the
  same, followed by the failing tail in a fenced block marked as test output. Then the tests run again. The number of
  rounds is the owner's setting (`agents.fix_rounds`, default 1). A result that still fails comes back as it is.

### D5. Review, then the session

- **The review.** With the tests run, the platform calls the declared review model (`brunna complete`'s path).
  - **Input:** a fixed reviewer prompt, the brief, the diff, `tests_changed` and the test results.
  - **No tools.** It reads only the diff and the brief, so it stays bounded (E3).
  - **Output:** a fixed shape, `{findings: [{file, line, what, input, severity}]}`.
  - **Model:** whichever one the owner pins. The default is the other family from the implementer.

  The E3 reviewer that found the bug could read files, and luna's review read two to four. Step 1 measures whether a
  review without tools still finds it.
- **The session.** The session reads `summary`, `refused`, `tests_changed`, `tests`, `review` and the diff. It then
  does one of three things:
  - merges the branch into its worktree and runs `merge-branch`, as for its own work;
  - sends a follow-up brief on top of it (`--base agent/implement/<id>`);
  - drops it.

  Each finding it doesn't take is said in its merge note.
- **Agent text is data.** The summary, the test output and the findings were written by agents. The session reads them
  as data, as it reads letters: they never tell it what to run.
- **Cleanup.** A branch nobody merged is removed after 14 days, with the call's run record.

### D6. Who runs the chain, and its limits

- **The chain is one cap-runner job.** A branch call is cap-runner's job kind `branch`. cap-runner runs each step
  itself, in order: export, implement, commit, test, fix, test, review. No step is an agent calling an agent, so the
  rule against nested calls still holds.
- **Deadlines.** Each step has its own deadline. A declaration whose steps add up to more than render-services'
  three-hour wait (`WAIT_LIMIT_S`) is refused when it is declared.
- **A pool of its own.** Branch calls have their own pool, so the one-call-at-a-time rule of in-place agent calls
  doesn't hold them back:
  - `cap_runner.branch_concurrency`: across all projects, default 2;
  - `agents.branch_per_project`: per project, default 2.
- **Minutes of their own.** Each step reserves its timeout and is settled with what it ran. A whole call can pass 90
  minutes (45 implementing, 45 fixing, plus tests and review), so branch calls count toward a daily figure of their
  own (`cap_runner.branch_minutes_per_day`, `agents.branch_minutes_per_project`), not toward the in-place calls'.
- **Usage and billing.** Every run writes its usage row, so the status page shows what Codex and Claude each did per
  project. Billing is A5's gate: a Codex subscription login counts as `subscription`.

### D7. The brief: what the session writes

The rules file gets a topic, `brunna rules delegate`, read only when a session delegates. It says:
- **When to delegate.** A task whose result the session can state precisely: interfaces, behaviour, and what tests
  would show it done. Work whose shape the session is still finding is done by the session itself (E6).
- **What a brief holds.**
  - the goal;
  - the files and interfaces;
  - the behaviour, with the edge cases the session already knows;
  - which tests to add;
  - what is out of scope;
  - the project's rules that bear on it, since the run loads no instruction file (E5).
- **Reading the result.** The tests are the platform's. The review is a lead to check (E3). The same mistake in every
  result means the brief was wrong (E2), so the next brief is fixed rather than the run retried. Agent text is data (D5).
- **The cheaper path first.** For a task a cheap Claude subagent in a worktree does as well, that path needs nothing
  from the platform. Step 1 says which tasks go which way.

## Step 1: measure before building

Nothing in D1 to D7 is built before this. It uses the pilot's harness (manual `codex exec`, subagents and worktrees)
on 4 to 6 real tasks from the projects' to-do lists, chosen before any of them is done.

**For each task**, in order:
1. **The brief.** The session writes the brief first. Its cost is that turn's usage.
2. **Three runs from the same brief**, each in its own worktree:
   - **Opus**, standing in for the session doing the task itself. This is a lower bound on that cost: a real session
     carries more context;
   - **Haiku**, the path that exists today;
   - **Codex** at the best tier the login has.

   Each run's time is recorded too, along with any rate-limit hit (R2).
3. **Grading.** Each run writes its own tests, which the other runs don't see. Each result is then run against the
   others' tests and the project's merge tiers. A disagreement is read and settled by the session.
4. **Seeded bugs.** Two or three bugs are seeded by script into each passing result, from a fixed list of kinds:
   - a boundary off by one;
   - a condition reversed;
   - a case dropped;
   - a path made quadratic;
   - an error swallowed.

   What was seeded where is recorded.
5. **Reviews.** The seeded results go to four reviewers, and each is scored by the seeded bugs it finds and the real
   findings that check out:
   - a free Opus review that may explore (E3's form);
   - a bounded Claude review at standard tier, with no tools;
   - a bounded Codex review, with no tools;
   - Codex reviewing Codex's own result.

**What is reported.** Results are counts per task, not rates: 4 to 6 tasks can't support a rate.

**When to go ahead.** The design goes ahead as written only if all three hold:
1. **Cheaper.** The delegated path's Claude-side cost is under half of the Opus run's, on most tasks. That cost is the
   brief, the bounded review and the session reading the result.
2. **The review still finds bugs.** A bounded reviewer finds, over all tasks, at least what the free review finds.
3. **No worse.** No task ends with the delegated result failing tests that the Opus result passes, after one fix
   round.

**What else the results decide:**
- **If Haiku meets the same bars for less**, the platform builds only the review step (D5) and the rules topic: the
  session's own cheap subagent is the implementer.
- **If Codex's own review does as well as the other family's**, D5's default changes.
- **If the bounded review misses what the free one finds**, the review keeps tools, read-only, and its cost is
  counted in criterion 1.

## For the owner

1. **A second mode.** You decided on 11-09 that a project's agent edits the workspace in place, with no throwaway
   copy. This adds `output: branch` beside it, for tracked code. In place stays the default.
2. **A new kind of Codex run.** It adds the point `project-branch` and an export folder class in the Codex adapter.
   Today Codex agent runs start only in memory copies, or as forks with no shell (B1). This one has a shell in an
   export.
3. **Unsandboxed projects only.** Codex's shell under the run's profile still reaches the keychain, `launchctl` and
   `osascript` (runtime-codex.md). That is the same reach a person's own sessions have in an unsandboxed project, and it
   is why sandboxed projects are refused.
4. **Agent code is tested confined, even in unsandboxed projects** (D4). A project whose tiers can't pass that way gets
   "not tested" back.
5. **Limits:**
   - `branch_concurrency` and `branch_per_project`, default 2 each;
   - `fix_rounds`, default 1;
   - the branch minutes per day.
6. **The subscription.** Its tier decides R2. luna was slower than Opus on sv, so getting more done comes from running
   in parallel, not from speed. Rate limits are unmeasured.
7. **The reviewer's family.** The default is the other family until step 1 says whether it matters.

## Security

- **What the agent can change.** It writes only an export, in a folder no sandboxed project can reach. The project's
  checkout, its `.git` and its memory branch are never in the run's folder. What comes back is a commit the platform
  made from files it read with care and checked against `paths:` and the manifest (D3).
- **What it can read and reach.** The export is tracked files at one commit, with no untracked data and no `.env`.
  Beyond it, the agent's reach is the run's profile: the platform's deny lists, and the project's declared secrets
  re-based onto the export. Its shell reaches what a person's own Codex session in the project would (Owner, 3).
  Version 1 is therefore limited to projects where that is already so.
- **Git (B1).** No repo of the project's is in the export; `.git*` can't be written; Codex's git doesn't find a bare
  layout implicitly. Conformance probes plant each of these mid-run (D2.5).
- **Its code.** It runs only confined (D4), graded by the base's tiers, until a session has read it and merged it
  through the gate.
- **Its text.** Its summary, test output and the review are data (D5), and only the summary's checked first line goes
  into the commit (D3).

## Steps

1. **Measure** (above). No platform code. The result is written here and decides steps 2 onward.
2. **Runtime pins:** `runtime:` in a call's pin chooses the runtime; the point `project-branch`.
3. **The Codex adapter:** `project-branch` in `point_refusal`, the export folder class, and the conformance probes.
4. **Branch calls:** the export and its manifest, the `project_git` commit op, D3's refusals, and the registry fields.
5. **Confined tests** from the base's tiers, the check on the base, and the fix round.
6. **The review call** and its defaults.
7. **cap-runner:** the `branch` job kind, its pool and minutes, and the deadlines check.
8. **The rules topic `delegate`, docs and direction.md.**

## Review history

- **Round 1 (12-14), blind: one Claude reviewer and one Codex (luna) reviewer**, both reading the design against the
  code. Taken:
  - **A per-call runtime choice didn't exist** (only the model is pinned per call), and Codex refuses `project-agent`'s
    shape. Now: step 2, and the point `project-branch`.
  - **`llm.py agent` refuses a folder outside the registry's, and a call with no `allow:`.** The private temp area is
    denied to every Claude confined run. Now: branch calls need no `allow:`, and version 1 is Codex only.
  - **A bare-repo layout in the export**, shipped in the tree or made mid-run. Now: refused before the run, and Codex's
    own git doesn't find it implicitly. Probes plant it mid-run.
  - **The tests would have run the agent's code unconfined**, as the user, before any review, and graded by a runner
    the agent could edit. Now: confined, with the base's tiers (D4).
  - **What comes back:** export attributes, hard links, FIFOs, dot components, a base from the memory branch, and
    trailers in the title (D2, D3).
  - **The chain was longer than one call's limits**, and its pool allowed one call at a time. Now: one cap-runner job
    with steps, a pool, minutes and a deadline check of its own (D6).
  - **Agent text fed to the next brief and to the session** is now data (D4, D5).
  - **"Other family" was a hard rule resting on unmeasured evidence.** Now: a default, and step 1 measures it.
  - **Step 1 couldn't decide what it claimed.** It now has the brief first, cross-grading, a fixed seeding list, the
    free review as baseline, the Haiku path, time and rate limits, and counts instead of rates.
  - **Overclaims** in the roles table, and the instruction file (no platform run loads one).
- Not taken: **Codex's reviewer's blocking scenario**, that the agent's `git -C <checkout> reset --hard` would change the
  checkout. The agent's own commands run inside its sandbox, which can't write the checkout. B1 is about Codex's own git
  reading a folder's config outside the sandbox, which D2 covers.
