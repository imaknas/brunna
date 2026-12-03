# Merge throughput: flaky retries, rule checks at commit, and a gate that works beside the session

> Design r5 (12-01). **Step 1 built (12-01)**; step 2 not built. Asked by the owner (12-01): sessions keep waiting on `merge-branch`, and agent
> development merges more every week. This settles `test-waiting.md` B8 (asynchronous merge) on the numbers.
>
> **How it got here.** r1–r2 integrated merges on a second ref (`next`), ran the whole suite after the merge and dropped
> a culprit by bisecting (Anthropic's and Google's shape), with test selection before the lock. r3 replaced that with a
> merge queue and a worker service. Four rounds of blind review (section 6) and three measurements brought it down to
> this:
> - test selection, replayed over ~200 commits, picks the whole suite for 58–73% of them: little to save here;
> - **the lock's queue is not where the time goes** (section 1): each session waits on its own full run;
> - every design that moves the merge away from the session (an integration ref, a worker) needs a ledger, a resume
>   after a stop mid-merge, a way to switch itself off, and someone to own a failure after the session ended. A gate the
>   session runs in the background needs none of them: the lock is the queue, the command's exit is the result, and the
>   session that owns the change is still there to read it.

## 1. Where the time goes

brunna, by local date, from the runner's run log (`test-runs.jsonl` beside the store, `caller` = merge-branch) and the
bus (`merge.done`, `merge.failed` of project brunna). Reproduced by a reviewer.

| | 11-18 to 11-24 | 11-25 to 12-01 |
|---|---|---|
| `merge-branch` runs (done + failed) | 23 | 155 |
| `full` runs at merge | 20 | 119 |
| …failed | 4 | 32 |
| …recorded pass reused | 1 | 1 |
| …minutes | 67 | 664 |
| …median / p90 | 195 s / 271 s | 321 s / 416 s |

**The lock.** `merge-branch` holds it from the rebase to the push: the runner's interval plus `land` and the push,
9 s median after the run (p90 12 s, from the run's end to `merge.done`). In 11-25 to 12-01, 157 merges held it about
728 minutes; **14** started their run within 15 s of the previous merge's end, 21 within 30 s, 33 within 60 s, chains
of up to five. A merge that started right after another had waited for it, for up to one run per merge ahead: tens of
minutes to about two hours that week. `merge-branch` doesn't record its wait (its timer starts after the lock); step 2
records it.

**The session's own run** is the larger cost: every merge waits for its full run, 664 minutes that week, plus the
failed ones it then repeats, and while a session waits, so does the owner talking to it (B7's report).

**A repo whose merges do queue (12-03).** The finding above holds for brunna's suite, about 5 minutes a run. Another
project's suite went from under a minute to 8–25 minutes in a week (two tiers, each one serial pytest process with no
`{jobs}`; each tier's median jumped in one step, on 11-27 and 12-01). On 12-03 its 37 merges held the lock about 580
minutes, at least 10 started within seconds of the previous one's end, and from 21:56 the merges ran back to back. Its
sessions waited on the queue all day, not on their own run. Three things follow:
- the first lever is the project's own suite (what made it jump, then `{jobs}`), which only the project can change;
  brunna asked it to (letter m12032329-70ee);
- this is the evidence section 5 waits for before designing batching inside the gate, though the lock wait itself is
  still not recorded (4.1 records it); recording that wait is the piece of step 2 worth building first;
- step 2's background gate would stop the sessions blocking, but leaves the same hours under the lock.

**Why 31 merges failed at the tests stage** (each `merge.failed`'s tail and its "failed modules" line; one merge may
count in more than one row):

| kind | merges | examples |
|---|---|---|
| **only** flaky: the machine or another test, not the branch (2 uncertain) | 10 | `test_surface` (another module's file in the tree it checks, 3×), `test_status_server` (connection reset), `test_no_mounts` (`hdiutil`), `test_installed_services` and `test_runtime_codex_runs` (timing), `test_service_withdrawn`, `test_run_tests` (an interrupt, 2×, uncertain) |
| a whole-repo rule the branch broke, checkable in seconds | 9 | `test_name_pairs` (3×), `test_agent_folder_git.SystemTempIsNoPlaceForIt` (3×), `test_i18n_catalog` (2×), `test_service_code` (2×) |
| an output golden the branch changed and didn't update | 10 | `test_i18n_golden*` (`test_help`, `test_registry_errors`, `test_agenthub_modules`…), `test_llm_golden` |
| the branch's own logic | 9 | `test_scheduler_robust`, `test_worktree_prune`, `test_manifest_update`, `test_memory_checkout`, `test_service_drain`, `test_completion` |

## 2. What others do, and what brunna takes

- **Merge queues** (GitHub's, Trunk's): the author hands the change over and goes on; the queue tests it on the
  latest main and merges on green; batching and bisection when throughput falls short.
- **Speculative queues** (Zuul, Uber's SubmitQueue) and **testing after merge with culprit finding** (Google's TAP;
  Anthropic, whose merges went from ~2,500 to over 30,000 a day in 2026 and who dropped the global lock): for volumes
  where one test run per merge can't keep up.

At ~20 merges a day and a ~5½-minute suite, one run per merge keeps up and keeps today's guarantee: each merge tested
on the latest main before it lands. What brunna takes is the queue's other half: **the author goes on while its change
is tested.** The lock already serializes; the session only has to stop blocking on it.

## 3. Step 1. Flaky failures retried alone; whole-repo rules at commit; the tier cache kept from tests

- **`bin/run-tests` retries a failed item once, alone**, after the pool has drained, replacing its result (the totals
  are summed from the results). A pass makes the item **flaky**: the run passes, prints `FLAKY: <item>` with the first
  failure's output and the items running beside it, and appends a line to the flaky log. Two failures fail the run as
  today. At most `FLAKY_RETRY_MAX` (3) items are retried per run; with more failures the run fails without retries.
  "Alone" is alone inside this run-tests; another session's tests may still run on the machine (a known limit).
- **Leaks are not retried**: what a test leaves in the run's HOME or temp folder, and the tier's own HOME check, stay
  checked once for the whole run and fail it as today. A leak is a defect of the test, not a flake.
- **"Passes alone" is a lead, not noise**: interference between modules (test_surface's flake was another module's
  file in its tree, fixed twice before) passes alone every time. The log records the items running at the first
  failure, counted **per module** (an item's name changes when a module is split). Only runs by `merge-branch` and the
  nightly run count (the runner's caller): a session's own runs of work in progress don't. The status page lists
  modules flaky in the last 7 days; the nightly `brunna/test-waiting` job writes brunna a letter (`--type request`) for
  a module flaky three times in 7 days, once per module per week.
- **The flaky log's place is passed explicitly**, as `TEST_DURATIONS` is: the tier's run line gives `TEST_FLAKY=<tier
  cache>/flaky.jsonl`; run-tests reads the tree id and the caller from the runner (`TIER_TREE`, new, and
  `TEST_CALLER`, both through `bin/names.py`'s spellings). **The tier's variables are removed from what tests see**
  (testguard's environment for each module drops `TEST_DURATIONS`, `TEST_FLAKY`, and `TIER_TREE`, `TIER_CACHE`,
  `TEST_CALLER` in both spellings): today
  `tests/test_run_tests.py` passes its whole environment to the run-tests it starts, and on 12-01 the live
  `durations.json` held only that test's three fixture modules for a few minutes (found by the review).
- **The store**: a pass with flaky items is recorded as a pass (B3); the nightly run's failure still overrides it.
- **The whole-repo rule tests join the `static` tier** (they keep running in `full` too): `test_name_pairs`,
  `test_i18n_catalog`, `test_service_code`, `test_python_floor`, `test_tool_agnostic`, `test_fresh_install_names`, and
  `test_agent_folder_git.SystemTempIsNoPlaceForIt` split into its own module; about 12 s together, measured by a
  reviewer. A branch that breaks one finds out at its commit.

Step 1 stands alone and changes nothing for other projects but the retry.

**As built (12-01).** `bin/run-tests` (`retry_alone`, `record_flaky`, `FLAKY_RETRY_MAX`, `FLAKY_CALLERS`): the retry
keeps the first run's duration for the next run's ordering, and the summary line says `flaky=n`. The runner passes
`TIER_TREE` and `TEST_CALLER` into every tier (`run_tier`'s facts, never part of the key); `bin/testguard.py` drops
`TEST_DURATIONS`, `TEST_FLAKY` and the runner's tier variables from what tests see. The flaky logs are read through a
new `project-git-job.py flaky` op (module names and counts only; the failure's output stays in the project) into the
waiting report (`flaky_summary`, per project's runner section), its status page column, and `ask_flaky`'s letter (its
id carries the ISO week, so the bus keeps one a week). `test_agent_folder_git.SystemTempIsNoPlaceForIt` is now
`tests/test_system_temp.py`; the `static` tier runs the seven rule modules (10 s alone, 17 s through the commit gate).
The code's blind review found one blocking bug, fixed before the merge: a golden test writes its missing golden and
fails, so a retry passed on a golden nobody reviewed; the tests folder (goldens and fixtures included) is now listed
before the pool, and a run whose tests changed it retries nothing. Also from it: the flakes counted per run (a split
module's items in one run are one), the letter counting its own ISO week only (the rolling window would ask again the
next Monday), an unreadable flaky log shown as such on the status page, and a stop during a retry keeping the first
failure's output.

**After it (12-01).** The commit gate ran 426 times in the week before (median 9.4 s), so the static tier's 18 s added
about an hour a week back at commit. It now runs its modules side by side through `bin/run-tests`, which takes module
names after the tests folder (`TEST_DURATIONS` in the tier's own cache folder splits a slow one): 8-9 s through the
gate, the floor being one test of about 8 s. And the untested-commit bug of 4.1 is fixed on its own, without step 2:
the merge's tests run on the rebased commit by its id (`--rev`, as a dry run's did) and `main` is fast-forwarded to
that id, never the branch name; a commit made while the tests ran stays on the branch, and the summary says to run the
gate again for it.

**The heaviest modules (12-02).** The full tier is bound by its total work (about 190 minutes of items over 14
workers), so what shortens it is work removed. Two of the heaviest were waste, each found by timing a module alone:
`test_state_restore` (455 s in the tier) asked the registrar flow's `Env` for no scenes with `{}`, which `scenes or
SCENES` read as all of them: every run test built every scene's bare repo, copy and records first (276 s alone, now
33 s). And `test_i18n_golden_en` (about 200 s) read only the old spelling of the variable `bin/run-tests` sets for its
children, so since the switch (11-02) every full run did the whole en pass a second time beside the runner's own `@en`
items. About 600 s of work a run, some 40 s off the merge's median at 14 workers. What is left is spread out: no other
module has one test that dominates. `test_no_mounts` is time watched on purpose (each route's control, then twice as
long under each profile). In `test_platform_push` the time is the push path's own git calls (about 16 `config` reads and
the tree walk's `ls-tree` per push, through `git_remote.run_git`): batching them would make real pushes cheaper too, so
it is a change of the push path with its own review, the next lever here.

**The push path (12-03).** Done, with a blind review (nothing blocking; its three small points taken). The owned and
checked repos' config is read once with its includes, what is missing appended in one write, what differs replaced by
git, then read back, and anything not as wanted fails; the CI check reads its twelve entries in one `ls-tree -z` per
side instead of one per entry; the scanner's version is asked once per binary file. A push makes about 30 fewer git
calls: in `test_platform_push` 9569 became 5801, its git time about 140 s to 112 s. What is left there is mostly the
tests' own repos (clones, commits, the 250-deep trees of the long-path cases).

## 4. Step 2. The gate works beside the session

Every project's `merge-branch` whose git the session runs itself; the change is in how the gate handles the session's
worktree, and it fixes an existing bug for all of them. **Not** for a project whose git goes through the platform
(`enforce.git: platform`): there the broker refuses a worktree inside a git dir (`git_compose.py`) and the fence denies
writing `.git`, so such a project keeps today's in-place gate until the broker has an operation for "these commits
rebased onto `main`, detached" (a later step of `git-broker.md`, built on `git replay`, which needs no worktree).

### 4.1 Nothing the gate does touches the session's worktree

Today `merge-branch` rebases the branch **in place** in the session's worktree, tests the worktree's content, and
fast-forwards `main` to the **branch name**. A session that goes on working meanwhile would have its files rebased
under it, and a commit it makes while the tests run is fast-forwarded into `main` **untested** (found by the review; an
existing bug, though sessions rarely commit while they wait today; fixed on its own on 12-01, end of section 3).

After step 2:
1. `head0` = the branch's commit when the gate starts; the worktree must be clean at that moment, as today. Nothing
   later in the worktree matters.
2. Under the lock (taken as today; its wait is now timed and recorded in the session report and the run log):
   - **a record left `pending`** (4.2) that passes the record check (`merged` an ancestor of `main`, the subjects of
     `landed`) is finished first: its events, `land`, the push, then marked `done` (a gate stopped after its
     fast-forward);
   - **every temporary `merge-*` worktree in the repo's git dir is removed** (`worktree remove --force`, each by name):
     every gate, dry runs included, holds the lock while its temporary worktree exists, so under the lock any other is
     stale (no pid test: a pid is reused, and a sandbox's `kill(pid, 0)` can say EPERM);
   - the branch's own commits (4.2) replayed onto `main` in a new temporary detached worktree in the git dir
     (cherry-picked in order, `--empty=drop`); a conflict stops the gate and names the command that reproduces it.
3. The checks on the replayed commits: titles, private names, and for a sandboxed project the tool-folder check as
   `main..<rebased>` (today it diffs `base...head0` and the base's side into the worktree, which no longer moves).
   Then the `merge` tiers with `--rev <rebased>`.
4. The **critical section** runs in a child started in its own session that ignores SIGHUP, SIGINT and SIGTERM, so a
   session that ends mid-way can't cut it, and that **holds the merge lock until it exits**: the lock's descriptor is
   passed to it (`pass_fds`; `subprocess` closes inherited descriptors otherwise, and the kernel would release the lock
   when the parent dies, letting the next gate race the fast-forward). The child: the fork record written `pending`;
   `main` fast-forwarded to **`<rebased>`**, the commit that was tested, never the branch name; `land`, push,
   `merge.done` (with `head0` and `merged`), the record marked `done`; its temporary worktree removed. The parent waits
   for it and prints its outcome. Only the wait for the lock and the tests die with the session. The child makes the
   lock's descriptor non-inheritable as it starts (`os.set_inheritable(fd, False)`), so nothing it runs (`land`'s steps)
   can carry the lock past it; a test checks it. When its parent is gone, a failure of its own (the owner's files in
   the way, a refused fast-forward, a failed `land` or push) goes as a letter to the session (`--type request`,
   `to_session`), since no one reads its output.
5. **The branch ref is not moved.** The session's branch keeps its original commits; `main` has the rebased copies,
   as a merge queue's squash or rebase merge leaves a pull request's branch. The report says so ("merged as
   `<merged>`; your branch still has the originals: start new work from `main`").

A dry run is the same path without step 4.

### 4.2 The fork record, and which commits are the branch's own

The gate keeps **`merges.jsonl`** in the repo's platform folder (`names.repo_dir(common)`), appended under the merge
lock: `{head0, merged, branch, state, replayed: [shas], landed: [shas]}`: the commits replayed (the list below) and
those of them that landed as a commit (a pick that came out empty, `--empty=drop`, didn't).

**The commits a merge replays** are those reachable from `head0` and from neither `main` nor any recorded `head0` whose
`merged` is an ancestor of `main`: `git rev-list --reverse --no-merges <head0> --not main <every such head0>`. One rule
for every shape the reviews tried: merged twice from one branch; a branch started from another session's merged branch,
at its `head0` or at an earlier commit (every ancestor of a merged `head0` is merged too); a session that reset to an
older commit and committed again; a branch that merged `main` into itself (`--not main` leaves out what that brought);
a branch descending from two merged branches. Merge commits are not replayed (as `rebase` doesn't); a resolution made
in one is redone by the replay's conflict.

The `head0`s go to `rev-list` on its standard input (`--stdin`, as `^<sha>` lines), not as arguments, since the file grows by a merge at a
time; only records whose `head0` shares history with the `head0` being merged are read further.

**A record is checked before it is used**: `merged` is an ancestor of `main`, and the last `len(landed)` commits of
`merged` have the subjects of `landed`, in order. A record that fails is ignored and reported. For a sandboxed project
the file is in a folder its session can write; a forged record could only drop commits of the project's own branches
from its own merge, and the check makes that visible. A `pending` record whose `merged` is not an ancestor of `main` (the
fast-forward was refused, or never reached) is marked `abandoned` by the next gate under the lock.

`cherry-pick --empty=drop` needs git 2.45 or later: `brunna doctor` and setup check the version, the Linux test
container pins one at least that new, and the gate fails visibly on an older git.

The record is the gate's own, never read from the bus (bus events are their writers' claims).

### 4.3 What reads "merged" and the branches

The merged branch is no longer an ancestor of `main`, so every reader that took it for one changes:
- **Worktree cleanup** (`project-git-job.py worktrees`, `worktrees.py`): "merged" also when the branch's tip is a
  checked record's `head0`; the branch's files are computed from the commits the gate would replay (4.2), not
  `base...branch`, so a branch with new work after a merge shows only that work (and the overlap list isn't fed files
  that already landed). The branch is deleted **after** its worktree is removed, with `git update-ref -d
  refs/heads/<b> <tip>` (only if the tip is still that commit).
- **A session's worktree removal** (`op_session_worktree_remove`, the sandboxed projects' hook): the same checked
  delete instead of `git branch -d`, which refuses a branch merged by record.
- **State anchors** (`state_anchors.py`, `for-each-ref --no-merged`): a branch merged by record counts as merged.
- **The weekly reflection** (`weekly-reflect.py`, `git log --all`): each merged commit would count twice (the original
  on the branch, the copy on `main`); it counts `main` plus the commits of branches not merged by record.
- The status page's ungated-commit count reads `merge.done`'s commits, the merged ones: unchanged.

Each reader of a project's repo reads the records through `project_git` as the project; the hub's own directly.

### 4.4 Running it in the background, and what the sessions are told

The gate stays synchronous: it ends when the change is in `main` or has failed, and prints the outcome as today. The
rules change (the shared topics, so every project gets them, and the hub's `AGENTS.md`):
- `merge.md`: run `merge-branch` in the background when your agent can, and go on with other work; its exit is the
  result. Stay until it ends: a failure is yours to fix (a session that ends anyway doesn't break the merge, 4.1.4).
  It replays your branch's own commits onto `main` beside your worktree; your branch keeps its originals: start
  dependent work from `main`, don't amend or rebase commits that landed, and to rebase a branch with new work use the
  command a conflict message names.
- `tests.md`: the memory note goes in before the gate when it runs in the foreground, after its result when in the
  background.
- `merge-branch`'s messages, both catalogs (`locales/*/merge-branch.json`): the conflict command, the report.

An agent with no background runs waits as today; nothing in the platform depends on the background.

### 4.5 Tests

Characterization tests of today's `merge-branch` paths first, committed before any change (tests before a rewrite).
Then: a commit made in the worktree while the tests run is not merged (the tested commit is); the session's files and
branch ref are untouched; the replay rule in each shape of 4.2; a record that fails its check; a `pending` record
finished by the next gate; stale temporary worktrees removed; the critical section surviving a SIGTERM to the gate; the
conflict message; each reader of 4.3; a project with `enforce.git: platform` on today's path; two gates started at once
serialize and both land.

## 5. How each step is judged

- Step 1: in the week after it lands, merges failing only on flakes (10 last week) and rule failures found at merge
  (9) should be near zero; the flaky log says which modules to fix.
- Step 2: the lock wait now recorded; B7's waiting report for the time sessions block on `merge-branch` (a background
  run doesn't block); the share of merges run in the background.
- If the lock's wait grows past a few runs at busy hours, the next step is batching inside the gate (the merges waiting
  on the lock tested stacked, one by one on a failure). Not designed until the recorded wait asks for it.

## 6. Reviews

Four rounds of blind review, three to four reviewers each, against the code and on scratch repos:
- r1, eleven blocking findings: the owner's commits diverging the integration ref, an unprotected registry field, the
  select tier's key, probes recorded as full passes, and others;
- r2, seven: a culprit's commits returning through rebuilt merges, innocent branches refused, the promoter stuck after
  an owner commit, no lint on the integrated tree, and others;
- r3, five: queue writes under two locks, a resume that wasn't idempotent, the worker unloading itself in `land`,
  failures nobody owned, success notices spending the wake budget;
- r4, one: projects whose git goes through the broker, answered by keeping them on today's path. Its should-fix findings
  are in r5: the critical section, the general replay rule, stale worktrees under the lock, the readers of "merged",
  the rules text, the record check, the tool-folder check after the replay, a `pending` record finished;
- r5, two: the detached child didn't hold the lock (now passed its descriptor), and the record check assumed one fork
  range (the record now holds the commits replayed and landed); with them the record list read on stdin, `abandoned`
  records, and the git version floor;
- the final check of section 4: nothing blocking. Its three should-fix findings are in: the child's own failures as a
  letter when the session is gone, the lock's descriptor made non-inheritable, the record check before a `pending`
  record is finished.

