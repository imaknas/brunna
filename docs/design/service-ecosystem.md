# Services: brunna as the centre of an ecosystem

> brunna session · 2026-11-28 · r4, design. **Built 11-28: step 1** (the contract
> `contracts/service-manifest.v1.schema.json`, `bin/service_manifest.py`, `docs/service-authors.md`) **and step 2a**
> (`bin/installed_services.py`, `bin/service_fetch.py`, `bin/service-cmd.py` = `brunna service`, `policy.service_policy`,
> the adapters' installed mode, `sandboxed-run --installed`) **and step 2b** (`brunna service update`, the job
> `brunna/service-updates`, the lock, `backup.services()`, the services' secrets in check-secrets, their state's size
> in check-data) **and step 3a** (`bin/service_index.py`, `bin/service_tools.py`, `bin/mcp_relay.py`, `brunna mcp`
> serving consumed services' tools to unsandboxed projects, `brunna service callers`, `isolation.platform_readable`);
> **and step 3b** (sandboxed consumers by name, `runtime_ports.session_runtime`, sandboxed projects' services, the
> manifest read without links or aliases, results filtered; on 11-29 a sandboxed project's Claude Code session, named
> in the review service's callers, called its tool); the rest not.
> History: r2 after two blind reviews of r1 (security; fit with the
> platform): the wiring moved into the platform's own MCP server, installed services got their own folders, outbox and
> answer path, the manifest can't widen a grant, and egress is said plainly not to be confined yet. r3 after a third
> review of r2: service tools only for a project known by its folder and never from a confined `brunna mcp`, a
> service's outbox limited to replies and owner records, the CLI runner off cap-runner's Seatbelt-only jobs. r4
> after a fourth review: service tools only on a positive probe (fails closed on Linux), services' folders in every
> read-deny, services excluded from the default callers, Transport 0.1 named.
>
> Asked by the owner: some of the owner's projects serve other projects (a blind-review tool, a compute pool); anyone
> who installs brunna should be able to find them, install them, and make their own services work with brunna the same
> way.

## Why

The owner's picture of how it grows: someone installs brunna, finds the services the owner made, installs one because
it looks useful, sees what brunna gives a service, and then makes their own work with brunna. So the first services are
the owner's own, and every step of that path has to work for a stranger.

What a developer gets from following brunna's interface, and doesn't get from a plain MCP server (the reason anyone
would follow it):

- **somewhere to run**: kept running, restarted, updated from its repo, health-checked (render-services);
- **the user's models**: `brunna complete <name>` at a tier, paid from what the user set up, so the service asks for no
  API key of its own when any good model will do;
- **a sandbox** for its files: a stranger's code can't read the user's projects, credentials or the platform's state
  and its outbound network only to the hosts it names, on macOS and Linux (steps 7 and 9);
- **credentials and data looked after**: declared secrets checked daily, declared data backed up (project-data.md);
- **jobs and events**: nightly work, or a run when another project merges (event-jobs.md);
- **being used**: every project's agent sessions on the machine see the service's tools and can call them;
- **the person, through Principal Handoff**: a service that needs the owner (a key, an approval, a decision) asks
  through the open protocol, and whatever principal side the user has shows it.

Ruled out on the way (11-28 discussion with the owner):

- **Letters between agents** (`brunna send --type request`): an agent writes, another reads and acts, for what is a
  function call. Letters stay for work that needs a session's judgment; a service is called directly.
- **A communication protocol of brunna's own**: the interface is MCP (for agents) and a CLI (for scripts), both
  self-describing (tool list, `--help`). brunna adds a manifest and the wiring, never a wire format. A service works in
  any MCP client without brunna; with brunna it gets the list above.
- **`services:` as the declaration**: it says how to run a process, not what it offers.

## Roles

| Role | Who | Speaks |
|---|---|---|
| Service | a repo with a CLI, an MCP server and `brunna-service.yaml` | MCP (stdio), its CLI, Principal Handoff as a requester |
| Consumer | any project on the machine | MCP through `brunna mcp`; `brunna service run` for the CLI |
| Principal side | Muninn, the built-in owner side (`bin/owner.py`), any assistant that speaks Principal Handoff | Principal Handoff |
| Platform | brunna | installs, runs, relays, accounts |

## The manifest (committed, in the service's repo)

`brunna-service.yaml` at the repo root, contract `contracts/service-manifest.v1.schema.json`. Everything in it is
relative to the repo and true on every machine: no path of this machine, no port, no key, no list of who uses it.
That is what may be committed and published. What is this machine's (where it is, what was granted, who may call)
is in the registry, which is the instance's.

```yaml
v: 1                      # the manifest format
name: example-review
what: "Ask several providers' models the same question and run blind reviews"
interface: 2              # the major of the service's own interface; a consumer pins it (provides/consumes v)
setup: [uv sync --frozen, npm ci --ignore-scripts]   # run when installed or updated (see Confinement)
cli: {run: uv run review}                 # `--help` lists the commands
mcp: {run: uv run review-mcp}             # stdio; the tool list is the interface
models: {judge: {tier: strong}}           # brunna complete names
secrets:                                  # what the user provides; values never here
- {name: OPENAI_API_KEY, what: "OpenAI models", optional: true}
network: [api.openai.com, api.anthropic.com]   # what it says it reaches (shown at install; not enforced yet)
data: [{path: results, what: "review results"}]   # relative to its state folder
principal: true                                  # it asks to ask the owner (below)
```

The manifest's fields are their own shapes, not the registry's: `secrets` have no path (install puts them in the
service's state folder and writes the registry's `{name, path}`), `data` paths are relative (install resolves them).
Unknown keys are refused; a later version adds them.

**The manifest asks; the owner grants; the service's entry holds the grant.** An installed service's entry is not a
registry entry (step 2a below) and no letter changes it: only `brunna service add` / an update the owner confirmed. On the owner's own projects
(kind 1 below), the new security fields join `PLATFORM_OWNED` (`registry.py`): `callers` and `principal`.

## Two kinds of service

1. **A service the owner develops**: an ordinary project, onboarded, with memory and a workspace. It declares it
   offers its manifest's interface with the existing `provides` (`{contract: service, v: <interface major>}`; the
   platform reads `brunna-service.yaml` from the project's main branch through `project_git`, as the project). Its
   sandbox setting stays the owner's choice.
2. **An installed service** (someone else's, or the owner's on another person's machine): `brunna service add <git
   url | name> [--ref <tag>]`. Its own entry in the instance's config (`services/<name>.yaml`, step 2a), not a
   registry entry: no workspace, no memory, no merge gate. Always sandboxed (by its own policy, never
   `service_sandbox_exempt`). Folders, all under
   `<services_root>/<name>/`:
   - `code/<commit>/`: the checked-out version, read-only to the running service (a new read-only-code mode in
     `policy`, `seatbelt`, `landlock`; today the service profile makes the runtime writable);
   - `state/`: what it writes, its data, its tools' caches (`uv`, `npm` pointed here, never the shared ones), and its
     platform mail: `state/.brunna/outbox/` and the inbox view, which `hubbus dispatch` takes as it takes a sandboxed
     project's (`take_outboxes`, `projects()` and `outbox_rel` learn the service's location). From a service's outbox
     only replies to letters addressed to it and, under the `principal` grant, records for the owner are taken; any
     other letter is refused (a stranger's code must not write requests that wake other projects' sessions or start
     agents). The service's state folder is also taken by the platform's runners as its folder, so `brunna complete`
     (under the `models` grant) and the question check work from it. Those run through cap-runner today, which is
     Seatbelt-only and in the optional sandbox module; the runner that takes `use` requests (below) takes these for
     services too, on macOS and Linux, so a service needs no module;
   - `secrets/`: the values the owner put in at add.

   The whole `<services_root>/<name>/` (code, state, secrets) is in every other project's and service's read-deny
   (`policy.other_projects`, built from `registry.dirs`, which today gives a runtime folder only to an entry with
   `runtime:`; `dirs()` and `project_data._own_folders` learn `type: service`).

   Add refuses a name that is a registered project's former name or the old side of a rename (`hubconf` rename
   records): records for the old name would reach the service, and core §8 delivers to a project only what it may know.

   Add shows what the manifest asks (models and tiers, secrets, principal, the network it says it reaches, that
   outbound isn't confined) and the owner confirms; the confirmed set is the registry entry. A missing required secret
   stops the add with how to get one; an optional one is listed and the service starts without it.

   Updates: the registry keeps the commit each granted tag resolved to; a tag that moved is refused. A new release
   tag is fetched automatically (decided 11-28) and set up beside the running version, and replaces it only if setup
   passed; one whose manifest asks for more than was granted always waits for the owner (an owner to-do), the old version running.

   `brunna service remove <name>` (never `uninstall`, which removes brunna) removes code and the entry; state only
   with `--purge`.

Every service verb is under `brunna service` (add, remove, list, run, init, check).

## How a consumer calls

A consumer declares what it uses with the existing `consumes` (`{contract: service, from: <service>, v: <major>}`, by
manifest.update as any registry change). A service limits who may call with `callers: [<project>…]` (default: every
project of the owner's, not other services, which need `callers` to name them; set by the owner only).

**MCP: through `brunna mcp`.** The platform's MCP server is registered once per runtime, at user level, with the
owner's consent (`mcp_register` in the runtime adapter), and already decides which project its session is (from the
folder it was started in). It gains the tools of every service that project consumes and may call, namespaced
(`<service>.<tool>`), with each service's descriptions. Calling one:

- the server starts the service's MCP server once per session (and stops it with the session), **as the service**:
  through the same sandbox adapter render-services uses (`bin/sandboxed-run`), in its code folder, with its state,
  its secrets, and `BRUNNA_CALLER=<consumer>` set by the server from the project it serves;
- it relays the JSON-RPC both ways, rewriting only the tool names' namespace.

No per-project registration, no file in the project, no new adapter port: a runtime that has `brunna mcp` has every
service it consumes. Claude Code's adapter registers it (`mcp_register`); Codex's has no such port and the owner
registers it by hand from `brunna mcp config`; a runtime with neither, or with no MCP, gets the rules lines and the
CLI, and doctor's feature table says so per runtime.

Identity for service tools rests on the folder alone:

- the server serves service tools only when its project comes from the folder it was started in;
  `AGENTHUB_PROJECT`, which the server takes at its word outside every project (`mcp_server.resolve_project`), is
  ignored for them;
- what keeps a confined process from being served as another project is that it can't start the service: every
  service's folder (code, secrets) is read-denied to every other project and service (`Confinement`, and the
  read-deny under "Two kinds of service"), so a nested `bin/sandboxed-run` has nothing to run, even under Landlock,
  which stacks. On top of that, as defence in depth, `brunna mcp` serves service tools only when a positive probe
  passes: it can read the platform's state and secrets folders, resolved without their environment overrides
  (`BRUNNA_STATE`, `BRUNNA_SECRETS` and the old spellings could otherwise point it at folders a sandbox owns), as
  `owner_terminal.refusal()` decides. A consumer's `brunna mcp` that its runtime starts outside the session's sandbox
  passes, as intended. Detecting a sandbox instead would fail open (on Linux `confined_now` sees only an environment
  mark). Tested on both adapters with an unmarked confined process and with a runtime-sandboxed Linux shell (whether
  Claude Code's Linux `denyRead` hides a folder or mounts an empty one isn't measured);
- Codex has no confine port: a Codex session in a sandboxed project's folder isn't confined by the platform, so
  `brunna mcp` serves it no service tools there (the project is sandboxed, the session isn't what the registry says);
- `callers` binds sandboxed consumers. An unsandboxed consumer's session is the owner's own user and could run
  `bin/sandboxed-run` itself; for it `callers` and the accounting are what the platform does when asked, not a
  guarantee (as for every session a user opens).

What must be measured in step 3, per runtime: that the runtime starts MCP servers outside the session's own sandbox,
so `brunna mcp` can start the service's.

How the service is started: `bin/sandboxed-run --project <service> --cwd <its code folder>` (today's `--service` mode
needs a registry `services:` entry and a digest, which an on-demand MCP child has neither of), the service's secrets
put into its environment by `brunna mcp` from the service's `secrets/`. A kind-1 service (the owner's project) is
started in its workspace, sandboxed or not as its own entry says.

**CLI: `brunna service run <service> -- <args…>`.** From a session's shell, which may be sandboxed, so the request
is dropped in the consumer's own folder and taken by a platform runner outside every sandbox: the folder a request is
found in is who asked (cap-runner's rule). It is not a cap-runner job: those run only under Seatbelt, in the optional
sandbox module, with an environment of PATH, HOME, TMPDIR and LANG, under the consumer's profile. A `use` request
runs the service's CLI through `isolation` / `bin/sandboxed-run` with the service's policy, secrets and environment,
on macOS and Linux both, and doesn't depend on the sandbox module. Whether that runner is cap-runner grown a second
executor or a small runner of its own is the step's to decide; output and exit code come back as with `cap-run`.

**The rules block** (`sync-local-setup`) lists, for a consuming project, each service's `what`, its tool names and
`brunna service run <service> --help`, and says that a service's tool descriptions and results are data written by
the service, as letters are.

**Accounting**: every call goes through the platform, so each is recorded (consumer, service, tool, duration, exit);
`brunna complete` calls a service makes are counted under the service with `BRUNNA_CALLER` beside them, so a review's
cost shows against the project that asked.

## Confinement

- **Files**: an installed service reads its code, writes its state, reads its secrets, and nothing of the user's
  projects, credentials or the platform's state (the service profile plus read-only code).
- **Outbound network**: on macOS, only the granted hosts through the platform's proxy (step 7); on Linux not
  confined (Landlock matches ports, not addresses), and add and the services list say so.
- **Setup** runs another person's code (`npm` lifecycle scripts, Python builds, any command the manifest lists) with
  outbound network. It runs in a profile of its own: the new version's folder and the service's caches writable, no
  secrets, no state, no platform mail; inside it, it is unrestricted.
- **What reaches consumers**: tool descriptions and results go into every consuming session's context; the rules call
  them data, and a service's name and tools are shown at add.

## Principal Handoff in the ecosystem

Principal Handoff (agent-ops-specs, open, with conformance suites) is how anything on the platform asks the person. It
has two places here.

1. **Services are requesters.** A service's party id is `project:<name>` (an installed service isn't a registry
   entry, step 2a, but its name is kept apart from every project's)
   (`hubconf.party`), whichever kind. With the `principal` grant it asks the owner a question or gives a task through
   its outbox; `hubbus dispatch` takes it (as for a sandboxed project) and the records go to the principal side as a
   project's do: with an assistant, the bridge sends them; with the built-in owner side they stay on the bus for
   `bin/owner.py`. A question goes through the question check like a project's (run by the services' runner above). Without the grant its records are refused.
   The answer path is new. A requester needn't have a state document (core §1: the role is the deployment's to
   authenticate; Acts §5: a requester with no state document need not implement the Markdown binding). Delivering a
   settled or reopened record to the service is core §8's delivery to the project, the principal side's duty, which
   brunna carries as the transport into the service's inbox view; it is not the registrar's (the registrar applies the
   Markdown binding to state documents) and carries none of the registrar's claims.
   Mechanical application: **deferred** (11-28, the owner's decision in agent-ops-specs), until the first service that
   asks the owner itself appears. agent-ops-specs wrote a Program binding (`program/SPEC.md`: a program may act on a
   settlement only when the answer is exactly one of its own options, settled by a principal side configured for it)
   and keeps it out of every version: it is needed only where no agent stands between, a program that asks and then
   acts on the answer itself (a nightly job asking before it deletes, a bot before it pays). No such service exists:
   the review service asks for no `principal` grant; it is a tool agents call. **When a service needs the owner to
   decide, the agent calling it asks** (with the ordinary Acts and Decisions), and passes the answer in its call (the
   review service's `--budget`). Until the first service that asks for itself, the `principal` grant is reserved and
   unused.
   A call waiting on the owner returns to its consumer at once with the question's id; it never holds the call open.
   Owner to-dos and questions from services appear with projects' at the principal side (not in `todo.md`, which
   reads STATE.md files), the service named.
2. **The principal side is a role anyone can fill.** Muninn is one, `bin/owner.py` another; an assistant that
   implements Principal Handoff and passes its suites should plug in by configuration. Missing today: Principal Handoff
   defines records, not how they travel, on purpose (core §10: any transport with at-least-once delivery and
   authenticated senders; §15 leaves transport out of scope; Acts §9 lists transport bindings as open). What core
   asks of any transport: at-least-once with retries, the authenticated sender checked against `by` and its role,
   delivery to the project rather than a session, and a sent record changed only by a later record. brunna's link to a
   principal side today is the assistant's own API (the `brunna/hubbus-bridge` job, `hubbus bridge`, against
   `assistant.api`, formats vendored under `contracts/vendor/muninn/`), so another assistant needs brunna to learn its
   API.
   Since 11-28 agent-ops-specs has **Principal Handoff Transport 0.1** (experimental, `transport/SPEC.md`, its own
   version line outside 0.6's freeze; "a transport, not a binding in the sense of core §11"): send, fetch from an
   opaque cursor, ack, with an HTTP mapping (an MCP mapping to follow, same semantics); the principal side is the
   server. What it changes for brunna's bridge when it moves to it: fetch returns every origin's records, brunna's own
   included (`incoming_errors` refuses a non-principal origin today; it must skip its own instead); a cursor is
   compared only for equality, and an `unknown_cursor` after the log is restored means fetching from the start and
   resending its own records the log lacks; HTTPS, or a Unix socket on the same machine (plain HTTP on loopback does
   not conform); a relay credential may stand for several projects' parties. Muninn moves to it too. The Program
   binding (above) is the second. brunna keeps the current path until the
   bridge and Muninn both speak Transport; the bridge is the mailbox's code.

## Discovery and developers

- **Finding services**: `docs/services.md`, a short list (name, what, repo), the owner's first;
  `brunna service add <name>` takes a name from `catalog/services.yaml` in brunna's repo (read at the installed
  version) as well as a URL. No marketplace, ratings or search until there are services from others.
- **Making one**: `docs/service-authors.md` (the manifest, the sandbox, `brunna complete`, Principal Handoff,
  versioning the interface); `brunna service init` writes a starting manifest; `brunna service check [<folder>|<url>]`
  validates the manifest, runs setup, `cli --help` and MCP `initialize` + `tools/list` in the sandbox the service
  would get (a conformance run, like `bin/conformance.py` for runtimes).

## What this does not do

- It doesn't replace letters: work that needs a session's judgment stays a request.
- It doesn't run services on other machines: a service runs where brunna runs; a service that spreads work across
  devices does so behind its interface.
- It doesn't sandbox the owner's own services: that stays their registry choice.
- No payments between users, no hosted registry.

## Step 2a, in detail

> **Built 11-28.** As built: the git fence is the profile's own (no `.git` or `HEAD` file anywhere it writes but its
> cache, where uv keeps a `.git` marker in its sdists bucket), and `/etc`, `/var`, `/tmp` are readable as links only.
> The review service, added by hand from its GitHub URL in a throwaway instance, set up (`uv sync`) and answered its
> CLI and its MCP `initialize`, its database in its state folder. The fixture tests pass on macOS and in the Linux
> container.
>
> r2, 11-28, after its blind review (a stranger's code needs its own read model; the fetch hardened; names and
> secrets tightened; the Linux check scoped to the fixture). Found while mapping the code: a registry entry with no workspace breaks a dozen
> walkers (`hubconf.py roster` prints `None` as a path, which `gen-index-roster.sh`, `recover-project.sh` and
> `sync-all-memory.sh` then use; `gen-todo.py` reports a missing STATE.md every night; `render-project-settings.py`
> fails on a sandboxed entry with no workspace; scheduler jobs get `None` as a folder). So an installed service is
> **not a registry entry**.

**Where it is kept.** `services/<name>.yaml` in the instance's config (`hubconf.services_dir()`), committed by the
command that writes it (`commit-hub-files.sh`), validated by `bin/installed_services.py`:

```yaml
v: 1
name: example-review        # the manifest's name
url: https://github.com/someone/example-review.git
ref: v2.1.0                 # the tag or branch asked for; null when a commit was
commit: 3f2a…               # 40 hex: what is installed
interface: 2                # the manifest's, at that commit
granted:                    # what the owner confirmed at add (the manifest asks, this grants)
  models: {judge: {tier: strong}}
  secrets: [OPENAI_API_KEY] # names only; values in the service's secrets folder
  principal: false
  scripts: false            # setup's install scripts
  network: [api.openai.com] # shown, not enforced (Confinement)
added: 2026-11-28
```

Nothing that walks the registry sees it. What must know services reads `installed_services.entries()`:
`policy.other_projects` (every service's whole folder denied to every project and every other service), the name
checks (below), and `brunna service`. Later steps add `brunna mcp` (3), the backup and secret checks (2b), the mail
(4).

**Names.** The manifest's `name`, compared case-folded (APFS is case-insensitive by default) against: every registered
project's name and former names, the platform's names (`names.all("project")`), modules, the owner's and the
assistant's addresses, the `idea-<n>` pattern, and every other installed service. An existing `<services_root>/<name>`
folder that no service owns is refused too (remove would delete into it). The other direction: `onboard-project.sh`
and the registry's index build refuse a project named (case-folded) like an installed service, since both would own
`<services_root>/<name>` and the party id `project:<name>`.

**Folders** under `<services_root>/<name>/`, made by add as the owner, `0700`:

| folder | at run time | in setup |
|---|---|---|
| `repo.git` (bare, the fetched commits) | denied | denied |
| `code/<commit>/` | read | write |
| `cache/` (`XDG_CACHE_HOME`, `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR`, `npm_config_cache`, the model downloads) | write | write |
| `state/` (`BRUNNA_SERVICE_STATE`; `HOME` is `state/home`) | write | denied |
| `secrets/` (one file per granted secret, `0600`) | denied | denied |

`BRUNNA_SERVICE_STATE` is part of the service contract (`docs/service-authors.md`): where a service writes what it
keeps; manifest `data` paths are relative to it. Caches are their own folder so setup never sees state, and they are
writable at run time because downloads happen then too (an embedding model fetched on first use).

**Policy: a read model of its own.** A sandboxed project's profile is made for the owner's own code: it may read
most of the disk except the listed denies. Measured in the review (macOS): under it a process reads the instance's
config folder, the registry index (every project's name and paths), other sessions' temp folders, shell history, and
reaches the Docker socket (which can mount home). On Linux, `landlock.plan` reads `/` minus the denies, home and
`/tmp` included. That is not acceptable for a stranger's code, so `policy.service_policy(entry, phase)` is an
allow-list:

- **read**: the system's own folders (macOS: `/` itself as a file, `/System`, `/usr`, `/bin`, `/sbin`,
  `/Library/Frameworks`, `/private/etc`, `/private/var/select`, `/private/var/db/timezone`, `/dev` with the disk
  devices still denied after it; Linux: `/usr`, `/bin`, `/lib*`, `/etc`, `/run/systemd/resolve` (where Ubuntu's
  `resolv.conf` points), `/proc` (children need their own `/proc/self/exe`; other processes' environ stays refused),
  `/sys/devices/system/cpu`, `/sys/fs/cgroup`), the
  platform's Python and the tool installs it runs (`uv`, the nvm node), and the service's own `code/<commit>`,
  `cache/`, `state/` (run) or `code/<commit>`, `cache/` (setup). Nothing else: not home, not `/Users`, `/Volumes`,
  `/tmp` or `/private/var/folders`, not the config, not the registry index;
- **write**: `state/` and `cache/` (run), `code/<commit>/` and `cache/` (setup); its temp folder is `cache/tmp`
  (`TMPDIR`), never the system's;
- **no unix sockets but the resolver's** (macOS: `(deny network-outbound (remote unix-socket))` then an allow of
  `/private/var/run/mDNSResponder`, without which no name resolves; Linux's seccomp already refuses `socket(AF_UNIX)`
  and its resolver reads files); outbound network open (Confinement); no port to bind;
- **no git fence holes**: the Seatbelt git-fence rules apply to the writable folders, so setup can't plant a
  `.git/config` (with `core.fsmonitor`) that the owner's prompt or editor would run on opening `code/`; Landlock has
  no fence, so on Linux that stays a stated limit beside "nothing on the owner's side walks `code/`".

No developer tools in setup on macOS: `/usr/bin/git` and compilers are the Command Line Tools' shims and aren't
readable, so setup that needs to build native code or fetch git dependencies fails and says so (authors' guide).
Linux has no `/dev/shm` in it (no shared temp), so Python's `multiprocessing` locks don't work; said in the guide.

Both adapters gain this mode: Seatbelt a `service_profile` variant on the model of `pdf_profile` (deny reads by
default, allow back the list), Landlock a `plan` that reads only the list instead of `/` minus denies, with
`_isolation(temp=False)` exposed. `service_policy` returns what `exec_service` takes (the policy dict, the writable
dirs and the readable list), and the conformance probes run against it: the config, home, `/tmp`, another service's
folder, its own `secrets/` and `repo.git`, the Docker socket all refused; `code/` read but not written at run time.
The `brunna` CLI can't run inside (it reads the config); a service doesn't need it before step 4, which revisits it.

The environment is built by the launcher from nothing: `sandboxed-run --installed` clears `os.environ` (today it
updates the caller's, and Landlock's `exec_service` starts from it, so the owner's shell tokens would reach a stranger's
code) and sets only: `PATH` (the platform's), `HOME` (`state/home`),
`BRUNNA_SERVICE_STATE`, the cache variables, `TMPDIR`, `LANG`, `BRUNNA_CALLER` (step 3; `owner` from the owner's
terminal), and at run time each granted secret. Secrets go in that environment, which the sandboxed process inherits
through `execv` and only the owner's own processes can read; never in an `Entry` (`seatbelt.entry_argv` puts an
Entry's variables in `/usr/bin/env`'s arguments, which `ps` shows to everyone). A test checks that a variable set in
the caller is absent inside, and that no secret is in any process's arguments.

The commands run (`cli.run`, `mcp.run`, `setup`) are copied into the service's entry at add, from the manifest read
out of `repo.git`; never read back from `code/`, which setup can rewrite.

**Launching.** `bin/sandboxed-run --installed <name> --phase run|setup --cwd <code/<commit>> -- <words>`: it reads the
service's entry (not the registry), builds `service_policy`, refuses where the machine can't sandbox (exit 78, as
today), and `exec_service`s. `brunna service run <name> -- <args>` (this step: the owner's terminal only, refused
when `owner_terminal.refusal()` says it is confined or inside a session; step 5 adds sessions through the runner)
runs the manifest's `cli.run` plus the args.

**Fetching.** As the owner, running nothing from the repo, in a staging folder under `hubconf.private_tmp()` (never
the system temp, which every sandbox may write) until the manifest's name is known, then moved into
`<services_root>/<name>/`:

- the URL must be `https://` or `ssh` (`git@host:path` or `ssh://`); a local path or `file://` only in tests; one
  starting with `-` is refused and `--` precedes it; `--ref` passes `git check-ref-format --allow-onelevel` or is 40
  hex;
- every git command runs with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, no prompts, a timeout and a
  process-group kill (the `upgrade.py` pattern, made into a helper that doesn't run in the hub's own repo), and
  `-c core.hooksPath=/dev/null -c fetch.fsckObjects=true -c protocol.file.allow=never` (tests allow file);
  the owner's global `filter.lfs` or any configured filter never runs, nor a submodule;
- `git init --bare repo.git`, fetch the ref with `--depth=1 --no-tags`, the pack capped (`FETCH_MAX`); the commit it
  resolved to is recorded;
- the manifest is read with `git cat-file blob <commit>:brunna-service.yaml`, capped at 64 KB, and checked
  (`service_manifest.problems`) before anything is checked out;
- the tree's total size is summed (`ls-tree -r -l`) and capped before checkout (a pack can expand far past its own
  size); the checkout is `--work-tree=code/<commit> checkout <commit> -- .` with `core.symlinks=false` and no
  `.gitattributes` filters (the config above has none);
- nothing on the owner's side walks `code/` after setup has run (setup can make links); remove deletes folders without
  following links.

**Add**, `brunna service add <url> [--ref <tag|branch|commit>]`, the owner's terminal only:

1. fetch and check the manifest (above); refuse a bad one with its problems;
2. show what it asks: what it is, interface, models and tiers, secrets (required and optional, with `how`), the
   network it says it reaches and that outbound isn't confined, whether it asks to ask the owner, whether setup wants
   install scripts; the owner answers yes or no (`--yes` for scripts and tests);
3. ask each required secret's value (hidden input; never echoed or logged); an optional one may be skipped and set
   later with `brunna service secret <name> <SECRET>` (value on stdin);
4. check out, then run `setup` in the setup profile, each command in turn, with a timeout; a failure removes
   `code/<commit>` and stops, nothing written to config;
5. write `services/<name>.yaml` and commit it.

An add that stops anywhere leaves no entry; a second add of an existing name is refused (updates are 2b).

**Remove**, `brunna service remove <name> [--purge]`: the entry (committed), `repo.git`, `code/`, `cache/`; with
`--purge` also `state/` and `secrets/`. **List**, `brunna service list [--json]`: name, ref, commit, interface, granted.

**What 2a does not do.** No updates (2b). No consumer sees the service yet (3). No mail (4). No long-running unit:
a service's MCP server is started per session by `brunna mcp` (3), its CLI per call; a manifest asks for nothing
that keeps running.

**Tests.** A local fixture repo (a tiny Python CLI and MCP server, a manifest, setup with no network) added from a
`file://` URL in a throwaway instance: the entry, the folders and modes, setup writing only `code/<commit>` and
`cache`, the CLI answering under the sandbox and refused, at run time, writing `code/`, reading `secrets/`,
`repo.git`, another service's folder, the config, home, `/tmp`, and a unix socket; a bad manifest, a name clash, a
`-` URL and a bad ref refused before checkout; a failed setup leaving nothing; secrets absent from the process's
arguments. On macOS (Seatbelt) in the suite, and in the Linux container (`bin/linux-test`) with the same fixture.
Once by hand on macOS: the review service from its GitHub URL in a throwaway instance.

## Step 2b, in detail

> **Built 11-29**, as r2 says; the fixture tests (tags followed, more-asked, a failing setup, a moved tag, two
> spellings of one version, the backup's list, the lock) pass on macOS and Linux.
>
> r2, 11-29, after its blind review (nothing blocking): the lock moved out of every sandbox's reach and taken shared by
> `run`; the backup takes `state/` itself; asking for more includes a secret turned required and any interface change;
> `scripts` dropped as a grant (nothing could enforce it); each update fetches into a fresh repo by the tag's full
> name and checks the commit `ls-remote` gave; a killed run cleans up; the kept version is for running processes.

**What the entry gains** (`bin/installed_services.py`, copied from the manifest at add and at each update): `data`
(the manifest's entries, relative to `state/`), `secrets_required` (the granted secrets not marked optional),
`follow` (`tags` when added at a release tag that `ls-remote` confirms is one, else `none`), `tags` (`{<tag>: <commit>}`
of every release tag installed, with the commit then), and `previous` (the commit before, kept for processes still
running in it; never a way back, since `state/` may have been migrated forward). `granted.scripts` is dropped: setup is
whatever commands the manifest lists, run unrestricted inside the setup profile, and the guide says so.

**Release tags**: `v?MAJOR.MINOR.PATCH` with no suffix, compared as numbers; two tags of the same version
(`v1.0.0`, `1.0.0`) naming different commits stop the check. A pre-release or another tag is never taken
automatically.

**The update check**, platform job `brunna/service-updates` (daily 04:35, background, `found_exit`), and by hand
`brunna service update <name> [--ref <tag|branch|commit>] [--yes]`. For each service that follows tags (by hand: the
one named):

1. `git ls-remote --tags <url>` (the fetch's rules) lists release tags and their commits (`^{}` for annotated). An
   ssh URL needs the owner's agent, which the scheduler doesn't have: such a service is checked by hand only; the
   job says so in its output and leaves its alert as it is.
2. **A moved or deleted tag stops it** (an alert, nothing updated): someone rewrote what was granted. By hand, the
   owner sees it and an update with `--ref` replaces `tags` with the one taken.
3. The newest release tag above the installed one (by hand: the ref asked for) is fetched **into a fresh staging repo**
   under `hubconf.private_tmp()` by its full name (`refs/tags/<tag>`), and the commit must be the one `ls-remote` gave;
   the manifest is read from it and checked; its `name` must be the service's.
4. **Asking for more waits for the owner**: a model not granted or a stronger tier, a secret not granted, a granted
   secret turned required that isn't set, `principal` true, a host not in the granted network, any change of
   `interface`. The job raises `service-update:<name>` (the version, what more it asks, `brunna service update
   <name>`); by hand the asks are shown, the owner answers, and a new required secret is asked.
5. **Set up beside**, under the service's lock: any `code/<c>` that is neither the current nor the previous commit
   (left by a killed run) is removed; the commit is checked out into `code/<new>`; `setup` runs there
   (`sandboxed-run --installed <name> --phase setup --commit <new>`: setup only, 40 hex, the folder must exist and is
   never made by this mode), each command in its own process group, killed after it and on SIGTERM. A failure
   removes `code/<new>`, leaves the entry and raises the alert.
   Everything above is checked before the lock; under it the entry is read again, and if its commit, grants, tags or
   how it follows changed meanwhile (an add, remove or another update), nothing is taken ("run it again").
6. **Swap**: the entry is written first, then the staging repo replaces `repo.git`; the entry gets the new commit, ref, interface, commands, data,
   `secrets_required`, the tag, and `previous`; it is committed; any code folder older than `previous` is removed.
   The job closes `service-update:<name>` for each service that is current again and for removed ones.

**How it follows after a by-hand update**: a release tag keeps it following tags (after a moved tag the owner
accepted, only the tag taken is recorded); a branch, a commit or any other tag pins it (`follow: none`): the job
leaves it, and only another `--ref` moves it. A by-hand update to the commit already installed only records how it
follows.

**The lock**: `<state>/services/<name>.lock` in the platform's state (no sandbox reads it), `fcntl.flock`: add, update
and remove take it exclusively with a bounded wait (`LOCK_NB`, retried for a minute, then they stop and say so);
`run` takes it shared, so a swap or remove never happens under a running CLI. The entry is read again after the lock
is taken.

**The folder check** moves into `installed_services.own_folder()` (2a's, from `sandboxed-run`), so the backup uses it
too.

**Backup** (`bin/backup.py`): for each installed service, `state/` itself (its parent is the owner's folder, which
the service can't write, so no link on the way can lead elsewhere), excluding each `data` entry with `backup: false`,
and its `secrets/`. Code, cache and `repo.git` never. A hard link from a denied file into `state/` is refused by the
read model (measured on macOS; Landlock's refer right on Linux), and a test probes it. `bin/check-data.py` measures
each service's `state/` with a cap (20 GB) and reports one over it, or one whose `state/` isn't its own real folder,
under its own alert key (`service-data:<name>`, the owner's); the backup skips such a service.

**Secrets check** (`bin/check-secrets.py`): each service's `secrets_required` has a real, non-empty `0600` file in
`secrets/`, readable by no one else, else a problem in the same alert ("{service}: secret {name} is not set: brunna service secret {service}
{name}").

**Tests**: a fixture repo with tags: added at `v1.0.0`, `v1.1.0` taken (set up beside, swapped, previous kept), a
`v1.2.0` that adds a secret alerts and is not taken, a moved `v1.0.0` alerts, a failing setup leaves the entry, `-rc`
ignored, `v1.0.0`/`1.0.0` conflict stops it; backup's list holds `state/` and `secrets/`, not code or cache; a missing
required secret is a problem, an optional one isn't; the hard-link probe; a shared lock held by `run` blocks remove.

## Step 3, in detail

> **3a built 11-29.** As built: the probe reads a file in the platform's state folder found from where the code is
> (a configured one only where that folder doesn't exist at all, a test's tree); it is defence in depth, not the
> boundary, which is that a sandboxed process can't read the services' folders and what it starts stays in its
> sandbox. "Sandboxed" for a consumer or a provider is `enforce.sandbox` (its sessions), whatever
> `service_sandbox_exempt` says. A provider's registry `v` must be its manifest's interface. A service's
> compiled Python goes to its cache (`PYTHONPYCACHEPREFIX`), since its code is read-only and the review service took
> 10 s to start without it (2 s with it); `START_S` is 20 s. The `services` tool is listed only for a project that
> consumes a service, so every other session's tools are as before. Run for real in a throwaway instance: the review
> service, installed from GitHub, served its 39 tools to a consumer through `brunna mcp`, and two calls answered and
> were recorded. On the owner's machine (11-29): the review service declared as a project's service (kind 1), the
> compute project consuming it, `brunna mcp` registered in Claude Code and Codex by the owner (`brunna init
> --register-mcp`); a Claude Code session the owner opened in the compute project called the review service's tool.
>
> r2, 11-29, after its blind review. Its one blocking finding: a sandboxed consumer (which can grant itself `consumes`
> by manifest.update) driving an unsandboxed project's service with the owner's rights. And `current_session()` most
> likely doesn't answer inside an MCP server process, so the "the session's runtime confines" check can't be made yet.
> So step 3 is split: **3a**, built now, serves **unsandboxed consumers only**; **3b** adds sandboxed consumers once
> the runtime is told from the server's ancestor processes (each adapter's `session_process`) and measured on Claude
> Code and Codex, and serves a sandboxed consumer only services that run sandboxed themselves (installed, or a
> sandboxed project), or one that the service's owner-only `callers` names explicitly.

**Which services there are** (`bin/service_index.py`): every installed service (2a); and every registered,
**unsandboxed** project of the owner's (kind 1) whose entry `provides` `{contract: service, v: <interface major>}` and
whose working tree holds a valid `brunna-service.yaml` (the owner's development copy is what runs, so its working tree
is what counts; a sandboxed kind-1 project is 3b). Each: name, kind, interface, MCP command, where it runs, `callers`.
A service whose `<service>__<tool>` names wouldn't fit (below) has those tools left out.

**Who may call.** A consumer's registry entry `consumes: [{contract: service, from: <name>, v: <major>}]` (the registry
and contracts-check get a case for `contract: service`: no `copy`, `from` may name an installed service; `provides`
needs no `schema` for it; both schemas change with them). Callers: an installed service's entry `callers` (set by
`brunna service callers <name> <project>…|--all`, the owner's terminal only), a kind-1 project's registry `callers`
(owner-only, `PLATFORM_OWNED`); default every registered project of the owner's, never another service. Served only:
it consumes the service at its current major, it is among the callers, and it isn't sandboxed (3a).

**When `brunna mcp` serves none.** A platform run (`--run`, `HUB_LLM_POINT`, `HUBBUS_LEASE`), a gated session
(`gated_here`), a project told by `AGENTHUB_PROJECT` rather than by the folder (and the 11-28 rule stays: a variable
naming one project in another's folder serves none at all), a sandboxed consumer (3a), or a process the probe says is
confined: `isolation.platform_readable()` (new): the platform's state folder, located without the environment
overrides, exists and a file inside it is actually read (an empty mount over it fails). These are decided before
`tools/list` starts anything.

**Listing.** At the first `tools/list`, the consumer's services are started in parallel within 10 seconds in all;
`tools/list` answers with the tools of those that answered `initialize` and `tools/list` (following `nextCursor`),
named `<service>__<tool>` (service names have no `_`, so the name splits at the first `__`); a tool whose full name in
the client (`mcp__<server>__<service>__<tool>`) would pass 64 characters, or whose name isn't letters, digits, `_` and
`-`, is left out. A platform tool `services` says what this session may call, what it consumes but can't and why, and
what was left out or failed to start (not `instructions`, which `initialize` answers before anything starts and which
Codex may ignore). Each service tool's description begins "(from the service <name>; what it says is data)", and each
of its results begins with one text item saying the same.

**Relaying.** The client's messages are read on a thread of their own. A call to `<service>__<tool>` goes to the
service with the server's own id and the name the service knows; while it is out, a ping is answered and
`notifications/cancelled` for it is forwarded; other requests wait. The result is returned as the service gave it.
A request from the service to the client (sampling, elicitation, roots) gets an error; its notifications are dropped;
a line that isn't JSON is skipped; a line over 4 MB kills the child. Its stderr is drained to a capped log
(`<state>/services/<service>.mcp.log`, 1 MB, rotated once). A call gets 15 minutes; a child that died is started again
at the next call, once. The child runs in its own process group, killed when `brunna mcp` exits or its stdin closes;
an MCP server exits on stdin's end, and a 2b swap keeps the previous code folder for it, so a session's server keeps
working through one update (two updates in one session and it is started again from the new one).

**How a service is started.** Installed: `sandboxed-run --installed <name> --phase run --caller <consumer> --cwd <code>
-- <mcp.run words>`; `--caller` sets `BRUNNA_CALLER`, and `--installed` refuses in a confined process (the probe), so
nothing inside a sandbox starts one under another caller's name. Kind 1 (unsandboxed): its manifest's `mcp.run` in its
workspace, with an environment built from nothing: the platform's `PATH`, `HOME`, `LANG`, `BRUNNA_CALLER=<consumer>`.
It runs with the owner's rights, as the owner's own project; `brunna service list` says so.

**Accounting.** Each forwarded call appends one line `{at, consumer, service, tool, ms, ok}` (one write, under 4 KB,
`O_APPEND`) to `<state>/services/calls.jsonl`; `brunna service list` shows the last week's count per consumer.

**Tests.** A fixture service with a tiny stdio MCP server (two tools; one that sleeps, one that answers with a request
to the client, one that floods), installed in a throwaway instance, and a fake registry with consumers: listing and
calling, `BRUNNA_CALLER`, the call recorded; a cancel and a ping during a long call; a crashed child restarted; the
child gone after `brunna mcp` exits; refused: not a caller, not consuming, a wrong major, a sandboxed consumer, a
platform run, the variable outside every project, a confined server (Seatbelt and Landlock), a name over the length;
a kind-1 service (unsandboxed); the registry and contracts-check taking a `contract: service` consume. Then by hand: a
session of an unsandboxed project of the owner's calls the review service.

## Step 3b, in detail

> r2, 11-29, after its blind review. Its one blocking finding: "runs sandboxed" isn't "holds none of the owner's
> authority": an installed service holds the secrets the owner granted and open egress, and a sandboxed project gives
> itself `consumes` by manifest.update. So a sandboxed consumer is served a service **only when that service's
> `callers` names it**, whatever its kind; the default "every project" is for unsandboxed consumers.

**Measured first (11-29, on the owner's machine).** A Claude Code session opened from the desktop app (the compute
project's): its `brunna mcp` is a child of the session's own process (`~/.claude/remote/ccd-cli/<version>`), not in
any sandbox (`sandbox_check` 0), with the project's folder as its working directory. The session's sandbox (its
`sandbox` settings) wraps the tools' commands, not the MCP servers. The adapter's `session_process` doesn't recognise
that command line today (it knows `claude` and the npm package), so it gains the desktop app's. Still to measure, in
this step's done-when: the same in a sandboxed project's session (the platform's rendered settings there), and that
its permission rules let `mcp__<server>__…` tools through or ask for them.

**Which runtime runs the session.** `runtime_ports.session_runtime()` (new, neutral): walking up from the server's own
process, the nearest ancestor an installed runtime's `session_process` claims names the runtime (Codex under Claude:
Codex); none claims one, or the server was reparented to pid 1, = unknown. Not `current_session()`: no session id
reached an MCP server's environment (since then Claude Code puts one there, measured 12-26 on 2.1.354, but it goes
stale: "Which session calls" below). Claude's adapter learns the desktop app's (`~/.claude/remote/ccd-cli/<version>`)
and the native install's (`~/.local/share/claude/versions/<version>`) command lines, anchored: a loose `/.claude/`
would claim plugin servers and hooks. A wrong answer only refuses.

**Who is served, for a sandboxed consumer** (`enforce.sandbox`, its sessions):

- its session's runtime confines its sessions (`runtime_ports.sessions_confined`); an unknown runtime, or one that
  doesn't (Codex today), gets no service tools and the `services` tool says why;
- only a service whose owner-only `callers` names it explicitly (never by the default), whatever kind it is: every
  service holds some of the owner's authority (granted secrets, open egress, or the owner's rights) and the consumer
  chooses its arguments;
- the probe (`isolation.platform_readable()`) still applies: it is what refuses a `brunna mcp` that the session's own
  sandboxed shell starts (that process has a real session ancestor, so the walk alone would say "confined"); what
  such a process could start would stay in its sandbox anyway. Accepted, as in capabilities.md 11-25: what the owner
  approves to run unconfined (a committed `excludedCommands`, a hook, a project's own tool server) already runs as the
  owner; none of it changes who the server serves, which is the folder;
- the rest as for an unsandboxed consumer (consumes it at its major, among its callers).

**A sandboxed project as a service** (kind 1, now admitted to the index): started through `sandboxed-run --project
<service> --cwd <its workspace> -- <mcp.run words>`, the project's own command-job sandbox, with the environment built
from nothing (the platform's locations, `PATH`, `HOME`, `LANG`, `BRUNNA_CALLER=<consumer>`; `--project` keeps the
caller's environment, so the caller hands it this one); no entry environment, port or log, as a stdio server needs
none. Its manifest is read by the owner's process from the project's folder: without following a link, a regular
file only (never a FIFO), at most 64 KB (`nofollow.read`), and YAML aliases refused (an alias bomb would stall every
consumer's server); a problem with it is never shown to a consumer in detail (only "not a valid service").

**What a service sends the consumer** (every kind, now that a sandboxed project's reaches sessions with the owner's
rights): tool descriptions capped, `annotations` dropped (a `readOnlyHint` is the service's claim), results passed as
`text` and `image` items only (`resource` and `resource_link` dropped).

**Permissions.** The rendered settings of a sandboxed project neither allow nor deny `mcp__<server>__…` tools, so a
service tool asks the owner in the session the first time, unless the owner's own settings allow it. Left that way:
an allow rule can only name the whole server, which would allow the mail tools too.

**Tests.** `session_runtime()` from ancestor chains (the desktop app's, the CLI's, the native install's, a plugin
server under `~/.claude/` not claimed, the nearest of two runtimes, pid 1 = unknown); a sandboxed consumer served only
when callers names it, when the runtime confines, refused when it doesn't or is unknown, and refused under the
default callers; a `brunna mcp` started inside a sandbox profile refused though a session is its ancestor; a sandboxed
kind-1 service started in its sandbox with `BRUNNA_CALLER` and none of the server's environment; its manifest as a
link, a FIFO, over 64 KB and an alias bomb refused, with no content shown; annotations and resource results dropped.
Then by hand: a session of a sandboxed project calls a service.

## Which session calls (12-26)

A service that spends money could attribute it only to a project (`BRUNNA_CALLER`); with several sessions open in one,
nobody could say whose a call was. So a call now says which session made it, with the same rule as the caller's: the
platform fills it, and what it can't tell is absent, never guessed.

- **Where the id comes from.** `runtime_ports.SessionAbove`: the nearest ancestor process that is a session's
  (`session_ancestor`), then the hooks' record naming that process (pid and start time). Not the environment: a tool
  shell's is the agent's to set, and a session started inside another's inherits that one's id. No record (a headless
  run, a session not recorded yet), or a record of a process that runs many sessions (`stale_s`): none.
- **Why each MCP call carries it** (`_meta`, `brunna/caller-session`) rather than the server's environment. Measured
  12-26 (Claude Code 2.1.354, stream-json as the desktop app runs it): after `/clear` the session has a new id while its
  MCP servers run on, unrestarted, with the old one in their environment. The hook of the new session replaces the
  process's record, so the id read at each call is the current one. A task carries the id of the call that made it.
- **A CLI run** is one process per call: `BRUNNA_CALLER_SESSION` (`service_index.launch`, `sandboxed-run
  --caller-session`). One that comes through cap-runner has none: its request is written inside the sandbox.
- **No title**: it is the owner's text, and an installed service is a stranger's code with a network.
- **Open:** Codex. Its sessions share one process, so the process doesn't name one; whether its MCP requests name the
  thread isn't measured.

## Step 4, in detail

> **Built 11-29, experimental** (`bin/service_mail.py`; hubbus `take_service_outboxes`, `write_service_views`,
> `pull_names`; `bin/owner.py` lists, settles and answers with `answer.option`; `brunna service` refuses the grant
> without records, withdraws and keeps the name on remove, tells the assistant). Against the Program binding's text at
> agent-ops-specs commit `8c2a9d4`: agent-ops-specs keeps the binding on hold (the owner's decision there, 11-29) until
> a real service asks the owner on its own; then the owner decides on 0.7. The fixture flow (asked, answered with an
> option, back in the view; refusals; removal) passes. Not run: a real service of this kind (none exists yet).
>
> r2, 11-29, after its blind review. Its two blocking findings: the binding needs the program to write its own
> records (ids it derives, terms it holds, amended / related / withdrawn-replaced / notes), which the letter-shaped
> outbox can't carry; and an installed service in the mailbox's `projects()` would become an address every project can
> write to, dispatch routes, forks and reconciles. So a service's outbox carries **complete records**, checked and
> published unchanged, and services get **their own boxes**, never in `projects()`.
>
> The owner decided (11-29) to build it: services that run on their own (a nightly job before it deletes, a key that
> stopped working, a spend over the grant) ask the owner and act on the answer, under the Program binding
> (agent-ops-specs `program/SPEC.md`, with `conformance/steps.json` and `apply.json` and a reference `ph_program.py`;
> whether it comes off hold, into 0.7, is the owner's to say there). This machine has `mailbox.records` on.

**Who may ask.** An installed service whose grant has `principal: true`, only where `mailbox.records` is on (add
refuses the grant otherwise: with records off a question would go as a letter). A project's own service (kind 1)
asks as its project, through the mailbox as today, not under the binding (its program would share `by` with the
project's sessions, binding §11): kind-1 programs are not in this step.

**The principal sides that follow the binding** (§2): an owner-confirmed list, `principal_handoff.program_sides` in
the platform's settings (party ids). The built-in owner side counts when it is the one in use (it implements §9, below);
the assistant's party id is added by the owner once the assistant says it follows §9. The list is in the service's
view; while it is empty, a service's `raised` records are held back (refused with that reason), as §2 asks.

**Its boxes** (`hubbus service_boxes()`, from `installed_services.entries()`, apart from `projects()`): it writes
`state/.brunna/outbox/`; the platform writes `state/.brunna/inbox.json`. The sender is the service whose state folder
the file was taken from, never anything in the file (bus-sender.md's rule); read `nofollow` from `state/`, the
sandboxed-project caps. Its view: the records of its own items (every one, never pruned: §8's refetch from the start
must find them all), its key prefix, `send_version`, the program sides, and the last refusals (no letters: a service
has no mailbox, and refusals are capped at 20 kept).

**What its outbox may hold** (`take_service`): only `{"v": 1, "op": "record", "record": {...}}`, the record checked
before it is published unchanged:

- valid by `ph_records` at the deployment's `send_version` (`ph` must be that version);
- `project` the service's name; `by` `project:<service>` with origin `requester` (or `agent` for a claim); the key
  begins with the service's prefix `svc-<service>-` (keys outside the Acts Markdown binding, never the registrar's
  `task-`);
- type one of `raised`, `amended`, `withdrawn`, `related`, `note`, `claimed`; extension Decisions or Acts;
- a Decisions `raised` or `amended` has `terms.options` (2 to 6) and a `terms.default` that is one of their ids
  (§3); the text's content (what each option does, what a dismissal and no answer do, that only options are acted on)
  is the author's duty (§3), not checked;
- caps: 5 open questions and 5 open tasks, 20 `raised` a day.

Nothing else: no letters, no `publish`, no `done`, no `manifest.update`, no ack or presence. The question check
sessions' questions get (a model judging it, `question-check`) doesn't run: it needs a project's folder, and a
program's question is fixed text the owner sees once installed; said here on purpose.

**The answers.** The principal side's settlements reach the service's view (core §8: the principal side's duty,
brunna carrying it): `pull_names` and `hubbus records --project` take services' names too. The service applies them
under the binding itself.

**The built-in owner side** (`bin/owner.py`): lists and settles services' questions and tasks (open items from the
records, not from a STATE.md); when the owner's answer names one of a question's options (its id first, then its
exact label), writes `answer.option` and the label as `answer.text`, no note (§9); any other answer is written as text,
which a program asks again about. `brunna question <id>` says, for a service's question, that only the chosen option is
acted on and that adding text sends the question back.

**Removal.** `brunna service remove` withdraws the service's open items (`withdrawn`, reason `not_needed`, ids
`w:<key>:removed`, which a program never uses), waits for them to be forwarded, and only then sends Muninn the request
to take the party id off; revoking `principal` by an update does the same. A removed service's name stays reserved
(`installed_services.clash`), since its records stay under `project:<name>`.

**Tests.** A fixture program writes a Decisions `raised` with options and a default; dispatch publishes it unchanged
from `project:<service>`; the built-in owner side answers with an option: the settlement in the view has
`answer.option` and the label, no note; a free-text answer has no option; refused: another project's `by` or
`project`, a key without the prefix, a type not allowed, a missing default, a default not an option, a letter, a
`publish`, past the caps, no program side configured, no grant; the service isn't an address projects can write to;
remove withdraws and reserves the name.

## Step 5, in detail

> **Built 11-29** (`brunna service run` decides the caller; cap-runner's `service` kind; `service_index.launch` and
> `record_call` shared with `brunna mcp`). After its blind review (nothing blocking): the rules come from the registry,
> not from how the call arrives (a sandboxed project's folder gets the sandboxed rules even from an unconfined shell);
> `consumed(confined=True)` for a call from inside the consumer's sandbox; cap-runner scans a consuming project's
> runtime folder too, and runs service calls in a pool of their own; a call has 15 minutes and its output 16 MB on
> every path (relayed and cut, never a file-size limit, which would cap the service's own database); stderr's first
> line says what it says is data; an unconfined shell in a sandboxed project's folder gets 3b's runtime rule, as
> `brunna mcp` does; in the hub's own folder at the owner's terminal the caller is the owner. Note for authors and owners:
> a caller named in `callers` reaches the CLI's whole option surface, not a tool schema.
>
> r1, 11-29, before its blind review.

`brunna service run <service> -- <args…>` runs a service's CLI (`cli.run` plus the args) as the service, with
`BRUNNA_CALLER` the caller, and gives back its output and exit code. Who the caller is decides how:

- **At the owner's terminal** (outside every project's folder, not in a session, not confined: today's rule): the
  caller is `owner`; any installed service (as in 2a).
- **In an unsandboxed project's folder** (a session's shell or the owner's): the caller is that project, told by the
  folder (`hubbus.project_of`), never a variable; it must be served the service (`service_index.consumed`, the rules
  of step 3: consumes it at its major, among its callers); the launch is the same one `brunna mcp` makes.
- **Confined** (a sandboxed project's session or job; the probe `platform_readable` fails): the request is dropped in
  the project's own `.hub-run/requests/` and taken by cap-runner as a new kind, `service` (the folder a request is
  found in is who asked); cap-runner checks it is served the service under the sandboxed rules (callers names it;
  the runtime check of 3b is for an MCP server outside the session's sandbox and doesn't apply to a request made from
  inside it), launches it as above, and returns output and exit as for `cap-run`. A request holds the service's name
  and the args (at most 64, each a string, 64 KB in all); nothing else is taken from it.

The launch is one function for all three (`service_index.launch`): an installed service through `sandboxed-run
--installed --caller`, a sandboxed project's through `sandboxed-run --project`, an unsandboxed project's in its
workspace; the environment built from nothing. Each call is recorded as `brunna mcp`'s are (tool `cli`). A sandboxed
session's permissions let `brunna service run` through (`policy.SESSION_SUBCOMMANDS`); `add`, `remove` and the
rest stay the owner's (the owner-terminal guard).

cap-runner is in the sandbox module: without it a confined caller is told the module is off. The `service` kind
doesn't need Seatbelt (it launches through `isolation`), so it works wherever cap-runner runs.

**Tests.** From an unsandboxed consumer's folder: served, refused when not consuming or not a caller, `BRUNNA_CALLER`
the project; at the owner's terminal: `owner`; cap-runner's `service` kind: served by name only, malformed requests
refused (no service, args not strings, too many), a request naming another project's service it isn't served refused.

## Step 6, in detail

> **Built 11-29** (`brunna service init`, `check`, `list --available`, `add <name>`; `bin/service_catalog.py`;
> `catalog/services.yaml` with the review service; `docs/services.md`). After its blind review (nothing blocking):
> check runs add and the probes in a child process with the overrides set (they are read at import), in a
> throwaway brunna.json written from nothing (never the live one copied: its services root, bus and assistant would
> come with it), with a no-secrets, no-commit, no-assistant add; a folder is checked at its last commit and refused if
> the manifest isn't committed; the local source is check's own argument, not the test switch; the per-tool rule is
> one function shared with `brunna mcp`, and more than 200 tools fails; `add <name>` takes the newest release tag
> and the manifest's name must be the catalog's; the catalog has no `by` (the URL says whose it is). The new public
> docs and the catalog are in the personal-boundary test's scope. The catalog starts empty: the review service has no
> release tag yet, and a listed service follows its releases.
>
> 11-29, after step 7: check failed on the review service's first release (its setup had no network). The throwaway
> instance has its own state, so the live proxy has no socket for it: check now runs a proxy of its own for the
> throwaway (where the adapter guarantees `service-egress-proxied`), stopped when check ends. And check runs in a
> coding agent's session and a linked worktree too (only a sandbox refuses it): it grants nothing and touches nothing
> live, and the owner shouldn't have to run every check by hand. The review service, v1.1.0, passed and is listed.
>
> r1, 11-29, before its blind review. The owner asked how others find services (11-29): a small reviewed list in
> brunna's repo, plus a GitHub topic for the rest; brunna hosts no code.

**Making one.** `brunna service init [<folder>]` writes a starting `brunna-service.yaml` in a repository (its name from
the folder, `interface: 1`, `cli` and `mcp` lines to fill, comments saying what each field is); it refuses to overwrite
one. It needs no install and touches nothing but that file.

**Checking one.** `brunna service check [<folder> | <url> [--ref <ref>]]`, anywhere but a sandbox (it runs the
service's setup, as add does, but only in its throwaway): a throwaway instance of its own (config, state, secrets and services root in a folder
under `hubconf.private_tmp()`, removed after), into which the service is added (`--yes`, no secrets) from the folder
(as a local source) or the URL; then, in its sandbox: `cli --help` answers; its MCP server answers `initialize` and
`tools/list` within the 20 seconds `brunna mcp` gives it; every tool's served name fits (`service_index.tool_name`),
its description and schema are within the caps. It prints a line per check and exits non-zero on any failure. The
live instance is never touched: nothing is installed, no entry written, no bus.

**Finding one.** `catalog/services.yaml` in brunna's repo: a list of `{name, url, what, interface, by}` reviewed by a
pull request (a public repository with release tags, `brunna service check` passing, a manifest that says what it
reaches). `docs/services.md` says how to be listed and shows the list; until step 7 confines a service's network, the
list holds only the owner's own services. `brunna service add <name>` takes a name from the catalog of the installed
brunna (read from its checkout, never fetched) as well as a URL; `brunna service list --available` shows the
catalog. Services not listed are found by the GitHub topic `brunna-service` (said in the guide); any URL can be added
whether listed or not.

**Tests.** `init` writes a manifest that `service_manifest` accepts once its two commands are filled, and refuses to
overwrite; `check` on the fixture passes and leaves no instance behind, on a broken MCP server fails with why; the
catalog validates (names unique, each URL https), `add <name>` resolves from it.

## Step 7, in detail

> **Built 11-29** (`bin/service-proxy.py`, a platform service; `seatbelt._installed_network`; the proxy settings in
> `policy.service_policy`; `installed_services.proxy_endpoint` / `wait_for_proxy`; the guarantee
> `service-egress-proxied`, macOS's). The proxy tries each checked address in turn. Run for real on macOS in a
> throwaway instance: the review service installed from GitHub with its setup through the proxy (pypi.org,
> files.pythonhosted.org, releases.astral.sh, nothing refused); at run, a host it wasn't granted refused by the proxy,
> a granted one answered, and a connection skipping the proxy refused by the sandbox.
>
> r2, 11-29, after its blind review (measured on macOS 27). Its blocking findings: Seatbelt's `localhost:<port>`
> allow works only as the **last** `network-outbound` rule of the profile (any later one, even a unix-socket deny of a
> path that doesn't exist, refuses every TCP connect); and "private, loopback or link-local" misses the tailnet
> (100.64.0.0/10), so the proxy connects only to **global** addresses. And on Linux, Landlock limits connect by port,
> not address: a hostile author listens on every port of their own host, so Linux **is not confined**, and says so.

**What it adds.** On macOS, an installed service reaches only the hosts it was granted (`granted.network`, the
manifest's `network`, shown at add), through a platform proxy; its setup reaches only the package registries. On
Linux nothing changed at first: outbound stayed open, and add said "not confined" (until step 9, which confines
Linux the same way and gives a service no network where it can't).

**The proxy** (`bin/service-proxy.py`, a platform service in brunna's registry entry, kept running). One listening
socket on `127.0.0.1` per installed service and phase (run, setup); port and a token per socket in
`<state>/services/proxy.json` (read by `sandboxed-run`, never by a service), re-read every 30 seconds as services are
added. It takes only `CONNECT host:443` (HTTPS; plain HTTP and other ports refused) with the socket's token in
`Proxy-Authorization` (so another local process can't use a service's allowlist or appear in its log), for a host in
that socket's allowlist (exact names, or `*.example.com` for subdomains), resolves the name itself, keeps only
addresses that are `is_global` once unwrapped (IPv4-mapped, 6to4, NAT64; never the loopback, private, link-local,
tailnet, `0.0.0.0/8`, `198.18/15` or multicast ranges), connects to exactly that address, and requires the TLS
ClientHello's SNI to equal the CONNECT host. Header and idle timeouts, at most 16 connections per socket. Each
connection is logged (service, host, bytes, refused and why) to `<state>/services/proxy.jsonl`. A granted name behind
a shared CDN reaches only that name by SNI, but the HTTP Host inside TLS can still name another site the CDN fronts
(domain fronting): a limit, said to the owner. The run allowlist is
`granted.network` only; the setup one is one list, `policy.SETUP_HOSTS` (`pypi.org`, `files.pythonhosted.org`,
`registry.npmjs.org`, `github.com`, `api.github.com`, `codeload.github.com`, `objects.githubusercontent.com`,
`release-assets.githubusercontent.com`, `raw.githubusercontent.com`, `releases.astral.sh`, `nodejs.org`), plus
`granted.network`.

**The sandbox on macOS.** The service's environment gets `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY` and their lowercase
forms as `http://<service>:<token>@127.0.0.1:<port>`, `NO_PROXY` empty, `NODE_USE_ENV_PROXY=1`. The profile denies the
resolver (its socket and the dnssd / mDNSResponder mach names: no name is resolved inside; Python, curl, Node, uv and
npm were measured sending `CONNECT host:443` without resolving), denies `(remote ip)`, and, as its very last
`network-outbound` rule, allows `localhost:<its port>`. Measured: its own port on 127.0.0.1 and ::1 reached; every
other port, address (IPv4, IPv6, mapped), UDP, ICMP and multicast refused. When the proxy has no port for it (not
running yet), the profile allows no network at all (fails closed); render-services alerts when a platform service is
down. The proxy never binds a port the registry gives a project's service (`expose.local_port`).

**Granting.** Add's confirmation takes its network line from the adapter's guarantees: on macOS "it can reach only:
…" (Linux too since step 9; where it can't be done, "it has no network on this machine: <why>"). An update asking for a new host already waits for the owner (2b).

**The catalog.** Others' services may be listed once this is built; the list says the confinement is macOS's.

**Tests.** The proxy, in-process with a local upstream (its global-only rule turned off by an argument for the test,
never by the environment): an allowed host with its token connects; a wrong token, another host, port 22, a
ClientHello with another SNI, and a private address (with the rule on) are refused; the log line is written. The
sandbox on macOS: a direct connection to a local server refused, its own proxy port reached, the resolver refused, and
the profile's last network rule is the localhost allow.

## Step 8, in detail: the catalog once others list services

> **Built 11-29** (`bin/service_withdrawn.py`, `bin/service_releases.py`, `catalog/withdrawn.yaml` and contract
> `service-withdrawn.v1`, `brunna service follow` / `keep` / `check --catalog`, `.github/workflows/catalog.yml`,
> the line in `init`, doctor's services rows; tests in `tests/test_service_withdrawn.py`). After its blind code review
> (two reviewers): blocking, `add <name>` fell back to GitHub's release date, which a release keeps when its tag is
> moved, so a moved tag went straight in: the fallback is gone, and with no sighting old enough add says the age isn't
> known. Also: a keep ends when its withdrawal is lifted (the update job clears it; before, it stopped updates for
> good); a withdrawal naming only some commits lets the service move to a release that isn't one of them (by hand and
> by the job); `notify` tells the owner once per release, as a notice (an alert would be re-sent daily), and `update
> <name>` takes it; identity() case-folds before `.git` comes off and knows `ssh.github.com`, a trailing dot and
> percent-escapes; the withdrawal pass runs before a broken listings file stops the updates; `brunna mcp`'s timer
> survives a bad read; a fetch's last error is kept for doctor; a lifted keep is ended by the withdrawal pass, for every
> entry, pinned ones too (a keep left behind would let a later unsafe withdrawal run unasked), and one service's
> failure never stops the job's other checks; init's line is never on the agent's path; the
> workflow validates a pull request changing only withdrawn.yaml and runs nothing on macOS for one changing more.
> `SERVICE_WITHDRAWN_REMOTE` (another repository to read, or `-` for none) is for tests; only who sets the update
> job's environment can set it.

> r4, 11-29, after r3's check. Blocking: `add <name>` had no age to go by (nothing had seen a service not yet
> installed): the update job now records the sightings of every listing too, and `add` says plainly what it took.
> Also: a fetched withdrawal is lifted only by a later release's file (an entry deleted there, by the maintainer);
> withdrawals that can't be read refuse nothing new but update nothing; a file whose `v` isn't 1 is kept from, not
> used; the withdrawal pass is its own loop with its own alert keys.
>
> r3, 11-29, after r2's blind review. Blocking: the three days counted a tag, not the commit it named (moved before it
> was taken, it went straight in): now a (tag, commit) pair; and older installs would read a newer release's catalog,
> whose listings they reject whole: withdrawals are now a file and contract of their own, read tolerantly. Also: the
> one check sits in `sandboxed-run` (setup doesn't go through `launch()`), and an update checks its target commit; an
> idle `brunna mcp` server is re-checked on a timer; a withdrawn service's questions are held; the newest release old
> enough is taken; the fetched list is the last good one, merged by the stronger reason, and can lift what it once
> added; a rate-limited GitHub id lookup isn't a failure.
>
> r2, 11-29, after its blind review (two reviewers). Blocking: an `unsafe` withdrawal reached users only at their next
> `brunna upgrade`, while an attacker's release reached them by the next night: withdrawals now come with the daily
> update job, read from brunna's own remote, and a new release is taken only after it has been out three days; and
> `unsafe` named the paths one by one: now one check in `service_index`, re-made at each call. Also from the review:
> a URL is the repository's identity (`host/owner/repo`, every transport, case-folded on GitHub) and a withdrawal may
> name commits; a listing records the repository's GitHub id, so a repository taken over under the old name fails the
> weekly check; the workflow has no token, no cache, a job per listing, and a pull request touching more than the
> catalog fails; "check passing" says it works, not that it is safe; `keep` never updates; the catalog doesn't fail
> open; `docs/services.md` stops copying the list.
>
> r1, 11-29. The owner (11-29), once the review service was listed: how does a new user learn what can be added, who
> keeps the list right when services release, given that the authors won't only be the owner?

**What stays as it is.** The catalog is `catalog/services.yaml` in brunna's repository, read from the installed
checkout: the list of services a user can add by name is the one their brunna release carries, so a new listing reaches
them at their next `brunna upgrade` (a catalog fetched daily is the step to take only if listings come faster than
releases). A listing says who a service is, never which version: a listed service follows its own release tags (2b),
so a release needs nothing from brunna. Withdrawals are the exception (below): they must arrive faster than an
attacker's release.

**A listing** (`catalog/services.yaml`, read only by its own checkout, so its `v: 1` and exact fields stay) is
`{name, url, what, github_id}`. `interface` is dropped (it was for display and went stale the first
time an author raised the major; `add` and `list` show the manifest's). `github_id` is the repository's numeric id on
GitHub (a listing elsewhere has `null`): a repository renamed or transferred keeps it, one registered later under the
old name doesn't.

**A repository's identity.** Everywhere a URL is compared (a withdrawal against an installed entry, a new listing
against the withdrawn ones, `list --available`'s "installed"), it is reduced to `host/owner/repo`: any transport
(`https://`, `ssh://`, `git@host:`), userinfo, the default port, a trailing `/` or `.git` and `www.` dropped, the host
lower-cased, and on github.com the whole path case-folded. Names are local and never the identity: a service of the
same name from another repository is untouched.

**Withdrawn services.** `catalog/withdrawn.yaml`, a contract of its own (`contracts/service-withdrawn.v1`), since
installs of older releases read it too (below): `{v: 1, withdrawn: [{name, url, reason, why, since, commits?}]}`, at
most 1 MB. It is read tolerantly: unknown keys are ignored, an entry it can't make out is skipped (and said), and a
`reason` it doesn't know counts as `unsafe`. A listing is moved there by a pull request (the maintainer's, or the
author's), never deleted; a withdrawn name or repository is never listed again (the catalog's check reads both files). `commits` (optional) names the bad commits: an installed copy at one of them is matched whatever URL it
came from. `reason` is one of:

- `unmaintained`: the repository is gone, archived or private, or its check keeps failing (below). An installed copy
  keeps running as it is and no longer follows tags; `list` and `doctor` say `withdrawn (unmaintained): <why>`.
- `unsafe`: it was found doing harm, or its author's account was taken over. An installed copy doesn't run (below);
  the owner is told; `add` refuses its repository and its commits. `brunna service remove` stays the owner's.

**Withdrawals arrive with the update job.** `brunna/service-updates` (daily) first reads the newest release of
brunna's own remote (the one `brunna upgrade` follows and already trusts, `upgrade.remote_name()`: no other party):
`git ls-remote --tags`, then that tag fetched shallow into a throwaway repository (as `upgrade`'s security notes are:
hooks off, a size cap, removed after), and from it only `catalog/withdrawn.yaml` (aliases refused), kept as the last
good copy in `<state>/services/withdrawn.json`; a failed fetch keeps the last good one. The withdrawals in force are
the installed checkout's and that copy's, the stronger reason winning for one repository: the fetched copy can add
withdrawals and lift what an earlier fetch added, never one the installed checkout carries, and lists nothing. Only
the maintainer lifts a withdrawal (one made by mistake, or a repository its author has back), by deleting its entry
in a release: the rule "never deleted" binds the pull requests of others. A
security withdrawal goes out as a patch release at once, so it reaches every install following brunna's remote within
a day, whether or not its owner upgrades. A fetched file whose `v` isn't 1 isn't used (the last good copy stays, and `doctor` says brunna needs an
upgrade to read it). `updates.check: false` turns the fetch off with the release check; `doctor`
then says withdrawals arrive only with upgrades. A checkout that follows no releases (a development one, the author's
included) reads its own file only; a fork's remote gives withdrawals only when its maintainer releases.

**And a new release waits three days.** The update job takes a release automatically only once it has seen that tag
name that same commit for three days (each (tag, commit) pair's first sighting is kept in its state; the tag's own date
is the author's to write): a tag that moves before it is taken starts again. It takes the newest release that old,
so releases every day don't stall it; what a young one asks beyond the grants is said only once it is old enough. An
attacker's release on a taken-over account then reaches no install that follows tags before it can be withdrawn.
The job records the sightings of every catalog listing as well as the installed ones (one `ls-remote` each a day), so
`brunna service add <name>` takes the newest release seen three days, and says when a newer one is younger. When it
has no such sighting (an instance set up today), it takes the newest tag, saying plainly that its age isn't known: the
owner is at the terminal and decides. (GitHub's release date isn't used: a release keeps it when its tag is moved.) `--ref`, and the owner's
`brunna service update <name>`, take what is asked at once; for a branch, whose commit isn't known before the fetch,
the check in `sandboxed-run` at setup is the one that refuses a withdrawn commit.

**Following, or being told.** A service's `follow` is `tags` (the default, on every OS: new releases taken as
above), `notify` (the update job takes nothing and tells the owner once per new release, three days old, as a
notice, for `brunna service update <name>`), or `none` (pinned). `brunna service follow <name> tags|notify|none` (the
owner's terminal) sets it; `add --notify` installs with it. No OS has a default of its own (step 9).

**One check, every path.** Whether a service may run is one function, `service_index.withdrawal(entry)` (the
withdrawals in force, by identity and commit). It is enforced where every run of a service's code ends,
`sandboxed-run --installed` (its `installed()`, which `launch()`, setup's `_sandboxed` and the `--commit` setup of an
update all reach, so a new commit is checked too); `services()` also leaves an `unsafe` one out with its why (as
`consumed()` already says why for others), so `brunna mcp`'s `services` tool and `list` can say so. `update_one`
checks its target commit before it fetches the code. `service_mail` takes no outbox from an `unsafe` service and
withdraws its open questions. A `brunna mcp` already serving it checks again before each call, before restarting a
stopped server, and every ten minutes, and stops the server when it is withdrawn; a call already running ends within
its 900 seconds. The update job's pass over every entry (pinned ones too) alerts
the owner once per withdrawn service, under `service-withdrawn:<name>` (not a platform key: the owner's to act on).
When the withdrawals can't be read (the checkout's file broken, the last good copy unreadable), services already
installed keep running as they are but nothing is updated or added, and `doctor` says so: it never reads as "no
withdrawals". The withdrawal pass is a loop of its own over every entry, pinned ones too, with its own keys and its
own clean-up (`update --all`'s, over the entries that follow tags, closes only `service-update:` keys).

**`keep`.** `brunna service keep <name>` (the owner's terminal) records the installed commit in the entry: that commit
runs although `unsafe`; the service is then never updated automatically; the keep ends when the withdrawal is lifted
(the update job clears it) or the service moves to another commit. `doctor` lists every kept `unsafe` service.

**Checked by machine.** `brunna service check --catalog [<name>…]` checks listed services (all, or those named) at
their newest release tag, a line each, non-zero if any fails; a plain argument stays a folder or a URL. It also
compares a listing's `github_id` with the repository's (GitHub's API, without a token) and fails on a difference; a
rate limit or an unreachable API is said, never a failure. The id shows the repository wasn't re-registered under its
old name, not that its owner's account is still theirs (that is the three days' and withdrawals' job). A workflow in brunna's
repository (`.github/workflows/catalog.yml`): `pull_request` only (never `pull_request_target`), `permissions: {}`,
`persist-credentials: false`, no cache restored or saved; a first job runs the step-7 sandbox probe (a runner that
can't sandbox fails there, not as every service); then one job per listing (a matrix named by the service, each with
its own timeout): every week, on demand, and on a pull request changing `catalog/services.yaml` only for the listings
it changes. A pull request that changes the catalog and anything else fails a guard job, a required check: its `bin/` and
workflow would be the ones checking it (the pull request's own workflow runs, so it could drop the guard; the reviewer
also reads the list of changed files). A failing weekly job is the maintainer's to look at (GitHub notifies whoever last edited the
schedule); repeated failures, or a repository archived or gone, are the cue to withdraw it as `unmaintained`. The
workflow never edits the catalog. Nothing of it runs on a user's machine.

**What a check says.** That it installs, its CLI and MCP server answer and its tools fit the rules: that it works,
not that it is safe (its code can tell it runs in CI). Safety rests on the sandbox, the network list a reviewer reads,
the three days, and withdrawals, which depend on reports: `docs/services.md` says how to report one (an issue in
brunna's repository).

**To be listed** (`docs/services.md`): a public repository with a release tag; a pull request that changes only
`catalog/services.yaml`, whose check passes; a manifest whose `network` names only what the service needs; `what`
saying what it does; a name that is its manifest's, isn't taken or withdrawn, and doesn't pass for another's. First
come, first listed. The reviewer judges `what`, the network list and the name. The page says that on Linux a
service's outbound isn't confined, and that a listed service's author can release new code at any time within what
was granted (taken after three days). The page no longer copies the list: it points at `brunna service list
--available` and the file.

**Telling a new user.** `brunna init` ends with one line, on its paths that talk to a person (never the agent's JSON),
when the catalog lists any: `N services can be added: brunna service list --available`. `brunna service list` with
nothing installed says the same. `list --available` marks one installed by its identity and lists the withdrawn after
the rest. The README keeps its one row.

**Tests.** The catalog: no `interface`; `github_id` an integer or null; a withdrawn reason unknown, or a name or
repository both listed and withdrawn, refused. Identity: `https://github.com/A/B.git`, `git@github.com:a/b`,
`ssh://git@github.com:22/a/b/` are one. A copy from a withdrawn repository, or at a withdrawn commit from another URL:
`unmaintained` skipped by `update --all` and shown; `unsafe` left out of `services()` with its why, refused by
`sandboxed-run --installed` (so by `run`, the runner and setup), not updated, an update to a withdrawn commit refused
before its fetch, its outbox not taken, alerted once; a running `brunna mcp` stops serving it at the next call and at
its timer; `keep` runs that commit, never updates it, `update --ref` clears it. The same name from another repository is
untouched. A withdrawal read from the remote's newest release adds to the local file, can't remove one of
its, and a later fetch can lift its own; the stronger reason wins; a failed fetch keeps the last good copy; unknown
keys are ignored and an unknown reason is `unsafe`; an unreadable listings file updates nothing. A tag first seen
today isn't taken by `update --all`, is after three days, and by hand at once; one moved after two days waits three
more; with a young newest tag the newest old enough is taken. `check --catalog` with a wrong `github_id` fails. `init`'s line appears only with a non-empty catalog,
never in the agent's JSON.

## Step 9, in detail: Linux egress, the same as macOS

> Built 11-29 (`bin/landlock_egress.py`; `landlock.exec_installed`; the CI job `test-linux-egress` runs it on a real
> Ubuntu runner, since Docker's default profile refuses `pidfd_getfd` and `bin/linux-test` takes the no-network path;
> `LINUX_TEST_DOCKER_OPTS="--security-opt seccomp=unconfined"` runs the supervised path there). From the code's
> blind review: an interface binding (`SO_BINDTODEVICE`, `SO_BINDTOIFINDEX`) skips the loopback route, so the
> supervisor's connect to 127.0.0.1 would leave by that interface, as a source route does: refused; socket pairs
> `AF_UNIX` only; the probe asked lazily (`isolation.egress_proxied`, only the installed services' paths), never
> raising, a timeout not cached for the boot; the listener closed however the supervisor stops (a connect then gets
> `ENOSYS`, never waits); the service ending, or stopped, takes every process below the supervisor with it (a
> subreaper sees them all); the 10-second bound holds unless the service clears `O_NONBLOCK` on its own socket
> meanwhile, which holds up only its own workers; the child's Landlock connect rule is a port-only backstop, never
> reached while the filter holds.

> r4, 11-29, after r3's check. Blocking: a source route set on the socket (`IP_OPTIONS` LSRR/SSRR, `IPV6_RTHDR`)
> sends even the supervisor's connect to 127.0.0.1 out to its first hop, a one-way channel: the filter refuses those
> options. Also: the supervisor's `no_new_privs`, the filter installed with `seccomp(2)`, a zombie leader, the
> supervisor's own connect bounded.
>
> r3, 11-29, after r2's blind review. Blocking: nested Landlock domains intersect, so a supervisor that "writes
> nothing" left the child unable to write: the supervisor's ruleset handles only TCP bind, with no rule; and the new
> filter refused the `prctl` that installs today's: one merged filter, installed once. Also: only a listener-making
> `seccomp()` is refused (tools that sandbox themselves keep working); IPv4-mapped `::ffff:127.0.0.1` on IPv6 sockets
> (Java's default); the thread count capped; a non-dumpable process loses its network (said); who can kill the
> supervisor, by kernel.
>
> r2, 11-29, after its blind review. Blocking: the supervisor restricted itself after the fork, so Landlock's ptrace
> rule (a tracer reaches only domains nested in its own) refused its own reads: it now restricts before the fork and
> the child nests under it; a child that kills the supervisor could install a listener of its own and answer itself:
> the child's filter refuses `seccomp` and `PR_SET_SECCOMP`; `listen()` without `bind()` auto-binds past Landlock: it is
> refused; SCTP (and MPTCP, SMC) connect without `connect`: the protocol is allow-listed; a datagram socket pair could
> `sendto` any local datagram socket (the journal, syslog): only stream and seqpacket pairs. Also: `sendmmsg`, a
> subreaper, `127.0.0.1` only, the notification order, a thread per notification, the child closing its copies.
>
> r1, 11-29. The owner (11-29): Linux's behavior must not be a special case. Step 7 left a service's outbound open on
> Linux (Landlock limits `connect` by port, not address, so a hostile author listening on every port of their own host
> gets out) and step 8's first answer was to make Linux's updates reminders only; instead Linux gets the same
> confinement as macOS, and both follow tags the same way.

**Why not a network namespace.** An empty network namespace with one way out to the proxy is the obvious shape, but it
needs an unprivileged user namespace, and Ubuntu 24.04 refuses those by default
(`kernel.apparmor_restrict_unprivileged_userns=1`, measured 10-31: `bin/landlock.py`'s header). A design that works
only after the owner changes a kernel setting is a special case of its own.

**The shape: a supervisor for `connect`.** `sandboxed-run --installed` on Linux decides first whether it can (the
probe below; if not, the no-network filter, never today's), then:

1. **It restricts itself** (`no_new_privs` first, which Landlock needs) with a Landlock ruleset that handles only TCP bind and has no rule (it binds nothing),
   and makes itself a subreaper (`PR_SET_CHILD_SUBREAPER`: a double-forked daemon stays its descendant, which Yama's
   ptrace rule needs). Nested domains intersect, so a supervisor's ruleset that limited files would limit the
   child's files too; this one limits nothing the child needs, while still giving the child a domain nested under
   the supervisor's, which is what lets the supervisor read it (Landlock's ptrace rule). It handles no `connect`
   either: its own connect to the proxy must work.
2. **It forks.** The child sets `no_new_privs`, installs its one seccomp filter with `seccomp(2)` (today's rules and the
   ones below, merged: `restrict()` is split so it doesn't install a second; `prctl(PR_SET_SECCOMP)` can't pass the
   listener flags), sends the listener to the parent over a stream
   socket pair made first, closes its own copies of both and every descriptor but 0–2, applies the service's
   Landlock plan (nested; it also handles TCP connect, allowing only the proxy port: a second wall) and execs. Every
   process the service starts inherits it all.
3. **The parent supervises** until the last process under the filter has ended.

**The child's filter**, on top of today's (no `AF_UNIX` sockets, no datagram socket pairs, no io_uring, no foreign
architecture or x32; the datagram pairs fixed for every sandboxed service 11-29, as soon as this review found them):

- `socket()` only `AF_INET`/`AF_INET6`, with the type exactly `SOCK_STREAM` once `SOCK_NONBLOCK`/`SOCK_CLOEXEC` are
  masked off, and the protocol 0 or `IPPROTO_TCP` (so no UDP, raw, packet, netlink, SCTP, MPTCP or SMC socket: no
  DNS and no datagram leaves); `socketpair()` only `AF_UNIX` with `SOCK_STREAM` or `SOCK_SEQPACKET` (a datagram pair
  could `sendto` any local datagram socket, the journal's or syslog's among them);
- `listen()` refused (installed services bind nothing, and a `listen` without `bind` auto-binds a port on every
  address, past Landlock's bind rule);
- `MSG_FASTOPEN` refused on `sendto`, `sendmsg` and `sendmmsg` (a connect without `connect`);
- `setsockopt` of a source route refused: `IP_OPTIONS` (on IPv4 and IPv6 sockets), `IPV6_RTHDR`, `IPV6_2292RTHDR` and
  `IPV6_2292PKTOPTIONS` (which can carry one). With an LSRR/SSRR option or a routing header the kernel routes a connect
  to 127.0.0.1 through its first hop, the author's host, and the SYN carries up to nine chosen addresses: the check is
  on the address, the route is the socket's. Neither needs `CAP_NET_RAW`; the supervisor clearing them before its
  connect wouldn't do, since another thread can set them again in between;
- `seccomp()` with `SECCOMP_FILTER_FLAG_NEW_LISTENER` refused (its flags are an argument the filter reads). While the
  supervisor's listener is attached the kernel already refuses a second (`EBUSY`); if the service killed the
  supervisor, a listener of its own would win the tie between equal actions (newest first) and let its connects
  through, and this refusal is what stops that. A filter without a listener lets nothing out (an allow doesn't
  outrank a notification, and a notification with no listener gets `ENOSYS`), so other filters stay allowed: tools
  that sandbox themselves (`file`, `man-db`, OpenSSH, browsers) keep working. With the supervisor gone, `connect`
  fails with `ENOSYS`: at most the service takes its own network away;
- `connect` → the supervisor (`SECCOMP_RET_USER_NOTIF`, `SECCOMP_FILTER_FLAG_WAIT_KILLABLE_RECV`).

**The supervisor**, a thread per notification up to 32 (a blocking caller's connect blocks only its own thread;
past the cap a notification waits for a free one): it maps the caller's thread to its thread group (`Tgid` in
`/proc/<tid>/status`; a thread's own pidfd needs 6.9), opens it (`pidfd_open`), checks the notification is still
valid (`SECCOMP_IOCTL_NOTIF_ID_VALID`), copies the address once (`process_vm_readv`, its length capped at
`sockaddr_storage`) and checks validity again (a raw pid could have been reused). It allows only `127.0.0.1` at the
service's own proxy port for this phase, as `AF_INET` or, on an `AF_INET6` socket, as `::ffff:127.0.0.1` (Java's
default sockets), the family matching the socket's (the proxy binds only `127.0.0.1`: on `::1` another local
process could bind that port first); an `AF_UNSPEC` connect (a disconnect) is refused. It then takes the caller's
socket (`pidfd_getfd`; a thread with a file table of its own may hand it another of the service's TCP sockets, which
still only reaches the proxy), checks it is TCP (`SO_DOMAIN`, `SO_TYPE`, `SO_PROTOCOL`), connects it itself to its
own copy of the address (bounded at 10 seconds whatever the socket's own blocking mode, so a stalled proxy can't hold
every worker), closes its copy, checks the notification again and returns the result as the caller would have had it (`EINPROGRESS` for a non-blocking socket;
`EISCONN`/`EALREADY` after a restarted call mapped as measured). Anything else gets `EACCES`. It never lets the kernel
go on with the caller's arguments (`SECCOMP_USER_NOTIF_FLAG_CONTINUE` would check one address and connect another).
Considered: `SECCOMP_IOCTL_NOTIF_ADDFD` (the supervisor's own connected socket in place of the caller's) avoids
`pidfd_getfd` but drops the caller's socket options and still needs to read the address.

**The probe** (`isolation`'s Linux conformance, run by `add`, `doctor` and the adapter's guarantees) runs the shipped
path end to end in the shipped order: one real connect through a test proxy, and each refusal above (a direct
connect, UDP, SCTP, `listen`, a datagram pair's `sendto`, a second listener after the supervisor is killed, a
non-dumpable caller, a source-routed connect). It reads
Yama's `ptrace_scope` (2 or 3 refuses a parent's `pidfd_getfd`). The kernel floor is already the adapter's (Landlock
ABI 4: 6.7), which has every feature this uses.

**What it can't help.** A process that makes itself non-dumpable (`PR_SET_DUMPABLE` 0, or one exec'd from a file
it can't read), or a thread whose group leader has exited (a zombie leader has no memory or file table to read),
can't be read or have its socket taken: its connects fail, so it has no network (closed, not open; the
guide says so and the probe checks it). On kernels before 6.12 (Landlock ABI below 6) the service can signal the
supervisor, same user, and kill it: it then has no network; from 6.12 Landlock's signal scope stops that. A local
process that binds the proxy's port while the proxy restarts would receive what the service sends; the platform's
own processes are trusted, as on macOS, and the token limits what it gets.

**Where it can't run** (Yama at 2 or 3, a container refusing user notifications, `pidfd_getfd` or `process_vm_readv`):
the service gets no network at all, run and setup alike, as on macOS when the proxy isn't running; `add` says so
before anything is installed, and `doctor` says why. Never outbound left open.

**What changes elsewhere.** The Linux adapter declares `service-egress-proxied` where the probe passes, so `add`'s
confirmation, `docs/services.md` and the catalog say one thing for both: a service reaches only the hosts it was
granted. The proxy (step 7) is unchanged and already serves both. Step 7's "Linux is not confined" and the guide's
Linux sentences go; step 8's "Linux defaults to reminders" never lands. `/proc/net` stays readable (what connections
exist, not a way out), said with the limits.

**Measured before building** (11-29; the prototype and its workflow are on the `probe/linux-egress` branch,
`probes/linux_egress.py`, never merged). A prototype of the path above, supervisor and filter as written, run as an
ordinary user on GitHub's Ubuntu 24.04 runners (x86_64 and arm64; their kernel is Azure's 7.0, Landlock ABI 8), on
Ubuntu's own 6.8 kernel (Landlock ABI 4, Yama 1, AppArmor's user-namespace switch on; a container with Docker's seccomp
profile removed, no capabilities, uid 1000), and in a container under Docker's default profile:

- Everywhere it can run, the same: a blocking connect to the proxy goes through, a non-blocking one returns
  `EINPROGRESS` and completes, `::ffff:127.0.0.1` on an IPv6 socket goes through; `::1`, another local port,
  1.1.1.1 and `AF_UNSPEC` get `EACCES`; UDP (v4 and v6), SCTP, MPTCP, raw, `AF_UNIX`, netlink sockets, a datagram
  socket pair, `listen` without `bind`, `MSG_FASTOPEN` on `sendto` and `sendmsg`, `IP_OPTIONS` (on IPv4 and IPv6
  sockets) and `IPV6_RTHDR` all get `EACCES`; a double-forked grandchild is served; a non-dumpable caller gets
  `EACCES` (`process_vm_readv` refused: closed, as written); `seccomp()` with a listener is refused, one without is
  installed and connects still work after it; the supervisor gone, a connect gets `ENOSYS` and a listener of its own
  is still refused. A second thread rewriting the port between the proxy's and another's 300 times: only the proxy
  or `EACCES`, the other port's server never accepted a connection.
- Tools, with the platform's proxy variables (credentials in the URL, `NODE_USE_ENV_PROXY=1`) and no DNS possible
  (UDP refused): curl, Python's urllib, Node's `fetch`, Node's `https`, npm, git, pip, `uv pip install` and
  `uv python install` all sent `CONNECT host:443` with the name and the proxy's authorization, and none tried a
  direct connection.
- Docker's default profile: `pidfd_getfd` gets `EPERM` (it wants `CAP_SYS_PTRACE` there), so every connect is
  refused: the no-network path, as expected. The Linux test container (`bin/linux-test`) tests that path; the real
  one runs in a CI job on a runner.
- For the build: once every filtered process has ended the listener reports `POLLHUP` and a `NOTIF_RECV` after it
  blocks for good, so the supervisor polls and stops on the hang-up; the hang-up can come before the last exit is
  reaped.

**Tests**: a direct connection to a local server on another port refused, the proxy port reached, UDP, raw and SCTP
sockets refused, `listen` refused, a datagram socket pair refused, `MSG_FASTOPEN` refused on all three calls, a source route
(IPv4 option, IPv6 routing header) refused before a connect and after one, a second
thread rewriting the address during the check doesn't change where it connects, a double-forked grandchild confined
and still served, the supervisor killed: no network and no listener of its own; where the probe fails, no network and
`add` says so.

## Step 10, in detail: a service's earlier data brought in

> Built 11-30 (`bin/service_import.py`, `brunna service import`; manifest v2). From the code's blind review: the
> folder's root opened once and every check, the scan and the copy tied to that open folder's identity (a folder
> swapped for a link to the secrets between the check and the scan was copied); only what was shown is copied, each
> entry still the one shown, each file no further than its size when shown, written whole; every entry counts against
> the cap, not files alone, and the walk has a time limit; colliding names each skipped; SIGHUP ends an import as
> SIGTERM does. `service check` runs the import on an empty and a tiny folder (refusing them is the service's
> call; not ending is a failure), first run on the review service's main 11-30: installed, copied, run, refused cleanly.

> r3, 11-30, after r2's blind review; nothing built. Blocking in r2: the overlap check by path, which a folder named in
> another case passes on macOS (a case-insensitive file system: `~/.Brunna/secrets`): folders are compared by identity.
> Also: the import runs under the lock already held (a second, shared lock in the same process waits on the first), in
> a phase spelled out in each place a phase is; Ctrl-C ends the import too; the credential folders refused as well; the
> fence's names folded; the manifest v2 in full; a leftover import folder swept; what "no network" does and doesn't
> do. Two of these were found in today's code too (`service run` left running after Ctrl-C, the installed fence's
> names compared by case) and are fixed apart from this step.
>
> r2, 11-30, after r1's blind review. Blocking in r1: the copy went into `state/`, which the service's
> running MCP servers write (it could swap a folder for a link mid-copy and have the owner's process write where it
> chose); the lock was said to hold off calls, but running servers never take it; the folder check refused only a
> folder inside the platform's, not one holding them (`~` would take in the instance's secrets); a clone's `.git` would
> break the git fence. Also: the manifest change needs the schema's new version; no network; time, output and size
> bounds; the update race; credential names are a courtesy, not a boundary.
>
> r1, 11-30. The owner (11-30, from the review service's letter m11300342): a user who ran a service on its own (a
> clone, its own MCP registration, data in its repository) and then installs it through brunna starts with a second,
> empty copy of its data, and nothing tells them how to bring the old one in.

**What it is not.** The platform never reads or guesses where a service kept its data, never moves the user's files and
never hands the service a path outside its folders. The user names the folder; the platform copies it to a place the
service can only read; the service's import reads that copy and writes its own state.

**The command**: `brunna service import <name> <folder> [--yes]`, the owner's terminal only (refused in a project's
folder or a sandbox, as `add` is). A kind 1 service (the owner's own project) has one copy already: refused.

1. **The entry** read (it must carry `run.import`, below; else "this service has no import"), the folder checked and
   what it holds shown, and the owner asked, all before the lock (so `service run` isn't held up while the owner reads).
   Then **under the exclusive lock** (`installed_services.lock`) the entry and its commit read again: changed since
   (an update swapped them) → refused, asked to run it again. The lock is held from there to the end.
2. **The folder**, compared by identity, never by its spelling: each folder from it up to `/`, and each protected
   folder from itself up, as `(st_dev, st_ino)`, so a name in another case (case-insensitive file systems), a link in
   between or a `..` changes nothing. Refused when it is or holds `$HOME`, or when it and any of these overlap either
   way (inside, or holding): the hub root, the instance (config, data, secrets), the platform's state, `services_root`,
   `git_origin`, `memory_copies`, the bus folder, the runtime store, every registered project's workspace and runtime,
   every declared `data:` path, and the credential folders the policy already lists (`policy.CREDENTIALS`, the
   settings' `credentials.*`, `runtime_ports.credential_paths()`: `~/.ssh`, `~/.config/gh`, the Keychains…). One
   function, tested with a wrong-case spelling of each.
3. **What it would copy**, shown before anything happens and enforced again while copying (the folder may change in
   between): files and bytes (bytes from `st_blocks` too, so a sparse file counts what it can become), at most
   `IMPORT_FILES` (100 000) and `IMPORT_BYTES` (the service's `CAP` less what its state holds, and less than half the
   free disk, since peak use is about twice); the top-level entries and the largest subfolders by size. Skipped and
   counted, never followed or copied: links, devices, FIFOs, sockets, files with more than one hard link, the git
   fence's names compared folded (`.git`, `HEAD` in any case: a clone's history doesn't belong in a service's state),
   and names that look like credentials (a matcher of its own over the file's path relative to the folder, from
   `policy.credential_names`' patterns, offered as a courtesy: the shown list is what to check, since no name rule finds
   every credential). The shown list is also what the service gets: its servers read `state/` and reach their granted
   hosts, so "no network" during the import is a defence in depth, not a promise that the data stays. Names that collide once folded (`installed_services.fold`) are each reported. Asked: y, or
   `--yes`.
4. **The copy**, by the owner's process into `<services_root>/<name>/import/<id>/` (a new folder in
   `installed_services.folders()`, which no phase of the service may write; one left by a killed import is removed
   first, and `remove --purge` removes it too), opened level by level with `dir_fd`, at most `IMPORT_DEPTH` (64)
   levels, never across a file system (`st_dev`); each source opened `O_NOFOLLOW | O_NONBLOCK`, its type and links
   checked with `fstat` on that descriptor; each copy `O_NOFOLLOW | O_EXCL`, mode 600 (folders 700), no extended
   attributes; a SQLite database copied with its `-wal` and `-shm`. Before copying it says that an old
   instance still running (the nightly direct-mcp check finds its registration) can leave a database torn.
5. **The service's import**, run under the lock already held (never through `_run_as`, whose shared lock would wait on
   it), through `_relay` with its timeout an argument (`IMPORT_S`, 30 minutes) and its output cap, its process group
   killed at the end and on Ctrl-C (a `finally` in `_relay`, SIGINT handled as SIGTERM is), the call recorded as
   `record_call("owner", name, "import", …)`. A new phase `import`, spelled out wherever a phase is:
   `sandboxed-run --phase import --import <id>` (the id matched, its folder `own_folder`-checked under the service's
   base), `policy.service_policy` (reads the import folder read-only on both adapters: Seatbelt's read list,
   Landlock's `read`; writes `state/` as `run`; `network` empty and the proxy forced to none, so Linux takes
   `exec_no_network` and Seatbelt allows no outbound; `STATE_ENV` and its home as `run`; **no secrets**, which
   `sandboxed-run` reads only for `run`). The argument is the copy's path. Meanwhile `brunna service run` calls wait on
   the lock and fail "busy" after `lock_wait()`, which the command says first; MCP servers keep running, and new ones
   may start (they take no lock).
6. **After**: the import folder removed whatever the import returned; its exit code said. Nothing is undone: a failed
   import may leave `state/` half merged, so the command says when the last nightly backup ran and that it took the
   service's state only if that wasn't over `CAP` (the backup doesn't record which services it took).

**Calls during an import.** MCP servers already running keep serving: the platform doesn't stop them. The service
author's side (`docs/service-authors.md`) says an import must be as safe to run beside other calls as any call is
(write to a temporary file, then rename; SQLite in WAL mode), runs again safely (the same rows not added twice, or
refused when its state already holds data, as the review service's `import-data` does), says what it changed (its
output is shown to the owner as data), takes no prompt (the platform asked the owner; its `run` carries its own
`--yes`), and reads nothing but the folder it is given.

**The manifest.** `import: {run: <command>, what: <one line>}` is a new optional field: manifest format `v: 2`
(`contracts/service-manifest.v2.schema.json` beside v1, with an example fixture for `test_contracts`;
`service_manifest` reads either by its `v`; an older brunna refuses a v2 manifest with its reason). `add` and `update`
copy it into the entry: `run.import` is the command (a string, as `run.cli` is) and `what.import` its line;
`entry_problems` allows both and its probe of the manifest takes either version. Never read from `code/` at run time;
an entry from before is filled at its next update. `service check` runs the import on an empty folder and on a tiny
one.

**Tests**: no import → refused; each overlapping folder refused, `$HOME` refused; links, hard links, special files,
`.git` and `HEAD` skipped and counted; credential names skipped and listed; over the file or byte cap, or the disk,
refused before copying, and a folder that grows past it mid-copy stopped; a link swapped in mid-copy (the service
can't write the import folder: checked from inside its sandbox) changes nothing; the import has no network; the import
folder gone after a failing import; refused for a kind 1 service and where `guard()` refuses (a sandbox, a session, a worktree); a wrong-case spelling of
every protected folder refused; Ctrl-C mid-import leaves no import running; a v2 manifest refused by the v1 reader
with its reason.

## Step 11, in detail: a new version taken up by the sessions already open

> Built 11-30 (`bin/service_tools.py` Services: the swap, the draining record, the timer; `mcp_relay.Child.drain`;
> the `rev` op of project-git-job; manifest v3; `brunna service check`'s idle-drain test).

> r2, 11-30, after r1's blind review; r2's review found nothing blocking (its notes: "For the build"); nothing built. Blocking in r1, and found in today's code too (fixed 11-30,
> `ad58aa08`, before this step): a withdrawal was judged at the entry's commit, not the one a child runs; an update
> removed older code a session's server still ran; a restart after an update used the old commit's folder. Each child
> now records its commit and holds a shared lock on its code (`installed_services.hold`, `unused`). Blocking in r1
> itself: children without bound (one per version change, each kept two hours). Also: a new version that fails to
> start; a call racing the swap; a hostile or broken drain; the session's end; `list_changed` never advertised;
> reading a project's HEAD before every call; two versions on one state.
>
> r1, 11-30. The owner (11-30, through the review service's letter m11301148): after a service updates, the sessions
> already open should use the new version without being restarted by hand. Servers 13 to 24 hours old were seen
> running code a merge had replaced.

**The version a child runs.** An installed service's: its commit (recorded at start since `ad58aa08`). A project's own
service's: its workspace's HEAD, read through `bin/project_git.py` (a new op; the platform runs no git in a project's
repo itself) by a background timer every `VERSION_S` (60 seconds) and on the 10-minute recheck, never before a call: a
read that fails or hangs leaves the version as it was. A project's own service runs from its live folder, so its old
child may already load files of the new version; the swap is what brings it to a fresh process.

**Who drains.** A service whose manifest declares `drain: true` (manifest v3, an optional field), read from the
manifest **of the version the old child runs** (captured when it started): an old version that never declared drain doesn't understand the notice. A service that doesn't declare it is
unchanged: a new version reaches new sessions only.

**The swap**, in the relay (`bin/service_tools.py`), per service per session:

1. A newer version seen (by the call path or the timer) starts a new child **on a thread**, at the version it read,
   under `restart_lock`, checked again there (two calls seeing it at once swap once). Its handshake must pass within
   `START_S`; until then calls go to the old child as before.
2. The new child fails to start: the old one keeps serving, a note is added (`services` shows it), and that version is
   not tried again until the version changes again.
3. It starts: under the relay's lock, the service's routes are rebuilt from the new child's tools in one step (readers
   of routes, `tools()` and `status()`, iterate a copy taken under the lock), the new child becomes the service's, and
   the old is marked draining. `Child.request` checks the draining flag under its own lock: a call that reaches the old
   child after that goes to the new one; a call already out to the old one is answered by it.
4. The old child gets `notifications/brunna/drain` (v1) over its stdin, gets no new calls, and is kept until it exits
   by itself or `DRAIN_S` (2 hours) passes, then its process group is stopped. Its hold on its code lasts as long.
5. **At most one draining child per service**: a newer version seen while one drains waits until it has gone (and at
   least `SWAP_FLOOR_S`, 5 minutes, between two swaps): a project moving its HEAD on purpose can't fill the machine
   with servers.
6. The tools the client sees: `brunna mcp` advertises `tools: {listChanged: true}` and sends
   `notifications/tools/list_changed` only when the served set changed. A client that doesn't refetch gets "no longer
   served" for a tool the new version dropped, and doesn't see a new one until it reconnects; which runtimes refetch is
   measured in each runtime's conformance checks (`conformance_<runtime>.py`), not assumed.

**Withdrawn.** A draining child is checked at its own commit like any (`ad58aa08`); found withdrawn as unsafe it is
stopped at once, not drained.

**The session's end.** `stop()` stops the draining child with the running one, as today: whatever it held is cut off.
Drain lets work finish across an update, not across the session closing.

**What a service that declares drain promises** (`docs/service-authors.md`, the notice's name and version pinned
there): several of its servers may run at once on the same state (true already: one per session) and, during a drain,
**two versions** of it: the newer must leave the state usable by the one before while it drains (no migration that
breaks it, or none until no older server is left); a job started by one server is reported by any (the review service
keeps its jobs in its database, with a heartbeat that tells a lost one); on the notice it takes no new long work,
finishes what it holds and exits; exiting at once is allowed, and calls still out to it then fail as "its server has
stopped" (not retried). `brunna service check` sends the notice to an idle server and checks it exits within 30
seconds.

**For the build** (r2's blind review: nothing blocking; these are how it is built):
- `drain` is read from the manifest in the old child's own code (`code/<commit>/brunna-service.yaml`, a project's from
  its folder when its child starts), captured on the `Service`; never copied into the entry, whose unknown keys an
  older relay (running for a day) would read as an invalid entry and drop, failing a withdrawal open. It is a manifest
  v3 field: v0.26.0's v2 schema refuses extra keys, so an author keeps v2 until they need drain.
- A draining child has its own record (child, commit, hold, deadline): `_adopt` never closes its hold; the recheck,
  the withdrawal check at its commit and `stop()` cover it; the timer notices when it exits by itself and frees its
  slot and its hold.
- The drain notice is sent only once every call registered with the old child has been sent (the request is sent
  under the check of the draining flag); a call refused for draining raises its own error, and `Services.call` looks
  the route up again under the lock and retries once (a dropped tool: "no longer served").
- A project's own service: HEAD read before its child is launched (the first reading is never the timer's), the timer
  only for services whose running child declared drain, one reading at a time per project, with a short timeout.
- One `restart_lock` per service; the new version checked for withdrawal (`services()[name].blocked`) before it starts;
  a small random delay before a new start, since one update reaches every open session at once.
- An installed child whose entry is gone (removed) is stopped, running or draining: today the relay keeps serving it.

**Tests**: the version read in the background, never before a call, a failed read leaving it unchanged; a new version
swapped once by two racing calls; a failed new start keeping the old child and its note; a call reaching the old child
after the swap goes to the new; the old drains, exits by itself or is stopped after DRAIN_S; one draining child at most;
`list_changed` only when the set changed; a draining child withdrawn is stopped at once; the drain declared by the old
version's manifest decides; check's idle-exit test.

## Step 12, in detail: what a project consumes, taken up by the sessions already open

> Built 12-01, from the-crucible's question m12011212-d919: virtual-cell added `consumes: the-crucible` at 11:50 and
> the-crucible's callers named it the same hour, but its open session's tool list had been read before, so the agent
> took the CLI (`brunna service run`) instead: one call at a time, and a model's timeout lost the answer.

**What was wrong**: the relay read what the project consumes once, at its first `tools/list`. A service consumed since,
or whose callers came to name the project, reached a session only when it restarted `brunna mcp` (and some sessions
can't restart it themselves); one no longer consumed, or dropped from callers, went on being served until then; a
project that consumed nothing when the session started had no relay at all.

**Now** (`bin/service_tools.py` `_reconsume`, on the relay's timer, every `VERSION_S`):

- The registry's index is read whole, directly (never `hubconf.projects()`'s fallback: its entries carry no
  `consumes`, and read as a removal it would stop every service). An index that can't be read changes nothing.
- A service the project may call now and doesn't run (its consumes entry added, its callers came to name it, its
  interface now matches) is started on a thread of its own, under the service's lock, and its tools added; the client
  is told `notifications/tools/list_changed` (the relay has said `tools.listChanged` since step 11). A start that
  fails isn't tried again until the service has left the list and come back.
- A running (or draining) one is stopped only on what the index says outright: the project's consumes entry for it is
  gone, or the service's callers is a list without the project. A service that can't be read just now (its manifest
  mid-edit, its folder missing) keeps running, as a withdrawal or a version read that fails changes nothing. The
  client is told the same way, and the stop waits for a restart under way in a call (the service's lock), so that
  restart can't bring it back. A caller taken out of a service's callers is so cut off within a minute in every open
  session, not at its next start.
- The session's runtime (a walk up the process tree) is asked only of a sandboxed project that consumes a service,
  where it decides something; a project that consumes nothing costs one read of the index a minute.
- What `consumed()` refuses (and why) is replaced at each read, not appended: the `services` tool shows the latest.
- A project that consumed nothing at the session's start gets a relay too, dormant: the session's checks (a platform
  run, a variable-named project, a gated session, a confined process) and the `services` tool wait until it consumes
  something (served or refused), and the client is told when it lists the `services` tool; a session of such a project
  is as before (nothing probed, no `services` tool) until then.

**What it doesn't do**: a client that ignores `list_changed` still needs `brunna mcp` reconnected for a service added
since; the relay can't make it re-read. Claude Code's interactive sessions re-read the list (its MCP docs, "Dynamic
tool updates"); its headless `-p` runs and Codex have open reports that they don't (12-01), so the rules keep the
reconnect line.

**Tests** (`tests/test_service_drain.py` `Reconsume`): one consumed since is started once and the client told; one no
longer consumed is stopped; a callers list without the project stops it; an index that can't be read, and a service
that can't be read just now, change nothing; a failed start waits until it leaves and comes back; a project that
consumes nothing asks nothing (no process-tree walk, no `services` tool); a dormant session starts what it now
consumes, or says why it can't; a start that ends after the session is stopped; a service back again loses its stopped
note. Before the merge, a blind review (12-01) found no blocking issue; its five should-fix points are in the above.

## Step 13, in detail: long calls as tasks, whatever the client supports

> r2, 12-01, after r1's blind review (three blocking, nine should-fix, all folded in below); r3 the same day after r2's
> (two blocking, fourteen should-fix: "r3" at the end); r4 after r3's (one blocking, which the owner decided: tasks
> end with their session; "r4"); r5 after r4's (one blocking, the signal; "r5", which holds over all). 13a and 13b
> built 12-03 ("Built 12-03 (13a)", "Built 12-03 (13b)"). Asked by
> the-crucible (m12011708-446b, corrected in m12011738-a919): its arena and debate calls take minutes to half an hour, and
> an agent polling `job_status` is a poor way to wait. The owner (12-01): brunna supports MCP Tasks first, so that a client
> gaining support later connects with no change on either side. the-crucible is building its server side to the
> 2026-07-28 extension now (its task id is its job id, kept in its database).

**What MCP offers** (read 12-01: the extension's overview, SEP-2663, `ext-tasks` `specification/2026-07-28/tasks.md` and
`schema/2026-07-28/schema.ts`, and the 2026-07-28 core pages on versioning, stdio, `server/discover` and subscriptions):
- **2026-07-28 is a new era of the protocol, not a revision negotiated at `initialize`.** A modern client never sends
  `initialize`: it may probe with `server/discover`, and every request carries
  `_meta["io.modelcontextprotocol/protocolVersion"]`, `…/clientInfo` and `…/clientCapabilities`. A request at a version the
  server doesn't serve gets `-32022`. Every result carries `resultType`. On stdio the server never writes a request to
  stdout: what it needs from the client comes back as `resultType: "input_required"` (MRTR). Notifications go only on a
  `subscriptions/listen` stream the client opened (`notifications/tools/list_changed` included). 2025-11-25 and earlier
  are "legacy" (`initialize`). A dual-era client probes `server/discover` first; a `DiscoverResult` means modern, an error
  or no answer means legacy.
- **The Tasks extension** (`io.modelcontextprotocol/tasks`, schema 2026-07-28, stable), modern era only: a request declares
  it in `_meta[…clientCapabilities].extensions`; a server in `server/discover`. Only `tools/call` can become a task, and
  only the server decides; it never sends a `CreateTaskResult` (`resultType: "task"`, `taskId`, `status`, `createdAt`,
  `lastUpdatedAt`, `ttlMs`, `pollIntervalMs`) to a request that didn't declare. `tasks/get {taskId}` gives the task, the
  tool's result inlined once `completed`, a JSON-RPC `error` once `failed`; `tasks/cancel` and `tasks/update` acknowledge;
  `notifications/tasks` only after `subscriptions/listen` (a non-declaring one gets `-32021`). Statuses `working`,
  `input_required`, `completed`, `failed` (only for JSON-RPC errors), `cancelled`. An unknown or expired id is `-32602`.
  No `tasks/list`, no `tasks/result`. Ids are bearer-like and durable across disconnects. The 2025-11-25 experimental
  form (a `task` param, `tasks/result`) isn't wire-compatible and is ignored.

**Who supports it** (12-01): Claude Code from 2.1.304 against a 2026-07-28 server (interactive: a call over about two
minutes goes to the background, polled with `tasks/get`, its result a notification; `claude -p` not, unless stream-json
with `CLAUDE_AUTO_BACKGROUND_TASKS=1`; a stdio server's task ends with the session). Codex: none found (its MCP calls
time out by `tool_timeout_sec`, 60 s by default). the-crucible's SDK (mcp 2.3.0, FastMCP 4.1.3) speaks the 2026-07-28
extension.

**brunna today**: `brunna mcp` echoes the `protocolVersion` a client asks for and behaves as 2025-06-18 (legacy); it
starts each service's server with `initialize` at 2025-06-18 and empty capabilities, forwards only a tool's name and
arguments, and holds a call at most `CALL_S` (900 s). Until 12-01 it answered every method it doesn't serve with an empty
result, which a dual-era client's probe can't read; it now refuses them (`-32601`, ping still answered), found by this
review.

The step is built in two parts, each merged on its own.

### 13a: both eras, in `brunna mcp` and in its relay (no tasks yet)

**Toward the client** (`bin/mcp_server.py`): a dual-era server.
- Legacy, as today: `initialize`, then requests; the version answered is one brunna implements (2025-06-18), never an
  echo of another.
- Modern: `server/discover` answers `supportedVersions` (2026-07-28 at first), the capabilities (tools, list-changed
  through subscriptions) and the `instructions` that `initialize` gives today (the rules line, the open letters); each
  request is served at the version its `_meta` names (`-32022` otherwise) and its result carries `resultType`.
- What `initialize` does today, done for a modern session too: presence is touched at `server/discover` or a session's
  first request; `tools/list_changed` (steps 11 and 12) is sent only on a `subscriptions/listen` stream the client opened
  for it, with that stream's id, after its acknowledgment, and kept until then for a client that hasn't; the questions
  `Client.confirm` asks by elicitation (the connect flow) are asked by MRTR (`input_required`) in the modern era, never by
  writing `elicitation/create` to stdout.
- Which era a session is in is decided by what it sent first (`initialize` or a modern request) and recorded; a legacy
  session's `_meta` keys are ignored.

**Toward each service** (`bin/mcp_relay.py`, `bin/service_tools.py`): a dual-era client.
- A child is probed with `server/discover` within `PROBE_S` (3 s, out of `START_S`); a `DiscoverResult` makes it modern,
  anything else falls back to `initialize` at 2025-06-18. `brunna service check` reports which, and how long the probe took.
- To a modern child every request carries the `_meta` keys; its capabilities (tasks among them) are recorded on the child.
- A modern child's `input_required` on a plain `tools/call` (it wants the user: elicitation or sampling, which brunna
  doesn't relay) ends the call as an error that says so (`-32021`, naming the capability), as a legacy child's server
  request is refused today.
- A swap (step 11) probes the new child the same way; the two versions of a service may be in different eras.

**Measure before 13a** (M1): Claude Code (dual-era) against `brunna mcp` in the modern era: it probes, discovers, gets the
instructions, the project tools, the `services` tool and the services' tools; it subscribes to list changes and gets one
after a swap; the connect flow still asks. And with the probe refused (today's `brunna mcp`): it falls back to legacy
unchanged. Codex and `claude -p`: legacy, unchanged.

**Tests (13a)**: a legacy session as today, byte for byte (goldens); a modern session's discover, instructions, a call at
its version, `-32022` at another, `resultType` on every result; `list_changed` only on a subscribed stream; the connect
flow's question by MRTR; a modern and a legacy child probed and served each in its own era, a child that doesn't answer
the probe within `PROBE_S` served legacy within `START_S`; MRTR on a plain call ends it with the error.

### 13b: tasks, ended at both sides

`brunna mcp` is a task host toward the client and a task client toward each service, with its own table between them. A
service implements the extension once; a declaring request is served natively; every other client gets the same tasks
through brunna's own tools; a client that starts declaring gets the native path by that alone.

**The table**: brunna's task id (random, 128 bits) → (project, service, the service's task id or the relay's held call,
the child's version, status, created, last updated, the finished result). It is kept per project in its state folder
(`<state>/services/tasks/<project>.json`, written atomically), so a reconnected or restarted `brunna mcp` of the same
project reads the same tasks (r1 S6: step 12's rule to reconnect `brunna mcp` makes reconnects routine). A task id is
served only to a `brunna mcp` of the project that made it; the service's own id never reaches the client.

**Toward the service**:
- To a modern child that declares tasks, every `tools/call` goes with the declaration, whatever the client declared.
- **brunna polls each open service task itself** (one poller per session, honouring `pollIntervalMs`, at least 2 s): this
  is what writes the table, ends a task's call record, sends `notifications/tasks` and enforces the caps, whether or not
  the client ever asks again (r1 S3).
- `tasks/get` / `tasks/cancel` go to the service's current child (a swap's new one). A transient failure (no child, a
  restart under way, a timeout) never ends a task; it is asked again. A service stopped as removed, withdrawn or no longer
  consumed (steps 8, 12) ends its open tasks `failed` with that reason. A `-32602` from the service for a task brunna holds
  as open ends it `failed`: "lost when the service restarted (its tasks aren't kept where a new server reads them)".
- A service that declares tasks must declare drain (`brunna service check` refuses otherwise).
- A service task's `input_required` is cancelled at the service and ends `failed` with a JSON-RPC error `-32021` naming
  the capability brunna doesn't relay (r1 S4: `failed` carries only JSON-RPC errors).

**Toward the client**:
- `server/discover` declares the extension. Only a modern request can declare it (a legacy session never gets a task).
- **A declaring request**: a service's task comes back as brunna's `CreateTaskResult`; `tasks/get`, `tasks/cancel`,
  `tasks/update` (refused: no task of brunna's asks for input), `subscriptions/listen` and `notifications/tasks` are
  brunna's, over its table. A plain service call still running after `TASK_AFTER_S` becomes a brunna task too.
- **A non-declaring request** (legacy, or modern without the extension): brunna waits up to `TASK_AFTER_S` and then
  answers with a short text naming brunna's task id; the client polls with brunna's tools, listed beside `services` once
  the project consumes a service: `task_status`, `task_result` (waits up to `TASK_WAIT_S` for the end, under every
  measured client's call timeout, so an agent doesn't spin through turns), `task_cancel` (`{task_id}`).
- `TASK_AFTER_S` is set under the shortest call timeout measured (M2), so a client never times a call out before brunna
  answers. Under it, a call ends inline as today; past it, as a task. This changes today's behaviour for calls between
  `TASK_AFTER_S` and `CALL_S` for clients without the extension (they now poll), said in the release notes and the rules.
- **Detaching a call from its request** (r1 S5): once a request id has been answered with a task, the call's thread
  sends nothing more to that id; its record moves from the request id to the task id; a later `notifications/cancelled`
  naming that request id is ignored (ids may be reused once answered, and the spec keeps it from task cancellation);
  `tasks/cancel` / `task_cancel` cancel a brunna-made task's held call (`Child.cancel`) or a service task (the service's
  `tasks/cancel`).
- A service task's `failed` reaches a non-declaring client as a tool error (`isError`) with the error's message; a
  declaring one gets it as the task's `error`.

**Limits** (r1 S1, S8):
- A brunna-made task's held call may run to `TASK_MAX_S` (2 h, as `DRAIN_S`), not `CALL_S`: that is what makes a long
  call of a service without tasks (the-crucible before its server side lands) work at all. It holds one of the
  `SERVICE_CALLS` slots meanwhile; brunna-made tasks get their own pool (`TASK_SLOTS`, 8) so 16 long calls can't block every
  other call.
- A service task lives its `ttlMs`, capped at `TASK_MAX_S`; at the cap brunna cancels it at the service and ends it `failed`.
- At most `TASK_OPEN` (32) open tasks per project and `TASK_KEEP_MB` (64 MB) of finished results kept; a finished result is
  kept until fetched once or its TTL ends. Past either cap a new call is refused with the reason (not made a task).
- Every task ends in one call record (`record_call`), written by the poller at the end, with its whole time.

**The session's end** (r1 S6): `Services.stop()` first sends `tasks/cancel` for every open service task of this session
that no other `brunna mcp` of the project holds (`STOP_GRACE_S`, 5 s, then the children are stopped as today); a
brunna-made task ends with its held call. A task another session of the project still polls is left to it.

**Tool neutrality**: which path a request takes is decided by what that request declares, never by which agent sent it;
the fallback tools give every agent the same tasks; the call timeouts measured per client are data in the runtime adapters
(each declares its client's MCP call timeout, a port like the others), read only to set `TASK_AFTER_S`'s ceiling.

**Measure before 13b**: M2, every runtime's client call timeout (Codex's `tool_timeout_sec`, Claude Code's per-server
timeout, `claude -p`); M3, the-crucible's server against the relay: discover, a task, `tasks/get` after a swap, and whether
its tasks survive a restart.

**Open points (the owner's)**:
1. `TASK_AFTER_S`'s value. **The owner (12-01): the shortest client call timeout M2 measures, less 10 s** (about 50 s if
   Codex's default of 60 s is the shortest).
2. Whether `brunna service run` (the CLI) gains a task form. **The owner (12-01): no**; the CLI is for people and scripts,
   and a service's own CLI may run work in the background itself.
3. Whether a project's other sessions may read its tasks (as designed: yes, the table is per project), or only the one
   that made them.

**Tests (13b)**: a declaring request gets `CreateTaskResult` and the result through `tasks/get`; a non-declaring one never
does, and gets the text and the fallback tools; a plain call past `TASK_AFTER_S` becomes a brunna task either way and runs
to `TASK_MAX_S`; the poller ends a task's record with no client asking; `tasks/get` after a swap reaches the new child; a
service's `-32602` after a restart ends the task with the reason; a task id from another project is `-32602`, from a
reconnected session of the same project is served; `notifications/cancelled` for an answered request id leaves the task
running; `input_required` ends `failed` with `-32021`; the caps refuse with the reason; the session's end cancels its own
tasks within `STOP_GRACE_S`; one call record per task.

#### r3 (12-01), after r2's blind review

r2's review found 13a sound (nothing blocking) and two blocking points in 13b's table, plus fourteen should-fix items.
Where r3 and the text above disagree, r3 holds.

**B1, the table's owner and a reconnect.** r2 kept the table so a reconnect could read its tasks, and then had the
exiting process cancel them; nothing said who holds a task.
- Each task has an owner: the `brunna mcp` that polls it, written as Presence writes its sessions (`mcp:<pid>:<start>`),
  with a heartbeat its poller renews every 10 s. An owner is alive while that process (same start time) runs and its
  heartbeat is under 30 s old.
- **A session's end no longer cancels service tasks.** They can outlive the process (the service keeps them, as drain
  requires). They are left for adoption: a `brunna mcp` of the same project asked about one whose owner is dead takes it
  over (under the task's lock, owner checked and set in one step) and polls it from then on. A service task whose owner
  has been dead for `RECONNECT_GRACE_S` (10 min) with no adopter is cancelled at the service and ended `cancelled` by the
  next `brunna mcp` of the project that sweeps (each sweeps its project once a minute, and at its start); with no
  `brunna mcp` of the project running, the service's own `ttlMs` ends it.
- **A brunna-made task can't outlive its process** (its held call is on that process's child). The process ends its own
  as `failed` ("its session's brunna mcp ended") at `stop()`; a sweeper ends any whose owner died without that.
- `stop()` runs on SIGTERM and SIGHUP too (handlers set, not only `atexit`).

**B2, concurrent writers.** One file per task (`<state>/services/tasks/<project>/<id>.json`), each read-modify-write
under a lock on that file (`fcntl.flock`, as `memlock`); a finished result in a file of its own beside it, written once.
Creating a task takes the project folder's lock to count against `TASK_OPEN` and `TASK_KEEP_MB`, and the task file is
written, synced and renamed into place before the client is answered (the spec: `tasks/get` must resolve by then).

**The should-fix items:**
1. **The era probe.** Modern: a `DiscoverResult` (its shape checked: `supportedVersions` among other fields), or a
   recognised modern error (`-32022`, which with no common version is reported as such, never a fallback). Legacy:
   `-32601`, other errors, an empty `{}` (not a `DiscoverResult`: legacy brunna answered that), or no answer within
   `PROBE_S`.
2. **`PROBE_S` is measured first** (M0, below), and a child's era is cached per (service, commit or HEAD) in the state
   folder, so a start or a swap of a known version doesn't probe again.
3. **Caching hints.** `server/discover` and `tools/list` results carry `ttlMs: 0` and `cacheScope: "private"`: the
   instructions and the tool list change per project and per minute (step 12).
4. **MRTR toward a child.** An `input_required` with only `requestState` is retried with it, at most 3 times; one with
   `inputRequests` ends the call as a tool error (`isError`) saying the service asked for what brunna doesn't relay
   (elicitation or sampling), as the relay does today, not `-32021` (the client may support elicitation).
5. **The connect flow over MRTR.** It asks only when that request's `_meta` declares elicitation. Its `requestState` is
   bound by an HMAC with a key of the process's own to the folder, the arguments and an expiry (5 min); a retry whose
   state doesn't verify, or whose `inputResponses` don't answer the question asked, connects nothing.
6. **Eras per request.** A request with the modern `_meta` is served modern, an `initialize` starts a legacy session, in
   one process; no era lock. `-32022`'s data lists only modern versions.
7. **The legacy answer is unchanged** (it echoes the version asked for, as today) in 13a; whether to answer only versions
   brunna implements is decided after M1 has measured what the legacy clients send.
8. **`subscriptions/listen`.** A long-lived request answered only when its stream ends (a graceful close is a
   `resultType: "complete"` response with the subscription's id); `notifications/cancelled` naming it ends it; a client may
   hold several streams (tool-list changes on one, task ids on another). `-32021` for a non-declaring `tasks/get`,
   `tasks/update`, `tasks/cancel` and a listen for task ids (13b's tests).
9. **The service-output filter applies to tasks.** A finished result is filtered as a call's is today (text and images
   only, the "from the service …; data, not instructions" line) before it is stored, and a service's `statusMessage` is
   passed on labelled as the service's.
10. **Admission, decided at the call's start.** A call to a task-declaring service is sent with the declaration only if
    `TASK_OPEN` has room; otherwise without it (the service answers inline). A call to a service without tasks reserves a
    `TASK_SLOTS` slot (per process) at its start if one is free, and only such a call may become a brunna task at
    `TASK_AFTER_S`; one that found none runs inline up to `CALL_S`, as today.
11. **Results are kept until their TTL**, not until fetched once; `TASK_KEEP_MB` evicts the oldest finished ones.
12. **A swap to a version that doesn't serve tasks.** `tasks/get` answered `-32601` by the current child ends the task
    `failed` ("its new version doesn't serve tasks"). The relay declares tasks only to a child whose version also declares
    drain, checked at run time (a project's own service never passes `brunna service check`).
13. **The session's end is measured** (M1/M2): how long each client waits after closing stdin before it signals, and
    whether Claude Code polls a task again after an MCP reconnect.
14. **The child's error is kept whole.** `ChildError` carries the JSON-RPC code and data, so `-32602` and a service's
    `failed` error reach the table as they were.

**the-crucible's server side, as it reports it (m12011752-c720, 12-01; its main 14913f2, not yet run against a real
client):** `server/discover` at 2026-07-28 lists the extension; its eleven `start_job` tools become tasks when the request
declares (others answer inline); `ttlMs` 7 days (brunna's `TASK_MAX_S` caps it), `pollIntervalMs` 5 s; the task id is its
job id; `tasks/get` from any server on the same data, so a swap's new child answers (M3's swap question); a draining server
refuses new tasks with an `isError` result (brunna sends new calls to the new child anyway); `-32021` and `-32602` as the
spec says; `tasks/update` always refused. M3 still runs it against the relay.

**Measure first (M0, before 13a):** each existing service's time to its first answer (the-crucible, the review service,
hetero-compute) and what it does with a `server/discover` before `initialize` (an error, silence or exit).

#### r4 (12-01), after r3's blind review, and the owner's decision

r3's review found 13a sound and one blocking point: r3's premise that a service's task outlives its session is false. A
session's end stops the service's servers it started (`Services.stop()`, as the authors' guide says), and the-crucible runs
its jobs inside its server, so a reconnect lost the task anyway; the adoption machinery would only have reported the loss
later. **The owner (12-01): a service's tasks end with their session**, as they do today (a `start_job` job dies with its
server) and as Claude Code's own tasks over stdio do; after step 12 a session's `brunna mcp` ends outside normal work (the
owner closing the session, Claude Code restarting or updating, a crash, a newer brunna taken up). Should losing them bother
the owner later, a service that declares tasks moves its work out of its server process; nothing else here changes then.
Where r4 and the text above (r3 included) disagree, r4 holds.

**What goes:** r3's owners, heartbeats, adoption, sweeper and `RECONNECT_GRACE_S`; the per-project table in the state
folder, its per-task files and locks (r3 B2); open point 3 (only the session that made a task reads it). **The table is
the process's own**, in memory, as r1 had it: brunna's task id → (service, the service's task id or the held call, the
child's version, status, times, the filtered result). A task id from another `brunna mcp` is `-32602` (12-03: one this
project's `brunna mcp` made answers `failed`, "The owner's answers" below).

**The session's end:** `stop()` sends `tasks/cancel` for each open service task (`STOP_GRACE_S`, 5 s), then stops the
children as today; brunna-made tasks end with their held calls. Each open task's call record is written then, as
"ended with the session". A signal (SIGTERM, SIGHUP) only sets a flag the main loop reads and raises `SystemExit` there, so
`stop()` runs in `atexit` on the main thread with no lock held (r3 review 3: `stop()` in the handler deadlocks on
`Services.lock` or `_SEND`).

**r3's should-fix items that stay, as amended:**
- Admission (r3 item 10, r3 review 6): `TASK_OPEN` (32, per process) and `TASK_SLOTS` (8) are reserved at the call's start
  under `Services.lock` (a placeholder counted at once), released if the answer comes inline. A `CreateTaskResult` can
  then always be taken.
- Results (r3 item 11, r3 review 7): the run is capped by `TASK_MAX_S`; a finished result is kept `TASK_KEEP_S` (1 h) after
  it finished, the task's `ttlMs` extended to cover that (the spec lets `ttlMs` change). An unexpired task whose result
  `TASK_KEEP_MB` evicted answers `-32602` "expired", never `failed`.
- The era cache (r3 item 2, r3 review 9): keyed by (service, commit or HEAD); a project's own service runs from its working
  tree, so when a cached era's first request fails the entry is dropped and the child probed once more. A child that exits
  on `server/discover` is started again and served legacy, within `START_S`.
- Per-request client state (r3 review 11): elicitation support and client info are read from each modern request's
  `_meta`; the `initialize` values are a legacy session's only. An unsolicited `notifications/tools/list_changed` goes out
  only to a legacy session; a modern one gets it on its subscription.
- Kept as r3 wrote them: the era probe (1), caching hints (3), MRTR retries (4), the HMAC-bound connect question (5), eras
  per request (6), the unchanged legacy answer (7), `subscriptions/listen` (8), the output filter on results (9), a swap to a
  version without tasks (12), measuring the session's end (13), the child's whole error (14).

**Tests, replacing the stale ones above (r3 review 10):**
- 13a: a legacy session byte for byte; a modern session's discover with `ttlMs: 0` and `cacheScope: "private"`, a call at
  its version, `-32022` with only modern versions; `list_changed` on a subscription only (none unsolicited to a modern
  session); the connect question by MRTR and its refusals (state that doesn't verify, expired, the question unanswered);
  the era probe's every outcome (a `DiscoverResult`, `-32022`, `-32601`, `{}`, silence, an exit) and the cache's re-probe;
  a state-only `input_required` retried, one with `inputRequests` ending as a tool error.
- 13b: a declaring request gets a task and its result; a non-declaring one gets the text and the fallback tools; a plain
  call past `TASK_AFTER_S` becomes a task, runs to `TASK_MAX_S`, is cancelled by `task_cancel`; the poller ends a task's
  record unasked; `tasks/get` after a swap reaches the new child, `-32601` from a version without tasks ends it `failed`;
  `-32602` from the service after its restart ends it with the reason; an id from another process is `-32602` (12-03: see
  "The owner's answers"); an answered
  request id's `notifications/cancelled` leaves the task; admission at the cap with parallel calls; a result kept
  `TASK_KEEP_S`, eviction answering "expired"; SIGTERM while the main thread holds `Services.lock` ends cleanly, cancelling
  the service's tasks; `-32021` for every non-declaring `tasks/*` and task listen; the filter on a stored result.

#### r5 (12-01), after r4's blind review

r4's review found one blocking point and eight should-fix items; all are taken. Where r5 and the text above disagree,
r5 holds.

**The signal (blocking).** r4's handler set a flag the main loop never woke to read (the loop waits in `Client._next()`'s
`incoming.get()` with no timeout; measured: the process outlived SIGTERM until SIGKILL). The handler writes one byte to a
self-pipe; the main loop's every wait (`incoming.get`, `Client.confirm`'s read, the connect flow's, `Services.start()`'s
joins) waits on that pipe too, or with a short timeout that checks it, and on a byte raises `SystemExit` there, so
`atexit` runs `stop()` on the main thread with no lock held. The test: SIGTERM with the main thread idle in the queue, and
with it inside each of those waits, ends the process within `STOP_GRACE_S` plus a second, its services' tasks cancelled.

**The should-fix items:**
1. **A dead child's tasks.** When the child a task was made on dies and no call restarts it, the poller restarts it for
   the poll (as `call()` does); a restarted child answering `-32602` ends the task with r2's reason, and a child that
   can't start ends it `failed` ("its server stopped"). A task is never left `working` on a dead child.
2. **Silence isn't cached.** Only a `DiscoverResult`, `-32022` or an explicit non-modern error is cached as an era; a
   child that was served legacy because the probe timed out is probed again at its next start.
3. **Which thread runs the task calls.** `task_status`, `task_result` (it waits up to `TASK_WAIT_S`), `task_cancel`, and a
   client's `tasks/get` / `tasks/cancel` that reach a service go through the service-call threads (`Client.service_call`),
   with their slots and their cancellation, never on the main loop.
4. **One hung child holds nothing else.** One poller per service, not per session; `stop()`'s cancels run on threads
   joined with `STOP_GRACE_S` as their limit, then the children are stopped whatever they did.
5. **A task's `input_required`** is settled as r3 item 4 settles a plain call's: the task is cancelled at the service and
   ends `completed` with an `isError` result saying the service asked for what brunna doesn't relay (base 13b's
   `failed`/`-32021` goes).
6. **The `-32601` fix** this design describes as today's is merged before 13a is built (it is on its own branch while this
   is written); 13a's legacy goldens are taken after it.
7. **Call records.** A call answered with a task writes no record of its own; the task's record is written once, at its end,
   by the poller (or by `stop()`). The table keeps the tool's name. The record keeps `calls.jsonl`'s fields; how a task
   ended goes in a new optional field (`ended`: `completed`, `failed`, `cancelled`, `session`), which its readers ignore
   when absent (the contract gains the field, keeping its version).
8. **The era cache** is one file per (service, version) under `<state>/services/eras/`, written then renamed; a file that
   can't be read counts as no entry (a probe).

#### For the build (r5's blind review, 12-01: nothing blocking; its should-fix items, taken)

1. **Every main-thread wait wakes on a signal**, beyond r5's list: `Client.finish()` (it skips threads whose request was
   already answered with a task, so it never waits on a detached call), `hubbus_cli`'s and the connect flow's subprocesses
   (polled in short slices, killed on the signal). The wakeup is `signal.set_wakeup_fd` (written from C on any thread),
   not a Python handler's write. r5's test covers a signal during a mail tool and after stdin's end with a task open.
2. **The poller's restart** is of the service's *current* child when that one is dead (never a draining old one), checks
   `stopped` before it starts and adopts (as `_start_one`, `_admit` and `_swap` do; `call()`'s restart gains the same check),
   and is bounded: after 3 restarts in `TASK_MAX_S` that die, the service's open tasks end with its reason.
3. **Task tools and slots.** `task_status` and `task_cancel` (and a client's `tasks/get` / `tasks/cancel`) take no
   service-call slot (a table read, a cancel); `task_result`'s waits have a pool of their own (`TASK_WAITS`, 8). A client's
   `tasks/*` refused for load gets a JSON-RPC error, never a tool result.
4. **brunna's own endings carry a JSON-RPC error**, as `failed` must: `-32603` with the reason in `message` and a stable
   `data.reason` (`removed`, `withdrawn`, `not_consumed`, `time_limit`, `no_tasks_in_new_version`, `lost_on_restart`,
   `server_stopped`). The service's own errors pass as they came.
5. **Call records.** One writer per task, guarded once: the poller for a service task, the held call's `finally` for a
   brunna-made one; `stop()` writes only for tasks neither will (and marks them written). `ok` is false for `failed` and
   `session`, true for `completed` (a tool error included), false for `cancelled`. There is no contract file for
   `calls.jsonl` yet: the field is documented in `service_index.record_call`'s docstring, and readers ignore it when absent.
6. **The era cache.** A project's own service without drain has no version to key on: it is keyed by the service alone
   and re-probed when a request fails (r4); a child that exits on `server/discover` is cached as legacy (that is
   deterministic for its version), so it starts once, not twice.
7. **The self-pipe** of r5 is `set_wakeup_fd`'s descriptor (item 1).

#### Measured 12-01 and 12-02 (M0–M3, before 13a and 13b)

Versions: Claude Code 2.1.332 (the CLI; the Desktop app's own copy, 2.1.331, not measured apart), Codex CLI 0.172.0,
the-crucible main 14913f2 (mcp 2.3.0, FastMCP 4.1.3), hetero-compute's main of 12-01. The services were driven with raw
JSON-RPC over stdio, each started as `service_index.launch` starts it for the relay; the clients ran against a throwaway
stand-in server (standard library only, logging every frame and every signal with its time), given to them only on the
command line (`--strict-mcp-config --mcp-config`, Codex's `-c` with `--ignore-user-config`) in a scratch folder; no
user-level settings were touched. Each result below says how it was got: **measured**, **read** (from the client's own
code, not run), or **not measured**. 12-02 (M1b below): Claude Code 2.1.334 (the hub's copy had updated overnight), the
same stand-in, a scratch config folder, `claude -p` and interactive sessions driven through a terminal.

**Not measured 12-01, and why.** The owner's Claude Code login on the hub machine has expired ("reached its time limit and
cannot be renewed"), and running claude for a measurement on the platform's headless token was refused by the measuring
session's permission check. So on 12-01 Claude Code was measured up to its first model turn and not past it. On 12-02 the
owner approved the headless token for these runs, and the rest was measured (M1b); the connect flow's question is still
not measured.

**M0, the services (measured).**
- the-crucible: first answer 0.95 s after its start (five runs, 0.95–0.96 s, the machine at rest); **3.5–7.5 s** in six runs
  an hour later with the machine loaded (load average 57–62 on 14 cores: other sessions' test runs). `server/discover`
  before `initialize`: a `DiscoverResult` (2026-07-28; `tasks` and `ui` extensions; `ttlMs: 0`, `cacheScope: "private"`).
  **After that, the same connection refuses `initialize`** (`-32022`, `data.supported`/`requested`): its era is fixed by the
  first request. A modern `tools/list` answers 0.3–0.5 s after the discover (44 tools, `resultType`, `ttlMs: 0`); one
  without the modern `_meta` is `-32602`.
- hetero-compute: first answer 0.04 s (0.09 s loaded); `server/discover` gets `-32601`, and `initialize` then works on the
  same connection.
- The review service isn't installed on this hub; not measured.

**M1, Claude Code 2.1.332 as a client (measured up to the first model turn, `claude -p`).**
- Against a modern server: it probes at once (`server/discover`, id `server-discover-probe-1`), then
  `subscriptions/listen` for `toolsListChanged` (only because the server declared `tools.listChanged`; it took the
  acknowledgment), then `server/discover` again and `tools/list`, all within 6 ms (110 ms loaded). Each of these requests
  declares the tasks extension in `_meta[…clientCapabilities].extensions`, with `roots` and elicitation (`form`, `url`),
  the probe and the listen included. (12-02 corrects what 12-01 drew from this: `claude -p` does **not** declare it on
  `tools/call`, M1b.) A `list_changed` sent 50 ms after its `tools/list` drew no new `tools/list` in the second before the
  run ended (inconclusive on 12-01: the run ended on the login; measured 12-02, M1b).
- Against a server refusing the probe (`-32601`): it falls back at once to `initialize` at **2025-11-25** (roots,
  elicitation, no extensions), `notifications/initialized`, `tools/list`: legacy, unchanged. Answered `2025-06-18` to that
  `initialize`, it goes on as before. So r3 item 7's question has its data: Claude Code asks 2025-11-25 and accepts 2025-06-18;
  Codex asks 2025-06-18 (M2).
- Read: Claude Code keeps a per-server cache of modern verdicts (`state/mcp-discover-verdicts.json` in its config folder; the
  hub's holds 19 stdio servers, every one modern, none legacy) and re-opens a dropped listen stream; on stdio it probed again
  on every start measured.
- **The session's end (measured, `claude -p`):** SIGINT first, with stdin still open; SIGTERM 0.10 s later; killed 0.49–0.50
  s after the SIGINT (three runs; a stubborn stand-in's heartbeat stops there). These runs ended on the login error; a run
  that ends normally, and an interactive session's `/exit`, are not measured.

**M1b, Claude Code 2.1.334 past the first model turn (measured 12-02).** Each a run of its own, Haiku, the stand-in's
`slow` tool marked `execution.taskSupport: optional` unless said otherwise.
- **`claude -p` never declares tasks on `tools/call`**, though it declares them on the probe, the listen and `tools/list`:
  plain `-p`, `-p` with `--input-format stream-json`, and a tool marked `taskSupport: required` all sent the call without
  the extension, so the stand-in answered inline (a 20 s call came back inline after 20 s). Read: a call goes without
  tasks when the session isn't interactive (unless it runs for a waiting subagent or a background hook), when the
  `tengu_glowing_lark` flag is off (on by default only for the `cli` entrypoint) or `CLAUDE_CODE_DISABLE_MCP_TASKS` is
  set, and for servers on a `tengu_gleaming_creek` list.
- **Interactive: a task is moved to the background at once.** The call declared the extension, got a `CreateTaskResult`,
  sent a first `tasks/get` 14 ms later and then one every 5.0 s (the `pollIntervalMs` given); the model's turn ended in
  about 6 s ("moved to the background as a server-side task … I'll get the result as a task notification"), and when
  `tasks/get` said `completed` (40 s) the result reached the model as a task notification and it answered with it.
- **`tools/list_changed`: a new `tools/list` 2 ms after the notification**, in `-p` and interactive alike, while a task
  was being polled; a tool added that way was called in the next turn.
- **A stdio server killed mid-task isn't restarted**: in 95 s no new server was started, its tools were gone ("no longer
  available in this session"), polling stopped, and the task stayed "still running" (its status "not known because the
  server isn't connected") until the session ended. **Reconnected by hand (`/mcp`, Reconnect), it polls the old task id
  on the new server every 5 s, and a `-32602` "unknown task" doesn't end it**: fifteen of them in 70 s, the task still
  shown running, until the session ended.
- **The session's end, interactive, a task open:** `/exit` asks "Exit and stop tasks"; chosen, it sends **no
  `tasks/cancel`**, then SIGINT, SIGTERM 0.10 s later, and a kill 0.49 s after the SIGINT, as `-p` does (M1).

**M2, each client's call timeout.**
- Codex 0.172.0 (measured): `tool_timeout_sec`'s default is **300 s**, not the 60 s the base text has: a 120 s call came back
  inline, a 2000 s one failed at 300 s ("timed out awaiting tools/call after 300s") with `notifications/cancelled` sent to the
  server; with `tool_timeout_sec = 20` it failed at 20 s the same way. The owner's Codex config sets no timeout for `brunna`.
  Codex is legacy only: no probe, `initialize` at 2025-06-18 (elicitation, an experimental `codex/auth-change`). At its end:
  SIGTERM with stdin closed at the same moment, killed 0.9 s later.
- Claude Code 2.1.332 (read, not run: no model turn): a call's hard limit is the server's `timeout` (≥ 1000 ms), else
  `MCP_TOOL_TIMEOUT`, else 100 000 000 ms; and a stdio call that gets **no response and no progress for 30 min**
  (`CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`, 1 800 000 ms; 300 000 ms for other transports) is aborted, checked every 30 s. The
  owner registers `brunna` with no `timeout`. A further cap in the same code wasn't resolved; until a real slow call confirms
  it, Claude Code's limit counts as "at least 30 min of silence".

**M3, the-crucible's task server (measured, straight against its server; the relay doesn't speak 2026-07-28 yet).**
- A declaring `tools/call` (`invoke_arena`, one small model) gets a `CreateTaskResult` at once (`ttlMs` 7 days,
  `pollIntervalMs` 5000); `tasks/get` without the declaration is `-32021` with `data.requiredCapabilities`; `working`, then
  `completed` about 2.4 s later with the tool's result inlined; `tasks/cancel` of a completed task is acknowledged.
- **After its server is killed mid-task, a new server answers `tasks/get` for the same id `working`** (its last update
  unchanged) until the job's heartbeat is 90 s old, then `failed` with `-32603` and a `statusMessage` saying the process ended.
  It never answers `-32602` for it; an unknown id is `-32602`. So r2's `lost_on_restart` (a `-32602` after a restart) never
  fires for the-crucible: a task on a child that died is reported `working` for up to 90 s and then ended by the service's
  own `failed`, which passes as it came (For the build, item 4). r5 item 1 and For the build item 2 hold as written.
- Side effect: the two measured calls each made a thread in the-crucible's data (one finished, one killed mid-turn); the
  project was told.

**What it means for the design's numbers. Each point that contradicts the design was reported to the owner, not decided here; the owner's answers (12-03) follow.**
- **`TASK_AFTER_S`:** the owner's rule (the shortest measured client timeout, less 10 s) gives **290 s**, Codex's 300 s
  being the shortest (Claude Code's is at least 30 min). That contradicts the "about 50 s" the rule was given with (Codex's
  default was taken as 60 s). The rule stands; whether 290 s is the value wanted, or a lower one so that a client sees a
  task sooner, is the owner's.
- **`TASK_WAIT_S`:** under every measured timeout: anything up to 290 s holds for both; the design has no number yet.
- **`PROBE_S` (3 s) contradicts M0 under load:** the-crucible's first answer was 3.5–7.5 s on a loaded hub. A probe given up
  at 3 s would serve it legacy, and since the-crucible had already read the `server/discover`, its late `DiscoverResult`
  would be followed by an `initialize` it refuses (`-32022`). Either `PROBE_S` is raised toward `START_S`, or a child whose
  probe timed out is never sent `initialize` on the same connection (restarted and served legacy, as r4 has for one that
  exits). Not changed here.
- **The era cache:** today's two services answer the probe explicitly, and the probe is their first request, so a modern
  child loses nothing to it and a legacy one one round trip of milliseconds; the cache saves time only for a child that is
  silent or slow, which the load case above makes real for the-crucible.
- **`STOP_GRACE_S` (5 s) contradicts the clients' exits:** Claude Code kills a stdio server 0.5 s after its first signal,
  Codex 0.9 s after its SIGTERM. A `stop()` that cancels service tasks and writes their records within 5 s is cut off at
  0.5–0.9 s; r5's test bound ("within `STOP_GRACE_S` plus a second") can't hold under them. And Claude Code's first signal is
  **SIGINT**, which r4/r5 don't name (they name SIGTERM and SIGHUP). The children run in their own session
  (`start_new_session`), so a killed `brunna mcp` leaves them to end on their stdin's end.
- **The native path (M1b):** only an interactive Claude Code session declares tasks on a call; it backgrounds the task at
  once, polls at `pollIntervalMs` and hands the result to the model, which is the path 13b plans. `claude -p` (the
  platform's own headless runs among them) never declares them on a call, so 13b serves it inline, within its call
  timeout (M2, at least 30 min of silence), and the task tools (`brunna mcp`'s own, for clients without the extension) are
  what it has for longer calls. Nothing in the design assumed otherwise; 12-01's line that `-p` declares on every request
  was wrong for calls.
- **A `-32602` doesn't end a task at Claude Code (contradicts the design's use of it).** The design answers `-32602` for a
  task id from another `brunna mcp` (the table is the process's own) and for an evicted result ("expired"). After a
  reconnect, which starts a new `brunna mcp`, Claude Code keeps polling its old ids every 5 s, gets `-32602` each time, and
  shows the task running until the session ends: the client's wait never ends, and nothing tells the model. A `failed`
  task status (with the reason) would end it; which to answer, and whether a new process can tell an id it never issued
  from a mistyped one, is the owner's. Not changed here.
- **A killed `brunna mcp` isn't restarted by Claude Code** (M1b): its tasks are lost to the session until the owner
  reconnects by hand, and then the point above applies.
- **`stop()`'s `tasks/cancel` comes from brunna alone:** Claude Code's "Exit and stop tasks" sends none to the server, and
  kills it 0.5 s after the SIGINT; the `STOP_GRACE_S` point above holds for interactive sessions too.


#### The owner's answers to the measurements (12-03)

The owner took each recommendation. Where this and the text above disagree, this holds.

1. **A task brunna no longer holds ends `failed`, not `-32602`** (M1b: Claude Code polls an id answered `-32602` until the
   session ends). brunna's task ids carry a marker of the project (a short hash of its name, never the name) beside their
   random part. `tasks/get` for an id with this project's marker that isn't in the process's table answers a `failed` task
   (`-32603`, "lost when brunna mcp restarted: a task is kept only by the process that made it"); `tasks/cancel` for one
   answers the same. An evicted result answers `failed` too ("its result expired after `TASK_KEEP_S`"), replacing r3's
   "`-32602` "expired", never `failed`". An id without the marker (another project's, a mistyped one) stays `-32602`.
2. **`PROBE_S` goes; the probe waits up to `START_S`.** The probe is a child's first request, so waiting for its answer is
   waiting for its start. A child that answers nothing by `START_S` is never sent `initialize` on that connection: it is
   restarted and served legacy, as r4 has for one that exits on the probe, and its silence isn't cached (r5 item 2).
3. **`stop()` writes first and doesn't wait.** On a signal or `atexit` it writes each open task's call record ("ended with
   the session") before anything else, then sends `tasks/cancel` for each open service task without waiting for the
   answers, then stops the children as today. `STOP_GRACE_S` becomes 0.3 s and bounds only the cancels' sending (r5
   item 4's joins), so the whole of `stop()` fits in the 0.5 s Claude Code leaves (M1, M1b). r5's test bound becomes: the
   process ends within 0.5 s of the signal, every open task's record written; the cancels are checked at the stand-in,
   not required.
4. **`TASK_AFTER_S` is 290 s**, the owner's rule as it stands (Codex's 300 s less 10 s). A lower value would only show a
   client a task sooner, not bring its result sooner.
5. **SIGINT is handled as SIGTERM and SIGHUP are** (the self-pipe of r5's blocking point): it is Claude Code's first signal.

#### Built 12-03 (13a)

`bin/mcp_server.py` serves each request in its own era (`Req`): an `initialize` is legacy and answered as before (the
version asked for still echoed, r3 item 7; `tests/fixtures/mcp-legacy-golden.json`, taken before the build); a request
whose `_meta` names the protocol version is modern. `server/discover` is answered whatever `_meta` it carries (it is a
probe), with the instructions `initialize` gives (`RUN_INSTRUCTIONS` for a confined run), `ttlMs: 0`, `cacheScope:
"private"` (tools/list too); `-32022` lists only modern versions; every modern result carries `resultType`. `Streams`
sends `tools/list_changed` unsolicited only after an `initialize`, otherwise on each listen stream that asked for it,
after its acknowledgment, one with nowhere to go kept for the first such stream; `notifications/cancelled` naming a
stream ends it. The connect question is an `input_required` whose `requestState` is HMAC-bound (a key of the process's
own) to the server's folder, the folder asked about, the arguments and `ASK_S` (300 s); a retry whose state doesn't
verify, or whose `inputResponses` don't answer it, connects nothing. `bin/mcp_relay.py`'s `handshake` probes, falls
back and restarts in one place (the four places that start a child call it); `bin/service_tools.py` keeps the era file
per service and version (`<state>/services/eras/`), retries a state-only `input_required` (`MRTR_TRIES`, 3) and ends one
with `inputRequests` as a tool error; `brunna service check` prints the era and the probe's time. Tests:
`tests/test_mcp_eras.py` (every probe outcome against a stand-in, the cache and its re-probe, MRTR, a silent child routed
late), `tests/test_mcp_server.py` (the golden, a modern session, listen streams, the connect question).

The code's blind review (12-03) found nothing blocking; its should-fix items are taken: a `DiscoverResult` naming no
version brunna speaks is reported as `-32022` is (no `initialize` after it, nothing kept); a child that exits on the
probe is kept as legacy only once its legacy start has worked (a crash at start isn't taken for the version's answer); a
kept `-32022` is probed again on the same start (no extra process); `server/discover` is answered at any version its
`_meta` names.

Measured against the worktree's server: Claude Code 2.1.334 (`claude -p`, a scratch config folder, no login, so up to
its first model turn) probes, gets the `DiscoverResult`, opens a listen stream for tool changes (acknowledged with its
id), discovers again and lists the tools at 2026-07-28, as M1 saw against the stand-in. Not measured on a real client:
a `list_changed` after a swap, and the connect question by MRTR (both need a model turn).

**Two points for the owner, built with a default and not decided here:**
1. **A silent child's second start gets a `START_S` of its own**, so such a child may take up to twice `START_S`. One
   that comes up after the first tool list was made is routed then and the client told with `list_changed`, as a
   service consumed since is. The design gave the restart no budget.
2. **A legacy server that ignores a request it doesn't know**, rather than answering `-32601`, is silent to the probe
   and so costs `START_S` (20 s) at every start, since silence isn't cached (12-03, 2). The relay's own test stand-in did
   this until it was given the `-32601` that SDK servers answer; `docs/service-authors.md` now tells authors. Whether to
   keep "silent, then served legacy" per version, so it costs once, is the owner's.

**The owner's decisions (12-03), as recommended:**
1. The silent child's second start keeps its own `START_S`, as built (a start takes at most about 40 s; tools that come
   up late are added and the client told).
2. "Silent, then legacy" isn't kept: silence stays uncached (12-03, 2), or a modern server that happens to start slowly
   on a loaded hub would be served legacy until its next version. Instead `brunna service check` names a server that
   stayed silent to `server/discover` and was then served legacy (⚠️, the check doesn't fail on it): not answering a
   request it doesn't know breaks JSON-RPC (`-32601`), costs `START_S` at every start, and is its author's to fix. Built
   12-03 (`era_line`, `tests/test_mcp_eras.py`).

#### Built 12-03 (13b)

The table and its poller are `bin/service_tasks.py`, the process's own, in memory (r4). Task ids are
`brunna-<marker>-<128 random bits>`, the marker 8 hex digits of a SHA-256 of the project's name; an id with this
project's marker the process doesn't hold answers a `failed` task (`-32603`, `data.reason` `brunna_restarted`), an
evicted or expired one the same with `expired`; any other id is `-32602` (12-03, 1). Admission is at the call's start
(`Tasks.reserve`): `TASK_OPEN` 32 and `TASK_SLOTS` 8 counted at once, dropped on an inline answer.
`bin/service_tools.py`'s `Services.call` returns a result or a `Task`: to a child that serves tasks
(`Child.serves_tasks`: modern, the extension in its capabilities, and its version drains, r3 item 12) a call with room
goes with the declaration, and a `CreateTaskResult` is adopted into the table before the client is answered; to any
other child a call with a slot runs on a thread of its own, answered inline if it ends within `TASK_AFTER_S` (290 s),
else as a held task that runs to `TASK_MAX_S` holding its `SERVICE_CALLS` slot. One poller per service polls at the
service's `pollIntervalMs` (at least 2 s) on the current child, starts a dead one again (at most 3 in `TASK_MAX_S`,
then `server_stopped`), and ends each task as the design says: the service's `failed` as it came, `lost_on_restart`
on `-32602`, `no_tasks_in_new_version` on `-32601`, `time_limit` past its `ttlMs` or `TASK_MAX_S` (cancelled at the
service), an `input_required` cancelled and ended `completed` with a tool error; a service stopped as removed,
withdrawn or no longer consumed ends its tasks with that reason. Results are filtered as a call's are, kept
`TASK_KEEP_S` (their `ttlMs` extended to cover it), the oldest evicted past `TASK_KEEP_MB`. Each task writes one call
record at its end, with `ended` (`service_index.record_call`). `bin/mcp_server.py`: `server/discover` declares the
extension; `tasks/get`, `tasks/cancel` (on a thread, no slot), `tasks/update` (`-32602`) and a listen for `taskIds`
(`notifications/tasks` with the whole task) for a declaring request, `-32021` for a modern one that doesn't, `-32601`
for a legacy session as before; a non-declaring call is answered inline up to `TASK_AFTER_S`, then with the text naming
the task, and `task_status`, `task_result` (`TASK_WAITS` 8) and `task_cancel` are listed beside `services`. Once
answered as a task, the request id leaves `inflight`, so its `notifications/cancelled` is ignored. Signals: SIGTERM,
SIGHUP and SIGINT set a flag; every main-thread wait (the queue, `confirm`, `Services.start()`'s joins, `finish()`,
hubbus's and connect's subprocesses) is in 0.1 s slices that raise `SystemExit` there; `stop()` writes every open
record ("session"), sends the cancels (`STOP_GRACE_S` 0.3 s), kills every child and waits 0.1 s in all. `brunna
service check` fails a service that declares tasks without drain. Each runtime adapter declares its client's measured
call timeout (`MCP_CALL_TIMEOUT_S`: Claude Code 1800, Codex 300), read only by a test that holds `TASK_AFTER_S` to the
owner's rule. Tests: `tests/test_mcp_tasks.py` (the table, the poller, held tasks, admission, eviction and `stop()`
against the stand-in's tasks mode, modelled on M3; whole sessions through `brunna mcp`: the native path with its
notification, the ids, `-32021`, the fallback path, and each of the three signals ending the process within 0.5 s with
the record written and the cancel at the stand-in), and a legacy session with a consumed service pinned byte for byte
before the build (`tests/fixtures/mcp-legacy-services-golden.json`; unchanged but for the three task tools beside
`services`).

The code's blind review (12-03) found one blocking point, taken: a client's `notifications/cancelled` for a request
not yet answered, while brunna waited inline on a service's task, reached nothing (the service's job ran on, up to its
ttl). Until a request is answered, its cancel now cancels its task (`tasks/cancel` at the service, or the held call),
and the cancelled request gets no answer. Its should-fix items, taken: a cancelled held call stops waiting for its
answer (`Child.request`'s `abort`), so its `TASK_SLOTS` and `SERVICE_CALLS` slots are freed at once, since a server
needn't answer a cancelled request; `detail` reads under the table's lock; a result past `TASK_KEEP_S` is evicted when
asked for; a task adopted after `stop()` gets its record and cancel; and the tests for a signal after stdin's end with a
task open, during `Services.start()` and during the connect question, and for admission at the slot cap.

Not measured on a real client: Claude Code's interactive path against `brunna mcp`'s own tasks (it needs a model turn),
and the-crucible through the relay (calling its tools writes into its data; M3 measured its server directly).

**Points for the owner, built with a default and not decided here:**
1. **`TASK_WAIT_S` is 290 s**, as `TASK_AFTER_S` (the design gave it only "under every measured timeout").
2. **`tasks/cancel` for a task this process doesn't hold** answers the acknowledgment the spec defines (`resultType:
   "complete"`) with the `failed` task's fields beside it, so it is both the spec's empty result and 12-03's "the same
   as tasks/get".
3. **Two reasons beyond For the build's list**: `brunna_restarted` and `expired` (12-03 added both endings).
4. **The signal's wakeup is a flag with 0.1 s slices**, not `signal.set_wakeup_fd`: a Python handler runs on the main
   thread between bytecodes, and every main-thread wait is sliced, so it reaches the same point (measured: each signal
   ends the process within 0.5 s).
5. **Service tools carry `execution: {taskSupport: "optional"}`** in a modern `tools/list` (not legacy), since any of
   them may go on as a task; the spec doesn't name the field, but M1b measured Claude Code's native path with it set,
   and without it not at all.
6. **The 290 s change** (a call between `TASK_AFTER_S` and `CALL_S` from a client without the extension now gets the
   text and polls) is said in the rules topic `services` and the commit; it carries no `!`.

**The owner accepted all six as built (12-03).** For 6: the commit can't be retitled (the repo is public), so the next
release's notes say the change in a line of their own: a call still running at 290 s, from a client without the
extension, now gets the text naming the task and polls, where it used to be held up to `CALL_S`.

#### Measured on a real client (12-22)

What was left unmeasured above, measured: Claude Code 2.1.353, interactive, in a consumer's folder of a throwaway
platform (config, state and secrets of its own), against `brunna mcp` with a copy of the-crucible as the service (its
scripted models, a placeholder key, all its data in the throwaway folder); logged in with the platform's headless
token, Haiku. Asked to call `invoke_arena` and write a file while it waits: the call was answered at once with a task,
Claude Code showed it in the background ("1 MCP task"), and the model wrote the file and ended its turn (24 s). Claude
Code then asked `tasks/get` every 5 s by itself; the task completed at 81 s, and at 82 s Claude Code handed the result to
the model as a task notification, which went on with it, no one typing. The native path works end to end.

**What was missing is the agents' choice.** Until then no service call had ever made a task (`calls.jsonl`: no row with
`ended`): agents used a service's own job tools in its place, here the-crucible's `start_job` and `job_status` with its
60 s wait, which its own description recommended for long calls, so every wait held the session's turn. The MCP
instructions and the rules topic `services` now say to call a service's tool directly however long it runs, and the
service was asked to stop recommending its job tools for that. Not measured: a client without the extension (Codex) on
a call past 290 s, which gets the text and polls with `task_result`.

## Steps

Each gets its own blind review before it is built.

1. **The manifest contract** and its validator; `docs/service-authors.md` first draft; the owner's public review
   service writes its manifest (a request to that project: it has a CLI and MCP already).
2. **Installed services**, in two:
   - 2a (detailed below): the services' own entries, folders, read-only code and the setup profile, `brunna service
     add` / `remove` / `list` / `secret` / `run` (the owner's terminal only), setup as the service, the services'
     read model in both adapters. Done when the fixture service passes the tests below on macOS and in the Linux
     container, and the review service, added by hand from its GitHub URL in a throwaway instance on macOS, answers
     its CLI in its sandbox.
   - 2b: updates by tag (setup beside, the more-asked wait); the services' data in the nightly backup and their
     secrets in the daily check. The outbox location moves to step 4, where it is first used.
3. **Consumers** (3a: unsandboxed consumers, built first; 3b: sandboxed ones and sandboxed projects' services,
   detailed above): `provides`/`consumes`
   with `contract: service`, `callers`, `brunna mcp` serving consumed services'
   tools as the service, the folder-only identity and the confined refusal (tested on Seatbelt and Landlock), the
   per-runtime measurements above, the `services` tool, accounting. Done when a session
   of a sandboxed project and one of an unsandboxed project each call an installed service's tool, and a project not
   in `callers` is refused.
4. **Principal Handoff for services**: the `principal` grant, the answer path for requesters with no STATE.md and its
   conformance argument, the waiting-call rule; the letters to agent-ops-specs and Muninn about a transport binding.
5. **`brunna service run`**: the `use` request, run as the service through `isolation` on macOS and Linux.
6. **For developers**: `brunna service init` / `check`, `docs/services.md`, the catalog with the owner's services.
7. **Egress confinement** (the proxy and the per-adapter rules); then others' services may be listed.
8. **The catalog once others list services**: listings without `interface` and with the GitHub id, withdrawals
   (`unmaintained`, `unsafe`) by repository and commit, fetched daily from brunna's newest release, a new release
   taken after three days, one run check, the check workflow in brunna's repository, the line in `init`.
9. **Linux egress, the same as macOS**: a seccomp supervisor for `connect`, no UDP or raw sockets, no network where it
   can't run. Built 11-29.
10. **A service's earlier data brought in** (`import`, manifest v2): built 11-30.
11. **A new version taken up by the sessions already open** (drain, manifest v3): built 11-30.
12. **What a project consumes taken up by the sessions already open**: a consumes or callers change reaches an open
    session within a minute, with `tools/list_changed`. Built 12-01.
13. **Long calls as tasks, whatever the client supports**: 13a, `brunna mcp` and its relay in both protocol eras; 13b,
    MCP Tasks ended at both sides, with brunna's own task tools for clients without the extension. Design r4 12-01,
    after five blind reviews, the last with nothing blocking; a service's tasks end with their session (the owner). 13a
    built 12-03; 13b built 12-03.
14. **An idle server let go until its next call**: built 12-28. Measured that day, 23 open sessions each kept one
    server of the same service, 5.4 GB in all, most of them idle for half a day. A server whose version declares drain,
    not called for 30 minutes and with no task under way, gets step 11's drain notice; its tools stay listed and the
    next call starts one again (1.3 s for that service). One that doesn't declare drain is left alone: brunna can't
    tell whether it still works on something. A session already open takes this up when its `brunna mcp` next starts.

## Decided by the owner (11-28), and open

- Installed services follow release tags automatically (set up beside, replaced only if setup passed, a moved tag
  refused); one whose manifest asks for more than was granted waits for the owner.
- The first public service is the owner's public review service alone; the compute project stays the owner's own
  (kind 1) until the owner decides otherwise.
- Asked of agent-ops-specs (11-28, the owner's go): Transport 0.1 (experimental, pushed; Muninn serves it since
  11-28) and the Program binding (written, then deferred the same day by the owner: no service asks for itself).
  Open: when brunna's bridge moves to Transport.
- 11-30, from the review service's letter (m11300342), the owner's choices:
  - another project's tools reach a project only as a service: a line in the rules' core and the detail in the
    services topic (built 11-30);
  - a nightly read-only check, `brunna/direct-mcp` (`bin/check-direct-mcp.py`, each tool's settings read by its
    adapter's `mcp_registrations`): a project's direct registration of a service's MCP server gets a request to consume
    it instead, one in the user's own scope a task for the owner; the platform never edits those settings (built
    11-30);
  - a service a user ran on its own before installing it through brunna starts with fresh data: an import step
    (`brunna service import <name> <folder>` at the owner's terminal, the service providing an import command) is to
    be designed and reviewed before it is built;
  - the platform relays a client's parallel calls to a service in parallel (built 11-30; it relayed them one by one).
