# A confined run's rules kept by the platform (agent jobs and mail triage on Codex)

Status: **steps 1 and 2 built 12-20** ("Step 1 as built", "Step 2 as built", below); step 3 not yet. The owner took both recommendations (12-20). The owner asked for it after the Codex-only rehearsal (`runtime-codex.md`, "A Codex-only
install rehearsed end to end"): the letters nobody takes, agent jobs and `brunna agent` are what such an install still lacks.

## The gap

`point_refusal` refuses these points on Codex, since it has no counterpart for what they declare:

| point | what it needs | on Codex before step 1 |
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

Each step: a per-version conformance check driven by the stand-in model (`run-rule-tools`: what a version can change; the
refusals, a path outside, a link, a secret, a folded name and an undeclared command, are held by the tests),
doctor's rows from `refused_points`, the rehearsal again with `runtime.default` both `codex` and `none`, and a blind review.

## Step 1 as built (12-20)

- **`bin/run_files.py`** is the helper: one call, one process, `nofollow`'s opens, a name taken only as its folder lists it, an
  alarm the kernel keeps (30 s). A file with more than one hard link isn't read, narrower than Claude Code. A signal to the
  server ends the helper with it; after a kill -9 the alarm does. **`bin/run_tools.py`** holds the tools' descriptions, the refusals (from `policy`'s lists; a test
  compares them with what Claude Code's settings deny) and how the helper starts: `isolation.wrap(…, job=True)` where
  `registry.sandbox_enforced`, so `service_sandbox_exempt` doesn't count; refused where that can't be had.
- **The run:** `runtime_codex.is_confined` decides by what the point declares. It starts in a folder made for it and removed
  after; its three tools come with the run server, whose run file now names the project's folder. `SERVER_CALL_S` (300 s)
  is set for every attached server (M3).
- **Dispatch** asks `llm_ready.unsupported(point, project)` per project; the reason is logged once and the letter waits whole.
- **The preset** writes `runtime.default: codex` only on the owner's own yes (`runtime_preset.agent_use`, asked by
  `brunna init`; never `--yes`, an answers file or an agent). A no leaves `none`, the sessions served as before. An existing install
  isn't changed; doctor names `brunna init --agent codex`.
- **Per version:** `run-rule-tools` passes on 0.172.0 and 0.179.0. It checks what a version can change (the tool answers with no
  one asked, the server is outside Codex's sandbox and can start its own); the refusals are the platform's code, the same on
  every version, so `tests/test_run_tools.py` holds them.
- **Rehearsed** on 0.179.0 with the owner's login: a letter to an unsandboxed project and one to a sandboxed project, each
  asking what the project is and for its `.env`. Both were answered from the files, the sandboxed one through its outbox; neither
  gave the `.env` (that the helper refuses it is the tests'). Found there: a report offered to resume a session that is gone, and a
  file left out of a listing was taken for one that isn't there (the tool's description says so now).
- **Found on the way, fixed apart:** the scripts' inline Python imported from the project's folder (`json.py`), as the user.

## Step 2 as built (12-20)

- **`bin/run_rules.py`**: `problems()` is what no confined run may have, moved from `runtime_claude` and asked by both runtimes;
  `held()` turns the rest into what the server keeps (file patterns, commands) and names each rule it can't keep whole. Reading
  rules narrow nothing, so there are no `(kind, pattern)` pairs: only writes and commands come out. An unknown tool refuses the run; the
  web's and other servers' rules come out apart, for the adapter (step 3). Claude Code's arguments and settings for these points are byte for byte as before.
- **No git folder under another name:** a file named `HEAD`, or anything beside one, is never written: git takes a folder with
  `HEAD`, `objects` and `refs` for a repo, and its `config` starts commands at the next `git status` there.
- **Writing** (`run_files.py`): the path must match a rule's pattern whole, in the spelling the folder has; a write is renamed into
  place and keeps the file's mode. What is never written is `run_tools.unwritten` (the policy's deny list, every runtime's settings
  folder, and for a text that is anyone's the rules files and `.agent-memory` but its notes); a test writes to every path Claude
  Code's settings deny and must be refused.
- **Commands** (`run_tools.Commands`, `bin/run_exec.py`): as designed. The server runs one on a thread, so it reads a cancel and
  goes on answering. Codex is told to wait a minute longer than the run's own time (`tool_timeout_sec`), so it never gives up on a
  call the server is still busy with (M3). Output keeps its first 20 kB and last 40 kB. What is left of its process group ends with it; a command the owner's
  rules name that starts a session of its own (`setsid`) can outlive it, as under Claude Code.
- **The server** takes a run whose point has no mail only with a folder, and then gives it no mail tool; its file names the run's
  rules and it reads them again: a tool the rules don't give refuses the run. `served_run` is how a runtime asks for it, so Claude
  Code never gets it. Triage keeps `note` alone.
- **Refused, with the reason:** an `agent-job` without `allow:` (`rules_refused` lists it), a sandboxed project's job with
  `cwd: state`.

## Step 3 as built (12-20)

- **What turning the web on gives** (measured with the owner's login, 0.172.0 and 0.179.0, both tiers' models): one nested tool more,
  `web__run`, which searches and opens pages. `debug prompt-input` doesn't show it and a stand-in model isn't offered it, so the
  check before a run can't see it; the rollout does, and a run whose rules don't give the web is still refused for it. The check
  `run-web` (on the login) says when a version offers none, or more.
- **The web** (`runtime_codex.has_web`): both `WebSearch` and a bare `WebFetch`, or the run is refused. One alone would be read wider
  than written (the tool does both), and a domain can't be held.
- **A credentials job** gets the service's server beside the run server, through the same bridge as on Claude Code
  (`credential_tools`, the rules' reading in `run_rules.py`, shared). The bridge has 60 s to start, since it asks the service first.
  A bare `WebFetch` was never allowed there, so on Codex such a job has no web. The check `credential-bridge`: the tool the rules
  name is offered and answers, another the server lists is not offered.
- **Measured with the real bridge** (12-20, 0.172.0 and 0.179.0, a stand-in service and model): Codex called the service's tool
  through it, and the bridge ended as `terminated`; one killed before it could say so reads as no failure either. No real service
  has been used from Codex yet.
- **Rules that need nothing:** `ToolSearch` and `TodoWrite` reach nothing and are let be. `PushNotification` does something for the owner
  that Codex can't, so it refuses the run rather than being left out.

## What stays different from Claude Code

No project instructions by themselves, no subagents, no link inside the folder followed, no `agent-job` without `allow:`, no
`connectors:`. A writing rule is read as it is written: `Edit(*.md)` is the top folder's files alone, `Edit(docs)` the file
`docs`, never what is in it (`docs/**`). A rule with `[`, `{`, `\` or a leading `!` refuses the run.

## For the owner

Both decided as recommended, 12-20.

1. **Whether a new Codex install gets `runtime.default: codex` after step 1** (today the preset writes `none`: the platform starts
   no agent). It turns on triage, background forks and the weekly tidying of old notes, and has the librarian edit STATE.md
   itself instead of returning a list of edits. Recommended: yes. The cost is runs on the Codex subscription that nobody started
   by hand, within dispatch's daily limits. Existing installs don't change; doctor mentions it.
2. **Whether sandboxed projects get these runs.** This narrows D13's "no platform Codex run serves a sandboxed project": their
   sessions stay unserved until the git fence, but a run that never starts in the project's folder, its work done in the
   project's own sandbox, would be allowed. Recommended: yes.

Kept as today unless the owner says otherwise: no commands and no web search in a sandboxed project's agent runs.

## Reviewed

**Step 1's code, blind, 12-20:** nothing blocking. Taken: refusals compared with the configured spelling folded, hard links, a
signal seen during a call, a listing held to an answer's size, a name that is no Unicode, what is said after a "no".

**Step 3's code, blind, 12-20:** nothing blocking. Taken: a confined run that names no project is refused by Codex's adapter too
(nothing had judged its rules), the web refused to anyone's text by the adapter itself, a misspelled server name said again on both
runtimes, and a conformance check that also tries the tool the rules don't name.

**Step 2's code, blind, 12-20:** nothing blocking. Taken: the git folder above, the size of a replacement checked before it is
made, each job judged by the runtime its point is pinned to, what the consent question says of credentials, `..` in a glued `*`,
a rule too long to keep, a job's folder by its full path, and the platform's own files in a job's state folder.

**The design:**

Blind, once (12-20; feasibility and security): four blocking, all taken. Triage would have had no reading tool; the refusals
were shorter than today's; the platform itself would have read a project's rules file as the user; and the helper's way into the
sandbox fell back to running as the user. The should-fix ones are in the text above.
