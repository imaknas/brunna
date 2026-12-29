# Antigravity CLI (`agy`) as a runtime: branch calls first

Status: **designed 12-29 and reviewed once, not built.** Waits for the measurements that need a login ("What has to be measured").

The owner has the subscription and asked (12-29) for delegation to `agy`, next to Codex. `direction.md` has the order
(item 4) and Google's terms: running the unmodified `agy -p` from another harness is permitted; carrying its OAuth token into
other software, sharing one entitlement and using it as a raw model proxy aren't.

**Scope of version 1:** the point `project-branch` (`delegated-branches.md`), macOS. No judgment points, no sessions the
owner opens, no mailbox. The chain, the export, the grading, the review and the commit are the platform's already; the
runtime gives only "one agent run on this export with this brief".

## Measured (12-29, 1.6.5, a scratch home, the documented API-key mode against a stand-in model)

A personal login may differ; what follows from that is in the last section.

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
  through, so this is a variant of it, not the same. It writes the export and the temp folder beside it, `.git*` denied in the export as
  in D2, so a formatter or a generator works.
- The edit tools keep the same denies, and D3 reads the result back as for Codex: nothing about what is taken changes.

**A3. A wall around `agy` itself**, since the denies of A1 are its own to keep: a deny-default profile that reads the system, its
binary and its home, writes its home except the settings, and reaches only the hosts the measurements name, through the platform's
allowlisting proxy. It can't read the export, the user's home or the repo.
- `sandbox-exec` can't be nested, so the server isn't its child. `agy` starts **a relay** that copies bytes between stdio and one socket,
  and the server is at the other end, outside, serving that one run.
- The relay shares `agy`'s wall, the login in it, so nothing about it can be chosen from inside: the platform's Python in isolated mode, a
  script `agy` can't write, no argument from the model, one socket made for the run in a folder of its own, messages of bounded
  size. It names no project, folder or tool: the server knows them.
- The profile lets `agy` start only itself and the relay.

**A4. A login of the platform's own, in one home every run uses.** The owner signs in once with the unmodified `agy login`, `HOME`
being a folder of the platform's under the secrets' `credentials/`, which the backup leaves out. Runs use that home itself, so a
token is refreshed by the vendor's own code in the place it expects: no link, no copy, and the platform never opens it.
- It holds nothing personal. Its settings are written by the platform before a run and not writable in one; a run's conversation is
  removed after it.
- Runs go one at a time until measurement 2 shows that two are safe.
- The owner's own `agy` is untouched. With no login a call is refused before it starts (`agy login --status` there).

**A5. A run counts as done only when it says so whole**: exit 0, `status: SUCCESS`, an answer that isn't empty, a normal
`finished_reason`. What failed is read from the exit code and the fields and stderr that are `agy`'s own, never from the answer: a text
that looks like `AGY_ERROR` decides nothing. A used-up quota is said as such, never retried, moved to another runtime or paid
with credits (`useG1Credits: false`).

**A6. Ending.** One deadline for the run. When it passes, when the call is stopped (`delegated-branches.md` W1) or when the relay goes, the
server ends the running command and its processes before anything is read back. Each fix round is a fresh run with a fresh server.

**A7. Versions and the ports.** The vendor's release from its manifest, checked against the published digest, read-only in
the store, self-update off, promoted past its conformance checks; the owner's own copy updates itself and is left alone. As
for Codex, a branch call asks before each run for a recorded pass by the binary's digest and the platform's code. The adapter
gives `WORKS_IN = export` for `project-branch` only, `run_command` and `command_key` (without them the base's tests are `unrun`), usage
of failed rounds too (unknown counts said as unknown), the model that answered, and `resumable = False`.

**A8. Who gets it**: the owner's pin for one call (`llm.points.<project>/<call>: {runtime: antigravity, model?}`), as for Codex.
Nothing moves to it by default. The tiers' defaults are set only after the comparison below.

**What isn't in it:** the session in the owner's own `agy` list. Copying a conversation's file into another home made it
appear there and go on, but no documented interface does it; it can be added as `show_session` later.

## What has to be measured, once signed in

1. The login in that home: whether it stays in a file there, and holds across a forced refresh, one interrupted too.
2. Two runs at once across a refresh.
3. The hosts and system services a run needs under A3's profile, and whether it can start anything but the relay.
4. That A1's denies hold on a personal account, whose default mode differs, and that a run meets `deny`, not `ask`.
5. The relay and the server in a real run: a long command, a stop during one.
6. A used-up quota: an error or waiting, what tells it apart, and that no credits are spent.
7. `agy models` for this plan.
8. **Whether it is good enough**: the tasks of `delegated-branches.md` "Step 1", graded the same way, against Codex's numbers.
   The owner didn't trust Gemini with work where quality matters (11-09); this decides with results.

3 or 4 failing overturns the design: then `agy` stays with `runtime_command`, in the throwaway copy.

## Steps

1. Measurements 1 to 7, with scripts that become the conformance checks.
2. The export's server, the relay, the two profiles; blind review.
3. `bin/runtime_antigravity.py`, its conformance file, doctor's rows; blind review.
4. Measurement 8, then the owner pins a call.

## Review history

- **Round 1 (12-29), blind, Codex (astra), against the code.** Nine findings, all taken: the grading's profile isn't without a network;
  a link to the login neither reads through the wall nor survives a refresh; the backup would have taken it; the relay's own
  trust; the run server refuses an export; what commands may write; ending; the ports and the per-digest check; credits and errors read
  from the model's text.
