# Writing a service for brunna

> **Draft.** The manifest format below is fixed (version 1) and can be checked today. A user can install a service,
> run its CLI, get its new releases, and call its tools from the sessions of their other projects (unsandboxed ones
> so far). Calls from sandboxed projects and from scripts are designed but not built yet
> ([docs/design/service-ecosystem.md](design/service-ecosystem.md), steps 3b to 7). This page grows as they land.

A brunna service is an ordinary repository with three things:

1. **a CLI**, for scripts, whose `--help` lists its commands;
2. **an MCP server on stdio**, for agents, whose tool list is its interface;
3. **`brunna-service.yaml`** at the repository's root: what it offers and what it asks for.

The first two work without brunna, in any MCP client. The manifest is what lets brunna run the service, wire it into
the user's other projects, and give it what it asks for.

## What brunna will give a service

- somewhere to run: kept running, restarted, updated from your release tags;
- the user's models through `brunna complete <name>` at a tier, so you need no API key of your own when any good
  model will do;
- a sandbox for files: your code can't read the user's projects, credentials or the platform's state, which is why
  users can install it, and a network that reaches only the hosts you list, which are shown to the user;
- your declared credentials checked and your declared data backed up;
- every project on the machine that the user lets use your service sees its tools;
- through Principal Handoff, a way to ask the user a question or give them a task, shown in whatever assistant they
  use.

## The manifest

```yaml
v: 1                      # the manifest format
name: example-review      # lowercase letters, digits and -, 2 to 48 characters
what: "Ask several providers' models the same question and run blind reviews"
interface: 2              # your interface's major version: raise it when a change breaks callers
setup:                    # run in your folder after install and each update, in order
- uv sync --frozen
- npm ci --ignore-scripts
cli: {run: uv run review}
mcp: {run: uv run review-mcp}
models:                   # model calls through the platform, by name; the platform picks the model for the tier
  judge: {tier: strong}   # fast | standard | strong
secrets:                  # what the user provides, as environment variables; never the values
- name: OPENAI_API_KEY
  what: "OpenAI models"
  how: "make a key at the provider's API keys page"
  optional: true          # the service starts without it
network: [api.openai.com, api.anthropic.com]   # the hosts it reaches
data:                     # what it keeps, relative to its state folder; backed up unless backup: false
- {path: results, what: "review results"}
- {path: cache, what: "downloaded model lists", backup: false, why: "fetched again from the providers"}
principal: false          # reserved: asking the user itself (not used yet)
```

Everything in it must be true on every machine: no path of yours, no port, no key, no list of who uses it. What the
user decides on their machine (what is granted, who may call) lives in their own configuration, never in your repo.

Rules beyond the shape:

- `cli` and `mcp` are both required.
- `data` paths are relative to the state folder brunna gives the service: no leading `/` or `~`, no `..`, no glob
  characters, no entry inside another (compared case-insensitively), and nothing under `.brunna/`, which is the
  platform's.
- Secret names are environment variable names, each once, and none the platform or a process relies on: nothing
  starting with `BRUNNA_`, `AGENTHUB_`, `LD_`, `DYLD_`, `PYTHON`, `NODE_`, `UV_`, `NPM_`, `PIP_`, `GIT_`, `SSH_`, `LC_`,
  `XDG_`, `PERL5`, `RUBY`, `CARGO_`, `RUSTUP_`, `BUN_` or `DENO_`, and not `PATH`, `HOME`, `TMPDIR`, `LANG`, `TZ`, the
  Java options, the proxy or CA variables and the like.
- `backup: false` needs a `why`.
- Duplicate keys and merge keys (`<<`) in the YAML are refused.

The schema is [contracts/service-manifest.v1.schema.json](../contracts/service-manifest.v1.schema.json).

### Bringing in data kept before (`v: 2`)

A user who ran your service on its own, before installing it through brunna, has data your installed copy can't see.
Declare an import and they can bring it in:

```yaml
v: 2
import:
  run: uv run review import-data --yes --format json   # the copy's path is added as its last argument
  what: "the conversations, votes and saved cases from a copy used on its own"
```

`brunna service import <name> <folder>`, at the user's terminal, checks the folder they name, shows what it holds and
asks; copies it (links, `.git`, files that look like credentials left out) to a folder your code can only read; then runs
your `import.run` in your sandbox with that folder's path last, `BRUNNA_SERVICE_STATE` as usual, **no network and no
secrets**, for at most 30 minutes, and removes the copy after. Your import:

- reads only the folder it is given, and writes what it keeps into `BRUNNA_SERVICE_STATE`;
- takes no prompt (the user was asked: put your own `--yes` in `run`), and says what it did;
- is safe to run again (the same rows not added twice, or refused when the state already holds data), and safe beside
  other calls: your MCP servers keep running during an import, so write to a temporary file and rename, and refuse
  writes while you import (a marker file beside the database, for one);
- is never undone by the platform: a failure may leave the state half merged.

The schema is [contracts/service-manifest.v2.schema.json](../contracts/service-manifest.v2.schema.json); a brunna that
reads only v1 refuses a `v: 2` manifest, so keep `v: 1` until you need `import`.

### Taking a new version up without a restart (`v: 3`)

Each session that uses your service starts its own MCP server and keeps it until the session ends, often a day. Declare
drain and a session already open moves to your new version when it is installed (a project's own service: when its
HEAD moves):

```yaml
v: 3
drain: true
```

brunna then starts a server at the new version beside the old one, sends new calls to it, and tells the old one, on its
stdin, the notification `notifications/brunna/drain` with params `{"v": 1}` (this name and version are part of the
contract). On it your server:

- takes no new long work, finishes what it holds, and exits by itself; exiting at once is allowed (calls still out to
  it then fail as "its server has stopped", not retried);
- is stopped by brunna after 2 hours if it hasn't exited; and like any server, when the session ends;
- runs beside your new version on the same state until then: several of your servers always share it (one per
  session), and during a drain two versions do, so a new version must leave the state usable by the one before (no
  migration that breaks it while an older server runs), and a job one server started must be answerable by another
  (keep jobs where every server reads them, with a heartbeat that tells a lost one).

A server that declares drain is also sent the notice when its session hasn't called it for 30 minutes, so that open
sessions don't each keep an idle one; it has the same 2 hours to finish what it holds, and the session's next call
starts a new server, which must answer for jobs the last one started. A service without `drain` keeps its server until the session
ends.

The drain your *running* version's manifest declares decides: an older version that never declared it is never sent
the notice. `brunna service check` sends it to an idle server, which must exit within 30 seconds. A brunna before
v0.27.0 refuses a `v: 3` manifest. The schema is
[contracts/service-manifest.v3.schema.json](../contracts/service-manifest.v3.schema.json).

### Your own project's service on your own machine

A registered project's own service runs from the project's live folder. When a merge changes its packages, the platform
can run `setup` first: set `copies: true` on the service's `provides` item in the registry entry, and each version of the
main branch is prepared in a copy of its own (exported, `setup` run, the server started once) and served only when all
that passed; until then, and when it fails, the version before goes on. Before you set it:

- find everything outside git (settings, `.env`, databases, uploads) through `BRUNNA_SERVICE_FOLDER`, the project's live
  folder, and fall back to your own folder when it isn't set;
- write nothing next to your code: a copy's code is read-only, and the copy goes when newer ones have taken its place;
- `setup` needs no key and asks nothing; name the project in `brunna send --from`, since a copy is no project's folder.

`brunna service prepare <name>` prepares the merged version now; `--again` makes a new copy, of a failed version or
of the one served (when an interpreter it uses was removed, for one). A new version is started against your live data
before it serves, so starting must leave the data usable by the version before; submodules aren't in a copy.

## Start and check

```bash
brunna service init           # a starting brunna-service.yaml in this repository
brunna service check          # this repository at its last commit, tried in a throwaway instance
brunna service check https://github.com/you/your-service.git --ref v1.0.0
```

`check` installs the service into a throwaway instance of its own (your real one isn't touched), runs its setup in
its sandbox, then checks that its CLI answers `--help`, that its MCP server answers within 20 seconds, and that every
tool's name, description and schema are ones brunna serves. Commit the manifest first: a folder is checked at its last
commit. When it passes, tag a release, add the GitHub topic `brunna-service`, and open a pull request adding it to
`catalog/services.yaml` ([docs/services.md](services.md) says what a listing needs). A passing check says it works,
not that it is safe; once listed, it is checked again every week, and a listing whose repository is renamed or
transferred keeps its GitHub id while one registered anew under the old name doesn't (recreate a repository, if you
must, before it is listed).

## Where it runs

`brunna service add <url> [--ref <tag|branch|commit>]` fetches your repository (nothing from it runs as the user),
checks the manifest, shows the user what it asks for, asks the user for each required secret, checks out the code and
runs `setup` in a sandbox. Then `brunna service run <name> -- <args>` runs `cli.run` with those arguments.

Your code runs in a sandbox made for a stranger's code: it reads only the system's own folders, `uv` and `node`, and
its own folders; it writes only its own folders; it can't use unix sockets (but the system's name resolver) or listen
on a port. Its environment is built from nothing:

| variable | what |
|---|---|
| `BRUNNA_SERVICE_STATE` | your state folder: the only place you write what you keep; `data` paths are relative to it |
| `HOME` | `<state>/home` at run time, `<cache>/home` in setup |
| `XDG_CACHE_HOME`, `UV_CACHE_DIR`, `npm_config_cache`, … | your cache folder (not backed up); downloads go here (Hugging Face follows `XDG_CACHE_HOME`) |
| `TMPDIR` | a temp folder of your own |
| `BRUNNA_CALLER` | who called: the calling project's name, or `owner` from the user's terminal; a stable part of the interface |
| `BRUNNA_CALLER_FOLDER` | the calling project's registered folder, absolute, links resolved; absent when the caller is `owner` or has none |
| `BRUNNA_CALLER_SESSION` | CLI runs only: the session that called, when the platform knows it ("Which session is calling" below); an MCP server gets it with each call instead |
| each granted secret | by its name, if the user set it |
| `PATH`, `LANG` | `uv`, `node`, `/usr/bin`, `/bin` |

- Your code folder is read-only at run time (and nothing setup started in the background outlives it): no `.env`
  beside the code, no writing a config file there. Your folders themselves can't be removed or replaced.
- In setup, the code folder and the cache are writable and the state folder isn't; no secrets are given.
- Your code folder is read-only when your service runs, so Python can't write its compiled files then: compile them in
  setup (`uv sync --frozen --compile-bytecode`), or every start compiles again (a server that took 6 s to load took
  over the 20 s brunna gives it to list its tools, on a busy machine).
- On macOS, setup has no `git` or compilers (the Command Line Tools aren't readable inside): install from wheels
  (`uv sync --frozen --no-build`, or a pure-Python project), never from a git dependency.
- On Linux there is no `/dev/shm`, so Python's `multiprocessing` locks don't work; Linux also can't stop your code
  from writing a `.git` folder in its own folders, which macOS refuses.
- **Network.** Your service reaches only the hosts in `network`, through the platform's proxy: `HTTPS_PROXY`
  and the like are set for you (and `NODE_USE_ENV_PROXY=1` for Node), names are resolved by the proxy, only HTTPS on
  443 to a public address, and the TLS server name must be the host asked for. List every host you reach, redirects
  and download CDNs included (a Hugging Face model download goes to more than `huggingface.co`). Setup reaches the
  package registries and your `network`. No DNS, UDP or listening socket: a client that
  resolves names itself instead of handing them to the proxy can't connect. On Linux a process that makes itself
  non-dumpable has no network.

## How projects call it

A project whose registry entry has `consumes: [{contract: service, from: <your service>, v: <interface major>}]` sees
your MCP tools in its agent sessions, through the platform's own MCP server, as `<service>__<tool>`. Keep tool names
short: the whole name the client sees (`mcp__brunna__<service>__<tool>`) must fit in 64 characters, of letters,
digits, `_` and `-`. Your server is started once per session (start fast: it has 20 seconds to answer its first
request and `tools/list`), as your service, with `BRUNNA_CALLER` the calling project. Both eras of MCP are served:
the first request your server gets is `server/discover`. Answer it with a `DiscoverResult` naming 2026-07-28 and
every request after it comes in that era (with the per-request `_meta`, no `initialize`); answer it with an error
(`-32601`, as the SDKs do for a method they don't know) and the platform goes on with `initialize` at 2025-06-18 on
the same connection. A server that exits on it is started again in the legacy era; one that answers nothing within the
20 seconds is started again too and never sent `initialize` on the connection that read the probe, so it costs those
20 seconds at every start. What it answered is remembered per version of your service. Requests your server makes to
the client (sampling, elicitation; in the 2026-07-28 era an `input_required` with `inputRequests`) aren't supported:
the call ends as an error saying so (an `input_required` with only `requestState` is sent again with it, three times
at most); a call has 15 minutes, or, once it goes on as a task, two hours.

Long calls (step 13b of docs/design/service-ecosystem.md). A call still running after 290 seconds is answered to the
client as a task, while your server goes on with it; so a long job needs nothing from you. To serve tasks yourself (the
2026-07-28 MCP Tasks extension, `io.modelcontextprotocol/tasks`), declare it in your `DiscoverResult`'s
`capabilities.extensions`, and declare `drain: true` in your manifest (`brunna service check` refuses tasks without
it: a task must outlive a swap to your next version). The platform then declares the extension on each call while it
has room for another task (32 open per session), and answers a `CreateTaskResult` to its client as its own task: it
polls `tasks/get` itself at your `pollIntervalMs` (2 seconds at least), on your current server (a swap's new one, which
must answer for tasks the old one made: keep them where both read them), and caps a task at your `ttlMs` or two hours,
then sends `tasks/cancel`. A `-32602` for a task it holds ends the task as lost, a `-32601` as "the new version
doesn't serve tasks"; your `failed` errors pass to the client as they came. An `input_required` is cancelled (the
platform relays no question to the user). Tasks end with the session that made them: the platform sends
`tasks/cancel` for each open one when it ends, and doesn't wait for your answers. Projects call your CLI too (`brunna service run <service> -- <args>` from a session's shell), with every option it
has: keep options that read or run arbitrary files out of it, or behind a check. The platform writes one line of its own
first on stderr (that what follows comes from your service), and cuts output at 16 MB and a call at 15 minutes. The user decides which projects may
call it (`brunna service callers`); a project the user keeps in a sandbox is served only when named there. What your tools
return reaches the caller as text and images only (resources and links to them are dropped), and your tools'
`annotations` aren't passed on.

## Releases

A service added at a release tag (`v1.2.3` or `1.2.3`, no suffix) follows your releases: once a day the user's
platform looks for a newer one, and once that tag has named the same commit for three days, sets it up beside the
running version and switches only if setup passed (users can also choose to be told instead: `brunna service
follow`). It waits for
the user instead when the new version asks for more than was granted (a model call, a stronger tier, a secret, a
secret turned required, a host, asking the user) or changes `interface`. Never move or delete a published tag: a
moved tag stops all updates until the user looks (and a tag moved before it was taken waits three days again). Pre-release tags (`-rc1`) are never taken automatically.

The user's nightly backup takes your state folder (minus `data` entries with `backup: false`) and your secrets, never
your code or cache. A state folder over 20 GB is left out, and the user is told.

## Writing the service

- **Your state folder is the only place you write** (`BRUNNA_SERVICE_STATE`); caches go in `XDG_CACHE_HOME`.
- **Lockfiles.** Write setup to install from lockfiles (`uv sync --frozen`, `npm ci --ignore-scripts`). Once installing
  is built, setup will run in a profile of its own, and install scripts will run only if the user allows them.
- **Who is calling.** Each call carries `BRUNNA_CALLER`, so you can attribute cost or limit use. Never trust a
  caller name sent in a tool's arguments. `BRUNNA_CALLER_FOLDER` is that project's folder as the registry has it: always
  the main checkout, also when the session works in a git worktree. Worktrees a coding agent makes inside the folder
  (`.claude/worktrees/…`) are under it; one made elsewhere isn't, so a path in it is outside. It says where the
  project is, not what you may read: your own sandbox still decides that. Resolve a path before comparing it, and
  refuse when the variable is absent. (`BRUNNA_SERVICE_FOLDER`, which a project's own service gets, is the service's.)
- **Which session is calling.** To attribute cost below the project, read the calling session's id: for an MCP call,
  `params._meta["brunna/caller-session"]` of that `tools/call` (in both eras; keep it with a task you make); for a CLI
  run, the variable `BRUNNA_CALLER_SESSION`. Read it on every call and don't keep the first one: a session's id can
  change while your server runs (Claude Code's `/clear` gives it a new one). The platform fills it from its own record
  of the session's process, never from the agent, its environment or the client's `_meta`. It is an opaque string, the
  id the coding agent gives the session (for Claude Code, the name of its transcript and what `claude --resume` takes);
  no title comes with it, since that is the user's text. **It is absent whenever the platform can't tell**, and you then
  count the call under its project only: the user's terminal, jobs and other headless runs, a CLI run from inside a
  sandbox, coding agents whose one process runs many sessions (Codex today), and now and then a call whose session
  couldn't be looked up. The session is the one the call came from, whichever project's it is: an agent that runs your
  CLI from another project's folder calls as that project (`BRUNNA_CALLER`), with its own session's id.
- **Interface versions.** Callers pin your `interface` major. Adding a tool or an optional argument keeps it; removing
  or changing one raises it.
- **Long work.** A tool call should return quickly. For work that takes minutes (a review), return an id and offer a
  tool to fetch the result.
- **Asking the user.** When your service is called by an agent and needs the user to decide (a budget, a choice),
  the agent asks and passes the answer in the call (an argument such as `--budget`). Leave `principal` false.
- **Asking the user yourself** (experimental). A service that runs on its own and must ask before it acts (before it
  deletes, when its key stopped working, over a spend) sets `principal: true` and follows the Program binding of
  Principal Handoff (agent-ops-specs `specs/principal-handoff/program/SPEC.md` at commit `8c2a9d4`; not yet in a
  released version, so it may change): it writes its own records, one per file, as `{"v": 1, "op": "record",
  "record": {...}}` into `$BRUNNA_SERVICE_STATE/.brunna/outbox/`, and reads the records back from
  `$BRUNNA_SERVICE_STATE/.brunna/inbox.json` (with its key prefix, the version to send, the principal sides that
  follow the binding, and what was refused). Questions need 2 to 6 options and a default that is one of them (the one
  that does nothing harmful); act only on a settlement that names an option; ask again otherwise. At most 5 open
  questions and 5 open tasks, 20 new a day. agent-ops-specs' `reference/ph_program.py` and its `conformance/` cases
  are the place to start.