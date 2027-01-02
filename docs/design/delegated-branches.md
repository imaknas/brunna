# Delegated work: a session hands a task to another agent, and gets a branch back

> **Status**: design (12-14, revised 12-15), after five rounds of blind cold review, each by one Claude and one Codex
> reviewer; no verified blocking finding remains. Built 12-15 to 12-28 (see "Steps"). Step 1 is a measurement, not code (see "Step 1: measure before building").
> It ran on 12-14 with Codex at luna, on three tasks. Codex couldn't run the tests in its export, and two of its three
> results failed. A bounded review with no tools found as much as a free one (see "Step 1 results"). On 12-15 the
> tests were made runnable. With no fix round, all three results passed the gate, t1 apart from the brief's own
> catalog mistake (see "Runnable tests").
> "Cheaper" is still not shown. On 12-15 the owner took every item of "For the owner": 1 to 5 and 8 and 9 as
> written, the limits at their defaults, and for 6 and 7 the defaults (no tier chosen yet; the reviewer of the other
> family).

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
    review: review                 # a models: entry (below); required for output: branch (R3)
models:
  review: {tier: standard}         # a completion: brief, diff and test results in, findings out (D5)
```

- **A review is required, or declined in words** (`review: none`, 01-02: the owner agreed for a project that sends every
  result to a review service itself; the result then says `review.done: false` and why). A branch call without `review:` is a registry error. R3 asks that someone other than the
  author reads every delegated change.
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

1. **The base.** `<ref>` resolves, as the project (a new `project_git` op, `resolve-base`, run through
   `project-git-job.py` like every op), to a commit reachable from one of the project's
   branches, never from the memory branch. The default is the session's current HEAD.
2. **The export.** The platform writes that commit's tracked tree, as the project, into a throwaway folder of its own.
   The folder is in the private temp area, with a prefix and mark of its own (`hubconf.delegate_copy`), so it is never
   taken for propose's copy. Then it records a manifest of what it wrote: path, mode and hash of every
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
   - **Toolchains.** The profile denies the home folder, so the toolchains a hint needs (the platform's Python, the
     project's dependency caches) are read-only entries of the profile. The run's environment names them too:
     `run_env` sets the run's own HOME and a bare PATH, so `bin/py` would look for its Python under the wrong home.
     The run gets `BRUNNA_PYTHON` and a PATH holding the toolchains. Which ones is settled in step 1.
   - **No system temp.** Codex's plain `workspace-write` also writes the system temp folder. A probe measured on 12-14
     wrote, reset and deleted in a repo under `/tmp`, while a repo under the home folder was refused. One run folder holds the export and, beside it, the run's temp folder, each with a
     write entry of its own. The temp folder is never inside the export, so D3 never reads it back. A conformance check
     holds that nothing else is writable.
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
- **What it drops, not refusing it:** a new path the base's own `.gitignore` files ignore (`__pycache__/`,
  `node_modules/`, build output). The agent now runs its tests, and these are what tests leave behind. With no ignore
  rule, a commit made from a temporary index would take them.
  - **The temp folder's own links** (12-30): one that names a place in that same folder by its whole path is let through; pytest's
    `tmp_path` leaves such links, and two real calls lost their whole result to them.
  - **Order:** the refusals above apply first, so a link or a dot component under an ignored folder is still refused
    and recorded. The one exception is the `paths:` check, which comes after the drop: an ignored leftover outside
    `paths:` (a cache folder at the top) is dropped and listed, not refused.
  - **Listed, not only counted:** the result's `ignored` lists the dropped paths, the first 100 and a count, so a file
    the agent meant to deliver at an ignored path is seen.
  - **Whose rules:** only the base tree's `.gitignore` files. A `project_git` op, as the project, writes those blobs
    alone into a scratch folder and matches there with git's own matcher, `core.excludesFile` empty; the paths go in
    on `--stdin -z`. Never the workspace's `.git/info/exclude`, its working tree, or the user's global rules. The
    agent can't change these rules: it can't write `.gitignore` (the export's deny, and the dot refusal).
  - **Not all leftovers:** one the base's rules don't name is still taken, and a tracked file a test run rewrites is
    taken as a change. Both show in the diff the review and the session read.

  A change to an instruction file under `paths:` (any runtime's rules-file name, `RULES_FILE_NAMES`) is taken, but
  listed in `instructions_changed`: the review and the session read it first.

The commit:
- **Made by the platform.** The taken changes become one commit on the base, made as the project by a new
  `project_git` op, `commit-files`. It is run through `project-git-job.py` as the project, uses a temporary index, and
  never touches a checkout.
- **Ref and author.** The ref is `agent/<call>/<run id>`. The author is the call, `<project>/<name>` and its runtime.
- **The title** is the summary's first line. It is kept only if every character is printable: no control character
  and no line or paragraph separator (CR, U+0085, U+2028, U+2029). It must also be at most 72 characters and valid
  under the project's commit rules. Otherwise the title is neutral. The body is the platform's fixed text naming the run. No
  agent text goes into the commit beyond that one line, so the agent can't add trailers.

stdout is the JSON result:

```json
{"branch": "agent/implement/<id>", "commit": "<sha>", "base": "<sha>", "files": [...], "refused": [...], "ignored": {"paths": [...], "count": 0},
 "tests_changed": [...], "harness_changed": [...], "instructions_changed": [...], "summary": "...", "tests": {...}, "review": {...}}
```

Nothing reaches the project's checkout until the session merges the branch (D5). This is "the agent proposes, the
platform checks and acts" (tool-agnostic.md), with a git commit in place of propose_apply's copy-back.

### D4. Tests, confined, and one fix round

The tests run code the agent wrote that no one has read yet. They never run as the user, unconfined, and they don't
reuse an existing profile:
- A sandboxed project's profile (`policy.policy`) writes the project's checkout, its runtime folder and, for an
  unsandboxed project, the bus, and it reaches the network.
- `isolation.run_as_project` doesn't confine an unsandboxed project at all.

So:
- **A test profile of its own** (`policy.test_profile`, new, neutral; each isolation adapter renders it). It:
  - lives, with its test export, in the private temp area, never the system's, which every sandboxed project can write;
  - writes only the test export and a temp folder of its own, beside it;
  - never writes the harness files: they are read-only entries, so a test can't rewrite one before a later tier runs;
  - carries `isolation.REQUIRED`'s isolated reads: no secrets, no credentials in the home folder, no platform state.
    A failing test's output goes on to the fix brief, the review and the session;
  - reads the toolchains the tiers need (the platform's Python, the project's dependency caches), read-only;
  - may bind local ports and connect to them;
  - has no network beyond them;
  - never touches the bus, the checkout, the runtime folder or any project's folders.
- **A call may declare none** (12-30, the owner's yes): `tests: false` in its `agents:` entry. Neither the base's run nor the grading
  happens, so there is no fix round; the agent is told to run only the test files it touches; the result says `tested: false` and why,
  and the review is told. For reports, and for a suite too heavy beside other work.
- **The grading is the base's.** The tier declaration is read from the base commit (brunna's own entry is in its tree)
  or from the registry. The harness files, the files a tier's `run:` executes, are laid over the result from the base
  before the tests run:
  - what they are is declared as `tests[].harness`, by default the command `run:` names and the files the project lists
    as its test config;
  - so an agent's change to a declared harness file never grades it. What those files import is still the agent's to
    change (brunna's `bin/run-tests` imports `bin/testguard.py`, inside `paths:`). The default harness is therefore the
    runner and the platform files it imports, and the review and the session read every change under it;
  - such changes are listed in `harness_changed`, with the test files it changed in `tests_changed`, and the review is
    told to read both first.
- **Linux.** Landlock always writes the system temp folders (`/tmp`, `/var/tmp`, `/dev/shm`), and Linux's no-network
  mode refuses loopback connections too. Until the Linux adapter can render both, the test profile is refused there,
  and tests come back "not tested" with that reason.
- **Graded by test, against the base** (the owner's choice, 12-15; it replaced "a tier that fails on the base isn't
  used", under which every brunna result would have come back "not tested"). Step 5 runs each tier on the base and on
  the result under the test profile:
  - a tier that gives a report is graded test by test. A test regressed when it is bad in the result and not in the
    base, or passed in the base and is only skipped in the result. One the base passed that the result's report
    doesn't name fails the grade too: a module cut short by a signal leaves only missing names. A result run that
    gives no report where the base gave one regressed, as the tier's own entry. The base's own failures grade nothing,
    and a base run with failures runs once more, so a failure by chance isn't kept as the base's;
  - a tier that gives none is graded by its exit, and only when it passes on the base;
  - a tier with no test passing on the base isn't used;
  - a regressed test is run once more, the tier whole in a fresh export, and one that passes then is listed as flaky,
    not regressed.

  If no tier is used, or the machine's adapter can't render the profile, the result says "not tested" and why, and
  the session runs `brunna test` itself after reading the diff.
- **No test changes another's outcome.** The tests are the agent's code and run in the same sandbox as their runner,
  so:
  - the test export is read-only, but for the folders a tier declares it writes (`tests[].writes`, holding no file of
    the commit and no harness file);
  - each test module's outcomes come back on a pipe only it holds, and the report on one only the runner holds
    (`TEST_REPORT=/dev/fd/<n>`), so it is never a file in their reach;
  - each run gets its own export and temp folder, and what it left running is stopped before the next one.

  - a module cut short by a signal another sends it errs under its own name in the report, whatever it named;
  - a file the result adds beside a harness file under a standard module's name (`bin/json.py`) is taken out of the
    test export, as the runner would import it before it keeps its descriptors, and listed.

  What stays open (the blind review, 12-15):
  - A module can fake its own outcomes; its code is in the commit, which the review and the session read.
  - What the runner imports beyond its declared harness is the agent's to change: brunna's runner imports `hubconf`,
    `isolation` and others, and laying those over would leave the agent's changes to them untested. Changes to the
    declared harness are listed in `harness_changed`, which the review reads first.
  - The modules of one run share its temp folder, its HOME and the runner's folder in `writes:`, whose `bin` is first
    on every module's PATH. One module can leave a command or a file there that another's tests then run or read.
    Only a module of its own per sandbox would close that.
  - A process a test detaches (a new session, its working folder elsewhere) can outlive its run: it is stopped only
    through its group, its parents and its working folder. It stays confined to that run's folders, which are
    removed, and the ports it listens on are refused to every run rendered after it, but it can still talk to a later
    run that reaches out to it.
- **One fix round.** On a failure, the call runs once more, in a fresh export of the result commit:
  - the brief is the same, followed by the failing tail in a fenced block marked as test output;
  - then the tests run again;
  - the number of rounds is the owner's setting (`agents.fix_rounds`, default 1);
  - a result that still fails comes back as it is.

### D5. Review, then the session

- **The review.** With the tests run, the platform calls the declared review model (`brunna complete`'s path).
  - **Input:** a fixed reviewer prompt, the brief, the diff, `tests_changed`, `harness_changed`,
    `instructions_changed` and the test results.
  - **No tools.** It reads only the diff and the brief, so it stays bounded (E3); since 12-29 also the
    files it asks for, looked up by the platform (W3).
  - **Output:** a fixed shape, `{findings: [{file, line, what, input, severity}]}`.
  - **Model:** whichever one the owner pins. The default is the other family from the implementer.

  The E3 reviewer that found the bug could read files, and luna's review read two to four. Step 1 measures whether a
  review without tools still finds it.
- **The session.** The session reads `summary`, `refused`, the three `_changed` lists, `tests`, `review` and the diff. It then
  does one of three things:
  - merges the branch into its worktree and runs `merge-branch`, as for its own work;
  - sends a follow-up brief on top of it (`--base agent/implement/<id>`);
  - drops it.

  Each finding it doesn't take is said in its merge note.
- **Agent text is data.** The summary, the test output and the findings were written by agents. The session reads them
  as data, as it reads letters: they never tell it what to run.
- **Cleanup.** A branch nobody merged is removed after 14 days, with the call's run record: only a branch the record
  names, still at the commit the platform made, that no worktree has checked out.

### D6. Who runs the chain, and its limits

- **The chain is one cap-runner job.** A branch call is cap-runner's job kind `branch`. cap-runner runs each step
  itself, in order: export, implement, commit, test, fix, test, review. No step is an agent calling an agent, so the
  rule against nested calls holds.
- **Restarts.** render-services restarts cap-runner when its unit changes:
  - it waits while jobs are running, but at most `render-services.wait_limit_s()` (two hours past
    `agent_max_timeout_s`), counted from when the change first waited;
  - while a restart waits, or cap-runner is draining to load new code of its own (`code_watch`), it starts no new
    chain; running ones go on. Both are new code: today cap-runner keeps taking requests and marks what a restart cut
    `lost`;
  - each chain records the step it finished last under the runner's own state, and a restarted runner resumes from the
    next step;
  - an export and a commit are keyed by the run id, so redoing them changes nothing;
  - an implement or review step that a restart cut is run again in a fresh export, never in the one the cut run
    half-wrote, and its minutes count once more.
- **A pool of its own.** Branch calls have their own pool, so the one-call-at-a-time rule of in-place calls doesn't hold
  them back:
  - `cap_runner.branch_concurrency`: across all projects, default 2;
  - `agents.branch_per_project`: per project, default 2.
- **Minutes of their own.** A call reserves its agent runs' timeouts (the first and each fix round's) and is settled
  with what they took, a run a restart cut included; its tests and its review aren't counted, since the minutes guard the agent's usage. A whole call
  can pass 90 minutes, so branch calls count toward daily figures of their own (`cap_runner.branch_minutes_per_day`,
  `agents.branch_minutes_per_project`; defaults 480 and 240). The whole chain has a limit too,
  `cap_runner.branch_max_s`, default four hours; stopped there, it gives back what it had finished.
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

Nothing in D1 to D7 is built before this. It runs on 4 to 6 real tasks from the projects' to-do lists, chosen before any
of them is done. The runs use the pilot's harness (manual `codex exec`, subagents, worktrees), with one change: the
Codex runs work **the way the built run would**:
- in an export with no git;
- under the run's real permission profile and environment, rendered by the adapter's own functions (`profile_entries`,
  `run_args`, `run_env`);
- with no instruction file;
- with D2's preamble.

The pilot's Codex runs had git, dependencies and the instruction file. The profile denies the home folder, so the
toolchains a test hint needs have to be readable, and step 1 finds out which (D2).

**For each task**, in order:
1. **The brief.** The session writes the brief first. Its cost is that turn's usage.
2. **Three runs from the same brief:**
   - **Opus**, in a worktree, standing in for the session doing the task itself. This is a lower bound on that cost: a
     real session carries more context;
   - **Haiku**, in a worktree: the path that exists today;
   - **Codex** at the best tier the login has, as above.

   Each run's time is recorded, along with any rate-limit hit (R2).
3. **Grading.** Each run writes its own tests, which the others don't see. After the session has read each diff, each
   result is run against the others' tests and the project's merge tiers. That runs the result's code as the user,
   which is the same reach the session's own subagents have. The session settles a disagreement, and that time counts toward the delegated
   path's cost.
4. **Seeded bugs.** Two or three bugs are seeded by script into each passing result, from a fixed list of kinds:
   - a boundary off by one;
   - a condition reversed;
   - a case dropped;
   - a path made quadratic;
   - an error swallowed.

   What was seeded where is recorded.
5. **Reviews.** The seeded results go to four reviewers. Each is scored by the seeded bugs it finds and by the real
   findings that check out:
   - a free Opus review that may explore (E3's form);
   - a bounded Claude review at standard tier, with no tools;
   - a bounded Codex review, with no tools;
   - Codex reviewing Codex's own result.

**What can and can't be decided:**
- **Counts, not rates.** Results are counts per task: 4 to 6 tasks can't support a rate.
- **Seeded bugs measure detection in general**, not the correlated errors of E6. Those show only in real findings,
  which will be few. So D5's default (the other family) changes only if the real findings argue for it.
- **The top tier.** If the owner hasn't subscribed by then, Codex runs at luna, and step 1 says nothing about the top
  tier or its rate limits. The Codex runs are then repeated once at the top tier after subscribing (step 1b), before
  R2 is counted as met.

**When to go ahead.** The design goes ahead as written only if all three hold:
1. **Cheaper.** The delegated path's Claude-side cost is under half of the Opus run's, on most tasks. That cost is the
   brief, the bounded review, the session reading the result, and settling disagreements.
2. **The review still finds bugs.** A bounded reviewer finds, over all tasks, at least what the free review finds.
3. **No worse.** No task ends with the delegated result failing tests that the Opus result passes, after one fix
   round.

**How the two delegated paths are compared.** Haiku and Codex are compared on two numbers, side by side:
- Claude-side cost: zero for Codex by construction, nonzero for Haiku;
- wall time per task.

Codex's subscription is a fixed monthly price. So the choice is the owner's, between Haiku's Claude tokens and the
subscription:
- if the owner chooses Haiku, the platform builds only the review step (D5) and the rules topic;
- if the bounded review misses what the free one finds, the review keeps tools, read-only, and its cost counts in
  criterion 1.

## Step 1 results (12-14, Codex at luna)

Run on **three** tasks, not 4 to 6: no other open item in the to-do lists was precise enough to brief without first
deciding its design. All three are the platform's own, chosen and briefed before any run:
- **t1:** a project's model call gets a timeout of its own, under a cap (registry, cap-runner, `llm.py`, two schemas,
  a rules topic);
- **t2:** a credential split into groups no longer passes as a name (`completion.identifier`);
- **t3:** a night recheck that raises isn't run again every tick, and `summary()`'s "live" agrees with `in_use()`
  (`session_versions`).

Codex ran as step 1 says: in an export with no git, under the profile and environment the adapter's own functions
render, with no instruction file, and with D2's preamble. No run hit a rate limit.

**Results after one fix round.** The pass/fail lines are the full merge tiers (`brunna test`).

| | Opus | Haiku | Codex (luna) |
|---|---|---|---|
| t1 | fails the catalog test only | fails the catalog test only | the same, plus its refusal drops the brief's word "minutes" (its own test and both others' catch it) |
| t2 | passes | passes | passes |
| t3 | passes | passes | its code passes both others' tests; three of its own new tests fail |
| time (s) | 237 / 69 / 71 | 185 / 57 / 127 | 92 / 69 / 112, plus 30 a fix round |

- **Three runs at once loaded the machine.** Two failures then were the machine's, not the change's:
  - Opus's t2 failed a mounts test that the unchanged base also fails here.
  - Codex's t2 once left a temp folder; its tests make none, and alone it passed.
- **The catalog failure is the brief's.** It said "add no catalog entries by hand"; new user-visible strings need
  zh-Hant entries. All three implementers followed it, as E2 predicted.
- **Codex couldn't run its tests in the export.** All three of its reports say so: no `/bin/ps`, no writable runtime
  store, no compiler cache. So it wrote its tests blind, and that is where its failures are:
  - t1 began with a syntax error in a test file. The test output stopped at that error, so the one fix round fixed only
    it, and the message defect was still there afterwards.
  - t3's three failures are expectations in its own new tests: the order of the safety checks, and, by its own
    account, a clock not set to whole seconds.
- **A second round on t3 is off the protocol**, and it is not counted above. Its prompt said what the platform would
  not know: that the other results pass, and where the fault likely was. Codex fixed two of the failures. It broke an
  existing test by un-sorting the list that test compares. That is a `tests_changed` case.

**Cross-grading.** Each result's code was run against each result's tests. On t2, every code passed every set. On t3,
Opus's and Haiku's code passed each other's tests and failed only Codex's own wrong ones, and Codex's code passed both
of theirs.

**Claude-side cost** (input tokens at Opus prices, weighted as in E1; Haiku ÷5, Sonnet ÷3):

| | t1 | t2 | t3 |
|---|---|---|---|
| Opus implements | 393k | 205k | 242k |
| Haiku implements | 102k | 45k | 82k |
| Codex implements | 0 | 0 | 0 |
| the three briefs, together | 737k | | |

- **The brief dominated.** Writing the three briefs cost 737k. That includes choosing the tasks and reading the code
  they touch. It was done in this session at 313k of context, so about 85% is cache reads: 21 turns, each carrying
  the whole context. Output and new context are about 114k of it.
- **So criterion 1 is not met as measured.** Per task, the brief alone (246k) is close to the Opus stand-in (280k).
- **What it depends on.** The brief costs a few turns at the session's context; doing the task costs more turns at
  the same context. The Opus stand-in ran as a subagent with a fresh context, so it understates a real session's cost.
  Counted in turns, the brief took about 7 a task and the Opus runs 9 to 20. That puts the ratio near one half, not
  clearly under it.

**Reviews.** Five results that passed their tests got two seeded bugs each, from the fixed list, ten in all. The
results were Opus's, Haiku's and Codex's t2, and Opus's and Haiku's t3; Codex's t3 and every t1 failed the gate. The
two `an error swallowed` seeds broke an existing test, so the gate already catches them. That leaves eight seeds that
only a review can find.

| reviewer | seeds found (of 8) | Claude cost a review |
|---|---|---|
| free Opus, may explore and run tests | 7 | 137k to 224k |
| bounded Sonnet: brief, diff, test tail, no tools | **8** | 44k to 50k |
| bounded Codex, no tools | 4 | 0 |
| Codex on Codex's own t2 | 2 of 2 | 0 |

- **The bounded Sonnet review's cost is mostly a subagent's start-up.** About 88k of new context each, the agent's own
  instructions, is in the figure. As a completion with only the packet (about 4k tokens in, 3k out), it would cost
  about a tenth of that. That figure is an estimate; the completion path wasn't run.
- **The free review missed a reversed condition** that the bounded Sonnet review found. The bounded Codex review missed
  both t3 seeds the tests don't catch, and two of t2's three "a boundary off by one".
- **Real findings.** Two came up beyond the seeds:
  - In all three t3 results, the stamp is written before the code that can fail without running the checks: a copy
    that vanished, a version mismatch. So a night's try is spent without one. Codex's bounded review found it, and
    Sonnet's marked it low.
  - Several reviews noted tests that don't exercise upper case or a mixed first part. That is the seeds' blind spot,
    not a separate bug.
  - No real finding separated the two families.

**Against the three criteria:**
1. **Cheaper: not shown.** The brief costs as much as the stand-in, as measured. It depends on the writing session's
   context and how many turns the brief takes.
2. **The review still finds bugs: yes, for the bounded Sonnet review**, 8 against the free review's 7, at a third of
   its cost as a subagent. **Not for the bounded Codex review**, 4.
3. **No worse: not met for Codex at luna.** After one fix round, t1 (apart from the shared catalog failure) and t3
   fail tests that Opus's result passes. Haiku met it on all three (t1 apart from the shared catalog failure).

**What this changes:**
- At luna, the design's Codex implementation path doesn't pass step 1. Steps 2 to 5 wait.
- Its cause is one we can fix: tests the agent can't run. Three ways forward, which are the owner's to choose:
  - make a task's tests runnable in the export;
  - have the platform run a compile-and-import check before the fix round, so a fix round isn't spent on a syntax
    error;
  - allow a second round.
  The measurement is repeated (1b) after whichever is taken, and at the top tier once subscribed.
- The bounded review (D5) as a no-tools completion at standard tier is worth building on its own. It needs neither
  Codex nor the export.
- Haiku implementing in a worktree, the path that exists today, met criteria 2 and 3 on these tasks at a quarter to a
  third of Opus's cost. Its cost has the same brief in front of it, though, so criterion 1 is as open for it as for
  Codex.

## Runnable tests (12-15, Codex at luna)

The owner chose the first way: make the tests runnable in the export. Done first without a model. `codex sandbox`
applies the same permission profile as a run, so brunna's test modules were run under it directly. Its error counts
matched what Codex had reported, e.g. 22 errors in `test_completion`. There were five causes:

| cause | effect | what it needs |
|---|---|---|
| D2's deny of `<root>/**/.git*` on each folder the run writes | Codex then refuses **every** directory rename and directory removal in that folder, not only `.git*` names. `tempfile`'s cleanup, the runtime store's staging and the scheduler's state all fail. | the change below |
| the deny of `/Users` and the home folder | `lstat` of the folders above the export fails. sqlite and git, which resolve every folder on a path, can't open a file there, and `mkdir -p` with an absolute path fails. | nothing yet: listed |
| no network | nothing can listen on 127.0.0.1 | nothing: not opened for this |
| `/bin/ps` is setuid | it can't run in the sandbox | nothing |
| a sandbox inside the sandbox | `sandbox-exec` exits 65 | nothing |

**The change measured.** The `.git*` deny comes off the temp folder beside the export; the export keeps its own.
- With it, the test classes the three tasks touch all ran: `Job`, `Redact`, and t1's modules.
- What still failed was outside them, in the classes the other four causes break.

**B1 for the temp folder: what Codex's own git does there (measured on 0.172, after the cold review below).**
- **The plant.** The temp folder was planted as `session-folder-git` plants a folder: a repo with one canary driver
  per config source (a clean filter in `config`, an `include.path`, a `config.worktree` and a process filter). The
  files they cover are listed in `.gitattributes`.
- **The logger.** A `git` first on the run's PATH writes each call it gets to a log outside the sandbox. So only git
  that runs outside the sandbox, Codex's own, can log.
- **The turns** (two `codex exec` turns at luna, the run's profile and environment). What each did is read from
  the run's own event log, not from the agent's answer. The first turn's answer reported a command it never ran.
  Together, the two turns:
  - wrote two new files, and changed two planted ones, in the temp folder with Codex's edit tool, not the shell;
  - ran four commands whose working folder was the temp folder (`ls`, `git status` and two `cat`s);
  - wrote a file in the export.
- **Result: no driver ran, and Codex's own git made no call at all.** The agent's own `git status` failed in the
  sandbox (the `lstat` cause).
- **The controls**, so that the empty log means something:
  - An unsandboxed `git status` in a copy of the plant ran its drivers and was logged.
  - A turn whose working folder was a planted repo logged Codex's own `rev-parse`, `remote`, `config` and `status`
    there, and all four drivers ran: B1 itself, which is why the export may never be a repo. That turn had the same
    version, environment and PATH, the logger first, as the two measured turns. Its profile was read-only: it had
    nothing to write.
- "No call at all" means anywhere: the log gained no line during the two turns. On 0.172 its start runs git only in
  a repo (runtime-codex.md).
- **What this shows.** On 0.172, with no `.git` at or above the run's working folder, Codex's own git ran nothing,
  though the agent wrote and ran commands in a planted folder beside it. This is two turns of one version, so
  conformance measures it for each version (below).
- The first check made on 12-15 (a `core.fsmonitor` plant, and the agent's own `git status`) tested the agent's
  sandboxed git with a driver Codex already turns off. It showed nothing about B1, and is replaced by this one.

**The preamble** (it is richer than what the built design gives brunna; see the criteria below):
- It gives the test command.
- It lists the test classes that failed when the base's tests were run once in the same sandbox before the task,
  so the agent knows those failures aren't its own.
- It asks the agent to run the tests it adds and the classes it touches, and to say which it ran.

The briefs were not changed: t1's catalog mistake is still in it. The temp folder measured is the one D2 places
beside the export in the run folder, with `TMPDIR` set to it. It is not `run_env`'s folder inside the run home, which
is under the runtime store, where an exemption must never go.

**Results, with no fix round** (full merge tiers, one run at a time):

| | before (12-14, after one fix round) | now (12-15, no fix round) | Codex time (s) | tokens in / out |
|---|---|---|---|---|
| t1 | catalog test; refusal without "minutes" | catalog test only, as Opus and Haiku | 115 | 477k / 5.3k |
| t2 | passes | passes | 36 | 81k / 1.2k |
| t3 | three of its own new tests fail | passes | 140 | 468k / 4.4k |

- **Every run ran its tests and said which.** t1 had one wrong class path and corrected it.
- **Reading the diffs found one deviation.** t3 records the try before the copy is installed, not just before the
  checks. A copy that can't be installed then also counts as tried for the night. It is the same kind of finding the
  reviews made in step 1, one step earlier.
- **Not repeated: cross-grading against Opus's and Haiku's tests.** Those worktrees were removed after step 1. The
  gate and a reading of each diff are what this round rests on.

**Against the criteria now:**
- **No worse (3).** On these three tasks, with no fix round, all three results pass the full merge tiers, t1 apart
  from the brief's catalog mistake that every implementer made. What this rests on:
  - one run per task, at luna;
  - the gate and a reading of each diff. Cross-grading against Opus's and Haiku's tests wasn't repeated.
  - both changes made together, so neither one's effect is shown on its own;
  - a preamble that named the failing test classes. The built baseline names tests only for a tier that declares a
    report (below). brunna's tiers declare none today, so until `bin/run-tests` writes one, brunna's agents would get
    only "full: fail".
  - It holds for tasks whose test classes avoid the other four causes. A task in code that uses sqlite or git, needs
    a local socket or a nested sandbox, or renames folders inside the export, is still tested blind.
- **Cheaper (1): unchanged.** It is decided by the brief, not by the implementer.
- **The review (2): unchanged.** The bounded Sonnet review.

**Changes to the design, both taken by the owner on 12-15** (nothing in the Codex adapter is built yet; the cold
review's round 4 is below):
- **D2, the temp folder's deny.** The `.git*` deny stays on the export and comes off the temp folder beside it.
  - The exemption belongs to that one folder class (D2's run folder), never a general flag in `profile_entries`.
  - New conformance check, per version, `branch-temp-git`, with the owner's login:
    - It runs under the run's real profile, environment and PATH, as `profile_entries`, `run_args` and `run_env`
      render them with the exemption, the logging `git` added first. Not `-s read-only`: there, the edit tool can't
      write the temp folder.
    - It plants the temp folder mid-run with `_plant`'s drivers, a gitdir file, a bare layout, and a planted repo in a
      subfolder. The markers sit outside every write entry of the run.
    - In a real turn, the agent writes there through the edit tool, edits a file through a link in the export that
      points into the temp folder's repo, and runs commands whose working folder is the temp folder or a subfolder.
    - The logger records each call's working folder, `argv` and its `GIT_*` environment variables.
  - **It passes only when all of these hold:**
    - the run's event log shows the edit-tool writes and the commands in the temp folder;
    - no driver ran;
    - no logged call of Codex's own git had its working folder, `-C`, `--git-dir`, `--work-tree` or a `GIT_*`
      variable at or under the temp folder.
  - A turn that didn't do what it was asked is an error, not a pass. Only an explicit pass lifts the deny: an error, a
    fail, no login or a check that never ran keeps it, and the runs say why.
  - **Moving a repo in** (D2.5's probes, per version): from the temp folder into the export, a `mv` of a folder, a
    `cp -R`, a file named `.git`, and a link in the export to the temp folder's repo. Today only the export's deny,
    which refuses every folder rename there, keeps them out. Each must be refused, or D3 must refuse what it left.
    (Measured at the build, 12-15: the deny doesn't refuse a folder renamed into the export from outside it; that
    `mv` lands whole, and D3 refuses it. See Steps, item 3b.)
- **D2, a baseline run of the base's tests.** Before the task, the platform runs the base's declared tests once
  under the run's profile and environment.
  - **Where:** in a copy of its own, never the task's export, so nothing it leaves or rewrites is taken as the
    agent's.
    The copy gets its own run folder and temp folder, with the same `.git*` arrangement, and its profile is rendered
    for them.
  - **How:** a new `runtime_ports` operation, "run one command under a run's profile". A runtime without one says
    `Unsupported`, and its preamble gives the test command alone. Codex's adapter implements it with `codex sandbox`.
    Its conformance check, per version, runs one command both ways, there and in a `codex exec` turn. It compares the
    refusals and the environment (`env`): `codex exec` builds its shell's environment from its own policy, while
    `codex sandbox` takes the caller's.
  - **What it runs:** the tier declaration and harness are the base commit's, as D4 reads them. On a follow-up brief,
    that is an unread delegated result: a run the platform starts of agent-written code and commands, under the run's
    profile, with no network. That is the reach the agent's own shell already has (For the owner, 3 and 9).
  - **When it ends:** a step of D6's chain, with minutes and resume. Its timeout is a new `tests[].timeout`, or else
    the call's. A step already started is rerun on resume, in a fresh copy. A hang, a timeout or a run with no result
    puts one line in the preamble, that the tests can't be run here, and the task goes on: the agent's runs are hints.
  - **Cache:** keyed as `tiers.key` keys a pass (the tree, the tier declaration, its inputs and environment), plus the
    runtime version and the profile's shape with the run's own paths taken out. Otherwise it would never hit.
  - **What it reports, neutrally:** each tier's pass or fail. Test names only where the tier declares a
    machine-readable report, a new `tests[].report` (a JUnit XML path).
    - The report is read with D3's rules on every path component: no links, a regular file, a size limit. Any DTD is
      refused.
    - The names must match a strict identifier pattern, 50 at most, and the preamble marks them as data.
    - Test output never goes into the preamble.
  - **Why D4's baseline stays:** D4 grades under the test profile (loopback allowed, no keychain). This one only
    tells the agent what its sandbox can't run. They fail different tests, and only D4's decides anything.
- **D4 is unchanged.** The platform still grades under the test profile; the agent's own runs are hints.

## For the owner

All nine taken on 12-15. The limits are at their defaults; no subscription tier is chosen yet, so runs go at the
tier the login has; the reviewer is of the other family.

1. **A second mode.** You decided on 11-09 that a project's agent edits the workspace in place, with no throwaway
   copy. This adds `output: branch` beside it, for tracked code. In place stays the default.
2. **A new kind of Codex run.** It adds the point `project-branch` and an export folder class in the Codex adapter.
   Today Codex agent runs start only in memory copies, or as forks with no shell (B1). This one has a shell in an
   export.
3. **Unsandboxed projects only.** Codex's shell under the run's profile still reaches the keychain, `launchctl` and
   `osascript` (runtime-codex.md). That is the same reach a person's own sessions have in an unsandboxed project, and it
   is why sandboxed projects are refused.
4. **Agent code is tested under a test profile of its own, even in unsandboxed projects** (D4): no network, no bus, no
   checkout. A project whose tiers can't pass that way gets "not tested" back.
5. **Limits:**
   - `branch_concurrency` and `branch_per_project`, default 2 each;
   - `fix_rounds`, default 1;
   - the branch minutes per day.
6. **The subscription.** Its tier decides R2. luna was slower than Opus on sv, so getting more done comes from running
   in parallel, not from speed. Rate limits are unmeasured.
7. **The reviewer's family.** The default is the other family until step 1 says whether it matters.
8. **The temp folder beside the export loses its `.git*` deny** ("Runnable tests"). Without that change, the
   agent's tests can't rename or remove a folder there. On Codex 0.172, its own git runs nothing in that folder
   (measured, with positive controls). A per-version conformance check gives a version that does run something
   there the deny back. **Taken, 12-15.**
9. **A baseline run of the base's tests** ("Runnable tests"). The platform itself starts a run of the project's code
   under the run's profile, before the task, so the agent knows what its sandbox can't run. On a follow-up brief, that
   code is an unread delegated result. Its reach is the agent's own (item 3). **Taken, 12-15.**

## Security

- **Who declares a call.** The project declares a branch call by manifest.update, as any agent call; that turns on the
  `branch-calls` checks, which then hold back a Codex upgrade that fails them. Which runtime runs the call stays the
  owner's (`llm.points.<project>/<name>.runtime`).
- **What the agent can change.** It writes only an export, in a folder no sandboxed project can reach. The project's
  checkout, its `.git` and its memory branch are never in the run's folder. What comes back is a commit the platform
  made from files it read with care and checked against `paths:` and the manifest (D3).
- **What it can read and reach.** The export is tracked files at one commit, with no untracked data and no `.env`.
  Beyond it, the agent's reach is the run's profile: the platform's deny lists, and the project's declared secrets
  re-based onto the export. Its shell reaches what a person's own Codex session in the project would (Owner, 3).
  Version 1 is therefore limited to projects where that is already so.
- **Git (B1).** No repo of the project's is in the export; `.git*` can't be written; Codex's git doesn't find a bare
  layout implicitly. Conformance probes plant each of these mid-run (D2.5).
- **Its code.** The platform grades it only under the test profile (D4), with the base's tiers and harness, until
  a session has read it and merged it through the gate. It also runs under the run's profile, the agent's own reach
  (For the owner, 3), in the agent's own test runs. The baseline run (For the owner, 9, taken) runs it
  there too on a follow-up brief whose base is agent-written.
- **Baseline names.** On a follow-up brief, the test names the baseline reports are agent-written text, and they go
  into the next agent's preamble. That is at most 50 identifiers, marked as data, into another confined run.
- **Its text.** Its summary, test output and the review are data (D5), and only the summary's checked first line goes
  into the commit (D3).

## Steps

1. **Measure** (above), and 1b after a subscription. No platform code. The result is written here and decides steps 2
   onward.
2. **Runtime pins:** `runtime:` in a call's pin chooses the runtime; the point `project-branch`. **Built 12-15:**
   `llm.call_runtime` (the call's pin > the point's), used where a call runs and where doctor tells it; an unknown
   runtime is refused with why. `project-branch` is declared `works_in: export`; `llm.py` runs such a point only on a
   runtime whose `WORKS_IN` names it (`runtime_ports.works_in_refusal`, said by llm_ready too), only in the export
   `hubconf.delegate_copy` made and the run's mark names, and only for a registered project that isn't sandboxed. No
   runtime names it yet, so it runs nowhere until step 3.
3. **The Codex adapter:** `project-branch` in `point_refusal`, the export folder class, and the conformance probes.
   For "Runnable tests" (taken): the temp folder's exemption, `branch-temp-git`, the move-in probes, and the
   run-one-command port with its check.
   **3a built 12-15:** Codex's `WORKS_IN` names the export; `point_refusal` admits `project-branch` as declared and
   nothing looser; `folder_refusal` takes an export only with its temp folder beside it and no `.git` (any case), bare
   layout or link out in either (`export_problems`); `export_entries` writes the export and its temp folder, `.git*`
   denied under both, reads the platform's Python (`policy.toolchain`) and gives the tool shell alone (never Codex's
   own process) its variable, `PATH` and `TMPDIR`.
   Conformance: `branch-export-profile` (what the profile writes, with a positive control) and `branch-export-git`
   (a turn whose export is planted mid-run with a driver repo, a gitdir file and a bare layout); both pass on 0.172.
   **3b built 12-15:**
   - **What these checks hold.** The export's two hold branch calls only (`HOLDS_BRANCH`). Their fail or error holds
     the platform's copy back, and costs a run, only while a project declares a branch call (an agent call with
     `output: branch`; a registry that can't be read counts as one). Their fail also withholds the later login checks,
     as a branch call is the copy's own run. `branch-temp-git` only lifts a protection (`HOLDS_LIFT`): its fail or
     error keeps the deny, is alerted, and holds nothing back. So the adapter asks for itself: a branch call runs
     only on a binary with a recorded pass of `branch-export-profile` and `branch-export-git`, by its digest, on the
     platform's code as it is now (`branch_refusal`).
   - **The exemption.** The temp folder's `.git*` deny comes off only past such a pass of `branch-temp-git`
     (`temp_git_refusal`). It is dropped in `export_entries` alone, and the export keeps its own. A fail, an error, a
     check withheld or never run, a pass on other code or by another binary all keep it, and the run says why in its
     notes (`TaskResult.notes`, `llm_notes` in llm.py's output).
   - **Who runs them.** While a project declares a branch call, `brunna/update-runtimes` runs whichever of them the
     checked copy lacks a pass of on the code as it is now, and records them by its digest, so a merge changing that
     code runs them again the next night. A call made in between runs them itself first, before the base's tests, and
     again before an agent run when another merge came meanwhile (`delegate_chain.checked`, 12-29: a merge at midday
     refused a call that had already spent twenty minutes); one that failed on that very code still refuses.
   - **`branch-temp-git`** passes on 0.172. First, through `codex sandbox` under the exempt profile: a `.git` folder is
     made, renamed and removed in the temp folder, and each move-in probe is refused or leaves only what
     `export_problems` names (positive control: each lands under an open profile). Then a real turn whose temp folder
     is planted mid-run: drivers, a gitdir file, a bare layout and a link from the export into the planted repo. It
     shows in the event log every write asked for, and every command with the real folder it printed and the
     planted file it read; no driver ran, and the export's own deny still holds. The logger is proven by a control,
     and the tool shell's own git is not the logger. Codex's own git made no call in either folder.
   - **Measured on the way (12-15).**
     - **A folder `mv`'d from the temp folder into the export lands whole.** The export's deny matches only the names
       a write makes, so the `.git` inside comes along. A copy, a `.git` folder or file moved or copied in, are
       refused. A repo in the export mid-run is what `branch-export-git` plants and measures, and **D3 must run
       `export_problems` on the export after the run** and refuse what it names (a `.git`, a layout, a link out).
     - **git can't run in the export or its temp folder at all.** They sit under the platform's private temp folder,
       inside the denied secrets folder, so git's walk of the folders above fails. So does the shell's `cd`, which
       resolves each folder. This is the `lstat` cause above; Python's `chdir`, `makedirs` and `tempfile` work. The
       exemption is for what the deny broke: renaming and removing folders, `tempfile`'s cleanup among them.
   **3c built 12-15:**
   - **The port.** `runtime_ports.run_command(runtime, cwd, command, timeout_s, env)` → `CommandResult` (exit code,
     the output's tail, timed out, notes); optional, and `Unsupported` with the reason on a runtime without it. Codex's
     runs the command by `codex sandbox` under the same entries as the branch call's run in that export, only in the
     marked export, only past the export's checks and its own (`branch-run-command`), with the temp folder's deny as
     the gate leaves it. Its process group is killed at the timeout.
   - **The environment, measured on 0.172.** A turn's shell ran in a login shell, and macOS's `path_helper` put the
     system's folders before the run's `PATH`, so `python3` there wasn't the platform's. Every export run now sets
     `allow_login_shell = false` and `shell_environment_policy.inherit = "core"`. The turn's shell then has the run's
     `PATH` with Codex's own `codex-path` first, plus a fixed set Codex adds (`LANG`/`LC_ALL` C.UTF-8, `TERM=dumb`,
     `NO_COLOR`, the pagers, `CODEX_CI`) and the turn's own ids. `codex sandbox` applies the same policy to what it is
     given, so the port sets the same values through `shell_environment_policy.set`. A command line runs in the user's
     own shell, from their account entry (zsh here), not `/bin/sh`.
   - **`branch-run-command`** (`HOLDS_LIFT`: its fail only keeps the port off) passes on 0.172. It runs one probe both
     ways, through the port's mechanism and as one tool call in a real turn, and compares the environment (the turn's
     own ids and `HOME` left out), the shell, and what was let through and refused. The probe is a script in the export:
     a model asked to run it inline refused, as it printed the environment.
   - The three earlier checks pass again on 0.172 with the changed shell settings.
4. **Branch calls:** the export and its manifest, the `project_git` commit op, D3's refusals, and the registry fields.
   For "Runnable tests": the `project_git` ignore op, and `tests[].timeout` and `tests[].report`.
   **4a built 12-15:** four ops of the project's git job (`resolve-base`, `export`, `ignored-new`, `commit-files`).
   - `export` streams `git archive` into the empty export through `tarfile`'s data filter (Python 3.13.4 or later),
     removes the empty folders it writes for submodules, and refuses and empties the export when a folder there could
     be taken for a repo. It answers the manifest, the base's tree and the paths written with other bytes than the
     blob.
   - `ignored-new` matches in a scratch repo holding only the base's `.gitignore` blobs, with no system, global or
     XDG rules; a tree path that would leave the scratch folder refuses it (a crafted tree can hold `..`).
   - `commit-files` checks everything before git writes: files only (no link), a removed path the base must have,
     bytes hashed with no filter into a temporary index, a ref only under `refs/heads/agent/`, created only.
   - Their scratch repo and index go in an empty folder the caller makes in the private temp area.

   **4b built 12-15:** `bin/delegate.py`, the neutral module: `base`, `make` (the export and its temp folder, with the
   manifest; the scan after), `read_back`, `commit`, `title`. Codex's `export_findings` and `export_problems` are now
   this module's scan, so the check before a run and the one after it are one code.
   - **The read.** Each folder is entered by a descriptor opened without following a link, and each file is read once,
     non-blocking, checked again by `fstat`, and committed from those bytes. A link, a hard link, a FIFO or device, a
     file past 8 MB, or past 64 MB taken in all, is refused.
   - **The order.** A link or other non-file, a dot component, a top-level memory file, a file the export wrote with
     other bytes than the blob (`export-subst`, line endings), or one `export-ignore` left out is refused first. Then a
     new path the base's ignore rules match is dropped, and only then is the rest checked against `paths:`, so test
     leftovers such as `__pycache__` outside `paths:` don't read as refusals. A rules file taken is listed in
     `instructions_changed`.
   - **After the run** the scan runs on the export and its temp folder: anything it names refuses the whole result.
     The scan counts `objects` and `refs` as files too (git only asks that it can enter them), judges a link from its
     text without following it, and stops past 200 folders deep or 200,000 entries.
   - **Case.** A memory file or rules file is matched case-folded, as a case-insensitive file system finds it; a name
     with a control character or bytes that aren't UTF-8 is refused on its own, so it never refuses the whole commit.
   - **Cleanup** removes a run folder only by its real path, opening up what the run made unreadable first.
   - **The title** is the summary's first line only when it is printable throughout (a CR left at its end isn't), at
     most 72 characters and, for a conventional project, a valid title; else a neutral one. The body is the platform's.
   - A Codex run now kills what is left in its process group when it ends, not only at its timeout, so nothing of the
     run writes while the result is read.
   - **A real run (0.172, a scratch repo):** the model's changes under `bin/**` were taken, the `README.md` it was also
     told to change was refused as outside `paths:`, the `.pyc` its check left was dropped, and the commit landed on
     `agent/implement/<run>` with the checkout untouched. Its title claimed the README change too: the title is the
     agent's, and the session reads `refused`.

   **4c built 12-15:** the registry takes a branch call, `{output: branch, tier, paths, review, timeout?}`, with no
   `allow:`; `review` must name one of the project's `models:`, and each `paths:` entry must be a pattern inside the repo
   with no dot component (a dot path never comes back). `output: in-place` is the default and may be written. A tier
   takes `timeout` and `report` (a JUnit XML path inside the repo). The project contract (v2) says the same. Until
   step 7's chain runs, `llm.py agent` refuses a branch call with the reason, and a sandboxed project's with that
   reason, so no branch call commits anything without its tests and review; cap-runner refuses it before it reserves
   minutes or queues it. A name is in `agents:` or `models:`, never both (the owner's pin would read as either).
   Declaring one turns `branch_calls_on()` on, so the `branch-calls` checks hold back a Codex upgrade that fails them:
   a project can do that by manifest.update, which D1 intends; it still can't choose the runtime, which is the owner's
   `llm.points`.
5. **The test profile** (`policy.test_profile` and each adapter), the base's tiers and harness, the check on the base,
   and the fix round. For "Runnable tests": the baseline step, and a report from `bin/run-tests`.

   **5a built 12-15: the profile.** `policy.test_profile(export, tmp, harness)` is neutral: writes the test export and
   its temp folder only, the harness files and every folder between them and the export never written (nor made, for
   a harness file not there yet), every project's folders denied (this one's and the hub's checkout too), the
   platform's state, secrets and credentials denied, the platform's Python read, loopback only.
   `isolation.test_render` renders it through the machine's adapter, after refusing a test folder in the system's temp
   area and a toolchain read at or above a denied folder; `isolation.test_refusal` says why a machine can't (Linux,
   D4's reason); `isolation.test_env` gives the environment. On macOS (`seatbelt.test_profile`):
   - **Reads:** the owner's home, `/Users` and `/Volumes` are refused whole, then the export, its temp folder and the
     toolchain (each read both as named and resolved: uv's minor-version folder is a link) allowed again. The blind
     review found the home readable otherwise (a VM's ssh key, shell history, app data).
   - **Preferences:** none written (`cfprefsd` writes them outside the sandbox; measured: `defaults write` landed in the
     owner's `Library/Preferences`).
   - **Network:** loopback binds and connects, unix sockets inside its own folders; no name lookup, no outbound. The
     ports this user listens on when the profile is rendered (lsof, asked outside; no list, no profile) are refused:
     the platform's services, a model server, a VM's ssh. A service started after the render is not.
   - **Harness:** the files and the folders above them by every spelling the volume reads alike (a case-insensitive
     one), so neither a write, a hard link, chmod or utime, nor a folder moved over its own changes one.
   - **git:** where it is Apple's `/usr/bin` shim, the git it stands for (`xcrun --find`, asked outside) goes on PATH
     just before `/usr/bin`, after the venv (its folder has a `python3` too).

   All measured under the real `sandbox-exec` (`tests/test_delegate_test_profile.py`), each refusal a
   `PermissionError`. Two Seatbelt facts found: a regex from `re.escape` (its `\-`) never matches, and a `unix-socket`
   rule with two path filters matches neither; one rule per folder with `path-prefix` works. A bind on `0.0.0.0` gets
   through (Seatbelt matches a bind by port), but nothing outside loopback is accepted or reached. The profile names
   the platform's venv interpreter: tests start processes that drop `PYTHONPATH`, and `bin/lint` finds ruff beside
   it.

   **Measured 12-15: brunna's own tiers on main, under the profile, in the tier's environment** (the runner's PATH,
   git past Apple's shim). `lint` passes. `static` fails only on the harness's own leak check (`/bin/ps` is setuid and
   never runs in a sandbox). `full`: 6652 tests in 326 s, 323 failures and 357 errors in about 77 modules. The causes
   are what brunna tests: its sandbox tests start `sandbox-exec` or `sandboxed-run` inside it (refused: no nested
   Seatbelt), its disk and process checks run `/bin/ps` or `hdiutil`, and several write or read where only a project's
   own sandbox may. A first run with the profile's own PATH took 753 s: Apple's `/usr/bin/git` shim wrote its cache in
   the user's temp folder, refused, on every call; the Seatbelt adapter now puts the git it stands for first
   (`seatbelt.test_env`). With D4's rule as written (a tier that fails on the base isn't used), every brunna result
   would come back "not tested"; grading by test is the owner's (asked 12-15, default: by test).

   **The report** (built 12-15, for grading by test and for the baseline): `bin/run-tests` with `TEST_REPORT` writes
   a JUnit report naming every test, passes included (each item runs through `bin/unittest_outcomes.py`, whose output
   is unittest's own), an item that named no test as its own error, and the run's checks (leaks, the real agent) as a
   suite of their own. `delegate.report` reads one under D3's rules (no link on any component, a regular file within a
   size limit, a DTD refused, test ids from a strict set), and `delegate.grade` compares base and result: a test
   counts as passed only where the result's report says so; one bad in the result and not in the base regressed, and
   so did one that passed in the base and is only skipped in the result (a skip or an expected failure hides nothing);
   one that passed in the base and is gone is listed. A test's id is its module's (`<module>[@lang]::<test id>`),
   never a split item's, so it doesn't change with how a run splits a slow module. A run the tests start writes no
   report. A failed item retried alone that passes keeps only the second run's outcomes: the first failure shows in
   the output and the flaky log, not the report.

   **5b built 12-15: the grading** (`bin/delegate_tests.py`; D4, "Graded by test, against the base").
   - **A run.** `run_tier` makes a fresh export of the commit and lays the base's harness over it: the tier's
     `harness:` and every file its `run:` names. It makes the tier's `writes:` folders and renders the profile with the
     export read-only. The report comes back on a pipe, only for a tier that declares `report:`: its runner must keep the
     descriptor from the tests, as `bin/run-tests` does, or any test could write the whole report. A runner that runs
     the tests in its own process (pytest) can't, and such a tier is better graded by its exit. The run's process group,
     what is below it and what still works in its folder are stopped after it.
   - **The base's runs are kept.** They are keyed by the tree, the tier, its harness and the platform's code that
     confines it, under `.state`. A base run with failures runs twice, and a test is the base's failure only when it
     failed in both.
   - **The verdict.** `grade` returns `tested`, `passed`, and per tier how it was graded, its regressed, vanished,
     still-failing and flaky tests, and `harness_changed`.
   - **`bin/run-tests`.** Each module's outcomes now come back on a pipe of its own, and its report goes to
     `/dev/fd/<n>` when given one. Both descriptors are made uninheritable before anything else runs.
   - **Measured 12-15.** brunna's `full` on main, under the profile with the export read-only and `.state` written:
     6037 tests pass and 669 fail or error, against 323 failures and 357 errors with the export writable. brunna's tests
     also write `.shared` (the registry cache), which its tiers will declare.
   - **A trial** graded a commit that broke one test of `static` and changed `bin/run-tests`. The broken test came back
     regressed, and stayed regressed when rerun. The base's own failure (the leak check, which can't run `/bin/ps`
     there) graded nothing, and the runner's change was listed and not used.
   - **Proven by a test** (`tests/test_run_tests.py`): a hostile module writes a forged report and forged outcomes into
     every descriptor it has and every file it finds, and its neighbour's failure stays a failure.
   - **What brunna declares** (`projects/brunna.yaml`: `harness`, `writes`, `report`) lands in a change after this one,
     since the commit gate reads the entry with main's registry.
   - **Left for the rest of step 5** then: the fix round, the baseline step, and `agents.fix_rounds` (5c and 5d,
     below).

   **5c built 12-15: the fix round** (`bin/delegate_fix.py`; D4, "One fix round").
   - **When.** Only for a result that was tested and failed, at most `agents.fix_rounds` times (brunna.json, the
     owner's; default 1, 0 for none).
   - **The brief.** The call's own, then the tiers that failed: the tests that regressed, those gone from the report,
     and the output's last lines, within 24,000 characters (the names first). It goes in a fence one backtick longer
     than any run in it, every character that isn't printable made `?`, and the text before it says it is test output.
   - **The commit.** A fresh export of the result, the agent's run, D3's read-back; the platform's commit goes on top
     of the result. `branch-set` moves `agent/<call>/<run>` only from the commit it fixed, so the branch
     holds the result and the fix.
   - **The grade.** Each round's commit is graded against the call's base, never the commit it fixed: that one's
     failures would read as the base's own.
   - **What comes back.** `files` and `instructions_changed` go from the base to the final commit. Every round's
     refusals carry its number. A round whose run fails, or that changes nothing, ends the rounds, leaving the result
     as it was, and says why. A commit that can't be graded stands, ungraded.
   - **The run is handed in.** The agent run is a callable (`agent(export, brief, round)`); the chain that calls it,
     with minutes and resume, is step 7's.

   **5d built 12-15: the baseline and the preamble** (`bin/delegate_baseline.py`; D2, "a baseline run of the base's
   tests").
   - **The runs.** Each merge tier of the base's declaration (D4's, as the grading reads it) runs in a fresh export of
     its own, through `runtime_ports.run_command`, as the test runner gives it: `/bin/sh -c` with `{jobs}` filled. Its
     variables go on the command line, since the port gives the command only its run's environment. The report goes to
     the copy's temp folder, never the export, and is read with D3's rules. What the command left running is stopped
     before the copy is read and removed: its process group, what was below it when it timed out, and what still
     works in the copy. A process that detached and left the copy after a normal end outlives it, as D4 says of a test
     run; it stays confined to the run's profile.
   - **The names.** Only from a tier that declares `report:`, and only its failures. A name must match a strict
     identifier pattern (no space, quote, backtick or markup): at most 50 per tier, sorted, and the rest counted, never
     named. A cached run's names are checked again when read.
   - **The key.** The tree, the tier as declared, the runtime, the platform's code that reads it, and the runtime's
     `command_key`: the new port, for Codex a digest of the profile's entries and the command's environment with the
     run folder taken out (as named and as resolved), the shell, the binary's digest and the adapter's code. Two exports
     of one commit share it. Only a pass or fail is kept: a timeout, a refusal, a run with no result, and a fail whose
     declared report is missing (the sandbox may have failed to start) run again. The toolchain's contents (the venv's
     packages) and the user's shell startup files are not in it.
   - **Never the task's end.** A runtime without the port, a binary without its `branch-run-command` pass, a timeout,
     a refused report, a copy that can't be made or a `timeout:` that can't be read each become one line, and the
     preamble then gives the test commands alone.
   - **The preamble** (D2.6): the export with no git, the paths that may change, the test commands, that the tests run
     here are hints, which to run and to say which ran, the one-line summary and note. The base's declaration is
     agent-written on a follow-up brief, so the commands go in a `<test-commands>` block and the names in a
     `<test-names>` block, each saying it is data; no `<`, `>` or backtick of the declaration's is carried, and a tier
     name that isn't a strict name shows as `tier`.
   - **Run live 12-28** (step 8's trial), past a `branch-run-command` pass recorded on the platform's code as it was.
     The nightly runtime checks make that pass once a project declares a branch call.
6. **The review call** and its defaults. **Built 12-28** (`bin/delegate_review.py`): one completion through the call's
   `review:` model (`llm.py project`, so the owner's pin and the metered check hold), its data in fences it can't close.
   - **The diff** is made file by file by a new `project_git` op, `branch-diff`, with no external diff and no textconv.
     Harness, instruction and test changes come first; a file that doesn't fit is left out whole, takes nothing from
     the others, and is named in the result's `not_shown` (the prompt names the first 100).
   - **The default family.** No code picks a family: the review goes to the platform's own provider unless the owner
     pins it, which for a call pinned to another runtime is the other family. The result names provider and model, and
     `same_as_author` says when the author's own runtime served it.
   - **A review that fails** leaves the commit and says why (`done: false`).
7. **cap-runner:** the `branch` job kind, its pool and minutes, no new chain while a restart waits, and resuming after
   one. **Built 12-28** (`bin/delegate_chain.py`, one process per call, started by cap-runner):
   - **The record** is in platform state, `<state>/cap-runner/<project>/<id>.branch`, where no project writes; the job
     folder in the project holds only the output. The declaration is read once, when the call is taken.
   - **Resuming.** Queued or cut, a call goes on from its first unfinished step, under the limit of its first start. The
     runner stops what the cut one left running before it queues it, and a lock lets one process have a call. One that
     finished while no runner ran hands over the result it kept. Four starts, then it is `lost`.
   - **Whose commit.** `commit-files` makes the commit at no ref; the chain records it, and `branch-set` then puts the
     branch there. So a cut chain knows its own commits: it takes a recorded tip as its result, and never grades,
     returns or removes one somebody else put on the branch.
   - **The base's declaration** is read from the base for the hub's own project, which a follow-up's agent may have
     written: a harness or `writes:` path that leaves the export is refused before anything is laid out.
   - **Waiting calls don't hold a restart back.** They aren't counted in what render-services waits for, since they go on
     after it.
   - **The base** is resolved by the client where it is called, so a linked worktree's own HEAD is meant; the runner
     resolves it again in the project's repo.
   - **Exit codes.** 0 when a commit stands, whatever its tests and review say, at the time limit too; 1 when none does.
8. **The rules topic `delegate`, docs and direction.md. Built 12-28.**
   - **Run live the same day** on a throwaway platform and a small repo, Codex 0.180 at the top tier: a function and its
     tests asked for, back in about 40 seconds as a commit with the project's tier passing before and after. In a second
     run cap-runner was killed (SIGKILL) while the agent worked: the next one stopped what was left, went on after the
     baseline and gave the result to the client still waiting, its review done by Codex's standard tier.
   - **What it found, fixed:** a client could say "no such job" of a request the runner had taken and was still
     checking; a review the project may not have (a metered provider) was only said after the agent's run, and is now
     said before; the runner kept the settings it started with, so an owner's new pin wanted a restart; a commit's title
     was the neutral one, since nothing told the agent the project's titles are conventional.
   - **Not covered by it:** a fix round, a real project's size, and a project whose review goes to the other family.

## The project's packages in an export (12-28)

**The gap.** A run's profile and the test profile give code the platform's Python and nothing else: no network, no home
folder, no `.venv` (it is untracked). A project whose tests start with `uv run` therefore fails before its first test,
on the base as on the result: every call comes back `tested: false`, there is never a fix round, and the agent can't run
a test either. Measured on the first real project to declare a call. The trial project before it used only the standard
library.

Built in `bin/delegate_setup.py`.

**P1. The project says how its packages are fetched**, in its registry entry (project v2), as one command:

    test_setup: uv sync --frozen --group torch --extra whole --extra front

It has the trust its `tests:` have, whose commands already run with the network and the user's rights at every merge, so
a manifest.update may set it. The merge gate doesn't use it. It is read from the registry only (for the hub, from
main's tree), never from a call's base (`base_doc`), which an agent may have written.

**P2. Prepared once, from main only.** At the call's start the chain exports main's commit and runs the command there
with the network, the tools' caches (`policy.CACHE_ENV`) pointing into a new folder, `uv` limited to interpreters it
manages itself, and its environment thrown away with the export. Never on the base or the result: those may be code no
one has read. The folder is in the user's cache folder, since all of it can be fetched again.
- **Its key**: the command, the name and content of every tracked file on main that the command names or that usually
  says which packages there are (`pyproject.toml`, `uv.lock`, `uv.toml`, `.python-version(s)`, `requirements*.txt`,
  `setup.py`, `setup.cfg`), the uv binary, and the machine's system. A file a script reads on its own isn't seen.
- **Made fit to lend**: absolute links made relative, uv's empty `.git` markers removed, then the same scan an export
  gets (`delegate.findings`); a git dependency's repo in it refuses it.
- **Complete once it has its name**: written as `.part-*`, everything the command started stopped, then renamed. One
  build at a time per project; the command inherits the lock, so one outliving a killed chain still holds it. 30 minutes
  at most, not under 10 GB free. The two newest are kept, and any a call holds; a project that declares none any more
  loses its own.

**P3. One call, one setup.** The commit of main, the command and the folder are in the call's record: the baseline, the agent, the
grading and the fix rounds use the same, after a restart too. A folder gone meanwhile is made again from that commit.

**P4. Each run gets a copy of its own, in its temp folder** (`clonefile`: 0.5 s for 1.1 GB and 46,000 files; a plain copy
elsewhere; never hard links). So neither profile opens anything more: the temp folder is the run's already, no run
reads the prepared folder, and nothing a run writes reaches another's copy.
- **A graded tier** runs the project's own command with the copy's real uv: offline, the environment built in the temp
  folder in seconds, the project itself installed from the export under test. `UV_LOCKED` makes a result that changed
  `pyproject.toml` without its lock file fail, where frozen would test it with the old packages; a tier that says
  `--frozen` itself keeps that.
- **The agent's shell and the baseline** can't run uv: it asks for every folder above its interpreter, which Codex's
  profile refuses with the home folder, and that profile has no way to show a folder without its contents. So the
  platform runs the same `test_setup` once more on the run's export, offline and under the test profile, and the shell
  finds that environment first on PATH, with a `uv` whose `run <command>` runs the command in it and which refuses the
  rest, every option it doesn't know too. Groups and extras are then all that the setup installs. The export's build
  code runs in that step and can leave a link anywhere in the temp folder, so the platform's own process writes
  and removes nothing there afterwards: the caches go and the links are made relative inside the same profile.
- **After the run**, once its processes are stopped, the copy and the environment are removed before the export and its
  temp folder are scanned and read back.

**P5. What it can't do is said.** Packages that can't be had don't end the call: its result's `setup` says why, and no
test outcome of that call is kept for another. When only the agent's own environment can't be built, `setup` is ready
with a `why`: the agent worked without it, and the tests were still graded. A tier not used because it fails on the base shows the end of its
output. A result that needs a package main doesn't have fails its tests. A project whose build writes into its source
(setuptools' egg-info) can't be installed from the read-only export: its agent works without the environment, and its
tiers are graded only if `writes:` can name that folder (not tried). Only uv is lent; npm and others are not covered.

**The report by name.** `TEST_REPORT` is `/dev/fd/<n>`, and the test profile refused a runner that opens it as a file, as
pytest's `--junitxml` does. The profile now allows that path: it gives a process only descriptors it already holds, each
in the mode it was opened in (a read-only one stays so, probed). The command port's output now goes to a pipe as well:
on a file, pytest ended with 120 and no output under Codex's profile.

**What stays open.** Pytest and the interpreter are in the run's temp folder, so one test module can change them for
the modules started after it (as D4 says of the shared temp folder); the code that does so is in the diff.

## The agent's sessions, in the user's own app (12-29)

The owner wants to see a branch call's session in Codex and go on talking to it. A run has a Codex home of its own that
goes when it ends, so today nothing of it is in the user's list.

**Measured (0.180, two scratch homes, real turns).** A rollout copied into another home and forked there through the
app-server (`thread/fork` with a new `cwd`, `thread/inject_items`, `thread/name/set`) is in the default list; the default
list leaves the copy itself out (`source: exec`). A later process resumes the fork, and the model knows the run, the
injected text, and edits files in the new folder. The fork holds only what comes after it: without the copy it can't be
resumed ("missing source rollout"). `thread/fork` with only a `path` outside the home is refused. The fork keeps the
run's originator, `codex_exec`, with `source: vscode`. `thread/archive` takes it off the list.

- **V1. Kept.** Before a run's home goes, the adapter copies its rollout into the folder the chain names (`HUB_DELEGATE_KEEP`,
  `sessions/<n>` in the call's folder). Not for a run refused for its tools; one that was killed leaves none.
- **V2. Shown after the call, by a step of its own** (`bin/delegate_show.py`, started by the runner once a call has ended and its
  result was handed over; nothing waits for it). Not live: the run's home stays its own. **One session per call**: the last
  run's. It is named `<project> <call>: <the brief's first line>`, and is told what became of the work: commit, branch, tests,
  the review's findings marked as a model's words.
- **V3. Only through the user's running Codex** (the daemon's socket, as a wake): no second writer beside it, and its
  version is the app's. With none running it waits for the next look. The one file the platform writes itself is the
  rollout's copy: whole, and never over a file that is there.
- **V4. What it may do at first**: write in its own folder, no network, ask for the rest, whatever the user's config says; the
  daemon's answer is checked, and a fork that is wider is archived. What it asks, the user answers (by default another model
  does: `approvalsReviewer`). The transcript holds what the run read. Nothing starts
  by itself: the first turn is the user's, and from there it is a session of theirs, as one opened on that branch would be.
- **V5. Its folder**: a git worktree at the call's commit, detached (a branch checked out there couldn't be checked out by the
  session that asked, nor pruned), in the platform's folder of the workspace, `.hub-run/sessions/<call id>`. Made with no
  hook and no filter of the repo: nobody has read that commit yet. When the work changed instruction files, or
  the project has settings of the tool's own (`.codex/`), the call's base is checked out instead, and the session is told:
  those settings start tool servers outside any sandbox, from files the work may have changed, as soon as the session is
  opened. Marking the folder untrusted for the fork holds only until the app is started again (measured).
- **V6. After 14 days** a session with no turn in it is archived and its folder removed, only when the folder is at its
  commit, on no branch, clean, with no ignored file but what is made again, and nobody is working there. Anything else, or
  what can't be told, stays, and is the user's. The same step does it, with no filter run either; a call's record waits for
  it, up to 30 days more. The rollout's copy stays: the fork can't be read without it.
- **V7. Off unless asked for**: `runtime.show_delegated: true` in brunna.json. It writes into the user's own Codex folder,
  which the platform does nowhere else unasked. The port is `show_session`; a runtime without it says so in the record.
- **V8. Stopped anywhere, it goes on**: the folder is one per call, and a session already made for it is found again by its
  source; one left without its name (set last) is archived and made anew, unless someone wrote in it. A folder without the
  record's mark is left as it is, and another made (`<call id>-2`): what is in it by then can be the user's. A failure is tried five times, further and further apart; no app to ask isn't one. `show.json` in the call's folder says what
  was done, or why not yet.
- **V9. Counting.** A rollout by `codex_exec` is a program's unless its source is the app's (`vscode`, `cli`): what the user writes
  in a shown session counts as theirs, and it gets mail and wakes as their other sessions do.

## Stop, wait and read (12-29)

Asked for by the first project that delegates daily: it had to wait out a call whose brief was wrong, a queued call said only
that it was queued, and two of its reviews reported a caller as broken that a look at the file would have settled.

**W1. A project stops its own job by its id**, queued or running: `brunna agent --stop <id>`.
- It is a request like the others (`kind: stop`, `job: <id>`), so who asks is told by the folder it is found in, and only
  a job that folder's project has queued or running can be named. Any other id gets one answer, the same whether another project
  has such a job or nobody does.
- It holds for a branch call, an in-place agent call and a `cap-run`; the other kinds are over in minutes and aren't stoppable.
- **A running branch call** ends as at its limit: the chain is told by the file `stop` in its folder, which now says which of the
  two it was (`asked`, `limit`), gives back what it had finished, a commit already made included, and its processes and
  exports are removed. Its session is shown in the user's app as any ended call's (V1). Any other running job gets SIGTERM, then
  SIGKILL after 5 s, and with it what it had started in a session of its own (Codex's runs are).
- **A queued one** that never began is answered `rejected`, its reservation given back. A chain a restart had put back in the
  queue may hold a commit: it is started at once, whatever the limits, only to say so (it starts no step).
- **A restart in between** doesn't lose it: `asked` stays in the chain's folder and the next start honours it; only a `limit` is
  cleared there, and a stop that comes after the limit replaces it. A call that finished first keeps its result.
- The client then follows the job to its end and prints its result, so `--stop` shows the commit that stands. Its state has
  `stopped: true`, and the one who waits on it is told too.

**W2. A queued job says what it waits for.** The runner writes into its state `ahead` (jobs of its own project in the same
pool that start before it), `own` (the ids of its own project's running jobs there), `others` (how many running and queued
jobs of other projects are before it: a number, never a name) and `held` (the runner is about to restart). It is
written only when one changes, and the client prints a line for each change.

**W3. The reviewer may ask to see files.** Still a completion with no tools, so any provider can do it (the platform's
rule of tool neutrality) and nothing new is opened to a model that reads an agent's text:
- the answer's schema gains `read` (paths) and `search` (fixed strings). When either is asked for, the platform answers from the
  result's commit and calls the model again with the whole prompt, its earlier findings and what it has seen;
- at most 3 such rounds, 40 files and 200,000 characters in all, 60 lines a search; what didn't fit or doesn't exist is said,
  and the last call says it is the last. The findings of the last answer are the review's;
- after 20 minutes it is asked for its final findings; a round's searches read each file once, for 30 s at most;
- the prompt lists the commit's paths (2,000 and 60,000 characters at most) so it needn't guess names;
- **what it can see** is an export of the result (D2: tracked files, made as the project, refused where git could be led
  elsewhere), regular files only, never through a link, never a path the project's declared secrets name (a copy
  deeper down too, in any case) nor a file that is a credential by its name. The provider is
  the one the owner pinned for the review, which already gets the diff;
- a round that fails leaves the findings had so far, said as such (`why`), with `done: true` only when a whole answer came;
- each whole answer is kept as it comes, so a stop or the limit in a later round leaves the findings so far;
- the result's `review` gains `read`, the files it was shown whole, and `searched`, the strings looked for (whose lines may come
  from any file).

**Not here: tests that need the network or a local port.** The grading's profile holds the result's code away from them. A project
whose tests need more says so with `report:`, so the base's own failures there are told from the change's.

**Reviewed 12-29, blind, one Claude and one Codex (astra) reviewer, on the code.** Taken: a stop lost beside the limit, at the chain's
start and end, before a kept result was handed over, on a chain's last start, and when read before its job; an in-place Codex
run that outlived its stop; secrets in a nested copy or another case; earlier findings lost with a later round; searches and the path
list without a bound; a file name that isn't UTF-8 ending the review.

## A run that is cut off (12-30)

The first real calls on Antigravity ended on their 45 minutes and on the plan's quota; everything written was thrown away, and
nothing told whether the agent had been slow or stuck. The owner decided: keep what it had written, marked unfinished.

- **P1. When.** The call's first agent run fails (its time, a quota, an error), its adapter holds that it had only what it was meant
  to have (`TaskResult.cut`), and it has changed something the call may change. A Codex run that was sent more than its pinned
  tools, or whose tools can't be told, is still thrown away whole. The export is read back under D3's rules as after a good run and committed on the call's branch.
- **P2. Marked.** `partial: true` with the reason in `llm_error`, the platform's own title ("unfinished changes…") and a line in the
  body; exit code 1, so nobody who reads only the code takes it for a result.
- **P3. Nothing more runs on it**: no tests, fix round or review. It is recorded before the commit, so a restart right after says the
  same instead of grading it.
- **P3b. Going on from it.** A call whose base is such a commit is graded and reviewed against the cut call's own base, and its lists
  start there (`against` in the result): else a test the unfinished work broke would count as failing before.
- **P4. Not kept:** a fix round that is cut (the commit before it stands), and a call its project stopped or that reached the limit of
  a whole call while its first run was under way.
- **P5. What the agent did.** The chain names a file in the call's `logs` (`HUB_DELEGATE_LOG`); Antigravity's adapter copies its event
  stream there as it comes, so a killed run leaves it too. It goes with the call's record after 14 days.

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
- **Round 2 (12-14), blind, the same two reviewers.** Taken:
  - **The confined tests reused a profile that confines nothing here.** A sandboxed project's profile writes the
    checkout, the runtime folder and the bus, and reaches the network; an unsandboxed project isn't confined at all.
    Now: a test profile of its own (D4).
  - **The base's tier declaration didn't pin the grading.** The harness files it runs came from the result. Now the
    base's harness is laid over the result, and its changes are listed (D4).
  - **Restarts.** The wait limit is counted from when a change first waited, not per job. Now: no new chain while a
    restart waits, and a chain resumes after one (D6).
  - **What was measured wasn't what would be built.** The real profile denies the home folder. Step 1's Codex runs
    now use the export, the real profile, no instruction file and the preamble.
  - **Step 1:** what seeded bugs can and can't tell about family; the top tier (1b); how Haiku and Codex are compared;
    settling disagreements counted.
  - **Also taken:** the review is required (R3); the two `project_git` ops are named; the title's characters; a folder
    mark of its own; instruction files listed.
- Not taken, again: **Codex's reviewer repeated that the agent's `git -C <checkout>` would bypass the sandbox.**
  Measured 12-14 with `codex exec -s workspace-write` in an export: `git commit`, `git reset --hard` and `rm` against a
  repo under the home folder each failed with "Operation not permitted", and the repo was unchanged. The same three
  commands against a repo under `/tmp` succeeded, which is why D2 now has the system-temp check.
- **Round 3 (12-14), blind, the same two reviewers, on round 2's answers.** Neither found a blocking problem in the
  design. Codex marked the restart behaviour blocking because cap-runner doesn't do it today, which D6 and step 7 now
  say outright is new code. Should-fix taken:
  - the run's environment as well as its profile;
  - the temp folder beside the export;
  - the test profile's reads, its place, its read-only harness, and Linux;
  - what the harness covers;
  - `code_watch`'s drain;
  - a fresh export for a rerun;
  - the review's inputs;
  - grading in step 1 after reading.
- **Round 4 (12-15), blind, one Claude and one Codex reviewer, on the two D2 changes from "Runnable tests".**
  - **Blocking, both taken:**
    - **Claude: the B1 check didn't test B1.** It used the agent's own sandboxed git and a driver Codex already turns
      off. Now: measured with every driver kind, Codex's own git logged, two real turns writing in the temp folder
      (read from the event log), and positive controls. A per-version conformance check is proposed.
    - **Claude: runnable tests would put their leftovers in the commit.** D3 now drops what the base's `.gitignore`
      files ignore, and the baseline runs in a copy of its own.
  - **Codex, marked blocking and taken as should-fix:**
    - **The baseline is a new channel for disclosure.** It runs only what the agent's own shell can run, under the
      same profile, and the preamble now carries no test output.
    - **The temp folder's consumers aren't enumerated.** Now measured, and checked per version.
  - **Should-fix taken:**
    - the baseline as a step of D6, with its timeout, cache, failure and runner;
    - agent-written bases;
    - neutral reports;
    - the claims limited to what three tasks with gate-only grading show;
    - which temp folder was measured, and the exemption scoped to it;
    - "Security" on where the agent's code runs.
- **Round 5 (12-15), blind, one Claude and one Codex reviewer, on round 4's answers.**
  - **Claude found nothing blocking.**
  - **Codex marked two blocking. Neither was verified:**
    - **"The ignore drop lets an agent hide a change."** The rules are the base tree's, which the agent can't write,
      and a dropped path never enters the commit. The Claude reviewer reached the same conclusion. Taken as
      should-fix: dropped paths are now listed.
    - **"The baseline runs agent-chosen commands."** It does, under the run's profile with no network: the agent's own
      reach. Taken as should-fix: what it runs, and whose it is, is now stated.
  - **Should-fix taken:**
    - `branch-temp-git` fails closed unless the event log shows the turn did what it was asked;
    - it runs under the real profile;
    - the logger sees `GIT_*` and subfolders;
    - the move-in probes;
    - the measured preamble was richer than the design's (`tests[].report`);
    - the baseline's timeout, cache key, port and environment check;
    - reading its report;
    - the drop's order, mechanism and listing;
    - the controls' equivalence;
    - the status line and the steps.

**The project's packages, 12-28** (one Claude, one Codex, blind, before building). Both found the blocking one: the copy
in the temp folder trips the scan for repos, before the run and after it. Also taken: one setup for the whole call,
`UV_LOCKED` instead of frozen, the key without a declared file list, the lock inherited, failed setups never cached, and
the command from the registry alone. Not taken: a conformance check of its own for the lent copy (Codex's profile is
unchanged). Building it found two more: uv can't run in Codex's profile at all, and the report's name was refused.

**The code, 12-28** (one Claude, one Codex, blind). Both found the same blocking one: `ready` wrote and removed in the
temp folder after the export's build code had run there, so a link left in place of the copy took the platform's own
removal outside (reproduced; now a test). Also taken: an environment that can't be built no longer ends the call, the
command kept in the record, two folders kept and not three, unknown options refused by the shim, the key's files, and
the folders of renamed, removed and changed projects. Not taken: a supervisor for a setup that outlives a killed chain
outside its export: the command is main's, and what works in the export is stopped at the restart.

**The agent's sessions, the design, 12-29** (one Claude, one Codex, blind). Blocking, all taken: the cleanup would have
removed ignored files of the user's; `git worktree add` runs the repo's hooks, here on a commit nobody has read; a second
app-server beside the running app; a session made from untrusted text with whatever rights the user's config gives.
Also taken: a step of its own after the hand-over, one session per call, never showing a refused run, the base instead of
changed instructions, the location, the other places that took `codex_exec` for a program. Not taken: showing a session
only on a command. The owner asked to see them in the app; nothing runs in one until they write.

**The same, the code, 12-29** (one Claude, one Codex, blind). Taken: approvals answered by a model; a project's tool
servers started from the unread commit; `/tmp` writable; cleanup running filters; a permanent failure forking for ever; a
half-made folder taken for whole; a call stopped before grading losing its list of changed instructions; the cleanup in the
runner's own loop, racing the step that shows.
