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
and commands, and it, not the runtime, keeps the rules. The model proposes a call; the platform checks it and does it. This
works for any agent that takes an MCP server. Claude Code keeps its own permission rules, checked for each version.

1. **Codex starts in an empty folder of its own under `hubconf.private_tmp()`**, as a completion does (`.state` won't do: it is
   inside the hub's repo). No repo, no `AGENTS.md`, no `.codex/`; the shell off, the network off, nothing to write. B1 has
   nothing to act on, so a sandboxed project's run needn't be refused for it.
2. **The tools:** `read_file`, `find_files`, `search_files` in every such run, over its folder less what is always refused, as
   reading is in a confined Claude Code run (a `Read(./x/**)` rule narrows nothing there either); `edit_file` and `write_file`
   where an `Edit` or `Write` rule names the path (either rule gives both, as there); `run_command` where a `Bash` rule does.
   The descriptions list the run's rules, and a refusal names what was missing.
3. **A helper process does the work as the project**: where `registry.sandbox_enforced`, through `isolation.wrap(project, folder,
   argv, job=True)`, the confinement of the project's own jobs; where that can't be had, the run is refused. The services'
   exemption (`service_sandbox_exempt`) doesn't count, as for every agent run. Any other project's helper runs as the user.
   The helper keeps the rules too: the sandbox is the second wall, not the first.
4. **The run's folder** is in its run file, and paths are relative to it: the workspace, the runtime folder, or a job's state
   folder (`cwd: state`). A sandboxed project's sandbox can't read `.state`, so its `cwd: state` agent job is refused on Codex.

### The rules, in one neutral form

`bin/run_rules.py` parses each `allow:` rule into `(kind, pattern)`; kinds are `read`, `write`, `command`, `web`, `tool`. A rule it
can't read whole refuses the run before it starts, with the rule named; it is never skipped nor read more widely. The checks
`runtime_claude.rules_problems` makes today move there and hold for both runtimes: no path outside the folder, no `.git` or
`.hub-run`, no rule naming the platform's command line or its server, and for a sandboxed project or a text that is anyone's
only reading, editing and `WebFetch` to the project's own domains. One table of cases runs through the matcher, spellings
included.

### Files

- Opened with `bin/nofollow.py`: each component from a descriptor of the one above, no link followed, a write renamed into
  place; more than one hard link refuses a write. A link inside the folder is refused even when it leads back inside, which is
  narrower than Claude Code.
- **Always refused, one neutral list** (`policy.py`; the adapters' own lists come from it too, so they can't drift): the
  project's declared secrets; `.git` and `.hub-run`, read and write; another project's folder nested in this one; for the hub's own
  runs `.state` and `.logs` except the run's own folder (`run_state_denied`); writing any runtime's settings folder. Where the
  text is anyone's, also the conventional credential names, and writing a rules-file name or anything in `.agent-memory` but its
  notes (`instructions_denied`: STATE.md's to-dos are sent to the owner every night). Names are compared in every spelling the
  volume folds to one (`_folds`: `.GIT`, the long s), and new files by the same rule.
- `find_files` and `search_files` skip what `read_file` would refuse. Results are cut at a size and say so.

### Commands

- `run_command` takes a list of words, never a line: no shell, no substitution, no redirection. A rule without `*` matches
  exactly its words; ` *` or `:*` at the end (the same thing) any further words; a `*` glued to the last word any rest of that
  word and further words. Any other `*` refuses the run.
- The wildcard is the project's own grant, as today (`git log *` admits `--output=<file>`). A run whose text is anyone's, and a
  sandboxed project's, has no commands, as today.
- Its environment is written out, not inherited: PATH, HOME, LANG, TMPDIR, the run's confinement marks (`CONFINED`,
  `HUB_LLM_POINT`: `hubbus` refuses by them) and the event chain; none of the login shell's variables.
- It runs off the server's main loop, so a cancel is seen. Codex ends its server 0.9 s after asking, so the helper, not the
  server, owns the command's process group and ends it when its pipe to the server closes. The time limit is the run's.

### The web, a service's tools, a job without rules

- `WebSearch` with a bare `WebFetch` turns Codex's own web search on (`web_search`, off in every other run), which opens pages
  too (M2). `WebFetch(domain:…)` can't be held by it and refuses the run. Never for a run whose text is anyone's nor a sandboxed
  project's.
- A credentials job (`credentials:`) attaches the service's server through the platform's grants as now, its tools from the
  rules. `connectors: true` (claude.ai's) stays on Claude Code.
- `agent-job` without `allow:` stays refused on Codex: there is nothing to hold it to. The registry's check says so and names
  the fix: declare `allow:`.

### What else changes

- `llm.py` attaches the run server for these runs, not only where `mail: tools`, and `mcp_server.Run` accepts them;
  `project-agent` keeps `tool_servers: none` for every server but the platform's.
- `runtime_codex`: `point_refusal` admits the points by declaration; `_agent_plan` takes the empty folder and never turns the shell
  on for `tools:`; `rules_problems` is the neutral one; `run_args`, `shape_problems` and `rollout_problems` learn a run with the web.
- `hubbus dispatch` asks **per project** before it claims a letter's one triage: a sandboxed project on a machine that can't
  sandbox keeps its letters for a session.
- Triage adds no project text to its prompt: the prompt already has it read the rules file and STATE.md, now through the helper
  (the platform reading them as the user would follow a planted link). It writes notes with `note` alone, so it needs no edit
  tool. A job's prompt is the project's own; one that needs the rules file says so.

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

1. **Triage on Codex** (`mailbox-escalation`): the neutral refusals, the helper, the three reading tools, the per-project question
   in dispatch. An install on Codex alone then answers letters.
2. **Jobs and calls** (`agent-job-confined`, `agent-job-event`, `project-agent`): `run_rules.py`, the edit tools, `run_command`.
3. **The web, then credentials jobs.**

Each step: a per-version conformance check driven by the stand-in model (`run-rule-tools`: each tool works inside its rule; a
path outside, a link, a secret, a folded name and an undeclared command are refused; the server is outside Codex's sandbox),
doctor's rows from `refused_points`, the rehearsal again with `runtime.default` both `codex` and `none`, and a blind review.

## What stays different from Claude Code

No project instructions by themselves, no subagents, no link inside the folder followed, no `agent-job` without `allow:`, no
`connectors:`.

## For the owner

1. **Whether a new Codex install gets `runtime.default: codex` after step 1** (today the preset writes `none`: the platform starts
   no agent). It turns on triage, background forks and the weekly tidying of old notes, and has the librarian edit STATE.md
   itself instead of returning a list of edits. Recommended: yes. The cost is runs on the Codex subscription that nobody started
   by hand, within dispatch's daily limits. Existing installs don't change; doctor mentions it.
2. **Whether sandboxed projects get these runs.** This narrows D13's "no platform Codex run serves a sandboxed project": their
   sessions stay unserved until the git fence, but a run that never starts in the project's folder, its work done in the
   project's own sandbox, would be allowed. Recommended: yes.

Kept as today unless the owner says otherwise: no commands and no web search in a sandboxed project's agent runs.

## Reviewed

Blind, once (12-20; feasibility and security): four blocking, all taken. Triage would have had no reading tool; the refusals
were shorter than today's; the platform itself would have read a project's rules file as the user; and the helper's way into the
sandbox fell back to running as the user. The should-fix ones are in the text above.
