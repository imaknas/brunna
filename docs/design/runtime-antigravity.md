# Antigravity CLI (`agy`) as a runtime: branch calls first

Status: **built 12-29; the owner pinned a first call to it 12-30** (`gemini-4-carbon-high`), with Codex still the usual one. What is
left: two measurements that didn't come up ("Measured with a login").

The owner has the subscription and asked (12-29) for delegation to `agy`, next to Codex. `direction.md` has the order
(item 4) and Google's terms: running the unmodified `agy -p` from another harness is permitted; carrying its OAuth token into
other software, sharing one entitlement and using it as a raw model proxy aren't.

**Scope of version 1:** the point `project-branch` (`delegated-branches.md`), macOS. No judgment points, no sessions the
owner opens, no mailbox. The chain, the export, the grading, the review and the commit are the platform's already; the
runtime gives only "one agent run on this export with this brief".

## Measured (12-29, 1.6.5, a scratch home, the documented API-key mode against a stand-in model)

What a personal login changed is in "Measured with a login".

- **State** follows `HOME` alone (`$HOME/.gemini/…`); a fresh one drops everything personal.
- **It runs what the folder says**: a workspace's `.agents/hooks.json` and `mcp_config.json` ran with no question asked, and no
  switch turns them off. It loads `AGENTS.md` and `GEMINI.md` too.
- **Its own sandbox** covers only shell commands, and can't start inside another one: each command then fails while the run
  still says `SUCCESS`.
- **Exit 0 isn't success**: a refused action, an empty answer and a missing `structured_output` all came back as `SUCCESS`, exit 0.
  A model error, a quota error and a timeout give 3, with `AGY_ERROR` on stderr; a bad model or no login 1.
- **A denied tool** (an explicit `deny`) is an error the model reads, and the run goes on; a tool that would *ask* ends the run.
- **Its shell inherits its environment**, a key and a local server's token included.
- **It updates itself** in the background during a run; `AGY_CLI_DISABLE_AUTO_UPDATE=true` stopped it.
- Under an outer deny-default profile it worked with reads, writes in its own folders, localhost and a terminal device.

## The decision: agy thinks, the platform's tools do

Two facts decide it. A profile around `agy` would hold its login and the code an agent wrote in one place: whatever the shell
runs could read the token and has the network the model needs. And what an export holds is run by `agy` itself. So:

**A1. It starts in an empty folder of its own, with every tool of its own denied** (`permissions.deny` for files, commands and the
web, in `--settings`; `--mode accept-edits`, never `auto`). Its tools are six of the platform's, on the export: `read_file`,
`find_files`, `search_files`, `edit_file`, `write_file`, `run_command`. No file of the export is in a folder it loads, so no hook, server
or rules file of the project's reaches it.

**A2. A server made for one export.** The run server (`run-rule-tools.md`) can't be used as it is: its file tools take only a
registered project's folders, and its commands must match a job's rule. Both stay so. A constructor of its own takes the export's
identity from `llm.py`, which made sure of the mark (never from a folder's name), and offers exactly the six.
- `run_command` takes a shell line and runs it **with no network at all, loopback included**: the grading's profile lets local ports
  through, so this is a variant of it (`policy.command_profile`), not the same; a unix socket works in its own folders. It writes
  the export and the temp folder beside it, `.git*` denied in the export as in D2, so a formatter or a generator works. A folder made in
  the temp folder with a `.git*` in it can still be moved in, which the sandbox judges by the folder's name alone: D3's read-back
  refuses what it finds, as it does for Codex.
- The edit tools keep the same denies, and D3 reads the result back as for Codex: nothing about what is taken changes.

**A3. A wall around `agy` itself**, since the denies of A1 are its own to keep: a deny-default profile that reads the system, its
binary and its home, writes one folder of its home (the state folder; the settings are outside it) and its temp folder, neither of
which it can move or replace by a link, and reaches only three hosts, through the platform's
allowlisting proxy (`policy.agent_wall`, `bin/allow_proxy.py`). It can't read the export, the user's home or the repo.
- Two things of the system it needs are let through: macOS's certificate checks (`trustd`), and a listener of its own on a random local
  port, which answers nobody without its token.
- **Its web search stays**: it runs on Google's side, so no wall sees it, and no rule turned it off. A run can send words of the project out
  as a search query, to the company that gets the whole brief anyway; the pages come back as text the model reads.
- `sandbox-exec` can't be nested, so the server isn't its child. `agy` starts **a relay** that copies bytes between stdio and one socket,
  and the server is at the other end, outside, serving that one run (`bin/stdio_relay.py`, `bin/export_server.py`). The server and the
  proxy are threads of the adapter's process: they end with it.
- The relay shares `agy`'s wall, the login in it, so nothing about it can be chosen from inside: the platform's Python in isolated mode, a
  script `agy` can't write, no argument from the model, one socket made for the run in a folder of its own, messages of bounded
  size. It names no project, folder or tool: the server knows them.
- The profile lets `agy` start only itself and the relay.

**A4. A login of the platform's own, in one home every run uses.** The owner signs in once with the unmodified `agy login`, `HOME`
being a folder of the platform's under the secrets' `credentials/`, which the backup leaves out. Runs use that home itself, so a
token is refreshed by the vendor's own code in the place it expects: no link, no copy, and the platform never opens it.
- It holds nothing personal. Its settings are written by the platform before a run and not writable in one. Before and after each run
  everything in the state folder but the login's files goes, whatever a version calls it, so no run reaches a later one; a link where one
  of the home's folders should be is refused, never followed.
- Runs go one at a time, a lock beside the home: the servers' file is the home's, not the run's. Waiting counts in the run's own time.
  `agy` holds the lock too, so the home stays held while any process of a run lives, whoever ended the platform's.
- **The hourly login check** (12-30, module `antigravity`, `login_check`): `agy login --status` asks Google and tells a login that is gone
  from one it can't tell about now (no network, a run holding the home), which leaves an earlier alert as it stands. It holds the home
  20 seconds at most, and repeats none of `agy`'s words, which can name the account.
- The owner's own `agy` is untouched. With no login a call is refused before it starts (by the login's file being there, never opened; `agy login --status` is a conformance check).

**A5. A run counts as done only when it says so whole**: exit 0, `status: SUCCESS`, an answer that isn't empty, no
`finished_reason` that says otherwise (a whole run gives none). What failed is read from the exit code and the fields and stderr that are `agy`'s own, never from the answer: a text
that looks like `AGY_ERROR` decides nothing. A used-up quota isn't told from another error yet (its form wasn't measured):
it fails with `agy`'s own words, and is never retried, moved to another runtime or paid with credits (`useG1Credits: false`).

**A6. Ending.** One deadline for the run. When it passes, when the call is stopped (`delegated-branches.md` W1) or when the relay goes, the
server ends the running command and its processes before anything is read back. A process that detaches is ended too when it was seen
(once a second); one that detaches and leaves the folder sooner isn't, and can do no more than its profile lets it. Each fix round is a fresh run with a fresh server.

**A7. Versions and the ports.** The vendor's release from its manifest (it names only the newest), checked against the published
digest and Google's signature on the binary, read-only in
the store, self-update off, promoted past its conformance checks; the owner's own copy updates itself and is left alone. As
for Codex, a branch call asks before each run for a recorded pass by the binary's digest and the platform's code. The adapter
gives `WORKS_IN = export` for `project-branch` only, `run_command` and `command_key` (without them the base's tests are `unrun`), usage
of failed rounds too (unknown counts said as unknown), the model that answered, and `resumable = False`.

**A8. Who gets it**: the owner's pin for one call (`llm.points.<project>/<call>: {runtime: antigravity, model?}`), as for Codex.
Nothing moves to it by default. With the pin goes `modules.antigravity: true`, the hourly login check. The tiers' defaults are set only after the comparison below.

**What isn't in it:** the session in the owner's own `agy` list. Copying a conversation's file into another home made it
appear there and go on, but no documented interface does it; it can be added as `show_session` later.

## Measured with a login (12-29, 1.6.5, the owner's plan)

1. **The login stays in files in that home** (0600). A refresh came with the comparison's first run, and the runs
   after it went on; one interrupted: *not measured*.
2. Two runs at once across a refresh: *not measured*. Nothing rests on it while runs go one at a time.
3. **The wall holds by itself.** With all of `agy`'s own tools allowed, reads outside, any shell, and writes in the user's home and the
   system's temp folder were refused; a fixed probe inside it found no program, port, host or socket but the ones named. A run needs
   `daily-cloudcode-pa.googleapis.com`, `oauth2.googleapis.com` and `www.googleapis.com`.
4. **A1's denies hold**: each is an error the model reads, and the run goes on with the platform's tools.
5. **A long command**: a tool call is cut at 3 minutes unless the server's entry says `timeoutSeconds`; with it a command of 7 min 20 s came
   back whole. A stop during one ends `agy` at once (`status: ERROR`, exit 1).
6. A used-up quota: *not measured*; `useG1Credits: false` is set.
7. The plan's models: Gemini 4 (hydrogen, helium, neon, carbon) at several efforts, and Claude's Opus and Sonnet 5.5. The stream's first
   event names the one that answers.
8. **Whether it is good enough** is step 4: the tasks of `delegated-branches.md` "Step 1", graded the same way, against Codex's numbers.
   The owner didn't trust Gemini with work where quality matters (11-09); this decides with results.

## Steps

1. Measurements 1 to 7, with scripts that become the conformance checks. **Done 12-29**, but for what is marked above.
2. The export's server, the relay, the two profiles. **Done 12-29.**
3. `bin/runtime_antigravity.py`, its conformance file; `config check` refuses it as `runtime.default` and on any other point. **Done 12-29.**
4. The comparison. **Done 12-29** (below), and the owner's pin 12-30.

## The comparison (12-29)

Three real tasks of this repo on one export each, graded by the touched modules' tests and by hidden tests written beforehand; one run
per cell, so the times are single measurements and three tasks don't tell the two apart in quality.

| Task | Antigravity, `gemini-4-neon-high` | Codex, `gpt-6.3-astra` |
|---|---|---|
| 1: a time limit for model calls (7 files) | right, 560 s | right, 111 s |
| 2: a small change (3 files) | right, 130 s | right, 27 s |
| 3: a failed recheck isn't repeated (2 files) | right, 328 s | right, 89 s |

`gemini-4-carbon-high` (12-30, the same tasks and grading, one run each) was right on all three too, in 802, 388 and 524 s.

Two hidden tests failed for both at first; both were the tests' own mistakes and were corrected. The login was refreshed during a run and
the runs after it went on, which settles that measurement. Neither the review of a diff nor a long task was compared.

## Review history

- **Round 1 (12-29), blind, Codex (astra), against the code.** Nine findings, all taken: the grading's profile isn't without a network;
  a link to the login neither reads through the wall nor survives a refresh; the backup would have taken it; the relay's own
  trust; the run server refuses an export; what commands may write; ending; the ports and the per-digest check; credits and errors read
  from the model's text.
- **Round 2 (12-29), blind, Claude and Codex (astra), the code.** Blocking, taken: a process in the wall could replace the login's home by a
  link, and the next run's wall then opened what it led to; the wall now writes the state folder alone. Also taken: all but the login is
  removed, not a list; nothing `agy` leaves running keeps the run waiting or the lock free; output has a limit; a finished run is never
  reported as not started; the denies are read from `agy`'s own events, each tool, not from its answer; the probes have positive controls.
