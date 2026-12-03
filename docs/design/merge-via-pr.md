# Merging through a pull request

> Design r3 (12-03), not built: the owner decided (12-03) to build it when another owner asks for it. Asked by the
> owner (12-03): brunna's own sessions merge straight into `main`, but other owners may want their changes to land
> through pull requests. How do both paths get faster? Section 1 answers the direct path with measurements. The rest
> is a pull-request path, sized for a first version. The owner's decisions are in section 7.
>
> **How it got here.** r1 also had the hub post its own test results as commit statuses on the PR, keep PRs up to date
> itself, and rebase each attempt onto `main`. One round of three blind reviews (section 8) found four blocking
> problems in that:
> - an open PR could never be updated, because pushes are fast-forward only;
> - the local and the remote `main` diverged;
> - a sandboxed project's self-graded pass, together with auto-merge, reached a default branch the owner had kept for
>   themselves;
> - the watcher trusted any PR whose branch name matched.
>
> r2 drops all of that. The branch goes up as it is, the forge's CI decides, and the forge merges. A final check of r2
> found three more blocking problems, and r3 answers each by narrowing (section 8).

## 1. The direct path: measured, nothing to add once step 2 is built

The first idea was to verify in the background: rebase a branch onto `main` and run its `merge` tiers before the
session asks, so that `merge-branch` finds a recorded pass for the same tree and lands in seconds. The data rules it
out: brunna's last 7 days up to 12-03 15:00, from the runner log (`test-runs.jsonl`), and `main`'s commit dates. That
is 105 `full` runs at merge, 79 of them passes. A reviewer reproduced it within a run or two.

- **No lead time.** The lead time runs from the branch's last commit to the start of its merge run. The branch's last
  commit is its author date, which a rebase keeps; the run's start is its `at` minus its `total`.

  | lead time | share of merges |
  |---|---|
  | 1 minute or less | 67% |
  | 5 minutes or less | 81% |
  | 10 minutes or less | 90% |

  The median is about 20 s, because sessions run `merge-branch` as their last step. The lead even includes some lock
  waits, so the true lead is shorter. Leaving out the merges that waited on the lock, 82% of 62 merges had a minute or
  less.
- **Where there was lead time, main often moved.** Another merge landed inside the window for 14% of the passing merges,
  most of them waiting on the lock. A test run started early would have been wasted for each of those.
- **The machine is saturated.** The clearest evidence:
  - the 11-30 nightly run took 1816 s under four merge runs, against 656–765 s on the nights before;
  - the commit gate's `static` tier, normally 8–10 s, took 31–81 s beside a merge run.

  A run in the background therefore costs every run in the foreground.

What the lead time could hide today is about 36 of 346 test minutes that week, which is 10%. That share comes from
sessions that waited on something else before merging, such as a review or their notes. A rules line asking for
`merge-branch --dry-run` in the background before such a wait was added and taken out the same day (12-03): a dry
run holds the merge lock for its whole test run (`bin/merge-branch`, the lock is taken before the dry-run branch), so
in a repo whose merges queue (one project's ran back to back all evening that day, 8 to 37 minutes each) it adds a
run under the lock, and the merge behind it moves `main` so the recorded pass no longer matches. It is not free.

Beyond that the direct path stays with `merge-throughput.md` step 2, where the session goes on while its gate runs,
and this design adds nothing to it.

## 2. Why the pull-request path is slow

A project that lands through pull requests on a forge (branch protection, a team's review, a public repo) waits:
- **for CI and review**, two separate waits;
- **on failures and conflicts that nobody watches**: a red check, a conflict or a stuck auto-merge waits until someone
  looks.

The hub's part is to hand the change over in one step, then watch the PR and tell the session that owns the change the
moment it has something to do. The forge's CI is the test of record. The hub runs only its fast tiers before pushing,
so a broken rule is found in seconds and not after a CI round.

## 3. The shape

A registry field, which only the owner sets (section 5):

```yaml
merge:
  via: pr            # direct (default) | pr
  method: squash     # squash (default) | merge
```

A rebase landing is refused. It drops merge commits, so a conflict the session resolved by merging `main` into its
branch comes back on the forge, and the session can't rebase, because its pushes are fast-forward only. A scratch
repo reproduced this.

`via: pr` is refused for:
- **a sandboxed project**: section 6 says what such a project would still need;
- **the hub's own repo**: there `land` would have to run after a merge on the forge;
- **an origin the forge adapter doesn't know**: the refusal says so (`Unsupported`).

`push_on_merge` means nothing under `via: pr`, because the push is the hand-off.

For a project with `via: pr`, `merge-branch` does:

1. **The checks it does today:** step 0's refusals, the clean worktree, the titles (`commits: conventional`), and the
   private names.
2. **Main is the remote's.**
   - It fetches the remote's default branch.
   - It refuses when the local `main` has commits the remote lacks. In PR mode, `main` moves only by the forge's
     merges, and those commits would otherwise go up inside the PR.
   - It refuses when the branch conflicts with the remote's default branch (`git merge-tree --write-tree`). The refusal
     names the command that resolves it: `git merge <remote>/<default>` in the worktree, then commit.
   - It refuses a branch whose PR already landed, that is, a branch whose earlier pushed head is in a `done` record.
     Those commits are in `main` already, and a new PR would carry them again under their old title. The refusal says
     to start a new branch from `main`.
   - **The branch is never rebased.** Each new attempt adds commits on top, so every push is a fast-forward of the last.
3. **The fast tiers.** These are the project's tiers declared for `commit`, run on the branch's head with `--rev`. The
   `merge` tiers are not run, because the CI is the test of record.
4. **The push checks on what goes up.**
   - The branch's new commits go through the **content checks** of `push_checks`: the gitleaks scan, plus the private
     names on a public repo. These come through a new entry point, `push_checks.content`.
   - The checks that belong to a sandboxed project's platform push are not run here:
     - the identity check, which needs `git_push.emails`;
     - the object check, which refuses signed commits and LFS;
     - the CI-entry check, which compares against `main`'s tree and so would refuse a branch only because `main`'s CI
       changed after the branch started.
   - On a public repo the branch's name is checked for private names too.
   - Then the session's own git pushes the branch under its own name, fast-forward only, with the owner's credentials
     as `push_on_merge` uses today.
5. **The PR is opened, or found open for this branch and left as it is** (the push updated it). It goes through the
   forge adapter with the platform's forge token.
   - The title is the single commit's title, or for several commits the first commit's title.
   - The body lists the commits' titles.
   - The `--note` is never published: it is the platform's, in the owner's language.
   - On a public repo the title and body pass the private-name check.
6. **Auto-merge is turned on** with `method`.
   - **No required check on the default branch:** `via: pr` is refused, before the push. The adapter reads the
     branch's protection, and a PR nothing has to pass would merge before CI started.
   - **"Allow auto-merge" off in the repo settings:** refused with that reason.
   - **The forge says the PR can merge at once:** the adapter merges it only when every check on the PR's head has
     finished, every required one green. Otherwise the watcher waits and merges it on the tick when that becomes true.
7. **The record.** It lives in `merges.jsonl` (`merge-throughput.md` 4.2's file; if step 2 isn't built yet, this
   design creates it with only its own fields), under the merge lock, in a new state, `proposed`.
   - **One record per PR.** It is written as lines appended, and the latest line for a PR number is the record, so a
     second attempt on the same PR updates it and doesn't start another.
   - **What it holds:** the PR's number, the branch, the worktree's path, the session, the head last pushed, `told`
     and `reran` (section 4).
   - Then `merge-branch` publishes `merge.proposed` (new in the hubbus contract) and exits 0 with "PR #n: merging when
     the forge's checks pass".

The record's `proposed` state is its own, so 4.1's handling of a `pending` record (finish it, or mark it `abandoned`)
never touches it.

## 4. The PR watcher

The watcher is a service of the forge module (`local.brunna-pr-watch`, one tick a minute, like the mailbox dispatch).
It walks the **records in state `proposed`**, not the forge's open PRs, so it never misses a PR that merged or closed
between ticks, and it never acts on a PR it didn't open. For each record it reads the PR, then checks that the PR still
belongs to it:
- the number is the record's;
- the base is the default branch;
- the head repo is the base repo, so it isn't a fork;
- the author is the token's identity;
- the head is the record's pushed head, or a descendant of it. The forge's compare API answers this, because the hub
  may not have the head's objects, and an answer that can't be had counts as a failure to check, never as "not a
  descendant".

A PR that fails this check gets a new record state, `disowned`, is no longer watched, and brunna is alerted.
Otherwise:

- **A check failed.** It is re-run once. The re-run is recorded in the record's `reran` as (check name, head), not by
  the check run's id, which a re-run replaces. A second failure for the same name and head goes to the session as a
  request letter, with the failing check's tail.
- **A conflict with main.** The session gets a request letter with the command from section 3.2.
- **Open but not merged `forge.stuck_hours` (6) after the last push, for whatever reason.** Examples: a review is
  required, a required check never reports, or the forge switched auto-merge off. The session gets a request letter
  with the PR's state as the forge reports it.
- **Merged.**
  - Under the project's merge lock, the watcher fetches the remote's default branch into the project's repo and
    fast-forwards the local `main` checkout to it, as the project, through `project_git`, with a timeout.
  - The fetch is a new `project-git-job.py` op. A service has no ssh agent, so the op fetches over HTTPS with the forge
    token, given to git by an askpass helper of the platform's and never written into the repo's config.
  - The fast-forward is refused when the owner's files are in the way, or when local `main` has commits the remote
    lacks, which section 3.2 should have prevented. Either way it goes to `alert.route` for the project, and the record
    stays `proposed` until it works.
  - The record is marked `done`:
    - `head`: the PR's head as merged, which may include the forge's own commits;
    - `merged`: the forge's commit;
    - `landed`: that one commit, since squash and merge landings each make one on `main`'s first-parent line, and
      no range is read.
  - `merge.done` carries `landed` as its commits, so the status page's count of ungated commits on `main` doesn't
    count the forge's.
  - Then the session gets an `info` letter, with no `reply_to`.
- **Closed unmerged.** The record is marked `abandoned`, and the session gets an `info` letter.

**Each letter is sent once per state and head**, recorded in the record's `told` as `{kind, head}`, so a tick that
finds the same failure again sends nothing.

**A letter carries the branch and the worktree's path.** By the time CI or a review finishes, the session that opened
the PR has often closed, and the mailbox's routing then gives the letter to another session or to triage. Every letter
names the watcher as its sender, so that a reply can't wake brunna.

**Failures on the watcher's side** have nobody else to own them, so they go to `alert.route` for brunna:
- an expired or refused token;
- a forge API error;
- a lock it can't take in time.

A failure the session doesn't settle within a day goes the same way, for the project. Alert routing's own rule then
takes it to the owner after a further day unsettled.

**r3's five findings about a worker** (`merge-throughput.md` 6), and how this one answers each:
1. **Queue writes under two locks.** There is no queue of the hub's own: each record is written under the project's
   one merge lock, and the forge holds the rest.
2. **A resume that wasn't idempotent.** Each tick derives what to do from the PR's state and the record. The record's
   `told` and `reran` keep the letters and the re-runs from repeating. A fast-forward that already happened is a no-op.
3. **The worker unloading itself in `land`.** There is no `land`: the hub's own repo is refused in r2.
4. **Failures nobody owned.** The session owns failures of the change, alert routing owns the watcher's own, and a
   day unsettled reaches the owner.
5. **Success notices spending the wake budget.** Success is an `info` letter and a bus event, and an `info` letter
   wakes no one.

The status page lists each project's PRs in state `proposed`, with their state on the forge and the oldest one's age.
`brunna doctor` reads the default branch's protection through the adapter and says what `main` guarantees there: which
checks are required, whether branches must be up to date, and whether a merge queue is on. A repo that requires
up-to-date branches without a merge queue is flagged, because every PR then waits for someone to update it.

## 5. Reaching the forge, and who may turn it on

- **`merge.via` is owner-only**, in `PLATFORM_OWNED_NESTED`, as `mailbox.wake` is.
  - It makes the platform use an owner credential for the project, the same reason `registry.py` keeps credential
    entries owner-only.
  - A project's own `manifest.update` can't turn it on. `method` stays the project's.
  - `push_on_merge` is no precedent: for a sandboxed project it only files a request that the owner's
    `git_push.branches` still gates.
- **The token.**
  - **Scope.** On GitHub, merging, auto-merge and updating need contents write; pull requests and statuses need
    read/write; re-running a check needs actions write.
  - **What it amounts to.** It is a push credential to each `via: pr` repo, so the pushed commits go through
    `push_checks` first (section 3.4). Only the owner issues it, scoped to those repos (an owner to-do).
  - **Where it lives.** It is declared in `modules/forge.yaml`'s `secrets:` and checked daily.
  - **Who uses it.** `merge-branch` runs in an unsandboxed session that, in r2, could read it anyway, and the watcher
    uses it as a service. The design claims no boundary between those two that isn't there.
- **The adapter.**
  - Forge syntax lives only in `bin/forge_github.py`, behind a neutral `forge_ports`, with these calls:
    - open or find a PR;
    - turn on auto-merge, or merge;
    - read a PR, its check runs and its mergeability;
    - re-run a check run;
    - read a branch's protection.
  - A ratchet test, like `test_runtime_boundary.py`, keeps forge names and API paths in `forge_*.py`.
  - The places that already call `gh` or the API (`git_push_grant.py`, `upgrade-idea.py`, `project-rename.py`,
    `service_releases.py`) move behind it later, not in this design.
- **Only from a session.** For a `via: pr` project, `merge-branch` refuses in confined, propose and
  `settings: platform` runs, as the push client does. A letter can't make the platform open a PR.

## 6. Not in r2, and what each would need

- **Sandboxed projects.** These would need:
  - a platform fetch into the project's repo, for section 3.2 and for "merged" in section 4. Nothing brings remote
    objects into a project's repo today; `bundle-branch` goes the other way;
  - the request through the session's push folder (`push_dir`), never the outbox, with the repo taken from the
    registry, never from the request;
  - auto-merge only when the owner's `git_push.branches` is `all`. Under `others` the PR waits for a person to merge it,
    which is what `others` means.
- **The hub's tests as the check of record** (r1's `checks: hub`).
  - The store is written by whoever runs the tests: a session, or a sandboxed project.
  - A status built on it is that machine's claim, and for a sandboxed project the project's own claim.
  - It would need a run the project can't write (the platform's runner as itself), a status for tiers not selected, and
    a hub-side way to keep PRs up to date.
  - The owner would have to want PRs and have no CI. No project is like that today.
- **The hub's own repo**, which needs `land` after a forge merge, in a child that survives the watcher's reload.
- **Readers of "merged".** A squash leaves the branch not an ancestor of `main`. Until `merge-throughput.md` 4.3's
  readers read the records, worktree cleanup sees such a branch as unmerged. It still removes the worktree after 14
  idle days and keeps the branch. A session that goes on working on a branch after its PR landed is refused at section
  3.2, and told to start a new branch from `main`.
- **Rebase landings**, which would need the branch's own commits rebased and pushed under a new name per attempt.

## 7. For the owner

1. **Build the PR path now?**
   - What it costs: section 9's steps 0–6, a new service and a forge token.
   - What it serves: other owners who land through PRs.
   - Neither brunna nor any project registered here needs it today, and brunna's own sessions keep the direct path.
   - The recommendation is to build it when the first such owner, or a project of yours, asks.
   - Decided 12-03: not now. The owner doesn't need it and doesn't know yet whether other owners will; it is built
     when one asks.
2. **Is `merge.via` owner-only?** The recommendation is yes (section 5). Settled when it is built.
3. **The dry-run line for `merge.md`** (section 1). Added and withdrawn 12-03: a dry run holds the merge lock.

`merge_tests: touched` (merge running only the tiers a change touches) is a separate question that belongs to
`merge-throughput.md`. It stays open there, and brunna stays `full`.

## 8. Reviews

r1 had one round of three blind reviews: the git and forge mechanics on scratch repos, trust and the platform's rules,
and a reproduction of the measurements. Its blocking findings:
- **Updating an open PR.** Every new attempt was a rebase, and pushes are fast-forward only. Both mechanics reviewers
  found it.
- **Two mains.** The branch was rebased onto the local `main` while the forge merged into the remote one: a commit
  only the local side had went up inside the PR, and the fast-forward afterwards failed.
- **Squash merges.** These need `merge-throughput.md` 4.2's replay rule, which isn't built.
- **No ref to push.** The rebased commit existed only in a temporary worktree.
- **A self-graded pass reaching a protected default branch.** A sandboxed project's pass, together with auto-merge,
  reached a default branch kept for the owner.
- **PRs trusted by branch prefix.** A fork's PR could have been tested and merged under the owner's token.

r2 answers each by narrowing:
- **The fixes in the design:**
  - no rebase (section 3.2);
  - the remote's `main` (section 3.2);
  - the session's own branch (section 3.4);
  - records instead of a prefix (section 4);
  - no hub statuses, and sandboxed projects refused (section 6).
- **Should-fix findings taken:**
  - the push checks for unsandboxed projects;
  - branch names checked for private names;
  - no `--note` and no host name published;
  - `merge.via` owner-only;
  - the token's real scope;
  - letters and re-runs recorded once;
  - watcher-side failures routed;
  - the `proposed` state;
  - walking records, not open PRs;
  - stuck auto-merge;
  - a PR that can already merge;
  - protection read by doctor;
  - section 1's figures corrected (14%, and the saturation evidence);
  - the scope cut to a first version.

r2 had one final check, which found three blocking problems. r3 answers each:
- **Code landing with no CI run.** The fallback merge could land a PR on an unprotected branch before CI started.
  `via: pr` is now refused without a required check, and a direct merge waits for every check (section 3.6).
- **Re-runs without a bound.** Re-runs were keyed by the check run's id, which a re-run replaces. They are now keyed by
  check name and head (section 4).
- **The rebase landing deadlocked on the conflict fix.** That method is refused (section 3).

Its should-fix findings are taken too:
- the content-only push checks;
- a branch whose PR landed, refused;
- one record per PR;
- `landed` with no range;
- the base checked, and the compare API used for descent;
- the stuck case for any reason;
- the fetch op and its credential;
- the letters' branch, path and sender.

r3 was not reviewed again: its changes are refusals and narrower rules.

## 9. Build order (if 7.1 is yes)

0. Characterization tests of `merge-branch`'s steps 0–3 as they are, committed first.
1. `merge.via`/`method` in the registry, owner-only, with the refusals of section 3.
2. `forge_ports`, `forge_github.py` against recorded responses, and the boundary ratchet.
3. `merges.jsonl` with the `proposed` record (if `merge-throughput.md` step 2 hasn't made the file), `merge.proposed`
   in the hubbus contract, and `push_checks.content`.
4. `merge-branch`'s PR path with a fake forge: the fetch and refusals, the fast tiers, the push checks, the push, the PR,
   auto-merge and the record.
5. The fetch op with the token's askpass helper, then the watcher with the fake forge: every case of section 4, the
   ownership check, `told`/`reran`, and the alerts.
6. The rules text (`merge.md`: what a session does after "PR #n", on a conflict letter, and after a merge), the status
   page, and doctor's protection line.

One end-to-end run against a throwaway private repo is the owner's to approve, because it creates a real repo.
