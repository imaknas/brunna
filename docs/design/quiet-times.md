# Quiet times: a project has the machine to itself for a while

> Status: built 12-29. The owner asked for it the same day.

A project that measures speed, or publishes a release, needs the machine without other projects' tests for some hours. Until now it kept a
timetable of its own and wrote letters; a session that knew the timetable still ran nine test modules inside such a slot and spoiled the
measurement. What the platform starts or gates can wait by itself.

## Q1. Registering

`brunna quiet add --from <time|now> (--to <time> | --for <1h30m>) --why "…"`, in the project's folder; the folder says whose it is.
`brunna quiet` lists what runs and what comes, `brunna quiet end <id>` ends or takes back one: the project's own, or any from a folder that is
no project's (the owner's).

- It begins within 30 days, and never overlaps another (two would spoil each other): refused, saying whose and when. After at most 6 hours
  the machine is everyone's for at least 2: quiet times less than 2 hours apart, whoever's they are, count as one stretch, and a stretch is
  at most 6 hours, so projects taking turns can't keep the others waiting for good. No approval is asked for. The owner's `add --project <name>`,
  from a folder that is no project's, has neither limit.
- They are one file in the shared folder every sandbox reads (`hubconf.shared()/quiet.json`), written whole under a lock by the platform's
  side only. A sandboxed project's `add` and `end` go through its outbox as an operation of their own, taken as that project, checked again,
  and refused by letter. The project picks the id and works out the times, and an ended or past one is kept for a week: an operation taken
  twice changes nothing.
- A file that can't be read holds nothing back, and says so where it is asked.

## Q2. What waits

Held for every project but the one whose quiet time it is:

| What | In a quiet time |
| --- | --- |
| `brunna merge-branch` with tests to run | waits before its lock and rebase, and asks again once it has the lock: if one began meanwhile it lets the lock go and waits on. From there it is work that runs, its tests included. One that changes none of the project's `code` goes on. |
| `brunna test` a session starts, and a deploy's | waits before it exports, so what is tested is what is there afterwards |
| the commit gate (what is staged, whichever tiers) | runs, with one worker for a tier that takes its number from the platform: a commit that hangs for hours would stop a session's work |
| a scheduled job marked `heavy: true`, the nightly tests | isn't started; its attempt isn't counted. It runs at the first tick afterwards, also when midnight has passed, and then counts for its own day, unless its next turn has come; so does a job that comes after a held one. One that runs at intervals waits for its next |
| a branch call that hasn't begun | stays queued and says so; its time starts when it does. One a restart cut goes on |

- Whoever waits is told at once whose it is, why and until when, that nothing was changed yet, that it goes on by itself, and to run it in the
  background or later when its tool has a time limit. Ended early, a merge or a test run goes on within 15
  seconds, a branch call at the runner's next look, a job at the next tick.
- **Before one begins**, work that wouldn't be done in time waits too: a merge or a test run counts as the longest of the project's
  last merges that ran tests (the run log, hits left out; 15 minutes when there is none, 45 at most), a branch call as 30 minutes, a heavy
  job as 15.
- There is no flag to go ahead. Something that can't wait is asked of the project, which can end it; the owner can end any.

## Q3. What it can't do

What already runs goes on. Tests a session starts by itself (`pytest`, a build), capability runs, services, an ordinary scheduled job and a push aren't held:
the rules tell sessions to look (`brunna rules tests`), and `add` says so. The status page shows what runs now and what comes.

## Review history

- **Round 1 (12-29), blind, Codex (astra), the design.** Taken: a held daily job is owed to its own day; a cut branch call isn't held again; a
  merge asks once more under its lock and its tests never wait there; two projects alternating could starve a third (the 6 and 2 hours); the
  commit gate is told by what it tests, not by its moment; operations from an outbox are idempotent; the estimate leaves hits and waiting out.
  Capability runs were to be held: a queued one keeps the runner from restarting, so they aren't.
- **Round 2 (12-29), blind, Codex (astra), the code.** Taken: a job that comes after a held one is owed too and keeps its order; an owed run
  gives way to the next one instead of replacing it for good; a list with impossible times holds nothing instead of breaking who reads it;
  a held branch call is told by project and id; a merge none of whose tiers apply goes on.
- **Round 3 (12-29), blind, Codex (astra), the fixes.** Taken: whether a turn is kept from coming is worked out through what it comes after,
  whatever the order of the list, and a held-over turn follows the rules of the day it was due; it survives a rename; a weekly job's
  counts for its own day. Left: a session can pass for the broker's run with `--project` and `--rev` together (it can as well start its
  tests without the platform), and a rename on main that makes a merge's files code only after the rebase isn't foreseen.
- **Round 4 (12-29), blind, Codex (astra), the code on main.** Taken: a weekly job with a catch-up held over midnight could go ahead of
  what it comes after. Left: a job held past the next turn of what it comes after, whose attempts are then used up, waits until its own
  next turn.
