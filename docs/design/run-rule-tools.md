# A confined run's rules kept by the platform (agent jobs and mail triage on Codex)

Status: design, 12-20, not built. The owner asked for it after the Codex-only rehearsal (`runtime-codex.md`, "A Codex-only
install rehearsed end to end"): the letters nobody takes, agent jobs and `brunna agent` are what such an install still lacks.

## The gap

`point_refusal` refuses these points on Codex, since it has no counterpart for what they declare:

| point | what it needs | on Codex today |
|---|---|---|
| `mailbox-escalation` (triage) | read the project, write its notes, the mail tools | the mail tools work (a fork has them); no reading without a shell |
| `agent-job-confined`, `agent-job-event` | the job's `allow:` rules | no per-rule permission at all |
| `project-agent` (`brunna agent`) | the call's `allow:` rules | the same |
| `agent-job` (no `allow:`) | the project's saved permissions | none, and stays so (below) |

What real jobs declare: reading and searching under named folders, editing named files, a few fixed commands
(`Bash(.venv/bin/python tools/x.py)`, `Bash(git log *)`), `WebSearch` / `WebFetch`, and a service's tools through the
platform's credentials.

Two facts decide the shape. **Codex's shell can't be the answer**: a profile holds paths, not commands, and under it the login
keychain still answered (r4, finding 3), so a run whose text is someone else's gets no shell. **Codex runs git as the user in
the folder it starts in** (B1, still so on 0.179), so no run may start in a sandboxed project's folder.

## The decision

The platform's run server (`bin/mcp_server.py` with a run file, `confined-mail-tools.md`) also carries the run's file tools
and commands, and it, not the runtime, keeps the rules. The model proposes a call; the platform checks it against `allow:` and
does it. This works for any agent that takes an MCP server, so it is a platform feature, not a Codex one; Claude Code keeps its
own permission rules, which are already checked each version.

1. **Codex starts in an empty folder of the platform's**, never the project's: no repo, no `AGENTS.md`, no `.codex/` there. Its
   profile reads that folder only and writes nothing, its shell is off, its network is off. B1 has nothing to act on, so
   **sandboxed projects' triage, jobs and calls can run too**, which a fork can't.
2. **The tools**, attached only where a rule asks for them: `read_file`, `find_files`, `search_files`, `edit_file`,
   `write_file`, `run_command`. Each names paths relative to the project's folder. Their descriptions list the run's rules, so
   the model needn't guess; a refusal says which rule was missing.
3. **The work is done by a helper process as the project**, not by the server: a sandboxed project's under its own sandbox
   (`isolation.run_as_project`), any other's as the user in the fixed environment a command job gets. So a sandboxed project's
   run can reach no more than its own jobs, whatever a rule or a bug in the matcher allows.

### The rules, in one neutral form

`allow:` is written in Claude Code's words today. A neutral module (`bin/run_rules.py`) parses each rule into `(kind, pattern)`;
kinds are `read`, `search`, `edit`, `write`, `command`, `web`, `tool`. The syntax belongs to the registry's contract, so the
module holds no runtime's name. **A rule it can't read whole refuses the run before it starts**, with the rule named; never
skipped, never read more widely. The globs are matched by one function with a table of cases, run also against Claude Code's
own answers where they can be had, since the same entry must mean the same on both.

### Files

- A path is opened component by component from a descriptor of the project's folder, following no link, and judged on what was
  opened. A link inside the folder is refused even when it leads back inside (Claude Code's `_linked_rules` allows some; said
  in the docs). Writing goes to a new file renamed over the old one, refused when the target isn't a plain file.
- Refused whatever the rules say, as in every confined run: the project's declared secrets; with text that is anyone's, the
  conventional credential names; for writing, `.git`, every runtime's settings folders and rules-file names, and the platform's
  run folders. The lists are `policy.py`'s, the ones the two adapters already use.
- `search_files` and `find_files` skip what `read_file` would refuse, and say how many were skipped. Results are cut at a size
  and say so.

### Commands

- `run_command` takes a list of words, never a line: no shell, no substitution, no redirection. A rule without `*` matches
  exactly its words; a trailing ` *` matches any further words, a trailing `*` glued to the last word any suffix of it, then
  further words. Any other `*` refuses the run.
- The wildcard is the project's own grant, as today: `git log *` admits `--output=<file>`. So a run whose text is anyone's (an
  event job, triage) has no commands at all, the rule that already holds (`confined-mail-tools.md`, M6).
- A time limit, the output cut at a size, the process group ended with the run.

### The web, a service's tools, a job without rules

- `WebSearch` with a bare `WebFetch` turns Codex's own web search on (`web_search`, off in every other run), which opens pages
  too (M2). `WebFetch(domain:…)` can't be held by it, so it refuses the run. Not for a run whose text is anyone's.
- A credentials job (`credentials:`) attaches the service's server through the platform's own grants as now, with
  `enabled_tools` from the rules. Last step; `connectors: true` (claude.ai's) stays on Claude Code.
- `agent-job` without `allow:` stays refused on Codex: there is nothing to hold it to. The registry's check says so and names
  the fix: declare `allow:`.

## What stays different from Claude Code

The model gets no project instructions by itself: the platform puts the project's rules file and STATE.md in the prompt of
triage and jobs, marked as the project's text. No `Glob`/`Grep` speed of a native tool. No subagents.

## Measured 12-20 (0.172.0 and 0.179.0, a stand-in model and a stand-in server; M2 on 0.179.0 with the owner's login)

- **M1, yes:** a run started in an empty folder, no shell, called each tool of the attached server without asking, and the
  server read a file of another folder for it.
- **M2, it opens pages:** with `web_search = "live"` and no shell, the model opened two addresses it was given
  (`open_page`), not only searched. So it covers a bare `WebFetch`, and an address can carry data out: never in a run whose
  text is anyone's. Where the request is made from wasn't measured.
- **M3, ours to set:** `mcp_servers.<id>.tool_timeout_sec` is honoured (a 6 s call failed at 2, passed at 20). The default read
  in 0.172 is 300 s. A server that is still busy with a call that timed out holds up the next one.
- **M4, outside:** Codex starts the server outside its own sandbox: it wrote outside the run's folder and started
  `sandbox-exec` itself. Its environment is the one given plus HOME, PATH, LANG and TMPDIR.

## Steps

1. `run_rules.py`, the helper and the file tools, with their tests; then triage on Codex (`mailbox-escalation`): reading, notes,
   mail. An install on Codex alone then answers letters.
2. `run_command`, and `agent-job-confined` / `agent-job-event` / `project-agent`.
3. The web, then credentials jobs.

Each step: a per-version conformance check driven by the stand-in (`run-rule-tools`: each tool works inside its rule; a path
outside, a link, a secret and an undeclared command are refused), doctor's rows from `refused_points`, the rehearsal again,
and a blind review before merge.

## For the owner

1. **Whether the Codex preset writes `runtime.default: codex` after step 1** (today `none`: no platform agent runs at all, and
   consolidation is off). Recommended: yes, from step 1 on. The cost is runs on the Codex subscription that nobody started by
   hand; the daily limits on dispatch stay as they are. Only new installs change; an existing one is asked by doctor.
2. **Whether sandboxed projects get these runs** (point 1 above makes it possible; today a sandboxed project's Codex sessions
   aren't served until the git fence). Recommended: yes, since the run never starts in the project's folder and its work is done
   in the project's own sandbox.
