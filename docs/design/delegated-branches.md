# Delegated work: a session hands a task to another agent, and gets a branch back

> **Status**: design, first draft (12-14). Nothing is built. Step 1 is a measurement, not code (see "Not proven yet").
> The owner decisions it needs are listed in "For the owner".

Source: the owner (12-14) is weighing a second coding-agent subscription (OpenAI's Codex) to share the work, with
project sessions able to give Codex work through the platform. He asked how they should work together so that quality
stays high and tokens are spent well: who plans, who implements, who reviews, which model does what. He then added that
the design has to be shown to meet those needs, not rest on assumptions. Asked which need comes first, he said cutting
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
- **No git repo.** It refused to start until `--skip-git-repo-check` was given.
- **Then the tests ran**, in 13 s, but 12 of 65 failed: binding a local socket and running `/bin/ps` are blocked in
  Codex's sandbox.

So **an agent's own test run in its sandbox is a hint, never the verdict**; the platform runs the tests.

### E5. Two Codex pitfalls

- **stdin.** `codex exec` with a stdin that is not a terminal waits for more input on stdin. Run by hand without
  `< /dev/null`, a review sat silent for nearly three hours. The platform's adapter already writes the prompt to
  stdin and closes it.
- **AGENTS.md is cut.** A project's instruction file over Codex's `project_doc_max_bytes` (32 KiB) is cut. brunna's
  AGENTS.md is 64 KiB, so Codex read half.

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
- **With a precise brief, each tier implements correctly**, luna and Haiku as well as Opus (E1).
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

Step 1 measures these before anything is built.

## The roles

| Role | Who | Why (evidence) |
|---|---|---|
| Plan and brief | the session that asks | It already holds the context, which is the costly part (E0); the brief is where errors start (E2), so the one who knows the intent writes it |
| Implement | a declared call; the owner chooses its runtime and tier per call | Every tier was correct from a precise brief (E1). Codex costs no Claude tokens, Haiku a quarter to a third of Opus |
| Test | the platform: the project's own tiers on the result | The agent's sandbox can't run them all (E4), and the gate must be the same as for the session's own work (R3) |
| Review | a fresh run of the other family, given the brief and the diff, bounded | A fresh run found what every implementer missed (E3); exploring freely costs half an implementation (E3); providers err together (E6) |
| Accept and merge | the session, through `merge-branch` | It checks the change against its intent, and the gate runs as for any branch |

The session reads the diff and the review, not the whole files: what it re-reads is the size of the change.

## The design

### D1. Declaration

A project's `agents:` entry (project-agent-calls.md A1) gains `output: branch` and `paths:`:

```yaml
agents:
  implement:
    tier: standard
    output: branch            # new; the default stays in place (11-09)
    paths: [bin/**, tests/**, docs/**]   # what the result may change; the rest is refused
    timeout: 45m
  review:
    tier: standard
    output: text              # answers only; the run's folder is read-only
```

- **The runtime is the owner's choice**: `llm.points` `<project>/<name>` with `runtime:` (the per-call pin that exists
  today). The project names the work, and the owner decides who does it.
- **Implementer and reviewer.** A call with `output: branch` names its reviewer call (`review: review`). The two calls'
  runtimes must differ: a review call pinned to the implementer's runtime is refused when it starts, and doctor lists
  the pair. The rule is the platform's own, for R3 and E6.

### D2. Where it runs: an export, outside the project

`brunna agent implement --base <commit> [--schema F] < brief`:

1. **The export.** The platform exports `<commit>`'s tracked tree (`git archive`, as the project, through
   `project_git`) into a throwaway folder of its own (`hubconf.throwaway_copy`, in the private temp area, outside every
   project folder). The export has no `.git`, and no git above it.
2. **The run.** The run starts there, confined as `project-agent` is. It has no repo to run git in, so Codex's git
   (B1) has nothing of the project's to reach. Untracked data the agent may need is not in the export; such work stays
   in place (A3).
3. **The Codex adapter** gains this folder class in `folder_refusal`: a throwaway copy the platform marked, with no
   `.git` in it or above it. It also gains `--skip-git-repo-check` for that class (E4), and a `project_doc_max_bytes`
   in the run home's config large enough for the project's instruction file (E5). Each is a conformance check.
4. **Before the brief.** The platform puts a fixed preamble before the brief: the folder is an export with no git; the
   tests it can run are hints (E4); the paths it may change; and it answers with a short summary.

Several exports of one project never collide, so a project may run more than one call at once (D6). That is R2.

### D3. The result: a commit on a branch

When the run ends, the platform compares the export with `<commit>`'s tree:
- **Changes it takes.** Files added, changed or removed under `paths:`; a mode change only for the exec bit.
- **What it refuses**, recording each:
  - a path outside `paths:`;
  - a link;
  - anything under `.git`;
  - the memory branch's files;
  - a file over the size limit.
- **The commit.** It writes the taken changes as one commit on `<commit>`, made as the project by a new `project_git`
  op. The op uses a temporary index and never touches a checkout. The ref is `agent/<call>/<run id>`. The commit's
  author is the call (`<project>/<name>` and its runtime), and its title is the agent's summary line, checked against
  the project's commit rules. A title that fails is replaced by a neutral one, and the session rewrites it before it
  merges.

stdout is the JSON result:

```json
{"branch": "agent/implement/<id>", "commit": "<sha>", "base": "<commit>", "files": [...], "refused": [...],
 "summary": "...", "tests": {...}, "review": {...}}
```

Nothing reaches the project's checkout: the session merges the branch itself (D5). This is "the agent proposes, the
platform checks and acts" (tool-agnostic.md) with git's own object in place of propose_apply's copy-back.

### D4. Tests, and one fix round

- **Tests.** With a commit made, the platform runs the project's `merge` tiers on it (`brunna test --rev`, the same
  runner and the same store of results as merge-branch). The result goes into `tests`: each tier passed or failed,
  with the output file's path.
- **One fix round.** On a failure, the platform runs the call once more, in a new export of the branch's commit. The
  brief is the same, followed by the failing output's tail. Then it tests again. The number of rounds is the owner's
  setting (`agents.fix_rounds`, default 1).
- **What comes back.** A branch whose tests still fail comes back as it is, failure included. The session decides
  what to do with it.

### D5. Review, then the session

- **The review.** With the tests passing, the platform runs the review call. Its prompt is a fixed reviewer prompt,
  the brief and the diff. It may read the export of the branch, but never write it. Its turn and time limits are
  fixed by the platform, so it stays bounded (E3). It answers in a fixed shape, `{findings: [{file, line, what,
  input, severity}]}`, which goes into `review`.
- **The session.** The session reads `summary`, `refused`, `tests`, `review` and the diff. It then does one of three
  things:
  - merges the branch into its worktree (`git merge --ff-only` from the same base, else a rebase) and runs
    `merge-branch` as for its own work;
  - sends a follow-up brief on top of the branch (`--base agent/implement/<id>`);
  - drops it.

  Every finding it doesn't take is said in its merge note.
- **Cleanup.** A branch nobody merged is removed after 14 days with the call's run record, as orphan worktrees are.

### D6. Limits

The calls stay bounded as A5 bounds them:
- **Concurrency.** Branch calls of one project may run `agents.branch_concurrency` at once (owner's setting, default
  2). In-place calls stay one at a time.
- **Daily minutes.** Every call counts toward the project's and the day's minutes: the run, the fix round and the
  review.
- **Usage.** Each run writes its usage row, so the status page shows per project what Codex and Claude each did.
- **Billing.** Billing is A5's gate: a Codex subscription login is `subscription`.

### D7. The brief: what the session writes

The rules file gets a topic, `brunna rules delegate`, read only when a session delegates. It says:
- **When to delegate.** A task whose result the session can state precisely: interfaces, behaviour, what tests would
  show it done. Work whose shape the session is still finding is done by the session itself (E6).
- **What a brief holds.** The goal; the files and interfaces; the behaviour, with the edge cases the session already
  knows; which tests to add; and what is out of scope. It does not restate the project's rules; the export has them.
- **Reading the result.** The session reads a brief's result as the evidence says: the tests are the platform's, the
  review is a lead to check (E3), and "the same mistakes" means the brief was wrong (E2), so the next brief is fixed
  rather than the next run retried.

## Not proven yet: step 1 measures it

Before any of D1 to D7 is built, the same harness as the pilot runs on 4 to 6 real tasks from the projects' to-do
lists, chosen before they are done. Nothing is written after the fact this time. For each task it measures:

- **Doing it versus delegating it.** The Claude-side cost of the session doing it itself, against the session
  writing the brief (measured from that turn), a delegated implementation, a bounded review and the session's merge.
- **Can a bounded review catch bugs?** Every finished change gets 2 or 3 bugs seeded into it; the seeding is scripted
  and recorded.
- **Which reviewer catches them?** The seeded bugs go to a bounded Claude review (standard tier), a bounded Codex
  review, and Codex reviewing Codex's own work.
- **The Codex top tier**, if the owner has subscribed by then, against luna, on the same briefs.

The design goes ahead only if all three hold:
1. The delegated path's Claude-side cost is under half of doing it.
2. A bounded review catches at least the seeded bugs the free review does.
3. The held-out tests pass at the rate the session's own work does.

If a result says otherwise, the design changes with it: a different reviewer, or delegating only some kinds of task.

## For the owner

1. **A second mode.** You decided on 11-09 that a project's agent edits the workspace in place, with no throwaway
   copy. This adds `output: branch` beside it, for tracked code only. The in-place mode stays the default.
2. **A new folder class for Codex.** Codex agent runs today start only in a memory copy or a folder whose git the
   platform owns (B1). D2 adds a platform-made export with no `.git`. The cold review reads this first.
3. **Which projects.** The first version is for projects without `enforce.sandbox`. A sandboxed project's confined
   run has no shell (A2), and Codex's read fence for an export is not designed yet.
4. **Limits.** `branch_concurrency` (default 2), `fix_rounds` (default 1), and whether the daily minutes need a
   separate pool for branch calls.
5. **The subscription.** Its tier decides whether R2 holds: luna was slower than Opus on sv, so more done comes from
   running in parallel, not from speed. Rate limits are unmeasured.

## Security

- **What the agent can change.** It changes only an export. The project's checkout, its `.git` and its memory branch
  are never in the run's folder, and what comes back is a commit the platform made from files it checked (D3).
- **What it can read.** It reads the export: the project's tracked files at one commit, with no untracked data and no
  `.env`. Declared secrets in tracked files are denied as in C. Beyond the export, its reach is what the runtime's
  confinement gives (`project-agent`'s, and for Codex its run home). D2 adds no reach.
- **The review run.** It is read-only and its output is data. The session decides, and the merge gate tests again.
- **The brief.** It is the project's own text, under the call's declared rules, as A's prompt is.

## Steps

1. Measure (above). No platform code. The result is written here, and decides 2 onward.
2. **The Codex adapter**: the export folder class, `--skip-git-repo-check` and the instruction-file limit, each with
   its conformance check.
3. **Branch calls**: `output: branch` and `paths:` in the registry; the export; the `project_git` commit op; the
   refusals.
4. **Tests and the fix round**: the platform's tests on the result, then the fix round.
5. **Review**: the review call, the runtime-differs rule, and the fixed reviewer prompt and shape.
6. **The rules topic and docs**: `brunna rules delegate`, docs, and direction.md.

## Review history

(none yet)
