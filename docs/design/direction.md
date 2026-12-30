# Direction and what is left

The one place that says where brunna is going and what is still missing. Each design doc holds its own details; this file
holds the decisions that span them, every plan's phases, and what each one still lacks. **When a step lands, a plan
changes or the owner decides a direction, update this file in the same change.** A direction agreed only in a
conversation is lost when that conversation ends.

Checked against the code on 2026-11-13 (main at `c39867ff`). Several design docs' own status lines were behind the code
that day; they are listed at the end. Entries after that carry their own dates; on 2026-12-14 (main at `7767e72b`) the
places where one section had moved on and another hadn't were brought in line.

## The direction (decided)

| Since | Decision | Where it is written |
|---|---|---|
| 10-24 | Tools stay current and never fall behind silently; no unified update flow is wanted | `runtime-versions.md` DV2 |
| 10-25 | Every layer is an interface; Claude Code is one implementation | `runtime-abstraction.md` |
| 10-26 | Code, config, data and secrets are separate; a newcomer's install is the reference | `new-user.md` |
| 10-26 | Specs, open source and articles are pushed together; Principal Handoff is the first spec | `specs-and-open-source.md` |
| 10-26 | An evaluator at every point where a model is called, so models can be swapped on evidence | `evaluators.md` |
| 10-29 | Any coding agent, any LLM, any key: the platform guarantees the result, a tool's features only reinforce it | `tool-agnostic.md`, AGENTS.md "Tool neutrality" |
| 10-29 | The user picks the model and the provider and brings the key | `llm-providers.md` |
| 10-29 | The personal assistant is optional; a minimal owner side is built in | `tool-agnostic.md` "Confirmed" |
| 10-29 | No privacy routing or enforcement until the evaluators can measure it | `llm-providers.md` step 5 |
| 10-29 | Evals first, then translate everything | `i18n.md` |
| 10-31 | One project = one git repo is a special case of a general model; build the final architecture, no workarounds | `projects-and-repos.md` §8 |
| 10-31 | Take what competitors do better | `competitive-gaps.md` |
| 11-01 | Three tiers for agents: the CLI and MCP for all, a per-tool adapter only where it adds something | `mailbox-runtimes.md` |
| 11-01 | ~~Memory across projects comes first in how brunna is described~~ (replaced 11-29, below); an always-on machine is optional | `newcomer-path.md` "Positioning" |
| 11-01 | The owner pushes main; users upgrade only to release tags | CONTRIBUTING.md |
| 11-02 | The name is brunna; machines that already exist keep what can't be renamed | `rename-brunna.md` |
| 11-03 | Conversation statistics come from a neutral record of every agent's sessions, not from adapters | AGENTS.md (`bin/sessions.py`) |
| 11-06 | A letter goes first to a session that already has the context | `mailbox-session-first.md` |
| 11-08 | The platform runs its own checked copy of each coding agent; the tool's own auto-update stays on | `runtime-versions.md` DV1–DV5 |
| 11-09 | A project's code asks the platform for model calls and confined agent calls; it never calls a provider itself | `project-agent-calls.md` |
| 11-13 | Every platform run of Claude uses the headless token; the subscription login is only for registry jobs with `connectors: true`, and the hourly login check looks at it only while one exists | `known-issues.md` "Three credentials", `bin/check-claude-login.py` header |
| 11-15 | A letter doesn't wait on a session busy with other work: an idle session is picked first, and a busy one that hasn't acked holds it 10 minutes, then the next is asked | `mailbox-session-first.md` "11-15: a busy session" |
| 11-15 | A project's model call can be served by a local model the owner pins it to (`llm.points.<project>/<point>`); the project names only a tier, and a provider configured without `llm.use` moves no other point | `llm-providers.md` "Projects' calls on a provider" |
| 11-16 | brunna never uses the owner's GitHub authority without saying so and an explicit yes; nobody answering is `none` plus a to-do | `platform-push.md` "11-16: the owner is asked before their GitHub login is used" |
| 11-24 | Old code never writes the live registry index; a long-running platform service moves to the new code by itself once the commit is landed and nothing is in flight, and the platform says when one doesn't | `service-code.md` |
| 11-25 | A newer release is said where the user already looks, a security release also by one alert; nothing upgrades by itself and no agent is told to | `bin/upgrade.py` header, `docs/install.md` |
| 11-29 | brunna is described by what it does for agents: it does the risky things for them under the owner's rules (the agent proposes, the platform checks and acts), keeps them apart, keeps work going, and brings the owner only what the owner alone can decide; memory is one of the built-ins, services are other people's tools on the same terms. Three blind reviews of the code, all self-descriptions removed, reached this independently. "Operating system" is an analogy for explaining, never the category | README, `docs/features.md`, AGENTS.md "What this is", the rules file's opening |
| 12-08 | brunna doesn't make the owner install a tool it can do without: the platform's Claude Code and Codex are the vendors' native builds, downloaded and checked, and the user's own copies may come from anywhere; the node services run stays nvm's | `runtime-versions.md` "12-08: the native builds" |
| 12-08 | An existing instance finishes the rename with one owner-run, stop-the-world command; dropping the old names from the code is a later design | `rename-migrate.md` |

**Order of the coding-agent adapters** (decided across 10-29, 11-01 and 11-08; no other doc has it whole):

1. Claude Code, native: all ports.
2. Any CLI agent through `runtime_command`, and ACP agents through `runtime_acp`: in the throwaway copy only (propose,
   then the platform applies). Proven live with Antigravity CLI and Codex (10-29), and with two ACP agents (11-01).
3. **Codex, a dedicated adapter**: designed and cold-reviewed 11-08. Step 2 (sessions the owner opens) built 11-14; Step 1
   (platform runs) 11-14; Step 3 (status, wake, fork) 12-01; Step 4 layer 1 12-01, its sessions not confined until the
   git broker's fence (D9).
4. Antigravity CLI: a later candidate (11-08). Check what it supports before designing. Its terms on personal plans
   (12-01, Google's own pages, undated): clause 6 now permits calling the unmodified `agy` headlessly (`agy -p`) as a
   tool or subagent from another harness, and still forbids using its credentials (OAuth tokens) in other software
   and sharing one person's entitlement; a violation suspends Antigravity only. So the platform may start `agy` with
   the owner's own login as long as it never reads or carries that login, as `runtime_command` already does; on
   11-25 the same pages excluded it.
   The owner decided (12-01): a dedicated Antigravity adapter is next once the Codex adapter (item 3) is complete,
   designed the same way, then cold-reviewed.
   12-29: the owner asked to start with delegation: `runtime-antigravity.md` (branch calls only). Built the
   same day; compared with Codex on three tasks (both right, Codex 3 to 5
   times faster); the owner pinned a first project call to it
   12-30, with an hourly login check, and Codex stays the usual one. Its first two ran out of time and of the plan's
   quota: the owner had what a cut run wrote kept, marked unfinished (`delegated-branches.md`, "A run that is cut off").
5. Every other agent: MCP (the mailbox) and ACP, with no adapter of its own.

**Working rules decided in conversation:**
- Big changes get a blind review of the design before building, and of the code before `merge-branch`.
- The README stays lean; new features go to `docs/` and the release notes.
- Wording never makes the personal assistant sound required.
- **The owner's surface stays small** (11-16): the system may be complex, but the complexity lands on the platform's
  agents, never on the owner. The owner talks to agents, answers one list of decisions, and glances at the state. A
  new feature adds no command the owner has to run: a decision reaches the owner as a question to answer to any agent,
  and the agent runs the command. `brunna --help` lists only the owner's few commands (`help all` has the rest);
  `tests/test_owner_surface.py` checks both. Still leaking (11-16): every push of a sandboxed project needs the owner at a
  terminal, so does every GitHub release of one (`brunna release`, which takes only a typed yes because a release
  can't be undone), and security questions reach the owner in the platform's own terms.

## What is left

Ordered by what unblocks the most. "Owner" means the step waits for a decision only the owner can make.

### 1. Coding-agent runtimes (the critical path)

1. **`runtime-versions.md` steps 1–4: built and merged (11-14).** The conformance runner and Claude's checks, the store
   of checked copies and `brunna/update-runtimes`, platform runs on the store's copy (this machine: 2.1.323), the
   tool folder locked for services and sessions with its control checks, and every version a session runs checked
   when first seen (`brunna/session-versions`) with a narrow gate. A change to the code the safety checks rest on
   runs them again only at night, once a day, for versions in use (12-14, the owner's decision: a day of merges had
   re-run them for every version seen in a week, once per merge). Left: the three pty-driven checks (V-M6). Their
   original outline:
   1. The distribution port, conformance checks per port, the results store, `brunna runtimes`.
   2. The store and `update-runtimes` (promotion, hold-back, rollback); this retires `update-claude`.
   3. Each session's agent version recorded and gated.
   4. One control rule over the tool's own folder.
2. **Codex adapter (`runtime-codex.md`):** step 0 (fail closed) and **step 2** (`bin/runtime_codex.py`: user-level hooks,
   rules by injection, session state; merged 11-14) are built, and so are Step 1 (11-14), Step 3 (12-01) and Step 4
   layer 1 (12-01); Step 4 layer 2 is the one step not built. Step 1 is `runtime-versions.md` step 5.
   - **Step 1:** planned and revised after a cold review (r2), then **built 11-14 on its branch** through r2's step 5:
     the platform's own runs on a checked Codex copy in the store, a fresh Codex home per run (updater, hooks, plugins
     and the shell snapshot off; the run's own `HOME`), the tool list checked before and after every run; completions
     and the judgment points that work in a memory copy; nothing starts in a project's folder (B1); no `confine` port.
     **Step 6 done 11-25:** the login checks pass on 0.172.0, a copy was promoted and a weekly review ran on it; four checks
     whose controls tested nothing were fixed. `brunna llm setup` offers Codex's own login for the platform's decisions (a
     provider, on the owner's own yes; `runtime.default` stays as it was). With Codex only in `runtime.installed` nothing
     new happens (tested). Left: what 0.172's git runs after a session's start (B1 may have changed: D9 starts there).
     D12 and D14 are provisional as recommended, the owner's; D11 and D13 the owner decided 12-01 (`runtime-codex.md`'s
     head).
   - **Step 3:** wake, status, resume and fork. Wake waited on M11 (is a client attached), under D4: measured 11-25 on 0.172, a
     thread unloads 60 s after its last viewer leaves and `SessionEnd` fires then. The owner (12-01): Codex does what Claude
     Code does today, so a Codex session is woken, forked and resumed as a Claude Code session is (D4, D13), its sandboxed
     sessions' settings are rendered now (D10), and his Codex login may be used for the measurements left (D11);
     `runtime-codex.md`'s head says what each means and who builds which. **Built 12-01 (r4, measured and blind-reviewed
     twice):** status and summary from the rollout; a wake asked of the user's daemon over its socket (a thread it has
     loaded, from 0.172, an unsandboxed project's; a message queued as the thread unloaded is taken back); a reply forked
     as `codex exec fork` in a run home of its own, bound to the folder the parent's rollout records, with no shell (a
     shell under the run profile still reaches the keychain), notes and mail only; `llm.py --session` runs the point on
     the session's runtime; on every runtime a fork now needs the session recorded in the recipient project and that
     project not sandboxed. The ≤ 65 s after the last window closes, in which a wake runs a turn nobody watches (Codex
     doesn't say whether a window is attached), the owner accepted 12-01 as Claude Code's (D4). Left: a Codex-only machine
     (`runtime.default: none`) dispatches nothing at all; a loaded thread idle past 2 h reads closed; a queued notice
     whose take-back failed stays in the thread (logged, not retried).
   - **Codex-only, rehearsed 12-20** (`runtime-codex.md`, "A Codex-only install rehearsed end to end"): the nightly notes and
     a session's mail work. R1–R3 and R5–R7 there are fixed the same day (the newest Codex adopted again, mail without a
     prompt, consolidation, dispatch and doctor truthful about what Codex can't run, failed nights said).
     **Triage of letters nobody takes built 12-20** (`run-rule-tools.md`, step 1: the platform's server keeps the run's rules;
     sandboxed projects too; `runtime.default: codex` for a new install on the owner's yes). **Agent jobs with `allow:` and
     `brunna agent` built the same day** (step 2), **the web and jobs on the platform's credentials too** (step 3), and R8's small ones.
   - **On the owner's Plus plan and Codex 0.180 (12-28)** (`runtime-codex.md`, "Measured 12-28"): platform runs, refused since
     the subscription began, work again on 0.172 and 0.180, on the account's own best models. Left: which models a check covered is not recorded.
   - **Step 4 layer 1** (Codex's own sandbox, rendered by the platform): planned and revised after a cold review (r2,
     11-14, on measurements with the owner's login). r2's steps 1–2 are built (11-14): `.codex` and `.agents` are
     protected in every sandbox, and a per-version probe (`conformance_codex.py`) runs. **Steps 3–5 built 12-01** as
     hardening: render-project-settings writes a sandboxed project's `.codex/config.toml` (a permission profile from the
     policy, the network through Codex's proxy limited to the project's domains, approval `never`), the owner trusts the
     folder with `brunna user-settings --trust`, and the check of what loads (the file, the trust, the version's probes,
     each turn) is built. **The owner, 12-01: no Codex session in a sandboxed project is "confined" until the git broker's
     fence is in effect** (Codex's own `git status` in the folder runs the project's git config as the user, B1, measured
     again on 0.172; Claude Code switches its own folder git off), so hub-event still serves none and doctor says why.
     Left: worktrees, the daemon (TUI) measurements, a turn field that shows the network (runtime-codex.md, "Step 4 layer
     1 as built (12-01)"). B1 itself is closed by the git broker's fence (D9's path, below) once a project is switched
     on.
     **The git fence for a switched-on project's Codex sessions designed 12-04** (git-broker.md, "Step 4, Codex:
     design", r8 after seven blind reviews, on measurements of 0.172 without a model): the top `.git` an exact `read`,
     nested `.git` and `HEAD` names denied by character-class globs (a Codex `deny` also refuses reads, so nested repos
     can't be read in place), the broker's session socket listed under the proxy, the wrappers on PATH, only texts
     rendered with the fence accepted for a turn, the switch rendering the fence first and refusing while any Codex
     process runs, two canaries. **Built 12-04, switch state the same day (below)** (git-broker.md, "Step 4, Codex, as built
     so far"): the fenced profile (the readable form only where the broker's record covers the repo, the whole deny
     elsewhere, the volume's case per root), the platform's git and uv first on PATH, the broker's socket, ZDOTDIR,
     BASH_ENV and ENV at `bin/session-shell/` (M31: the wrappers first in every zsh, bash and sh form tried), the
     `GIT_SSH_COMMAND` Codex's sandbox sets declared by pattern, the rules text, the proxy named as the reason such a
     session isn't confined, and the `git-fence` (passes on 0.172) and `git-fence-writes` (both passed 12-07 on 0.172.0, the second after a fix) canaries, neither run by the nightly jobs while no project is switched on; the readable form only at the session folder, git failing closed where it can't be kept, and a switch refused while a runtime can't render the fenced files.
     **12-07, git-broker.md's slices 1–3 of "Step 4, Codex: what is left" built.** Fence results are keyed by the
     native binary's digest, and every Codex install on the machine needs its own pass; all four here pass. The rebuild
     renders fenced first, then refuses while any process may be Codex or a user's Codex config could reach the
     project's git. `profile-reread` and `git-fence-turn` are built (slice 4): the patch tool is driven with no login by a
     stand-in model endpoint on every tool shape the binary parses, and all four binaries pass both.
     **12-08, slice 5a (confinement):** `unconfined(project)` by the switch record, the session binary's digest passes
     of every fence check, the `fenced` mark and pre-switch set (a pre-switch session told why), and
     `HOLDS_SESSIONS_UNFENCED`; the proxy (decision 4) alone still holds a switched-on project's Codex sessions.
     **12-08, slice 6 (the marks):** a switched-on project is marked while something may have written its git dir.
     While a mark stands, its Codex sessions aren't confined and `land` refuses; a clean git_fence scan after the cause
     ended clears it. What marks a project:
     - the hook's own turn, when its settings could write the project's git;
     - the rollout scan (`brunna/codex-rollouts`, every 15 minutes, and the rebuild before `begin` and `finish`): a
       turn with no pass, a model or tool the checks didn't drive, an MCP call that ran, or a config problem that
       appeared after the switch;
     - the installs job (`brunna/codex-installs`, hourly; it first runs the checks a binary lacks): an install, or a
       running Codex, with no pass.
     Every MCP server but the platform's own must be set to ask (M34), or the switch refuses. `git-fence-turn` records
     the tools each bundled model is offered.
     **12-08, `git_broker.FINISHED` is `True`** (git-broker.md, "7 as built"). The rebuild no longer refuses every
     project, but no project is switched on.
     - **What is left is the owner's:** a throwaway project switched on end to end first (`enforce.git: platform`,
       `brunna git-broker checks`, `brunna git-broker rebuild <project>`), then a first real project.
     - **Nested repos and submodules stay refused** until the owner's question of 12-08 is answered.
     - **Codex sessions:** a switched-on project's stay unconfined while no turn records the proxy (decision 4).
     Found while building: any deny glob refuses a folder's rename below it, so Codex sessions in a sandboxed project
     can't rename folders, fence or not. Measured 12-04 on 0.172 (M21–M30,
     four real turns with his login): the `[!/…]` class spelling broke the top `.git`, so the classes stay `[!x]`;
     `apply_patch` is refused under the fence and runs in Codex's sandbox, reached through code mode's `exec` tool; a
     Claude worktree loads no workspace file; a startup folder holds the wrappers first in zsh; no turn field shows the
     proxy, so no Codex session is confined on 0.172; the TUI runs its turns in a daemon that updates itself (0.174
     here). The owner decided its six points
     12-04, each as recommended (nested repos accepted, broker reads later; fail closed on PATH, startup folder if it
     holds; his Codex login used; a turn not showing the proxy not confined; every Codex closed for a rebuild; sessions
     above a project outside the guarantee, with the scan and a managed requirements file if one exists); none open.
     **Switch state built (12-04, broker-wide):** the rebuild's record (`switch.json`, `bin/switch_state.py`) is the
     authority, as the owner chose (git-broker.md, "Switch state: the rebuild's record is the authority", "As built");
     `git_broker.switch_state()` is the one "is it rebuilt?" accessor, and `brunna git-broker off` the one way to switch
     a recorded project off. An index carrying a record's overlay is format 3 (one without stays 2): **before the first
     rebuild, restart every long-running service started from the platform's code** (the lease runner, the capability
     runner, the service proxy, the status page), and going back past it needs `git-broker off` for each recorded
     project first (none exists yet).
   - **D9, the git config fence** (`git-config-fence.md`, planned 11-14 on measurements): nothing in a sandboxed
     project's sandbox writes git configuration; the platform writes what is needed, and "the fence holds" becomes
     Codex's confined condition.
   - **Git through the platform** (`git-broker.md`, designed 11-14 on measurements, the owner's decision): in a
     sandboxed project the sandbox writes no git dir at all; the `git` on its PATH forwards to a platform broker that
     runs real git under the project's profile (writes to the git dir, no program but git's own) or, for the registry's
     remotes, as the owner. It replaces the fence's per-name list and its narrow runner; the scan stays as a second
     layer. r2 after a blind review (11-14): no process writes both the worktree and the git dir (a symlink race
     otherwise plants files in `.git`), and `safe.bareRepository=explicit` in the owner's git config is a checked
     precondition (set 11-14). r3 after a second blind review (11-14): an unsandboxed checkout (the owner's, or an
     agent tool's worktree mode) can be raced by any running project process into writing anywhere the owner can
     write. This is true today, with or without the broker. B-1's option 3 is built (11-14); option 2 was built and
     then removed by the owner (11-15): a folder holding a link could still be moved in, so it was friction, not a
     boundary. Approved by the owner 11-15 with r3's other five recommendations (push policy, signing, Codex app
     worktrees, submodules, the owner switches each project on). Step 1 built 11-15: the fence (`policy.git_fence`,
     Seatbelt for services, jobs and cap-run) behind `enforce.git: platform`, and doctor's `safe.bareRepository`
     precondition; no project switched on, and none should be before steps 2–5 (the broker, the hook forwarder, the
     runtimes' renderings, brunna's own git flows). Step 2's build list (11-15, "Step 2 build list", not built): four
     slices, each merged on its own (a: the channel, P1/P2, the allowlists, the config op; b: the composed operations;
     c: the rebuild; d: the network path under the push policy), and open points, some for the owner (owner network
     steps only in a broker-owned bare repo, P1 off the network, where the service lives, the race probes' cost). r1
     after a blind review (11-15): P2's working index moved out of the shared temp area into the project's own
     platform folder (it was swappable by another project), git state no plumbing writes is the broker's, bundles only
     in the private temp folder, the broker's git environment built from scratch, scratch repos only where the project
     alone writes; new owner points: a `HEAD` folder P2 can't remove, worktrees outside the records at the rebuild,
     what the `.github/**` check compares and what "own branches" means. The owner took every recommendation (11-15).
     Slice a built 11-15 ("Slice a as built"): the sockets and nonce, P1, the init profile and P2's profile, the
     allowlists, the config op, B2's check for commit and apply --cached, the wrapper and `brunna git`; the broker is
     started only by tests, no service is declared, no project is switched on, and every live rendering is unchanged.
     Slice b built 12-01 ("Slice b as built"): every composed operation (`bin/git_compose.py`: switch and checkout,
     reset, restore, merge, rebase, cherry-pick, revert, stash, apply, am, rm, mv, pull/fetch/clone from a path, init,
     worktrees) and the by-name ref and index writers, each split between P1 and P2 with the broker writing git's own
     stop state; the race passed for all 34 worktree-writing forms in the recorded run (git 2.54.0, at least 40
     rounds and 90 s each), and the `full` tier runs 2 rounds of each. A blind review's blocking finding (the owner's
     opens of a scratch repo's common dir by path) is fixed. Still no project switched on, no service declared, the
     renderers untouched. Slice c built 12-01 ("Slice c as built"): `brunna git-broker rebuild <project> [--check]
     [--accept <path>] [--accept-detached <path>]` and `restore <project> --at <time>` (`bin/git_rebuild.py`, read
     only; the write path `bin/git_rebuild_write.py`): a switched-on project's repos (workspace and runtime folder)
     rebuilt into fresh ones the broker records, objects through a pack read as the project, refs, config, indexes
     with their flags, stashes, recorded worktrees and the platform folder carried, swapped in with one
     `RENAME_SWAP`, the old one kept for `restore`. Its preconditions refuse every live project (none is switched on,
     and the broker isn't finished: `git_broker.FINISHED`), and `--check`, run against each under a profile that
     denies every write, wrote nothing. Slice d built 12-03 ("Slice d as built", without its push half: platform push
     does that): a session's or service's `fetch`, `pull`, `clone <URL>` and `ls-remote` go through the broker. The
     registry's remote is fetched by the owner's git in the platform-owned bare repo `brunna push` uses (its own
     namespace and lock, heads and tags only, fsck on); any other https URL whose host is in the project's network list
     by a new fetch profile (P1's rules with outbound IP and the name resolver) into a staging repo; the project gets what it lacks as a bundle P1 fetches, and
     the broker writes its refs and `FETCH_HEAD`. Every other transport, and `push`, is refused with the way. With it,
     step 2 is done. Still no project switched on, no service declared, and every live rendering unchanged. Step 3's
     slice 1 built 12-03 ("Step 3 build list"): a commit through the broker in a project's own repo runs the
     platform's checks (gate strict, commit_gate, the commit title, and B2 on the in-flight index) through a compiled
     hook forwarder that git runs under P1 and that hands the request back over a pipe. The test runner's export
     writes into its own object folder, which changes every project's gate today with the same tree ids. Against the
     project's own processes those checks stay advisory, as today (`--no-verify`). Slice 2 built 12-03: a
     project's own hooks folder (registry `git_hooks`), its `pre-commit`, `prepare-commit-msg`, `commit-msg` and
     `post-commit` run inside its sandbox before the platform's checks read the result, with the worktree's index and
     HEAD held for the commit. Slice 3 built 12-03: hook tools (lint-staged, the pre-commit framework) write the
     commit's in-flight index while its pre-commit runs, a window of named forms pinned to that index, and
     lint-staged's revert works; lint-staged's patch inside `.git` stays refused (the owner's decision 12-03), so a
     partially staged file fails its run with nothing changed. Slice 4 built 12-03: running named drivers waits for a project
     that needs one (git-lfs writes the git dir and needs the network; none is used here), and meanwhile a project whose
     attributes select a driver git defines is refused at switch-on and named in doctor (`enforce.git_drivers` is
     accepted). `PRE_COMMIT_HOME` and the framework's remote hook repos built 12-04 (git-broker.md, "Step 3, the
     pre-commit framework's own repos"): `<workspace>/.brunna/pre-commit/` in a switched-on project's policy env, its
     clone served through the broker (M8's calls, the owner's scratch-https for `remote add` in scratch repos only,
     `submodule update` a no-op where there is no submodule), and `scratch-remove` for what the framework's own removal
     can't take away. Left: nothing calls that op for the framework yet, and the real `pre-commit` hasn't run under it. The owner decided A–E as recommended on 12-03. D is the default branch enforced in step 5. E, the test pass store, which a sandboxed project could write, is
     built 12-03 as a change of its own ("Open point E"): a run started outside the project's sandbox keeps
     `<state>/test-results/<project>.jsonl` and believes only what the run inside reports on a pipe; a session's own run
     inside the sandbox keeps the repo's store (the owner's decision, 12-03: "keep", since that path can move main itself until D). **Step 4's Claude rendering built 12-04:** a switched-on project's
     sessions get the git fence (`.git`, `HEAD` and their folds denied to the file tools, the `git-fence` canary gating
     `holds="git-platform"`), its platform folder at `<top>/.brunna/`, and run uv through the platform's runner (the
     `uv` capability, network only through the proxy's allowlist of the session's domains; the sessions never write
     the uv root). Its sessions now have the git wrapper first on PATH, `GIT_SOCKET` naming the broker's session socket and
     that socket in `allowUnixSockets` (12-04; before, their `git` was the real one, every write refused). The exact git
     variables Claude Code's sandbox sets in every command are dropped, not refused (`git_allow.sandbox_set`), so a
     commit through the wrapper lands (the `git-fence` canary's positive control). Lacks: a
     `brunna test` tier run inside such a session still calls the real uv and fails; no stdin
     through the runner; `with-lock.sh`'s link check comes before its `mkdir`; the canary's uv job state lives in the
     project's folder; on Linux the uv capability has no proxy rendering (its runner refuses a switched-on project's
     jobs there). **Switching off and on again (12-04, the owner chose "record"):** `git_broker.rebuilt()` read a record that switching off never cleared, so a project switched off and on again counted as rebuilt; now the rebuild's record (`switch.json`) is the authority: while it exists every fencing decision (the published index, the roster fallback, `isolation.sandboxed()`) treats the project as switched on whatever the registry says, with the record's folders published and any entry overlapping them refused, only `brunna git-broker off` removes it (`uninstall` refuses while a record stands), doctor says so when the registry and the record disagree, and switching on again is the full rebuild (git-broker.md, "Switch state: the rebuild's record is the authority"). Built 12-04 (its "As built"); no project has a record until `FINISHED` lets a rebuild run. **Found on main by those reviews, fixed (12-04) whatever the answer:** `registry.refresh()` is one at a time under a registry-wide lock in STATE (read, compute, write the caches, publish the index), every file written whole under a name of its own and a cache that didn't change left alone; a refresh that doesn't publish (a linked worktree, superseded code, the lock not free) returns the published index, never its own computation (`registry.py check` and config check alone show this code's validation, `computed=True`), and raises `NoIndex` when none is published; the roster fallback in `hubconf.projects()` carries enforce as the file says (`enforce.git` included, the registry checks the line reader agrees with YAML), keeps an unreadable file as a sandboxed entry and marks every one `_roster`, and no policy or sandbox is built from such an entry (`policy.RosterOnly`; sandboxed-run builds the index first and refuses a project it still hasn't; the rebuild and the git broker refuse); `hubconf.process_cwds()` is None when lsof fails or its listing hasn't the caller's own pid, and the rebuild, restore, a rename and the worktree cleanup refuse or keep on it; the rebuild's `hold()` renders each stopped service anew from the published index before starting it, a sandboxed project's service whose unit still isn't its skeleton stays stopped (said, alerted, the rebuild says what it rebuilt and fails), and the preconditions refuse a service that can't be rendered sandboxed. **Step 6 built (12-06, git-broker.md "Step 6 build
     list", r2 after its blind review):** every sandboxed project's service profile denies the broker's sockets (a
     switched-on one keeps its own); the broker is a service in the sandbox module that follows the published index
     (binds and unbinds per project, binds again a socket gone or replaced), serves alone (a lock), never exits on a
     start that can't serve, and follows the platform's code; switching on needs the broker answering on both sockets
     and a recorded pass of every check that holds switched-on projects, for each runtime its sessions may use (no
     result, an error or not-checkable refuses), which the owner's `brunna git-broker checks` runs and merges into the
     version's result; the rebuild moves the old outbox letters and who requests into `.brunna/`; the service tested
     as a process; 5e measured (a deploy pulls its registry URL with tracking, slice d's `PullClone`). The rest of the
     Codex half (git-broker.md, "Step 4, Codex: what is left, in slices": results keyed by the binary's digest over
     every install, `codex_processes()` and the rebuild's order, `profile-reread` and `git-fence-turn`, confinement with
     the B1 checks' holds, the rollout scan and alert) was built 12-07 and 12-08, and `git_broker.FINISHED` is `True`
     since 12-08 (above), so the rebuild no longer refuses every project. Before the first
     rebuild, restart the lease runner, the capability runner, the service proxy and the status page (format 3 of the
     index). Switching on is then the owner's (docs/commands.md): `enforce.git: platform` in the registry entry,
     `brunna git-broker checks`, then `brunna git-broker rebuild <project>` (refused while
     doctor's row shows anything but "not rebuilt", or while the project has worktrees the platform doesn't know);
     after that its Codex sessions count as confined (the owner, 12-01). Still open: B-1's option 4. **Built ahead of the slices (11-15, the
     owner's decision): `brunna push`**, slice d's push half run by the owner (`git_remote.py`): a sandboxed project's branch is bundled as the project and
     pushed from a platform-owned bare repo, fast-forward only, `.github/` changes only with `enforce.git_ci`, for
     every sandboxed project whether switched on or not ("Owner-run push, built first"). Sessions' own pushes are
     platform push (below), which replaced slice d's session push.
     **Platform push (`platform-push.md`, designed 11-15, r1 and r2 after two blind reviews; the core built and
     merged 11-16; the owner's principle that no person runs `git push`):** a sandboxed project's session runs `brunna push`, which writes
     a request into a folder only that project's session sandboxes can write (sessions only, as r3 decided); `hubbus
     dispatch` starts a detached worker that runs `git_remote.py`'s pipeline with automatic checks in place of the
     owner's look (fast-forward, objects and LFS, sizes, CI files, author and committer emails, a scan of every new blob
     and commit message for secrets, private names and the owner's paths on public remotes), checked in staging repos
     before the owned repo takes anything, and replies by result file and `info` letter; what only the owner can fix
     becomes an owner to-do. The owner form gains the same checks as flags. The owner's per-project
     `enforce.git_push.branches` (`none | others | all`) replaces "non-default branches only"; `others` bounds the
     default branch's CI and deploys, not publication. Onboarding asks whether to sandbox and what may be pushed; with
     nobody answering, a public remote gets `none` and a setup to-do. It supersedes slice d's session push mechanism
     and goes before slices b–d. The owner decided (11-15) that the five existing sandboxed projects with a remote get
     `all`. The owner chose (11-15) a per-repo write deploy key held by the platform (no fallback to the owner's
     credential), `none` plus a setup to-do for public remotes with nobody answering, and sessions only. **Built
     (11-16): the grant and onboarding's questions.** `bin/git_push_grant.py` (`brunna push setup <project>`: the key in
     `<secrets>/git-push/<project>/`, added with the owner's `gh`, GitHub's host keys pinned, never backed up;
     `ssh_env`/`push_url` for the push, the derived `git-push` row and daily probe in `brunna/secrets`); `connect`,
     `onboard`, `upgrade-idea` and `connect_project` ask or pass `--sandbox` and `--push`. **Built (11-16), the push
     core:** `enforce.git_push` and its validation, the session request folder rendered only into session settings,
     `brunna push` in its forms, take-in and the detached worker, every check, results, letters and to-dos,
     `merge-branch`'s request, doctor rows, docs (r2 in `platform-push.md`, "As built"). **Changed (11-16, the
     owner's decision): the owner is asked before their GitHub login is used.** Setup and every onboarding path print
     what the deploy key does (the gh account, the repo, write access to it only, where the key stays, how to undo)
     and add it only after an interactive yes or branches given explicitly (`--branches`/`--push others|all`);
     `--yes` alone or nobody answering gives `none` plus the setup to-do for every visibility, replacing the 11-15
     "private: `all`" (`platform-push.md`, "11-16: the owner is asked …"). **Built (11-16): releases and the plain
     owner form** (`platform-push.md`, "11-16: releases and the plain owner form"): `brunna push <project>` is the
     owner form from any folder that isn't a sandboxed project's (no `--owner` needed), and `brunna release <project>
     <tag>` publishes a GitHub release with the owner's gh at a commit already on the remote, after showing the plan
     (an archive's DOI warning when the commit has `.zenodo.json`/`CITATION.cff`) and a typed yes; never `--yes`, never
     in a sandbox or an agent's session; read-only gh calls run before the question (the 11-16 rule covers changes
     made with the owner's login); the rules tell sandboxed sessions to ask brunna for a release; listed in `help all`
     only. Left: the status-page rows, and switching
     the five projects to `all` once their keys are set up. Follow-up (11-16, from the release review, not
     investigated): is a gh token kept in the Keychain reachable from a sandboxed session (`api.github.com` is in
     `policy.DOMAINS`)? If it is, the sandbox isn't the boundary for the owner's GitHub login that releases rely on.
   - **Step 4 layer 2:** `brunna session <project> --agent` under the platform's OS sandbox (with `--no-daemon` for
     Codex, D9's option i). It waits on M10 and Step 1's platform `CODEX_HOME`.

   Measurements still open: `--output-schema` with the platform's own schemas (Step 1's login list; the V-M1 model pin
   is answered: `[agents] enabled = false`),
   M10 and M11, the network proxy, the daemon's socket from a tool shell with the network on, worktree trust,
   `turn_context` timing at UserPromptSubmit, and a sandboxed project's `brunna send` end to end. The Step 2 follow-ups (`TELLS_ON` widening, `current_session` inside Codex's sandbox) are in
   `runtime-codex.md`.
3. **The long-running session port.** This is `runtime-abstraction.md` step 4, `runtime-acp.md` step 4 and
   `tool-agnostic.md`'s postponed "leasing over ACP". The lease runner still builds Claude's flags itself and reads
   Claude's folders. The sandbox and credential questions in `runtime-acp.md` §4 come first.
4. **Leftovers of the runtime abstraction:**
   - the job `claude-login` renamed (`update-claude` became `brunna/update-runtimes` with `runtime-versions.md` step 2,
     11-14);
   - judgment points declared neutrally, including `platform_tools: [show_file]` (`lease-show-file.md` "later");
   - `lease-resume` moved onto the login port;
   - the runtime-boundary ratchet brought to zero.
5. **ACP follow-ups (round 13):**
   - the propose eval scores `deferred`;
   - doctor warns when the flag for "no configured MCP servers" is missing;
   - a login check for runtimes pinned to points.

### 2. Integrity and confinement

1. **The bus as a platform service with a socket** (`tool-agnostic.md` step 7). Sandboxed projects already write only
   their outbox (`bus-sender.md`), but unsandboxed ones still write the bus file directly, so their letters' senders and
   events are claims (`event-jobs.md` "authenticated bus writes").
2. **capabilities A2** (`capabilities.md` 11-08): a sandboxed session can still read other projects' transcripts and
   memory in the coding agent's folder until A2 lands. It needs a measurement and a port of the agent's folder naming
   first.
3. **Session-level gaps:**
   - **A project's own settings files** (`capabilities.md` 11-25): built 11-25. What a project's committed settings can't turn
     on, what the owner is told of them, repos inside its folder, the environment of the platform's hooks. Hostile committed
     files are not contained, and the docs say so. Open: the 15 minutes until a render finds a new repo, Linux with the real tool.
   - The Keychain is blocked for services and capability runs, not for sessions. Loosening work mode's per-command
     prompts waits on that.
   - The git-filter protection in `mailbox-session-first.md` step 3 rests on one tool's environment variable.
   - **No mounts** (`capabilities.md` 11-15): built and required for services, jobs and cap-run on both OSes (a
     disk image mounted over a folder had put files past `own-writes-only`). Sessions: Claude Code's sandbox reads as
     refusing every route (deny by default, none of the mount services allowed), but that is unmeasured, and no
     `conformance_claude` canary exists yet. Codex's sandbox is not checked. Also open: whether launchd can be asked
     to run a job outside the sandbox through its API rather than the blocked binary.
   - **The capability runner on Linux** (`capabilities.md` 12-04, the owner's decision): built on a branch. Jobs run
     through `isolation` (a Landlock plan applied by `bin/landlock-exec`); capabilities carry a neutral definition
     (`capabilities/<name>.yaml`: adapters, network, write, read); gpu, pdf and a git-fenced project's jobs are refused
     on Linux with the reason. Lacks: a real Linux host (only the container is measured), and the `uv` capability itself
     (its own branch).
   - **The protected files on Linux** (`capabilities.md` 12-04, "the protected files on Linux", the owner's decision):
     built on a branch. A sandboxed project's services, jobs and capability runs enter a user and mount namespace of
     their own (`bin/landlock_mounts.py`) where each runtime's own folder (made when missing) and every protected name
     present at the workspace and its checkouts are bound read-only before Landlock; guarantee
     `runtime-folders-locked`, needed by every project's policy, so where a namespace can't be made they are refused.
     Detection is a real try; on Ubuntu's AppArmor restriction, `brunna init` and doctor print the one sudo command that
     installs the platform's profile. Measured in `bin/linux-test` (now run with a namespace allowed, `LINUX_TEST_USERNS`).
     After the blind review: checkouts pinned whenever anything in them is bound; services and scheduled jobs get the
     checkouts' folder read-only; protected folders made empty first; no user namespace from inside (seccomp); a
     service whose protected files were replaced from outside (or that started before an upgrade) is restarted by
     `render-services`. Lacks: the profile on a real Ubuntu host (CI's `test-linux-egress` installs it; not yet seen
     to pass); a protected file made later where nothing was, deeper than the workspace and its checkouts, or replaced
     from outside is writable until the next `render-services` pass (a service) or the end of the run (a job), and is
     otherwise only caught by `render-project-settings` (`runtime-files-locked` stays macOS's).
   - **Service units** (`capabilities.md` 11-25): a sandboxed project's unit carries nothing of its entry but its command's
     words, the entry's environment and log apply inside, and only units the platform wrote are changed. Built on both
     OSes; lacks: `brunna uninstall` naming what it leaves (`render-services.left_behind()`), the scheduler's own per-job
     guard, and the declared paths `contracts-check` and `check-secrets` read as the user.
   - **Open (11-14, `git-broker.md` r3 B-1, "as built" and "after its cold review"):** any process of a sandboxed
     project can race an unsandboxed checkout (the owner's, or an agent tool's worktree mode) into writing its files
     anywhere the owner can write. Built: Claude Code's worktrees there are made by the platform as the project (its
     `WorktreeCreate` hook; holds). The link rule for services and jobs was built, found to be friction only (a folder
     holding a link moved in), and removed by the owner on 11-15. Still open: services and jobs, sessions' own commands,
     the owner's own checkouts (doctor warns), Codex app worktrees (owner question 4), option 4. Needs a real Claude run
     to confirm the hook fires in worktree mode.
4. **Not enforced on either OS:**
   - the outbound domain allowlist (`policy.network`);
   - on Linux, inbound connections limited to localhost, and signals on kernels older than 6.12.
5. **The evaluators** (`evaluators.md`):
   - Step 0 is partly built: MCP sealing and `--restricted` exist. Not built: the per-call init verdict, the seal check
     and going live.
   - Phase 1 (schema fields, `policy.for_point`, the shim, coverage, the evals module) and phase 2 are not built.
   - Recording, replay and scoring exist only through i18n's E2.
   - Privacy routing waits on this.
6. **Credentials for unattended jobs** (`platform-credentials.md`, design 11-15, not built): the platform holds its own
   grants, such as an OAuth MCP server's, in the secrets directory and hands one to a job's run only through a stdio
   bridge it attaches (r2 after a blind review; a loopback proxy is the fallback). No job reads the Keychain (DV5
   stays). v1 is for unsandboxed projects. r3: a new user needs no setup. brunna's shared CIMD client is the default,
   the grant command picks the route itself, and an owner to-do carries the exact command. r4 comes after the third
   blind review. The shared client lives under the owner's organization `brunna-dev` (11-15). Steps 1–3 and C10 are
   built and merged (11-15). Step 4 on brunna's side (`oauth/client.json`, the Pages template, the tripwire) and the
   user guide `docs/credentials.md` are built too. Left, all the owner's:
   - a brunna release with the shared client's document and without `oauth/published` (step 4's step 0);
   - step 4's setup in `brunna-dev` (numbered in the design), then the release that ships `oauth/published`;
   - the daily job's move, at the first grant (route c until the shared client is published).
7. **A project's skills** (`skills-sync.md`, the owner's decision 11-15, built 11-15): a sandboxed project develops them
   in `skills/`, and `brunna skills sync` installs them into the agents' skill folders only after the owner's typed
   yes (the platform reminds with an owner to-do per change set). Left: the migration of the project that tracks 44
   skills in `.agents/skills` (the owner merges its commit by hand: merge-branch refuses deletions in a control folder),
   and worktrees made after a sync get the skills only at the next one.

### 3. Projects and repos (`projects-and-repos.md`)

Steps 1–8 are not built; only step 0 (brunna works in worktrees) and git run as the project are.

1. Characterization tests of today's behavior.
2. The resolver and the registry fields (`scopes`, `depends_on`, `repos/`, `memory_root`).
3. The callers moved onto the resolver.
4. Test selection on the resolver.
5. Memory in `memory_root`.
6. Rules files in nested folders.
7. Onboarding subfolder and folder-only projects.
8. An end-to-end throwaway monorepo.

Waiting on these:
- `test-waiting.md` steps 3, 5 and 6;
- `newcomer-path.md`'s two remaining layouts (a monorepo as several projects, several repos as one);
- idea sandboxes as folder-only projects (owner).

### 4. Tests (`test-waiting.md`)

Built: steps 0–2 and step 4, the waiting report. 12-29, asked for by the owner: `quiet-times.md`, a project registers hours it has the
machine to itself and the platform's own heavy work waits; tests a session starts by itself aren't held. Left:
- from 2.3: `session.report` v2, lease-handover v2 (another project's request waits on it), and running a failing nightly
  test once more;
- the Spotlight check;
- step 5's `@en` tier and the rest of B6;
- B8 and A2, settled on the numbers by `merge-throughput.md` (12-01, design r5 after four blind reviews, not built):
  A2's selection saves little here (the whole suite for 58–73% of commits) and isn't built; B8 becomes a gate that
  works beside the session (rebase and test off to the side, fast-forward the tested commit, run in the background),
  after step 1 (flaky retries, whole-repo rules at commit). Step 1 built 12-01 (the owner chose step 1 first); step 2
  waits for the owner's go. Step 1 is judged by the waiting report's next week (flaky merges, rule failures at merge).
  12-03: another project's merges queued all day (its suite grew to 8–25 minutes; section 1 of the design): the
  project was asked to fix its suite, and recording the lock's wait (step 2, 4.1) is the piece to build first.
- Landing through pull requests, for owners who want it (`merge-via-pr.md`, 12-03, design r3 after two blind reviews, not
  built; asked by the owner). Measured first: verifying ahead in the background adds nothing to the direct path
  (the median lead time from a branch's last commit to its merge is about 20 s, and the machine is saturated), so the
  direct path stays with step 2 above (a rules line for a background dry run was withdrawn the same day: a dry run
  holds the merge lock). The PR path is
  r3's first version: an unsandboxed project's branch pushed as it is, the forge's CI as the test of record, auto-merge,
  and a watcher that tells the session. Sandboxed projects, the hub's own repo and hub-posted statuses are listed as
  what each would need. The owner decided (12-03) not to build it now: built when another owner asks, `merge.via` settled then.

### 5. Smaller items

- **Work items** (`work-items.md`, 12-04, asked by the owner: sessions in one project don't know how to split a plan,
  and work added in a session goes unrecorded). Design r4 after four blind reviews and a narrow check, not built: a list per project on
  the bus that sessions cut from an approved plan and take (a take holds while its session is live), shown when
  another session works in the same project; merges are read, the merge gate isn't made heavier; one list with
  STATE.md's agent lines. The owner decided: light, not a ticket system; no review of the cut. **Paused by the owner
  (12-06)**: nothing is built and step 0 isn't started; when it is taken up again, section 6.2 (whether a model may read
  the owner's messages to find added work left unfinished) is asked first, and the design builds the weaker capture
  until then.

- **A project's data outside its folder** (`project-data.md`, 11-26, asked by the owner through breezyvoice): built
  after one blind review of the design: registry `data:`, the backup taking it, `brunna/data` daily, the rules text.
  Left: knowing which project uses which shared download (a Hugging Face or Ollama model), so unused ones are offered
  for deletion without the owner asking around.

- **Event jobs:** a receiver for outside sources (CI, webhooks) with its auth; waking the scheduler when an event is
  published.
- **Idea sandboxes:** an archive endpoint for dropped ideas. Growing up (11-15, `idea-sandboxes.md` "Growing up") is
  built: the nightly signal list, the sessions' rules text and the letter after an upgrade; pushing from an upgraded
  sandboxed project is designed in `platform-push.md` (11-15), ahead of the rest of the git broker.
- **Mail handler:** one that may change code (`mailbox-routing.md` step 4).
- **`pdf`** (`capabilities.md` "pdf", built 11-23 after a blind review of its design): a sandboxed project prints a
  page in its folder with `brunna pdf`; the platform's chrome-headless-shell under a profile of its own (no network,
  reads only the folder and the renderer, no other program). Left: Mach and IOKit denied by default with a measured
  allowlist, and whether names resolve through another system service.
- **Who to ask** (`who-to-ask.md`, design 11-17, r2 11-30 after a blind review; the owner's three questions decided
  11-30, as recommended; being built). A session with a
  question that spans projects knows how to send but not whom to send to. Recommended:
  - per-project cards, each written by its own project's agent on a platform request and held by the platform;
  - a `who-to-ask` judgment point that returns labels only;
  - `brunna who "<question>"` printing at most three matches and, as a last resort, the owner.

  Out of scope, recorded there: where a sensitive answer persists, and the context a question carries to the
  answering project.
- **Questions the owner can answer** (`owner-questions.md`, design 11-26 after three blind review rounds, built 11-26).
  The owner knew questions were waiting and couldn't tell how to answer them. A question is checked before it is sent
  (judgment point `question-check`, from the session that asks, refused once with what is missing or sent `--as-is`);
  merge-branch takes no question; what is only to look at goes on one review list per project (`--type review`);
  `--replaces` closes the questions a new one asks again; a discuss lease can take a question and close it with the
  owner's confirmed answer; `brunna question <id>` shows one whole. Left: the assistant's side (showing the context,
  opening a lease with `question`), asked by letter; the questions open on 11-26 are as they were.
- **Agent surface** (`agent-surface.md`, design 11-18, r1 after a blind review with nothing blocking; the owner took
  all four recommendations on 11-18; **slice 1 built 11-18**: `brunna surface` and its contract, glance's
  `prompt`/`command`, the display-only mod in `integrations/claude-code/`). The owner asked whether brunna's Claude Code
  hooks could become a Claude Code mod. The inventory (45 points: 15 G, 25 C, 5 U) found nothing to move yet. The
  answer is a neutral display-and-commands layer, glance.v1 with two optional fields plus a session-scoped
  `brunna surface --json` keyed by the session's record, whose first adapter is that mod, installed from the hub's own
  checkout as a folder marketplace. Codex shows nothing until its UI is measured, and every agent keeps working without
  an adapter. Slice 1 removes no hook. The waiter, and the worktree hooks of projects that aren't sandboxed, are later
  candidates.
  - Left from slice 1: the doctor row, the `brunna init` line, and what only a live session can check (listed at the
    end of `agent-surface.md`).
  - Fixed from the design's blind review (11-18): skills sync refuses a plugin's `.claude-plugin`/`hooks.json` in a
    skill; the foreign-control check reports them and the plugin keys of a committed settings file; a sandboxed
    project's worktree has its settings from the make; the conformance check `platform-run-plugins` holds that no
    plugin loads in a `--restricted` platform run. The runs without it (leases, `librarian-index`, `agent-job`,
    `login-check`) don't start while a skills folder they would read holds a plugin, or can't be looked through (the
    owner's decision, 11-18; a lease says `folder_refused`). The user's own plugins stay theirs.
  - Follow-up from slice 1's blind review (11-19), not fixed: a project's settings `env` reaches what the session
    starts (measured for a mod's children on 2.1.327: `PYTHONPATH`, `PYTHONHOME`, `AGENT_HUB_*`/`BRUNNA_*`). The
    platform's own hooks (`hub-event`, `worktree-memory.sh`) inherit the same environment, and S7 only reports the
    `env` key. The mod now blanks them. The hooks need the same, or the platform's Python started isolated, and a
    sandboxed project's `env` checked against a list.
- **Budgets:** per-project model budgets (today there is one platform-wide daily budget).
- **Config pipeline:** an applier for `sync-local-setup` (`new-user.md` 1.5).
- **Rename:** `brunna migrate-names` (`rename-migrate.md`, built 12-08 with the MCP re-registration and the Linux
  AppArmor check, its "As built"; left: the owner runs it on the hub machine from a plain terminal with every session
  closed), then a design of its own for dropping the old
  names from the code (its constraints are in `rename-migrate.md` "Later"); and `brunna.v1.schema.json`.
- **Principal Handoff:** sending 0.6 waits on the principal side reading it, then on one settings change.
- **LLM providers:** a full nightly run on a local model in an isolated home (`llm-providers.md` step 7).
- **Newcomer path:** the dry run of story 2 in both desktop apps.
- **Claude Code and herdr, complete; everything else an adapter** (owner's decision 12-03, `session-hosts.md`): Claude Code is
  the complete runtime (doctor: every feature available; open: 4 wakes in 7 days that no session took) and herdr is to be the
  complete session host, through a new extension point beside `runtime_ports` (`session_host_ports.py`, one adapter per
  host, a boundary test that keeps a host's name out of the core). Measured herdr 0.9.5 has an agent API (list, prompt that
  refuses a blocked agent, events, display metadata, remote machines), so phase 2 below is built on that, not on `hc`.
  Steps 0-6 in the design; step 0 is measured (12-03): herdr gives a terminal link and the OS can verify it, but no
  reliable way to know the composer is empty, so wake through herdr (step 5) is dropped; panes, the join and
  annotate/notify (steps 1-4, 6) stand. Step 1 is built (12-03): the port, a fake, `session_hosts` in the settings,
  doctor's rows and `conformance.py host`. Step 2 is built (12-03): the herdr adapter reads panes (one snapshot per
  running session), its checks run when a new version is seen, and the status page, glance and `brunna surface` show
  pane counts per project; it is on only once the owner names herdr in `session_hosts`. Step 3 is built (12-03): agent
  panes matched to the sessions the platform recorded, verified from the operating system's process table, shown as counts. Step 4 is built
  (12-03): each project's open-letter count on its place in herdr's sidebar and herdr's own notice for what newly needs
  the owner, shown once the owner's herdr settings ask for them (doctor says how). Step 6's report is built (12-03): a
  session's pane shows when the platform answers its mail in the background. Left open for the owner: herdr's worktree
  events (a sooner notice than the status page's tick, at the cost of a client of herdr's socket as a service). The Claude Code wake misses (4 in 7 days) are closed: the notice path woke sessions busy in one long tool call for `info`/`done` letters, and now waits until they are idle (12-03). Paseo, Orca and T3 Code wait until the port has run
  with one host.
- **herdr:** phase 2 (herdr as a session host): now `session-hosts.md` (12-03; was "only on demand"). Its own worktrees (`herdr worktree create`, root
  `~/.herdr/worktrees`) are outside a project's folder too, so a sandboxed project's session there has no sandbox
  (measured 12-03, `workspace-apps.md`); no veto route known.
- **Paseo, Orca, T3 Code** (`workspace-apps.md`, 12-02): researched and measured (worktrees, the start hook, letters,
  `merge-branch`, delete; a sandboxed project in Paseo and Orca); no panel or plugin built. Left: the project rule for
  `.worktreeinclude`; **a sandboxed project's session in these apps' worktrees runs with no sandbox** (the start hook
  exits silently outside the project's folder; built 12-03 as saying so, not a ban: the start hook prints a notice and
  the status page and glance list such worktrees; an Orca plugin that vetoes the create was measured to work and could
  be an opt-in, a Paseo one is untried); a Paseo panel first; Orca's worker plugin runs `brunna glance`, polls and shows a status item (a
  notification needs a capability not granted); T3 Code layer 1 only; a whole turn, the prompt and stop hooks and
  Linux not run.
- **Two designs never moved here:** the schedule-hardening phase 1 and phase 2 designs (10-21/22: the central registry,
  versioned contracts, enforcement) are still only in untracked files in the hub's state folder. `new-user.md` says they
  were to move to `docs/design/` (after a check for private material).
- **Versioning:** CONTRIBUTING.md says `!` raises the major version; releases before 1.0 have raised only the minor.
  One of the two should change.
- **One copy of each coding agent (backlog, owner 11-15):** today the platform keeps its checked copy in the store and
  raises the user's own install to the same version, two copies of one version. An opt-in, off by default:
  the user's `claude`/`codex` command becomes a link to the store's current copy. It has to detect how the tool was
  installed (npm, Homebrew, the native installer at `~/.local/bin`, desktop apps only) and refuse where it would clash;
  the desktop apps' own copies stay theirs. A user-level change, so only the user turns it on.
- **A project model call's own time limit:** `models:` takes only `tier`, and a project's call stops at the platform's
  600 s; long prompts on the strong tier hit it (reported 11-15). A `timeout_s` per call point, under a platform cap.
  Also step 2 of the parked `generation-controls.md` (`models.<point>.timeout`, up to `cap_runner.max_timeout_s`).
- **Generation controls for a project's model calls** (`generation-controls.md`): parked 11-15; review folded (three
  blocking findings, each with how it is taken, in its last section). For now the owner chose that the project that
  asked calls the providers directly with its own pay-per-use keys. Standing alone, parked or not: the advisor off in
  every platform run of Claude Code (a probe with a positive control), the Claude runtime's `complete()` saying it
  doesn't hold `max_tokens` (the forced `tool_choice` current models refuse was fixed 11-29, `provider-batch.md` step
  0). Resuming it
  needs the per-project budgets above first.

- **A stranger's fresh install** (11-25, a container walkthrough from the README, no agent and no model): built: the
  nightly tidy-up with nothing to run on is "off" everywhere (`bin/job_off.py`), onboarding without `github.owner` stays
  local, connecting again is a no-op and needs a terminal or `--yes`, a wrong answer is asked again, doctor's `!` asks
  for something (a runtime's gaps and the checkout race are `·`, once). `brunna --help` gained `llm setup` and `connect`.
- **Installing and removing lose nothing of the user's** (11-25, an audit's findings): built: init takes only a folder of
  its own and uses an earlier install's instance as it is (`bin/instance_dir.py`); uninstall takes only what brunna made,
  asks the purge on its own and says what it couldn't remove; onboarding's own first commit is empty, so nothing of the user's is
  committed or published by it (`bin/repo_guard.py` says which folders it doesn't take); a stopped connect goes on, a copied project keeps off the original's notes;
  a rename keeps every worktree. Left: the session-start writer of the rules file (`names.put_block`).

- **Alerts** (`alert-routing.md`, 11-18): both steps built: one alert per failing job, recoveries not pushed, a log of
  notices; and each alert routed to whoever can fix it (a project's job → the project, the platform's → brunna, a day
  unsettled → the owner). Left: count the log after a week against the 72-in-ten-days baseline.

### 6. Waiting on the owner

- Codex D3: which runtime is the default.
- Codex Step 1 (`runtime-codex.md`, the plan and its r2), provisional as recommended until the owner says otherwise:
  - D12: the owner's npm `codex` raised to the promoted version, while Codex runs platform work;
  - D14: a login refresh due during an ordinary run is allowed under a grace kill, unless the login measurement says
    otherwise.

  The owner decided D11 (the owner's Codex login used for the measurements left) and D13 (fork and resume under Claude Code's
  conditions, a sessions-only safety fail not holding back the platform's copy) on 12-01 (`runtime-codex.md`'s head).
- Codex Step 4 (`runtime-codex.md`, the plan and its r2). D5–D8 were decided by the owner 11-14:
  - D5: trust entries through `brunna user-settings --trust`, and Codex's own prompt checked;
  - D6: an overridden session isn't served;
  - D7: `never`;
  - D8: network on (the project's domains where the proxy can name them, else full and said).

  D9 was redefined by the owner 11-14 (nothing in a sandboxed project's sandbox writes git config) and its path is the
  git broker's fence: no Codex session in a sandboxed project is confined until that fence is in effect (the owner,
  12-01), so what is left is the owner switching a first project on (section 1). D10 the owner decided 12-01: steps 3–5
  were built that day as hardening.
- Merge throughput (`merge-throughput.md`, test-waiting B8): the go for step 2, which starts by recording the merge
  lock's wait. A2 isn't built (settled on the numbers 12-01).
- The git broker's first switch-on (section 1): a throwaway project end to end, then a first real one; and the
  question of 12-08 about folders that already hold nested repos or submodules, which stay refused until it is
  answered.
- Positioning: no wording decision is recorded since the README was rewritten.
- Principal Handoff: whether to send the drafted ACP RFD.
- nono: whether to report its missing port restriction upstream.
- Credentials in a password manager: only if the owner wants one.
- Whether to rewrite the owner's name out of code comments. The name baseline isn't zero, and `specs-and-open-source.md`
  lists zero as an open-source prerequisite.
- llm-providers: the switch recommendations from shadow mode, and decision 3 (where memory notes come from for other
  agents).
- Platform push: the owner answered the three open questions on 11-15 (`platform-push.md`, "The owner's answers").
  Whether the owner form should refuse without an emails list too (today it only flags emails the remote hasn't seen,
  as before the field existed).

### 7. Not verified on a real run

- `owner-questions.md`: a sandboxed project's question checked through the capability runner, and a lease opened with a
  question, on a real session. The check itself was scored on real questions (the design's numbers).

- Project agent calls from a sandboxed project, at the daily cap, and on timeout. The unsandboxed path ran 11-13.
- herdr in the Linux container: the rules block and letter delivery. Only the macOS hook was checked.
- The live test of `show_file` with an idea sandbox.
- capabilities' 11-08 A1 check in a session the owner opens.
- `mailbox-session-first.md` step 4's systemd `KillMode` change, which was read, not run.
- Whether a mailbox fork shows in the desktop app's session list.
- `mailbox-session-first.md` "11-15: a busy session": a letter routed `by: idle`, and a busy holder ended after 10 minutes,
  on real sessions.
- `brunna skills sync` on a real project, and whether Claude Code or Codex in a worktree session finds the main
  checkout's installed skills (`skills-sync.md`).

### 8. Services: brunna as the centre of an ecosystem (`service-ecosystem.md`)

A project's own service run from a prepared copy, a new version served only once its setup passed
(`own-service-copies.md`; the owner, 12-26): built 12-26, off until a project sets `copies: true`; the project that asked has
turned it on. Left: an open session moving to a new version by itself, seen at a real package upgrade; the other own
service when its project wants it.

Memory per open session (the owner, 12-28): a service's server nobody called for 30 minutes is let go until its next
call, when its version declares drain (step 14, built 12-28). Tools set for every session cost each one a server of their
own: they belong in the projects that use them.

Decided with the owner 11-28: projects can be services other projects call (a CLI and an MCP server plus a committed
`brunna-service.yaml`); others can install them (`brunna service add`) and make their own; calls go through the
platform's MCP server as the service, never as letters between agents; Principal Handoff is how a service asks the
owner, and the principal side is a role any assistant can fill. Design r4, five blind reviews. Built: step 1 (the manifest contract and its check, the authors' guide draft) and step 2a (`brunna service
add/remove/list/secret/run`, a stranger's code under an allow-list read model on both adapters) and step 2b (updates by release tag,
backup and the secrets check), and step 3a (unsandboxed projects call services' tools through `brunna mcp`; used for real on 11-29 from a
session of the owner's). Step 3b (sandboxed projects, by name in a service's callers) built and used
from a sandboxed project's session the same day. Step 4 built 11-29, experimental (against the Program binding's text at
agent-ops-specs `8c2a9d4`, which stays on hold until a real service asks the owner on its own). Steps 5 (a session runs a service's CLI), 6 (init, check, the catalog) and 7 (a service's outbound only through
the platform's proxy, on macOS; Linux not confined) built 11-29. The review service, v1.1.0, listed 11-29. Step 8 (the catalog once others list services: withdrawals fetched daily, three days before a release, follow by notice, a weekly check in brunna's repository) built 11-29. Step 9 (Linux egress the same as macOS, without a user namespace: a seccomp supervisor for `connect`; the owner
wants no Linux special case, 11-29; designed, r4 after three rounds of blind review; measured on Ubuntu 24.04's 6.8 and
GitHub's runners) built 11-29: no Linux special case is left. Step 10 (a service's earlier data brought in, `import`) and
step 11 (a new version taken up by the sessions already open: drain) built 11-30; step 12 (a consumes or callers change
taken up by the sessions already open, with `tools/list_changed`) built 12-01. Step 13 (long calls as MCP tasks: `brunna mcp` ends the Tasks extension at both sides, with its own task tools for clients without it, so a client gaining support connects unchanged; the owner's direction 12-01) designed 12-01: r5 after five blind reviews, the last with nothing blocking (the owner: a service's tasks end with their session, as today) (r1 took 2026-07-28 for a revision negotiated at `initialize`; it is a stateless era, so 13a first moves `brunna mcp` and its relay to both eras, 13b adds tasks); measured 12-01 (M0–M3, "Measured 12-01" in the step: the-crucible's task server works as reported; Codex 0.172's call timeout is 300 s, so the owner's rule gives `TASK_AFTER_S` 290 s, not about 50; three contradictions reported to the owner, not decided: `PROBE_S` 3 s under the-crucible's 3.5–7.5 s start on a loaded hub, `STOP_GRACE_S` 5 s against clients that kill a stdio server 0.5–0.9 s after their first signal, and Claude Code's first signal being SIGINT; and 12-02 (M1b, Claude Code 2.1.334 past its first model turn: an interactive session backgrounds a task at once and polls it every `pollIntervalMs`, re-lists tools 2 ms after a `list_changed`; `claude -p` never declares tasks on a call, so it is served inline; a killed stdio server isn't restarted, and reconnected by hand Claude Code polls its old task ids forever on `-32602`, a fourth contradiction reported to the owner, since the design answers `-32602` for ids from another `brunna mcp`; the connect flow's question not measured); the owner's answers 12-03 (all five as recommended: a task id this project's `brunna mcp` made but no longer holds, and an evicted result, answer `failed`, not `-32602`; `PROBE_S` goes, the probe waits up to `START_S`; `stop()` writes its records first and sends cancels without waiting, `STOP_GRACE_S` 0.3 s; `TASK_AFTER_S` 290 s; SIGINT handled); 13a built 12-03 (`brunna mcp` serves each request in its own era: legacy as before, pinned by a golden, and 2026-07-28 with `server/discover`, `-32022`, `resultType`, `tools/list_changed` on a listen stream and the connect question by MRTR; the relay probes each child with `server/discover` up to `START_S`, keeps the era per service and version, restarts a silent or exiting child as legacy, retries a state-only `input_required`; Claude Code 2.1.334 takes the modern path against it, up to its first model turn; the owner's two decisions the same day, as recommended: a silent child's restart keeps its
own `START_S`, and silence stays uncached, `brunna service check` naming a server silent to the probe instead, built;
"Built 12-03 (13a)" in the step); 13b built 12-03 (`brunna mcp` hosts MCP tasks over a table of its own,
`bin/service_tasks.py`: a declaring 2026-07-28 request gets a service's task, or a call still running at 290 s, as
brunna's task and polls it, any other client is answered inline up to 290 s and then polls with `task_status`,
`task_result` and `task_cancel`; one poller per service ends every task with a call record; an id this project's
earlier `brunna mcp` made answers `failed`; SIGTERM, SIGHUP and SIGINT end the process within 0.5 s, records first;
six defaults the owner accepted the same day, "Built 12-03 (13b)" in the step, the next release's notes to say the 290 s change; measured on a real client 12-22: Claude Code 2.1.353 backgrounds a direct call and hands the result to the model when it ends, so the MCP instructions and the rules now say to call a service's tool directly rather than poll its own job tools, "Measured on a real client (12-22)" in the step). Decided
the same day: installed services follow release tags automatically; the public review service is the only public one
first. Left: step 13b on a client without the tasks extension past 290 s (Codex); the Principal Handoff transport binding, waiting on agent-ops-specs' answer about
brunna's reading (m11282143-5394).

### 9. Taking in what the vendors do well (11-29)

Decided with the owner 11-29, after comparing brunna with the coding-agent vendors: brunna's ground is what they won't
build (the same rules, memory, keys and decisions across every vendor's agent and every project, on the owner's
machine), and where a vendor has a strength brunna can use, it takes it in. Under the tool-neutrality rule each one
lives in an adapter and only reinforces: without the vendor's feature everything still works. In order:

1. **Provider batch and prompt caching for the platform's own model calls.** Nightly judgment points aren't urgent, so
   a provider's batch interface could serve them at a lower price, and their long fixed prompts could be cached; no
   provider adapter uses either today. Measured 11-29 before planning (`.state/llm-usage.jsonl`, 14 days): on this
   machine every platform call runs through Claude Code on the subscription (about $21 of the tool's own estimates,
   nothing metered), and the nightly volume is agent-shaped points (`consolidate`, the librarian), which batch can't
   serve. So it pays only on an install whose completion points are metered on an API provider, and here only once
   the librarian's completion points are in charge. The usage log also records no cache tokens, so whether the
   runtime already caches can't be told yet. The owner kept it first (11-29); designed in `provider-batch.md` (r3 after three blind reviews: step 0 is built now, caching and batch wait for the measurements that would reopen them), whose
   step 0 also fixes what is wrong today: the Anthropic provider's forced tool choice, which current Opus and Sonnet
   models refuse, and cache tokens summed into input tokens.
2. **brunna's project rules: a short core always, the procedures on demand** (`rules-on-demand.md`, r4 after four
   blind reviews). The rules block every project's session reads whole is about 27 KB (some 7,000 tokens); a core of
   every rule that applies without a trigger stays, and the procedures become topics reached through the platform's own
   `brunna rules <topic>` (and an MCP tool), named by the platform's messages at the moment of need. Skills only if
   e3 shows the command missed more often than the full block; each stage moves behind its e3 scenarios. Built:
   step 1 (e3's baseline and scenarios against today's block) and step 2 (the topic files, the block assembled from
   them byte for byte, `brunna rules`, the MCP `rules` tool and the mail handlers' copy, the lease carrying moved
   topics), step 3 (the platform's messages name their topics) and stage one (merging, tests, services, model
   calls, blocked programs and the registry left the block after three e3 rounds), stage two (credentials, the
   mailbox, the owner's tasks) and `data`: the block is now the core and the topic list, about 8.6 KB of template
   (from about 21 KB). `multi-agent-review` was rewritten instead of moved: a review by several models goes to The
   Crucible (the owner, 11-30). Left: step 5, a week after each stage, the session records counted for topic reads.
3. **Distribution through the vendors' channels.** brunna's MCP server and those skills as a Claude Code plugin and a
   Codex plugin (the Claude Code mod's marketplace is a start), and services listed in the MCP Registry, saying that
   brunna runs them confined.
4. **The same policy rendered into Codex's own sandbox**, as it is into Claude Code's: built 12-01. Codex runs git as the
   user in the session's folder (`runtime-codex.md` B1), so its sessions aren't called confined until the git broker's
   fence is in effect (the owner, 12-01).
5. **The owner's list where the owner already is**: what needs a decision shown in the vendor apps the owner uses (the
   Claude Code mod already shows it in a session), as far as the vendors open their surfaces.

### 10. Delegated work across agents (`delegated-branches.md`, 12-14)

The owner is weighing a Codex subscription to share the work, and asked who should plan, implement and review, with
Claude usage and cost cut, more work done at once, and quality held.
- **The pilot (12-14).** Two landed changes were done again from written briefs by Codex luna, Claude Haiku and Claude
  Opus. All six passed the landed commits' own tests. Every implementer, the landed version included, carried the
  brief's own mistakes. Fresh reviews of the other family found a quadratic path that every implementer missed (fixed
  in `perf(completion)`, 12-14).
- **The design.** The session writes the brief; Codex implements in an export with no git, through a branch call the
  project declares and the owner pins to a runtime; the platform tests the result under a test profile of its own and
  runs a bounded review; the session merges through the gate. Three rounds of blind cold review, one Claude and one
  Codex reviewer each; no blocking finding remains.
- **Step 1, measured 12-14 at luna on three tasks** (the design's "Step 1 results").
  - **Codex's results:** at luna, two of three fail tests that Opus's result passes, after one fix round. Codex
    couldn't run the tests in its export, so it wrote them blind.
  - **A bounded review** (brief, diff and test output, no tools, standard tier) found 8 of 8 seeded bugs the tests
    miss. A free Opus review found 7, and a bounded Codex review 4.
  - **The brief cost as much as the stand-in doing the task.** It was written at a large context, so "cheaper" isn't
    shown.
- **Runnable tests (12-15).** The owner chose to make the tests runnable in the export.
  - **The cause:** D2's `.git*` deny makes Codex refuse every folder rename and removal in that folder. With that
    deny off the temp folder beside the export, and the base's sandbox-only failures listed in the preamble, all
    three Codex results reached the gate's bar with no fix round.
  - **B1:** measured on 0.172 with every driver kind and positive controls. Codex's own git runs nothing in the
    temp folder. A per-version check is proposed.
  - **Still not shown:** "cheaper", which turns on the brief.
  - **Cold review round 4:** its two blocking findings are taken. The B1 check is redone, and D3 drops ignored
    leftovers.
  - **Cold review round 5:** no verified blocking finding. Its should-fix items are taken, among them: the
    per-version check fails closed, and the baseline needs `tests[].report` to name tests.
- **The owner took both (12-15):** the temp folder loses its `.git*` deny behind the per-version check, and the
  platform runs the base's tests once before the task. They are built in steps 3 to 5.
- **The owner took all of "For the owner" (12-15)**: the second mode, the new Codex run, unsandboxed projects
  only, the limits at their defaults, no tier chosen yet, the reviewer of the other family.
- **Step 2 built (12-15):** a call's own pin chooses its runtime; the point `project-branch` runs only in a marked
  export, on a runtime that says it runs there (none yet).
- **Step 3a built (12-15):** Codex runs `project-branch` in a marked export, `.git*` denied in it and its temp
  folder; two new conformance checks pass on 0.172.
- **Step 3b built (12-15):** the temp folder loses its `.git*` deny only on a binary with a recorded pass of
  `branch-temp-git`, and a branch call runs only past the export's two checks. All three hold branch calls only, and
  update-runtimes runs them while a project declares one. Measured: a folder moved into the export lands whole, so D3
  (step 4) must refuse what `export_problems` names after the run.
- **Step 3c built (12-15):** the `run_command` port (Codex by `codex sandbox`, only past `branch-run-command`, which
  compares it with a real turn); export runs no longer use a login shell, whose `PATH` hid the platform's Python.
- **Step 4a–4b built (12-15):** the project git job's ops for a branch call (resolve the base, export, the base's
  ignore rules, commit from given bytes), and `bin/delegate.py`, which makes the export and reads the result back by
  D3's rules; a real Codex run went from export to a commit on `agent/<call>/<run>`.
- **Step 4c built (12-15):** the registry and the project contract take a branch call (`output: branch`, `paths:`,
  `review:`) and a tier's `timeout` and `report`; a branch call is refused, saying why, until step 7's chain runs it.
- **Step 5a–5b built (12-15):** the test profile (`policy.test_profile`, macOS's Seatbelt rendering; Linux refuses it,
  saying why), the JUnit report from `bin/run-tests`, and the grading (`bin/delegate_tests.py`). The owner chose 12-15 to
  grade by test, not by tier: brunna's own `full` fails some 700 tests under the profile, since brunna tests sandboxes.
  The test export is read-only but for a tier's declared `writes:`. The base's harness is laid over the result, and
  the report and each module's outcomes come back on pipes no other module holds. A test regressed on the result is
  rerun once in a fresh export before it counts. What is left open: a module can fake its own outcomes, and changes to
  what the runner imports (outside its declared harness) are only listed for the review.
- **Step 5c built (12-15): the fix round** (`bin/delegate_fix.py`). A failing result runs once more on the result
  commit, with the failing tests in a fenced data block; the platform commits on top of it, moving the branch only from
  that commit, and grades the new commit against the call's base. `agents.fix_rounds` (default 1) is the owner's. The
  agent run is handed in: the chain that calls it is step 7.
- **Step 5d built (12-15): the baseline and the preamble** (`bin/delegate_baseline.py`). Before the task, the base's
  merge tiers run once, each in a copy of its own, through the runtime's `run_command` port; the preamble names at most
  50 strict failing test names per tier, as data. Kept by a key two exports of one commit share (Codex's new
  `command_key` port). The port runs only past a `branch-run-command` pass on the platform's code as it is now, which the
  nightly checks make once a project declares a branch call.
- **Steps 6 to 8 built (12-28):** the bounded review (`bin/delegate_review.py`), the whole chain as one cap-runner job
  that goes on after a restart (`bin/delegate_chain.py`), `brunna agent <name> --base <ref>`, and the rules topic
  `delegate`. A project declares the call; the owner pins its runtime (`llm.points.<project>/<name>.runtime`). Run live
  on a throwaway project the same day, a killed runner included; no real project has used it yet.
- **A project's packages in a call (12-28):** `test_setup:` in its registry entry, fetched from main before a call and
  lent to each run as an offline copy (`bin/delegate_setup.py`; "The project's packages in an export"). uv only; npm is
  not covered.
- **Its session in the user's own app** (12-29): with `runtime.show_delegated`, an ended call's session is in Codex's list, to
  read and go on talking to, in a worktree of its own (`bin/delegate_show.py`; "The agent's sessions, in the user's own app").
- **Stop, wait and read (12-29):** a project ends its own job by its id, a queued one says what it waits for, and the reviewer, still
  with no tools, may ask to see files of the result.
- **What is left:** the measurement repeated at the top tier, now that the owner is subscribed; "cheaper" is still not
  shown. Sandboxed projects, a runtime other than Codex, and Linux's test profile are not covered.

## Design docs whose status line was behind the code (11-13)

All twelve were corrected the same day; the list stays as a record of how far behind they had fallen.

- **`newcomer-path.md`:** says "nothing implemented"; B0–B8 are built.
- **`new-user.md`:** says "design only"; steps 0–7 are built.
- **`rename-brunna.md`:** says "nothing built yet"; v0.6.0, v0.6.1 and v0.7.0 shipped it. Its open question to the
  assistant was answered 11-02.
- **`principal-handoff-0.3-migration.md`:** calls itself a proposal; all four phases are done.
- **`runtime-codex.md`:** says "not built"; step 0 is. Its "where it stands" still describes the preset as
  `runtime.default: command`.
- **`runtime-abstraction.md`:** the 10-25 progress note lists `templates/CLAUDE.md` as not renamed; it is. Layer 5 has
  since moved to `bin/sessions.py`.
- **`herdr.md`:** the real run in the app and the topic are done.
- **`idea-sandboxes.md`:** phase two (work mode) is built.
- **`project-agent-calls.md`:** step 5 (telling the project) is done.
- **`test-waiting.md`:** omits 2.4's container module and 2.6's rules, which are built. It marks 2.3 done, but parts are
  not.
- **`evaluators.md`:** promises building after a last review. Parts of step 0 were built another way since.
- **`tool-agnostic.md`:** "postponed: conversation-log parsers for other tools" is out of date (`sessions_codex.py`).
