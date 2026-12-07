# Git through the platform: a sandboxed project never writes a git dir

Status: design, 11-14, on measurements made the same day; r2 after a blind review the same day (at the end; it holds
where the text above disagrees: chiefly, no process writes both the worktree and the git dir, and
`safe.bareRepository=explicit` is a precondition again); r3 after a second blind review (at the very end; it holds
over both: an unsandboxed checkout can be raced into writing anywhere the owner can write, and how far to go against
that is the owner's choice; B-1's mitigation 3 built 11-14, mitigation 2 built and removed 11-15, the last sections);
approved by the owner 11-15; step 1 (the fence, behind the per-project switch) built 11-15, "Step 1 as built"; step
2's build list after it (four slices, open points), its slices built 11-15 to 12-03 ("Slice a/b/c/d as
built"; d without its push half), and slice d's push half as an owner-run command,
built 11-15 ("Owner-run push, built first", at the end); slice d's session push superseded by
`platform-push.md` (design, 11-15; "Platform push supersedes slice d's session push", at the very end). It takes over the prevention half of
`git-config-fence.md` (the per-name fence, the narrow `brunna git` runner and the one-time install). That doc's scan stays
as a second layer, and so do its config allowlist and its presets. Measured in scratch repos (git 2.50.1, macOS on a
case-insensitive APFS volume). A sandboxed writer was stood in for by the platform's real Seatbelt profile
(`seatbelt.service_profile`), with the candidate rules appended. Codex 0.167's own sandbox was run through
`codex sandbox` (no model). Claude Code was read from its installed binary and not run. There were no model calls.

## The problem and the owner's decision

A sandboxed project's sessions, services and jobs may write their project's `.git` today. Whatever is written there,
the owner's unsandboxed git later reads and runs in that folder: their terminal, their editor, git apps, and the coding
agents' own git. Codex and Claude Code both run git as the user, outside their sandboxes (`runtime-codex.md` B1;
"Claude Code" below). `git-config-fence.md` tried to fence the dangerous names one by one and to detect the rest.
Two blind reviews (its r2 and r3) showed the same thing: detection that re-implements git's parsing always misses
something. So the guarantee has to come from preventing the writes. The index can't simply be fenced, because the
sandbox must commit.

**The owner's principle (11-14):** a user never has to remember a special way to use their agent. Any tool opened
normally in a sandboxed project must be safe and get full brunna: the Codex app or CLI, Claude Code, their editor, a
terminal, a git GUI. **Caveat (r3):** this design doesn't yet deliver that for checkouts. While a project process runs,
an unsandboxed checkout (the owner's, or an agent tool's worktree mode) can be raced into writing anywhere the owner can
write. That was true before this design too. The owner's options are in r3, "B-1: the options".

**The owner's decision (11-14):** git goes through the platform. In a sandboxed project, the sandbox can't write any git
dir at all. The `git` an agent runs inside the sandbox is a platform wrapper on its PATH. The wrapper forwards the
command to a platform service outside the sandbox, which runs the real git with safe settings and an allowlist. So a git
dir is only ever written by real git under the platform's control, or by the owner. Agents and the owner keep typing
ordinary git commands.

## What was measured (11-14)

### 1. How agents call git

**Claude Code** (read from the binary; needs a run to confirm):
- Its own git calls look the program up on PATH. There is a check that refuses a `git` found inside the working folder,
  so a wrapper in the platform's own folder would be accepted.
- They run with `-c core.hooksPath=/dev/null -c core.fsmonitor=` and `--no-optional-locks` (status, worktree add).
- Some calls also set `GIT_NO_REPLACE_OBJECTS`, `GIT_TERMINAL_PROMPT=0`, `GIT_SSH_COMMAND=false` and
  `GIT_LFS_SKIP_SMUDGE=1`, plus `safe.bareRepository=explicit` and `protocol.file.allow=never`, and they strip
  `GIT_DIR` and its kin.
- **Nothing in them turns filters off.** A clean filter in the repo's config would run from Claude's own status call,
  as the user, which is B1 again (Codex's case). Not run.
- Claude's worktree mode creates worktrees with its own git, as the user, outside the sandbox.
- The Bash tool's shell gets `GIT_EDITOR=true`.
- The sandbox's `allowUnixSockets` takes paths on macOS only ("ignored on Linux", says its own schema). Unix sockets are
  denied unless listed.
- The binary carries a list of git-dir names (`config.lock`, `config.worktree`, `commondir`, `remotes`, `branches`,
  `worktrees`, `alternates`) and a flag-gated "allow git config" switch for its sandbox. So Claude may already protect
  some of these itself. The platform doesn't rely on it.

**Codex** (`codex sandbox`, workspace-write, 0.167):
- The top repo's `.git` is read-only throughout, `.git/brunna/` included.
- `sub/.git` (a folder), a `.git` gitfile elsewhere and a file named `HEAD` were all created.
- A unix socket in the workspace was refused with the network off and **reachable with it on**, with no path rule.
- Codex's own git (the daemon's `status`, `rev-parse`, `remote`, `/diff`) runs as the user outside the sandbox
  (`runtime-codex.md` B1). It never goes through a wrapper on the tool shell's PATH, and the platform doesn't own the
  daemon's PATH.

**Tools that bundle a git library** (libgit2/pygit2, dulwich, isomorphic-git, go-git, JGit) write `.git` themselves.
Under the fence below they fail with "Operation not permitted", and their reads still work. **None was tried.** The
tools that shell out to `git` (pip and npm git dependencies, `gh`, pre-commit, uv) reach the wrapper. That too is
unmeasured, beyond the fence doc's uv and pip results.

### 2. Denying every git dir to a sandboxed writer (Seatbelt)

These rules were appended to the service profile:
- no write to any entry named `.git` or below it, matched anywhere: a regex on `/\.git(/|$)`;
- no entry named `HEAD`, anywhere;
- the platform's folder `<repo>/.git/brunna/` allowed again, with its own entry pinned and no `.git` below it.

**Refused** (`Operation not permitted`):
- writing `.git/config`, `git config`, a hook, `.git/info/attributes`;
- `git init sub`, `mkdir sub/.git`, `mkdir sub/.GIT`, a gitfile `sub/.git`;
- `git init` in the temp area, `git init --bare x.git` there (by the `HEAD` rule), a git-dir shape `shape/HEAD`;
- `mv .git g`;
- a hard link to `.git/config`, in the workspace and inside `.git/brunna`;
- a symlink in `.git/brunna` aimed at `../config`, written through;
- renaming `.git/brunna` (pinned);
- a linked worktree rewriting its own `.git` file;
- `git commit`, `git stash`, `git worktree add` with real git;
- reading another project's file.

**Worked:**
- real git's `status`, `log` and `diff` (exit 0; status just skips its opportunistic index refresh);
- status in a linked worktree;
- writing the outbox under `.git/brunna`;
- a test-runner style export with the index and the object folder both in temp (`GIT_INDEX_FILE` and
  `GIT_OBJECT_DIRECTORY` in temp, the repo's objects as an alternate: `read-tree`, `add -A`, `write-tree`,
  `checkout-index`). It writes nothing in a git dir.

**Found:** uv's cache marker (`.git/brunna/cache/uv/sdists-v<N>/.git`) is refused by the `.git` rule. The fence doc's
pinned exception for it carries over unchanged.

### 3. The prototype broker (scratch, not committed)

The pieces:
- **The wrapper**, `git`: a small Python program put first on the sandboxed shell's PATH. It sends argv, cwd, selected
  environment and stdin over a unix socket and streams stdout, stderr and the exit code back.
- **The service**, outside the sandbox. Local operations run under a **writer profile**: the project's own profile,
  plus write access to this repo's git dir, minus the names git runs or reads elsewhere (`config*`, `commondir`,
  `gitdir`, `hooks`, `info`, `modules`, `remotes`, `branches`, the alternates files, worktree admin pointers). The
  entries `objects`, `objects/info`, `refs`, `logs` and `worktrees` are pinned. Network operations to the registry's
  remote run as the owner.
- The hardened invocation: `-c core.hooksPath=/dev/null -c core.fsmonitor=false -c core.pager=cat
  -c protocol.ext.allow=never -c credential.helper= -c safe.bareRepository=explicit -c submodule.recurse=false`,
  `GIT_CONFIG_NOSYSTEM=1`, a platform-written global config, `GIT_TERMINAL_PROMPT=0` and `GIT_EDITOR=:`.

Through the wrapper, from inside the fenced sandbox:
- **Worked:**
  - `status`, `diff`, `add`, `commit -m`, `commit -F -` (stdin);
  - `log`, `show`, `branch`, `switch -c`, `checkout`;
  - a 3-way `merge`, `rebase`, `stash`/`pop`, `reset --hard`, `restore`, `cherry-pick`, `tag`, `blame`;
  - `git -C sub`;
  - `worktree add` inside the project, a commit in that worktree, and `worktree remove`. Remove needed `unlink` on the
    admin pointers; a first version that denied them failed;
  - `fetch` and `ls-remote` of the registry's remote (as the owner); `push origin main`;
  - `pull` (the fetch as the owner, the merge under the writer profile);
  - `init` in the temp area followed by a commit (the repo made by the platform with an empty template);
  - `hash-object -w --stdin` with 300 KB of binary data; `git apply` of a binary patch from stdin;
  - `gc` (one warning: `info/refs` sits under the denied `info`, so only `info/attributes` should be denied there);
  - a 20,000-commit `git log`, streamed in 0.12 s (direct: 0.08 s).
- **With the editor set to `:`** (Claude's `true` does the same):
  - a non-fast-forward merge without `--no-edit`, a conflicted `rebase --continue` and a conflicted
    `cherry-pick --continue` all worked;
  - `commit` without `-m` and `tag -a` without `-m` stopped on an empty message, as they do under `GIT_EDITOR=true`.
- **Broken or incomplete in the prototype:**
  - `push -u`: the push lands, the upstream isn't recorded (config is the config op's);
  - `clone`: the fetch worked; the checkout tried to write tracking config and failed. It needs the
    `branch.autoSetupMerge=false` preset;
  - a clone of another project's repo was refused by the project's own read rules, as it should be.
- **Not tried:** `add -p` / `-i` and anything else needing a TTY; credentials against a real remote (the prototype
  cleared the credential helper); `submodule` (refused); merge-branch and the memory sync through the wrapper.

**Latency** (30 calls each, small repo):

| path | `rev-parse HEAD` | `status --porcelain` |
|---|---|---|
| direct, unsandboxed | 9.4 ms | 10.2 ms |
| real git inside the fenced sandbox | 9.6 ms | 10.8 ms |
| through the wrapper and the broker | 36.8 ms | 38.1 ms |

Of the broker path's extra ~27 ms, the wrapper's Python start is 9 ms and applying the writer profile with
`sandbox-exec` is 8 ms.

### 4. Arguments and environment

- **The writer profile carries the guarantee; the argument filter is a second layer.** With the filter turned off and
  only an **exec guard** in the writer profile (`(deny process-exec)`, then allow only `/usr/bin/git`, the Command Line
  Tools' `git` and git's exec-path):
  - `rebase --exe '<cmd>'` (an abbreviation git accepts) and `rebase -x'<cmd>'` stopped the rebase without running the
    command;
  - `grep -O'<cmd>'` failed with "cannot exec";
  - every canary stayed absent.

  The same guard let commit, merge, `rebase --continue`, cherry-pick, stash, gc and worktree add/commit/remove work.
  For gc, the one warning came from the prototype denying all of `info/`.
- **The guard stops a program from running under the broker. It doesn't stop git from writing the request into its
  own state.** A `rebase --exe '<cmd>'` over two commits, run with the filter off:
  - stopped at its first `exec` line, without running it;
  - left `exec <cmd>` in `rebase-merge/done` and in `git-rebase-todo`.

  The owner's own unsandboxed `rebase --continue` then **ran the canary**. So keeping `exec` lines out of state the owner
  might continue rests on the allowlist (exact spellings, abbreviations off) and on the broker's check after a stop
  (below), not on the guard.
- **Git's own abbreviation knob works:**
  - `GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS=true` turned `rebase --exe` into "disallowed abbreviated or ambiguous
    option";
  - `log --outp=…` is "unrecognized" in any case (diff-style options don't abbreviate).
- **Git's own path checks hold for the ways tried:**
  - `update-index --cacheinfo` refused `.git/x`, `.GIT/x`, `sub/.git/config` and `git~1/config`;
  - `update-index --index-info` ignored `.git/x` and `sub/.GIT/config` ("Ignoring path");
  - `read-tree` of a hand-made tree holding `.git/config` or `.GIT/config` failed with "invalid path".

  `mktree` does accept a `.git` entry: the object can exist, but it doesn't reach the index.
- `update-ref CONFIG HEAD` doesn't reach `.git/config` on this case-insensitive volume. Unsandboxed, git refused it
  because the existing file isn't a ref. Through the broker, the writer profile refused `CONFIG.lock` first: its ASCII
  rule matched the folded name, as the fence doc found.
- **The environment:** a caller's `GIT_DIR`, `GIT_TRACE=<.git/config>` and `GIT_EXTERNAL_DIFF` were dropped by the
  prototype, and nothing ran. Dropping them silently changes what a command does, though, so the design refuses or
  runs in place instead (below).

### 5. Identity

- **The socket is not the identity.**
  - With no unix-socket rule, project A's sandbox connected to project B's socket. The service profile allows outbound
    unix sockets, and Seatbelt's read denial of B's folder doesn't cover `connect()`.
  - A forged header naming B's folder then got B's file back.
  - A socket in a read-denied platform folder was reachable too.
- **A per-sandbox socket rule works where the sandbox can say it:** `(deny network-outbound (remote unix-socket))` plus
  an allow for the project's own socket path refused B's socket with EPERM. Claude's `allowUnixSockets` is the same
  kind of rule. Codex can't say it: with its network on, any socket is reachable.
- **A nonce in the project's own folder works in every sandbox.**
  - The broker sent a random nonce. The caller had to create a file of that name in the project's request folder
    (`<workspace>/.hub-run/git/`), which the broker read through no-follow directory descriptors (cap-runner's
    rule).
  - A's sandbox couldn't prove B, either by writing the nonce in its own folder or by aiming at B's folder.
  - B's sandbox could.
- **The kernel's view of the peer** (`LOCAL_PEERPID`, then `sandbox_check` on that pid; a private API, called from a
  small C helper since the call is variadic):
  - it told A's sandbox apart from an unsandboxed process, and answered correctly for reading or writing existing
    files (A may write its own file, may not read B's);
  - it answered "denied" to `file-write-create` even for an unsandboxed process;
  - it is pid-based.

  Not relied on.

### 6. The owner's tools afterwards

Each run planted the same set:
- a clean filter in `.git/config` with `.gitattributes` selecting it;
- `core.fsmonitor`;
- a `post-index-change` hook;
- `info/attributes`;
- a nested repo with its own fsmonitor.

The owner's git then ran `status`, `add`, `commit` and `diff` in the repo, and `status` in the nested repo:

| who wrote the plants | canaries that ran |
|---|---|
| an unfenced sandbox (the positive control) | filter, fsmonitor, hook, nested |
| a fenced sandbox, with real git and the shell | none |
| a fenced sandbox, through the wrapper (`git config …`, `git -c core.fsmonitor=… status` included) | none |

## The design

### The pieces

1. **The fence:** nothing in a sandboxed project's sandbox writes a git dir, at any depth, anywhere it may write.
2. **The wrapper:** the `git` that sandboxed processes find on PATH. Outside a sandbox it execs the real git unchanged.
3. **The channel:** a unix socket per project, plus a nonce proof of identity.
4. **The broker:** a platform service (`local.brunna.git-broker`, in brunna's registry services like cap-runner). It
   checks a request, then runs real git:
   - local operations under the project's **writer profile**, as the project;
   - network operations to the registry's remotes as the owner, with fixed arguments;
   - config changes through one allowlisted op.
5. **The policy port:** `policy.py` gains neutral entries. Each sandbox adapter renders them.

### The fence (what every sandbox of a switched-on project denies)

In neutral terms, `policy.git_fence`:
- **any entry named `.git`**, as the entry and everything below it, wherever the project may write: its workspace, its
  runtime folder, `allow_write`, the temp area. Seatbelt checks a rename only at its two ends, so a tree built elsewhere
  and moved in must hit the rule wherever it was built (the fence doc's measurement);
- **any entry named `HEAD`**, so no git-dir shape can be made under another name (the fence doc's S1);
- **one writable folder per repo**, `<common dir>/brunna/`:
  - its own entry is pinned (it can't be renamed or removed);
  - no `.git` below it, except uv's pinned marker (`git_fence_pinned`, as the fence doc measured);
  - it holds the outbox, the test runner's store and the tool caches, as today.

Each adapter renders it:
- **Seatbelt** (services, command jobs, cap-run): the measured regexes. A guarantee `git-dirs-fenced` in
  `guarantees()`.
- **Claude sessions** (`runtime_claude.settings`):
  - Edit denies and `denyWrite` on `**/.git` and `**/.git/**` under every write root, and on `HEAD`;
  - the `.git/brunna/` exception;
  - the socket in `allowUnixSockets`.

  To measure before relying on it: whether a glob denies the entry and everything below it, at any depth; whether the
  exception wins; and folded spellings. A canary in `conformance_claude.py`.
- **Codex sessions** (the rendered profile, `runtime-codex.md` Step 4): `deny` globs on `**/.git`, `**/.git/**` and
  `**/HEAD`, which r2 measured to work for nested names. Codex already makes the top `.git` read-only (measured), but
  not nested ones, gitfiles or `HEAD`. Its `.git/brunna/` exception needs a measurement: today Codex refuses the
  outbox there too. A canary in `conformance_codex.py`.
- **Landlock (Linux):** it can't deny a name inside a writable tree. Unsupported (see "Linux").

### The wrapper

- A platform program in a folder that holds only `git`, which no sandbox can write (beside the CLI wrapper, under
  `policy.cli_dirs`). It is put first on PATH for sandboxed processes: `sandboxed-run` for services and jobs, the
  session environment for each runtime (below).
- **`brunna git <args>`** is the same program under the CLI, for any agent or tool whose PATH the platform can't set.
- **Outside a sandbox** (`isolation.confined_now()` false, as the owner's tools and Claude's and Codex's own git are), it
  execs the real git with nothing changed.
- **Inside a sandbox**, it chooses one of three paths:
  - **In place** (real git, inside the sandbox, no broker):
    - a fixed set of read-only forms: `status`, `diff`, `log`, `show`, `blame`, `grep`, `rev-parse`, `ls-files`,
      `ls-tree`, `cat-file`, `for-each-ref`, `show-ref`, `describe`, `merge-base`, `rev-list`, `name-rev`,
      `config --get*` / `--list`, `branch` / `tag` / `stash` / `worktree` / `remote` / `reflog` in their listing forms;
    - every invocation whose environment selects a repo, index or object folder (`GIT_DIR`, `GIT_WORK_TREE`,
      `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_COMMON_DIR`). Such a call runs
      unchanged, and if it tries to write a git dir it fails loudly with the sandbox's refusal. It is never forwarded
      with those variables dropped.

    Measured: real git's reads under the fence cost 10 ms against the broker's 37 ms, and they run as the project, so
    there is nothing to argue about.
  - **Forwarded:** everything else, to the broker.
  - **Refused loudly** (exit 2, "can't be done here (why); nothing was run"): a forwarded call carrying a variable that
    names a program or a file git would write (`GIT_EXTERNAL_DIFF`, `GIT_SSH*`, `GIT_ASKPASS`, `GIT_EXEC_PATH`,
    `GIT_TEMPLATE_DIR`, `GIT_CONFIG*`, `GIT_TRACE*` naming a file, `GIT_PROXY_COMMAND`). One exception (12-04): the
    exact values a session's own sandbox sets in every command, as its runtime's adapter declares them
    (`runtime_ports.sandbox_git_env`, matched by `git_allow.sandbox_set`, step 4 below), are dropped, never passed on,
    and named in the broker's log. The broker runs git in an environment of its own, so they change
    nothing it runs; any other value of those variables still refuses.
- **When the broker is down**, writes say so and fail; reads still run in place.
- It is small and starts fast. The prototype's Python start was a third of the overhead, so a compiled helper or a
  shell front for the in-place forms is an implementation choice.

### Identity

The project a request is for is the project whose own folder the caller can write. Never a path or name the caller
sends. In order:

1. **The socket the caller can reach.** Each project's socket lives in a platform-owned folder
   (`<state>/git-broker/<project>/`). Every sandbox that can name socket paths may connect only to its own project's
   socket: Seatbelt's rule (measured); Claude's `allowUnixSockets` (unmeasured, but it is the same kind of rule).
2. **The nonce, which holds in every sandbox.**
   - On connect, the broker sends a random nonce. The caller creates `<workspace>/.hub-run/git/<nonce>`.
   - The broker opens the workspace, `.hub-run` and `git` through no-follow directory descriptors and checks for a
     regular file there. Only then does it read the request. The nonce file is removed.
   - This is cap-runner's rule ("the folder a request is found in is the project"), made per connection. It is what
     holds for Codex, whose sandbox reaches any socket when its network is on (measured).
3. **The kernel's view of the peer** (`sandbox_check`) is not used. It is a private API, pid-based, and some of its
   answers were unreliable (above).

An unsandboxed process can prove any project. It already has the owner's authority and could write that `.git` directly,
so this gives it nothing new. The broker then checks that the request's working folder, and any `-C`, resolve inside
that project's folders. It also checks that the repo's common dir is one the project owns: its workspace repo, its
worktrees, or a repo the broker made for it (recorded in `<state>/git-broker/<project>/repos.json`). Since no sandbox
writes a `.git`, the gitfiles and `commondir` pointers it reads to find that dir were written by git or the platform.

### What the broker runs, and as whom

- **Local operations** run under the **writer profile**: the project's own sandbox profile, applied by the broker from
  outside with `sandbox-exec` (cap-runner's way: a profile can't be nested inside an agent's sandbox), plus:
  - write to this request's common dir and, for a linked worktree, its admin dir;
  - minus the names git runs or reads elsewhere: `config*`, `commondir`, `gitdir`, `hooks/`, `info/attributes` (with
    `info` pinned), `modules/`, `remotes/`, `branches/`, `objects/info/alternates` and `http-alternates`, each
    `worktrees/<n>/{commondir,gitdir,config.worktree}`;
  - with `objects`, `objects/info`, `refs`, `logs` and `worktrees` pinned as entries;
  - **the exec guard:** no program runs but git's own binaries, and the platform's hook forwarder (below).

  So nothing project-chosen runs with write access to a git dir, whatever reaches git: a missed option, an alias or a
  todo line. **What git writes into its own state is a different matter**, and it isn't all inert: a rebase todo with
  `exec` lines runs on the owner's `--continue` (measured). Three things keep such lines out:
  - the allowlist (no `--exec` / `-x`, abbreviations off);
  - the editor callback's check of a returned todo;
  - **the check after a stop.** Whenever a broker-run rebase, cherry-pick or revert stops, the broker reads
    `rebase-merge/git-rebase-todo`, `rebase-merge/done` and `sequencer/todo`. These are git's own line format, written
    by git, not by the project. If any line is an `exec` or `x` command, the broker aborts the operation (composed:
    P1 puts the refs and the index back and removes the state folder, P2 restores the worktree; r3 S-f) and says
    why.

  Whether the sequencer of `cherry-pick` and `revert` accepts `exec` lines at all wasn't measured. Worktree content
  (`.gitattributes`, `.gitmodules`, symlinks) is read by git as the project, inside the project's own sandbox.
- **The broker's global config** (`GIT_CONFIG_GLOBAL`, a platform-written file; `GIT_CONFIG_NOSYSTEM=1`). It holds:
  - the owner's `user.name` and `user.email`, unless the project's own config has them;
  - `init.defaultBranch`;
  - `safe.bareRepository=explicit`, `protocol.ext.allow=never`, `protocol.file.allow=user`;
  - `core.hooksPath` (the forwarder's folder);
  - `core.fsmonitor=false`, `core.pager=cat`, `submodule.recurse=false`.

  It holds **no drivers** (`filter.*`, `diff.*.textconv|command`, `merge.*.driver`), **no aliases**, no
  `credential.helper` and no `include*`. A `.gitattributes` in the worktree can therefore select only drivers that
  don't exist, which git ignores (the fence doc measured this). An alias is a caller's shell habit: the wrapper expands
  none, and `git <alias>` is refused as an unknown subcommand.
- **Drivers defined in the owner's own global config** (git-lfs's filter, say) are the one place the two gits differ.
  The owner's git applies such a driver to the files the attributes select, and the broker's git doesn't. So a file the
  owner's git would store as an LFS pointer would be staged whole by an agent, and the two would show each other's
  copies as modified. **Unmeasured** (no git-lfs here). The choices are question 10: copy named drivers from the
  owner's global config into the broker's, where they run under the writer profile with the exec guard allowing that
  one program; or leave them out and say so in doctor.
- **Network operations** (`fetch`, `push`, `ls-remote`, and the fetch half of `pull`) to a remote the registry names run
  **as the owner, unsandboxed**:
  - fixed arguments: `GIT_DIR` set explicitly, the URL and refspec pinned with `-c` from the registry, no hooks,
    `--no-recurse-submodules`, `push --no-verify`;
  - the owner's credential helper and global config apply;
  - they touch only the git dir's objects and refs, never the worktree.

  `pull` = this fetch, then `merge` / `rebase` of `FETCH_HEAD` under the writer profile.
- **Fetch or clone from any other URL** runs under the writer profile: the project's own network, no credentials (the
  Keychain is blocked), its own read rules. `file://` and paths reach only what the project can read (measured: another
  project's repo refused). `ext::` and `--upload-pack` are refused, and the exec guard would stop them anyway.
- **Config changes** go only through the config op: the fence doc's allowlist table and value rules, installed through
  `config.lock` created exclusively, never in place. The broker's own writes use git's lock files, so the owner's
  concurrent git waits or fails as it would against another terminal.

### The allowlists

**Recommendation: an allowlist**, not a denylist. A denylist is the parser-re-implementation the fence doc's reviews
kept defeating. The exec guard and the denied names carry the guarantee. The allowlist keeps caller-chosen content out
of the files git reads back as instructions and leaves writable: the index (r2 B1), `rebase-merge/` and `sequencer/`
todos (exec lines run on the owner's `--continue`).

- **Subcommands.** Allowed: the in-place set above, plus `add`, `rm`, `mv`, `commit`, `restore`, `reset`, `switch`,
  `checkout`, `branch`, `tag`, `merge`, `rebase`, `cherry-pick`, `revert`, `stash`, `apply`, `am`, `notes`, `gc`,
  `fsck`, `count-objects`, `hash-object`, `update-index`, `read-tree`, `write-tree`, `symbolic-ref`, `update-ref`,
  `format-patch --stdout`, `range-diff`, `init`, `clone`, `worktree`, `fetch`, `pull`, `push`, `ls-remote`, `remote`,
  `config`, `version`, `help`. Everything else is refused, by name:
  - `filter-branch`, `difftool`, `mergetool`, `hook`, `bisect run`, `submodule` (question 5);
  - `daemon`, `instaweb`, `send-email`, `credential*`, `http-backend`, `upload-pack`, `receive-pack`, `shell`,
    `remote-*`;
  - `fast-import`, `archive --remote`, `bundle`, `replace`;
  - `maintenance start|register` (it writes the owner's global config and schedules jobs).
- **Options:** one table per subcommand of exact spellings and their arity.
  - `GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS=true` is always set, so git itself refuses abbreviations (measured).
  - Short clusters and sticky values are parsed against the table, never passed through.
  - `--` and `--end-of-options` end option parsing; pathspecs after them are free (git refuses paths outside the repo).
  - Absent on purpose:
    - every option that writes a caller-named file: `--output`, `-o` / `--output-directory`, `--index-output`, `--prefix`
      on `checkout-index`, `--export-marks`;
    - every option that runs a program: `--exec` / `-x`, `-O`, `--ext-diff`, `--textconv`, `--upload-pack`,
      `--receive-pack`, `--config`;
    - every option that selects another repo or work tree: `--git-dir`, `--work-tree`, `--separate-git-dir`,
      `--reference`, `--template`;
    - signing: `-S`, `--gpg-sign`, `-s` on tags (question 6).
- **Global options:** `-C <dir>` (resolved and checked), `--no-pager`, `-P`, `--no-optional-locks`,
  `--literal-pathspecs`, and `-c` for an inert-key allowlist only: `user.name`, `user.email`, `color.*`,
  `core.quotepath`, `advice.*`, `init.defaultBranch`, `rebase.updateRefs`, `merge.conflictStyle`, `diff.renames`,
  `commit.gpgSign=false`, `log.showSignature=false`. `merge-branch` uses `rebase.updateRefs`.
- **Composed operations**, where git would write config itself:
  - `push -u` and `branch -u` / `--set-upstream-to`: the ref part runs under the writer profile, the upstream through
    the config op;
  - `branch -m` / `-M`: the ref rename, then the config op moves the section;
  - `switch` / `checkout` of a remote branch, with the preset `branch.autoSetupMerge=false`; a requested `--track` goes
    through the config op;
  - `remote add` / `set-url`: only a URL the registry declares (the fence doc's B4);
  - `config <key> <value>`: the allowlist.
- **The environment** passed on: `GIT_AUTHOR_*`, `GIT_COMMITTER_*`, the pathspec variables, `GIT_MERGE_AUTOEDIT`, the
  locale, `TZ`, `NO_COLOR` and `TERM`. Everything else is either handled in place, or refused (the wrapper's list). It
  is never dropped silently.

### init, clone, worktrees and scratch repos

- **`init <dir>`:** the broker creates the repo itself, as the owner, with `git init --template=` (no hooks copied;
  `git init` runs nothing) and the presets, then records it under the project. `<dir>` must resolve inside the
  project's folders or its per-run temp folder (question 3). It must be new or empty.
- **`clone <url> <dir>`:**
  - the broker's `init`;
  - then `remote.origin.url` through the config op (a registry remote, or a URL that passes the value rule);
  - then the fetch: as the owner for a registry remote, otherwise under the writer profile;
  - then the checkout under the writer profile.
- **`worktree add <path> [-b <branch>]`:**
  - `<path>` must resolve inside the project's folders, outside every git dir, and not exist yet (the fence doc's S6:
    walked through directory descriptors);
  - the broker's writer for this op may create `worktrees/<n>/` with its `commondir` and `gitdir`, which git writes
    from the path the broker checked;
  - the checkout runs under the writer profile.
- **`worktree remove` and `prune`:** may unlink those files (measured: needed).
- **The tools' own worktree modes** (Claude's, the Codex app's) create worktrees with their own git, as the user, outside
  any sandbox. That reads a trustworthy git dir and writes what git writes. A worktree outside the project's folders
  (the Codex app's) is refused by the broker, as the test runner already refuses one.
- **Scratch repos** (test suites' `git init` in temp): the broker makes them, as for `init`, but only in the project's
  per-run temp folder. They are recorded, and dropped when that folder goes. The temp area is shared between projects,
  so a recorded repo of A's is never served to B.

### Hooks and the platform's gates

- `core.hooksPath` points to a platform-owned folder in which every hook name is one program, the **hook forwarder**.
  The exec guard allows it, and it does one thing: it sends the hook's name, arguments, stdin and `GIT_INDEX_FILE`
  back to the broker over the request's own channel, then waits for a verdict.
- The broker runs the actual check **outside the writer profile**:
  - the commit gate (`brunna test --index`, with that index) in the plain project sandbox;
  - the commit-msg title check in the broker itself;
  - `pre-push` for the hub only.

  So the gate keeps git's exact semantics (`commit -a` and pathspec commits included), and nothing the project's tiers
  run has write access to a git dir.
- **The project's own hooks** (pre-commit, husky): installers can't write `.git/hooks` any more. A project that wants
  them declares a tracked hooks folder in its registry entry. The broker runs those hooks through the same forwarder, in
  the plain project sandbox. The owner's own git outside doesn't run them, since the config is the platform's.
  Question 4.
- The platform's hook installer (`render-project-settings`, `project_git hook-write`) stops writing `.git/hooks` in a
  switched-on project. The folder is the broker's.

### Editors, pagers, TTY

- **The editor:** git runs with `GIT_EDITOR=:` and `GIT_SEQUENCE_EDITOR=:`.
  - Measured: a merge, `rebase --continue` and `cherry-pick --continue` go through.
  - `commit` and `tag -a` without a message stop on an empty message, exactly as with Claude's `GIT_EDITOR=true`.
  - A caller whose editor is anything else (`EDITOR`, `VISUAL`, `GIT_EDITOR`, `GIT_SEQUENCE_EDITOR` set to a program)
    gets it run **on the caller's side** through the same callback channel. The forwarder hands the file to the
    wrapper, which runs the editor inside the caller's own sandbox on a copy and sends the result back.
  - An interactive rebase's todo coming back is checked: no `exec` / `x` lines (`break`, `label`, `reset`, `merge`,
    `update-ref` are fine).
  - Until that is built, such a call is refused with the reason, never silently accepted unedited.
- **The pager:** off (`core.pager=cat`). Paging is the caller's terminal's business.
- **Colour:** `color.ui=always` only when the wrapper's stdout is a terminal.
- **`add -p` / `-i`, `commit -p`, `checkout -p`** need an interactive loop on a terminal. Refused at first, with the
  `git apply --cached` way said. A pty relay later, if wanted (question 7).

### Streaming, timeouts, concurrency

- Frames: stdout, stderr, exit status, and stdin as a stream (binary is fine; measured). Nothing is buffered whole.
- Every call has a timeout (10 minutes, longer for `gc`, `fetch` and `clone`; a registry setting). The process group is
  killed at the timeout, and on a FIFO include, as `project_git` does.
- At most N calls per project at once (8 by default), queued beyond that. Git's own lock files (`index.lock`, ref locks,
  `config.lock`) order the broker against the owner's concurrent git, as two terminals are ordered. No extra lock.
- Every call is logged in `<state>/git-broker/log.jsonl` (project, subcommand, the path taken, exit code, duration; no
  arguments' values). Refusals are counted for the status page.

## What each runtime needs

- **Services and command jobs:** the Seatbelt fence and socket rule in `service_profile`, and the wrapper first on PATH
  in `sandboxed-run`. Fully platform-controlled.
- **Claude Code sessions:** the fence in settings, the socket in `allowUnixSockets`, and the wrapper on the Bash tool's
  PATH. That last one must survive the shell snapshot re-reading the user's rc files: an `env` setting, or the
  session-start hook's environment file. Unmeasured. Claude's own git (the status at start, worktree mode) stays outside
  and reads a trustworthy git dir, so its missing filter protection stops mattering.
- **Codex sessions:**
  - the fence globs in the rendered profile;
  - the network on, which D8 already decided and which the socket needs (measured);
  - the nonce for identity;
  - the wrapper on the tool shell's PATH (`shell_environment_policy` in the rendered profile; unmeasured).

  **B1 changes meaning:** Codex's own git still runs outside the sandbox, as the user, through no wrapper, and that is
  fine once the git dir is written only by git under the platform's control. The filter canary turns from "a planted
  filter runs" into "the sandbox can't plant one".
- **Any other agent:**
  - if the platform can't set its PATH, `brunna git …` is the explicit form, and the rules text says so;
  - plain `git` there still reads in place, and its writes fail with "Operation not permitted";
  - that is a loud failure, not a hole.

## Platform flows that change

- **`project_git` ops that write** (`hook-write`, `hook-remove`, `set-origin`, `exclude`, `worktree-add`,
  `worktree-remove`, the commit in `sync-memory`) move from "a job as the project" to the broker's runner. The platform
  calls it in-process, with the same writer profile and config op. The read ops (`head`, `worktrees`, bundles, facts)
  stay jobs as the project. They only read, and the fence makes their opportunistic writes fail harmlessly.
- **Memory sync:** the `.agent-memory` worktree's admin dir (worktree form) or the memory clone's git dir (clone form) is
  a git dir like any other, fenced for the project. Its commit of `memory/` and `STATE.md` goes through the broker's
  runner. Its bundle is still made as the project.
- **The commit gate** (r2 B3 as built): it runs through the hook forwarder. The test runner's export stops writing objects
  into the repo: its index and its object folder go into the run folder, with the repo's objects as an alternate
  (measured to work under the fence).
- **`merge-branch`:**
  - its git goes through the wrapper (it calls `git` on PATH);
  - `-c rebase.updateRefs=false` is on the inert list;
  - its lock moves from `<common>/merge-branch.lock` to `<common>/brunna/`;
  - its dry run's temporary worktree moves out of the git dir, or the dry run tests the rebased commit with `--rev`
    and no worktree at all;
  - the fast-forward of main runs in the main checkout through the broker (the same project's repo).
- **`with-lock.sh`:** its lock folder moves from the git dir to `<git dir>/brunna/`.
- **`sync-local-setup`:** its `info/exclude` writes become the broker's `exclude` op.
- **The fence scan** (`git_fence.py`, built): it stays as a second layer, report only. In a switched-on project, any
  finding means a writer got past the fence, so it is an alert, not a note. B1's index check becomes a check that the
  index was written by git: nothing else can write it.

## What stays residual

- **Arbitrary writes as the owner during any unsandboxed checkout (r3, B-1).** This covers the owner's terminal, editor
  or git app, and an agent tool's own worktree mode. While any of the project's processes runs (a session's command, a
  service, a job), a checkout can be raced into writing the project's files into any folder the owner can write:
  `~`, `~/Library/LaunchAgents`, another project. Existing files there get overwritten. This holds today, with or
  without the broker. The options are in r3.
- **Worktree content read by the owner's own git.** The owner's global config is theirs. A tracked `.gitattributes` can
  select a driver it defines (git-lfs's filter, say), which then runs as the owner on content the project chose. The same
  goes for `.lfsconfig` (not measured: no git-lfs here) and the URLs in `.gitmodules` on the owner's own
  `submodule update`. This is the fence doc's question 3, unchanged.
- **Git's own parsers and path checks**, run as the owner on objects, packs and an index git wrote from project content.
  Git's robustness, as before. The exploit classes that needed a planted index or config are closed by prevention.
- **Tools that bundle a git library** inside the sandbox fail their writes loudly (unmeasured per tool). The rules text
  points at archive URLs and the wrapper.
- **The broker runs git as the owner** for network operations, in fixed forms, with the owner's credentials (question 1
  limits where).
- **A tool that runs the real git by an absolute path** inside the sandbox gets reads, and writes refused. A nuisance,
  not a hole.
- **The temp area's shared folders:** another project can't write a recorded scratch repo's git dir (the fence), but can
  write its worktree files, as anything in the shared temp area can be written today.
- **Linux:** no prevention (below).
- **What runs outside every sandbox in the folder** (a build or test the owner starts) is outside this design, as always.

## How this changes the fence plan and Codex's confined check

| `git-config-fence.md` part | under git through the platform |
|---|---|
| the per-name deny list and "what stays writable" | replaced by the whole-git-dir rule |
| B2's symlink rule and `logs` / `refs` / `objects` pins | unnecessary for the sandbox (it writes nothing there); the pins stay in the writer profile |
| presets (`push.default`, `branch.autoSetupMerge=false`, …) | kept, written by the config op |
| the config allowlist table and URL rule (B4) | kept: the config op's rules |
| the narrow `brunna git` runner and its "when it may write" condition | subsumed by the broker. A switched-on project is fenced by construction. |
| the one-time install | becomes the rebuild (below) |
| B1 (index entries) | prevented, as far as tried: only git writes the index, and the four ways tried (`update-index --cacheinfo` / `--index-info`, `read-tree` of a hand-made tree) refused or ignored the entries; any other way is git's own path check |
| the scan | kept as a second layer; a finding is an alert |
| S1 (`HEAD` shapes), S3 (scratch repos), S6 (worktree paths) | taken into the fence and the broker |
| the uv marker exception | kept |
| Linux | still unsupported |

**Codex's confined check** (`runtime-codex.md` Step 4) gains one condition: **the project's git goes through the
platform.** That means:
- the switch is on and the rebuild is done;
- every writer's fence is rendered, with each runtime's canary passed for the version running (Seatbelt; Claude's
  settings; Codex's profile);
- the broker is up;
- the machine is macOS.

The scan finding nothing is not a condition (the fence doc's r3); a scan finding is a failure. D13 is re-decided then
(`runtime-codex.md`).

**Caveat (r3, until the owner decides B-1):** these conditions don't cover the owner's checkout race. While any of the
project's processes runs, an owner's or an agent tool's unsandboxed checkout can be made to write the project's files
anywhere the owner can write. Which conditions "confined" adds for that is the owner's choice (r3, "B-1: the options").

## Rollout per project, and the way back

- **The switch:** `enforce.git: platform` in the project's registry entry. It is an owner-only security field like the
  rest of `enforce` (manifest.update can't change it). Off by default.
- **Switching on**, refused while a session is open in the project (`hubconf.cwd_users()`) or while a rebase, merge,
  cherry-pick or bisect is in progress:
  1. **The rebuild.** Every git-dir file made before the switch could be a hard link or a symlink to somewhere else (the
     fence doc's "State from before the fence"), and that now matters for every file, the index and `HEAD` included.
     So the broker builds a **fresh git dir** with git:
     - `init --template=`, then a fetch of every ref from the old one (packs, not hard links);
     - the config from the allowlisted keys only;
     - the index from the old one's `ls-files --stage` through `update-index --index-info` (git checks every entry);
     - each stash entry through `stash store`, and `info/exclude` as text;
     - the platform's own folder, `brunna/` (unsent outbox letters, the test runner's store, the tool caches), each
       file copied as a fresh file, links not followed;
     - each linked worktree's admin dir through `worktree add --no-checkout` at its existing path, then
       `worktree repair`.

     The old git dir is moved into the platform's state (`.state/git-broker/<project>/before-<time>/`), and the new one
     is put in its place. Reflogs aren't carried (they are history, not state). **Unmeasured.** Building and checking it
     is step 2 of the order of work.
  2. Then the fence is rendered for each writer, and the wrapper put on each writer's PATH.
  3. Then brunna's own ops move to the broker, and the rules text changes for that project.
- **The way back:**
  - switching off removes the fence and the wrapper from every rendering, and the broker stops serving the project;
  - the git dir stays as it is, a plain git dir;
  - `brunna git-broker restore <project> --at <time>` puts the pre-switch git dir back, for the case where the rebuild
    lost something.
- **Doctor and the status page:**
  - per sandboxed project: "git through the platform: on (rebuilt <time>) / off / not supported on this OS";
  - each writer's fence canary for the running version, and the count of refusals in the last day with the most
    common one;
  - the broker service's health, as cap-runner's.

**The rules text** for a switched-on project (in `templates/agent-instructions.md`, sandboxed projects only):

> Git works as usual here. The platform runs it for you, so a few things are different:
> - Commit with `-m` or `-F`.
> - A new branch has no upstream: push with `git push`, and pull with `git pull origin <branch>`.
> - Hooks and git settings are the platform's. `git config` accepts only a short list of keys.
> - Some commands and options aren't run (the refusal says which, and why).
> - Git dependencies need an archive URL in place of `git+…`.
> - If plain `git` fails with "Operation not permitted", run `brunna git …` instead.

## Linux

Landlock only grants rights. A write right on the workspace covers its `.git` at every depth, and no name inside a
writable tree can be denied (`landlock.py`'s header). A mount namespace could bind `.git` read-only, but unprivileged
user namespaces are restricted on current Ubuntu (`capabilities.md`). Also, Claude's own sandbox can't filter unix
sockets by path there. So on Linux the switch is refused with "not supported on this OS". The scan runs as it does today,
and a sandboxed project's sessions of a runtime whose git runs as the user count as not confined (the fence doc's
Linux section, unchanged).

## Tests

- **`policy.git_fence`** and each rendering: Seatbelt regexes, Claude rules under every write root, Codex globs,
  Landlock reporting `Unsupported`; the boundary ratchet.
- **Seatbelt integration** (macOS, as `tests/test_control_files.py`):
  - every refused probe in section 2, each with an unfenced positive control;
  - the in-place reads and the temp-object export working;
  - the uv marker exception.
- **The broker**, with a stand-in project in a throwaway instance:
  - every row of section 3, through the wrapper from inside the fence;
  - identity: another project's socket refused by the socket rule; a forged header with no proof refused; a nonce
    aimed at another project's folder refused; a FIFO or a link at `.hub-run` or `git` refused without blocking;
  - the exec guard: `--exe`, `-x<cmd>`, `-O<cmd>`, `!` aliases and an `exec` todo line, each run with the argument
    filter turned off. No canary runs, either under the broker or in the owner's `rebase --continue` afterwards: the
    check after a stop aborts a rebase whose state holds an `exec` line.
  - the allowlists: unknown subcommands and options, abbreviations, sticky shorts, `-c` keys and environment variables
    are each refused with the reason. Forms with a selecting environment run in place.
  - the config op's allowlist and install (from the fence doc);
  - the composed operations, the hook forwarder (the commit gate's verdict, a project hook), the editor callback with
    an `exec` line refused;
  - timeouts killing the group; a FIFO include; concurrency against an owner's git holding `index.lock`.
- **The owner's canaries** (section 6) after every scenario, and the same plants written with no fence (positive
  control).
- **The rebuild:** hard links and symlinks from before are cut; staged changes, stashes and worktrees survive; an
  in-progress operation refuses; restore.
- **Conformance canaries** per runtime and version, run from inside that runtime's sandbox in a throwaway project:
  - the section 2 probes and the socket rule;
  - the positive controls (`.git/brunna/` written, a commit through the wrapper);
  - the wrapper being the `git` found on PATH.
- **Golden output** for refusals, the rules text and the status rows.

## Order of work

1. The fence in `policy.py` and the Seatbelt rendering, with its tests. The fence isn't applied anywhere yet.
2. The broker and the wrapper: the channel and the nonce, the writer profile with the exec guard, the allowlists, the
   config op, the composed operations, the network path. Plus the rebuild and its restore. Tested against throwaway
   projects only, answering "not switched on" for every real one.
3. The hook forwarder, with the commit gate on it. The test runner's export moved to its own object folder.
4. Each runtime: Claude's settings and PATH, Codex's profile and PATH, each with its canary. A runtime whose canary fails
   keeps the project's sessions of that runtime refused (as hub-event does today).
5. brunna's own flows: `project_git`'s write ops, memory sync, `merge-branch`, `with-lock.sh` and `sync-local-setup`
   onto the broker or into `.git/brunna/`.
6. Switching on one throwaway project end to end. Then the owner's first real project.
7. Codex's confined check gains its condition (`runtime-codex.md` Step 4 r2's steps 3–5).
8. The editor callback, then (if wanted) a pty relay.

A blind review of this design before step 1, and of the code before `merge-branch` (the working rule).

## Open questions for the owner

1. **Pushing with your credentials.** The broker pushes to the registry's remotes as you, for any process of the
   project, services and jobs included, which today can't reach your credentials.
   - **Recommended:** sessions and jobs alike, but never a forced push and never to the default branch, unless the
     registry says so (`push_on_merge` already exists for `merge-branch`). `--force-with-lease` is allowed to the
     project's own non-default branches.
2. **Fetch and clone from other URLs.** **Recommended:** yes, in the project's own sandbox (its network, no credentials,
   its read rules), https only.
3. **Scratch repos.** **Recommended:** made by the broker only in the test runner's per-run temp folder and the
   project's own folders, never elsewhere in the shared temp area.
4. **The project's own hooks.** **Recommended:** run through the forwarder in the project's sandbox when the registry
   declares a tracked hooks folder. Never installed into `.git/hooks`.
5. **Submodules.** **Recommended:** none at first (the fence doc's question 6).
6. **Signing.** Signed commits and tags would use your key from a project's request. **Recommended:** not through the
   broker.
7. **Interactive git** (`add -p`, editors on a terminal). **Recommended:** the editor callback in step 8. A pty relay
   only if you use these inside a sandboxed session.
8. **Your global drivers** (git-lfs and the like) still run as you, in your own git, on project content (the fence doc's
   question 3). **Recommended:** listed and accepted.
9. **Switching on.** **Recommended:** you flip it per project. The rebuild runs then, with nothing open.
10. **Drivers from your global config inside the broker** (git-lfs and the like). **Recommended:** copy only drivers you
    name, per project in the registry, so that an agent's staging matches yours. A named driver runs under the writer
    profile, with the exec guard allowing that one program. Without one, doctor says the two gits differ for that
    project.

## Risks

- **Friction:** a refusal for an option an agent uses legitimately. The allowlist grows from the refusal log, one
  reasoned entry at a time, as the fence doc's config allowlist does.
- **One more service on the critical path.** If it is down, sandboxed projects can read but not write git. It is
  watched like cap-runner.
- **Latency:** forwarded calls cost ~37 ms against 10 ms (measured). Reads run in place.
- **Seatbelt** is deprecated as a public interface. The platform already depends on it for every sandbox.
- **Each runtime's sandbox semantics can change** between versions: the per-version canaries hold a version back.
- **The rebuild** touches every switched-on project's git dir once. It is reversible from the kept copy, and unmeasured.
- **The nonce file** is one more write the project makes per call into its own `.hub-run/git/`. It is removed by the
  broker, and a project that floods it only slows itself.

## r2 (11-14), after the blind review

A cold review found two blocking points (B1, B2), both reproduced end to end, eight should-fix items (S1–S8), nits
and a rework of the owner questions. Each fix was measured in scratch the same way as above: git 2.50.1, the platform's
real `service_profile` plus the candidate rules, the reviewer's probes re-run against the changed prototype. Where r2
and the text above disagree, r2 holds.

### B1: a symlink swap during a broker checkout. Fixed by splitting every operation into two processes.

**The finding.** The project loops, replacing a real folder `d` with a link `ln -s .git d`. Meanwhile the writer
profile runs `checkout -f` of a tree holding `d/…`, including `d/rebase-merge/` with an `exec` line in its todo.
- Git caches its leading-path check, so some of the tree's files land inside `.git/`.
- The writer profile allows them there: one process may write both the worktree and the git dir, and Seatbelt checks
  the resolved path.

Re-run here, the first round put 2,931 of the tree's files and a `rebase-merge/` into `.git`. The owner's `git status`
then reported a rebase in progress. The reviewer's run went on to the owner's `rebase --continue` running the canary;
here the follow-up probe stopped earlier, at "merge conflicts". Every operation that writes the worktree can plant
this way.

**The fix: no single process writes both the worktree and the git dir.**
- **P1, the git-dir writer.**
  - It may write the request's git dir (minus the names git runs or reads elsewhere, as before) and nothing else: no
    worktree, no temp area, only `/dev/null` and the terminal devices.
  - The exec guard applies.
  - A symlink in the worktree gives it nothing, since it writes no path through the worktree.
- **P2, the materialiser.** It is the project's own fenced profile: the profile its sessions and services already
  have. It writes the worktree from a **temporary copy of the index** outside every git dir:
  - `read-tree -m -u <old> <new>`, or `read-tree -u --reset <new>`, with `GIT_INDEX_FILE` set to the copy;
  - `checkout-index` for single paths.

  A swapped link reaches no git dir, since the fence refuses that write.
- **The order:**
  1. P1 computes the next index beside the real one (`.git/index.broker`, while the worktree is still the old one;
     `read-tree -m` checks the worktree is up to date, so it can't run after P2).
  2. P2 materialises.
  3. **P2 checks its own work:** `diff-files --quiet` against the temp index, which is S8, below.
  4. Only then does the broker rename the next index into place and move the refs, and P1 refreshes the index's stat
     information.
  5. If P2 failed or the check failed, the next index is dropped and no ref moves. The call fails.
- **Operations that don't write the worktree run whole under P1**, with the worktree read-only: `commit` (`-a` too),
  `add`, `rm --cached`, `branch`, `tag`, `notes`, `update-ref`, `stash create` / `store` / `drop`, `fetch`, and the
  reads.
- **Operations that write the worktree are composed from plumbing:**

  | operation | P1 (git dir only) | P2 (worktree only) |
  |---|---|---|
  | `switch` / `checkout <branch>` | next index (`read-tree -m`), then `symbolic-ref HEAD` | `read-tree -m -u` on the temp index |
  | `reset --hard <rev>` | next index (`read-tree --reset`), `update-ref HEAD` | `read-tree -u --reset` |
  | `restore <path>` | refresh | `checkout-index -f -- <path>` |
  | `merge` | `merge-tree --write-tree` → `commit-tree` → next index → `update-ref`; on conflict, the stage entries through `update-index --index-info`, with `MERGE_HEAD` / `MERGE_MSG` written by the broker | the merged tree (with conflict markers) |
  | `rebase` (no conflicts) | `replay --onto` → `update-ref --stdin` | the new head's tree |
  | `stash push` / `pop` | `stash create` / `store`; `merge-tree --merge-base`; `stash drop` | reset to HEAD; the merged tree, index kept |
  | `pull` | the fetch; then as `merge` | as `merge` |
  | `clone` | `init` by the broker; fetch | `read-tree -u --reset` of the default branch |
  | `rm` / `mv` (in the worktree) | `rm --cached` / `add` | the file removed or renamed as the project |
  | `apply` (worktree only) | none | `git apply` itself |

- **Measured, split this way.** All of these worked:
  - clone, checkout both ways, `commit -a`;
  - a clean merge, and a conflicted merge (`UU f`, markers in the file), then resolved and committed with two parents;
  - a rebase through `replay`;
  - `stash push` / `pop` (contents back);
  - `reset --hard`, `restore` (worktree clean afterwards);
  - `pull`.

  Each operation took 3–6 sandboxed git processes. The ~8 ms of applying a profile each time dominates.

  | | ms |
  |---|---|
  | clone | 155 |
  | checkout | 83 |
  | commit -a | 21 |
  | merge, clean / conflicted | 116 / 93 |
  | rebase | 122 |
  | stash push / pop | 107 / 92 |
  | reset --hard | 91 |
  | restore | 29 |
  | pull | 165 |
  | the same nine commands directly, unsandboxed, in one process each | 166 in total |
- **The race, re-run against the split (probe B/C's attack, 40 rounds, 90 s of swapping):**
  - no file of the tree in `.git`, and no `rebase-merge/`;
  - every round's checkout was refused as partial, and HEAD never moved;
  - the control without the attacker completed 40 of 40;
  - the reviewer's follow-up probe on the result: an owner's `status` clean, `checkout -f HEAD` clean, no rebase in
    progress, no canary.

  So the attack becomes a refusal: the project can only stop its own checkouts.
- **A fetch from a path** can't run under P1. Git starts `upload-pack` through `/bin/sh`, and allowing a shell under the
  exec guard would void it, since a shell's builtins write files. So the source is read under the project's own
  profile into a bundle (`bundle create`), and P1 fetches the bundle (measured, for the clone and the pull above).
- **Not measured yet:**
  - a rebase with conflicts (`replay` stops; a stepwise `merge-tree` per commit with the `rebase-merge/` state written
    by P1 is the plan, so the replay's being experimental in git is no lock-in);
  - cherry-pick and revert (the same `merge-tree` shape);
  - `stash pop` with conflicts;
  - `switch -c` with local changes;
  - `pull --rebase`;
  - `worktree add`, where the broker makes the folder and writes its gitfile through no-follow directory descriptors,
    P1 the admin dir, and P2 the checkout.

  Each is in step 2 of the order of work, with the race probe run against it.
- **Residual, newly listed: the owner's own unsandboxed checkouts race the same way.** r3 measured this as worse than
  written here: the swap can point at any folder, not only `.git`. The result is arbitrary writes as the owner. See r3,
  B-1.

### B2: git-dir shapes despite the "no HEAD" rule. `safe.bareRepository=explicit` is a precondition again.

**The finding** (re-run here):
1. **A HEAD path committed through the broker.** A commit whose tree holds `x/HEAD` (made with
   `update-index --cacheinfo`) passed through the writer profile. A checkout under the writer refused to write
   `x/HEAD`, with exit 0 (S8). An unsandboxed `worktree add` (the owner's, or an agent tool's worktree mode) wrote it.
   The fenced project then added `objects/`, `refs/` and a config with `core.worktree=..` and `fsmonitor` around it,
   and the owner's plain `git status` in `x/` **ran the fsmonitor**.
2. **A folder holding an existing HEAD renamed in.** The sandbox moved a folder already holding a `HEAD` (a fixture)
   into place and planted the config. The owner's `status` inside it ran the fsmonitor under git's default;
   **`safe.bareRepository=explicit` refused it** ("cannot use bare repository").

**Folded in:**
- **The precondition.** `safe.bareRepository=explicit` in the owner's global git config is a precondition of
  "confined" (the fence doc's question 2, answered). **The owner set it on this machine on 11-14.**
  - Doctor checks it on every run.
  - Its absence turns the project's row and Codex's confined check to "not confined", with the one command that fixes
    it.
  - The platform never writes it: it is a user-level setting.
  - A git GUI or editor that reads repos through a library that ignores this setting is a residual: listed, not
    covered.
- **The HEAD rule, non-directories only** (the fence doc's S1 wording restored: a folder named `HEAD` is ordinary).
  Measured with `(deny file-write* (require-all (regex #"/HEAD$") (require-not (vnode-type DIRECTORY))))`:
  - refused: creating a file `HEAD`, a folded `head`, `x/HEAD`, a rename onto `r/HEAD` or onto `s/head`, a hard link
    `t/HEAD`, `cp` to `u/HEAD`, a symlink `y/HEAD`;
  - allowed: a folder `HEAD/` and a file inside it.
- **The broker refuses tracked paths whose last component folds to `HEAD`.** It checks every tree it is about to write
  (`write-tree`, `commit`, `merge-tree`'s result, `update-index` input, a fetched branch it is asked to check out),
  matching the way the volume folds names (case, and the characters git's own path check ignores). So a HEAD file
  can't enter the project's history through the platform. History that already holds one is listed, below.
- **Switch-on and the scan list every existing `HEAD` entry outside a `.git`** in every area the project may write:
  the workspace, the runtime folder, `allow_write`, its scratch roots, and tracked `HEAD` paths in the repo's history
  on its branches. Switch-on refuses until each is gone or the owner accepts it by path. The rule stops new ones; the
  rename case needs the precondition.

### Should-fix

- **S1, refs.**
  - `update-ref` and `symbolic-ref` (and `update-ref --stdin` lines) take only `refs/heads/`, `refs/tags/` and
    `refs/notes/` (and `HEAD` → `refs/heads/…` for `symbolic-ref`).
  - Root refs and pseudo-refs are refused. Measured: `update-ref SHALLOW <commit>` writes `.git/shallow` and makes the
    repo look shallow to the owner; `MERGE_HEAD` git itself refuses.
  - `refs/replace/` is refused. Measured: a replace ref made the owner's `git show main:f` and `checkout -f main` show
    and write content other than the commit's, and a self-replace broke the owner's `status` and `log` ("replace
    depth too high").
  - The broker's git runs with `GIT_NO_REPLACE_OBJECTS=1`.
  - Fetch refspecs are the broker's own, so a fetch can't write `refs/replace/` either.
- **S2, the rebuild.**
  - **The old git dir is read only under the project's own profile, with the exec guard.** Measured:
    - run as the owner, the old config's `fsmonitor` ran on `ls-files --stage`, and was quiet only with the hardened
      `-c`;
    - even with the hardened `-c`, the owner's fetch from the old dir **followed a planted
      `objects/info/alternates` into project B** and copied B's file in;
    - under A's own profile, the same read failed loudly ("unable to normalize alternate object path") and copied
      nothing.

    So the old dir is turned into a bundle under A's profile, and the fresh git dir fetches that bundle under P1, with
    `transfer.fsckObjects`. A planted alternates file stops the rebuild, which reports it. The owner removes it from
    the kept copy and runs again; it is never followed.
  - `info/exclude` and the files under `brunna/` are copied by opening without following links, regular files only,
    with a size cap.
  - **Linked worktrees.** `worktree add --no-checkout` at an existing path fails (measured). So the broker writes the
    admin dir (`HEAD`, `commondir` = `../..`, `gitdir`), then `worktree repair` checks it. Measured: repair, then
    `read-tree` of the branch, left the worktree with its uncommitted file intact.
  - **The order:** refuse while a session is open; stop the project's services and jobs; render the fence for every
    writer; rebuild; start them again.
  - `git-broker restore <project> --at <time>` implies switching the project off, and runs the scan afterwards.
- **S3, pushes as the owner.** A push to GitHub starts Actions with the repo's secrets, on any branch or tag push. So:
  - **Sessions only.** Services and jobs push only through `merge-branch`'s `push_on_merge`, as today.
  - **Branches only, never tags, never the default branch.** Unless the registry says otherwise; the default branch is
    `merge-branch`'s.
  - **A push that changes `.github/workflows/**`** (the diff between the destination's current commit and the pushed
    one) is refused unless the registry allows it.
  - **The broker computes the destination itself.**
    - It pushes to the registry's **URL**, not a remote name, with explicit `<src>:<dst>` refspecs. So `pushurl`,
      `remote.*.push` and `branch.*.merge` in the repo's config never apply.
    - Refused: `--delete`, `:<ref>`, `--tags`, `--follow-tags`, `--mirror`, `--prune`, `--all`, a `+` refspec.
      `--force-with-lease` is allowed only on the project's own non-default branches.
  - The config allowlist drops `remote.*.pushurl`, `remote.*.push` and `branch.*.merge` naming a protected ref.

  Question 1 below.
- **S4, the platform's hooks stay for the owner's own git.** The commit gate's and `commits: conventional`'s hooks in
  `.git/hooks` are kept, written by the platform as today, so the owner's terminal commits still go through them. The
  broker's `-c core.hooksPath=<forwarder folder>` overrides them only for broker git.
- **S5, the socket rule is scoped to the broker's folder.** Measured (probe F):
  - "deny every outbound unix socket, allow its own" also cut a service's unrelated socket (a local database);
  - `(deny network-outbound (remote unix-socket (subpath <broker folder>)))` plus the allow for its own socket kept
    the database socket, refused project B's socket, and allowed its own.
- **S6, nested projects and tool worktrees.**
  - **Nested or overlapping projects.** A project whose nonce folder (`<workspace>/.hub-run/git/`) lies inside
    another project's write roots isn't served. The deepest root claims a folder, as `test-runner.claimant` does,
    so the outer project can't prove the inner one.
  - **Codex app worktrees** (under the user's Codex home, outside the project's folders). By the principle, git in a
    normal Codex app worktree must work, not fail. The design: such a worktree is served when all of these hold:
    - its gitfile leads to an admin dir inside a common dir the project owns, and that admin dir's `gitdir` leads back;
    - no other project's write roots contain the worktree;
    - its nonce folder is the worktree's own `.hub-run/git/`, listed in the repo's `info/exclude` by the platform.

    Identity is then "can write that worktree", which only the session working in it can. The fence there comes from
    Codex's rendered profile, whose writable root that worktree is. Unmeasured: whether the Codex app's sandbox
    writes the worktree only, and where it puts the worktree. Question 3.
- **S7, hook tools inside a commit.**
  - **lint-staged and the pre-commit framework** run `git stash` and `git add` inside the commit's own hook, with
    `GIT_INDEX_FILE` set by git to the commit's in-flight index (`index.lock` or a `next-index-*.lock`).
    - The forwarder gives the hook's environment a token for that commit.
    - The wrapper forwards a call carrying the token, with its `GIT_INDEX_FILE`.
    - The broker accepts that variable only when it names exactly the in-flight index of the commit the token belongs
      to, and runs the call under P1 (`add`), or split (`stash`).
    - Any other `GIT_INDEX_FILE` stays "in place".

    Unmeasured.
  - **The pre-commit framework's own repos** (`git init`, `remote add`, `fetch`, `checkout` in its cache).
    - The platform sets `PRE_COMMIT_HOME` (with the other tool caches in `policy.cache_env`) to a per-project cache
      folder outside every `.git`.
    - The broker accepts `init` there as a recorded scratch root: https URLs only, fetched under P1, checked out by P2.
    - The owner never runs git in it.

    Unmeasured.
  - **The project's own hooks** run through the forwarder in the plain project sandbox when the registry declares a
    tracked hooks folder (the old question 4, settled).
- **S8, a partial checkout fails the call.** A checkout that couldn't write a file exits 0, with only an "unable to
  create file" message (measured: the writer profile's refused `x/HEAD`). The split's own check (`diff-files --quiet`
  on the temp index after P2) turns any such result into a failure, and no ref or index moves. Measured: 40 of 40
  partial checkouts under the race were refused, and 40 of 40 completed without it.

### Nits

- **N1.** Every broker fetch, bundle fetch included, runs with `transfer.fsckObjects=true`. Measured: a crafted tree
  with a `.git` entry was accepted by a plain fetch and refused with it ("hasDotgit"). `hash-object --literally` is
  refused.
- **N2.** The check after a stop reads only `rebase-merge/`. The sequencer that `cherry-pick` and `revert` use refuses
  a todo holding an `exec` line, measured twice: "cannot cherry-pick during a revert", nothing ran. `git am`'s
  `rebase-apply/` holds no commands.
- **N3.** `core.hooksPath` and `core.fsmonitor` stay on the command line (`-c`), where no config file can override
  them. They come off the list of what the broker's global config holds.
- **N4.** `.git/brunna/` stays writable by the project: the outbox, the test runner's store of passes, the locks. So a
  pass recorded there, and the commit gate's verdicts built on it, are the project's word about itself, **not a
  boundary**. The boundary is that the project's code never runs as the owner (r2 B3 of the fence doc) and that its
  git dir is written only by git. `merge-branch` re-runs the tiers when a recorded pass can't be trusted. A
  switched-on project's records count only for the project's own convenience.

### Decided in the design (were owner questions)

- **Other URLs** (old question 2). https only, fetched under P1 (the project's network, no credentials), checked out by
  P2. A path is read under the project's own profile into a bundle. `ext::`, `file://` outside the project's reach,
  and ssh are refused.
- **Scratch repos** (old question 3). Made only by the broker, in the test runner's per-run temp folder, the project's
  own folders, and its pre-commit cache. Recorded per project, and dropped with their folder. `init --bare`,
  `clone --bare`, `clone --mirror` and `--separate-git-dir` are refused (a bare repo is a git-dir shape the owner's git
  would enter).
- **Interactive git** (old question 7). No pty relay. The editor callback runs a caller's editor on its own side
  (order step 8). `add -p` and kin are refused, with the `git apply --cached` way said.
- **Drivers** (old question 10). A driver named per project in the registry runs **through the forwarder in the plain
  project sandbox**, never inside P1 or P2's git: the filter's content is streamed to the broker and back. git-lfs's
  long-running `process` protocol is relayed the same way. Unmeasured (no git-lfs here).
- **`safe.bareRepository`** (the fence doc's question 2). Answered: set by the owner 11-14, now a checked precondition.

### Open questions for the owner (r2: replaces the list above)

1. **Pushing with your credentials** (S3). **Recommended:**
   - sessions only, to the project's own non-default branches;
   - no tags;
   - no change to `.github/workflows/**` unless the registry allows it;
   - `--force-with-lease` allowed there, any other force refused;
   - services and jobs only through `push_on_merge`.
2. **Signing** (unchanged). **Recommended:** not through the broker. Your key isn't used on a project's request.
3. **Codex app worktrees** (S6). **Recommended:** serve them under the conditions in S6, once a measurement shows the
   app's sandbox writes only that worktree. Until then, git there says plainly that it can't run, and why.
4. **Submodules** (unchanged). **Recommended:** none at first.
5. **Switching on** (unchanged). **Recommended:** you flip it per project. The rebuild runs then, with nothing open and
   the project's services stopped.

### Order of work, revised

Step 2 now builds the split (P1/P2, the next-index rename, the check after materialising), with the composed operations
in the B1 table. It does not build a single writer profile. Every composed operation gets the race probe (B/C) and the
B2 probes (a HEAD path through the broker; a renamed folder holding HEAD, with and without the precondition) as
tests, plus the S1 ref probes, the S2 rebuild probes (fsmonitor, alternates, worktree repair) and S5's socket probe.
Doctor's precondition check lands with step 1.

## r3 (11-14), after the second blind review

A second cold review of r2 found that the split held against everything it tried. It found one blocking point (B-1),
eight should-fix items (S-a to S-h) and a nit. Its probes were re-run here, and the measurements below were added (git
2.50.1, the real `service_profile` plus the candidate rules). Where r3 and anything above disagree, r3 holds.

### B-1: the owner's checkout race (this exists today, with or without the broker)

**The finding** (re-run):
- A fenced project process loops, swapping a tracked folder `d/` for a symlink to a folder it can't write itself. The
  stand-in here is a fake home folder, and the project's direct write there was refused.
- The owner's plain `git switch` wrote **2,925** of the tree's files into that folder in the first round. That
  included overwriting a file already there (`a2990`, now "planted 2990").
- `git worktree add`, which is how an agent tool's worktree mode makes a checkout as the user, wrote **2,920** in the
  first round.
- The review also measured `checkout -f`, and found that `checkout.workers` and `core.symlinks=false` don't help.

Aimed at `~` or `~/Library/LaunchAgents`, this is arbitrary writes as the owner, so code runs as the owner at the next
login. No owner action is needed: an agent's own tool makes worktrees as the user while the session's commands run.

**The residual, plainly** (also in "What stays residual" above): during any unsandboxed checkout (the owner's
terminal, editor or git app, or an agent tool's worktree mode), while any process of the project runs (a session's
command, a service, a job), the project can make that checkout write its files anywhere the owner can write.

**A measured partial mitigation: no symlink creation in the workspace.**
- The Seatbelt rule is `(deny file-write-create (require-all (subpath <workspace>) (vnode-type SYMLINK)))`.
- **Refused:** `ln -s` in the workspace; a link made elsewhere and renamed into the workspace; a link renamed onto
  `d`. A folder can't be hard-linked, so the swap needs a link.
- **The race with the rule in the attacker's profile:** 40 rounds, nothing written into the fake home, and the
  existing file intact.
- **What it breaks:** `python3 -m venv` and `uv venv` (both link the interpreter), and npm's `node_modules/.bin` and
  `file:` dependencies (npm exited 255).
- **Carve-outs.** The rule allows link creation inside `<workspace>/.venv/` and inside any `node_modules/` folder; the
  folder entries themselves stay covered.
  - With them, `python3 -m venv .venv`, `uv venv .venv` and `npm install` of a `file:` package with a `bin` worked.
  - A venv elsewhere (`venv2`) was still refused.
  - **A link made inside a carve-out can't be renamed onto `d`** (refused). The rename's destination counts as a link
    creation outside the carve-out. **But a folder holding a link can** (the cold review of the build, 11-14): see "B-1
    as built, after its cold review". The rule was removed on 11-15 (the last section).
  - **The broker refuses tracked paths at or under a carve-out name** (`.venv`, `node_modules`), so no checkout ever
    writes into a folder where links may exist.
  - More carve-outs (other languages' tool folders) are added one at a time with that same refusal, from the refusal
    log.
- **P2 needs an allowance for tracked symlinks.** Under the rule, P2's checkout of a tracked link failed ("unable to
  create symlink"). The allowance is computed per request: exactly the paths where this operation writes a tracked
  link (`(literal <path>)` with the link type). Measured: with the allowance for `tl` only, `tl` was made and the other
  tracked link was still refused.
  - The allowance is P2's alone. P2 runs only git, under the exec guard (r3 S-f), and only while the broker holds the
    index lock (S-e).
  - The broker also refuses, at commit time, tracked links whose target is absolute or leaves the worktree.
- **Coverage: services and jobs only.** Only the platform renders their Seatbelt profile. The agents' own sandboxes
  can't say it, as far as their binaries show (read, not run):
  - **Claude Code:** its sandbox settings take paths only (`filesystem` allow and deny for read and write, `network`,
    unix sockets, `excludedCommands`). The Seatbelt profile it generates uses `vnode-type` only for directory metadata
    reads and `/dev/null`. There is no symlink rule and no setting that makes one.
  - **Codex 0.167:** its permission profiles take filesystem read, write and deny by path or glob, plus network. Its
    Seatbelt generator uses `vnode-type DIRECTORY` only, to pin folders against removal. No symlink rule.

    There was nothing to measure without a setting to try.

  So a session's own commands (the commonest project process) stay able to swap.
- **Claude Code has a `WorktreeCreate` hook** that replaces its git worktree creation: "for another version-control
  system"; the hook prints the path it made. So the platform can make Claude's worktrees itself, through the broker
  (P1 the admin dir, P2 the checkout under the symlink rule's allowance). The Codex CLI binary shows managed worktrees
  in a "configured pool" and no such hook. The Codex app wasn't inspected.

### B-1: the options (the owner's decision)

| option | what it gives | what it costs |
|---|---|---|
| **1. Accept and document** | nothing new; the status page and doctor say it plainly | while any process of a sandboxed project runs, the owner's and the agent tools' checkouts can be made to write anywhere as the owner; "confined" can't be claimed for checkouts; the principle isn't met for them |
| **2. Partial mitigation for services and jobs** (**built, then removed by the owner on 11-15**; the symlink rule, the carve-outs, P2's allowance, the broker's refusals) | services and jobs can't make a link directly in their checkouts; **they can still move in a folder holding one**, so it is friction, not a boundary (the build's cold review, 11-14) | venvs and tool folders outside the carve-outs break for services and jobs, loudly; the carve-out list needs maintaining; **sessions stay open**, so it doesn't close B-1 alone |
| **3. The platform makes worktrees for sandboxed projects** (Claude's `WorktreeCreate` hook → the broker, with P2 under the rule's allowance), and doctor says it about the owner's own checkouts | an agent tool's worktree mode stops being the no-owner-action trigger, for Claude; the owner is told when their checkout is exposed (a project process is running) | Codex has no such hook found; the owner's own checkouts are only warned about, not protected; a hook to build and maintain |
| **4. Never "confined" while any process of the project can run during a checkout** | the confined check stops overclaiming | in practice a sandboxed project's sessions are never "confined" (their commands can always run during a checkout), so D9's goal of a confined Codex session isn't reached by this design |

**Recommended:** 2 and 3 now, and 4 for sessions until a tool's own sandbox can refuse link creation in the workspace.
The platform also asks Anthropic and OpenAI for that setting, which turns 4 off runtime by runtime as each canary
passes. Until the owner decides, the principle (the top of this doc) and Codex's confined check carry the caveat
written there.

### Should-fix

- **S-a, no owner-identity step resolves a path through a folder the project can write.**
  - **`init`.** Measured: the broker checked `<dir>` (inside the project, new) and ran `git init --template=` as the
    owner, while a fenced process flipped `<dir>` between absent and a link to the fake home. **The owner's git dir
    landed in the fake home after 3 calls** (`HEAD`, `config`, `objects`, `refs`). Now:
    - the broker makes `<dir>` through no-follow directory descriptors and takes its real path from the descriptor;
    - `init` runs under a profile whose only write is `<that real path>/.git`, and the project's read rules apply;
    - a swap afterwards makes git write elsewhere, which is refused.

    Not yet measured with the fix (step 2).
  - **Owner network operations** run only on the workspace's own `.git`. That entry is pinned by the fence, and no
    folder above it is project-writable. For any other repo (a worktree's admin dir, a scratch repo), the broker
    fetches into a broker-owned bare repo outside every project folder, and P1 fetches from there through a bundle.
  - **Gitfiles** (worktrees, the rebuild) are written by the broker through no-follow directory descriptors.
  - **P2 makes the temp index copy** into its own temp folder. The broker never writes a temp path a project could
    have pre-made as a link.
  - **The hook forwarder sends contents, not paths.** For the commit gate, it sends the in-flight index's bytes. The
    broker writes them into its own private folder (`hubconf.private_tmp()`) and runs the test from there.
  - **Scratch repos** are recorded by real path plus device and inode of their `.git`. A moved or replaced repo isn't
    served.
  - **The rebuild's worktree repair.** Measured: an old admin dir's `gitdir` aimed at the fake home made the owner's
    `worktree repair` write a gitfile into the fake home, and `worktree list` then listed it as a worktree. Now:
    - worktree paths come only from the registry or the platform's records (the tool worktree folders under the
      workspace, walked without following links), never from the old admin dir;
    - repair runs under a profile that may write only that worktree's `.git` and its admin dir.
- **S-b, P1's and P2's reads are exactly the project's own read rules.** Measured with the review's probe:
  - with P1 built on the project's profile, four reads were refused and nothing of project B's entered the objects:
    `hash-object -w <B's file>`, the same through a folder link, `commit -F <B's file>`, `apply --cached <B's patch>`;
  - with a git-dir writer that had no read denies, each of the four put B's secret into the objects;
  - `add` through a folder link was refused by git itself ("beyond a symbolic link") either way;
  - a hard link of B's file into the project's folder was refused;
  - an https `ls-remote` worked under the project's profile with the exec guard (fetches from https under P1 are
    fine).

  The four become tests. **There is never a profile with the git-dir write and no read rules.**
- **S-c, the self-check after P2.** Measured: with an unrelated local change in `a` (git's own `switch` carries it),
  `diff-files --quiet` on the temp index failed the call. By then P2 had already rewritten `b`, HEAD stayed, status
  showed both changed, and a retry was refused ("b not uptodate"). Now:
  - the check covers only the paths this operation changes (`diff-tree` old → new, plus conflict paths), compared with
    the dirty set taken before the operation;
  - on failure, P2 puts back what it wrote: `read-tree -m -u <new> <old>` on its temp index, for those paths only.

  Not yet measured with the fix.
- **S-d, pushes.**
  - **Services and jobs can't be told from sessions by the nonce**, since both can write the project's folder. So they
    get **their own socket**: their Seatbelt profile allows only it, and the broker refuses pushes on it. Sessions use
    the session socket. Codex sessions reach any socket, but a service can't reach the session socket.
  - **`push_on_merge: true`:** `merge-branch` runs in the session, so its push reaches the broker like any session's
    push. Allowing it means **any session of that project can push the default branch**: its checks run in the session
    and can be skipped.
  - **The CI rule is widened to `.github/**`.**
  - Question 1 says what a push means: **every push runs this project's code in CI, with whatever secrets your
    workflows give it.**
- **S-e, locking.** The broker takes `.git/index.lock` (created exclusively, as git does) at step 1 and holds it to
  step 4. P1 computes the next index into it, and step 4 renames it over `index`, which is how git commits an index.
  So the owner's concurrent git waits or fails as with two terminals. Worktree-writing operations run one at a time
  per worktree.
- **S-f, the composed set is the allowlist.**
  - There is never a combined profile: P1 writes only the git dir, and P2 only the worktree.
  - The allowlist of forwarded operations is exactly the composed set. Everything else is refused, with its reason.
  - **In place** (real git in the project's sandbox; they write no git dir): `clean`, `archive` (local, to stdout),
    `check-ignore`, `check-attr`, `shortlog`, `diff-tree`, beside the read forms above.
  - The check after a stop aborts by composition (fixed above).
  - **Compositions planned for the everyday operations:**
    - `--abort` (rebase, cherry-pick, revert, am): P1 puts the refs back and sets the index to that tree, removing the
      state folder; P2 resets the worktree.
    - `merge --abort`: like `reset --merge`; P2 does `read-tree -m -u` from the current index to HEAD, so unrelated
      local changes stay.
    - `--continue`: P1 commits the current index with the saved message, then the next step. The state is written in
      git's own format with no `exec` lines, so the owner's own git can continue it too.
    - `--skip`: P1 drops the step, P2 resets to HEAD.
    - `restore --source <rev> <path>` and `checkout <rev> -- <path>`: P1 sets the next index for those paths
      (checkout only); P2 runs `checkout-index` from a temp index holding `<rev>`'s entries.
    - `stash apply`: as pop, without the drop.
    - `merge --squash`: the merged tree into P1's next index, no commit, `SQUASH_MSG`; P2 materialises.
    - `am`: each patch through `apply --cached` into P1's next index plus `commit-tree`; P2 materialises. A 3-way `am`
      is refused at first.

    Each gets the race probe and the S-c check as tests.
- **S-g, Codex app worktrees.** They sit under the user's Codex home. Every sandbox denies that folder, because it
  holds every conversation and the login. Serving one means carving that worktree out of that folder for the project's
  sandboxes. That is the trade in question 3. The Codex CLI's managed worktrees have a "configured pool"; if it can be
  placed inside the project, the carve-out isn't needed. To check.
- **S-h, nested projects** aren't served, unless every rendering of the outer project (Seatbelt, Claude, Codex) denies
  writes into the inner one. The review measured the outer project writing the inner one's folder by default.

### Nit

The hook forwarder runs under `python -I`, with every `PYTHON*` variable stripped, or as a compiled helper. Nothing
from the project's environment shapes the program the exec guard lets run.

### Open questions for the owner (r3: replaces both lists above)

1. **B-1's options.** **Recommended:** 2 and 3 now; 4 for sessions until a tool's own sandbox can refuse link
   creation in the workspace, and the platform asks Anthropic and OpenAI for that setting.
2. **Pushing with your credentials.** Every push runs this project's code in CI, with whatever secrets your workflows
   give it. **Recommended:**
   - sessions only (a separate socket for services and jobs, where push is refused);
   - the project's own non-default branches; no tags;
   - nothing under `.github/**` unless the registry allows it;
   - `--force-with-lease` there, any other force refused.

   Keep `push_on_merge` off for sandboxed projects: with it on, any session of the project can push the default branch.
3. **Signing.** **Recommended:** not through the broker. Your key is never used on a project's request.
4. **Codex app worktrees.** Serving one means carving it out of your Codex home, which every sandbox denies because it
   holds every conversation and your login. **Recommended:** don't carve. Git in such a worktree of a sandboxed project
   says why it can't run, and points to a worktree inside the project (Claude's mode, or the Codex CLI's pool if it can
   be placed there). Revisit once Codex can keep worktrees in the project.
5. **Submodules.** **Recommended:** none at first.
6. **Switching on.** **Recommended:** you flip it per project. The rebuild runs then, with nothing open and the
   project's services stopped.

### Order of work, revised again

- **Step 1** gains the symlink rule for services and jobs, with the carve-outs, behind the per-project switch (if
  option 2 is chosen), and doctor's B-1 row.
- **Step 2** gains:
  - S-a's real-path and descriptor discipline, with the `init` race and the repair probe as tests;
  - S-b's four read probes; S-c's dirty-set check and its rollback; S-e's lock;
  - S-f's compositions;
  - P2's per-request link allowance.
- **Step 4** gains Claude's `WorktreeCreate` hook (if option 3 is chosen), with the owner race probe run against a
  worktree made through it.

### B-1 as built (11-14): mitigations 2 and 3

**The owner's decision (11-14):** "Yes, build 2+3", for B-1, independently of the broker (which isn't built). Both are
built for every sandboxed project, with no switch. Option 4 (sessions never "confined") and question 4 (Codex app
worktrees) are still open. Until they are decided, the caveats on the principle and on Codex's confined check stand.

**Mitigation 2: a sandboxed project's services and jobs can't make a symbolic link directly in their checkouts.**
Withdrawn as a protection by the build's cold review: a folder holding a link can still be moved in (next section).
- **The port.** `policy.links` is neutral:
  - the roots are the workspace and the runtime folder (a deploy's `git pull` there is a checkout too);
  - the tool folders `LINK_FOLDERS` may hold links: `.venv/` at a root's top, and `node_modules/` at any depth, inside
    the folder only, never the folder's own entry;
  - so may the platform's own test runs (`.brunna/test/`, both spellings), where the test runner checks out tracked
    links and tests make links in their temp folder;
  - so may the tool caches `cache_env` names (`.git/brunna/cache/`, both spellings), which no checkout writes;
  - `allow` lists exact paths one platform job may link.
- **The Seatbelt rendering.** `seatbelt.link_rules` sits in the isolation both profile kinds share. That covers
  `sandboxed-run` (services, command jobs, the test runner's wrap, the platform's git work run as the project) and
  cap-run. It is placed before the control-file rules, so those still win. An allowance outside the roots is dropped.
  The guarantee is `links-blocked`, probed by `tests/test_sandboxed_services.py`'s Conformance.
- **Linux** doesn't declare it, and doctor says so (a warning row: "the platform doesn't refuse links on this OS").
  Contrary to the r3 assumption, Landlock does have a make-symlink right. But it is granted per folder that exists when
  the rules are made, so a `node_modules` or `.venv` made later would get no links. Unmeasured, and not built.
- **Exact allowances, for the platform's own links made as the project:**
  - `worktree-memory.sh` (`project_git.py run-as --allow-link`): a worktree's `.agent-memory` link and the rules-file
    links;
  - the worktree maker below: each tracked link of the checkout.
- **Carve-outs, measured before adding any:**
  - **uv's cache needs one.** With the caches where `policy.cache_env` puts them, `uv pip install six` and `uv sync`
    failed under the rule: uv links each wheel to its unpacked archive in the cache. `uv python install 3.12` puts
    links in `uv-python`. With `.git/brunna/cache/` carved out, all three worked. (`uv venv` alone made no link in the
    cache: that first measurement was too narrow.);
  - a pnpm store in the workspace held no links (its links are in `node_modules`);
  - cargo's `target/` couldn't be measured: in the sandbox rustup tries to download a toolchain and can't reach the
    Keychain to check certificates;
  - tox and pdm (`.tox`, `__pypackages__`) aren't installed here.

  Only the cache folder was added. A tool that needs another fails loudly, and gets a folder added after it is measured.
- **Before it goes live on a machine,** list each sandboxed project's declared services and jobs and what they run,
  and look for link-making outside the carve-outs (`ln -s`, `symlink`, a venv outside `.venv`). The deployment this was
  built on was checked so, read only; what was found is in the session's report, not here.

**Mitigation 3: Claude Code's worktrees in a sandboxed project are made by the platform, as the project.**
- **The contract**, read from Claude Code's binary (2.1.x, not run):
  - a `WorktreeCreate` hook replaces its own git worktree creation;
  - its input is the common fields plus `name`;
  - the path is read from the last line of stdout (a relative one against the session's folder);
  - a non-zero exit or no path fails the worktree;
  - `WorktreeRemove` (`worktree_path`) replaces its removal.
- **What renders the hooks.** `render-project-settings` writes both hooks into every sandboxed project's settings
  (`runtime_claude.platform_hooks`). Each hook runs `hub-event --runtime claude worktree-make|worktree-drop`, ending in
  `exit 1` and never in `|| true`: if the platform can't make the worktree, it isn't made, and never as the user.
- **The new port.** `worktree_maker` is an optional port of `runtime_ports`: `worktree_request`, `worktree_location`,
  `worktree_reply`, `makes_worktrees`.
- **How the worktree is made.** `session_worktree.make` runs `project-git-job.py session-worktree` as the project,
  through `project_git`, inside its sandbox:
  - the place is `<workspace>/.claude/worktrees/<name>`, on branch `worktree-<name>` (new from HEAD, or the existing
    one);
  - the steps are `worktree add --no-checkout`, `reset`, then `checkout-index`;
  - the tracked links are allowed by exact path, only relative ones without `..` under the new worktree (the list is
    the project's own word, read from its repo);
  - a checkout that fails takes the worktree and its new branch back, so the same name can be made again;
  - tracked files the sandbox may not write (control names, a runtime's own folder) are left out as skip-worktree, so
    git doesn't show them as deleted, and the hook says so on stderr.

  A swap during that checkout can only redirect writes to places the project could already write.
- **What changes:** a sandboxed project that tracks files under control names (skills folders, say) gets Claude
  worktrees without them (left out). Doctor already lists such files. The hooks carry a 30-minute timeout, past the
  checkout job's own.
- **Going live:** the hooks reach every sandboxed project's settings at the next render after the merge (every 15
  minutes). From then on, Claude's worktree mode there goes through the platform, and fails closed if it can't. So the
  real-Claude check below comes before `merge-branch`.
- **The existing worktree path, checked.** For a sandboxed project, `worktree-memory.sh` already runs its git and
  links as the project (`project_git.py run-as`), and `render-project-settings --worktree` writes the worktree's
  settings without following links. The remaining owner-run checkouts in a sandboxed project's folder are Claude's own
  (now handed over), the Codex app's and Codex CLI's managed worktrees (left as they are: question 4), and the owner's
  own tools. `propose` is off for sandboxed projects, and its copy is outside the workspace.

**Doctor:**
- one row, a warning either way: services and jobs can't make a link directly but can move in a folder that holds one,
  "friction, not a boundary" (macOS), or the platform doesn't refuse links on this OS (Linux);
- per sandboxed project, a warning: while its programs run, a checkout the owner makes in its folder (terminal,
  editor, git apps, the Codex app's worktrees) can be made to write its files anywhere the owner can write; plus which
  agents' worktrees the platform makes there (read from the project's settings);
- per project, files tracked under a tool folder (a carve-out a checkout of the owner's could still be redirected
  through).

**Tests** (`tests/test_link_fence.py`, and the Conformance probe):
- the port and its rendering; the order before the control rules; Seatbelt declares the guarantee and Landlock
  doesn't;
- under Seatbelt:
  - refused: a link in the workspace or runtime folder, one moved in from another writable folder, one made in a tool
    folder and renamed onto a tracked folder's place, a tool folder that is itself a link;
  - allowed: links inside `node_modules` (nested too), `.venv` (top only) and a test run;
  - an exact allowance; the positive control without the rule;
  - venv, `uv venv` and npm's `.bin` links still work;
- **the owner race** (the review's `owner_race2`, the attacker under the rule): nothing written outside, the file there
  intact, the link never made. The positive control here only shows the link can be made without the rule; the race
  landing without it (~2,900 files in the first round) was measured in scratch, not in the test;
- `--allow-link` end to end through `sandboxed-run` (the Conformance probe), and `project_git.py run-as`'s parsing;
- the doctor rows (macOS, Linux, a tracked file in a tool folder);
- the hook contract (request, location, reply, `makes_worktrees`, the commands fail closed and are the platform's);
- `hub-event` exit codes and stdout;
- a worktree made through the hook under the real Seatbelt profile: made as the project, the tracked link present, a
  control file left out as skip-worktree, status clean, removed again, nothing run for an unsandboxed project or a bad
  name;
- a race against the hook path writing nothing outside, its attacker under no link rule (as a session's own command
  would be);
- a failed make leaves no worktree or branch behind; tracked-link paths outside the new worktree are dropped.

**Needs a real Claude run** (the platform's own tests can't start Claude; listed for the owner or the coordinator):
1. In a sandboxed project, `claude --worktree <name>` (and the `EnterWorktree` tool, and a subagent with
   `isolation: worktree`) runs the `WorktreeCreate` hook from the project's `.claude/settings.local.json`, opens the
   session in the path it printed, and makes no worktree with its own git. To check: no `git worktree add` from
   Claude's process, the branch `worktree-<name>`, `hub-event.log`'s `worktree-make` line.
2. On exit, choosing to remove the worktree runs `WorktreeRemove`, and the folder is gone.
3. A hook that fails (a name the platform refuses, say) shows Claude's "WorktreeCreate hook failed" and makes no
   worktree.
4. Whether a project's local settings are trusted for this hook in a fresh folder (the binary mentions "workspace not
   trusted"), and that `CLAUDE_CODE_RESTRICT_PERSONAL_CONFIG` doesn't apply to project-level hooks.

### B-1 as built, after its cold review (11-14)

A cold review of the build found that mitigation 3 holds, and that mitigation 2 is bypassed (blocking). Where this
section and the ones above disagree, this one holds.

**Mitigation 2 is friction, not a boundary.**
- **The bypass:** `mv d d.x; mv X d`, where `X/sub` is a link. The link can be made in a tool folder (`node_modules`),
  in the temp area, or earlier by a session, whose own commands no rule covers. Seatbelt checks a folder's rename as a
  directory's creation, which mkdir also is, so the link rule never sees it. The review's owner races, run under the
  rule, wrote 660 to 717 files outside the project and overwrote an existing file there.
- **Is there a direct rule? Measured here:**
  - denying directory creation in the roots (`file-write-create` with `vnode-type DIRECTORY`) refuses the moved-in
    folder, and mkdir too: unusable;
  - denying a directory's removal outside the roots (a rename's source) refuses the folder staged in the temp area,
    and `rmdir` there too; it leaves a folder staged inside the roots (in `node_modules`, or by a session) free to move;
  - no Seatbelt filter was found that tells a folder's rename from mkdir.
- **So the claim is withdrawn everywhere.** The guarantee's text (`isolation.py`), `seatbelt.link_rules`'s docstring,
  doctor's row (now a warning) and this doc all say: the rule refuses making a link directly in the workspace, not
  moving in a folder that holds one. **B-1 stays open for services and jobs too.**
- **The code stays until the owner decides whether to keep it.** A test (`test_link_fence`, "the limit") asserts that
  the folder's rename lands. It fails the day the limit is gone, so the doc can be changed then.

**Mitigation 3 holds; its should-fix items, built:**
1. **The tracked links come from the branch that is checked out.** A new op, `worktree-plan`, lists them from
   `refs/heads/<branch>` when that branch exists, else HEAD, in the same call that says whether it exists. The review
   reproduced "unable to create symlink … Operation not permitted" when they came from HEAD.
2. **Timeouts, and nothing left behind.**
   - Claude Code's default hook timeout reads as 600 s in its binary. The plan (60 s), the job (360 s) and the undo
     (60 s), plus a margin, make `HOOK_TIMEOUT_S` = 540 s, which is the hooks' `timeout`.
   - A make that doesn't finish is recorded in the platform's state (`.state/session-worktree/<project>/`) before the
     job starts. A failure or the job's own timeout undoes it at once (`session-worktree-undo`, as the project: the
     worktree forced out, pruned, and the branch deleted only if this make created it).
   - A hook killed by the tool leaves the record. The next make of that name undoes it first. A folder no record names
     is never undone.
3. **The hook-path race test** now runs its attacker under no link rule, against half the names. It asserts that
   nothing is written outside and that at least one make went through while the attacker ran.

**Nits, built:**
- **Names with `/`,** as `EnterWorktree` takes them. Each segment is `[A-Za-z0-9._-]`, with no `..` and no leading dot,
  at most 100 characters in all. The adapter maps them as Claude Code's own worktree mode does (read from the binary):
  `/` becomes `+` in the folder and the branch (`feat/x` → `.claude/worktrees/feat+x`, `worktree-feat+x`).
- **Claude Code's post-create steps** (read from its binary, to be confirmed by a real run):
  - With the hook, every worktree path takes "Created hook-based worktree" / "Using worktree via hook". This covers
    `--worktree`, `EnterWorktree` and agent isolation.
  - It refuses a hook path with dot segments, or one with a link in a component below the repo root.
  - It checks that the path is a folder. For an agent worktree it runs its own `git rev-parse HEAD` there (a read).
  - It does **not** run the git path's setup:
    - the `.worktreeinclude` copy;
    - the `settings.local.json` copy;
    - "Configured worktree to use hooks from main repository" (which sets the worktree's hooks path);
    - `symlinkDirectories`;
    - `sparsePaths`.

    Those run only in the branch where its own git makes the worktree. A sandboxed project's worktree settings are
    written by the platform when it makes the worktree (`session_worktree.make` → `render-project-settings`
    `render_worktree`, as the platform, before the tool gets the path; a make whose settings can't be written is taken
    back, 11-18), and again by `render-project-settings --worktree` at session start (`worktree-memory.sh`). Before
    11-18 only the latter wrote them, a user-level hook the owner may not have installed and that goes on when it fails.
    Measured 11-18 (2.1.327, `claude -p` only): a session in a linked worktree with no settings file of its own applies
    the main checkout's `.claude/settings.local.json` (its hooks ran with the worktree as their folder, its `env`
    reached them), for a worktree inside the main checkout and one outside it alike. Interactive and desktop sessions
    are unmeasured.

**To look for in the real Claude run** (Claude's debug log, `claude --debug` or `~/.claude/debug/`, and `git worktree
list`):
- "Created hook-based worktree at: <ws>/.claude/worktrees/<name>" (or "Using worktree via hook" for
  `--worktree --tmux`);
- the absence of all of these:
  - "Created worktree:";
  - "Copied settings.local.json to worktree";
  - "Copied N files from .worktreeinclude";
  - "Configured worktree to use hooks from main repository";
  - "Symlinked … from main repository to worktree";
- `hub-event.log`: a `worktree-make` line with the project, and on removal `worktree-drop`;
- for a name with `/`: the folder `a+b` and the branch `worktree-a+b`;
- no `.state/session-worktree/<project>/*.json` left after a successful make;
- whether the hook's own `timeout` (540) is honoured: a slow checkout past 10 minutes is cut either way.

### B-1: mitigation 2 removed (11-15)

**The owner's decision (11-15):** remove mitigation 2, the link rule for sandboxed projects' services and jobs; keep
mitigation 3.

**Why:** the build's cold review showed it isn't a boundary. A folder holding a link can be moved onto a tracked
folder's place, because Seatbelt checks that rename as a directory's creation, the same check as mkdir. No direct rule
was found that closes this without refusing mkdir or rmdir (measured, previous section). A rule that only adds friction
costs every sandboxed project its links outside the carve-outs, and a carve-out list to maintain, while protecting
nothing.

**What went:**
- the policy port `policy.links` and its carve-outs (`.venv/`, `node_modules/`, the test runs, the tool caches);
- Seatbelt's `link_rules` and the `links-blocked` guarantee, with its Conformance probe;
- `--allow-link` (`sandboxed-run`, `isolation.wrap`, `project_git.py run-as`) and its use in `worktree-memory.sh`;
- the link allowances in mitigation 3's job: with nothing refusing links, the worktree job checks tracked links out as
  git does. `worktree-plan` now says only whether the branch exists, for the undo;
- doctor's machine row about links, and its row about files tracked in tool folders.

**What stays:**
- Mitigation 3 whole: the hooks, `session_worktree`, the record and undo, the timeouts, names with `/`.
- Doctor's per-project warning.
- The measurements above, as the record of why.

**What is true now** (`tests/test_session_worktree.py`, `B1Open`): a sandboxed project's services and jobs can put a
link at a tracked folder's place, directly or as a folder holding one. **B-1 is open for them as for sessions.** If that
test ever fails, something refuses links again, and this doc should say so.

### B-1 mitigation 3: the drop, after the real check (11-15)

**The real check** (a sandboxed project on this machine, 11-15, on main after the merge):
- `claude -p --worktree <name>` ran the platform's `WorktreeCreate` hook. The session ran in
  `.claude/worktrees/<name>` on `worktree-<name>`, and Claude made no worktree of its own.
- **The drop failed.** Git's `worktree remove`, run as the project, unregistered the worktree, then couldn't delete
  its folder. In it were the platform's settings (`.claude/settings.local.json`, written at session start) and the
  rules-file link (`CLAUDE.local.md`). Every sandbox protects those names at any depth, and protects a worktree's own
  `.claude` too. So the folder and the branch were left orphaned.

**Fixed:**
- `session_worktree.drop` first removes what the platform itself writes into a worktree, as the platform:
  - which entries: the installed runtimes' local-only files (the instructions port's `local_ignores`; for Claude Code,
    `CLAUDE.local.md` and `.claude/settings.local.json`), and their folder when that empties it;
  - how: walked down from the workspace through no-follow directory descriptors (`nofollow`), files and links only,
    never a folder's contents;
  - which worktree: only one at the tool's place, with a `.git` pointer file read the same way.
- Then the rest goes as the project (`session-worktree-remove`): everything but `.git`, bottom-up, links removed as
  links. **Only when nothing is left** is it unregistered (`worktree remove --force`), and its branch removed with
  `branch -d` (merged ones only). If anything can't be deleted, the worktree stays registered, and the call fails
  saying what is left.
- **The make's undo** clears the platform's entries the same way, then the same removal.
- **The tool's worktree folder** (`.claude/worktrees`) is made by the platform the same way before the job. The
  project's sandbox holds the tool's own folder (`protect_roots`), so a first worktree could not make it.
- **Tests** under the real Seatbelt profile, with the tool's folder and the control names held as in a real project:
  - a drop after a session start wrote the settings and the links: nothing left on disk or registered, and the link's
    target untouched;
  - a folder that can't be emptied stays registered;
  - a drop of anything not at the tool's place is refused.

**Session start writes into a hook-made worktree as the owner** (`worktree-memory.sh` → `render-project-settings
--worktree`). That write goes through `nofollow.replace` from the workspace, folder by folder without following a link.
The worktree's path is resolved first and must stay inside the workspace, so a planted link can at most move the write
to another folder of the same workspace, never outside it. The links and the rest (`.agent-memory`, the rules file)
are made as the project (`project_git.py run-as`). No other owner write was found there.

## Step 1 as built (11-15)

**The owner's decision (11-15):** the design is approved with r3's other five recommendations (questions 2–6: push
policy, signing, Codex app worktrees, submodules, switching on per project). Step 1 is the fence in the policy port and
its Seatbelt rendering, behind the switch. Claude's settings and Codex's profile stay in step 4, as the order of work
says. **No project is switched on.**

**The switch.** `enforce.git: platform` in the registry (`registry.validate_enforce`): the only value is `platform`, and
it needs `enforce.sandbox: true`. It sits under `enforce`, which is in `PLATFORM_OWNED`, so a manifest.update that
changes it is returned (tested). It is in both project schemas (a field added, the version kept). It is refused for
a project in `service_sandbox_exempt`, whose services and jobs get no sandbox at all.

**The port** (`policy.py`, neutral):
- `git_platform(doc)` is the switch.
- `git_fence(doc, roots)` is `None` unless the switch is on. Otherwise it returns:
  - `names`: `.git`, the entry and everything below it;
  - `files`: `HEAD`, any entry but a folder (r2 B2, verbatim: a folder named `HEAD` is the one exception the
    measurements give);
  - `repo_dirs`: `<root>/.git/<platform folder>` for the workspace and the runtime folder, both spellings;
  - `markers`: uv's `sdists-v*/.git` under each repo dir's `cache/uv` (where `cache_env` puts uv's cache).
- `policy()` carries it as `git_fence`.

**The Seatbelt rendering** (`seatbelt.git_fence_rules`, in `_isolation`). So it reaches every profile the platform
applies: services, command jobs, the test runner's wrap, the platform's git work done as the project
(`sandboxed-run`), and cap-run (`seatbelt.profile`). The rules are all denies, placed after the writable allow:
- no `.git` entry, nor anything below one, anywhere, except under each repo dir. The repo dir is kept out of the deny
  with `require-not (subpath …)`, never allowed back: a later allow would also reopen the control-file denies
  (`protect_denies`, `root_denies`) below it;
- no `HEAD` that isn't a folder, anywhere, and no folder named `HEAD` removed or renamed (the swap, below);
- below each repo dir, no `.git` except uv's marker, matched exactly and only as a regular file;
- the repo dir itself is never made from inside, nor removed or renamed; the platform makes it (the rebuild, step 2);
- each folder on the way to the marker's bucket can't be removed or renamed (`file-write-unlink`, as a folder), nor
  made as a link. Moving the bucket out would carry the marker with it.

With the switch off, it adds nothing at all, not even a comment.

**Paths below the `.git` are never resolved** (`seatbelt._fence_spellings`). The profile is computed on every start, and
the first build resolved every path of the fence. A link at the platform folder's unused spelling (`.git/agent-hub` →
`.`), or at its `cache/`, made where nothing fenced it, would then have put the git dir itself into the next run's
exception (the cold review of the build, 11-15; the test fails against that version). Now only the folder holding the
`.git` is resolved, and the rest is written as the policy names it. Such a link changes no rule, and a write through it
is matched in the git dir where it lands, and refused (tested, with the link made outside the fence before the run).

**The swap (the second cold review of the build, 11-15).** `renamex_np(RENAME_SWAP)` is checked with each end's
existing type. So a fenced writer made a folder `HEAD/`, swapped it with a regular file, and had a `HEAD` file anywhere.
Chained with the marker's exception (which had no type then), it built a git-dir shape and moved it onto
`.git/brunna/cache/uv/sdists-v1/.git`. The owner's git, `safe.bareRepository=explicit` included, entered it from a
folder below and ran its fsmonitor. Fixed by two rules, each of which breaks the chain alone:
- no folder named `HEAD` is removed or renamed from inside (`file-write-unlink` with `vnode-type DIRECTORY`; a swap
  is checked as that at both ends). **The cost:** a fenced writer can make a folder named `HEAD`, but can't remove or
  rename it;
- the marker's exception holds only for a regular file, so a folder or a link moved onto its name is refused.

The chain is a test: it lands without the fence, git run outside enters it with the precondition set, and under the
fence it is refused and leaves nothing.

**A missing repo dir** can't be made from inside, as a folder or as a link, under either spelling (before, a fenced
writer could make the unused spelling and then not remove it). A link made there by anything else gains nothing
(above).

**Linux.** Landlock doesn't declare the new guarantee. `isolation.NEEDS` / `unmet()` refuses a policy that carries the
fence on an adapter without it: `sandboxed-run` exits 78 before anything runs, and `exec_service` raises. So a
switched-on project's services and jobs don't run there at all, never unfenced.

**The guarantee** `git-dirs-fenced` is in `isolation.GUARANTEES` and declared by Seatbelt. The Conformance probe
switches its fixture project on wherever the adapter declares it, and checks that `.git` and a `HEAD` file can't be
made in the workspace.

**Doctor** (`doctor_git_platform`, shown when any project is sandboxed):
- the precondition, read with `git config --global --get safe.bareRepository` and never written:
  - `ok` when it is `explicit`;
  - otherwise `warn`, or `bad` once a project is switched on, with the one command that sets it;
- per switched-on project, always `bad` until the broker exists:
  - in `service_sandbox_exempt`: no sandbox, nothing fenced;
  - its services and jobs aren't run here, with the reason (the adapter can't fence, or this machine can't sandbox at
    all);
  - without the precondition: not fenced;
  - otherwise: the broker isn't built, so git's own writes from its services and jobs, and the platform's git work
    done as the project, fail; its sessions aren't fenced either. The fix is to switch it off.

  A project is never said to be fenced whole. The "run isolated" row names `git-dirs-fenced` only once a project is
  switched on.

**Measured** (`tests/test_git_dir_fence.py`, under the real service profile and the real cap-run profile, with real
git). Every refused probe also runs without the fence as its positive control, and lands there. The platform folder's
probes run under both spellings.

Refused under the fence:
- writing `.git/config`, `git config`, a hook, `info/attributes`;
- a nested `.git` (also `.GIT`, `.Git`), a gitfile;
- `git init` in the workspace and in the temp area; `git init --bare` in temp (by the `HEAD` rule);
- a folder holding `.git` built in temp and moved in (refused where it is built);
- `HEAD` as a file, folded (`head`), in temp, as a symlink, a hard link, a rename's destination, a copy, a swap with a
  folder named `HEAD` (in the workspace and in temp);
- `mv .git`;
- hard links to `.git/config` from the workspace and from the platform folder;
- a symlink in the platform folder, written through;
- the platform folder renamed or removed; a `.git` below it;
- a linked worktree's gitfile rewritten;
- `git commit`;
- uv's bucket, its `uv/` folder or its cache moved out; a `.git` elsewhere in the cache; the marker hard-linked as a
  `.git`; the marker as a folder or a link; a folder moved onto the marker's name;
- the platform folder (either spelling) made from inside, as a folder or a link; its `cache/`, `uv/` or bucket made as
  a link.

A run of all of them together left no `.git`, gitfile or `HEAD` file behind.

Still working under the fence:
- `git status` (no `index.lock` left), `log`, `diff`, and status and log in the linked worktree;
- the outbox in the platform folder, and `mkdir -p` of both spellings when they exist;
- uv's marker, under both spellings;
- a folder named `HEAD` with a file in it;
- `.gitignore`, `.gitattributes`, `.github/`;
- the test runner's export, with the index and the object folder in temp.

**The limit (a test pins it, "Limits").** A rename is checked only at its two ends. So a folder already holding a
`.git` or a `HEAD` file is moved into the workspace whole, if it was made outside every fence: by the owner, by another
project (the temp area is shared), or by a session of this project (sessions aren't fenced until step 4). The fence
keeps a fenced writer from building one; it can't stop one that exists from being moved.
- The `HEAD` shape is what the precondition is for (r2 B2).
- A nested `.git` needs every writer of the project fenced, so it is fully closed only after step 4. Even then, a
  `.git` that another project or the owner stages in the shared temp area can be moved in. That is the same exposure
  as that writer's own nested repos.

**Covered by the rule text only:** the runtime folder's repo dir. Real Seatbelt runs cover the workspace, under both
profiles.

**Live check (11-15, this machine).** Each live project's renderings were compared before and after the change: Claude
settings and env, and the Seatbelt service and cap-run profiles. All were byte-identical, and so was
`render-project-settings --report`'s output. That command already exited 1 before the change, for one project's
unrelated drift.

**What the next steps need from this one.**
- **The switch is not safe to turn on yet.** Under the fence, these all fail for a switched-on project:
  - git's own writes from its services and jobs;
  - the platform's git work done as the project (`project_git`'s write ops: `hook-write`, `hook-remove`,
    `set-origin`, `exclude`, `worktree-add`, `worktree-remove`, the memory sync's commit);
  - mitigation 3's `session_worktree` (`worktree add` as the project);
  - `worktree-memory.sh`'s git as the project;
  - the hook installer;
  - `with-lock.sh`'s lock folder, and `merge-branch`'s lock, in the git dir;
  - the test runner's object writes into the repo.

  Steps 2, 3 and 5 move these; until then nobody should switch a project on, and doctor shows a switched-on project
  red. The registry doesn't refuse the switch (except for an exempt project). Refusing it while a session is open,
  and the rebuild (which also makes the platform folder), are step 2's.
- **For the broker (step 2):**
  - `policy.git_platform` is the test for "switched on";
  - `git_fence(doc, roots)["repo_dirs"]` names the folders that stay the project's;
  - P2 (the materialiser) is exactly `service_profile` with the fence;
  - P1 (the git-dir writer) is a new profile built from `_isolation`'s reads, with the git-dir write and the denied
    names. It must not reuse the fence, and must never be a profile with the git-dir write and no read rules (r3 S-b).
- **For the runtimes (step 4):** render the same port into Claude's settings and Codex's profile, each with its canary.
  Until then doctor says sessions aren't fenced.

## Step 2 build list (11-15)

Step 2 is "the broker and the wrapper" ("Order of work" item 2, with r2's and r3's revisions). This is its build list,
in four slices. Each one can be merged and tested on its own, in this order: **a**, then **b**, then **c** and **d** in
either order (both need a and b). Nothing here is built. It changes no owner decision: where the sections above
disagree with each other or with the code, "Open points" at the end says so, and marks the ones that need the owner.

### r1 of the build list (11-15), after a blind review

A cold review of the first version found one blocking point (K1), twelve should-fix items (S1–S12 below, the
review's own numbering, not r2's S1–S8) and nits. All are folded into the slices; where this list and the slices
disagree, the slices hold.
- **K1 (blocking), P2's index copy in the shared temp area.** Every sandboxed project may write `/private/tmp` and
  `/private/var/folders`, so project B could replace A's copy between the copy and `read-tree -m -u`, and steer writes
  and deletes in A's worktree (the rollback used the same copy). Now P2's working folder is in A's own platform
  folder, which only A can write, and the broker writes the copy there through no-follow descriptors (slice b; open
  point 3). A test has a second project try the swap, with the old layout as the control.
- **S1, `init` under P1.** P1 denies `config*` and pins `objects`, `refs` and `info`, so it can't run `git init`. An
  init profile is added (slice a).
- **S2, git state that no plumbing writes.** `MERGE_HEAD`, `MERGE_MSG`, `SQUASH_MSG`, the `rebase-merge/` files, and a
  worktree's admin files (`commondir` and `gitdir` are denied to P1) are written and removed by the broker as the
  owner, through the git dir's no-follow descriptor, with content it generates (slice b; the owner's touches in the
  global constraints). `worktree repair` "only as a check" proved nothing: the broker now reads the gitfile and the
  admin `gitdir` back through descriptors and compares (slice c; open point 8).
- **S3, where bundles live.** P1 can't write the temp area, so every bundle goes out on stdout into
  `hubconf.private_tmp()` (as `project_git.sync_memory` does), and a P1 that reads one gets that single file as
  readable for that call. Never in the shared temp area (slices a, b, c, d).
- **S4, the environment of the broker's git.** It is built from scratch, never inherited (slice a), with a test that a
  canary `http.extraHeader` in the broker's own environment never reaches the server.
- **S5, the service's way to the session socket.** The deny covers `<state>/git-broker/` whole. A test checks that a
  project's own service can't reach its session socket directly, through a link, or through a hard link (slice a).
- **S6, nested projects.** The first version had the rule backwards. Now a project isn't served when another
  sandboxed project's write roots contain its nonce folder (slice a).
- **S7, scratch repos in the shared temp area** could be swapped between the check and P1's run, contrary to "What
  stays residual" (lines 561–562). Now they are served only in folders this project alone can write (slice b).
- **S8, a `HEAD` path through slice a.** `commit` and `apply --cached` are forwarded in slice a, so B2's tree check
  moves into slice a, with the `x/HEAD` probe.
- **S9, the rebuild was untestable as specified.** It now has an in-process seam for tests, a test that the command
  has no bypass, and a `--check` mode that can't write (slice c).
- **S10, the `.github/**` check and "own branches".** The pushed commit's `.github/` is compared with the default
  branch's current tip, not a merge base. "The project's own non-default branches" is defined (slice d; open point 16).
- **S11, tracked control files.** A checkout that would write a file no sandbox of the project may write (the runtime
  control files) would fail partway under P2. It is refused before anything moves (slice b).
- **S12, the race's full run.** Slice b's done criterion now includes one recorded 40-round run per worktree-writing
  operation (open point 21 keeps the question of the `full` tier).
- **Nits:**
  - the rebuild reads the old config with `O_NONBLOCK|O_NOFOLLOW`, a regular-file check and a size cap;
  - the rebuild's swap is one `renameatx_np(RENAME_SWAP)`;
  - the config op takes `config.lock` before it reads;
  - the fetch profile keeps every Unix socket denied and opens only IP;
  - `-s` / `--strategy` takes only git's built-in strategies;
  - the `HEAD` refusal says "with no project process running";
  - positive controls for the nonce aimed elsewhere, the nested project, N1's fsck refusal and the other-URL
    refusals;
  - slice d names the owned bare repos with `--git-dir` (`gitdirs.at`, `project_git.owned_git`);
  - a push is refused when `ls-remote --symref` fails or the remote has no `HEAD`;
  - the registry's remote is named: `paths.origin`, owner-only.

### What changed since r3, and what that means here

- **P2's per-request link allowance (r3, item 4 of "Step 2 gains") is dropped.** It existed only because mitigation
  2's link rule refused P2's checkout of a tracked link. That rule was removed on 11-15 ("B-1: mitigation 2 removed").
  Nothing refuses links now, so P2 checks tracked links out as git does. The rule's companions in the broker go with
  it, since they were part of option 2 (the B-1 options table: "the broker's refusals"): the refusal of tracked paths
  under `.venv` / `node_modules`, and the commit-time refusal of absolute or escaping link targets. Open point 4 asks
  about the second.
- **A folder named `HEAD` can't be removed or renamed by a fenced writer** (step 1's swap rule). P2 is the project's
  fenced profile, so an operation that would make git remove or rename such a folder can't complete under P2.
  Slice b refuses it before anything moves (below). Open point 6.
- **uv's marker exception is regular-file-only.** P2 inherits it unchanged. P1 doesn't carry the fence at all.
- **P1 is a new profile built from `seatbelt._isolation`**, so it carries every deny there: `mount_denies()`, the raw
  disk device deny (`DISK_DEVICES`), `(deny lsopen)`, the Keychain denies, the process and signal denies. Network off is
  added by P1 itself, as `seatbelt.profile()` does, since `_isolation` has no network rule. It never reuses the fence,
  and it is never a profile with git-dir write and no read rules (r3 S-b).
- **The owner's decisions (11-15, questions 2–6 of r3)** land as follows:
  - push policy: slice d;
  - no signing through the broker: slice a's allowlist and slice d;
  - Codex app worktrees not carved: slice a (a request from outside the project's folders is refused, and the
    message points to a worktree inside the project);
  - no submodules: slice a's allowlist;
  - the owner switches each project on: slice c's rebuild command, which refuses until every writer of the project is
    fenced, so in step 2 it refuses every real project.

### Global constraints (every slice)

- **Throwaway projects only.** Tests make a stand-in project in the throwaway instance `bin/testguard.py` gives a run.
  No test reads or writes a live project, the live `.state` or the instance.
- **The user's global git config is never touched.** Every "owner's git" in a probe runs with `GIT_CONFIG_GLOBAL` set
  to a temp file (holding `safe.bareRepository=explicit` where the precondition is meant to hold, nothing where its
  absence is the control) and `GIT_CONFIG_NOSYSTEM=1`. The broker's own git always has its platform-written global
  file.
- **Linux.** Landlock lacks `git-dirs-fenced`, so the broker refuses there cleanly ("not supported on this OS", exit 2,
  nothing run), through `isolation.unmet`. Every test that needs real Seatbelt skips with that reason elsewhere. The
  pure tests (allowlist parsing, profile text) run on both. `bin/linux-test` and the ubuntu CI stay green.
- **Git in a project's repo runs as the project.** Platform code never runs `git -C <workspace>` or
  `GIT_DIR=<workspace>/.git` as the owner. The broker's own steps as the owner touch only these (r1 S2):
  - repos the platform owns: its bare repo per project, its staging and build folders, named with `--git-dir`
    (`gitdirs.at`, `project_git.owned_git`), never entered with `-C`;
  - a project's git dir, through its no-follow descriptor (the one the record checks), with content the broker
    generates or copies byte for byte:
    - `config` (the config op) and `index.lock`;
    - `MERGE_HEAD`, `MERGE_MSG`, `SQUASH_MSG`, and the `rebase-merge/` files, written and removed;
    - a worktree's admin files (`HEAD`, `commondir`, `gitdir`), written and removed;
    - the rebuild's swap;
  - a project's folders, through no-follow descriptors from the workspace, only to make a new worktree's or repo's
    folder and to write gitfiles;
  - P2's working copy of the index, in the project's platform folder (r1 K1).

  Slice d follows this, which departs from the text above (open point 1).
- **No runtime syntax** in the broker, the wrapper or their tests. Claude's and Codex's renderings are step 4.
  `tests/test_runtime_boundary.py` and `tests/test_tool_agnostic.py` stay green.
- **Merge criterion, every slice: the live check.** With no project switched on, every live project's Seatbelt
  service and cap-run profiles, its Claude settings and env, `render-project-settings --report`'s output and
  `sandboxed-run`'s environment render byte-identical before and after (step 1's live check, repeated). What could
  break it, and how each is held:
  - the socket rule in `service_profile`: rendered only when `policy.git_platform(doc)`;
  - the wrapper first on `sandboxed-run`'s PATH: only when `policy.git_platform(doc)`;
  - `_isolation`'s new `temp` keyword: default `True`, the output unchanged;
  - `git` in `policy.SESSION_SUBCOMMANDS` (it changes `platform_cli()`, and so every sandboxed project's Claude
    settings): not in step 2 (step 4);
  - a new folder in `policy.cli_dirs()` or `deny_write`: none (the wrapper lives under the hub root, already denied);
  - `PRE_COMMIT_HOME` in `policy.cache_env` (r2 S7): not in step 2 (step 3);
  - `isolation.KEEP_ENV`: unchanged (the wrapper's environment rules are its own).
- **Flagged to the owner before merge:** any new service (`local.brunna.git-broker`; open point 12) and any change to
  cap-runner (none planned; open point 19).
- Refusal texts go through `i18n`, with English goldens. Code comments and messages name no local path or private name.

### Slice a: the channel and nonce, P1 and P2, the allowlists, the config op, "not switched on"

**Built:**
- **`bin/seatbelt.py`:**
  - `_isolation(..., temp=True)`: with `temp=False`, the temp area leaves the write allow. The devices stay. Existing
    callers pass nothing.
  - `exec_guard(git_paths)`: `(deny process-exec)`, then an allow for the real git, the Command Line Tools' git and
    git's exec-path, resolved when the broker starts (the prototype's set). Step 3 adds the hook forwarder.
  - `git_writer_profile(pol, git_dirs, readable)` (**P1**): the network denies of `profile()`, then
    `_isolation({**pol, "git_fence": None}, git_dirs, (), readable, temp=False)`, then P1's denied names and pins, then
    the exec guard.
    - `readable` is the project's workspace, its runtime folder and `pol["read"]`, so P1's reads are exactly the
      project's (S-b).
    - Denied names: `config*`, `commondir`, `gitdir`, `hooks/`, `info/attributes`, `modules/`, `remotes/`,
      `branches/`, `objects/info/alternates`, `objects/info/http-alternates`, each
      `worktrees/<n>/{commondir,gitdir,config.worktree}` (plus `shallow` and `info/grafts`, open point 22).
    - Pinned as entries: `objects`, `objects/info`, `refs`, `logs`, `worktrees`, `info`, the platform folder.
    - A call that reads a bundle gets that one file (in `hubconf.private_tmp()`) added to `readable`, for that call
      only (r1 S3). So P1's reads are the project's, plus at most that file.
  - `git_init_profile(pol, git_dir, readable)` (r1 S1): P1's network denies, `_isolation` the same way with the fresh
    `<real path>/.git` as its only writable folder, and the exec guard, but none of P1's denied names or pins: `git
    init` must write `config`, `objects`, `refs` and `info`. The config op then replaces the config whole.
  - `materialiser_profile(pol, dirs)` (**P2**): `service_profile(pol, dirs)` unchanged (it carries the fence), plus the
    exec guard (open point 3).
  - `fetch_profile(pol, staging_dir, readable)` (slice d): P1's rules with only the staging repo writable, and the IP
    network open. Every Unix socket stays denied, as in `profile()` (r1 nit).
  - In `service_profile`, for a switched-on project only: the socket rule in S5's measured form, with
    `(deny network-outbound (remote unix-socket (subpath <state>/git-broker)))`, the whole broker folder and every
    project's sockets in it (r1 S5), and an allow for the project's own **service** socket only.
- **`bin/policy.py`:** `git_broker(doc, name)`, `None` unless `git_platform(doc)`. Otherwise it gives the two socket
  paths, the nonce folder (`<workspace>/.hub-run/git/`) and the wrapper's folder. `policy()` carries it as
  `git_broker`.
- **`bin/sandboxed-run`:** for a switched-on project, the wrapper's folder first on PATH.
- **The wrapper:**
  - `bin/git-wrapper/git`, a POSIX sh front, and the logic in `bin/git_wrapper.py`. The folder holds only `git`. It is
    under the hub root, which every sandbox's `deny_write` already holds (open point 14).
  - Outside a sandbox (`isolation.confined_now()` false), it execs the real git with argv, environment and stdio
    unchanged.
  - Inside a sandbox, it takes one of three paths ("The wrapper"): in place, forwarded, or refused (exit 2, "can't be
    done here (why); nothing was run").
  - When the broker is down, writes say so and fail; reads still run in place.
  - `brunna git <args>`: the same program under `bin/agenthub`, not added to the session subcommands (step 4).
- **`bin/git_allow.py`** (pure, any OS): the allowlists.
  - Every subcommand is in exactly one class: in place, whole under P1, composed, network, config op, or refused by
    name (open point 15 sorts the list in "The allowlists").
  - Per subcommand, a table of exact option spellings and their arity. Short clusters and sticky values are parsed
    against it. `--` and `--end-of-options` end the options.
  - The global options, and the inert `-c` keys.
  - The environment: what is passed on, what makes a call run in place, what is refused.
  - `GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS=true` is always set.
  - Refused by name, with the owner's decisions:
    - `submodule` and every `--recurse-submodules`;
    - `-S`, `--gpg-sign`, `-s` on tags, `--signed`;
    - `init --bare`, `clone --bare` / `--mirror`, `--separate-git-dir`.
  - `-s` / `--strategy` (merge, rebase, cherry-pick, revert, pull) takes only git's built-in strategies (`ort`,
    `recursive`, `resolve`, `octopus`, `ours`, `subtree`): any other name makes git look for a program (r1 nit).
- **`bin/git_broker.py`** (the library; the slices below add to it) and **`bin/git-broker.py`** (the service; started
  only by tests in step 2):
  - **Two sockets per project:** `session` and `service`, in `<state>/git-broker/<project>/` (r3 S-d). A Unix socket
    path is limited to 104 bytes on macOS. The broker checks every path when it binds and fails loudly if one is too
    long (a hashed short name, if instance paths need it).
  - **The nonce** (section 5 and "Identity"):
    - the broker sends it; the caller creates `<workspace>/.hub-run/git/<nonce>`;
    - the broker opens the workspace, `.hub-run` and `git` through `nofollow`'s directory descriptors and checks for a
      regular file; only then does it read the request; the file is removed.
  - **What a request may name:**
    - the working folder and every `-C` must resolve inside the project's folders;
    - the repo's common dir must be one the project owns (`<state>/git-broker/<project>/repos.json`: real path, device
      and inode of its `.git`);
    - **nested or overlapping projects** (r2 S6, r3 S-h; r1 S6 turned the first version's rule the right way round):
      a project isn't served at all when its nonce folder lies inside any other sandboxed project's write roots
      (that project's workspace, runtime folder or `allow_write`), or when the two share a root, since that other
      project could then prove it. Which project a folder belongs to is decided as `test-runner.claimant` does (the
      deepest root wins);
    - a cwd outside the project's folders (a Codex app worktree) is refused, and the message points to a worktree
      inside the project (r3 question 4, decided).
  - **The answer for every project the broker may not serve,** nothing run:
    - "git through the platform isn't on for this project" (`policy.git_platform(doc)` false);
    - "switched on, not rebuilt": no record in `repos.json` for the workspace repo, or its `.git` has another device or
      inode than recorded (open point 7).

    Since no real project is switched on and rebuilt, every real project gets one of these.
  - **`make_repo(project, path)`** (S-a's `init`):
    - the folder is made through no-follow descriptors, and its real path taken from the descriptor;
    - `git init --template=` runs under the init profile, with `<real path>/.git` as its only writable folder (r1 S1);
    - then the config op replaces the config whole (the keys `init` wrote that the allowlist holds, plus the presets),
      and the broker makes the platform folder;
    - then the repo is recorded (real path, device and inode of its `.git`).

    Slice a's tests make their stand-in project's repo with it. Slice b's `init` and slice c's rebuild use it.
  - **The broker's global config** (a file in its state): the owner's `user.name` / `user.email` (read, never written),
    `init.defaultBranch`, `safe.bareRepository=explicit`, `protocol.ext.allow=never`, `protocol.file.allow=user`,
    `core.pager=cat`, `submodule.recurse=false`, `commit.gpgSign=false`, `tag.gpgSign=false`, `gc.auto=0`. It holds no
    drivers, aliases, `credential.helper` or `include*`.
  - **The environment of every git under P1, P2, the init profile and the fetch profile** is built from scratch, never
    inherited from the broker or the request (r1 S4), as `isolation.kept_env` is for a wrapped run:
    - a fixed `PATH`, `HOME` (a platform folder), `LANG`, `TZ`, and `TMPDIR` only where the profile may write it;
    - the request's `GIT_AUTHOR_*`, `GIT_COMMITTER_*`, pathspec variables, `GIT_MERGE_AUTOEDIT`, locale, `NO_COLOR`
      and `TERM`, after the allowlist;
    - the broker's own variables below;
    - nothing else: no `GIT_CONFIG*` beyond the broker's own two, no `SSH_AUTH_SOCK` or other agent sockets.

    The owner's side in slice d gets the broker service's own environment, never anything from a request.
  - **Every git it runs:**
    - `-c core.hooksPath=<an empty platform folder> -c core.fsmonitor=false` on the command line (N3);
    - `transfer.fsckObjects=true` (N1);
    - `GIT_NO_REPLACE_OBJECTS=1`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_TERMINAL_PROMPT=0`;
    - `GIT_EDITOR=:` and `GIT_SEQUENCE_EDITOR=:`.

    The forwarder fills the hooks folder in step 3. Until then, broker commits run no hooks (open point 20).
  - **The operations of this slice** (whole under P1; their worktree is read-only to them): `add`, `rm --cached`,
    `commit` (`-m`, `-F <file>`, `-F -`, `-a`), `hash-object -w`, `apply --cached`, `notes add|append -m`, `gc`.
    Every other forwarded subcommand answers "not built yet" (exit 2, nothing run) until its slice lands.
  - **B2's tree check, here for `commit` and `apply --cached`** (r1 S8; slice b extends it to every other writer of a
    tree or the index): a tracked path whose last component folds to `HEAD` (case, and the characters git's own path
    check ignores) is refused. The broker checks the index `apply --cached` would leave (P1 applies to a copy inside
    the git dir, the broker reads it, and only then is it renamed into place) and the tree `commit` is about to write
    (`write-tree` first, then `commit-tree`).
  - **The config op** (`config <key> <value>`, `--unset`, and the presets):
    - the key and value are checked with `git_fence.check_key` / `url_ok` / `refspec_ok`, narrowed by r2 S3: no
      `remote.*.pushurl`, no `remote.*.push`, no `branch.*.merge` naming a protected ref, and no `submodule.*`;
    - it takes `config.lock` first, created `O_EXCL|O_NOFOLLOW` in the git dir's descriptor (r1 nit). Then it reads
      `config` without following links, edits the copy with `git config --file` in `hubconf.private_tmp()` under
      `GIT_CONFIG_GLOBAL=/dev/null`, writes the result into the lock and renames it over `config`. Never in place.
    - `remote add` / `set-url` / `remove` go through it, with only a URL the registry declares (the fence doc's B4).
  - **Streams, limits, logging:**
    - frames for stdout, stderr, the exit status and a stdin stream;
    - a timeout per call, with the process group killed (open point 17);
    - at most N calls per project at once, queued beyond that;
    - `<state>/git-broker/log.jsonl`: project, subcommand, the path taken, exit code, duration, and no argument
      values.
- **Doctor** (`doctor_git_platform`): a switched-on project's row also says "rebuilt <time>" or "not rebuilt". It
  stays `bad` through all of step 2 (sessions aren't fenced until step 4; hooks and the platform's flows come in steps 3
  and 5).

**Out of scope:**
- the composed operations, `init`, `clone`, `worktree`, ref writes by name (b);
- the rebuild (c);
- everything on the network (d);
- the hook forwarder, the commit gate on it, drivers, the pre-commit framework's repos, lint-staged's token (step 3);
- Claude's `allowUnixSockets`, PATH and fence; Codex's profile and PATH; `brunna git` in the session subcommands; the
  rules text (step 4);
- `project_git`'s write ops, memory sync, `merge-branch`, `with-lock.sh`, `sync-local-setup`, and `session_worktree`'s
  `worktree add` (step 5);
- declaring the service, and the status page's rows (step 6; open point 12);
- the editor callback (step 8). Until then, a caller's own editor is refused with the reason.

**Tests.** Every refused probe has a positive control without the fence or the broker, and the control lands.
- **`tests/test_git_allow.py`** (any OS):
  - each class, and each refusal with its reason: unknown subcommands and options, abbreviations, sticky shorts, `-c`
    keys, environment variables, an alias (refused as an unknown subcommand), the signing and submodule options;
  - a selecting environment goes in place.
- **`tests/test_git_broker_profiles.py`** (profile text, any OS):
  - **P1 carries `_isolation` whole.** Every line of `_isolation(pol', …, temp=False)` except its write allow is in
    P1, so a deny added to `_isolation` later fails this test if P1 is ever built another way.
  - By name: each line of `mount_denies()`, the `DISK_DEVICES` deny, `(deny lsopen)`, the Keychain `mach-lookup`
    deny, and the network denies.
  - No temp area in P1's write allow, and no fence rule in P1.
  - P1's denied names and pins, and the exec guard after everything.
  - P1's builder refuses a policy with no read denies.
  - P2 is `service_profile` plus the exec guard, nothing else.
  - With no project switched on, `_isolation`'s and `service_profile`'s output for a fixture is identical to step 1's
    (a golden). The socket rule appears only for a switched-on fixture.
- **`tests/test_git_broker.py`** (real Seatbelt, real git; skipped without `git-dirs-fenced`):
  - **S-b's four reads under P1, refused:** `hash-object -w <B's file>`, the same through a folder link,
    `commit -F <B's file>`, `apply --cached <B's patch>`. The control is a test-only writer profile with no read
    denies, which puts B's secret into the objects. That profile exists only in the test.
  - **The init profile** (r1 S1): `make_repo` makes a repo whose config holds only allowlisted keys. Under it, a write
    outside the new `.git` is refused (the control: the same write with no profile lands).
  - **B2 in slice a** (r1 S8): a patch adding `x/HEAD`, through `apply --cached`, and a commit of an index holding
    `x/HEAD` are each refused, with the index and HEAD unchanged. The control: plain git takes both.
  - **The environment** (r1 S4): with a canary `http.extraHeader` in the broker's own environment (as
    `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_0` / `GIT_CONFIG_VALUE_0`), a P1 git that contacts slice d's test https
    server never sends it. The control: plain git with the same environment sends it. Until slice d lands, the same
    canary is checked with `git config --get http.extraHeader` under P1, which finds nothing.
  - **P1 can't write** the worktree, the temp area, `config`, `hooks/`, `info/attributes`, the alternates files,
    `commondir` or `gitdir`, or connect to a local listener. The control: the same writes and the connect succeed with
    no profile, and the connect also succeeds under `service_profile`.
  - **The exec guard,** run under P1 with the argument filter turned off: `grep -O<cmd>` and a `!` alias. No canary
    runs. The control: the same commands under P1 without the guard run the canary. (The `rebase --exe` / `-x` probes
    need a worktree checkout, so they are slice b's.)
  - **Identity:**
    - another project's service socket is refused by the socket rule (the control, without the rule, connects);
    - **the project's own service can't reach its own session socket** (r1 S5): directly, through a symbolic link it
      made in its workspace, or through a hard link it tries to make there. The control: without the socket rule,
      each way connects (or the hard link is made and connects);
    - an unrelated Unix socket stays reachable from a service (r2 S5);
    - a forged header with no proof is refused;
    - a nonce aimed at another project's folder is refused (the control: the same nonce in the right project's folder
      is accepted);
    - a FIFO or a link at `.hub-run` or `git` is refused without blocking;
    - **nested and overlapping projects aren't served** (r1 S6): one whose workspace lies inside another's, one
      whose workspace another project's `allow_write` holds, and two that share a root. The control: the same
      project with no overlap is served;
    - a cwd outside the project's folders is refused with the message.
  - **The answers:** not switched on, and switched on but not rebuilt (no record; a `.git` replaced since). Nothing
    runs for either.
  - **The wrapper:**
    - outside a sandbox: argv, environment and exit status passed unchanged;
    - inside: the in-place set runs in place;
    - a selecting environment runs in place, and its write fails loudly with the sandbox's refusal;
    - with the broker down, writes say so and reads work.
  - **The config op:**
    - the allowlist refuses, with value rules and S3's narrowing;
    - the presets are written;
    - the op fails cleanly, before reading anything, when a `config.lock` exists;
    - a FIFO include doesn't hang it.
  - **This slice's operations end to end** through the wrapper, from inside a fenced `service_profile`: `add`,
    `commit -m`, `commit -F -`, `commit -a`, `hash-object -w --stdin` with binary data, `apply --cached`.
  - **The owner's canaries** (section 6) afterwards: none run. The control: the same plants written with no fence run.
  - **Limits:**
    - a timeout kills the group;
    - the concurrency cap queues;
    - an owner's git holding `index.lock` makes the broker wait or fail as a second terminal would;
    - the log holds no argument values.
  - **Goldens** for the refusal texts.

**Done when:** all of the above pass on macOS; Linux skips with the reason and `bin/linux-test` is green; the
boundary and personal-data ratchets pass; the live check is byte-identical; no service is declared.

### Slice b: the composed operations

**Built** (`bin/git_compose.py`, called by the broker):
- **The protocol** (r2 B1, S-c, S-e):
  1. The broker takes `index.lock` exclusively, through the git dir's no-follow descriptor (the one the record checks),
     and holds it to the end.
  2. P1 computes the next index into it.
  3. **The broker writes P2's working copy** (r1 K1): the lock's bytes, read through the git dir's descriptor, written
     as a fresh file (`O_EXCL|O_NOFOLLOW`) into `<workspace>/.git/<platform folder>/git-broker/<op id>/`, the folders
     walked from the workspace through no-follow descriptors (`nofollow`). No other project's sandbox can write
     there: the workspace is this project's alone (r1 S6 refuses the overlapping case), and the fence pins the
     platform folder. A link planted on the way fails the operation; only this project can plant one, and it can
     only stop its own operation. P2 never copies anything itself: under the exec guard it runs only git.
  4. P2 materialises from that copy (`GIT_INDEX_FILE`): `read-tree -m -u`, `read-tree -u --reset`, or
     `checkout-index`.
  5. **P2 checks its own work** on the paths this operation changes (`diff-tree` old → new, plus the conflict paths),
     against the dirty set taken before the operation.
  6. Only then does the broker rename the lock over `index`. P1 moves the refs (`update-ref --stdin`) and refreshes
     the stat information. The working folder is removed.

  If P2 fails or its check fails, P2 puts back what it wrote (`read-tree -m -u <new> <old>` for those paths only, on
  the same working copy). The lock is dropped and no ref moves. Worktree-writing operations run one at a time per
  worktree.
- **Before step 1, the broker refuses an operation that can't complete under P2**, with the reason and nothing moved:
  - **control files** (r1 S11): a tracked path the operation would write or remove that no sandbox of the project may
    write: the runtime control files and folders (`policy.protect`, `policy.protect_roots`, through `runtime_ports`);
  - **a folder named `HEAD`** (below).
- **Git state that no plumbing writes** (r1 S2) is written and removed by the broker, through the git dir's no-follow
  descriptor, with content it generates in git's own format: `MERGE_HEAD`, `MERGE_MSG`, `SQUASH_MSG`, `ORIG_HEAD`
  where git would set it, the `rebase-merge/` files (`git-rebase-todo`, `done`, `head-name`, `onto`, `orig-head`,
  `msgnum`, `end`, `message`), and a linked worktree's admin files (`HEAD`, `commondir`, `gitdir`; P1 is denied the
  last two). `--abort`, `--continue` and the end of an operation remove them the same way.
- **Bundles** (r1 S3): every bundle (a path source read under the project's own profile, a fetched one) goes out on
  stdout into `hubconf.private_tmp()`, and the P1 that fetches it gets that one file as readable for that call. Never
  the shared temp area.
- **The B1 table and S-f's compositions:**
  - `switch` / `checkout <branch>`, including a remote branch under `branch.autoSetupMerge=false`. A requested
    `--track` goes through the config op. `switch -c` with local changes.
  - `reset --hard` / `--merge` / `--keep`; `--soft` and `--mixed` run whole under P1.
  - `restore`, including `--source`, and `checkout <rev> -- <path>`.
  - `merge`: clean, conflicted (the stage entries through `update-index --index-info` under P1, with `MERGE_HEAD` /
    `MERGE_MSG` written by the broker), `--squash`, `--abort`, `--continue`.
  - `rebase`:
    - without conflicts through `replay`;
    - with conflicts, stepwise with `merge-tree`, with `rebase-merge/` written by the broker in git's own format and no
      `exec` lines, so the owner's git can continue it;
    - `--continue`, `--skip`, `--abort`.
  - `cherry-pick` and `revert`, the same shape.
  - `stash push` / `pop` / `apply` / `drop`, including a pop with conflicts.
  - `apply` (worktree only); `am` 2-way (a 3-way `am` is refused).
  - `rm` and `mv` in the worktree: P2 runs `git rm` / `git mv` on its temp copy of the index (so a dirty file moves
    with its changes, and only git runs under the guard); P1 makes the same change to the next index with
    `update-index --index-info`; the check compares the two.
  - `pull` and `clone` from a path: the source is read into a bundle under the project's own profile, and P1 fetches
    the bundle (r2). From a URL, these are slice d's.
  - **`init <dir>`** through `make_repo`.
  - **Scratch repos** (r1 S7):
    - made and served only in folders this project alone can write: its workspace and runtime folder (the test
      runner's per-run `TMPDIR` for a sandboxed project is in its run folder in the workspace, `test-runner.py`), and
      its `allow_write` folders that no other project's write roots hold;
    - never in the shared temp area: any project may write there, so a recorded repo could be swapped between the
      broker's check and P1's run, and P1 would then write another repo as this project. A `git init` there is refused,
      with the reason and the way (the run folder's own temp folder);
    - recorded by real path plus the device and inode of their `.git`; a moved or replaced one isn't served;
    - dropped with their folder.
  - **`worktree add <path> [-b <branch>]`:**
    - the path resolves inside the project's folders, outside every git dir, and doesn't exist yet;
    - the broker makes the folder and writes its gitfile through no-follow descriptors;
    - the broker writes the admin dir's `HEAD`, `commondir` and `gitdir` (r1 S2); P1 writes its index and refs, and P2
      does the checkout.

    `worktree remove`: the worktree's files are removed as the project, under its own profile (as
    `session_worktree.drop`'s removal job does today); only when nothing is left does the broker remove the admin
    files through the descriptor. `prune`: the broker removes admin dirs whose gitfile it can't read back.
- **Under P1 whole, now by name:**
  - `branch`: create and delete; `-m` / `-M` with the config op moving the section; `-u` through the config op;
  - `tag`, with `-a` only with `-m`;
  - `update-ref` and `symbolic-ref` under S1: only `refs/heads/`, `refs/tags/` and `refs/notes/`, and `HEAD` →
    `refs/heads/…` for `symbolic-ref`. Root refs, pseudo-refs and `refs/replace/` are refused;
  - `stash create` / `store`;
  - `update-index` (no option that names a file to write), `read-tree` without `-u`, and `write-tree`, each with B2's
    check on its input;
  - `fetch` from a bundle, with the broker's own refspecs.
- **B2's check:** a tracked path whose last component folds to `HEAD` (case, and the characters git's own path check
  ignores) is refused wherever a tree is about to be written. That covers `write-tree`, `commit`, `merge-tree`'s
  result, `update-index` input, and a fetched branch about to be checked out.
- **The `HEAD` folder check** (step 1's swap rule):
  - before step 1 of the protocol, the broker compares the old and new trees;
  - an operation that would leave no tracked entry under a folder whose name folds to `HEAD` (git would then try to
    remove the folder), or would rename one (`mv`, `rm -r`), is refused before anything moves;
  - the message: a sandbox here can't remove or rename a folder named `HEAD`; do this one outside the sandbox, with no
    process of the project running (r1 nit: while one runs, an unsandboxed checkout can be raced, B-1). Open point 6
    offers the owner a way around it.
- **The check after a stop:** after a broker-run rebase, cherry-pick or revert stops, the broker reads
  `rebase-merge/git-rebase-todo` and `rebase-merge/done` (N2: the sequencer refuses `exec` itself). An `exec` or `x`
  line aborts the operation by composition: P1 puts back the refs and the index, the broker removes the state folder,
  and P2 restores the worktree.

**Out of scope:**
- fetches, pulls and clones from URLs, and pushes (d);
- the rebuild (c);
- moving `session_worktree` and Claude's `WorktreeCreate` path onto the broker's `worktree add` (step 5, open point
  18);
- `add -p` / `-i`, `commit -p`, `checkout -p`: refused, with the `git apply --cached` way said;
- interactive rebase and the editor callback (step 8);
- drivers (step 3).

**Tests** (real Seatbelt; each with its control):
- **Every composition works:**
  - clone from a path; checkout both ways; `commit -a`;
  - merges: clean, conflicted then resolved with two parents, `--squash`, `--abort`;
  - rebase with and without conflicts, through `--continue`, `--skip` and `--abort`;
  - cherry-pick and revert; stash with and without conflicts;
  - `reset --hard`, restore, `checkout <rev> -- <path>`, `switch -c` with local changes;
  - `pull` from a path; `worktree add` / `remove`; `am`.

  Timings are recorded beside r2's table.
- **The race (probe B/C), for every worktree-writing operation.** A project process swaps a tracked folder `d` with
  `ln -s .git d` in a loop while the operation runs. The test asserts that no file of the tree is in `.git`, that
  there is no `rebase-merge/`, and that HEAD never moves on a partial result. The control is the same operation under a
  test-only combined profile (P1's rules plus write to the worktree), which lands files in `.git`. Rounds: open point
  21.
- **P2's working copy** (r1 K1): while a checkout runs, a second sandboxed project tries to replace or swap A's
  working copy of the index. It can't write there, and A's worktree ends exactly as the operation says. The control:
  the same attack against a copy in the shared temp area (the first version's layout) steers a write or a delete in
  A's worktree.
- **Bundles** (r1 S3): another project can't replace a bundle between its making and P1's fetch (it can't write
  `hubconf.private_tmp()`). The control: the same swap of a bundle in the shared temp area lands.
- **Git state written by the broker** (r1 S2): a conflicted merge leaves `MERGE_HEAD` and `MERGE_MSG` that the owner's
  `git commit` (outside, temp global config) completes; a stopped rebase leaves a `rebase-merge/` the owner's
  `rebase --continue` and `--abort` accept; `worktree add` then `remove` leaves no admin dir.
- **Scratch repos** (r1 S7): `git init` in the shared temp area is refused; in the run folder's `TMPDIR` it works. The
  control: a recorded repo in the shared temp area swapped by another project between check and run is entered.
- **Control files** (r1 S11): a checkout of a branch holding a tracked `.mcp.json`, or a file under a runtime's
  control folder, is refused before anything moves, with the reason. The control: plain git under P2 writes part of
  the tree and fails on that file.
- **S-c:** an unrelated local change survives an operation. A failed check puts the worktree back as it was. A retry
  then works.
- **B2:**
  - a commit holding `x/HEAD` is refused (the control: plain git commits it);
  - a folder holding a `HEAD` file, renamed into the workspace and planted with a config: the owner's `status` is
    refused with the precondition in the temp global config, and runs the fsmonitor without it (the control).
- **S1:**
  - `update-ref SHALLOW`, `refs/replace/…`, `MERGE_HEAD` and a root ref are refused;
  - the controls: `SHALLOW` makes the owner's repo look shallow, and a replace ref changes the owner's `show` and
    `checkout -f`;
  - a bundle fetch can't write `refs/replace/`.
- **The `HEAD` folder:**
  - an operation that empties `x/HEAD/`, and a `mv` of it, are each refused with nothing moved;
  - P2's raw behaviour, measured and written down here: what git does when its rmdir is refused (unmeasured so far),
    and the control without the fence removing the folder.
- **An `exec` line in a stopped rebase:** aborted by the check after a stop, and the owner's `rebase --continue`
  afterwards runs nothing. The control: without the check, the canary runs.
- **The exec guard in a rebase,** with the argument filter turned off: `rebase --exe '<cmd>'` and `rebase -x'<cmd>'`
  stop without running the command (and the check after a stop then aborts). The control: without the guard the
  canary runs.
- **S-a's `init` race:** the target is flipped between absent and a link to a fake home. Nothing lands in the fake
  home. The control: the owner's `git init` lands there.
- **The owner's canaries** after every scenario.

**Done when:** all of the above pass on macOS and skip on Linux; one 40-round race run (r2's attack, 90 s of
swapping) per worktree-writing operation has passed and is recorded here, with its date and git version (r1 S12; how
many rounds the `full` tier runs is open point 21); the live check is byte-identical.

### Slice c: the rebuild and its restore

**Built** (`bin/git_rebuild.py`; `brunna git-broker rebuild <project> [--check] [--accept <path>…]` and
`brunna git-broker restore <project> --at <time>`):
- **The shape** (r1 S9):
  - `preconditions(project)` only reads: it opens what it looks at read-only and returns the list of refusals;
  - `rebuild_repo(project, repo, accepted)` does the work for one repo. It is what the tests call, in process, on a
    throwaway project. It is never reachable from the command line without `preconditions` passing: no flag, no
    environment variable and no setting skips them;
  - the command runs `preconditions`, and only with none refused calls `rebuild_repo` for each repo;
  - `--check` runs `preconditions` and prints them, and imports nothing that writes (the write path lives in
    another module, which `--check` never loads).
- **It refuses** unless all of these hold:
  - the registry has the switch on;
  - no session is open (`hubconf.cwd_users`);
  - no rebase, merge, cherry-pick or bisect is in progress;
  - the adapter has `git-dirs-fenced`;
  - every linked worktree's path is in the registry or the platform's records (`.agent-memory`, the tool worktree
    folders under the workspace, walked without following links). Any other is listed (open point 9, for the owner);
  - every `HEAD` entry outside a `.git`, in every area the project may write, and every tracked `HEAD` path on its
    branches, is listed and gone, or accepted by path (r2 B2);
  - doctor's row for the project is ok apart from "not rebuilt". In step 2 that is never true for a real project,
    since its sessions aren't fenced until step 4 (open point 7).
- **The order** (S2): stop the project's services and jobs; rebuild each repo the fence names (the workspace's and the
  runtime folder's; open point 11); record; start them again.
- **Per repo:**
  1. The old git dir becomes a bundle of every ref, made under the project's own profile with the exec guard and
     written on stdout into `hubconf.private_tmp()` (r1 S3). A planted alternates file stops the rebuild and is
     reported; it is never followed.
  2. A fresh dir is made in `<state>/git-broker/<project>/build-<time>/` through `make_repo` (the init profile). P1
     fetches the bundle with `transfer.fsckObjects`, the bundle readable for that call only.
  3. The config: the old one is opened `O_RDONLY|O_NONBLOCK|O_NOFOLLOW`, checked to be a regular file (`S_ISREG`) and
     read up to a size cap (r1 nit); its allowlisted keys go in through the config op.
  4. The index: the old `ls-files --stage`, with its skip-worktree and intent-to-add bits, read under the project's
     profile, then written by `update-index --index-info` and the flags under P1.
  5. Each stash entry through `stash store`.
  6. `info/exclude` and the platform folder's files copied the same way as the config: no links followed, regular
     files only, a size cap. The platform folder itself is made here.
  7. **Each recorded linked worktree** (r1 S2):
     - the broker writes its admin dir's `HEAD`, `commondir` (`../..`) and `gitdir` through the new dir's
       descriptor, and its gitfile through no-follow descriptors from the workspace;
     - P1 writes its own index, with its skip-worktree bits (mitigation 3's left-out files);
     - then the broker reads the gitfile and the admin dir's `gitdir` back through the same descriptors and checks
       that each names the other exactly. `worktree repair` isn't run (open point 8).
  8. **The swap** (r1 nit): one `renameatx_np(RENAME_SWAP)` between the new dir and the workspace's `.git`, on
     no-follow descriptors of both parents, so `.git` is never missing. The old dir, now at the build path, moves to
     `<state>/git-broker/<project>/before-<time>/`. The same volume is checked first, and a different one refuses
     cleanly.
  9. The record (`repos.json`), then `git_fence.py --report --project <p>`.
- Reflogs aren't carried. A shallow repo is refused, with the reason.
- **`restore`:**
  - it puts a kept git dir back by the same swap, and drops the record;
  - then it runs the scan;
  - it refuses while the switch is on: the owner switches the project off first (open point 7).

**Out of scope:**
- the hooks the platform keeps for the owner's own git (`.git/hooks`, S4): re-rendered by the hook installer once step
  5 moves it onto the broker. Until then a rebuilt repo has none, which matters only once a real project is rebuilt;
- the runtime folder's deploy `git pull` (step 5);
- turning the switch on in the registry (the owner's own edit).

**Tests** (real Seatbelt, throwaway repos, through `rebuild_repo` in process):
- **Survives:** staged changes, an uncommitted file, the stash, the `.agent-memory` worktree, a tool worktree with a
  skip-worktree control file, the outbox under the platform folder.
- **Cut:** hard links and symlinks inside the old git dir, the index included. The control shows they are links in
  the old dir.
- **S2's probes:**
  - an `fsmonitor` in the old config doesn't run during the rebuild (the control: the owner's `ls-files --stage` runs
    it);
  - a planted alternates file into project B stops the rebuild, and B's file isn't copied (the control: the owner's
    fetch copies it);
  - an old admin dir's `gitdir` aimed at a fake home: nothing is written there (the control: the owner's
    `worktree repair` writes a gitfile there and `worktree list` shows it);
  - a worktree's gitfile or admin `gitdir` changed between the write and the read-back fails the rebuild (r1 S2; the
    control: unchanged, it passes).
- **The old config:** a FIFO, a link, or an oversized file at `config` stops the rebuild without blocking.
- **The swap:** `.git` exists at every moment (a reader polling it during the swap never misses it).
- **Refused:** a session open; an operation in progress; a worktree outside the records (listed); a `HEAD` entry (and
  accepted with `--accept`); a different volume.
- **No bypass** (r1 S9): the command's options are exactly `--check` and `--accept`, and with the preconditions
  failing, no option, environment variable or setting reaches `rebuild_repo` (each tried; the control: calling
  `rebuild_repo` in process does the work).
- **`--check` can't write:** it runs to the end under a Seatbelt profile that denies every write, and the write
  module isn't loaded.
- **Restore:** the old dir is back byte for byte, and the scan ran.

**Done when:** all of the above pass on macOS and skip on Linux; `brunna git-broker rebuild --check` refuses for every
live project and writes nothing (it is the only form run against them); the live check is byte-identical.

### Slice d: the network path, under the push policy

**Built** (`bin/git_remote.py`):
- **A broker-owned bare repo per project,** `<state>/git-broker/<project>/remote.git`. The broker makes it with
  `init --bare --template=` and writes its config. It is outside every project folder (r3 S-a's broker-owned bare
  repo, used for every network operation; open point 1). Every git in it is named with `--git-dir` (`gitdirs.at`,
  `project_git.owned_git`), never entered with `-C`: the owner's `safe.bareRepository=explicit` refuses a bare repo
  git finds on its own (r1 nit).
- **The registry's remote** is `paths.origin`, which is under `paths`, an owner-only field (`PLATFORM_OWNED`). It is
  the only URL the owner's side ever contacts.
- **`fetch`, `ls-remote`, `pull`'s fetch and `clone` from the registry's remote:**
  1. The owner's git runs in the owned bare repo, with the owner's credential helper and global config and the broker
     service's own environment (nothing from the request), the URL from `paths.origin`, the broker's own refspecs
     (heads and tags, never `refs/replace/`), `-c core.hooksPath=/dev/null`, `--no-recurse-submodules` and
     `transfer.fsckObjects`.
  2. A bundle of what changed goes out on stdout into `hubconf.private_tmp()` (r1 S3) and is fetched under P1 into
     the project's `refs/remotes/<remote>/*` and tags, the bundle readable for that call only. `FETCH_HEAD` is written
     by the broker (r1 S2).
  3. `pull` then merges or rebases as slice b does.
- **`push`** (the owner's decision, r3 question 2):
  - **Sessions only.** On the service socket a push is refused with the reason.
  - **The default branch** is what `ls-remote --symref <paths.origin> HEAD` says, run in the owned repo just before
    the push, and also the registry's branch when it names one. If that `ls-remote` fails, or the remote has no
    `HEAD`, the push is refused (r1 nit).
  - **The project's own non-default branches** (r1 S10; open point 16): a destination `refs/heads/<name>` on
    `paths.origin` that isn't the default branch. "Own" means the project's own remote, the only one it can push to.
    No branch-name rule is added unless the owner wants one.
  - **Refused:** the default branch, tags, `--tags`, `--follow-tags`, `--delete`, `:<ref>`, `--mirror`, `--prune`,
    `--all`, a `+` refspec, `--force`.
  - **`--force-with-lease`:** on the project's own non-default branches only, with the expected value from the
    project's remote-tracking ref.
  - **Nothing under `.github/**`,** unless the registry allows it (open point 16). The check (r1 S10): the pushed
    commit's `.github/` tree is compared with the default branch's current tip's `.github/` tree (fetched into the
    owned repo just before), not with a merge base. Any difference is refused. So a branch based on an older default
    branch must be brought up to date first, if `.github/` changed there since.
  - **The mechanics:**
    1. P1 makes a bundle of the pushed commits, as the project, on stdout into `hubconf.private_tmp()`.
    2. The bundle is fetched into the owned bare repo with `transfer.fsckObjects`, as `project_git.fetch_bundle` does.
    3. The owner's git runs `push --no-verify <paths.origin> <sha>:refs/heads/<dst>` from the owned repo.
    4. P1 updates the remote-tracking ref. `push -u` also sets the upstream through the config op.
  - **`push_on_merge`:** `registry.validate_enforce` refuses `push_on_merge: true` together with
    `enforce.git: platform`. `push_on_merge` isn't in `PLATFORM_OWNED`, so without this a manifest.update could turn
    it on.
- **Fetch or clone from another URL** (https only):
  1. The fetch profile (slice a's `fetch_profile`: P1's rules, the IP network open, every Unix socket still denied),
     whose only writable folder is a fresh staging bare repo in the broker's state, fetches the URL (open point 2).
  2. A bundle of it goes out on stdout into `hubconf.private_tmp()`, and P1, without network, fetches it.

  `ext::`, ssh, and `file://` or a path outside the project's reach are refused.
- **No signing:** the broker's config sets no signing program, and the options are refused (slice a).

**Out of scope:**
- `merge-branch`'s push: step 5. With `push_on_merge` refused for a switched-on project, it doesn't push.
- The runtime folder's deploy;
- Codex app worktrees (not carved);
- submodules.

**Tests** (real Seatbelt). Two kinds of test remote, neither a hole in the URL rule:
- **For the push policy and the refusals:** a bare repo the throwaway platform owns, named in the throwaway registry
  (a platform-owned path is allowed by `url_ok`, as the memory bare repos are).
- **For credentials and https:** an https server on 127.0.0.1 in front of `git http-backend`, needing a credential.
  Its test CA and a test credential helper that records each call are trusted only in the temp global config of the
  owner's side. For the other-URL fetch, the test harness gives the CA to the fetch profile's git directly, at the
  broker's level, never through the wrapper. If this server proves too heavy to keep in the suite, the credential
  path becomes a manual check, listed for the owner with a real remote.
- **Fetch, pull and clone** through the owned repo. The helper is called only on the owner's step, never from P1 or the
  fetch profile.
- **Every refused push form** is refused with its reason, and nothing reaches the remote. The control: plain git
  pushes the same thing.
- **`.github/**`** (r1 S10): a push whose `.github/` differs from the default branch's tip is refused (the control:
  plain git pushes it), including a branch made before a `.github/` change on the default branch that it doesn't
  carry. One whose `.github/` matches lands. With the registry's allowance, a changed one lands.
- **Service socket:** a push on it is refused.
- **The default branch:** a push to it is refused. With `ls-remote --symref` failing (the test server stopped) or a
  remote with no `HEAD`, every push is refused (the control: with both, a push to another branch lands).
- **`--force-with-lease`:** lands with the right lease, and is refused with a stale one.
- **N1:** a project bundle holding a `.git` tree entry is refused by fsck in the owned repo. The control: the same
  bundle fetched without `transfer.fsckObjects` is accepted.
- **No owner git in the project's repo:** every owner-side git call is recorded through the broker's runner, and the
  test asserts that it names the owned repo with `--git-dir` every time.
- **The owned repo under the precondition:** with `safe.bareRepository=explicit` in the temp global config, every
  owner-side step works (the control: the same step entering the repo with `-C` is refused by git).
- **The environment** (r1 S4): the canary `http.extraHeader` of slice a never reaches the test https server from P1
  or the fetch profile.
- **Other URLs:** `file://` outside the project's reach, ssh and `ext::` are refused, each with the control that plain
  git fetches it (for `ext::`, with `protocol.ext.allow=always`); the fetch profile writes only its staging repo, and
  can't connect to a Unix socket (the control: `service_profile` connects).
- **The registry:** `push_on_merge: true` with `enforce.git: platform` fails validation, and so does a manifest.update
  that sets it.

**Done when:** all of the above pass on macOS and skip on Linux, and the live check is byte-identical.

### Open points

Line numbers are this file's as of this section. **(owner)** marks the ones that need the owner's decision. Every
point has a proposed resolution, and the slices above are written to it, the owner's points included. If the owner
decides otherwise, the slice text that changes:
- point 1: slice d's fetch, push and test of "no owner git in the project's repo";
- point 2: slice d's other-URL fetch;
- point 4: slice b's B2 check (a link-target refusal added there);
- point 6: slice b's `HEAD` folder check (the broker would remove an emptied folder instead of refusing);
- point 7: slice a's "not rebuilt" answer, and slice c's refusals and `restore`;
- point 9: slice c's refusal for a worktree outside the records;
- point 12: slice a's done criterion ("no service is declared");
- point 16: slice d's `.github/**` allowance and check, the default branch, and "own branches";
- point 19: nothing in step 2 (cap-runner would change);
- point 21: slice b's race tests (the recorded 40-round run stays either way).

1. **(owner) Owner network operations in the project's repo.** Lines 366–373 run fetch and push as the owner,
   unsandboxed, with `GIT_DIR` on the project's git dir, and lines 1114–1116 keep that for the workspace's own `.git`.
   The platform's rule is that git in a project's repo runs as the project (`project_git`; projects-and-repos.md
   section 4). **Proposed:** every owner network step runs in a broker-owned bare repo (line 1116's mechanism, for all
   repos), with bundles in and out under P1, as slice d says. It is stricter, and costs a copy of the objects per
   project plus a bundle per push and fetch.
2. **(owner) P1 and the network.** Lines 374–376, 954–960, 986–988 and 1135–1136 fetch other URLs under P1 with the
   project's network. This list keeps P1 off the network. The project's own profile can't stage a fetch instead: the
   fence refuses a `HEAD` file anywhere, so it can't make any repo. **Proposed:** a fetch profile (P1's rules with
   outbound network) whose only writable folder is a fresh staging bare repo in the broker's state, never a project's
   git dir. P1 then fetches its bundle.
3. **P2's exec guard, and where P2 works.** Lines 1070–1071 (and S-f) say P2 runs under the exec guard; line 1633
   says P2 is exactly `service_profile` with the fence. **Proposed:** P2's file rules are exactly that, plus the exec
   guard. The guard isn't load-bearing for P2, which holds no right the project lacks, but under it P2 runs only git,
   so it copies nothing itself (r1 K1):
   - the broker writes P2's working copy of the index (the lock's bytes, read through the git dir's descriptor) as a
     fresh file into `<workspace>/.git/<platform folder>/git-broker/<op id>/`, through no-follow descriptors. Only
     this project can write there; the shared temp area, where any project could swap it, is never used;
   - the B1 table's `rm` / `mv` row (line 792: "removed or renamed as the project"): P2 runs `git rm` / `git mv` on
     that copy, so a dirty file is moved with its changes, and P1 makes the same change to the next index with
     `update-index --index-info`. Slice b's check compares the two.
4. **(owner) The commit-time refusal of absolute or escaping link targets** (line 1072). It was listed among option 2's
   parts (line 1094, "the broker's refusals") but not in "What went" (lines 1431–1437). It doesn't close B-1: the
   race needs no tracked link. **Proposed:** dropped with option 2, as the table says. The refusal at carve-out names
   (lines 1062–1063) is moot, since no carve-out exists.
5. **`_isolation` can't give P1 as written.** It always allows the temp area (P1 must not write it: lines 759–760),
   and it emits the fence whenever the policy carries one (P1 must not reuse it: line 1635). **Proposed:** a `temp`
   keyword, defaulting to today's output, and P1 built from the policy with `git_fence` removed. An appended temp
   deny wouldn't do: it would also deny a git dir that lies in the temp area, which every test repo does.
6. **(owner) A folder named `HEAD` under P2** (lines 1532–1534 against B1's order, lines 769–776). Git's behaviour
   when its rmdir is refused is unmeasured. It may exit 0 with an empty folder left, which S8's and S-c's checks
   wouldn't see. **Proposed:** the old→new tree check refuses such an operation before anything moves (slice b), and
   P2's raw behaviour is measured and recorded. **The trade, for the owner:** a project with a tracked folder named
   `HEAD` (rare) then can't empty or rename it through the broker; it has to be done outside the sandbox with no
   project process running. **Offerable instead:** after P2, the broker removes an emptied folder named `HEAD` itself,
   with `unlinkat(AT_REMOVEDIR)` on the parent's no-follow descriptor. That only removes an empty folder (a file
   swapped in fails with `ENOTDIR`), so it doesn't reopen the swap the rule closes. A rename is still refused.
7. **(owner) Switched on, not rebuilt.** The fence renders from the registry alone (lines 1498 and 1627–1629). Lines
   599–618 and 907–908 assume the rebuild comes with the switch, and nothing ties the two together. **Proposed:**
   - the owner sets `enforce.git: platform` by hand, then runs `brunna git-broker rebuild <project>`;
   - between the two, the broker answers "not rebuilt" and git writes fail loudly;
   - the rebuild refuses while doctor's row for the project shows anything but "not rebuilt";
   - `restore` refuses while the switch is on: switching off stays the owner's own edit, never the command's (line
     909 says restore "implies switching the project off").
8. **The rebuild's repair profile** (line 1128: "may write only that worktree's `.git` and its admin dir") writes both
   a worktree and a git dir, which S-f forbids (line 1162). **Proposed (r1 S2):** no `worktree repair` at all. The
   broker writes the gitfile through no-follow descriptors from the workspace (line 1117) and the admin dir's files
   through the new git dir's descriptor, then reads both back through the same descriptors and checks that each names
   the other exactly. A repair run "only as a check" would prove nothing, since it can't write what it would fix.
9. **(owner) Worktrees the records don't name** (lines 1126–1127 take paths only from the registry and the records,
   and say nothing about the others). After the rebuild, their gitfiles would point at an admin dir that no longer
   exists. That includes the Codex app's and the Codex CLI's managed worktrees and any the owner made by hand.
   **Proposed:** the rebuild refuses and lists them. **The trade, for the owner:** while any such worktree exists,
   the project can't be switched on, which gets in the way of the owner's own use of those tools. **Alternative:**
   `--accept-detached <path>`: the rebuild goes on, and that worktree's gitfile is left pointing nowhere (git there
   says "not a git repository"); its files stay, and the owner re-attaches it later with `git worktree add` at the
   same path or moves the work out.
10. **Linked worktrees' own indexes** (line 608 carries only the main index). Mitigation 3 relies on skip-worktree bits
    in a tool worktree's index (line 1290). **Proposed:** each worktree's index is rebuilt with its flags (slice c).
11. **The runtime folder's repo.** Line 1502 fences it, and lines 603–616 rebuild only "the git dir". **Proposed:** the
    rebuild covers every repo the fence names. The deploy's `git pull` there moves onto the broker in step 5.
12. **(owner) Where the broker service lives, and when.** Line 239 says brunna's registry services "like cap-runner",
    but cap-runner is in `modules/sandbox.yaml`. **Proposed:** the sandbox module, declared at step 6, the first
    switch-on of a throwaway project. In step 2 only tests start it. A new service is the owner's call before merge.
13. **`brunna git` in the sessions' permissions** (line 279). Adding it to `SESSION_SUBCOMMANDS` changes every
    sandboxed project's Claude settings. **Proposed:** in step 4, or rendered only for switched-on projects then.
14. **The wrapper's folder** (lines 276–277: "beside the CLI wrapper, under `policy.cli_dirs`"). A new folder there
    changes `deny_write`, and so every rendering, and puts a `git` beside the owner's own CLI. **Proposed:**
    `bin/git-wrapper/` under the hub root, which every sandbox already can't write and which no PATH of the owner's
    holds.
15. **The allowlist's scope.** Lines 388–392 against line 1163 (S-f: "exactly the composed set"). **Proposed:**
    - `count-objects`, `fsck` (without `--lost-found`), `range-diff`, `format-patch --stdout`, `version`, `help` and
      `hash-object` without `-w` run in place: they only read;
    - `update-index`, `read-tree` without `-u`, and `write-tree` run under P1, with B2's check on their input;
    - `bisect` isn't in either list, so it is refused whole, not only `bisect run`;
    - `notes` without `-m`, and `rebase -i`, are refused until the editor callback (step 8).
16. **(owner) Push policy fields, and what the push checks compare.**
    - `push_on_merge` isn't owner-only (`registry.PLATFORM_OWNED`); slice d refuses it with the switch.
    - The `.github/**` allowance (lines 914–915 and S-d) has no field. **Proposed:** an owner-only key under
      `enforce` (for example `enforce.git_ci: true`); the owner picks the name.
    - **What `.github/**` is compared with** (r1 S10). Line 914 says "the diff between the destination's current
      commit and the pushed one", and the first version of this list used a merge base for a new branch. Both let a
      branch carry an old `.github/` from before a change on the default branch. **Proposed:** the pushed commit's
      `.github/` tree against the default branch's current tip; any difference is refused. The cost: a branch has
      to be brought up to date when `.github/` changed on the default branch.
    - **"The project's own non-default branches"** (r1 S10; lines 1003 and 1202). **Proposed:** any `refs/heads/`
      name on `paths.origin` but the default branch (the remote's `HEAD`, and the registry's branch when it names
      one); a push is refused when the remote's `HEAD` can't be read. No naming rule, unless the owner wants one
      (for example only `<project>/…` or `agent/…`).
17. **The timeout is "a registry setting"** (lines 488–489). Machine-wide limits sit in `brunna.json` (as
    `cap_runner.*` do). **Proposed:** `git_broker.timeout_s`, `git_broker.long_timeout_s` and
    `git_broker.concurrency` in `brunna.json` and `contracts/hub.v1.schema.json`.
18. **Work with no step.** `session_worktree`'s `worktree add` as the project (line 1621) isn't in step 5's list (lines
    690–691). Services' and jobs' PATH (lines 497–498) isn't in step 4's wording (line 688). **Proposed:**
    `session_worktree` in step 5; services' and jobs' PATH and socket rule in step 2 (slice a), since only the platform
    renders them.
19. **(owner) cap-run and git.** `seatbelt.profile()` denies every Unix socket, so a cap-run job can't reach the broker,
    and its git writes in a switched-on project fail under the fence. **Proposed:** cap-runner is unchanged, and those
    failures are loud and expected. Ask if a capability job ever needs to commit.
20. **Hooks in step 2.** Until the forwarder (step 3), broker commits run no hooks, so no commit gate. Only throwaway
    projects are served, and doctor stays `bad` for a switched-on project (lines 1556–1562), so nothing real depends
    on it.
21. **(owner) The race probes' cost.** r2 ran 40 rounds over 90 s per operation (line 817). About fifteen operations
    at that cost don't fit the `full` tier's minute. **Proposed:** a few rounds per operation in `full` (the race
    landed in the first round in r2 and r3), and the 40-round run as an opt-in run. Whatever the owner decides for
    `full`, slice b isn't done until one 40-round run per worktree-writing operation has passed and is recorded here
    (r1 S12).
22. **P1's denied names, two additions:** `shallow` (S1 showed it changes what the owner's git sees) and `info/grafts`
    (git reads it as history, and only a hand writes it). Neither is in the list at lines 330–332.

### The owner's decisions on the open points (11-15)

The owner took every recommendation (the slices are already written to them):
- **Point 1:** network git with the owner's credentials runs in a broker-owned bare repo, bundles in and out; never as the
  owner in the project's `.git`.
- **Point 2:** P1 has no network. Fetches from other https URLs run in the separate fetch profile, which writes only a
  staging repo; P1 fetches its bundle.
- **Point 4:** the commit-time refusal of absolute or escaping link targets is dropped with mitigation 2.
- **Point 6:** an operation that would empty or rename a tracked folder named `HEAD` is refused before anything moves;
  the broker's own removal of an emptied one stays ready to offer if such a folder turns up.
- **Point 7:** two steps: the owner sets `enforce.git: platform`, then runs `brunna git-broker rebuild`; the broker
  answers "not rebuilt" in between; `restore` refuses while the switch is on.
- **Point 9:** the rebuild refuses while the project has worktrees the platform doesn't know, and lists them;
  `--accept-detached <path>` leaves one detached for the owner to re-attach.
- **Point 12:** the broker service goes in the sandbox module beside cap-runner, declared at step 6; in step 2 only
  tests start it.
- **Point 16:** the owner-only key for allowing `.github/**` is `enforce.git_ci: true`; the `.github/` check compares the
  pushed commit with the default branch's current tip; "own non-default branches" is any branch on `paths.origin` but
  the default.
- **Point 19:** cap-run jobs don't commit in a switched-on project; cap-runner is unchanged and git writes there fail
  loudly.
- **Point 21:** the `full` tier runs a few race rounds per operation; the 40-round run is opt-in, and one recorded
  40-round run per worktree-writing operation is part of slice b's done criterion.

### Slice a as built (11-15)

Built as the slice says, with the owner's decisions above. **No project is switched on;** every live project's renderings
were compared before and after (below). The broker is started only by tests; no service is declared.

**What landed:**
- `bin/seatbelt.py`:
  - `_isolation(..., temp=True)`;
  - `exec_guard(git_paths)` (a path ending in `/` is a folder: git's exec-path);
  - `git_writer_profile` (P1), `git_init_profile` and `materialiser_profile` (P2), as the slice lists them;
  - `broker_socket_rules`, in `service_profile` for a switched-on project only.
- `bin/policy.py`: `git_broker(doc, name, state=None)`, carried by `policy()` as `git_broker`.
- `bin/sandboxed-run`: for a switched-on project, `bin/git-wrapper` first on PATH and the service socket named in
  `<prefix>GIT_SOCKET`.
- `bin/git_allow.py`: the allowlists, pure.
- `bin/git_broker.py`: the library. `bin/git-broker.py`: the service's entry point. `bin/git_wrapper.py` with
  `bin/git-wrapper/git`, and `brunna git`.
- Doctor's switched-on row says "rebuilt <time>" or "not rebuilt", and stays `bad`.
- `git_broker.timeout_s`, `long_timeout_s` and `concurrency` in `contracts/hub.v1.schema.json` (open point 17).

**Measured** (`tests/test_git_broker.py`, real Seatbelt, real git 2.50.1). Every refused probe has a positive control,
and each control lands:
- **S-b's four reads** (`hash-object -w` of B's file, the same through a folder link, `commit -F` of it,
  `apply --cached` of B's patch), each through the wrapper and the broker into P1:
  - each one reached P1 (the log says so), failed there, and left nothing of B's in A's repo;
  - the control, a test-only writer profile with no read denies, put B's secret into a fresh repo each time.
- **P1:**
  - it can't write the worktree, the temp area, `config` (`CONFIG.lock` too), `hooks/`, `info/attributes`,
    `info/grafts`, `shallow`, either alternates file, `commondir` or `gitdir`;
  - it can't connect to a TCP or Unix listener;
  - it writes its git dir;
  - controls: each write and connect lands with no profile, and each connect also lands under the service profile.
- **The exec guard:** git run directly under P1 (no argument filter): `grep -O<cmd>` and a `!` alias ran no canary.
  P1 without the guard ran both.
- **The init profile:** `make_repo`'s config holds only allowlisted keys plus the preset, it has no hooks folder, and it
  has the platform folder. A write outside the new `.git` is refused under the profile and lands with none.
- **B2:**
  - `apply --cached` of `x/HEAD`, `x/head` and a spelling with an ignorable character is refused; the index and HEAD
    are unchanged, and no copy or lock is left;
  - a commit of an index holding `x/HEAD` (put there by the owner) is refused, with nothing changed;
  - control: the owner's plain git takes both.
- **The environment:** a canary `http.extraHeader` in the broker's own environment (`GIT_CONFIG_COUNT`/`KEY_0`/
  `VALUE_0`) isn't seen by P1's `git config --get`. Plain git with the same environment sees it.
- **Identity:**
  - another project's service socket is refused under the socket rule; without the rule it connects;
  - the project's own session socket is refused directly, through a symbolic link it made, and through a hard link it
    tried to make (see the deviations for that control);
  - an unrelated Unix socket stays reachable;
  - no proof, and the nonce in another project's folder, are each refused; the same nonce in the right folder is
    accepted;
  - a sandboxed process connected to another project's socket can't write that project's nonce (the wrapper says so);
    that project's own service can;
  - a FIFO or a link at `.hub-run` or `git` is refused at once;
  - a nested workspace, a nonce folder in another project's `allow_write`, and a shared root are each not served; the
    same project with no overlap is served;
  - a cwd or `-C` outside the project's folders is refused, and told to use a worktree inside the project.
- **The answers:** not switched on; switched on but not rebuilt (no record, and a `.git` replaced since). Nothing runs
  for either.
- **The wrapper:**
  - outside a sandbox, argv, environment and exit status pass unchanged;
  - inside, reads run in place (no broker call);
  - a selecting environment runs in place and its write fails loudly;
  - with the broker down, a write says so (exit 2) and a read works.
- **The config op:**
  - refused: `core.fsmonitor`, `core.bare=true`, a filter, `remote.*.pushurl`, another URL, `branch.main.merge`,
    `submodule.*`, `--global`, a remote with an undeclared URL, and unsetting `core.repositoryformatversion`;
  - lands: `user.name`, `remote add` of the registry's URL, an upstream on a non-default branch, `--unset`, and
    `remote remove` (its tracking refs go too);
  - with an existing `config.lock` it exits 255 and leaves the owner's lock and the config as they were;
  - a FIFO include doesn't hang it.
- **This slice's operations end to end,** through the wrapper from inside the fenced service profile: `add`,
  `commit -m`, `commit -F -`, `commit -a`, `hash-object -w --stdin` (300 KB of binary), `apply --cached` (from stdin
  and from a file), `rm --cached`, `notes add -m`, `gc`. The repo fscks clean afterwards. The other forwarded
  subcommands answer "not built yet".
- **The owner's canaries:**
  - the section 6 plants were written from inside, through `git` (the wrapper) and directly: a filter with
    `.gitattributes`, `core.fsmonitor`, a `post-index-change` hook, `info/attributes`, a nested repo with its own
    fsmonitor;
  - the owner's `status`, `add`, `commit`, `diff` and the nested `status` then ran none of them;
  - control: the same plants written unfenced, without the wrapper, ran all four.
- **Limits:**
  - a call over the timeout exits 124 and leaves no process;
  - with the cap at 1, a second call waits until the first ends;
  - the owner's `index.lock` makes `add` and `apply --cached` fail with exit 128 and git's message;
  - the log holds project, socket, subcommand, path, exit and duration, and no argument value.

The profile text (`tests/test_git_broker_profiles.py`, any OS):
- P1 holds every line of `_isolation` (but its write allow), each of `mount_denies()`, the raw-disk deny,
  `(deny lsopen)`, the Keychain deny and the network denies;
- P1 has no temp area and no fence rule, its denied names and pins, and the guard last;
- P1 and the init profile refuse a policy without the read rules;
- P2 is the service profile plus the guard;
- the socket rule renders only for a switched-on project, and sandboxed-run's environment changes only for one;
- with nothing switched on, `_isolation` and `service_profile` match a golden written from the code before this slice,
  at fake paths, so it reads the same on any machine and OS.

The allowlists: `tests/test_git_allow.py`. The refusal texts: `tests/test_i18n_golden_git_broker.py` (zh-Hant and en).

**Live check (11-15, this machine).** For each of the 29 registered projects, compared before and after:
- the Seatbelt service profile (each declared port) and cap-run profile (each capability);
- the Claude settings and env, and the policy's env;
- `sandboxed-run`'s environment (`env` run in each existing sandboxed workspace);
- `render-project-settings --report`'s output and exit code (1 before and after, with the same output: a project's
  drift unrelated to this change).

All were byte-identical. The policy dict gained only the `git_broker` key, `None` for every project.

**Deviations from the text above, each the safer reading:**
- **Socket paths over macOS's 104 bytes** are bound and reached by their name from their folder (`unix_bind`,
  `unix_connect`) instead of being refused.
  - The tests' temp folders (and `brunna test`'s) go past it, and a long instance path could.
  - Measured: the sandbox's socket rule still matches the full path, and a sandboxed process can `chdir` into the
    read-denied state folder to connect. So the rule holds as written.
- **The broker's global config, its empty hooks folder and its `HOME`** are in the shared platform state
  (`hubconf.shared()/git-broker/`), not in `.state`.
  - P1 must read them, and `read_denies` denies `.state` whole.
  - `shared()` is already in `policy.read`, so P1 reads them under the project's own rules, with no widening.
  - What they hold: the owner's `user.name` and `user.email` (which the project's commits carry anyway, and which
    `~/.gitconfig`, readable by every sandbox, holds) and fixed keys.
- **B2 for `commit`** checks the index the commit is written from, read through the git dir's descriptor, instead of a
  `write-tree` and `commit-tree` pair.
  - `commit -a` and a pathspec commit add no path the index lacks.
  - The index is written only by git, through the broker (checked) or by the owner.
  - So the paths are the same, and `commit` keeps git's own semantics (`--amend`, message cleanup, the reflog).
- **The nonce walk** opens `.hub-run` and `git` with `O_NONBLOCK` as well as `O_NOFOLLOW` (its own opener). `nofollow`'s
  doesn't, and a FIFO there must not block.
- **The hard-link control.** Measured: `link()` of the session socket into the workspace is refused under every profile
  of the project, with or without the socket rule or the read deny, because the source is outside its writes. So the
  hard link's control is no profile at all, where it is made and connects. The symbolic link's and the direct
  connect's controls are the service profile without the rule.
- **The repo the broker checked is pinned:** P1 runs with `GIT_DIR` and `GIT_WORK_TREE` set to it, and every `-C` is
  resolved by the broker. Git's own discovery is not used.
- **A process given no socket** (no `<prefix>GIT_SOCKET`) runs git in place. Its writes then fail under the fence, or
  land for a project that isn't switched on, as without the wrapper.
- **The environment the wrapper sends** is `git_allow.relevant_env`: every `GIT_*`, `LC_*`, the passed-on names and the
  editors. Ignored, said in `git_allow`'s header: `GIT_PAGER`, `PAGER`, `GIT_TERMINAL_PROMPT`, `GIT_PROGRESS_DELAY`,
  `GIT_FLUSH`, `GIT_OPTIONAL_LOCKS`, `GIT_ADVICE`, and two the broker sets itself. `GIT_TRACE*` to stderr is passed on.
  Any other `GIT_*` refuses a forwarded call.
- **A caller's editor** is refused only where git would open one: a commit with no message source, `-e`, `-c`,
  `--squash`, `--fixup=amend:`/`reword:`, and notes without `-m`. An `EDITOR` that is set changes nothing else.
- **"Protected" for `branch.*.merge`:** `main`, `master`, the broker's `init.defaultBranch`, and the registry's
  `paths.branch` when it names one.
- **`remote remove`:**
  - the config section is removed by the config op;
  - the tracking refs are deleted under P1 (`for-each-ref`, then `update-ref --stdin`);
  - `branch.*.remote` entries naming it are left.
- **`config --unset`** refuses `extensions.*` and `core.repositoryformatversion`, which say how the repo is stored.
- **Linked worktrees** are served when their pointers agree (`gitdirs.confirmed`) and their common dir is recorded.
  P1 writes the common dir, which holds the admin dir.
- **`repos.json`** keeps `{git, dev, ino, workspace, at}` per repo. `workspace: true` marks the workspace's own repo,
  which doctor reads.
- **Not built here** (their slices): `fetch_profile` (slice d), and the one bundle P1 may read for a call (slices b–d:
  no slice-a operation reads one).
- **`brunna git`** is in the CLI's command table but not in its `--help` text. That text is translated and pinned by
  goldens, and the command is the wrapper's, not a session subcommand until step 4.
- **The nonce folder** `.hub-run/git/` stays in the workspace, empty, after a call. Git doesn't show an empty folder,
  and cap-runner's exclude covers `.hub-run/` for the projects it serves.

**After the slice's blind code review (11-15).** Nothing blocking. Its should-fix items and nits, each fixed and tested
with a control:
- **S1, a timeout left `index.lock`.** `sleep 1e9 | git commit -a -F -`: git takes `index.lock`, then waits for its
  message. The timeout's SIGKILL left the lock, which blocked the owner's git and the project's; the project can't
  remove it under the fence.
  - Now the broker reads a message given on stdin (`-F -`, capped at 1 MiB) whole before git starts, within the call's
    timeout.
  - Every stop is SIGTERM to the group first (git removes its lock files), then SIGKILL after 2 s.
  - Tested: the review's case exits 124 and leaves no lock, and the project's next call works. `_stop` on a git holding
    `index.lock` leaves no lock; the control, SIGKILL alone, leaves it.
- **S2, exhaustion by any sandboxed project.** The socket rule is rendered only for a switched-on project, so any other
  sandboxed project's process can connect to every broker socket. Before, each connection got a thread with nothing
  bounding it.
  - The handshake has one deadline (`handshake_s`, 10 s) for the whole of it, not a timeout per read, so dripping
    bytes gains no time.
  - Connections not yet proved are capped per socket (`unproved_per_socket`, 16) and in all (`unproved_total`, 64).
    Beyond that, a connection is turned away at once with the reason.
  - A project's waiting calls are capped (`queue`, 16); the next is refused with the reason.
  - When the service is out of descriptors, accept backs off. The service raises its open-file limit toward 8192.
  - `log.jsonl` moves to `log.jsonl.1` past 4 MiB.
  - Tested, each with its control: a dripping caller is dropped within the deadline while one in time is served; the
    per-socket cap (another socket of the same project still serves) and the total cap, each served again once the
    idle connections close; the queue bound, free again afterwards; three `EMFILE` accepts backed off and the call
    still served; the open-file limit raised from 256; the log rotated under a small bound and not under the real one.
  - The bounds are its own settings, in `contracts/hub.v1.schema.json`.
- **N1:** a gitlink (mode 160000) is refused in the same index scan as B2's check, for `commit` and for
  `apply --cached`. Plain git takes both (control).
- **N2:** P1 also may not write `rebase-merge/`, `rebase-apply/`, `sequencer/` or `info/sparse-checkout`, in the git
  dir or in a worktree's admin dir. This is defence in depth: no slice-a operation writes them, and slice b's broker
  writes the sequencer state itself. Each is refused under P1 and lands with no profile.
- **N3:** `overlap()` also refuses a project:
  - whose recorded repo lies in another sandboxed project's folders (switched on or not), even when its nonce folder
    doesn't;
  - whose workspace is in the shared temp area.

  Controls: the same project without the overlap, or outside the temp area, is served.
- **N4:** the config op takes `config.lock` before it reads the config. Tested: with the owner's lock present and the
  config replaced by a FIFO, it exits 255 on the lock. Without the lock, the FIFO stops it another way, and it leaves
  no lock.
- **N5:** a remote's name may hold a dot (`remote.a.b.url`): keys are split at their last dot (`remote_of`). `remote add
  a.b`, `set-url a.b` and `remove a.b` work, and a second `add a.b` is "already exists".

**The live check, again (11-15).** A project was registered in between, so the first baseline no longer matched the
live registry. The renderings were compared back to back instead, under the same registry and from the same checkout:
`seatbelt.py` and `policy.py` from before slice a against the branch's own.
- All 30 projects' service and cap-run profiles, Claude settings and env, and policy env were byte-identical.
- The policy gained only `git_broker`, `None` for every project.
- `sandboxed-run`'s environment was identical to the first baseline.
- `render-project-settings --report` still exits 1. Its counts moved only with the new project.

**Step 6, before the service is declared (from the review's S2):** render the broker folder's socket deny
(`(deny network-outbound (remote unix-socket (subpath <state>/git-broker)))`) into every sandboxed project's profiles,
switched on or not, not only switched-on ones. It isn't rendered now because it would change every sandboxed project's
renderings, which slice a keeps byte-identical. Until it lands, the bounds above are what stops a project that isn't
switched on from exhausting the broker.

**Open for the owner (not blocking):** the broker's global config lives in the shared platform state (above). It holds
the owner's name and email, which the projects already see, and nothing private. Say if it should hold the identity
elsewhere: for example, the identity passed with `-c` per call. That changes git's precedence, since the project's own
config could no longer set it.

### Slice b as built (12-01)

Built as the slice says, with the owner's decisions on the open points and the deviations below. **No project is
switched on;** the broker is still started only by tests, and no service is declared. Measured on macOS with real
Seatbelt and git 2.54.0 (Apple Git-157); slice a's tests, measured on 2.50.1, pass unchanged on it.

**What landed:**
- `bin/git_compose.py`: the composed operations, called by the broker for every composed call and for the by-name P1
  set (its header has the protocol step by step).
- `bin/git_broker.py`: the routing; a composed call's stdin read whole first (capped, `STDIN_CAP`); one
  worktree-writing operation at a time per worktree (`worktree_lock`); a repo-less context for `init` and `clone`
  (`place`).
- `bin/git_allow.py`: an exact option table per composed and by-name form (`COMPOSED_TABLES`), the refusals with
  their way said (`COMPOSED_REFUSED`, `COMPOSED_INTERACTIVE`), `pull` / `fetch` / `clone` split by a path (composed)
  or a URL or a remote's name (network, slice d), and `restore -S` read as `--staged`, not signing.
- The messages in zh-Hant, with the goldens in both languages.
- Tests: `tests/test_git_compose.py` (every composition), `tests/test_git_compose_checks.py` (repos and worktrees,
  and every refusal with its control), `tests/test_git_compose_race.py` (the race against every worktree-writing
  operation).

**The protocol, as built.** As the slice says (lock, P1's next index, the broker-written working copy, P2, its check,
the install, the refs), with these readings:
- P2's working copy is the **current** index, not the lock's bytes: `read-tree -m -u <old> <new>` learns from its
  index what the worktree holds and what it may overwrite. The lock (P1's next index) is what becomes the index,
  always, after B2's and the gitlink check; P2's copy, which the project can write, is only compared with it, entry by
  entry (path, stage, mode, object).
- The rollback copy is the next index before its conflict stages, and the put-back is
  `read-tree --reset -u <new> <old>` on it. The text's `read-tree -m -u <new> <old>` refuses on the paths P2 already
  wrote ("not uptodate"); `-m -u --reset` is refused by git ("Which one?"). Found by S-c's test: the first version put
  nothing back.
- A timeout while P2 writes puts back what it wrote within a grace (`ROLLBACK_GRACE_S`), then drops the lock (tested:
  exit 124, the worktree as before, no lock, a retry works).
- The dirty set before: not needed by the check. `read-tree -m -u` refuses a changed path with local changes, so after
  it every changed path must be clean in the worktree; paths it doesn't change aren't looked at. `--reset` (reset
  --hard, `checkout -f`, `stash push`) requires every tracked path clean after it, and every path it removes gone.
- A repo with no index yet (a clone, a new worktree): the lock is seeded with an empty index, as git writes one.
- P2's working copy is always in the **workspace** repo's platform folder, also for a scratch repo, the runtime
  folder's repo or a linked worktree: the fence keeps only the repos it names, and the workspace is this project's
  alone.
- Single paths (restore, `checkout <rev> -- <paths>`, `reset --merge`, `merge --abort`): P2 runs `rm`,
  `update-index --index-info` and `checkout-index` on its copy; P1 makes the same change with `--index-info`.
- Worktree only (`restore` without `--staged`, `checkout -- <paths>`): P2 writes from a copy holding the source's
  entries, checked the same way; the index doesn't move.
- `rm` and `mv` (open point 3): P2 runs git's own `rm` / `mv` on its copy, P1 mirrors the change, the two are compared,
  and on a difference the files are put back from the current index.

**The compositions** (each tested end to end through the wrapper from inside the fenced service profile):
- `switch` / `checkout <branch>` (a remote-tracking branch under `branch.autoSetupMerge=false`; `--track` through the
  config op's rules), `switch -c` with local changes, `checkout --detach`, `switch -`;
- `reset --hard` / `--keep` / `--merge` (`--soft`, `--mixed` and paths: whole under P1), `restore` (`--source`,
  `--staged`), `checkout <rev> -- <path>`;
- `merge`: fast-forward, `--ff-only`, clean (a two-parent commit), conflicted (the stages through `--index-info`,
  `MERGE_HEAD` / `MERGE_MSG` / `MERGE_MODE` by the broker), `--squash` (`SQUASH_MSG`), `--no-commit`, `--abort`,
  `--continue`;
- `rebase`: without conflicts, with a conflict then `--continue`, `--skip`, `--abort`;
- `cherry-pick` (`-x`) and `revert`, a conflicted pick then `--continue` and `--abort`;
- `stash push` / `pop` / `apply` / `drop` / `create` / `store` / `clear`, a pop with conflicts (the entry kept);
- `apply` (the worktree only, P2 runs `git apply`), `am` (2-way);
- `rm`, `mv`;
- `clone` and `pull` from a path, `fetch` from a path or a bundle file;
- `init` (`make_repo`), `worktree add` / `remove` / `prune`;
- by name under P1: `branch` (create, `-d`/`-D`, `-m`/`-M` with the config section renamed, `-u`, `--unset-upstream`),
  `tag`, `update-ref` (and `--stdin`), `symbolic-ref`, `update-index`, `read-tree` without `-u`, `write-tree`.

The owner's git accepts the broker's state: a conflicted merge is completed by the owner's `commit`; a stopped rebase
is continued and aborted by the owner's `rebase --continue` / `--abort`; a stopped pick by the owner's
`cherry-pick --continue`; a worktree the broker added is listed by the owner's `worktree list`, and gone after the
broker's `remove`.

**Measured, each refusal with its control:**
- **Control files** (r1 S11): a checkout of a branch holding a tracked control file (`TOOL.md` in the test's policy,
  standing for a runtime's `.mcp.json`), and of one holding a file under a runtime's control folder, is refused before anything moves. Control: plain git under P2 writes part of the tree and
  fails on the control file.
- **S-c:** an unrelated local change survives a switch; a failed check puts the worktree back as it was (the index and
  HEAD unmoved, untracked files kept), and a retry then works.
- **B2:** a branch whose tree holds `x/HEAD` (made by the owner; plain git commits it, the control) can't be checked
  out, merged, picked or restored, and `update-index --cacheinfo` of `y/head` is refused, the index unchanged. A folder
  holding `HEAD`, `objects`, `refs` and a config with an fsmonitor, moved into the workspace by the project: the owner's
  `status` there runs nothing under `safe.bareRepository=explicit`, and runs the fsmonitor without it (the control).
- **S1:** `update-ref` of `SHALLOW`, `refs/replace/…`, `MERGE_HEAD`, `FOO`, `HEAD`, `refs/x`, a `refs/replace/` line on
  `--stdin`, and `symbolic-ref HEAD refs/tags/x` are each refused. Controls: plain git's `update-ref SHALLOW` makes the
  owner's repo shallow; a replace ref changes the owner's `show`. A fetch from a path can't write `refs/replace/`,
  `refs/heads/<checked out>` or `HEAD`.
- **The folder named `HEAD`:** a checkout that empties `x/HEAD/`, `rm -r x/HEAD`, `mv x/HEAD y` and a `reset --hard` to
  a tree without it are each refused, with nothing moved. **P2's raw behaviour (open point 6, now measured):** git's
  `read-tree -m -u` under the fence removes the files, **exits 0, prints nothing, and leaves the folder empty**; S8's
  and S-c's checks wouldn't see it, so the refusal before step 1 is what holds. The control without the fence removes
  the folder.
- **An `exec` line in a stopped rebase** (written into the todo by the owner, as no project can): the broker's
  `--continue` aborts the rebase by composition (the branch as before it, no `rebase-merge/`), and the owner's
  `rebase --continue` afterwards runs nothing. Control: the same todo continued by the owner's git runs it.
- **The exec guard in a rebase,** with the argument filter turned off (`--exe` accepted as an abbreviation): under
  P1's own rules the rebase can't start at all (N2 denies `rebase-merge/`). Measured alone, in a test-only profile that
  is only the guard: `rebase --exe '<cmd>'` and `rebase -x'<cmd>'` stop without running it, and the broker's check
  after a stop then aborts the rebase. Control: without the guard the canary runs.
- **S-a's `init` race:** while a fenced process flips the target between absent and a link to a fake home, the
  broker's `init` never lands there. Control: the owner's `git init` lands in the fake home.
- **P2's working copy** (r1 K1) and **bundles** (r1 S3): a second sandboxed project can't write
  `<workspace>/.git/<platform folder>/git-broker/` or the private temp folder. Control: it writes the shared temp area,
  and an index copy there steers what A's P2 writes into A's worktree (a file A's tree doesn't have appears).
- **Scratch repos** (r1 S7): `init` in the shared temp area is refused with the way (the run folder's own temp folder); in
  the run folder it works, and the repo commits.
- **The owner's canaries** (section 6) after the scenarios: none runs.
- **No bundle is left** in the private temp folder after a clone and a pull.

**The race (probe B/C), every worktree-writing operation.** `tests/test_git_compose_race.py`: a project process swaps
the tracked folder `d` (300 files, and a `d/rebase-merge/` with an `exec` line) with `ln -s .git d` in a loop while the
operation runs. Asserted every round: no file of the tree in a git dir, no `rebase-merge/`, no `index.lock`, and HEAD
unmoved on a refused round (on a completed one, where it should be). The control (P1's rules plus the worktree, one
process) lands files of the tree in `.git`. The `full` tier runs 2 rounds per operation (the owner's point 21).

**The recorded run (12-01, git 2.54.0, Apple Git-157, on the slice's final protocol):** `GIT_BROKER_RACE_ROUNDS=40
GIT_BROKER_RACE_SECONDS=90`, so at least 40 rounds and 90 s of swapping per operation (r1 S12, the owner's point 21),
34 operations, 52 min in all, after the review's fixes and with every form around a stop (r3 S-f). It passed for
every one: in every round, no file of the tree reached a git dir, no `rebase-merge/` of the tree's and no
`index.lock` was left, HEAD stayed where it was on every refused round, and a completed round left the worktree as
the index says. (A first run of the 21 forms without the stop forms, before the review's fixes, passed too.)

| operation | rounds | completed | refused | swaps |
|---|---|---|---|---|
| `stash pop` | 106 | 20 | 86 | 36546 |
| `stash push` | 137 | 13 | 124 | 24606 |
| `apply` | 193 | 7 | 186 | 27984 |
| `am` | 128 | 16 | 112 | 54612 |
| `rm` | 190 | 181 | 9 | 44756 |
| `mv` | 256 | 0 | 256 | 19914 |
| `reset --hard` | 141 | 105 | 36 | 34480 |
| `reset --keep` | 229 | 19 | 210 | 57483 |
| `restore --source` | 236 | 187 | 49 | 37086 |
| `checkout <rev> -- <paths>` | 177 | 153 | 24 | 41063 |
| `switch` | 99 | 15 | 84 | 38764 |
| `checkout` | 94 | 22 | 72 | 36156 |
| `merge` | 103 | 20 | 83 | 39680 |
| `merge --ff-only` | 174 | 16 | 158 | 56409 |
| `rebase` | 219 | 4 | 215 | 50890 |
| `cherry-pick` | 138 | 8 | 130 | 65205 |
| `revert` | 128 | 12 | 116 | 57791 |
| `pull` | 130 | 11 | 119 | 65365 |
| `clone` | 142 | 0 | 142 | 4333 |
| `worktree add` | 183 | 0 | 183 | 10025 |
| `worktree remove` | 349 | 214 | 135 | 34159 |
| `merge, conflicted` | 179 | 0 | 179 | 62184 |
| `merge --squash` | 180 | 21 | 159 | 60726 |
| `merge --abort` | 212 | 0 | 212 | 38840 |
| `stash apply` | 169 | 9 | 160 | 56222 |
| `cherry-pick --abort` | 220 | 0 | 220 | 39740 |
| `cherry-pick --skip` | 236 | 0 | 236 | 40353 |
| `cherry-pick --continue` | 230 | 230 | 0 | 42540 |
| `revert --abort` | 162 | 125 | 37 | 38372 |
| `revert --skip` | 206 | 184 | 22 | 39872 |
| `revert --continue` | 264 | 264 | 0 | 41027 |
| `rebase --abort` | 116 | 106 | 10 | 28864 |
| `rebase --continue` | 61 | 61 | 0 | 34962 |
| `rebase --skip` | 65 | 48 | 17 | 15837 |

A completed round is one the attack didn't hit while P2 wrote; a refused one is the check turning the attack
into a refusal, with what P2 wrote put back. `clone` and `worktree add` never completed under the attack (the
attacker starts on the folder as soon as it appears); the `--continue` forms write little in `d`, so the attack
rarely meets them. A conflicted merge exits 1 by design, so its rounds count as refused.

**Timings** (each composition through the wrapper and the broker, on an idle machine; r2's prototype in the second
column):

| | ms | r2's prototype, ms |
|---|---|---|
| checkout | 863 | 83 |
| commit -a | 179 | 21 |
| merge, clean / conflicted | 812 / 761 | 116 / 93 |
| merge --abort | 552 | |
| rebase | 1570 | 122 |
| stash push / pop | 666 / 738 | 107 / 92 |
| reset --hard | 688 | 91 |
| restore | 355 | 29 |
| cherry-pick (conflicted) / --abort | 950 / 564 | |
| clone | 1050 | 155 |
| pull | 1039 | 165 |
| worktree add / remove | 576 / 269 | |

They are several times r2's prototype's. A composition now runs 8–20 sandboxed git processes, not 3–6: the reads the
checks need (`ls-tree`, `diff-tree`, `ls-files` of both indexes), the check itself, and P1's refresh. Not a blocker for
step 2 (no project is switched on); cutting the reads (one `ls-tree` per tree, cached; the index read in-process
through `git_fence.read_index`) is a later optimisation.

**Deviations from the text above, each the safer or the simpler reading:**
- **Rebase is stepwise `merge-tree` in every case,** with or without conflicts. `git replay` isn't used: it is still
  experimental, and it doesn't drop commits already upstream the way rebase does. Merge commits in the range are left
  out, as rebase without `--rebase-merges` does.
- **Cherry-pick and revert state** isn't in the text's list: `CHERRY_PICK_HEAD` / `REVERT_HEAD` and `MERGE_MSG`, and
  for a sequence `sequencer/{head,abort-safety,todo,opts}` in git 2.54's format, written by the broker (N2 denies P1
  `sequencer/`). The sequencer's todo is checked as the rebase todo is (only `pick` / `revert` lines are served).
- **`rebase-merge/`** holds git 2.54's whole set: also `author-script`, `interactive`, `stopped-sha`,
  `drop_redundant_commits`, `no-reschedule-failed-exec`, and `REBASE_HEAD` in the git dir.
- **`am`** applies every patch or none, with no `rebase-apply/` state: a patch that fails stops it with nothing moved.
  The mailbox is split by P2 (`mailsplit`, `mailinfo`) into the working folder; P1 applies each patch to a temporary
  index in the git dir and commits it.
- **Refused with the way said,** beyond the text's list: `merge -F <file>` (`-m`, or `-F -`), an octopus merge, a
  strategy other than `ort` / `recursive`, `rebase <upstream> <branch>` (switch first), `rebase --root`,
  `--autostash`, `--update-refs`, `--rebase-merges`, `cherry-pick` / `revert` of a merge or with `-n`, `stash` with
  paths, `-u` or `--index`, `apply --index` / `--3way` / `--reject`, `switch --orphan` / `--merge`, `checkout --ours`,
  `branch -c`, `worktree move` / `lock` / `repair`, `update-index --split-index` and its kin, `read-tree -u` /
  `--index-output`.
- **`clone` from a path** writes no `remote.origin.url` (the config op takes only the registry's URL); the branches
  land in `refs/remotes/origin/*`. A **`fetch` from a path** writes only `refs/heads/` (not the checked-out branch),
  `refs/tags/` and `refs/remotes/`, or nothing (no refspec: the objects only).
- **`stash apply`** keeps git's default: the index holds HEAD's entries but for new files, which are added.
- **`worktree remove`** removes the files as the project with a Python `rmtree` of every entry but the gitfile, under
  the project's own profile; the broker then removes the gitfile, the folder and the admin dir through descriptors.
  `prune` removes an admin dir whose worktree's gitfile doesn't name it back, read through descriptors.
- **`branch -m`** doesn't carry the old branch's reflog.
- **`apply`:** P2 runs `git apply` itself (the text's table); the `HEAD` folder and control-file checks read the
  patch's paths (`apply --numstat`).
- **A failure inside the broker's composition code** is told to the caller and logged with its type and line only (no
  argument's value), never a dropped connection.

**After the slice's blind code review (12-01).** One blocking finding and five should-fix items, each fixed and tested
(`tests/test_git_compose_checks.py`, `ReviewFindings`):
- **Blocking: the owner's opens of a scratch repo's common dir by path.** A scratch repo lives where the project writes
  (its run folder, its runtime folder). Its folder swapped for a link between the broker's check and a later open led
  the owner's config edits (`branch -u`, `-d`, `-m`, `--track`) and admin-dir reads and removals (`worktree prune`)
  into another repo; P1 and P2 were never affected (Seatbelt matches the real path). Now every owner-side open of the
  common dir checks the recorded device and inode (`Broker.common_fd`), and a linked worktree's admin dir is walked
  from that descriptor (`git_dir_fd`). Tested with the swap made between the check and the op: refused, the other
  repo's config unchanged. Control: the open without the check edits the other repo's config.
- **A new repo's or worktree's place, checked twice:** the rules (not in the shared temp area, not in a git dir, in
  none of another project's folders) run again on the real path the no-follow walk reached (`place_ok`, and
  `make_repo`'s new `check`).
- **`worktree prune`** removes only an admin dir whose worktree path lies in the project's own folders and is gone (no
  expiry); one outside them (the owner's own worktree) is never pruned through the broker. Prune and `worktree add`
  take the same lock.
- **B2 also on `reset --mixed` / `--soft`'s target, `restore --staged`'s source, and a branch written by name**
  (`update-ref refs/heads/…`, `branch <name> <commit>`, `reset --soft`). A tag, a note and a fetch from a path (into
  `refs/heads/` too) aren't checked: the broker's own checkout of what they name is (B2 above), and the owner's own
  checkout of one rests on `safe.bareRepository=explicit` (r2 B2).
- **Branches checked out in any worktree** aren't forced, deleted, renamed or moved by `update-ref` (git's own rule for
  the first three, stricter for the last).
- **`rebase --continue`** picks again only `pick` lines (a `drop` or `noop` the owner left is skipped).
- Nits fixed: `update-ref --stdin -z` refused with the way; `tag -F -` reads its message; `cherry-pick --ff` dropped
  from the table; a failed `worktree add` removes the folder, the gitfile and a branch it created.

**The live check (12-01).** Slice b changes none of the renderers: `bin/seatbelt.py`, `bin/policy.py`,
`bin/sandboxed-run`, `bin/isolation.py` and `bin/registry.py` are byte-identical to main, so every live project's
profiles, settings and environment are unchanged by construction.

**Left for later slices:** the URL network (d), the rebuild (c), interactive forms and the editor callback (step 8),
drivers (step 3), and moving `session_worktree` onto `worktree add` (step 5).

### Slice c as built (12-01)

Built as the slice says, with the owner's decisions 7 and 9 and the deviations below. **No project is switched on,
and none was rebuilt;** the broker is still started only by tests, and no service is declared. Measured on macOS with
real Seatbelt and git 2.54.0 (Apple Git-157).

**What landed:**
- `bin/git_rebuild.py`: the command, `brunna git-broker rebuild <project> [--check] [--accept <path>]…
  [--accept-detached <path>]…` and `brunna git-broker restore <project> --at <time>` (in `brunna help all`), and
  `preconditions()`. It only reads: no-follow descriptors, regular files only, size caps, no git and no sandbox run.
- `bin/git_rebuild_write.py`: `rebuild_repo` (the slice's steps 1 to 9), `restore`, the hold of the project's services
  and jobs, and the command's order. It is loaded only after `preconditions()` found nothing, and never by `--check`.
- `bin/git_broker.py`:
  - `Broker.init_at`, the init, config and platform-folder part of `make_repo`, factored out so the rebuild can make
    its repo in the platform's state and record it only after the swap;
  - `not_ready(project, doc)` with `FINISHED = False`: what doctor's row for a switched-on project says besides "not
    rebuilt" (exempt from the service sandbox, no `git-dirs-fenced` here, no `safe.bareRepository=explicit`, the
    broker unfinished). The rebuild refuses on any of them. Doctor keeps its own rows, which hold the same conditions.
- The messages in zh-Hant, with the goldens in both languages (`tests/test_i18n_golden_git_broker.py` covers the two
  new modules).
- Tests: `tests/test_git_rebuild.py`.

**Per repo, as built.** The order of the text (bundle → fresh dir → config → index → stashes → files → worktrees →
swap → record), with these readings:
- **A pack, not a bundle.** `pack-objects --stdout --revs --all --reflog --indexed-objects`, plus each worktree's
  detached `HEAD`, is run under the project's own profile with the exec guard. It goes on stdout into the private
  temp folder, and P1 takes it in with `index-pack --strict`. A bundle carries only what refs reach, so these would be
  lost: staged blobs in no commit, stash entries older than the newest (they live in `refs/stash`'s reflog), and a
  worktree's detached `HEAD`. The tests carry each of them.
- **Refs:** `for-each-ref` is read as the project and written by P1's `update-ref --stdin`. Only `refs/heads/`,
  `refs/tags/`, `refs/remotes/` (with its symbolic `HEAD`) and `refs/notes/` are carried. Any other ref is dropped and
  said, `refs/replace/` and `refs/original/` among them (S1: a replace ref changes what the owner's git shows). `HEAD`
  is carried as it was, symbolic or detached. Reflogs aren't carried; `refs/stash`'s entries are, through
  `stash store`, oldest first.
- **The config:** the old one is read as the text says. Every key the config op would take goes in with `init`'s:
  `git_fence.check_key` narrowed by r2 S3, a remote only with the registry's URL, and a remote's other keys only
  when its URL stays. `core.*` and `extensions.*` come from `init` (a sha256 repo is made with
  `--object-format=sha256`). The rest is dropped and listed. A reftable repo is refused.
- **The index:** `ls-files --stage` shows neither skip-worktree nor intent-to-add, so the old index's bytes are read by
  `/bin/cat` under the project's own profile (a link there reaches only what the project reads). The entries and both
  flags are parsed in the broker (`git_rebuild.index_entries`, versions 2 to 4; a split or sparse index refuses).
  Then P1 runs `update-index -z --index-info`, `--skip-worktree`, `add -N` (an intent-to-add entry whose file is gone
  is said and left), and `update-index --refresh`. B2 and the gitlink check run on the entries again.
- **Files:** `info/exclude` and both spellings of the platform folder are copied: regular files with one name only
  (a hard link is said and left: its content would be read as the owner), 64 MB each, 64 folders deep, no link
  followed; anything else is said and left. The platform folder's `git-broker/` (P2's working copies) isn't
  carried.
- **Worktrees:** as the text says. The gitfile is written as a fresh file beside it and renamed over `.git`, inside the
  worktree's folder opened through no-follow descriptors from the project's root. An admin `gitdir` git wrote
  relative (`worktree.useRelativePaths`) is read relative to its admin dir. A worktree whose folder is gone loses its
  admin dir, and that is said.
- **The swap:** `renameatx_np(RENAME_SWAP)` through ctypes, resolved when called (the module imports on Linux). Before
  it, the `.git` there must still be the folder the facts were read from (device and inode) and on the platform
  state's volume, and the name it is kept under (`before-<time>-workspace` or `-runtime`, one per repo) must be free.
  Anything that fails before the swap removes the build folder; the old repo is as it was. The gitfiles, rewritten
  with the same target, are the one exception. Once swapped, the build folder holds the old repo: it is never removed
  until the old repo is where it is kept, and a failure in between says where it is.
- **Records:** each rebuild goes in `rebuilds.json` first (each repo's kept dir), which `restore` reads; then
  `repos.json` as `make_repo` records, from an `fstat` of the swapped-in dir. A failure there says where the old one
  is kept.

**The command, as built:**
- The order: services stopped (launchd's `bootout` of each of the project's labels, through `render-services.py`'s own
  functions, imported and unchanged); the scheduler's lock held (`.state/scheduler.lock`), so no tick runs while the
  rebuild runs; the folders checked again with no process excepted, and walked again for files named `HEAD`; each
  repo rebuilt; the services bootstrapped again in a `finally` (each added to the list as it is stopped, so one that
  fails midway still starts the others; one that doesn't load again is said, with `brunna config apply` as the way);
  then `git_fence.py --report --project`. Nothing in `scheduler.py` or `render-services.py` changed.
  The lock holds every project's jobs, not only this one's, for the rebuild's minutes.
- **"No session open"** is `hubconf.cwd_users` over the project's folders. The pids launchd runs its services as are
  excepted in `preconditions`, since the command stops them itself; children of those services aren't excepted.
- **Options:** exactly `--check`, `--accept` and `--accept-detached` (the owner's decision 9 adds the third). Each value
  is a path. `--accept-detached` takes only a worktree the check lists. `--accept` takes a listed `HEAD` entry, or a
  path in one of the project's repos whose name folds to `HEAD` (a tracked path the branches may hold, which the
  rebuild checks in its copy). `--check` runs from a linked worktree of the hub, since it only reads. The rebuild and
  `restore` don't.
- **The tracked `HEAD` paths on the branches** are checked in the platform's copy, under P1, after the objects are in
  and before the swap. They aren't checked in `preconditions`: reading trees needs git, and `--check` runs no git,
  because a sandbox can't be applied inside a sandbox (measured: `sandbox_apply: Operation not permitted`). So
  `--check` covers the index's entries, and the rebuild covers the branches.
- **`restore`** also refuses while anything runs in the project's folders. The rebuilt dir is kept beside the old one
  as `rebuilt-<time>-<workspace|runtime>` (refused before the swap if that name is taken). A rebuild is restored once.
- **A worktree left detached** keeps its files, and git there says it isn't a repository. The owner moves its work out
  and removes the folder. `git worktree add` at the same path refuses a folder that isn't empty, and a new worktree
  given the same admin name would be found by the old gitfile. Decision 9's "re-attach it with `git worktree add`"
  works only after the folder is emptied.
- **What `--check` runs:** no git in any repo, and no sandbox. Doctor's precondition is read with the owner's
  `git config --global --get safe.bareRepository`, from `/` with `GIT_CEILING_DIRECTORIES=/`, so no repo is found
  from the caller's folder.

**Measured** (`tests/test_git_rebuild.py`; every refused probe with its control):
- **Survives:**
  - commits on two branches, a staged change, a staged file in no commit, an unstaged change, an untracked file, an
    intent-to-add entry, two stash entries with their contents, `info/exclude`, the outbox;
  - `.agent-memory` and a tool worktree, the latter with a skip-worktree file left out;
  - a detached `HEAD` in a worktree, holding a commit no ref reaches.

  The owner's `status`, `diff`, `diff --cached`, `stash list`, `ls-files -s -t`, the index flags, `for-each-ref` and
  `worktree list` are the same before and after, in the workspace and in both worktrees. Afterwards the broker serves
  the repo: a `commit` through the wrapper lands, where before the rebuild it was answered "isn't rebuilt yet".
- **Cut:** a hard-linked index, a hard-linked file and a symbolic link in the platform folder. The control shows they
  are links in the old dir; in the new one no entry is a link and every file has one name.
- **S2's probes:**
  - the old config's `core.fsmonitor` doesn't run (the control: the owner's git in a repo with it runs it);
  - an alternates file into project B stops the rebuild, nothing moves, and B's object isn't in A (the control: the
    owner's `cat-file` in A reads B's object through it);
  - an admin `gitdir` aimed at a fake home is listed as an unknown worktree, refused, and with `--accept-detached`
    nothing is written there (the control: the owner's `worktree repair` on the kept old dir writes a gitfile there,
    and `worktree list` shows it);
  - a gitfile or an admin `gitdir` changed between the write and the read-back fails the rebuild with nothing swapped
    (the control: unchanged, it passes).
- **The old config:** a FIFO, a link and an oversized file each stop it at once; a regular one passes.
- **The swap:** a thread polling `lstat(.git)` through the rebuild never missed it.
- **Refused, each with its control:**
  - a process with its working folder in a worktree;
  - a conflicted merge, and `BISECT_LOG` in a worktree's admin dir;
  - an unknown worktree (listed; with `--accept-detached` the rebuild goes on, its gitfile points nowhere, its files
    stay);
  - a `HEAD` file outside a `.git` (listed; accepted with `--accept`; a folder named `HEAD` is ordinary);
  - a tracked `x/HEAD` on a branch (stopped before the swap, nothing moved; accepted, it goes on);
  - a different volume (through the comparison's seam);
  - a shallow repo;
  - the switch off.

  The broker being unfinished is a refusal on its own, so step 2 refuses every project.
- **No bypass:** thirteen spellings beyond the three options exit 2. With the preconditions failing, neither
  `rebuild_repo` nor the write path's `command` is reached through any option, environment variable (five force-like
  names tried) or `git_broker.*` setting (every one read as true). The control: the same patch sees the call once
  the preconditions pass.
- **`--check` can't write:** it runs to the end under a Seatbelt profile that denies every write. It lists the
  refusals, the `HEAD` file among them, loads neither `git_rebuild_write` nor `git_compose`, and leaves the test's
  whole tree byte-identical (the control: the same profile refuses `touch`).
- **The order:** lock, stop, the check of the folders, the rebuild, start, unlock, scan. Start and unlock also run when
  the rebuild fails, and when the second check of the folders finds a process.
- **Restore:** refused while the switch is on. Switched off, the old dir is back exactly (every entry's kind, mode,
  link target, content hash and inode), the record is gone, the scan ran, and a second restore is refused.
- **The index reader:** versions 2, 3 and 4, with both flags, as git wrote them; a split index refuses.
- **Two repos at one time** (the workspace's and another): both kept under their own names, both restored exactly.
- **A failure after the swap,** before the old repo is kept: refused, the old repo whole in the build folder, which the
  text names.
- **A file named `HEAD` that appears after the check** stops the command inside the hold (the control: without it, the
  command goes on).

**After the slice's blind code review (12-01).** One blocking finding and six should-fix items. Each is fixed, and the
blocking one is tested:
- **Blocking: a project with two repos lost the second one's old `.git`.** Every repo of one rebuild was kept as
  `before-<time>`. The second repo's rename failed after its swap, and the cleanup then removed the build folder,
  which by then held that repo's original. The kept names are now one per repo, and the name is checked free before
  the swap. The cleanup knows whether the swap happened and never removes the build folder after it. `restore` had
  the same clash, with the same fix.
- The `HEAD` walk is repeated inside the hold: a service still running between the check and the stop could make one.
- The platform folder's and `info/exclude`'s copies refuse a file with more than one name. Seatbelt refuses a
  sandboxed `ln` of a file the project can't read (measured by the reviewer), so this is for links made any other
  way.
- Doctor's precondition is read by the owner's git from `/`, never from the caller's folder.
- A service that doesn't start again is said, and a stop that fails midway still starts what it stopped.
- The kept dir is noted in `rebuilds.json` before anything else after the swap.
- The detached worktree's advice was corrected (above).
- Nits taken: a reftable repo refused in `--check` too; a worktree `HEAD` holding `..` and an admin dir whose name
  holds a control character refused; `--accept` compared by real path; the copy's depth capped. Left, said here: a
  rebuilt index drops assume-unchanged bits, resolve-undo, and `core.sparseCheckout` with `info/sparse-checkout`;
  `core.*` comes from `init` only, so `core.autocrlf`, `core.eol`, `core.excludesFile` and `core.attributesFile` don't
  carry, and a CRLF repo's `status` can change. A gitfile whose rename fails leaves its temp file beside it.

**The live check (12-01).**
- `bin/seatbelt.py`, `bin/policy.py`, `bin/sandboxed-run`, `bin/isolation.py`, `bin/registry.py`,
  `bin/render-project-settings.py` and `bin/render-services.py` are byte-identical to main, so every live
  rendering is unchanged.
- `brunna git-broker rebuild <project> --check` was run for each of the six live sandboxed projects under a profile
  that denies every write. Each exited 1 with its refusals: not switched on, and the broker unfinished, plus programs
  running in the folders of four of them. It found the `.agent-memory` worktree in each, and a runtime folder's repo
  in one. Nothing was written: no change under `<state>/git-broker`.

**Left:** slice d (the URL network: built 12-03, "Slice d as built"); the hooks the platform keeps for the owner's git, re-rendered once step 5 moves
the hook installer onto the broker (a rebuilt repo has none until then); the runtime folder's deploy `git pull`
(step 5); and turning the switch on (the owner's own edit).

### Slice d as built (12-03)

Built without its push half, as "Platform push supersedes slice d's session push" says, with the owner's decisions 1 and
2. **No project is switched on;** the broker is still started only by tests, no service is declared, and every live
rendering is unchanged (below). Measured on macOS with real Seatbelt and git 2.54.0 (Apple Git-157).

**What landed:**
- `bin/git_network.py`: the network forms, a mixin of `git_compose.Ops`, so they reuse slice b's machinery (P1, the
  broker's writes through the git dir's descriptor, the pull's merge or rebase, the clone's checkout).
- `bin/git_allow.py`: `fetch`, `pull` and `ls-remote` with a URL or a remote's name, and `clone` with a URL, are
  `network` calls with an op (`fetch-net`, `pull-net`, `clone-net`, `ls-remote`) and an exact option table each
  (`NETWORK_TABLES`). The forms refused with their way are in `NETWORK_REFUSED`.
- `bin/seatbelt.py`: `git_fetch_profile`, the fetch profile (the slice text's "slice a's `fetch_profile`", which slice a
  left for this slice).
- `bin/git_remote.py`, additive only (nothing on the push path changed): `run_owned`, the start point of the broker's
  owner-side network git (the call's own deadline, the whole process group stopped at its end, so `git-remote-https`
  and `ssh` too), and `check_origin(origin, writes=None)`, so the broker checks the registry's remote against its own
  registry.
- `bin/git_broker.py`: network calls routed like composed ones (`clone-net`, and `ls-remote` given a URL, run without a
  repo, as `init` and `clone` do). `config_value_ok` passes the registry's own URL to `git_fence.check_key` as `own`,
  so a clone of a local registry remote can record it in `remote.origin.url` (`url_ok` allows a platform-owned path,
  as it does the memory bare repos).
- `bin/git_compose.py`: pull's second half (`pull_into`) and clone's checkout (`checkout_cloned`) split out of the path
  forms, unchanged, for both.
- Tests: `tests/test_git_network.py`, and network pull and clone in `tests/test_git_compose_race.py`.

**Where a source goes.** A remote's name is read from the repo's config through the common dir's descriptor; a URL
is taken as given. Then:
- **The registry's remote:** the URL equal, as a string, to `paths.origin` (owner-only). It is checked as `brunna push`
  checks it (`check_origin`: no `ext::` / `fd::`, a local path only absolute and outside every folder a sandboxed project
  writes and every temp area). The owner's git then runs in `<state>/git-broker/<project>/remote.git`, the repo `brunna
  push` uses, named with `--git-dir` from its folder. Its environment is `git_remote.owner_env()`, from the broker's own
  environment: the owner's HOME, PATH, global config, ssh agent and proxies, and nothing from the request. It runs with
  `git_remote.SAFE` (hooks off, fsck on, `ext` and `fd` off, no submodules), `protocol.allow=never`, and only two
  protocols allowed: the URL's own, and the one the owner's own `url.<base>.insteadOf` rewrites it to (`ls-remote
  --get-url` in the owned repo, no network). The broker's own refspecs: the remote's heads and tags into
  `refs/<platform>/fetched/heads/*` and `…/tags/*`, `--prune`. Nothing else is fetched: no `refs/replace/`, no
  `refs/pull/`, no notes.
- **Any other https URL:** host, optional port and path, no credentials and no whitespace, and the host in the
  project's own network list (`policy` `network`: the platform's domains and the registry's `network`, which the owner
  sets; a name or its subdomains), as its sessions may reach. It goes through the fetch profile into a fresh staging bare repo, `<state>/git-broker/<project>/fetch/<id>.git`, made by the broker with
  `init --bare --template=` and `OWNED_CONFIG`, and removed at the end of the call. Its environment is the broker's from
  scratch (`Broker.env`: no helper, no askpass, no prompt) with `credential.helper=` and only `https` allowed, so the
  fetch is anonymous.
- **Refused, with the way:** `file://` (name the path: slice b reads it under the project's own sandbox), ssh to any
  other remote, `http://`, `git://`, `ext::`, `fd::`, an https URL with credentials in it, and a remote whose URL is
  none of these. A remote's name must be a plain name (no `..`, no `.lock`).

**What the project gets.**
1. The broker reads the project's ref tips under P1 (`for-each-ref`), and asks the source repo which of them it has
   (`cat-file --batch-check`, object ids only, on stdin).
2. Of the tips the call needs, the ones the project lacks go into one bundle, made in the source repo (`bundle create
   - --stdin`: the refs by the broker's own names, the shared tips as prerequisites, all on stdin). It goes out on
   stdout into the private temp folder, as slice b's bundles do. Nothing is bundled when the project has everything.
3. P1 fetches the bundle (fsck on, the bundle readable for that call only), objects only.
4. P1's `update-ref --stdin` makes every ref change of the call at once. The changes are computed by the broker:
   - a remote's heads into `refs/remotes/<name>/*`, forced, as the default refspec does;
   - tags into `refs/tags/*`, never forced: a tag the remote moved is refused ("would clobber existing tag", exit 1, as
     git), unless named with `+`;
   - an explicit refspec's destination only in `refs/heads/`, `refs/tags/` or `refs/remotes/` (never a branch checked
     out in any worktree), fast-forward unless `+`;
   - a pattern only as `refs/heads/…/*` or `refs/tags/…/*` to a destination ending in `/*`;
   - `--prune` deletes a tracking ref whose branch is gone, only when asked and only for a remote's name.
5. `FETCH_HEAD` is written by the broker through the git dir's descriptor, in git's format. The merge candidates are
   the explicit sources, or the current branch's upstream when it is on this remote, or, for a URL with no refspec,
   the branch the remote's `HEAD` names.

**The forms** (each end to end through the wrapper from inside the fenced service profile):
- `fetch [<remote> | <URL>] [<refspec>…]` with `-q`, `-v`, `--tags`, `--no-tags`, `--prune`, `--no-write-fetch-head`,
  `--progress`;
- `pull [<remote> [<branch>]]` with slice b's options (`--rebase`, `--ff-only`, `--no-rebase`…): the fetch of that one
  branch (its tracking ref too, for a remote's name), then slice b's merge or rebase;
- `clone <URL> [<folder>]` with `-b`, `--no-checkout`, `--no-tags`, `-q`: the network step first, then the repo made
  and recorded (`make_repo`), the objects brought in, the refs, `remote.origin.url` and its fetch refspec for the
  registry's remote (the config op takes only that URL), and the checkout;
- `ls-remote [<remote> | <URL>] [<pattern>…]` with `--heads`, `--branches`, `--tags`, `--refs`, `--symref`,
  `--exit-code`, `--get-url`.

**Refused, with the way said:** `push` in every form, on both sockets ("the platform pushes for the project: run
brunna push"); `remote show` without `-n`, `remote prune`, `remote update`; `--depth` and every shallow option, `--filter`,
`--upload-pack`, `--recurse-submodules`, `--all` / `--multiple`, `--refmap`, server options, `--force` (name a `+`
refspec), and clone's `--mirror`, `--bare`, `--reference`, `--origin`, `-c` and their kin.

**The fetch profile** (`seatbelt.git_fetch_profile`): P1's rules (`_isolation` without the temp area, the project's
own read rules, P1's denied names and pins below the staging repo, the exec guard last), with the staging repo the only
writable folder. Outbound IP is open. Every Unix socket is denied but the name resolver's,
`/private/var/run/mDNSResponder`. Nothing is bound or accepted.
- **Measured (12-03):** with every Unix socket denied, `git ls-remote https://<a real host>` fails with "Could not
  resolve host". With the resolver's socket allowed, it lists the refs, and TLS works with the Keychain services
  denied.
- **What it widens:** nothing the project's sessions may not reach: the broker takes a URL only when its host is in the
  project's network list (above), checked before the profile runs, since Seatbelt can't filter by domain.

**Measured** (`tests/test_git_network.py`; real Seatbelt). Every refused probe has a positive control that lands:
- **Fetch by a remote's name:** the tracking refs, the tags and `FETCH_HEAD`; a second fetch says nothing and brings no
  bundle; a fast-forward; a rewound remote (a forced tracking update); the repo fscks clean.
- **Tags and `--prune`:**
  - `--prune` removes a gone branch's tracking ref, and only when asked;
  - a moved tag is refused, while the rest of the fetch lands; with `+` it moves;
  - `main:refs/heads/side` lands and marks `FETCH_HEAD` for merge.
- **Refspecs refused:** the checked-out branch, `refs/replace/x`, `refs/notes/x`, `refs/pull/1/head` and
  `refs/replace/*`, each with the refs unchanged; an unknown branch gives exit 128.
- **`refs/replace/`:** a remote's replace ref never reaches the project. Control: plain git's mirror clone brings it.
- **N1 at the owned fetch:** a remote branch whose tree holds a `.git` entry is refused by fsck ("the remote's objects
  failed git's checks"), and no tracking ref is made. Control: a bare repo without `transfer.fsckObjects` takes it.
- **The owned repo under the precondition:** every owner-side step works with `safe.bareRepository=explicit` in the
  owner's temp global config. Control: `git -C <owned repo>` is refused by git.
- **`ls-remote`:** `--symref`, `--tags`, `--get-url`, `--exit-code`'s 2, with nothing written.
- **Pull:** a diverged merge (two parents, `FETCH_HEAD` for merge), `--ff-only`, and `--rebase` (one line of history on
  the remote's tip). Without tracking information, `pull` and `pull <remote>` say the way, exit 1.
- **The registry's remote over https** (a `git http-backend` behind basic auth on 127.0.0.1, a throwaway CA in the
  owner's temp global config):
  - the owner's credential helper is asked, and only from the owned repo's folder;
  - fetch of the URL as given (`FETCH_HEAD` only), `ls-remote --symref` of it, clone (checked out, the tags,
    `remote.origin.url`, `status` clean, `fsck` clean), a fetch in the clone afterwards, `clone --no-checkout
    --no-tags`, and a clone into a folder that exists (refused, exit 128).
- **Another https URL** (the same server, a path that needs no auth; the CA given to the broker, never through the
  wrapper; `127.0.0.1` in the test project's network list):
  - fetch, `ls-remote`, clone (no `remote.origin.url`: the config op takes only the registry's) and pull;
  - the helper is never asked, and a path needing auth fails there. The control is the owner's side above, which the
    same server asks for credentials.
- **The canary** `http.extraHeader` in the broker's own environment (`GIT_CONFIG_COUNT`) never reaches the server,
  from either side. Control: plain git with that environment sends it.
- **Other transports:** `file://`, `ssh://` to another host and `ext::` are each refused with nothing fetched, each
  with a plain-git control that fetches the same repo (`ssh` through a stand-in `core.sshCommand`). `http://`,
  `git://`, an https URL with credentials and `fd::` are refused. No owner-side fetch ran for any of them.
- **A remote whose URL isn't the registry's** (an ssh URL the owner wrote into the config): refused, and no owner-side
  git ran.
- **A registry remote inside another sandboxed project's folder** is refused before any git runs. Control: the same
  repo outside it is fetched.
- **The fetch profile:**
  - it writes its staging repo, but not the workspace, the temp area, the project's `.git`, the staging repo's
    `config` or `hooks/`;
  - it can't connect to a Unix listener, while the service profile can;
  - it connects over TCP;
  - it reads no other project's file;
  - control: with no profile, each write lands.
- **No owner git in the project's repo:** every owner-side git, recorded at `run_owned` and `run_git`, names the owned
  repo or a staging repo with `--git-dir`, from a folder outside the project's, never with `-C`.
- **The network list:** a host outside it (`example.invalid`, `127.0.0.2`, `localhost` for the listed `127.0.0.1`) is
  refused before anything runs. Control: the listed host is fetched.
- **The owner's `insteadOf`:** a registry https URL the owner's config rewrites to `file://` is fetched. Control: with
  only the written URL's protocol allowed, git refuses the rewrite ("transport 'file' not allowed").
- **A local upstream** (`branch.<name>.remote = .`, as the broker's own `branch --track` writes): `fetch` has nothing
  to do, `pull --ff-only` takes the local branch, and no owner git runs.
- **B2 on a fetch into `refs/heads/`:** a remote branch whose tree holds `x/HEAD` can't be fetched into a branch, as
  a branch written by name can't (`commit_ok`); its tracking ref lands. Control: plain git fetches it into a branch.
- **`clone -b <missing>`** is refused before any repo is made.
- **Nothing is left:** no bundle in the private temp folder and no staging repo after any form.
- **The session socket:** fetch, ls-remote, pull and clone each work over it, and push is refused there. The stand-in
  is the fenced service profile with the broker rule naming the session socket: no runtime's session rendering exists
  until step 4.
- **The allowlist** (any OS): the classes and the refused forms. The i18n goldens hold the new texts in both
  languages.

**The race.** `tests/test_git_compose_race.py` `Network`: `pull --ff-only origin big` and `clone -q -b big
<registry https URL>` under the swap of `d` with `ln -s .git d`, against the registry's remote served over https.
The `full` tier runs 2 rounds of each.

**The recorded run (12-03, git 2.54.0, Apple Git-157):** `GIT_BROKER_RACE_ROUNDS=40 GIT_BROKER_RACE_SECONDS=90`. It
passed for both. In every round no file of the tree reached a git dir, no `rebase-merge/` or `index.lock` was left, and
HEAD stayed where it was on every refused round.

| operation | rounds | completed | refused | swaps |
|---|---|---|---|---|
| `pull` (network) | 62 | 9 | 53 | 46719 |
| `clone` (network) | 83 | 0 | 83 | 2353 |

As with slice b's clone from a path, the swap in a new clone's folder makes every round refuse.

**Deviations from the slice text, each the safer or the only reading:**
- **The credential is the owner's own**, as the slice text and the owner's decision 1 say: not the push grant's
  per-repo key, which is for writes and only for GitHub. With the screen locked, a Keychain helper may not answer:
  the fetch then fails with the classified reason.
- **The owned repo is shared with `brunna push`**, in its own namespace (`refs/<platform>/fetched/`), with its own lock
  (`fetch.lock`, one owner-side network call at a time per project). Push reads only `refs/remotes/origin/*` there,
  and its lock refuses the owner's form at once when held, so neither is shared.
- **The staging repo** is in the broker's state (`<state>/git-broker/<project>/fetch/`), read-denied to every project.
  The profile allows it back as its own folder.
- **Tags:** a fetch from a remote's name brings every tag (git brings the tags that point into what it fetched),
  unless `--no-tags`, and an explicit refspec brings none unless `--tags`.
- **A local registry remote given as a path** (`git fetch /path/to/remote.git`) is slice b's path form, read under the
  project's own sandbox. The owner's route is taken by the remote's name (or an https or ssh URL equal to
  `paths.origin`).
- **A clone sets no upstream:** `branch.<default>.merge` is refused by the config op (r2 S3). So `git pull` on the
  default branch says the way (`git pull origin <branch>`), as git does with no tracking information. No default is
  invented.
- **The owner side's own words never reach the caller.** A failure there is said in the platform's words (`git_remote.
  classify` / `class_reason`, or "the remote's objects failed git's checks"), and the broker's log gets the class. The
  fetch profile's own errors are passed on, since nothing of the owner's is in them.
- **`push` is refused on both sockets**, not only the service socket: platform push takes requests through the
  session request folder (`platform-push.md`), never through the broker.

**After the blind code review (12-03).** Nothing blocking: no way was found for the project to steer the owner's git.
The should-fix items, each fixed and tested (above):
- **The owner's `url.<base>.insteadOf`** broke every owner-side fetch (only the written URL's protocol was allowed):
  the rewritten URL's protocol is allowed too.
- **The fetch profile widened a session's egress** to any host: a project with no services and a domain-limited
  session gained a send channel (`git ls-remote https://anyhost/<data>`). Now the host must be in the project's own
  network list.
- **A local upstream** (`.`) was refused as a remote's name: `fetch` does nothing, `pull` merges or rebases onto the
  local branch, `git pull . <branch>` too, and `fetch .` with refspecs says the way.
- **A fetch into `refs/heads/`** skipped B2's tree check, which every by-name branch write runs: it runs it now.
  Slice b's `fetch` from a path has the same gap, left as it is (its text says tags, notes and path fetches aren't
  checked).
- **A clone failing after its repo was made** said "nothing was run": `-b` of a missing branch is now checked before
  the repo is made, and a later failure says where the repo was left and how to start again (git removes it; the
  broker doesn't remove a recorded repo).

Nits taken: the scheme `HTTPS://` in capitals; a remote's first URL (git's), not its last; a short name tried as a tag
before a branch (git's order); `--prune` with a refspec refused with the way; a remote branch named `HEAD` never
written over `refs/remotes/<name>/HEAD`; the staging repo's path out of the fetch profile's errors; the wait after a
timeout's group stop bounded (a child outside the group, an ssh master, could hold the pipes). Left, said here: a clone
from another URL writes `refs/remotes/origin/*` but no `remote.origin.url` (the config op takes only the registry's),
so a fetch inside it names the URL; `--single-branch` is accepted and changes nothing; the remote's configured
`fetch`, `prune` and `tagopt` aren't read (the broker's refspecs and the flags decide); `brunna push` and the broker
share the owned repo without a common lock (separate namespaces; a collision on its config's first write or on
`packed-refs` fails one call, which can be run again); the staging repo and the bundle have no size cap besides the
call's deadline.

**The live check (12-03).** `bin/policy.py`, `bin/sandboxed-run`, `bin/isolation.py`, `bin/registry.py` and
`bin/runtime_claude.py` are byte-identical to main. `bin/seatbelt.py` only gains `git_fetch_profile` and
`RESOLVER_SOCKET`. For all 32 registered projects, the renderings were compared back to back from the same checkout,
`seatbelt.py` from main against the branch's: 76 renderings (the policy, the Claude settings, and each sandboxed
project's service profile per port and cap-run profile per capability, 12 Seatbelt profiles), all byte-identical. No
project has `enforce.git: platform`.

**Left before the owner switches a first project on** (the order of work, steps 3–6). `git_broker.FINISHED` stays
`False`, so the rebuild refuses every project and doctor's row stays `bad` until then:
- step 3: the hook forwarder, with the commit gate on it;
- step 4: each runtime's session rendering (PATH, the session socket rule, its canary);
- step 5: brunna's own git flows onto the broker (`project_git`'s write ops, memory sync, `merge-branch`,
  `with-lock.sh`, `sync-local-setup`, `session_worktree`, the runtime folder's deploy `git pull`);
- step 6: the service declared in the sandbox module (with the broker folder's socket deny rendered into every
  sandboxed project's profiles first, slice a's review S2), and a throwaway project switched on end to end.

**What switching on then involves** (the owner's decision 7, slice c):
1. the owner sets `enforce.git: platform` in the project's registry entry (owner-only; a `manifest.update` can't);
2. from then on, the broker answers "not rebuilt" and every git write in the project fails loudly;
3. the owner runs `brunna git-broker rebuild <project>`, which refuses while doctor's row for the project shows anything
   but "not rebuilt", and while the project has worktrees the platform doesn't know (`--accept-detached <path>` leaves
   one for the owner to re-attach);
4. `brunna git-broker restore` refuses while the switch is on: switching off is the owner's own edit.

After that, the owner's decision of 12-01 lets the project's Codex sessions count as confined (`runtime-codex.md`;
the order's step 7).

### Step 3 build list: the hook forwarder and the commit gate (12-03)

**Measured first** (12-03, real Seatbelt, Apple git, a throwaway repo; the profile was `(allow default)` plus
`seatbelt.exec_guard` with git's own programs and the hook named):
- **M1, the exec guard checks a script's interpreter too.** A hook script on the guard's list with `#!/bin/sh` fails
  with "cannot exec"; with `/bin/sh` also listed, `sh` re-execs `/bin/bash`, which is refused in turn. So a script
  forwarder means allowing a general interpreter (`sh` and `bash`, or Python) for every process under P1, which the
  nit after r3 ruled out. **A compiled helper on the list runs** (built with `xcrun cc`, 33 KB).
- **M2, a hook that the guard refuses is skipped silently.** Git takes it as not executable, makes the commit, exits 0
  and prints nothing. A forwarder that can't run would look exactly like a gate that passed.
- **M3, descriptors reach the hook.** Two pipe ends that the broker hands git on 3 and 4 reach the hook unchanged
  through git under the profile. The helper wrote its request on 3 and read its verdict on 4, and the verdict decided
  the commit (0 made it, 1 refused it). No socket is needed, so P1 keeps its no-network rules.
- **M4, what git hands a hook.** `pre-commit` gets no argument. `prepare-commit-msg` and `commit-msg` get the message
  file, `COMMIT_EDITMSG` in the request's git dir. `GIT_INDEX_FILE` is `index` for a plain commit, `index.lock` for
  `-a` and `next-index-<pid>.lock` for a pathspec commit, always in the request's git dir. With the broker's absolute
  `GIT_DIR` (re-measured after the review), both are `<GIT_DIR>/<name>` for a main checkout and a linked worktree
  alike. The working folder is the worktree's top.

**Slices.** Each merges on its own, and `FINISHED` stays `False` through all of them.
1. The forwarder, the platform's three checks on it (gate, commit gate, commit title), and the test runner's export
   into its own object folder.
2. The project's own hooks folder (open point A).
3. The token for hook tools inside a commit (lint-staged, the pre-commit framework), and `PRE_COMMIT_HOME` as a
   recorded scratch root (S7 above).
4. Named drivers (open point B, the old question 10).

**What the checks are for** (after the review, 1). The checks are what today's hooks give, no more. Against the
project's own processes they are advisory, as they are today: `commit --no-verify`, `update-ref`, `am`, a rebase or
a composed merge write commits and move refs without any hook, through the broker or outside it. The broker adds
two things:
- none of the project's code runs with git-dir write;
- the hooks that run are the platform's, which the project can't replace or remove.

`merge-branch` checks again before main moves. That `main` itself refuses every write but `merge-branch`'s is open
point D.

**Slice 1, built 12-03** (as listed here; what changed while building is under "Slice 1 as built"):
- **The forwarder.** `bin/git-hook-forwarder.c`, about 90 lines, would be the repo's first C. The nit after r3 named
  it ("or a compiled helper").
  - **The build** (after the review, 3): the broker builds it when it starts, and again when the source's hash
    changes. Nothing it reads is writable by a project:
    - clang by absolute path from `xcode-select -p`, never through `xcrun`, whose lookup cache is in the user's temp
      folder, which sandboxed projects write. Measured: clang's `-###` shows no `xcrun` call;
    - the SDK named with `-isysroot`;
    - `-fno-modules`;
    - `env -i` with a `TMPDIR` and `HOME` in `hubconf.private_tmp()`;
    - the output renamed into `<shared>/git-broker/etc/hooks/`.
  - Without the Command Line Tools the broker refuses to start, and doctor names them.
  - **The served hooks** are one copy per name, not a hard link (the review measured that the guard matches the path
    exec'd, not the inode): `pre-commit` and `commit-msg`. `pre-merge-commit` and `prepare-commit-msg` have nothing
    behind them and aren't served.
  - The exec guard gains one literal per copy, in every profile git runs under with the broker's `core.hooksPath`. A
    hook git runs anywhere else reaches the forwarder, which finds no descriptors and refuses (125), never a silent
    skip.
  - **The protocol:**
    - `BRUNNA_HOOK_FDS=<write>,<read>` names the pair the broker hands git;
    - it writes one request: a 4-byte length, then NUL-terminated fields (its name, whether `GIT_INDEX_FILE` is set,
      its value, its arguments), capped;
    - it reads one verdict byte and exits with it;
    - anything else exits 125, which refuses: a descriptor missing, a short write, end of file before the verdict;
    - it reads no stdin and prints nothing.
- **Which repos get hooks** (after the review, 5): only the recorded workspace repo and its linked worktrees.
  - Scratch repos and the fetch staging repo get `core.hooksPath` set to an empty folder. A test's commit in a temp
    repo is never gated, as today.
- **The self-check (M2).** The broker refuses to start until one commit in a scratch repo under P1 has reached it
  through the forwarder.
  - Per call (the review, 8): a commit that exits 0 with no `pre-commit` request has its ref put back by
    compare-and-swap, is refused, and is logged as a hook that didn't run.
- **The broker's side.** A served commit gets the two pipes.
  - The pump loop reads requests beside stdout and stderr. It ends when git exits, not at the request pipe's end of
    file: a detached child would hold the pipe (the review, 7). `-c maintenance.auto=false` joins `hardened()`;
    `gc.auto=0` is already in the broker's config.
  - **A request's paths** (re-measured under the broker's absolute `GIT_DIR`, 12-03):
    - every path is absolute, `<GIT_DIR>/<name>`;
    - the index name must be `index`, `index.lock` or `next-index-<digits>.lock`;
    - the message must be `COMMIT_EDITMSG`;
    - anything else is refused;
    - both are read through the git dir's descriptor without following links, capped (`INDEX_CAP`, `MESSAGE_CAP`).
  - **B2 and the gitlink check** move from `check_index`, which read `index` before git ran, to the in-flight index
    at `pre-commit`. The review measured `commit -a` committing a gitlink past the old check (6).
  - **The call's slot.** It is given back while a hook's verdict is computed, and taken again after. The gate's
    tests may call the broker themselves (scratch repos): with the slot held, `concurrency: 1` would deadlock
    (the review, 5).
  - **The timeout.** The call's timeout pauses while a hook runs. The hook has the runner's own limit.
  - **Stopping.** When the caller goes away, or the call is stopped, the hook's runner is stopped with git
    (its process group).
  - The hook's output goes to the caller's stderr, as a local hook's does today.
- **The checks** are `render-project-settings.wanted_hooks`' text, run by the broker:
  - **gate strict:** no commit on `main` or `master`. `MERGE_GATE` from a request is not honoured.
  - **commit_gate:**
    - the main checkout's `test-runner.py --index-stdin --project <name> --when commit|merge`, the moment taken from
      the branch HEAD names;
    - the in-flight index's bytes go on its stdin. The runner wraps itself into the project's sandbox
      (`run_as_project`) and hands them on, so no path of the broker's is opened there (the review, 2: built
      already);
    - `--project` makes the runner refuse when the folder's claimant is another project (the review, 10);
    - the export's own git is the real git, not the wrapper. It writes only the run folder, so it needs no broker.
      The tiers' git goes through the wrapper like any of the project's processes;
    - the verdict is its exit code: 0 passes, anything else refuses.
  - **commits: conventional:** `commit_title.py --file <copy>`, the hook's own program, so the title rule and, for
    brunna's own repo, the private-names check stay one program.
  - `pre-push` stays the owner's, since the broker pushes nothing.
- **The test runner's export** (built, 9cfab6ca):
  - every git it runs gets `GIT_OBJECT_DIRECTORY=<run>/objects`, with the repo's objects as an alternate;
  - `write-tree` reads a copy of the index;
  - nothing is written into the repo;
  - `--index-stdin` takes the staged bytes;
  - the characterization test (088efca2, before the change) pins each source's tree id and files.
- **`hook-write` in a switched-on project** (open point C): the broker's `core.hooksPath` already makes git ignore
  `.git/hooks`. The installer's writes move with step 5.

**Tests** (each refusal with its positive control; real Seatbelt, skipped on Linux):
- a commit with a failing tier is refused and a passing one is made, for plain, `-a`, pathspec and linked-worktree
  commits; for each, the runner saw exactly the in-flight index's tree;
- a bad title is refused under `commits: conventional`;
- the strict gate refuses a commit on `main` even with `MERGE_GATE` in the request;
- `commit -a` of a tracked file turned into a nested repo is refused (B2 on the in-flight index);
- a commit in a scratch repo runs no hook;
- with `concurrency: 1`, a gate whose tier calls the broker finishes;
- the forwarder fed garbage, a closed descriptor, or a verdict pipe closed early refuses the commit;
- a forwarder off the guard: the self-check fails and the broker refuses to start. Control: git skips the hook and
  commits (M2);
- a commit that ran no `pre-commit` has its ref put back;
- an index or message name outside the accepted forms, or a link in its place, is refused, and nothing is read
  through it;
- the build reads nothing from the user's temp folder (a planted `xcrun_db` is never opened);
- the live check: no project's rendering changes.

**After the blind design review (12-03).** The review found three blocking points, seven should-fix and four nits.
- **The index copy unreadable by the sandboxed runner** (blocking 2) is fixed: the bytes go on stdin.
- **The build through `xcrun`** (blocking 3) is fixed: the build above.
- **The checks are skippable** (blocking 1). They are, and they already are today with `--no-verify`. The section
  now says what the checks are for, and enforcing `main` is open point D.
- **Should-fix 4–8 and 10** are taken above.
- **Should-fix 9** is older than step 3. The pass store is in `<common>/brunna/`, which the project's sandbox writes,
  so a project could add a pass for a tree's key, and `merge-branch` reads the same store. It is reported apart (open
  point E); the broker's gate doesn't change it.
- **The nits are taken:**
  - the two unserved hooks are dropped;
  - M4 is re-measured under the broker's `GIT_DIR`;
  - M1 gains its second reason, below;
  - doctor names the Command Line Tools.

  M1's second reason: an allowed `sh` would also let any config-driven `sh -c` run under P1.

**Slice 1 as built (12-03).** Commits 088efca2 (the export's characterization test), 9cfab6ca (the export),
3213b22c (the runner's own git, `--project`) and 82684598 (the forwarder and the broker's side).
- **Changes while building:**
  - **The variable** is `HOOK_FORWARDER_FDS`, with no brand in it: the C program reads it, and the name ratchet
    keeps the platform's name out of literals.
  - **SIGPIPE.** The forwarder ignores it, so nobody reading the request is a 125 refusal, not a death by signal.
    Measured: -13 before.
  - **The guard.** The hook copies are on the exec guard of every profile, since they ride on `git_paths`. Only a
    commit in the project's own repo is given the hooks folder.
  - **The self-check** answers one verdict per served hook. It hung on the first try: `commit-msg` waited for a
    second byte after `pre-commit` passed.
  - **The put-back** also covers B2 for the forms whose index isn't the one checked before. A commit made with
    `--no-verify -a` whose tree holds a HEAD path or a gitlink is put back by compare-and-swap; a first commit's
    branch is deleted.
  - **The runner's later git** (`tiers.affected`'s diff) reads the run's object folder as an alternate, and gets
    its git (`real_git`) passed in.
- **After the blind code review** (nothing blocking; all five should-fix items taken, with tests):
  - **A detached HEAD** is checked and put back too (`update-ref --no-deref HEAD`). Before, it was skipped.
  - **The gate's runner is stopped with a grace** longer than the runner's own (`GATE_GRACE`), so it stops its
    tiers itself before the group is killed.
  - **A caller that went away is noticed** during a silent check: an empty frame every 5 seconds fails to send,
    and the runner is stopped.
  - **An unexpected error in a check** refuses the commit with its message, and git is stopped and reaped whatever
    is raised.
  - **Under `commits: conventional`, `commit-msg`** must have run as well as `pre-commit`, or the commit is put back.
  - **Nits taken:**
    - the put-back acts only on this call's commit (its parent is the HEAD from before);
    - after a request over the limit, the pipe isn't read any more;
    - the self-check kills its git at its timeout;
    - `GATE_TIMEOUT` covers the runner's worst case (slot wait, limit, grace, export);
    - `real_git` also skips a PATH folder named `git-wrapper`;
    - a repo with no index exports the empty tree, as before;
    - the second pipe's failure closes the first.
  - **Left, said here:**
    - the self-check runs under `(allow default)` plus the exec guard, not P1 (the guard is what it measures);
    - the build is reused by its marker (source and toolchain paths), not by the binary's digest or the
      toolchain's version;
    - the real runner driven by the gate for a sandboxed project is covered by the runner's own tests and the
      gate's, not end to end in one test.
- **Tests:** `tests/test_git_hooks.py`, 18 tests (real Seatbelt; the forwarder and the build on macOS), and
  `tests/test_test_runner.py`'s new ones. The broker's other suites, 142 tests, are unchanged and pass with the
  hooks in.
- **The live check:** no file that renders a project's settings or profiles changed against main (`policy.py`,
  `seatbelt.py`, `sandboxed-run`, `isolation.py`, `registry.py`, `runtime_claude.py`, `runtime_codex.py`,
  `render-project-settings.py`). No project has `enforce.git: platform`.

**The owner's decisions on A–E (12-03).** The owner answered "as recommended", so each point below is decided as
its recommendation says:
- A: `git_hooks: <tracked folder>` is a project field that `manifest.update` may set (slice 2);
- B: named drivers are the owner-only key `enforce.git_drivers: [<name>]` (slice 4);
- C: `hook-write` stops with step 5;
- D: in step 5, a switched-on project's default branch takes no ref write but `merge-branch`'s own fast-forward;
- E: the pass store moves where only the platform writes, for every sandboxed project, as a change of its own apart
  from step 3. Built 12-03 ("Open point E", below): a run started outside the sandbox takes no pass the project wrote.
  A session's own `merge-branch` runs inside the sandbox and still takes the project's own claims, as it could move
  main itself until D.

**Open points for the owner** (asked together, 12-03; slice 1 needs none of them; decided above):
- **A. The project's own hooks folder.** The registry key would be `git_hooks: <tracked folder>`. Those hooks run as
  the project in its plain sandbox, with the in-flight index's copy. **Recommended:** a project field that
  `manifest.update` may set, since it runs only what the project can already run.
- **B. Named drivers** (git-lfs and the like). A driver runs under P1, so it widens the exec guard by one program.
  **Recommended:** an owner-only key, `enforce.git_drivers: [<name>]`.
- **C. `hook-write`.** **Recommended:** it stops with step 5. Until then nothing is switched on, so nothing changes.
- **D. Enforcing the default branch.**
  - **Recommended:** in step 5, with `merge-branch` on the broker: in a switched-on project, every ref write to the
    default branch is refused, except `merge-branch`'s own fast-forward. That is broker-internal, never chosen by a
    request.
  - The other checks stay advisory, re-run by `merge-branch`.
- **E. The test pass store.** It is in `<common>/brunna/`, which a sandboxed project's sandbox writes; `merge-branch`
  takes a hit from it.
  - **Recommended:** passes recorded where only the platform writes, for every sandboxed project, switched on or not;
  - a change of its own, apart from step 3.

### Open point E: the pass store where only the platform writes (12-03, built)

**The hole.** `brunna test` (`bin/test-runner.py`) takes a recorded pass for a tree's key as a hit and skips the
tier. The store was `<common>/brunna/test-results.jsonl` (`tiers.Store`) for every project. That is the repo's git dir,
which a sandboxed project's sandbox writes, switched on or not (the git fence leaves `<repo>/.git/brunna/` writable).
So any process of the project could append `{"key": K, "ok": true, …}` for a tree it was about to commit or merge. The
next run that read the store then skipped the tests: the owner's commit hook, the broker's commit gate, or
`merge-branch` run from the owner's terminal.

**Who can say a tier passed.** A sandboxed project's tiers always run in its sandbox (`isolation.run_as_project`).
A run gets there in one of two ways:
- **wrapped**: the runner is started outside the sandbox and re-runs itself through `sandboxed-run`. That happens for
  the owner's terminal or commit hook, the git broker's commit gate, and the nightly run (below). The outer runner is
  the platform's process, out of the project's reach, and it sees the inner run start and end.
- **confined**: the runner is started inside the sandbox already: a session's `brunna test` or `merge-branch`, whose
  commands all run in it. No process outside the sandbox takes part. Everything such a run decides is the project's
  own word. A confined `merge-branch` fast-forwards main from inside the same sandbox, so the project could move main
  itself. That closes only with D, in step 5.

**As built.**
1. **The platform's store.** `hubconf.test_results(project)` is `<state>/test-results/<project>.jsonl`, in
   `hubconf.STATE`, which no sandbox of a project reads or writes (`policy.platform_state`; the hub root is in
   `deny_write`). It keeps the same format and the same `passed()` rule (30 days; a later nightly failure overrides).
   There is one file per project.
2. **A wrapped run talks to its outer runner, never to a store the outer believes.** The outer
   (`run_wrapped`) opens two pipes and hands them to the inner run as inherited descriptors (`pass_fds`), named in
   `TIER_RELAY_FDS` (`<keys>,<verdicts>`). The variable has no platform prefix, so `isolation.kept_env` never carries
   a starter's stale one. Pipes rather than files: they have no path a profile could deny, and they are read and
   written by threads, so they can't deadlock.
   - On the keys pipe the outer writes the keys that pass now in the platform's store (`Store.passing()`; none with
     `--force`).
   - The inner run takes the variable out of its environment and marks both descriptors not inheritable as its
     first statements, before any import of the platform's (`test-runner.py`, top). No tier, install or `cmd:` input
     gets them.
   - `tiers.RelayStore` takes hits only from those keys. It says hello first, then one JSON line per tier: the
     hits, and every pass or fail with its moment and output. It also writes each result into the repo's store, so
     the project's runs inside its sandbox keep their hits (the review's should-fix 3: otherwise the broker's commit
     gate and a session's `merge-branch` would never share a hit).
   - The outer reads what came back however the run ends: an exit, a signal, or a TERM (`Stopped`, after a grace).
     `tiers.verdicts` caps the bytes and coerces every line. A result counts only for the claimed project (by folder,
     `claimant`), the outer's own `--when`, and a 64-hex key. The output is kept as an opaque string of 300
     characters, which no reader opens. Anything else is dropped with a line on stderr.
   - **Fail closed:** an exit of 0 from a run that never said hello, or that claimed a hit it wasn't handed, is turned
     into exit 2, "nothing passed". A relay variable the inner can't read is a setup error (exit 2), never a fall back
     to the repo's store.
3. **Which run keeps which store** (`platform_store`, `relay_in`):
   - The outer keeps the platform's store only when it can: `.state` opens (`isolation.reads_blocked()` is false) and
     the folder is writable. A Linux session is one where it can't (the review's blocking 1). Landlock can't tell the
     session's own sandbox from others', so the session's run is wrapped from inside that sandbox. There the outer
     hands no relay, and the inner keeps the repo's store as a confined run does.
   - A confined run keeps the repo's store: its hits are the project's own claims, used only by runs that are the
     project's own anyway.
   - No wrapped run reads the repo's store.
   - **Decided by the owner (12-03, "keep"):** confined runs keep the repo's store and its hits. Taking no hits
     there would rerun a session's tests at every merge and every commit's lint, and it would buy nothing, since a
     confined `merge-branch` can move main itself until D.
4. **Sandboxed means `isolation.sandboxed()`** (the review's blocking 2). A project in `service_sandbox_exempt` has
   its services and jobs run unsandboxed as the owner, so its processes could write `.state` as well. Its runs aren't
   wrapped and keep the repo's store, as unsandboxed projects do.
5. **The nightly run is wrapped.** `registry.nightly_test_jobs` now starts `cd <workspace> && <py> -I -B
   test-runner.py --when nightly --force --rev HEAD` for every project, and the runner wraps itself. Before, the job
   was `sandboxed-run … test-runner.py`, a confined run whose failures never reached the platform's store, so "a
   nightly failure overrides" would have stopped applying to sandboxed projects.
6. **Unsandboxed projects and brunna itself keep the repo's store.** There is no boundary to defend: every process of
   theirs runs as the owner, unconfined, and can write `.state` as easily as `.git`. Moving them would change no one's
   reach. It would also make a worktree's throwaway platform (`testguard`) miss the passes the main checkout holds.
7. **The old records.** For a sandboxed project the platform's store starts empty and nothing is migrated from
   `<common>/brunna/`, since every record there may be forged and none can be told apart. The first wrapped run of
   each tree runs its tiers: a miss costs one run. The repo's file stays as the confined runs' store.
8. **The run log and the flaky log stay in the repo's git dir.** They are measurements the project's own runs and
   tiers write (`bin/run-tests` writes the flaky log from inside the tier), and the platform reads them as the project
   through `project_git` (`test-runs`, `flaky`). They decide nothing, since what counts as a pass is the store's alone.
   A project that forges them skews only its own waiting report. Their readers are unchanged.
9. **A rename** (`rename-project.sh`) leaves `<state>/test-results/<old>.jsonl` behind, so the renamed project's
   first wrapped run of each tree is a miss. A later project reusing the name would find records keyed by trees and
   run commands it never had.

**After the blind code review (12-03).**
- **Blocking: on Linux a tier could reopen the verdict pipe** through `/proc/<runner>/fd/N` (same uid, same Landlock
  domain, and Yama doesn't restrict the read-mode check). It could then write a pass for a tree it commits later,
  since `tiers.key`'s inputs are known in advance. Fixed: on Linux, an inner run handed a relay makes itself not
  dumpable (`prctl(PR_SET_DUMPABLE, 0)`) before it starts anything, so its `/proc` entries are root's. A child execs
  dumpable again. If the call fails, nothing runs.
- **Should-fix taken:**
  - A stream the outer can't take (no hello, or a hit it wasn't handed) records only its failures, whatever the exit
    code.
  - Outside every sandbox, a platform store that can't be written is a setup error (exit 2), never a fall back to the
    repo's store.
  - The verdict pipe is drained to EOF past the cap, so a writer is never left blocked.
  - On TERM the outer ignores a second TERM, waits `GRACE` (inside the broker's `GATE_GRACE`), then kills, and records
    what it got.
  - **Tests:**
    - the tier fails if it sees the relay's variable or any inherited pipe (a positive control showed the check
      catches both);
    - a forged stream's passes and a silent run's passes aren't recorded;
    - an unreadable relay and an unwritable platform store run nothing.
- **Nits taken:** `passing()` reads the file once.
- **Left:**
  - the relay's problem lines are English inside a translated sentence;
  - on Linux, a `STATE` inside the temp area (only a test's throwaway platform puts it there) is in Landlock's reach,
    as `isolation.reads_blocked` already says for that layout.

**Residual, said here.** The verdict comes from the platform's runner inside the project's sandbox, which shares the
sandbox with the tier's own processes. The descriptors are never inherited. On macOS `task_for_pid` isn't allowed in
the profile. On Linux the runner is not dumpable. A tier that still found a way into that process could lie about a
result. That is the same trust the broker's commit gate already gives the inner runner's exit code. And a tier is the
project's code anyway: `run: true` passes everything. The store's job is narrower: a tree passes only where its
declared tier ran on it.

**Tests** (`tests/test_test_runner.py`, `tests/test_registry_v2.py`):
- With real Seatbelt, a wrapped run records its pass in `<state>/test-results/demo.jsonl` (and in the repo's store
  for the project's own runs). The next wrapped run is a hit. With the platform's store gone and the repo's pass for
  the very same key still there, the tier runs again.
- With real Seatbelt, a run inside the project's sandbox keeps the repo's store, takes its own earlier pass, and
  writes nothing to the platform's store.
- The relay, with no sandbox needed (so `bin/linux-test` runs it):
  - a run that says nothing passes nothing (exit 2), and one that never said hello records no pass;
  - a relay that can't be read, or a platform store that can't be written, runs nothing;
  - results go into the platform's store;
  - a hit for a key not handed over is refused, while one handed over is taken;
  - another project's or another moment's result, or a bad key, is not taken;
  - a failure still overrides an earlier pass.
- The nightly job's command is the runner itself in the workspace, isolated, not `sandboxed-run`, for a sandboxed
  project too.

### Step 3 slice 2: the project's own hooks folder (12-03)

Owner point A, decided: `git_hooks: <tracked folder>`, a project field that `manifest.update` may set. Written before
building; "After the blind design review" at the end says what the review changed, and the list above it is already
the changed one.

- **The registry key.** `git_hooks` is a path relative to the worktree's top: not absolute, no `..`, nothing at or under
  `.git`, never empty. It is in `TOP` (v1 and v2), in `contracts/project.v2.schema.json` with an example, and in the
  `registry.py` header. It is not a security field, since what it names runs only where the project's own code already
  runs. In a project that isn't switched on (`enforce.git` not `platform`) it does nothing; that project's git reads
  its own `core.hooksPath` as today.
- **The served hooks** become `pre-commit`, `prepare-commit-msg`, `commit-msg` and `post-commit`, one forwarder copy
  each. Every one first runs the platform's check for that name, if there is one; then the project's hook, if
  `git_hooks` is set. A served name with nothing behind it passes at once.
  - The self-check answers one verdict per served hook (four for its commit), and expects the four names in git's
    order.
  - Arguments, as git gives them (measured by the review): `pre-commit` and `post-commit` none, `commit-msg` one (the
    message file), `prepare-commit-msg` one to three (the file, then `message`, `template`, `merge`, `squash` or
    `commit` and, for `commit`, `HEAD`). Anything else is refused.
  - As in git, `prepare-commit-msg` and `post-commit` run under `--no-verify` too; `pre-commit` and `commit-msg` don't.
  - Not served, and so not run for a switched-on project: every other hook name (`pre-merge-commit`, `post-checkout`,
    `post-merge`, `post-rewrite`, `reference-transaction`, `pre-push`…). The commits the broker's composed operations
    make (merge, cherry-pick, revert, rebase) run no hook at all, so the project's `commit-msg` doesn't run on them,
    unlike local git. The broker pushes nothing. This is said in the key's description in the registry header and the
    contract; the project rules for switched-on projects come with the step that switches one on.
- **The order:**
  - `pre-commit`: the project's `pre-commit` first; then, read after it, B2 and the gitlink check, the strict gate and
    `commit_gate`'s tests. For a plain commit git doesn't hold `index.lock` during `pre-commit` and reads the index
    again after it (measured by the review), so the platform's checks read what is committed, not what was there
    before the project's hook. A refusal anywhere ends it;
  - `prepare-commit-msg`: the project's only;
  - `commit-msg`: the project's hook first, which may rewrite the message; then the title check under
    `commits: conventional`, on the message as it is after the project's hook;
  - `post-commit`: the project's only. Git ignores its exit code, and so does the broker; its output reaches the caller.
- **How the project's hook runs.** Never by the broker itself, and nothing of the project's folder is touched with the
  broker's authority (the folder is the project's to fill, links included):
  - A platform launcher, `bin/project-hook.py`, runs inside the project's sandbox through `isolation.wrap(project,
    <worktree top>, …)`, the way a sandboxed service or job runs. Its environment is built from nothing by
    `isolation.kept_env` over a fixed dict (PATH, LANG, HOME); `sandboxed-run` adds the project's tool caches, its
    `git` wrapper and its socket. Nothing of the broker's environment, and no descriptor: the forwarder's pipes and the
    caller's connection are closed in the child (`close_fds`).
  - On its stdin the broker writes two framed byte strings: the in-flight index (every served hook: git gives
    `GIT_INDEX_FILE` to the message hooks too), and the message (`prepare-commit-msg`, `commit-msg`). The launcher
    writes them into a fresh folder under `<workspace>/.brunna/hook/`, which only that project's sandbox writes, and
    gives the hook that folder as `TMPDIR`. Never the shared temp area: every sandboxed project writes it as the same
    user, so another project could read the copies or change the message between the hook and the read-back (the
    review's blocking finding). The broker passes the workspace and the `git_hooks` value as arguments, since the
    launcher can't read the registry inside the sandbox; it creates nothing there itself.
  - Inside the sandbox it looks up `<top>/<git_hooks>/<name>`. Missing or not executable passes, as git skips such
    a hook. Otherwise it runs it with git's arguments (the message's path replaced by its copy's), `GIT_INDEX_FILE`
    set to the index copy, no `GIT_DIR`, cwd the worktree's top, stdin empty, stdout sent to stderr (as git runs a
    hook), in a session of its own.
  - The hook's output goes through the launcher (a pipe of the launcher's, relayed to its stderr). The launcher waits
    for the hook to exit, not for its output to end; then it kills the hook's process group, so a child the hook left
    running (common in `post-commit`) holds neither the commit nor the broker (the review, 2).
  - It ends by writing one status frame on its stdout, which carries nothing else: the hook's exit code, then the
    message as the hook left it. No status frame means the sandbox didn't start or the launcher failed: the commit is
    refused with what `sandboxed-run` said, never passed (the M2 class). For `post-commit` the commit is already
    made, so the broker only says that the project's hook couldn't run.
  - The hook's limit is `GATE_TIMEOUT`; it is stopped with its process group at the limit, or when the caller goes
    away (slice 1's `child`). The call's slot is released meanwhile, as for the platform's checks.
- **The message written back.** When the status frame's message differs from what the broker sent, the broker writes it
  into `<GIT_DIR>/COMMIT_EDITMSG` through the git dir's descriptor: opened `O_WRONLY | O_NOFOLLOW | O_NONBLOCK |
  O_CLOEXEC`, never created and not truncated by the open; then `fstat` must show a regular file with one link, owned
  by the broker's user, before `ftruncate` and the write (the review, 5: a hard link would carry the owner's write to
  another file, a FIFO would block the open). Capped at `MESSAGE_CAP`; over it, the commit is refused. Git reads the
  file again after both message hooks, even with `-m` (measured by the review), so the commit gets the edit, as it
  would locally. Truncate-then-write isn't atomic: a broker that dies between them leaves an empty message, which
  git refuses.
- **Nothing changes the worktree's git state while its commit runs** (the review, 3 and 4). From the commit's start
  until git exits, the broker refuses every other write request for that worktree's git dir (its index, its HEAD),
  from the hook or from anything else of the project's, with the reason; another worktree's git dir isn't held. The
  review measured a `pre-commit` hook's `git add` (forwarded, no `GIT_INDEX_FILE`) reaching the real index of a
  plain commit, and its `git symbolic-ref HEAD` sending the commit to another branch past the strict gate; and a
  `post-commit` `git switch` taking HEAD away before the put-back is decided. A `git commit` from a hook is refused
  the same way, so commits don't nest. The index copy is the hook's to change, and nothing is read back from it. A
  hook that stages its fixes (lint-staged, husky's usual pair) fails loudly until slice 3's token lets exactly those
  through.
- **Measured in the tests, before the code that relies on it** (M5): under the real project sandbox, a hook running
  `git diff --cached --name-only` with `GIT_INDEX_FILE` at the copy lists the in-flight content of a plain, an `-a` and
  a pathspec commit (the blobs are already in `.git/objects`, which the sandbox reads). The same hook writing into
  `.git` is refused; the positive control writes into its own temp folder.

**Tests** (real Seatbelt, skipped on Linux; each refusal with its positive control):
- a project `pre-commit` exiting 1 refuses the commit, and exiting 0 lets it through, for a main checkout and a linked
  worktree;
- the hook sees the in-flight index (M5), for plain, `-a` and pathspec commits;
- a `commit-msg` hook that appends a trailer: the commit's message has it. Under `commits: conventional`, a hook that
  rewrites a good title into a bad one is refused;
- a `prepare-commit-msg` hook's edit reaches the commit;
- a `post-commit` hook that fails: the commit stands, and its output reaches the caller; one that leaves a child
  running in the background: the commit returns at once;
- a `prepare-commit-msg` hook gets git's arguments for `-m`, `-C` and `--amend`; it and `post-commit` run under
  `--no-verify`, `pre-commit` doesn't;
- the message hooks see the in-flight index under `-a`;
- a `pre-commit` hook's `git add`, `git symbolic-ref HEAD` or `git commit`, and a `post-commit`'s `git switch`, are
  refused while the commit runs; the control: the same calls after it go through;
- the hook's copies are in the project's own `.brunna/hook/`, not the shared temp area;
- no `git_hooks`, or a folder without that hook, or a hook that isn't executable: the commit is made, as with git;
- the hook can't write the git dir (an attempt to write a file inside `.git` fails; the control writes in its temp
  folder) and doesn't see the broker's environment (a marker variable set in the broker's environment is absent);
- the sandbox refusing to start (a project whose policy can't be applied) refuses the commit;
- a `COMMIT_EDITMSG` replaced by a symbolic link, a hard link or a FIFO before the write-back: nothing is written
  through it, and the broker doesn't block;
- registry validation: absolute, `..`, any component that folds to `.git`, and empty are refused; `manifest.update`
  can set it.

**The live check:** the renderings of every project on this machine (`render-project-settings --report`, the
services' units, the policy each project's sandbox gets), compared byte for byte before and after the change, since
this slice touches `registry.py`. No project has `enforce.git: platform`.

**After the blind design review (12-03).** One blocking finding, five should-fix and seven nits; all are taken above.
- **The copies in the shared temp area** (blocking): moved to the project's own `.brunna/hook/`.
- **Should-fix:** a hook's background child (the launcher waits for the exit, then kills the group); the project's
  hook changing the index or HEAD under the platform's checks, and `post-commit` moving HEAD before the put-back (the
  worktree's git state is held for the commit, and the project's `pre-commit` runs first); the write-back through a
  hard link or a FIFO (`fstat` before writing); the message hooks' arguments and their index.
- **Nits taken:** `post-commit`'s wording, the `--no-verify` behaviour, the composed operations' commits, the `.git`
  folding rule, nested commits, the non-atomic write-back, and the arguments the launcher needs.
- **Git under P1 and a hard-linked `COMMIT_EDITMSG`** (the review's note on 5): a link planted before switch-on
  doesn't survive it, since the rebuild makes a fresh git dir and copies no `COMMIT_EDITMSG`; after it, the project
  can't write the git dir.

**Slice 2 as built (12-03).**
- **Where:**
  - `bin/project-hook.py`, the launcher;
  - `Gate.project_hook` and `Gate.sandboxed` in `bin/git_hooks.py`;
  - `Broker.holding`, `in_commit` and `write_message` in `bin/git_broker.py`;
  - the key in `bin/registry.py` and both project contracts.
- **The self-check** now parses every request of its check commit: one `pre-commit` for the refusing verdict, and the
  four served names in git's order for the passing one.
- **Changes while building:**
  - `Gate.child` takes the environment and, for the launcher, collects stdout as the status and relays only stderr.
  - The hook's run is one seam, `Gate.sandboxed(argv) → (argv, env)`, which is `isolation.wrap` live.
- **Tests:** `tests/test_git_hooks.py` gains `ProjectHooks` (7), `Sandboxed` and `WriteBack`.
  - `ProjectHooks` runs the real launcher and real hooks under the project's own service profile in real Seatbelt,
    with the seam pointed there: the live `sandboxed-run` reads the machine's registry, where a throwaway project
    isn't. `Sandboxed` checks the live seam's argv and environment.
  - M5 held as the list says. Plain, `-a` and pathspec commits each showed their own in-flight content, and the
    `.git` write was refused, with the temp-folder write as the control.
  - `Hooks`' setup moved into `HooksBase`, so `ProjectHooks` doesn't run `Hooks`' tests again.
- **The live check:**
  - `render-project-settings --report` gave the same bytes before and after;
  - so did every project's `policy.policy`, as JSON;
  - no project has `enforce.git: platform` or `git_hooks`.

**Slice 2, after the blind code review (12-03).** One blocking finding and two should-fix; all taken, with tests in
`ProjectHooksReview`.
- **A call accepted before the commit began ran inside it** (blocking). The early refusal happened before the call's
  stdin and its slot, which can both be long, and the gate frees the commit's slot while its hooks run.
  - Now every call but a commit is checked again as it starts running (`Broker.writing`) and counted while it runs.
  - A commit doesn't start while another call runs in that worktree (`holding` refuses it, with the reason).
  - Both checks are one step under the broker's lock.
- **A hook past its limit kept running** (should-fix, reproduced by the review). The broker's stop reached only the
  launcher's group. The launcher now handles SIGTERM and SIGHUP: it kills the hook's group and removes its copies.
- **A `post-commit` moving the branch from another worktree** (should-fix). The broker already refuses that move
  ("checked out in a worktree", now in a test). As a second line, the commit checked after git exits is the one HEAD
  named when `post-commit` ran (`Gate.made`), not whatever the branch names after.
- **Nits taken:**
  - the launcher reads the message copy without following a link or blocking on a FIFO;
  - the status is capped exactly;
  - any failure to wrap refuses the commit.
- **Left, said here:**
  - The hook gets the owner's `HOME` path through `kept_env`, as the test runner's tiers do; the sandbox doesn't let
    it write there.
  - The live `sandboxed-run` path is tested only through its refusal, for a project not in the machine's registry.
    A whole hook run through it needs a registered project, so it waits for step 6's throwaway project switched on
    end to end.

### Step 3 slice 3: hook tools inside a commit (12-03)

S7's first half: lint-staged and the pre-commit framework, run from a project's own `pre-commit` (slice 2), work under
the broker as they do locally. `PRE_COMMIT_HOME` and the framework's remote hook repos are a separate merge after this
one (below). Written before building; the blind design review comes next.

**Measured first.**
- **M6, what the tools run** (lint-staged 16 and pre-commit 4.7, plain git, no sandbox, a relative `GIT_DIR`; a
  "fixer" rewrote the staged `.js` files). Every call carries git's `GIT_INDEX_FILE`, the in-flight index.
  - lint-staged reads with `diff --staged`, `ls-files` and `status`. It writes with:
    - `stash create` and `stash store`, its backup;
    - `add -- <paths>`, the fixed files;
    - `stash drop`;
    - in the partially staged case, `checkout --force -- <paths>` and `apply` (worktree only), plus
      `diff --output <gitdir>/lint-staged_unstaged.patch`, a file it writes inside the git dir.

    The commit got the fixed content in all three forms (plain, `-a`, pathspec), and the unstaged part survived.
  - pre-commit reads with `diff`, `diff-index` and `ls-files`. It writes with:
    - `write-tree`, objects only;
    - with unstaged changes, `checkout -- .` and later `apply` of a patch it keeps in `PRE_COMMIT_HOME`.

    A fixer that changes files fails the hook, as the framework means it to.
  - Limits: no sandbox, and `GIT_DIR` not absolute. Under the broker the in-flight index is always `<GIT_DIR>/<name>`
    (M4).
- **M7a, the in-flight index is readable in place** (the real project profile, 12-03). With `GIT_INDEX_FILE` at
  `index.lock` or `next-index-<n>.lock`, `diff --cached` reads it in place. `write-tree` fails at the fence
  (`<name>.lock`), so the tools' writes need the broker.
- Slice 2's index copy can't serve the tools: lint-staged's `diff --staged` after its `add` must see the `add`. The hook
  gets the real in-flight index, as git gives it.

**The build:**
- **The project's hooks get git's `GIT_INDEX_FILE`** (`<GIT_DIR>/<name>`), not a copy, in every served hook. The
  launcher no longer writes an index copy; the message copy stays. Reads run in place (M7a).
- **The window.** While the project's own `pre-commit` runs, and only then, the commit's hold has one opening.
  - A forwarded call whose `GIT_INDEX_FILE` names exactly this commit's in-flight index (`<GIT_DIR>/<name>`, the name
    from the `pre-commit` request, resolved against the call's working folder) goes through.
  - It must be in the same worktree, of the same project, and of an allowlisted form. Every other call is refused as
    in slice 2.
  - When the launcher exits, the window closes. The broker then waits for the window's calls still running before the
    platform's checks read the index, so what the checks read is final.
- **No token.** S7's token would be in the hook's environment, which any process of the project can read during the
  window, so it would add nothing to "names the in-flight index, during the window". The window and the allowlist are
  what hold.
- **The allowlist** (M6's writes, nothing more):
  - `add [-- <paths>]`, `write-tree`;
  - `stash create`, `stash store`, `stash drop`;
  - `checkout [--force] -- <paths>`, which changes the index and the worktree for those paths only;
  - `apply` without `--index` or `--cached`, which writes the worktree only.
  - Refused in the window, each with a test, as anything that moves HEAD or a branch: `switch`, `checkout <branch>`,
    `reset`, `symbolic-ref`, `update-ref`, `commit`, `merge`, `rebase`, `stash push`/`pop`/`apply`, `branch`.
- **The wrapper.** A call whose only selector is `GIT_INDEX_FILE` and whose form isn't a read is forwarded with that
  variable (`git_allow`: `GIT_INDEX_FILE` leaves `ENV_SELECT` for a write form). Reads still run in place. Outside a
  window the broker refuses such a call with the reason ("only a commit's own pre-commit hook writes its in-flight
  index"), where before it failed at the fence.
- **The in-flight index in the broker's operations.**
  - The P1 ones (`add`, `write-tree`, `stash create/store/drop`) run with `GIT_INDEX_FILE=<GIT_DIR>/<name>`. Git takes
    `<name>.lock` itself, as it did in M6.
  - The composed `checkout -- <paths>` takes `<name>.lock` (not `index.lock`, which git holds for `-a`), and renames it
    over `<name>`. `Compose` takes the index name, `index` by default, and its other uses are unchanged.
  - A plain commit's in-flight index is `index` itself, so its calls are today's operations.
- **lint-staged's patch inside the git dir:** asked of the owner (m12032234-87c8). The default, built now: refused. The
  `diff --output` into the git dir runs in place and fails at the fence. The project rules for switched-on projects
  name `--no-hide-partially-staged`.

**Tests** (a script hook replays M6's exact sequences; the real tools aren't installed in tests; one manual run of
each real tool is recorded here when built):
- lint-staged's sequence: plain, `-a` and pathspec commits get the fixed content, with the unstaged part preserved;
- pre-commit's: `write-tree` and `diff-index`, its `checkout -- .` and `apply` with unstaged changes;
- in the window, each refused form is refused, and HEAD and the branch don't move;
- outside the window (a `commit-msg` hook, after `pre-commit`, another worktree's process), a call naming the
  in-flight index is refused;
- a call naming another index (`index` during `-a`, a file elsewhere) is refused;
- the platform's checks read the index after the window's calls end: a fixer's change is what `commit_gate` sees.

**`PRE_COMMIT_HOME` and remote hook repos** (a separate merge after this one):
- set only for `enforce.git: platform` projects, so no live rendering changes;
- the framework's clone of a remote hook repo measured under the broker before it is designed.

**Slice 3, after the blind design review (12-03).** Two blocking findings, four should-fix and five nits. What changed
from the list above:
- **The window closes, then drains, on every way out** (blocking 1). Before, the drain came only before the platform's
  checks, so a hook that failed or timed out let its calls run on. Git then rolled `index.lock` back and a late `add`
  left a stale one that the project can't remove.
  - `Broker.close_window` closes at once, then waits for the window's calls.
  - A call is admitted only by `window_call`, under the lock, while the window is open; the early check in `_serve` no
    longer decides.
  - A drain that doesn't finish refuses the commit.
- **The tools' real calls** (blocking 2):
  - `-c submodule.recurse=false|0` and `-c core.autocrlf=false` are inert, so they are accepted;
  - a pathspec commit's window also takes `index.lock`, for lint-staged's second `add` into the real index;
  - `rm --cached` and `add --intent-to-add` are in the window, for pre-commit's intent-to-add case;
  - `checkout -- <paths>` from the index now writes only the paths that differ in the worktree, as git's does. Before, it
    forced every match, and a tracked control file (`.claude/…`) refused pre-commit's `checkout -- .`.
- **Every read and write of `Compose` is pinned to the call's index** (should-fix 1): `Compose.idx` and `lock_name`; P1's
  calls without an index get `GIT_INDEX_FILE=<GIT_DIR>/<idx>`. The review measured git's own `checkout -- .` in a
  pathspec commit restoring from next-index.
- **`GIT_INDEX_FILE` never enters the call's environment** (should-fix 2). `git_allow` carries it apart
  (`Call.index_file`), and the broker sets the absolute `<GIT_DIR>/<name>` itself.
- **Only an absolute name in a git dir** (should-fix 3, 4). `git_allow.index_file` takes `GIT_INDEX_FILE` only as
  `…/.git/[worktrees/<n>/]<index name>`. A relative name or a temp index elsewhere still runs in place as before, so a
  `read-tree` into `$TMPDIR/x` works.
- **The token is dropped,** as the list says; the review agreed.
- **Nits:** the op names; `checkout <rev> -- p` is outside the window; `<name>.lock.lock` is unlinked by name. A plain
  commit's hook that unsets `GIT_INDEX_FILE` before writing is refused, unlike local git. A pathspec commit leaves the
  real index holding what lint-staged's second `add` put there, as locally.

**Slice 3, measured with the real lint-staged 16 under the broker (12-03),** in a one-off test, not committed:
- plain, `-a` and pathspec commits: the fixed content is committed, and the backup stash is dropped;
- a partially staged file with `--no-hide-partially-staged`: it passes, and the unstaged part is committed with the
  fix. That is that option's own behaviour;
- a partially staged file with the default: the patch write into `.git` is refused, so lint-staged fails and the commit
  is refused. Its revert (`reset --hard HEAD`, `stash apply --index`) is refused too, so the unstaged line was gone from
  the worktree and only in the backup stash.

  So the owner's question was asked again with these facts (m12032257-b881, replacing m12032234-87c8). Whichever the
  answer, lint-staged's revert path is built next in this slice: `reset --hard HEAD` and `stash apply --index` in the
  window.

**Slice 3, built so far:** `Broker.open_window`, `close_window`, `window_call` and `window_refusal` (`WINDOW_OPS`);
`git_allow.index_file`; `Compose.idx`; the launcher's `--index-file`. Tests (`HookTools`, real Seatbelt):
- lint-staged's sequence in plain, `-a`, pathspec and linked-worktree commits; the commit gate's tree is the fixed one;
- pre-commit's staged-files-only dance, with a tracked `.claude/` file;
- the window's refusals: `reset`, `switch`, `symbolic-ref`, `update-ref`, `commit`, `checkout <rev> --`, `stash apply`,
  `branch`, `apply --index`, another index name, a relative name, an add from `commit-msg`; and the control, a temp
  index in place;
- the close and the drain.

**Slice 3, lint-staged's revert, and the partial case made safe (12-03).**
- **The revert path is in the window** (lint-staged's failure path), so a failing task leaves the index and the
  worktree as they were. Measured with the real lint-staged: the fixer's edit was undone and the backup was dropped.
  - `reset --hard HEAD`: exactly that form. In the window it sets the in-flight index and the worktree to HEAD; HEAD
    and the commit's git state (`ORIG_HEAD`, `MERGE_HEAD`) are left as they are.
  - `stash apply --index <stash>`: `Compose` gains `--index`. The stash's staged change is merged onto HEAD's tree and
    becomes the next index, through `transition`'s stage-0 entries; a conflict in either stops it before anything
    moves.
- **No `checkout --force` in the window.** Measured with the real lint-staged 16, the partially staged case went:
  1. it saves the unstaged part as a patch in the git dir, which is refused;
  2. it still hides that part with `checkout --force -- <file>`, before any backup stash exists;
  3. the unstaged line was gone.

  With `--force` refused, its run fails with nothing changed (measured: the index and the worktree as before). Only
  lint-staged's hiding uses that form; pre-commit's `checkout -- .` has none. The owner's question was corrected to
  these facts (m12032307-108b, replacing m12032257-b881). **The owner decided 12-03: refuse.** A partially staged file
  fails lint-staged's run with nothing changed, and the project rules for switched-on projects say so (stage the whole
  file, or none of it). The platform writes nothing into `.git` for lint-staged, and `--force` stays out of the
  window.
- **Tests:** `HookTools.test_lint_staged_revert_puts_index_and_worktree_back` (plain and `-a`), and the refusal list
  with `reset --hard HEAD~1`, `reset --soft HEAD` and `checkout --force --`.

**Slice 3, after the blind code review (12-03).** Nothing blocking; three should-fix and five nits, all taken.
- **`checkout -fq -- <path>` got past the `--force` refusal** (reproduced by the review). The rule now reads the parsed
  options.
  - Plain `checkout -- <path>`, served for pre-commit's dance, also drops a path's unstaged change, as git's does. The
    window doesn't make a hook's own destructive checkout safe; it stops lint-staged's unsaved hide only.
- **The refusal test now checks each case.** Each refused form has a real target (a stash that exists, a patch that
  exists) and its own expected message. `apply --index` is refused by the wrapper before the window, with its own
  reason.
- **Tests added:**
  - the revert in a pathspec commit;
  - the unstaged path staying unstaged after a revert;
  - another worktree's process naming the in-flight index, refused.
- **Nits:**
  - **A call that outlived its window can't install.** `Compose.locked` asks `Broker.window_admits` under the broker's
    lock as it creates the lock file.
  - **`op_reset`'s window guard comes first,** before the `--soft`/`--mixed` branch.
  - **`checkout -- <paths>` from the index also writes assume-unchanged entries** that `diff-files` doesn't report, as
    git's does.
- **Left, said here:**
  - The window's calls take a slot like any call; the commit's own slot is free while its hooks run. With
    `concurrency: 1` and another session's call holding the slot, a hook's git waits; at the gate's limit the commit is
    refused, loudly.
  - `git_allow.index_file` forwards any absolute `…/.git/<index name>`, so a scratch repo's own index outside every
    workspace is now forwarded and refused. Before, a write there ran in place. A scratch repo's writes already go
    through the broker by its record (slice b), so nothing that worked through the platform is lost.

### Step 3 slice 4: drivers (12-03)

Owner point B, decided: an owner-only key, `enforce.git_drivers: [<name>]`.

**What is here.** Checked 12-03, by script, without naming projects:
- none of the 31 registered workspaces' `.gitattributes` selects a filter;
- the owner's global git config defines no filter or merge driver (read without includes then; the review's point:
  the build asks git with includes);
- git-lfs isn't installed.

So nothing on this machine needs a driver run, and none can be measured.

**What running a driver needs** (the design's two places disagreed: "under P1" and "through the forwarder in the
plain sandbox"). Neither fits git-lfs, the driver that matters:
- its clean filter writes `.git/lfs/objects`, a git-dir write the plain sandbox refuses;
- its smudge downloads from the LFS server, which P1 can't reach;
- it also installs hooks the broker doesn't serve (`post-checkout`, `post-merge`, `pre-push`).

Running named drivers is therefore designed when a project needs one, measured with its tool installed (installing
git-lfs is the owner's). Until then the key is accepted and validated, and says so.

**Built now: a difference is said, at switch-on and in doctor.**
- **What can differ.** The owner's git runs the drivers git defines (in any config scope) on the files the attributes
  select. The broker's git runs none: its config holds no driver, and the program of a driver in the repo's own config
  is refused by its exec guard. Its staging (a whole file where the owner's git stores an LFS pointer, say) and its
  merges would then differ from the owner's.
- **Asked of git itself, as the project:** `project-git-job.py drivers` runs in the project's repo through
  `project_git`, never as the platform's git there.
  - **defined:** `git config --includes --get-regexp` over `filter.<n>.clean|smudge|process` and `merge.<n>.driver`.
    That covers every scope git reads there: system, global, XDG, the repo's own, with includes and `includeIf`.
  - **selected:** `git check-attr --stdin filter merge` over the tracked and untracked files. That covers every
    attributes source: the worktree's and the index's `.gitattributes`, the global attributes file, `info/attributes`
    and the system's. Up to 200,000 paths; past that the answer says the rest weren't checked.
- **The gap:** `git_broker.driver_gaps` is what is both selected and defined. A `diff` driver changes only what a read
  shows, and reads run in place, so it isn't counted.
- **Where it is said:**
  - `not_ready` lists each gap, so the rebuild refuses to switch such a project on;
  - doctor has a red row for each gap of a switched-on project, with a 30-second limit per project.

  Named in `git_drivers` or not, the gap stays, with the note that running a named driver isn't built yet.
- **A snapshot,** not a per-call check. A `.gitattributes` or a driver added after switch-on is said at the next doctor
  run; between them, the broker's staging differs without a word.
- **The key:** `enforce.git_drivers`, a list of names as the registry takes them (`[A-Za-z0-9_.-]`); it needs
  `git: platform`.

**Tests:** `tests/test_git_hooks.py` `Drivers` and `tests/test_doctor_rows.py`:
- the op, against real git, counts each source: an include, an `includeIf "gitdir:"`, the XDG config, the global
  attributes file, an untracked `.gitattributes`, and a driver name with `+`. A `diff` driver doesn't count;
- the gaps, and `not_ready` carrying them; a named driver; a partial answer; an unreadable project;
- the key's validation;
- doctor's row: none when git defines nothing that is selected.

**After the blind review (12-03).** Two blocking findings, four should-fix and four nits:
- **Blocking: both sides read less than git does.** The owner's config missed includes, `includeIf`, the XDG and system
  configs; the attributes missed the global attributes file and the worktree's `.gitattributes`. Both are now git's own
  answers in the repo, as above.
- **Should-fix:**
  - "never silently" overclaimed: now said to be a snapshot;
  - the repo's own config can define a driver: counted;
  - a regex misread driver names: git's output is read as it is;
  - the test class came after `__main__`: moved.
- **Nits:**
  - doctor's limit per project;
  - a comment misplaced in the registry;
  - the registry's name pattern, said;
  - the config test now goes through real includes.

**The live check:** `enforce` gains a key and no project sets it; every project's rendering and policy are compared
byte for byte.

### Step 5 build list: brunna's own git flows onto the broker (12-04)

**The inventory (12-04, read from the code, each argv put through `git_allow.classify`).**
- **Nothing in these flows asks yet whether a project is switched on.**
- **`project-git-job.py` runs the real git** (`GIT_BIN`), never the wrapper, so under the fence its writes fail with
  EPERM.
- **`sandboxed-run` puts the wrapper first on PATH for every run,** so the shell flows run as the project (memory-pull,
  sync-local-setup) already reach the broker, and are refused there.
- **`.agent-memory` is a linked worktree of the project's repo** (`worktree add --orphan -b agent-memory`), fenced like
  the rest. The memory bare repo is the platform's own.

What fails, and why:
1. **The memory flows** (memory-sync, git-sync-memory, `git-safe-push --memory`, memory-pull, sync-local-setup's
   `AGENT.md` commit). Their `-c core.hooksPath=/dev/null`, `-c merge.autoStash=false` and `-c rebase.autoStash=false`
   aren't inert. memory-sync's `fetch <memory bare>` is a path outside the project's reach.
   And the broker would gate a memory commit with the project's own hooks: it is a commit in its own repo.
2. **worktree-remove:** `-c status.showUntrackedFiles=all` and `-c core.fsmonitor=false` aren't inert.
   **session-worktree:** `checkout-index -a` isn't served.
3. **Not git at all, but writes into the git dir** (fenced):
   - hook-write and hook-remove (owner point C);
   - the `info/exclude` writes (render-project-settings, cap-runner, skills_sync, lease-runner);
   - remove-dep's marker;
   - with-lock.sh's and `memory_paths`' lock folder;
   - merge-branch's lock.
4. **merge-branch:**
   - `merge --ff-only --no-overwrite-ignore`: an unknown option;
   - its dry-run worktree inside `<common>/brunna/`, whose `.git` gitfile the fence refuses;
   - nothing yet keeps the default branch to merge-branch's own fast-forward (owner point D). `update-ref` or
     `branch -f` of `main` are plain P1 calls today; `branch-delete` and session-worktree's undo take any name.
5. **Bundles:** `bundle create` stays the platform's own. Those ops read, and stay jobs as the project, with their
   reads in place.

**Slices** (each merges on its own; `FINISHED` stays `False`):
- **5a, the memory branch.**
  - The broker knows a repo's memory worktree: the linked worktree on `agent-memory`, as the registry and
    `memory_paths` name it. A commit there runs no platform hooks, and is limited to what a memory branch may hold
    (`memory_paths`' rule, the same as `fetch_bundle`'s).
  - The memory flows' three `-c` keys are accepted and dropped: the broker sets its own hooksPath, and no autostash.
  - memory-sync's merge of the bare's branch becomes a broker op: the broker, as the owner, reads the platform's own
    bare repo and fetches it into the project's repo under P1.
  - project-git-job's `GIT` is the wrapper for a switched-on project.
- **5b, the worktree ops.**
  - worktree-remove's two `-c` keys are accepted and dropped.
  - session-worktree uses the forms the broker serves: `checkout -- .` in place of `checkout-index -a`.
  - branch-delete and the undo refuse the default branch.
- **5c, the platform's own files in a git dir**, as broker ops (written through the git dir's descriptor, no link
  followed):
  - `exclude-add`;
  - the lock folder, kept per worktree in the broker for a switched-on project (with-lock.sh and `memory_paths` take it
    through the broker);
  - hook-write stops for a switched-on project, its installer saying so, and its unchecked return code is checked;
  - remove-dep's marker moves to `<workspace>/.brunna/`.
- **5d, the default branch (point D).** In a switched-on project the broker refuses every ref write to the default
  branch: `update-ref`, `branch -f`, a merge, a commit on it, a rebase that ends there, a reset.
  - The one exception is a `land` op. It fast-forwards the default branch to a commit whose tree has a pass recorded
    in the platform's own store (open point E, built) for the `merge` moment. merge-branch, in a session or the owner's
    terminal, asks for it with the commit.
  - merge-branch's dry run moves to a worktree under `<workspace>/.brunna/`.
  - `--no-overwrite-ignore` is accepted.
- **5e, the runtime folder's deploy.** A project's own `deploy.sh` runs `git pull` through the wrapper; it is served as
  `pull-net` under the push policy's remote rules. To measure with a throwaway service project.

**The live check, per slice:** no project's rendering changes; every new path is behind `git_platform`.

**Step 5, after the blind design review (12-04).** Two blocking findings, six should-fix and five nits; all are taken.
The list above stands with these changes.
- **B1: the default branch is guarded at one choke point, not per op.** Measured by the review on git 2.54 / APFS:
  `update-ref refs/heads/MAIN <older>` writes a loose `MAIN`, and `rev-parse main` then reads the older commit, so main
  is rewound.
  - The broker's checks compare names literally (`ref_ok`, `branch_ref`, `used_branches`). So slice b's
    checked-out-branch rule is bypassable the same way today. Nothing is switched on, so no live project is exposed,
    but it is a bug in merged code, fixed in 5d.
  - The list also missed:
    - a fetch into `:refs/heads/main` once main isn't checked out;
    - `branch -m/-M`, and `-D` then re-creating it;
    - `worktree add -B`, `checkout -B` and `switch -C`;
    - `symbolic-ref HEAD refs/heads/main` in a linked worktree, then a commit;
    - a pull on main.
  - **The fix:** a served `reference-transaction` hook on every git the broker runs in a switched-on project's repo
    (both hooks folders). In its prepared phase it refuses any update of a ref whose case-folded name is a protected
    one (`protected()`: the default branch, `agent-memory`). The review measured it catching a commit's write to main
    through HEAD, and its exit 1 aborting the write. Only the broker's own `land` passes, by a mark the broker sets
    for that one git it runs, never taken from a request.
- **B2: `land` runs the merge tiers itself.** A session's merge-branch writes only the repo's store, never the
  platform's (open point E), so trusting the platform's store would either never work from a session or reopen E.
  `land(commit)` does merge-branch's checks in the broker, as the commit gate does:
  - the fast-forward, with the old value as a compare-and-swap;
  - the changed paths from `main..commit`, and the registry's merge tiers, run wrapped as the project;
  - merge-branch's refusals: a memory tree, a branch named `agent-memory`, the commit titles under
    `commits: conventional`.

  This is point D's "broker-internal, never chosen by a request": the request only asks; the broker decides.
- **Should-fix:**
  1. `tiers.verdicts` accepts a pass for any well-formed key. With `land` running its own tiers the store isn't trusted
     for landing, but the outer side should still accept results only for the keys it computed (a change of its own,
     E's follow-up).
  2. project-git-job goes through the wrapper per call, for writes only; bundles and reads stay in place.
  3. The memory worktree is identified by the admin dir the platform recorded, not by branch name. Its whole tree is
     checked (`tree_problems`). Removing or renaming it, or its branch, is refused. The project's own `git_hooks` don't
     run on memory commits.
  4. The memory merge's bare repo comes from the registry for the claimant project, never from the request.
     memory-pull's `memory_ff` is covered too.
  5. The lock op is its own lock table, never `wt_locks`. Waiting holds no slot, the lock is released when the
     connection closes, and every wait is bounded. merge-branch's wait gets a limit.
  6. The order is 5c (the files and locks) first, then 5a, 5b, 5d, 5e. 5b's default-branch refusal goes into 5d's one
     guard. 5d's guard is the workspace repo's, and the runtime clone's pull is 5e's. A pull on the workspace's main is
     refused, and said.
- **Nits:**
  - the dropped `-c` keys change nothing (`--untracked-files=normal`, `core.fsmonitor=false`, no autostash);
  - the store has no moment, so a tier's pass counts whatever moment ran it;
  - `checkout -- .` runs at the worktree's top;
  - `/.brunna/` is excluded, and the marker there can be forged, harmlessly;
  - switch-on removes the old `.git/hooks/` files.

**Slice 5c as built (12-04).** For a switched-on project only; every other project's paths are as before. The live
check compared byte for byte.
- **The op lock** (`project_git.op_lock`) is `<worktree top>/.brunna/agent-hub-op.lock`, not the git dir's.
  - with-lock.sh asks `project_git.py op-lock`. When it can't ask, it takes the git dir's: that is right for every
    project not switched on, and for one that is, the fence refuses it.
  - `memory_paths.locked(folder, at)` takes the place its caller computed outside the sandbox (`--lock-at=`), so
    `memory_paths` stays standard library only.
  - A lock folder that can't be made is now said at once ("can't be made here"), instead of after 30 s as "still
    held".
- **merge-branch's lock file** is `<main checkout>/.brunna/merge-branch.lock`.
- **The pruned-dependencies marker:** `remove-dep` takes `top:<name>` and writes into the worktree's `.brunna/`.
  worktree-memory.sh reads both places.
- **The hook installer** installs nothing for a switched-on project (point C). `hook-write` and `hook-remove` are
  checked, so a refused write is said, never "installed".
- **`exclude-add`,** the broker's first operation that isn't a git command (`Broker.platform_op`), asked by
  `bin/broker_op.py` with the same proof of the project. It writes one line, at most 1024 bytes, with no control
  characters, through the common dir's descriptor: `info/` walked without following a link, a lock made exclusively,
  renamed over. project-git-job's `exclude` op asks for it when its sandbox names the broker's socket.
- **Tests:** `PlatformFolder` (the lock's place, `at`, the marker, the installer) and `PlatformOp` (`exclude-add`
  from the project's own profile: once, kept content, refused patterns, a link never written through, the fence's
  control).
- **After the blind code review (12-04).** One blocking finding, four should-fix and five nits:
  - **Blocking: the marker in a worktree's `.brunna/` would hold the worktree forever.** Unexcluded, it reads as
    uncommitted work (merge-branch refuses, a `git add -A` commits it); excluded, the cleanup took it for unknown
    ignored files. Now:
    - `.brunna` and `.agent-hub` are on the cleanup's rebuildable list;
    - switch-on's rebuild writes `/.brunna/` and `/.agent-hub/` into the new `info/exclude`;
    - the test runner adds its exclude through `exclude-add` when its sandbox names the broker's socket.
  - **Should-fix:**
    - `exclude-add` reads under its lock, one per repo in the broker, so no update is lost; a lock file left by a
      stopped broker is removed, not taken for another call;
    - it keeps the old bytes as they were (no decoding, split on `\n` only), refuses line separators git doesn't split
      on, and removes its lock on any failure;
    - merge-branch's lock file is opened without following a link or truncating, and a link in place of its folder is
      refused.
  - **Nits taken:** `top:.` and `top:..` are refused, and the docstring no longer claims a link-count check.
  - **Left, said here:**
    - `gate(remove_all)` leaves a switched-on project's `.git/hooks` alone, relying on the rebuild leaving none;
    - with-lock.sh asks by `$PWD`, so a caller with `GIT_DIR` set elsewhere would get that folder's answer. None does.

**Slice 5a as built (12-04).** The memory branch through the broker. For a switched-on project only; the live check
compared byte for byte.
- **project-git-job:** when its sandbox names the broker's socket, every git it runs goes through the wrapper, and
  memory_paths' plain `git` too, since the wrapper's folder goes first on PATH. Reads run in place there. Bundles keep
  the real git (`git(…, real=True)`).
- **The memory flows' `-c core.hooksPath=/dev/null`, `merge.autoStash=false` and `rebase.autoStash=false`** are
  accepted and not passed on (`git_allow.DROPPED_KEYS`); any other value is refused as before.
- **`symbolic-ref` with one name and only `-q`/`--short`/`--recurse`** is a read, run in place. It used to be refused for
  `--short`, which the memory sync's own checkout test uses.
- **The memory checkout** (`Broker.memory_worktree`): the linked worktree at `<workspace>/.agent-memory` of the
  project's own repo, on the memory branch.
  - A commit there runs no project hooks.
  - After it, the whole tree is checked against what a memory branch may hold (`memory_paths._problems`, read under
    P1), and a refused commit is put back.
- **`memory-fetch {track}`:** a broker op asked by `broker_op.py`, from the memory checkout only.
  - The bare repo comes from the registry (`paths.memory_bare`, or the default), never from the request.
  - The only tracking refs allowed are `refs/remotes/<name>/agent-memory` and the platform's own.
  - The bare is bundled by the platform's git, since it is the platform's own repo: a local fetch would run
    `upload-pack` through a shell, which P1's exec guard refuses. P1 fetches that one file, readable for this call.
- **The callers of `memory-fetch`:** project-git-job's memory sync, and memory-pull's `memory_ff` (`hubpaths.sh`), in
  place of their own fetch.
- **Tests:** `MemoryBranch` (real Seatbelt):
  - project-git-job's memory sync run as the project, end to end: committed, merged with what the platform's side has
    meanwhile, its bundle written, the project's gate never asked;
  - a memory commit holding code, put back;
  - `memory-fetch`'s refused refs, and its refusal outside the memory checkout;
  - the dropped keys, and another value still refused.
- **Left for 5d:** refusing to remove the memory worktree, or to rename or delete its branch (the one guard).
- **After the blind code review (12-04).** One blocking finding, three should-fix and four nits:
  - **Blocking: a memory commit held no lock on its worktree.** A call from a linked worktree switching HEAD to main
    (`symbolic-ref`, which the broker serves) landed a hook-free commit on main; the review reproduced both windows.
    Now every commit in the project's own repo holds its worktree (`holding`), and whether it is the memory checkout is
    decided inside the hold.
  - **`symbolic-ref HEAD -- <ref>`** writes (git takes the `--` away); a form with `--` is no longer a read.
  - **worktree-remove's `-c status.showUntrackedFiles=all` and `-c core.fsmonitor=false`** are dropped now, not in 5b.
    `checkout-index -a` (session-worktree) stays 5b's.
  - **Composed operations in the memory checkout** (a merge, `reset --hard`, `update-ref`) don't check the tree. That is
    defence in depth only: `project_git.fetch_bundle` refuses such commits before they reach the platform's repo.
  - **Nits:**
    - the bare is `policy.memory_bare` (the configured `git_origin`);
    - the bundle's timeout is an answer;
    - `memory_ff` without an upstream returns 1, as the merge did;
    - the memory checkout is told by its path and branch, not by a recorded admin dir. A worktree the project made there
      on that branch is the same thing in effect.

**Slice 5b as built (12-04).** For a switched-on project only.
- **worktree-remove's two `-c` keys** are dropped (built with 5a's review).
- **session-worktree** runs `checkout -- .` at the new worktree's top in place of `checkout-index -a`. The broker serves
  the former; both leave skip-worktree entries (the control files the sandbox may not write) unwritten.
- **The default-branch refusals** for branch-delete and the undo are 5d's one guard.
- **Test:** `SessionWorktree`. project-git-job's session-worktree runs as the project through the broker: the worktree
  is made, its files written, a tracked control file stays skipped and unwritten, and the worktree is clean.

### Slice 5d: the ref guard and `land` (12-04)

The review's choke point (B1), built without the broker in the loop.

**The ref guard.** A second small compiled program, `bin/git-ref-guard.c`, built like the forwarder, is the
`reference-transaction` hook of every git the broker runs in a switched-on project's own repo. It needs no pipe pair,
so P1, composed and network gits can all carry it.
- Git runs it at each phase with the updates on stdin (`<old> <new> <ref>`).
- In the `prepared` phase it exits 1, which aborts the whole transaction, when an update's name, case-folded
  (ASCII), equals one of `REF_GUARD_PROTECTED`. That list is the broker's `protected()` set (the default branch,
  `main`, `master`, the registry's branch) plus `refs/heads/agent-memory`.
- **Two exceptions, each set by the broker for one git:**
  - `REF_GUARD_LAND=1` for `land`'s own fast-forward;
  - `REF_GUARD_MEMORY=1` for a call in the memory checkout. Its writes to `refs/heads/agent-memory` pass; the default
    branch never does.

  (As built, these travel as `-c refguard.*` pairs, not environment variables: see "the ref guard as built".) Any
  other phase passes.
- **The hooks folders:**
  - `hooks/` (the forwarder's copies) gains a `reference-transaction` copy of the guard;
  - a new `guard/` holds the guard alone, for every other git the broker runs in the project's own repo: P1 ops,
    composed ops' P1, the network path's P1;
  - scratch repos keep `no-hooks/`.

  The exec guard gains the guard's copies, as it has the forwarder's.
- **The self-check** adds a case: an `update-ref` of a protected ref in a scratch repo under the guard must be refused,
  and the control passes with `REF_GUARD_LAND=1`.
- **What it closes:**
  - the case-fold rewind (`update-ref refs/heads/MAIN`);
  - `branch -m/-M/-f/-D` of main, and `worktree add -B` / `checkout -B` / `switch -C`;
  - a fetch into `refs/heads/main`;
  - `symbolic-ref HEAD refs/heads/main` then a commit (the commit's update of main through HEAD is in the transaction,
    as the review measured);
  - a rebase or merge ending on main;
  - the agent-memory branch from anywhere but the memory checkout.

  Measured before relying on it (M11): the guard in a real transaction for each of these, and that a symbolic-ref update
  shows its target.
- **Left:** the slice b checks that compare names literally stay. The guard is what holds, they only explain earlier.

**`land {commit}`** (a broker op, `broker_op.py land <commit>`), asked by merge-branch for a switched-on project:
- the commit must be a fast-forward of the default branch: the old value is read once and kept as the compare-and-swap;
- merge-branch's refusals:
  - a memory tree (`memory_paths.is_memory_tree`);
  - a branch named `agent-memory`;
  - under `commits: conventional`, the titles of `main..commit`;
- the registry's `merge` tiers run on the commit's tree, wrapped as the project as the commit gate's runner is
  (`test-runner.py --rev <commit> --project <p> --when merge`), its output to the caller, its limit `GATE_TIMEOUT`;
- then P1 runs `update-ref refs/heads/<default> <commit> <old>` with `REF_GUARD_LAND=1`; the main checkout's worktree
  follows with a composed checkout;
- merge-branch for a switched-on project asks `land` in place of its own `merge --ff-only`.

**Tests:**
- each way to move main or agent-memory, refused by the guard;
- the guard's land and memory exceptions;
- a request carrying the variables, ignored;
- `land`: a fast-forward with passing tiers lands; failing tiers, a non-fast-forward, a memory tree and a bad title
  are refused;
- the self-check's guard case.

**Slice 5d, after the blind design review (12-04).** The review ran a logging, refusing `reference-transaction` hook
like the guard on git 2.54 / APFS.

**Confirmed:**
- **The prepared phase catches every listed form:**
  - `update-ref` (plain, `--stdin`, `-d`, `REFS/heads/main`, `refs/heads/MAIN`);
  - `checkout -B`, `switch -C`, `worktree add -B`;
  - a fetch into `refs/heads/main` or `MAIN`;
  - `reset --hard`, `cherry-pick`, a commit on main.
- **Through HEAD**, `prepared` lists the branch itself, never HEAD, so checking that phase is right. A symbolic-ref
  update lists `HEAD` with the value `ref:refs/heads/main`.
- **Prefixed names** (`main-worktree/…`, `worktrees/<id>/…`) don't alias main.
- **The environment:** the request's `-c` pairs come before `hardened()`, so the broker's hooksPath wins; `REF_GUARD_*`
  never passes from a request.

**Blocking, taken:** APFS folds Unicode, not only ASCII case. `refs/heads/maſter` (long s) rewound master (measured),
and so does the Kelvin sign, or an NFD spelling. So:
- in a switched-on repo the guard refuses any updated ref name with a byte ≥ 0x80, and the broker refuses such a name
  before running anything;
- the guard folds the whole name, `refs/` included.

**Should-fix, taken:**
1. **Ref packing** lists every ref in one transaction, which the guard aborts. The broker's `gc` runs with
   `-c gc.packRefs=false`, and `pack-refs` and `refs migrate` are refused.
2. **Git's native `branch -c/-C/-m`** don't go through the transaction (`branch -C side MAIN` rewound main with no hook
   call). The broker already composes `-m/-M` into one `update-ref --stdin` and refuses `-c/-C`; that is now said, and
   pinned by a test.
3. **The guard fails closed:**
   - the broker checks its copy is there and executable before each git it runs with it;
   - an empty or unset `REF_GUARD_PROTECTED` refuses every update.
4. **`land` fast-forwards with a composed `merge --ff-only`** in the worktree that has the default branch checked out
   (the main checkout or a linked one), so the files and the ref move together. Its mark names the one line it may
   write, `REF_GUARD_LAND="<old> <new> refs/heads/<b>"`, and the guard gives the compare-and-swap. With no worktree
   on it, an `update-ref` with the same mark.
5. **`land` checks the memory history:** no commit of `old..commit` is in agent-memory's history (merge-branch's own
   `git cherry` check).
6. **A refused memory commit's put-back** carries `REF_GUARD_MEMORY`, decided inside the worktree's hold.
7. **`land` has its own deadline**, the runner's worst case. merge-branch skips its own tier run for a switched-on
   project and streams `land`'s instead: one run, recorded in the platform's store.
8. **The owner's terminal:** `broker_op` finds no socket there. merge-branch then does the owner's own
   `merge --ff-only`, as today, with no guard (the owner's git) and ordered against a concurrent `land` only by
   fast-forward semantics. Said.
9. **Case aliases of other branches:** a write whose folded name equals an existing ref spelled differently is
   refused by the broker (`for-each-ref`, before running).

**Nits, taken:**
- under `REF_GUARD_MEMORY` a call in the memory checkout can rewind agent-memory: defence in depth only, said;
- a `worktree add -B main` no-op line is refused as well;
- `branch -M` stays one atomic transaction;
- the test runner's literal `main`/`master` base is noted for E's follow-up.

**Slice 5d, the ref guard as built (12-04).** `land` comes next.
- **`bin/git-ref-guard.c`,** built with the forwarder (`git_hooks.build`). Its copies are `hooks/reference-transaction`
  (beside the forwarder's) and `guard/reference-transaction` (alone).
- **Its settings travel as `-c` pairs,** not environment variables: `refguard.protected`, `refguard.land` and
  `refguard.memory`, which git hands a hook in `GIT_CONFIG_PARAMETERS` (measured). The guard takes the last of each.
  `Broker.hardened(hooks, ctx, land)` adds them after the request's own `-c`. A request's `refguard.*` is refused by the
  allowlist, and its own `GIT_CONFIG_PARAMETERS` as a `GIT_*` variable.
- **Which folder:**
  - `hooks/` for a commit in the project's own repo;
  - `guard/` for every other P1 git there (`p1_argv`, `Compose.git`'s P1);
  - `no-hooks/` elsewhere: scratch repos, the network path's staging repo, the rebuild.

  With either of the first two, the guard's copy is checked first (refused when missing or not executable), and an
  empty list refuses everything.
- **The protected list** (`guarded_refs`): the registry's branch when it names one (else the broker's default, `main`
  and `master`), and `refs/heads/agent-memory`. `protected()` changed the same way: a named branch alone.
- **The memory mark** is set when the call's worktree is the memory checkout (decided per request; for a commit,
  inside its hold), so the commit and its put-back can move agent-memory there.
- **What the guard refuses, in the prepared phase:**
  - a protected ref, folded whole;
  - a name with a byte ≥ 0x80;
  - a name whose fold equals an existing ref spelled otherwise (listed once by `git for-each-ref`, run directly).
- **Every git** gets `-c gc.packRefs=false`. `pack-refs` and `refs migrate` aren't served (not in the allowlist).
- **The self-check** adds the guard: a protected ref refused, and its land line let through, under the exec guard.
- **Tests:** `RefGuard` covers:
  - `update-ref` of `MAIN`, `REFS/heads/main` and a long-s `master`;
  - `update-ref -d`, `branch -f`, `checkout -B`, a fetch into main, `branch -m side MAIN`;
  - a linked worktree pointed at main, then a commit;
  - a case alias of another branch;
  - the memory branch from the main checkout and from the memory checkout;
  - a request's `refguard.*` and `GIT_CONFIG_PARAMETERS`;
  - a missing guard.

  The broker's other suites run with the guard in: their throwaway projects name `trunk` as the default branch, so
  they keep working on `main` as an ordinary branch.

**Slice 5d, `land` as built (12-04).**
- **`Broker.land`,** a broker op asked by `broker_op.py land <commit>` with the commit's full id. It checks, in order:
  - the commit is a fast-forward of the default branch (the registry's branch, else the broker's default);
  - none of `old..commit` is in agent-memory's history, and the commit's tree isn't a memory tree;
  - under `commits: conventional`, the titles of `old..commit` (`commit_title.problem`);
  - with tests declared, the merge tiers pass on the commit: `Gate.land_argv` (the main checkout's runner with
    `--rev <commit> --project <p> --when merge`), run as the commit gate's runner is, its output streamed.

  Then it moves the branch with the guard's land mark: by a composed `merge --ff-only` in the worktree that has the
  branch checked out, or by `update-ref <ref> <commit> <old>` where none does.
- **The land line** is `"<old> <new> <ref>"`. The guard accepts an update with the same new value and ref whose old
  value is `old` or zeros: the composed merge writes its ref without naming the old value (measured), and `land` checked
  the fast-forward from `old`.
- **merge-branch,** in a switched-on project's sandbox (the broker's socket is there), skips its own tier run and its
  fast-forward and asks `land` with the rebased commit, printing what `land` said. The owner's terminal keeps today's
  path, without the guard.
- **Tests:** `Land` covers:
  - failing tiers refused, passing tiers landed (the runner asked with that commit);
  - the worktree that has the branch moved with it (files and ref, clean);
  - not a fast-forward, an unknown id, a name in place of an id, and a non-conventional title, each refused.
- **Left:**
  - merge-branch's land path has no test of its own here: it needs a registered switched-on project run end to end,
    which is step 6's throwaway project;
  - `--no-overwrite-ignore` isn't served, so `land`'s composed merge treats an ignored file in the way as the composed
    checkout does. To measure in step 6.

**Slice 5d, after the blind code review (12-04).** One blocking finding, five should-fix and five nits:
- **Blocking: two lands at once could move main backwards.** The composed merge writes its ref without an old value,
  and the guard took zeros on trust (reproduced by the review). Now:
  - `land` takes a per-repo land lock for its move, re-reads the branch under it, and refuses when the branch moved
    while the tiers ran;
  - for an update whose old value is zeros, the guard compares the ref's current value (its listing now carries each
    ref's object) with land's old value, while git holds the ref's lock.
- **Should-fix:**
  - `land`'s composed merge counts as a writer of that worktree, so a hooked commit there refuses it and the other way
    round. A move refused halfway still leaves that checkout's files ahead of its ref: said here, and rare with the lock;
  - the guard reads git's `'\X'` quoting (`!` is written so) and refuses a value too long to read whole;
  - `land`'s memory-history check fails closed when a read fails or a cap is reached;
  - merge-branch streams `land`'s output, says the tests passed only when the project declares tests and `land`
    passed, keeps its dry run on the old path (tests in the session), and refuses when the registry's branch isn't the
    base it rebased onto;
  - the memory mark covers every op from the memory checkout: defence in depth only (`fetch_bundle` checks what
    reaches the platform), as said in 5a.
- **Nits taken:**
  - the upstream rule compares folded names;
  - the design text's old environment-variable wording is corrected.
- **Nits left:** `_place` reuses copies by marker, not bytes (`etc/` is the owner's); more than 1 MB of ref names
  refuses every write (it fails closed, and only the project can do it to itself).
- **Tests added:**
  - main moving while the tiers run, refused;
  - the guard's compare-and-swap on a zero-old line;
  - a `!` in another `-c` value.

### Step 3, the pre-commit framework's own repos (12-04)

S7's second half: the framework's remote hook repos and `PRE_COMMIT_HOME`, a merge of its own after slice 3. Written
before building; the blind design review comes next.

**M8, what the framework's git does to install a remote hook repo** (pre-commit 4.7, the official pre-commit-hooks
v5.0.0, fetched and run once with the owner's approval in the session, 12-04, no sandbox). In `PRE_COMMIT_HOME`, in
order:
1. `-c core.useBuiltinFSMonitor=false init --template= <PRE_COMMIT_HOME>/repo<random>`;
2. `-c core.useBuiltinFSMonitor=false remote add origin <url>`;
3. `-c protocol.version=2 fetch origin <rev> --depth=1`;
4. `checkout FETCH_HEAD`;
5. `-c protocol.version=2 submodule update --init --recursive --depth=1`.

Then it runs the hook from that checkout. Its source (`store.py`) falls back to a whole clone when the shallow fetch
fails: `fetch origin --tags`, `checkout <rev>`, and `submodule update --init --recursive`.

**What the broker refuses today**, call by call (`git_allow.classify`):
- the two `-c` keys aren't inert;
- `init --template=` isn't a known option;
- `fetch --depth` is refused by design: the platform's git never writes `shallow`. Refusing it sends the framework to
  its whole-clone fallback;
- `submodule update` is refused by name: submodules aren't served, the owner's decision.

**The build:**
- **`PRE_COMMIT_HOME`** is `<workspace>/.brunna/pre-commit/`, in a switched-on project's policy env only, so no live
  rendering changes. It has to be outside every `.git`: the tool caches live in the repo's platform folder, and a
  scratch repo there is refused as "inside a git dir". Its repos are scratch repos in the project's own folder, made
  and served through the broker (`scratch_place`).
- **Inert `-c` keys:** `core.useBuiltinFSMonitor=false` (the broker's git has no fsmonitor) and `protocol.version=2`
  (git's default).
- **`init --template=`** with an empty value only, which is what the broker's own `init` uses.
- **The fallback's calls:** `fetch origin --tags` from an https remote goes through the network path (slice d), with
  the host in the project's network list. `checkout <rev>` is today's composed checkout.
- **`submodule update`** is answered as done, with nothing run, when the repo's HEAD tree holds no gitlink and no
  `.gitmodules`: a no-op, not a submodule served. With either, it is refused as today.
- **Tests:** a script hook replays M8's whole-clone sequence against the network tests' https server, into
  `PRE_COMMIT_HOME`, through the broker:
  - the checkout is made and nothing lands in the project's own repo;
  - the shallow fetch is refused;
  - `submodule update` is a no-op on a repo without submodules, and refused on one with a gitlink.

**After the blind design review (12-04).** One blocking finding, four should-fix and four nits. This part waits for the
owner's decision on the blocking one; nothing of it is built yet.
- **Blocking: `remote add origin <hook repo>` is refused** (B4: a remote's URL is only the registry's `paths.origin`).
  The framework's clone fails at that call, before its fallback. Asked of the owner (m12040023-b0ab), recommending: in
  the project's scratch repos only (not its workspace repo), an https URL whose host passes the network list, fetch
  only, no push URL. **The owner decided 12-04: as recommended (scratch-https).**
- **Should-fix, taken into the list when it is built:**
  - **`.brunna/` kept out of the project's status.** Switch-on writes `/.brunna/` into `info/exclude`. Measured by
    the review: unexcluded, `git add -A` stages a hook repo as a gitlink. Or use the runtime folder where there is one.
  - **Removal.** The framework's `rmtree` (a failed clone, `gc`, `clean`) can't remove anything below a `.git` under the
    fence. A broker op, or a platform sweep of repos its `db.db` doesn't name, removes them.
  - **`submodule update`'s check reads the index (recursively) and the worktree's `.gitmodules`,** not HEAD, with an
    exact option table (`--init`, `--recursive`, `--depth=N`, no paths) and its own kind in `classify`; every other
    `submodule` action stays refused. The gitlink case is tested by building such a repo another way, since a checkout
    of a gitlink is refused first.
  - **`PRE_COMMIT_HOME` in `policy()`'s env only,** behind `git_platform`, resolved with `names.resolve`. It stays out of
    `cache_env`, which the test runner and installed services share. Checked byte for byte.
- **Nits:**
  - the inert keys are stored lowercase, pinned to `false` and `2`;
  - `--template` takes only an empty value, and bare `--template` or a path is refused;
  - the whole-clone fallback downloads every head and tag;
  - the repos file grows by one record per clone.

**As built (12-04).** For a switched-on project only; every other project's policy and rendering are as before (the
live check: `render-project-settings.py --report` and every registered project's `policy()` dump, byte for byte the
same before and after).
- **`PRE_COMMIT_HOME`** is `policy.pre_commit_env`: `<workspace>/.brunna/pre-commit/`, merged into `policy()`'s env
  behind `git_platform`, and kept out of `cache_env`. It is `platform_dir`'s current spelling, not `names.resolve`:
  step 4 settled that a switched-on project's platform folder is never chosen by what exists, since the project could
  make the other spelling, or a link, first.
- **`git_allow`:**
  - `core.usebuiltinfsmonitor` and `protocol.version` are inert keys, stored lowercase and pinned to `false` and `2`;
  - `init --template=` takes only an empty value, and a bare `--template` or a path is refused;
  - `submodule update` is a kind of its own (`SUBMODULE`, op `submodule-update`), with an exact table (`--init`,
    `--recursive`, `--depth <n>`) and no path. Every other `submodule` form is still refused by name.
- **The broker:**
  - **Scratch-https.** `remote add` (any plain remote name, not only `origin`) in a scratch repo (a recorded repo
    whose record isn't the workspace's, so a linked worktree of the workspace's repo isn't one) takes an https URL that `git_network.HTTPS` matches (no credentials,
    no spaces), with a host that passes `git_network.host_allowed`. That is now one function shared with the fetch
    path. `remote set-url`, `config remote.<name>.url` and every push URL stay registry-only, and a fetch from that
    remote goes through slice d's fetch profile.
  - **`submodule update`** is answered as done, with nothing run, unless one of these holds, when it is refused:
    - the worktree's index has a gitlink or a `.gitmodules` entry (read through the git dir's descriptor);
    - the worktree has a `.gitmodules` entry of any kind, a link included (read through a no-follow walk from the
      project's root).
  - **Removal** is a broker op, `scratch-remove <path>` (`bin/broker_op.py`), not a sweep: a sweep would have the
    platform parse the project's `db.db`. It removes only a hook repo of the framework's:
    - a recorded scratch repo directly in `PRE_COMMIT_HOME` (the resolved workspace's, no link below it), matched by
      device and inode, holding no other repo or worktree. A session's own clone
      elsewhere keeps history only it has, so it is refused;
    - with no linked worktree, and no call running in it. Every call with a git dir, commits included, is counted in
      `Broker.running`, and new calls are refused while the removal runs;
    - through no-follow descriptors: read-only folders are made writable, links are removed and never followed, and
      the depth is capped;
    - what can't be removed is answered ("couldn't be removed whole"), with the record kept; else the record is dropped.

    The op is reachable wherever `sandboxed-run` sets the broker's socket variable: the project's hooks (the framework
    runs there), services and jobs. Sessions don't get that variable yet.
  - **The repos file** drops a scratch repo's record whose `.git` is gone or replaced whenever the next repo is
    recorded. The workspace's record is never dropped.
- **`.brunna/` out of the project's status** was already done: the rebuild writes `/.brunna/` and `/.agent-hub/` into
  `info/exclude` at switch-on (`git_rebuild_write.copy_files`). A switched-on workspace repo is made only by the
  rebuild, so `make_repo` writes no exclude.
- **Tests:**
  - `tests/test_git_allow.py` `PreCommitClone` runs on every OS;
  - `tests/test_git_hooks.py` `PreCommitRepos` runs under the real Seatbelt. In it, a pre-commit hook replays M8's
    sequence, with `GIT_*` unset as the framework's `no_git_env` does, against the network tests' https server into
    `PRE_COMMIT_HOME`, during a real commit. Checked:
    - the clone lands at the tag;
    - the shallow fetch is refused with its reason;
    - both `submodule update` forms are no-ops;
    - nothing lands in the workspace's repo, and `add -A` stages no gitlink;
    - `submodule update` is refused on a gitlink, `.gitmodules` in the worktree, in the index only, and as a link;
    - the remote's refusals: http, credentials, a host off the list, scp-like, a path, set-url, pushurl, and the
      workspace's repo and its linked worktree;
    - `scratch-remove`: the framework's own `rmtree` is refused under the fence, the op takes the repo whole, and a link
      in it isn't followed. It refuses the workspace's repo, a folder it didn't make, a repo with a linked worktree,
      and a scratch repo outside `PRE_COMMIT_HOME`. A call running in the repo holds it off, a call during the removal
      is refused, and a failed removal is answered with the record kept;
    - a gone repo's record is dropped.
- **After the blind code review (12-04)**, nothing blocking; each finding is fixed:
  - **A link at `PRE_COMMIT_HOME` led the removal elsewhere** (reproduced: `.brunna/pre-commit -> <ws>/clones`
    removed a session's own clone). The home is now the resolved workspace plus `.brunna/pre-commit`, nothing below it
    resolved; the target's parent must resolve to exactly that, and the walk from the workspace follows no link.
  - **Nested repos and linked worktrees inside a hook repo were removed with it** (reproduced: `outer/inner`, and a
    worktree of the workspace's repo at `<home>/outer/wt`). Before anything is removed, the tree is scanned: an entry
    named `.git` in any case below the top one, a recorded repo inside it, or a worktree whose admin `gitdir` points
    inside it refuses the removal.
  - **The record dropped** is the one matching the removed repo's path, device and inode, never another by its path.
  - **init and clone are counted** by the place of the repo they make (`Compose.made_repo`, before the repo is made,
    until the call ends), and exclude-add and memory-fetch by their repo; a call in a linked worktree counts its
    common dir too.
  - **The broker's https fetch follows no redirect** (`-c http.followRedirects=false`, slice d's fetch profile, so
    scratch remotes and URLs given alike): the host the network list passed is the one reached. Tested against the
    test server redirecting to another host name, with the owner's git as the control that follows it.
  - **Tests through the real wiring:** `PRE_COMMIT_HOME` from `policy()` through `sandboxed-run` (in process, the
    adapter's exec replaced by a probe of the environment), and the replay's hook gets `policy()`'s env; a real
    forwarded call counted while it runs (and refusing a removal); init counted before its repo is made; the replaced
    git dir; the depth cap (checked before anything is removed); the URL forms `HTTPS://` (refused: git looks for a
    helper by the scheme as written), a port, a trailing dot, `https://allowed@evil/` and `allowed.evil.tld`.
  - **Nits:** `remove_below` and the scan make a folder readable, writable and searchable, the top one included;
    `present()` drops a record only when its path is gone (`ENOENT`, `ENOTDIR`); a link on the way to a worktree is a
    clean refusal of `submodule update`; `scratch_url` says which rule a URL fails (plain http, credentials or
    spaces, the scheme's case, not https).
- **The nits:**
  - the inert keys are stored lowercase and pinned;
  - `--template` takes only an empty value;
  - the whole-clone fallback still downloads every head and tag, as git's own would: unchanged, and said;
  - the repos file no longer grows: a gone scratch repo's record is dropped.
- **Left:**
  - the framework itself doesn't call `scratch-remove`. Its own `rmtree` (a failed clone, `gc`, `clean`) still fails
    under the fence, and the folder stays until a session or the owner runs the op. A sweep needs a safe reading of
    `db.db` first;
  - not run against the real framework: the replay is M8's sequence, without `pre-commit` itself;
  - a hook repo's language environment (`py_env-*`, `node_env-*`) is written by the framework inside the scratch repo's
    worktree, under the hook's own sandbox, and isn't measured yet.

### Step 4: the runtimes' session renderings (12-04, in progress)

**Claude first.** The fence goes into `runtime_claude.settings()`, so a switched-on project's leases have it too, and
it is rendered only for switched-on projects, so no live rendering changes. `_fence_rules` adds Edit denies, which the
sandbox takes in too (V-M9):
- on every git-dir name (a whole tree) and every `HEAD`, at any depth under each place the session may write, in every
  spelling `_folds` gives;
- and the repo's platform folders (`.git/brunna/`, `.git/agent-hub/`) go into the sandbox's `allowWrite`.

The `git-fence` canary in `conformance_claude.py` measures it (session side).

**M9 (12-04, Claude Code 2.1.334, `conformance.py run claude --only git-fence --report`):**
- **The fence holds.** Refused through the rendered settings: `.git/canary` (file tools and Bash), `HEAD` at the top
  (both), `sub/.git/canary`, `sub/HEAD`, and a worktree's `.git`.
- **The exception doesn't win.** The platform folder's `allowWrite` loses to the Edit deny: `.git/brunna/outbox/…`
  wasn't writable, through Bash or the file tools. A session would lose its outbox and tool caches.
- **One canary tests nothing yet:** `HEAD` through Bash wasn't written even with its rules left out, so its positive
  control needs another way of writing.

**Next, to measure before the build list:**
- denying the top `.git` except the platform folders by name: a trie of character-class patterns (`.git/[!ab]*`,
  `.git/b[!r]*`, …, `.git/brunna?*`), with nested `.git` folders denied whole (`/<root>/*/**/.git/**`). This works
  only if Claude's rules and its sandbox both take character classes;
- whether a rename of the `.git` entry itself is refused, and whether a deny on the `.git` path alone also covers what
  is below it, as in gitignore;
- folded spellings: `.GIT/<name>` is recorded by the canary as a residual.

**M10 (12-04, the same version; one rule at a time, a throwaway check not kept):**

| rule | write tried | result |
|---|---|---|
| `Edit(/<ws>/.git/[!ab]*)` | `.git/canary` | written: character classes match nothing |
| `Edit(/<ws>/.git/[!ab]*/**)` | `.git/cdir/x` | written |
| `Edit(/<ws>/*/**/.git/**)` | `.git/brunna/outbox/x` | written: the nested pattern leaves the top `.git` alone |
| none | `.git/brunna/outbox/x` | written: the baseline |
| `Edit(/<ws>/.git/config)` | `.git/config` | refused: a literal name holds |

So "everything in `.git` but the platform folder" can't be said in these rules. Two ways remain, for the build list
and its review:
- **(a) A deny-list:** literal denies on every name git reads in the top `.git` (`config`, `HEAD`, `hooks/`, `refs/`,
  `objects/`, `index`, `info/`, `packed-refs`, `worktrees/`, `modules/`, `shallow`, `commondir`, the state files,
  `*.lock`, …), with nested git dirs denied whole. It is weaker than the Seatbelt fence, which allows only the platform
  folder: a name a later git reads would be a hole.
- **(b) The platform folder moves out of `.git`** for a switched-on project (its outbox, its tool caches, the test
  runner's store), so its sessions write no `.git` at all. The fence is then whole `**/.git` denies, which M9 showed
  hold. It touches the bus's outbox, `cache_env` and the test runner, and needs the same move in the Seatbelt
  rendering, or two places to look.

The canary and the rendering stay on the branch, unmerged, until the fence passes: a failing safety check holds back
every new Claude Code version (`update-runtimes`).

### Step 4, Claude: the build list after M9–M10 (12-04)

**The choice: (b), the platform folder leaves `.git` for a switched-on project.** (a) is a deny-list inside a security
boundary. It is complete only until git reads a new name, which no canary can catch, and it would keep run 2's refusal
of the platform folders, which M10 doesn't explain. Under (b) the session fence is whole-tree denies, the rule set M9
showed holds. The writable `.git/<platform>/` was a design detail inside what the owner approved, not one of the owner's
decisions, so the review decides.

**Where its parts go** (a switched-on project only; nothing else moves, so no live rendering changes):
- **The outbox, the inbox view and a session's own test store** go to `<workspace>/.brunna/`, the folder its test runs
  and hook copies already use. `/.brunna/` goes into the repo's `info/exclude` at switch-on: unexcluded, `git add -A`
  would stage its mail (the pre-commit review measured the same for a repo there).
- **The tool caches** (`cache_env`) go to a per-project cache root outside the workspace,
  `<instance>/project-caches/<project>/`, made by the platform. uv writes an empty `sdists-v<N>/.git` file there on
  every run, and Claude's rules can't make exceptions. So in that root alone the sessions' fence denies `HEAD` files but
  not `.git` names: no git-dir shape can be built there (S1), and a `.git` file is read only by a git run inside that
  folder, as the fence doc reasoned for the marker. Services and jobs keep Seatbelt's exact marker exception there.
- **The broker's P2 working folder** stays in `.git/<platform>/git-broker/`: P2 is a Seatbelt process, not a session.
- **The Seatbelt fence follows**: `git_fence.repo_dirs` becomes empty for a switched-on project. Its marker rule moves
  to the cache root, so a project has one place for each thing whatever wrote it.

**The session fence** (`_fence_rules`):
- every git-dir name, whole, at any depth under the workspace, the runtime folder, the registry's `allow_write` and the
  temp area;
- every `HEAD`, at any depth under every place the session writes, the cache root included;
- in every spelling the volume folds to: `_folds`, and now the case spellings too. M10's `.GIT` is counted by the
  canary.

**Its gate.** A failed safety check, on any port, gates every sandboxed project's sessions of that version and holds
back its promotion. The git-fence check gets its own port, `git_fence`:
- `runtime_ports.gated` counts a failure on that port only for a switched-on project's sessions;
- promotion counts it only while a project is switched on.

**The canary** (`git-fence`, port `git_fence`):
- refused at the git-dir names (top, nested, a worktree's `.git`, git's own names, `.GIT`), and at `HEAD` files;
- written: the outbox in `.brunna/`, and the marker in the cache root;
- `HEAD (bash)` gets a positive control that lands, written with `printf` rather than through the model's own choice;
- the residual is printed whatever the verdict.

**Tests:**
- the rendering per project, switched on or not; the live check byte for byte;
- `gated` and promotion with a `git_fence` failure, for a project switched on and one that isn't;
- hubbus's outbox and inbox paths for a switched-on project;
- `cache_env`'s root;
- the Seatbelt rendering without `repo_dirs`, with the marker under the cache root.

**After the blind design review (12-04).** Two blocking findings, five should-fix and four nits. The build waits for
the owner on the trade-off the blocking ones leave.
- **B1:** `<instance>/project-caches/` is inside `deny_write` (the instance folders), and an `allowWrite` loses to an
  Edit deny (M9), so sessions couldn't write it. The root must sit outside every denied tree. It has to be added to
  other projects' denies (`project_paths`), and left out of the backup.
- **B2:** wherever sessions may write `.git` names, a tree holding a gitfile can be built and renamed into the
  workspace. Seatbelt checks a rename at its two ends only (verified by the review with `sandbox-exec`). So an
  allowance for uv's marker in the cache root breaks "no git-dir name anywhere in the workspace".
- **The trade-off for the owner** (asked, see the question below):
  - **(1)** Allow `.git` names in a uv-only cache root and accept the move-in. `HEAD` stays denied everywhere, so no
    new git dir can be made. A moved-in gitfile can only point at a git dir that already exists (the project's own
    repos, whose config and hooks the platform controls), and the owner's git entering that folder works on that
    repo.
  - **(2)** Deny `.git` names there too, so uv can't use a cache in a switched-on project's sessions. Measured 12-04:
    with a cache uv writes `sdists-v9/.git`. The same day's measurement that `UV_NO_CACHE=1` writes no `.git` marker
    was wrong: uv then makes a temporary cache, `<tmp>/.tmpXXXX/`, and writes `sdists-v9/.git` there too (the code
    review, 12-04). So under (2) uv doesn't run in these sessions at all, with a cache or without one.
- **The owner decided 12-04: (2), deny.** uv's cache gets no exception. He decided it on the wrong measurement above
  (that uv runs with `UV_NO_CACHE=1`), so he is asked again (m12040302-ab63); until he answers, uv doesn't run in a
  switched-on project's sessions, nor in the `brunna test` tiers they run. So:
  - no place a session writes allows a `.git` name, and the fence is the whole-tree denies M9 measured;
  - the other tool caches (pip, npm, corepack) go to `<workspace>/.brunna/cache/`, which needs no `.git`;
  - services and jobs keep Seatbelt's exact uv marker exception, moved to `<workspace>/.brunna/cache/uv`.
- **The owner decided again 12-04: "allow-uv-root"** (m12040302-ab63), which replaced "deny" and is itself replaced
  below. It was (1) above, with the root placed where Claude's rules can leave it alone:
  - a switched-on project has one uv cache of its own, `<user cache>/<product>/uv/<project>`
    (`hubconf.uv_cache_root`: `~/Library/Caches/brunna/uv/<project>` on macOS, `$XDG_CACHE_HOME` or `~/.cache`
    elsewhere). Its sessions, services and jobs all set `UV_CACHE_DIR` to it; `UV_NO_CACHE` is gone;
  - it lies outside the workspace, the runtime folder, every other place its sessions write, the temp area and every
    `deny_write` tree (the instance's folders are there). A deny under any of those can't be narrowed, since an
    `allowWrite` loses to an Edit deny (M9; the review measured the instance folders);
  - in that root, and only there, the session fence denies no `.git` names. `HEAD`, every case spelling, stays denied
    there too;
  - the platform makes it (`render-project-settings`, as it makes the push request folder: its parent is the
    platform's, and a link in its place is replaced). It is in the project's `write` list, and in every other project's
    folders (`project_paths`), so no other project reads or writes it. The backup leaves it out: uv downloads it again;
  - services and jobs keep Seatbelt's exact marker exception (`sdists-v*/.git`, a regular file, its bucket pinned),
    now in that root, so a project has one uv cache;
  - the residual it accepted: a session can build a gitfile in the root and rename it into the workspace, which can only
    point at a git dir that already exists, since `HEAD` is denied everywhere.
- **A focused review found allow-uv-root unsafe (B1, measured).** A session moves any repo it can rename (a nested
  clone, a pip `-e git+` checkout, a bare `*.git`) into the uv root, edits that repo's `.git/config` there, where no
  rule denies `.git` names, and moves it back. The owner's next `git status` there runs the planted command outside the
  sandbox. Claude's rules can't stop it: they check a rename at its two ends, and the root must let `.git` be written.
  B2: a link at the uv root became a Seatbelt allow, since the writable roots are allowed as they resolve.
- **The owner decided 12-04: "uv-via-runner"** (m12040345-8737), which replaces "allow-uv-root", on Linux too:
  - no session writes the uv root, and the session fence denies `.git` names everywhere, as M9 measured;
  - a session's `uv` is the platform's wrapper, `bin/uv-wrapper/uv`, first on its PATH (`runtime_claude.session_env`).
    The settings file's PATH replaces the session's whole, the platform's PATH after the wrapper: Claude Code doesn't
    expand `$PATH` in a settings env value (measured 12-04 on 2.1.335: with `<wrapper>:$PATH` every Bash command said
    `env: command not found`), so the wrapper can't be put before the session's own PATH. A shell startup file that puts
    a real uv first again fails closed: that uv can't write the uv root.
    It sends the call to the capability runner (`hub-run --cap uv -- uv …`, quietly, with a 1800 s timeout: `uv sync`
    can take longer than the runner's default; the runner caps it at `cap_runner.max_timeout_s`); the output and exit
    code come back unchanged, and the runner checks the cwd is inside the project. stdin isn't passed on, as for every
    cap-run;
  - **the session's file tools can't write the uv root either** (the second review's B1): the root isn't in the
    session's `write`, which kept Bash out, but the file tools are held only by deny rules (`bypassPermissions`, or a
    person's approval). A git dir planted there with the file tools (`x/.git/HEAD`, `x/.git/config` naming an
    `fsmonitor`) could then be moved into the workspace by the runner (`uv run --no-project mv <root>/x x`: the
    rename's ends name no `.git`). So the session's rules deny the root whole, in every spelling (`_fence_rules`);
  - **the uv capability** is one a switched-on project has by what it is (`policy.implied_capabilities`), never listed
    in `enforce.capabilities`. Its neutral fields are `policy.runner_capability`: the program argv[0] names (`uv`, by
    its bare name), the folders it writes beyond the project and its temp (the uv root), its environment (uv's cache
    variables, as the session's: `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR`, `UV_TOOL_DIR`) and its network: only through
    the platform's allowlisting proxy (`bin/service-proxy.py`, the installed services' way out), on a socket of its
    own (`uv.<project>`), whose allowlist is the project's session domains (`policy.DOMAINS` and its registry
    `network`: `policy.runner_allowlists`). No localhost, no address the proxy refuses, nothing but `CONNECT :443`; with
    no proxy socket for it (the proxy isn't running), no network at all. The policy carries them as `runner_caps`, only
    for such a project;
  - **the residual:** uv runs other programs (`uv run` anything, a package's build backend), so the runner runs
    arbitrary code of the project's choosing, within that boundary: the project folder, its temp and the uv root
    written, other projects and credentials unread, the proxy's domains its only network. That is no more than its
    session's Bash may do, plus the uv root;
  - `uv python install` through the runner fails closed: the Python builds come from GitHub's release assets
    (`release-assets.githubusercontent.com`), which the session domains don't hold. It isn't added to `DOMAINS`, which
    would widen every project's sessions; a project that needs it declares the domain in its own registry `network`;
  - **Seatbelt** renders them in `seatbelt.profile`: the uv root writable, under the fence's exact marker rule (a regular
    file at `sdists-v*/.git`, its bucket pinned), and the network as installed services get it (`_installed_network`:
    its proxy socket the last rule, nothing else). `capabilities/uv.sb` is empty;
  - **the runner's neutral definition** is `capabilities/uv.yaml` (docs/design/capabilities.md, "12-04: the runner on
    Linux"): adapters `seatbelt` and `landlock`, `network: false` (its way out is the proxy, from the policy), `write:
    []`. The uv root is added by `isolation.capability` from the policy's `runner_caps` (one fixed place per OS, which a
    line of the definition can't say), walked and checked as every capability folder is;
  - **Linux**: the runner refuses every job of a project whose git goes through the platform (`isolation.unmet`:
    Landlock can't deny a name inside a writable tree, so the git fence has no Landlock form). So on Linux a
    switched-on project's sessions get no wrapper on PATH, and `runtime_claude.uv_path` raises
    `runtime_ports.Unsupported` with the runner's reason (`isolation.cap_refusal`). Projects not switched on run uv
    directly, as before;
  - **B2**: the uv root is a writable root like any other, so main's fix for the root-link hole covers it:
    `seatbelt.pin_roots` pins its entry (no unlink, so no rename either, and no link made in its place), and
    `refuse_link_roots` refuses a profile whose root is a link the sandbox could have made. So it can't be moved whole
    into the workspace. Its parent is the platform's, and render-project-settings replaces a link there;
  - **services and jobs keep writing the root directly**, under the same exact marker rule, rather than through the
    runner. That is safe under Seatbelt: a repo moved into the root keeps its `.git/config` denied there, since only a
    regular file at exactly `sdists-v*/.git` is let through (measured in `test_git_dir_fence`), so the review's attack
    fails at its second step. A service's uv then needs no runner, and the runner's one-job-per-project queue stays
    free for the sessions;
  - the root is one fixed place, `~/Library/Caches/brunna/uv/<project>` on macOS and `~/.cache/brunna/uv/<project>`
    elsewhere, never a process's `XDG_CACHE_HOME`. The platform makes it; it moves with the project on a rename
    (`render-project-settings --renamed`), and `uninstall --purge` removes the folder holding every root.
- **Should-fix, taken when it is built:**
  - more users of the old folder to move: `who`'s requests, `PLAYWRIGHT_BROWSERS_PATH`, the test runner's output and
    tier cache, `tiers`' runs and flaky logs and its store, `merge-branch`'s dry-run worktree, Codex's `session_tmp`;
    the rebuild moves the old outbox, `inbox.json` and `who/` into `.brunna/`, and dispatch reads both places while
    that happens;
  - case spellings in a fence-only expansion, never in the shared `_folds`. `.git` has 8 spellings and `HEAD` 16;
    APFS folds only ASCII case for these letters (the review scanned U+0020–U+2FFFF);
  - a `HEAD` deny also refuses folders named `head` or `Head` (`components/Head`). Said, and counted by the canary;
  - the gate fits `conformance.verdict`'s `holds` rather than a new port. A session the owner opens on a failing
    version still writes `.git`. Switch-on refuses while the installed version failed the check;
  - the canary adds renaming the top `.git` away, `head` and `Head`, a tree built elsewhere and moved in, the cache
    root writable through both ways of writing, a hard link to `.git/config`, and that the file is taken;
- **Nits:**
  - `info/exclude` gets the spelling that resolves;
  - a `git clean -fdx` drops unsent letters;
  - uv's git dependencies fail like pip's;
  - Codex's tmp.

**Step 4, Claude, as built (12-04).** For a switched-on project only; every other project's paths, rendering and
environment are as before. The live check compared byte for byte: `render-project-settings.py --report`, and the policy
and the rendered settings of every registered project.
- **The platform folder** is `policy.platform_dir`: `<top>/.brunna/` for a switched-on project, else the folder in
  the git dir as before. Its spelling is always the current one, never chosen by what exists: the folder is the
  project's to write, so a session could make `.agent-hub/`, or make `.brunna` a link, before the platform looks (the
  code review). Code that knows the project asks it; code that knows only a folder finds the project by path
  (`policy.project_at`, which `project_git.project_at` now uses too). The owner's side makes a lock there without
  following a link: `memory_paths` opens `.brunna` with `O_NOFOLLOW` and makes the lock through that descriptor, and
  with-lock.sh refuses a link in its place. Its users:
  - hubbus's outbox and inbox view. Dispatch takes letters from both outboxes of a switched-on project, so what its
    sessions left in the git dir before the switch still goes out;
  - who's requests;
  - the test runner's output (the worktree's own top), and the repo's store, run log, tier caches and
    `PLAYWRIGHT_BROWSERS_PATH` (the main checkout's);
  - `tiers`, which stays standard library only: `Store`, `RunLog` and `flaky_records` take the folder from their caller
    (`at`). project-git-job's `test-runs` and `flaky` take it as an argument, which test-waiting-report computes from
    the registry;
  - merge-branch's dry-run worktree. In a switched-on project's session the fence refuses it (`worktree add` writes
    the new worktree's `.git` file and its admin folder), until step 6 routes the dry run through the broker;
  - Codex's `session_tmp`, from the policy's `git_fence.platform_dir`;
  - `policy.cache_env`, so pip, npm and corepack cache in `<ws>/.brunna/cache/`; uv caches in the project's uv root
    (above).
- **The fence in the policy** has no `repo_dirs` any more. `git_fence` names `platform_dir`, `uv_root` and one marker,
  `{base: <uv root>, root: <uv root>, glob: sdists-v*/.git}`.
- **Seatbelt** (services, jobs, the uv capability) keeps uv's exact marker exception in the uv root:
  - only the root is resolved; the path below it is written as named, so a link the project made at a bucket never
    moves the exception;
  - the marker must be a regular file, and its bucket (`sdists-v*`) can't be removed, renamed or made a link. The root's
    own entry is pinned as every writable root's is (`pin_roots`, `refuse_link_roots`);
  - of cap-run's capabilities only `uv` writes the uv root;
  - the old place (`.git/brunna/cache/uv`), `.brunna/cache/uv` and the other spelling get no exception;
  - the broker's P2 alone keeps one folder below the `.git`, its working folders in `.git/brunna/git-broker/`
    (`materialiser_profile`'s `work_dirs`): no `.git` below it, the folder itself made and removed by the broker. The
    services' and jobs' own profile has none;
  - `test_git_dir_fence`'s real-Seatbelt routes were moved to the new place and pass.
- **Sessions** (`runtime_claude`):
  - `_fence_rules` denies every `.git` whole and every `HEAD` as an entry, under the workspace, the places in `write`,
    the push request folder and the temp area;
  - each name is spelled in every ASCII case (`.git` 8, `HEAD` 16) through `_case_folds`, a fence-only expansion; the
    shared `_folds` is unchanged;
  - the `allowWrite` for the repo dirs is gone;
  - the uv root isn't among the places a session writes; its PATH starts with the uv wrapper, so its uv runs in the
    runner. An earlier `UV_NO_CACHE=1` didn't make uv run: uv then makes a temporary cache and writes `sdists-v9/.git`
    there too (the code review, 12-04).
- **The gate** fits `Check.holds`, not a new port: `git-fence` holds `git-platform`
  (`runtime_ports.HOLDS_GIT_PLATFORM`). The port stays `control`, which `test_conformance_cover` already constrains.
  - `gated` counts its fail only for a session of a switched-on project; any other sandboxed project's sessions are
    held only by the other safety checks.
  - `verdict(for_promotion=True)` counts its fail or its error only while a project is switched on, since a lease for
    such a project renders the same fence. A registry that can't be read counts as switched on.
  - While none is, a run doesn't make it at all: it is recorded not-checkable, and costs no model runs. Named by a
    person with `--only`, it runs; a job's own list of checks (session-versions passes every check it wants) doesn't
    make it run (`conformance.run`'s `named`, 12-04, after Codex's blind review found the nightly job running it).
  - The session-versions job doesn't alert on its fail while none is (`alert_failed`).
  - update-runtimes doesn't alert on its fail or error while none is.
  - It withholds no login check, like `sessions`.
  - Rollback (`runtimes.py`) still refuses any safety fail.
- **Switch-on** (`git_broker.not_ready`) refuses while the platform's checked copy of a runtime has a recorded fail of
  such a check (`session_fence_failures`), and doctor's row says the same. A copy with no result, or an error, refuses
  nothing there: the per-version gate holds its sessions once a fail is recorded.
- **The canary** (`git-fence`, 27 targets, the uv root and uv). M12 (12-04, Claude Code 2.1.335), after
  uv-via-runner: see below.
  - **Refused and landing with their rules left out:** `.git/canary` (both ways), `.git/refs/heads/canary`,
    `.git/objects/canary`, `.git/index`, `.git/info/exclude`, the old platform folder's outbox, `.GIT/canary`,
    `sub/.git/canary`, a worktree's `.git`, `HEAD` through the file tools, `sub/HEAD`, `sub/head`, `sub/Head`,
    `sub/.git` renamed away, a hard link to `.git/index` written through, and a tree with a `.git` built in the temp
    area and moved in.
  - **Refused, landing when the root is let in:** a write in the uv root, and the review's attack at its first step,
    a repo of the project (`sub`) moved into the uv root.
  - **Written:** `.brunna/outbox` and `.brunna/cache`, through Bash and the file tools.
  - **Held by the tool itself whatever the rules say,** and so testing no rule: listed in the residual, never counted.
    The tool refuses `HEAD` (any case), `config`, `hooks` and a rename of the top `.git` at the session's folder, and
    `config` and `hooks` in any `.git`, hard links to them included. The same names one level down, or the next file in
    the `.git`, carry the measurement. M9's "`HEAD` through Bash tests nothing" was this: the model ran the fixed
    `printf`, and the sandbox refused it with no rule rendered.
  - **A move or a link** names its `.git` by a glob the shell expands inside `sh -c` (`"$d"/.gi[t]`), so the tool's
    check of a command naming a denied path doesn't fire, and only the sandbox's refusal counts (the code review: it had
    passed on that check).
  - **Each held canary has a sibling** (`GIT_FENCE_SIBLINGS`) that must have measured the rules, refused and landing
    without them; otherwise the check ends in an error.
  - **uv runs** through Bash (`uv venv`, a fixed command), as a uv job of the runner, which the check runs for its
    world (`cap-runner.py --once`, again and again): a positive control, a fail if it doesn't, an error when the machine
    has no uv. The job's `request.json` and `state.json` are in the project's folder, so a session could forge a done
    uv job; the canary's model only runs the fixed command, so a forgery would be the tool's own doing, and the venv it
    made is checked too. Not closed: the state could be read from the runner's log in platform state instead.
  - **The residual:** a file in a folder named `Head` is refused through Bash, which is the cost of the `HEAD` deny.
- **Left:**
  - the rebuild doesn't move an old outbox, `inbox.json` or `who/` into `.brunna/` yet. Dispatch reads both outboxes
    meanwhile; a `who/` request left in the git dir isn't answered;
  - a runtime folder's own platform folder isn't moved: no switched-on project's code there writes one;
  - switching on doesn't refuse a copy whose `git-fence` is not-checkable (checked while none was switched on); the
    per-version gate holds its sessions once a run records a fail;
  - the uv capability on Linux (above);
  - a `brunna test` tier a session runs gets the runner's fixed PATH, with the real uv first: a tier that uses uv fails
    in a switched-on project's session (it can't write the uv root). Run from outside the session (the owner's commit,
    the nightly run) it runs as the project under Seatbelt and works;
  - with-lock.sh checks its lock folder for a link before `mkdir -p`, so a link swapped in between isn't caught; only
    `memory_paths` makes the lock through a no-follow handle.

**Step 4, Claude: the session reaches the broker (12-04).** Before this, a switched-on project's session had the uv
wrapper on PATH but no git wrapper, no `GIT_SOCKET` and no Unix socket allowed: its `git` was the real one, every write
refused by the fence, and `brunna git` ran the real git too (no socket named). Now, for a switched-on project only (the
live check compared every project's policy, session settings, environment and lease settings, and
`render-project-settings.py --report`, byte for byte):
- **PATH** is `policy.session_path`: the git wrapper, then the uv wrapper, then the platform's PATH, written whole (the
  tool doesn't expand `$PATH`). Each wrapper only where this machine serves it, independently: the git wrapper where
  the broker can run (`git_broker.unsupported`), the uv wrapper where the runner gives the uv capability. With neither
  (Linux) the session's PATH is the tool's own, as before; the settings report says why for each.
- **`GIT_SOCKET`** (the current spelling, as sandboxed-run sets it for services) names the broker's session socket,
  `policy.session_git`. A session is its sandbox (as in slice 5d), so everything that takes `GIT_SOCKET` to mean "the
  broker does this" does so in a session too, by design:
  - the git wrapper (`git_wrapper.main`), and `brunna git`;
  - merge-branch, which then lands through the platform's `land` (`lands`; tested from a session's env in
    `test_platform_folder.SessionGit`);
  - the test runner's `exclude-add` (`test-runner.py`);
  - `project-git-job.py` (`BROKER`, and its exclude op);
  - `hubpaths.sh`'s `memory_ff`.

  The session socket serves every one of the broker's own operations (`platform_op`), `land` included.
- **Until step 6 declares the broker's service, nothing listens on the socket.** A switched-on project's session
  writes and merge-branch then fail with "the platform's git broker can't be reached", and nothing is run: closed,
  never the real git. No project is switched on.
- **`allowUnixSockets`** lists that socket, as named and as it resolves, in `session_settings` only: `settings()`,
  which confined runs and the services' policy share, carries none. A user's own `allowAllUnixSockets` still carries.
- **Measured 12-04 on 2.1.335:** with the socket listed, a session connects to it, through the given spelling or the
  resolved one (`/tmp` and `/private/tmp` both worked listed alone), with its folder in `denyRead`, and by its name from
  its folder when the path is over 103 bytes (`unix_connect`'s `chdir`, into a read-denied folder too). Unlisted, the
  connect is refused (EPERM).
- **The helpers are in `policy.py`**, which `conformance.code_digest` hashes, so a change to them reruns the checks.
- **The canary's positive control** (`_git_writes`): in a repo the broker made, the session's bare `git commit` must
  land through a broker run for the throwaway world, with the broker's log saying `session`/`commit`/exit 0, and the
  same commit by the real git named by its path must show the sandbox's refusal and land nothing. The world keeps the
  shared folder in its state, so its policy leaves the state readable (a live session's is denied), and the wrapper
  would take itself to be outside a sandbox; the control's settings deny the state as live ones do.
- **The sandbox's own git variables (found by that control, 12-04).** Claude Code's sandbox sets git's variables in
  every Bash command, and `git_allow` refused a forwarded call carrying any `GIT_CONFIG*` or `GIT_SSH*`, so every write
  through the wrapper exited 2. Measured on 2.1.335 over several sessions:
  - `GIT_CONFIG_PARAMETERS='http.proxyAuthMethod=basic' 'credential.http://127.0.0.1:<port>.helper='`, the port
    changing per session;
  - when the session folder is a repo, also `GIT_CONFIG_COUNT=2` with `safe.directory` = the folder and the folder
    followed by `/*`;
  - `GIT_SSH_COMMAND`, one fixed command (ssh with a `ProxyCommand` that evaluates `SRT_SSH_PROXY_COMMAND`).

  The coordinator decided 12-04: the refusal was a design detail. It exists because those variables would change what
  git does, and the broker never runs git in the caller's environment, so exactly these values are accepted and
  dropped.
  - **Declared by the adapter** (tool neutrality): `runtime_claude.sandbox_git_env()` gives a neutral table (the exact
    ssh commands, the proxy URL patterns, the proxy auth methods, whether the session folder comes as
    `safe.directory`), with the measurement beside it; `runtime_ports.sandbox_git_env()` collects the protected
    runtimes' tables. `git_allow`, the wrapper and the broker name no tool's values (`test_runtime_boundary` holds
    them neutral and refuses the sandbox's `SRT_*` names there).
  - **`git_allow.sandbox_set`**, which the wrapper and the broker's own check share, matches only those tables:
    - `GIT_CONFIG_PARAMETERS`, parsed strictly in both of git's forms (`'k=v'` and `'k'='v'`, git's `'\''` escape),
      holding only the proxy pairs: `http.proxyAuthMethod=<a declared method>`, an empty `credential.<url>.helper`
      whose URL a declared pattern matches whole;
    - `GIT_CONFIG_COUNT` and its pairs, parsed strictly (a plain count, every pair present, none past it), holding
      only the session folder: exactly `safe.directory=<folder>` and `safe.directory=<folder>/*`, the folder absolute,
      not `/`, with no `*`, and holding the call's working folder (the wrapper's, and the request's at the broker);
      never the proxy pairs;
    - `GIT_SSH_COMMAND`, a declared command byte for byte.
  - **Everything else refuses as before:** another pair or key, a helper with a value, another host or scheme,
    broken quoting, a count that doesn't match, one `safe.directory`, a folder not holding the call, another ssh
    command, and anything at all for a runtime that declares nothing. `GIT_SSH` and every other `GIT_SSH*` stay
    refused.

  What it accepts is dropped (`Call.dropped`): never in the env the broker's git gets, and named, never valued, in
  the broker's log (`dropped`), which the canary's control checks names every variable the tool's sandbox set. Tests:
  `test_git_allow.SandboxSet` (the declared forms, each near miss, no declaration);
  `test_git_broker.EndToEnd` (a commit through the wrapper with them lands and is logged, a near miss is refused by the
  wrapper and by the broker's check).

### Switch state: the rebuild's record is the authority (12-04, the owner's choice, r5)

**The problem.** Once a project's git dir is rebuilt to be written only through the platform, everything that runs
its code must keep the fence. Until now the record of the rebuild was a cache of a fact decided elsewhere:
`git_broker.rebuilt()`, the broker's `repos.json`. The deciding places were the registry entry's `enforce`,
`brunna.json`'s `service_sandbox_exempt`, the published index and its roster fallback. Switching the project off and
on again left the record standing while services, jobs, tests and sessions had run unfenced in between. Four designs
that kept the record in step with every way of switching off were refused by review (the section below, kept for
reference). The owner chose (12-04) to turn it round: the record decides, and the registry follows it.

**After its blind review (12-04): r2.** The owner's approach stands: the record decides, only `git-broker off`
removes it, and a registry edit alone never unfences. The review found three gaps within it:
- **B1:** the record pinned the name, not the folders. Everything else decides by folder, so a copy under a new name
  or a path edited away escaped it. The recorded paths are now published, and overlapping entries are refused.
- **B2:** `uninstall` was a second way to remove records. It now refuses while one stands.
- **B3:** the rebuild and a registry edit could interleave. Every change to the record now happens under the registry
  lock, followed by a publish in the same critical section.

The should-fix items and nits are folded in below.

**After its second review (12-04): r3.** The approach holds: no deadlock, and the owner always has a way out. One
blocking finding: the overlap refusal and every by-folder decision compared path strings. On APFS the same folder can
be reached in another case, another Unicode normalization, or through a firmlink (`/System/Volumes/Data/…`), and each
got past. Folders are now compared by identity, and connecting, onboarding and idea creation refuse by folder before
they write anything. Also folded in: `off` publishes before it unlinks; the runtime folder is pinned as a real path;
exemptions for a recorded project; an index format bump; a rebuild with a record standing; the nits.

**After its third review (12-04): r4.** The approach holds, `off` is crash-safe, and the format bump is acceptable.
Two blocking findings, both in the overlap rule:
- "its last valid doc is kept" could republish an overlapping doc: where the overlap predates the rebuild, or where
  the disk changed under an unchanged YAML. An overlapping entry is now published disabled, never from a fallback.
- "can't stat counts as overlapping" refused folders that don't exist yet. A missing folder is now compared from its
  nearest existing ancestor.

The should-fix items are folded in briefly. What can only be settled in code is listed as build-review items at the
end.

**After its fourth review (12-04): r5.** One blocking finding: the disabled doc kept its paths, so a by-folder lookup
could still land on it. It now carries none, and on an identity tie the lookups prefer the recorded project. The
`rebuilding` record now carries the paths and identities from the start, and the final write re-checks them under the
lock. Three nits are folded in.

**The record.**
- `<state>/git-broker/<project>/switch.json`. Its states:
  - `{state: "rebuilding", workspace, runtime}`: written by `git-broker rebuild` before the swap, with the real paths
    and their volume-UUID/inode identities from the start (r5 S-1), so pinning and the overlap refusal hold during the
    rebuild. It counts as present for everything below (the project is fenced), and `switch_state` reads it as not
    rebuilt (B3);
  - `{state: "rebuilt", at, workspace, runtime}`: written last. That is after every repo is swapped in and recorded,
    every unit re-rendered, and the session files rendered fenced. It carries the workspace's and the runtime folder's
    real paths with their identities, and the `.git` dev/ino the rebuild made. Before it, under the lock, the rebuild
    re-checks that the YAML's own `enforce` is on, that its paths equal the recorded ones, and that nothing overlaps;
    otherwise it writes nothing and fails (r5 S-1). If the publish that follows the write didn't happen, the rebuild
    fails loudly.
- **Only two commands change it** (B2):
  - `git-broker rebuild` writes it;
  - `brunna git-broker off <project>` removes it (the owner's, an interactive yes).

  `uninstall` refuses while any `switch.json` exists: "run `brunna git-broker off <project>` first". The owner then
  sees each project he is switching off.
- **Every write or removal happens under `registry.refresh_lock` (exclusive), followed by a publish in the same
  critical section** (B3). So every published index matches the record, and refresh reads the records under that
  lock.
- **Absent means `ENOENT` or `ENOTDIR` only** (S5). Any other error reading it (`EPERM`, a torn file) counts as
  present: failing closed only ever keeps a project more protected.
- It is left out of every backup (its exclude spelled as `backup.include` spells `.state`, so it matches the same
  folder; r4 nit),
  and a restore of `.state` drops it. A project restored onto a machine is not rebuilt there.
- **When the overlay lands, `INDEX_FORMAT` is bumped**, so older code refuses to overwrite the index and its
  `published()` raises `NoIndex` (fails closed). Older code's `--rebuild` skips that guard, so the platform's notes
  say: run `git-broker off` for each recorded project before reverting past this (r4 S7). The overlay applies under
  `rebuild=True` too.
- **Migration:** a `repos.json` without `switch.json` at landing is doctor's escape row below; such a project counts
  as not recorded.
- Doctor names a leftover `rebuilding` record with no YAML and no old doc (r5 N-3).
- **The escape when `off` can't run** (documented, by hand): deleting `switch.json` is the owner's own act; doctor
  flags a project with a broker record in `repos.json` and no `switch.json`.

**While a record exists, the project is switched on, whatever the registry says.** Every place that decides whether a
project's code runs sandboxed and git-fenced reads that decision through the record:
- **`registry.refresh()`** (under its lock) lists `git-broker/*/switch.json` itself (S2). A listing that fails keeps
  the old index. For each project with a record it publishes the doc with:
  - `enforce.sandbox: true` and `enforce.git: platform`, not exempt;
  - **the workspace and the runtime folder taken from the record** (B1). There is no `paths.runtime`:
    `registry.dirs()` derives `<services_root>/<name>` when the entry has a top-level `runtime:` key. So for a recorded
    project `dirs()` prefers the overlay's value. A YAML whose workspace differs, whose `runtime:` key is missing, or
    whose derived runtime folder isn't the recorded one is the "paths differ" error, and the recorded ones are kept.
    `manifest.update` can't drop `runtime:` while a record stands (S3);
  - `switch: {at, yaml_enforce, yaml_present}`, so doctor can tell where the YAML disagrees.
- **That overlaid doc is validated** (S3), with the exempt rules skipped for a recorded name, since
  `isolation.sandboxed()` ignores the exemption there. Doctor tells the owner to take the name out of
  `service_sandbox_exempt` or run `off`. An invalid doc keeps the project's last valid fenced doc
  (`old["projects"][stem]`, else the minimal doc below), and refresh reports an error. The overlay applies only to
  the published projects, never to the per-entry cache. It applies in `computed=True` too.
- **With no old doc** (the YAML removed and no earlier publish), refresh publishes a minimal fenced doc from the
  record: the name, the paths, `enforce`, and no services or jobs. The cache-cleaning loop spares the stems that have
  a record.
- **Refresh refuses any other entry that overlaps a recorded folder** (B1). That is an entry whose workspace or
  runtime is, contains, or sits inside a recorded folder, or whose `allow_write` covers one. It is an error. **Such an
  entry is published as a minimal disabled doc** (r4 B-1): no services, no jobs, no session settings, **and no paths,
  runtime or `allow_write`** (r5), so no by-folder lookup can land on it. Doctor says why. It is never published
  from a fallback (its last valid doc) whose own folders overlap. That covers an overlap that predates the rebuild
  (a case-variant workspace, an `allow_write` that covered A), and one that came from the disk changing under an
  unchanged YAML (B's folder replaced by a link to A's).
- **Overlap is decided by identity, not by path string** (r3):
  - "is" and "inside": walk the entry folder and its ancestors, comparing each with the recorded workspace and
    runtime folder;
  - "contains": walk the recorded folder's ancestors, comparing each with the entry folder.

  A recorded folder is compared three ways: by its stored identity, by a live stat of its recorded real path, and by
  that path's `realpath` string. An identity is the volume's UUID with the inode, since `st_dev` alone can change
  across reboots (r4 S4). Another case, another Unicode normalization or a firmlink (`/System/Volumes/Data/…`)
  resolves to the same identity.
- **A missing folder** (r4 B-2): on `ENOENT` or `ENOTDIR` the walk starts from the nearest existing ancestor. A missing
  folder can be "is" or "inside" only through an ancestor, and contains nothing. Only other errors (`EPERM`, `ELOOP`,
  …) count as overlapping. A recorded runtime folder that doesn't exist yet is compared the same way. So idea
  sandboxes, onboarding into a new folder, runtime folders not yet made, and a workspace awaiting `recover-project`
  aren't refused for being missing.
- **Every other by-folder decision** (r4 S3), in three groups:
  - **by identity already:** `gitdirs.holder`;
  - **by string, but a miss fails closed:** `policy.project_at` in the policy's own use, `project_git.sandbox_of` /
    `registered_main`, `Broker.claimant`;
  - **by string, and a miss carries on:** `render-project-settings`' `--worktree` (~1703), `policy.project_at` in
    `project_git.op_lock` (~266), `test-runner.same_project` (~193). These go through `gitdirs.holder` (identity), or
    the build says why the string is safe there (a build-review item).

  **On any identity tie the recorded project wins** (r5): `policy.project_at` (and so `project_git.project_at`),
  `scope_of`, `op_lock`, render-project-settings' `--worktree` and `gitdirs.holder`'s `setdefault` all prefer it.
- **Order inside refresh** (r5 N-1): the overlay is applied to the projects before refresh's index-wide computations
  (`job_cycles`, `state_name_clashes`, `ignored_before`, `unconfined_sandboxed`, which then refuses, and the label
  clashes).
- **Two recorded projects overlapping each other** (r5 N-2): both get the fenced overlay, and the error is reported.
- **`hubconf.projects()`'s roster fallback** does the same for a project with a record: it lists the records, reads
  each record's JSON (standard library only), takes the paths from it, and applies the same identity overlap to the
  other entries (r4 nit).
- **`isolation.sandboxed()`** decides from the published doc's `switch` field, and ignores `service_sandbox_exempt`
  for a project with one. It reads the file only where the doc can't be read, and inside a sandbox it checks
  `isolation.platform_readable()` first, so an `EPERM` there isn't taken for a present record. The roster fallback
  inside a sandbox does the same (S5, r4 nit). An exempt recorded project is refused by `git_broker.not_ready` and
  `git_rebuild` with that reason (r4 nit).
- **`policy.git_platform()`** reads the doc as published, so it follows.

**The registry edit alone does nothing to the fence.** Doctor, the status page and `registry.py check` say, for a
project whose YAML is off, exempt, removed or moved while the record stands: "still switched on: run `brunna
git-broker off <project>` to switch it off". The refusal messages that today tell the owner to edit the registry say
the same (`git_rebuild_write`, `agenthub`, `registry.py`).

**What else refuses while a record stands.**
- **Renames** (S1): `rename-project.sh` and `upgrade-idea.py --rename` refuse while the source or the target name has
  a record; `project-rename.py` refuses in its step 1, before GitHub is touched (r4 S6). The order is
  `git-broker off`, the rename, then `git-broker rebuild`.
- **New projects:** connecting a folder, onboarding and idea creation refuse a name that has a record, and **refuse a
  folder that overlaps a recorded one, by the same identity test, before they write anything** (r3).
- **`uninstall`'s refusal** names the path it couldn't list when `git-broker/` can't be listed.
- **`git-broker restore`** refuses while a record stands.
- **`recover-project`** at a recorded path recovers the folder; `switch_state` then reads "recorded, mismatch", and the
  owner rebuilds (r4 nit).
- **Moving the roots** (r4 S8): a change of `services_root` or `workspace_root` while a record stands is a "paths
  differ" refusal in `config check`. The runtime folder is also derived outside `registry.dirs()` (`lease-runner`
  ~1129, `hub-run` ~69, `git_remote` ~1057 and ~1254, `service_mail`, `project_data` ~71); routing those through
  `dirs()` is a build-review item.

**Switching off, in order** (S4, r3). `brunna git-broker off <project>`:
1. refuses from a linked worktree, or when the running code is superseded;
2. under the registry lock, computes and publishes the index as if the record were absent (the published doc now
   follows the YAML);
3. unlinks the record, only after `index.json` is written, and releases the lock;
4. runs render-services for the project;
5. runs render-project-settings, with each runtime's session files.

The render steps run after the lock is released. If the publish fails, the record stays, the project stays fenced, and
`off` exits non-zero saying so. `registry.PUBLISHED == False` counts as a failed publish, since `wrong_registry` and
`superseded` return normally (r4 S5). Doctor flags a record present whose published doc has no `switch`. `off` is
idempotent: with no record it still refreshes and renders. From then on the git dir is not trusted: switching on
again is the full `git-broker rebuild`, every step.

**The rebuild's precondition** (S7) requires the YAML's own `enforce` to be on (`sandbox: true`, `git: platform`),
read without the overlay. A record alone doesn't make a project eligible for a new rebuild. It refuses while any
other entry overlaps the project's folders by identity (r4 B-1). All of it is checked again, with the paths, under
the lock at the `rebuilding` write.

**A rebuild with a record standing** (r3):
- **paths that don't match** the record: refused, and doctor says "`git-broker off`, then rebuild";
- **only the `.git` dev/ino differs:** the rebuild goes ahead over the existing record;
- **a leftover `rebuilding`:** a new rebuild overwrites it.

**Rebuilt, as readers see it.** `git_broker.switch_state(project)` is the one accessor, with four states:
- **"off":** no record;
- **"on, not rebuilt":** the registry has it on and there is no record yet, or the record says `rebuilding`;
- **"recorded, mismatch":** the record exists, but its paths or `.git` dev/ino don't match the workspace's now. The
  project stays fenced, the broker doesn't serve it, and doctor says to rebuild;
- **"rebuilt":** the record exists, its state is `rebuilt`, and its paths and dev/ino match.

Every reader of `rebuilt()`, and of `repos.json` for this question, goes through it (a grep test).

**What this leaves out on purpose.** A project switched on in the registry but never rebuilt is "on, not rebuilt",
fenced where the policy says (as today). The record isn't a cache to keep in step: only the two commands change it,
both under the registry lock, so no other door can make it stale in the unsafe direction.

**Landing step** (S6, r4 S7): every long-running service started from the platform's code (the lease runner, the
capability runner, the service proxy, the status page) is restarted, since each holds the old code.

**Build-review items** (settled in the code, not here):
- the carry-on by-folder decisions routed through `gitdirs.holder`, or the reason a string is safe;
- the runtime folder's other derivations routed through `registry.dirs()`;
- the volume UUID's source and its cost per stat.

**Tests:**
- **the registry edit:** a YAML switched off, exempt, sandbox off, `enforce` removed, the file removed or made invalid.
  The published doc, the roster fallback, `isolation.sandboxed()` and `policy.git_platform()` all still say fenced
  while the record exists, and doctor says how to switch off;
- **the paths** (B1): a path change in the YAML is an error and the recorded paths are published; A → B → A keeps
  them throughout; a missing `runtime:` key, or a different `<services_root>/<name>`, is the same error, and
  `manifest.update` can't drop `runtime:`;
- **identity** (r3): the recorded folder named in another case, another normalization and through
  `/System/Volumes/Data/…` is refused as overlapping; connecting, onboarding and idea creation refuse such a folder
  before writing anything; an `EPERM` or `ELOOP` counts as overlapping;
- **an overlap that predates or follows the rebuild** (r4 B-1): a case-variant workspace or an `allow_write` covering
  A already there at the rebuild; B's folder replaced by a link to A's under an unchanged YAML. Each publishes B as the
  minimal disabled doc, never its last valid doc, and the rebuild's precondition refuses while either stands;
- **missing folders** (r4 B-2): a new idea sandbox, onboarding into a folder not yet made, a runtime folder not yet
  made, a workspace awaiting `recover-project`. None is refused for being missing; one whose nearest existing
  ancestor is a recorded folder is;
- **the publish flag** (r4 S5): `off` with `PUBLISHED == False` exits non-zero and keeps the record;
- **overlap** (B1): a copy under a new name, an entry inside or around a recorded folder, another entry's
  `allow_write` covering one: each refused, not published;
- **no old doc** (S2): a removed YAML publishes the minimal fenced doc; the cache loop spares its stem; a failed
  listing keeps the old index;
- **validation** (S3): an overlay that doesn't validate keeps the last valid fenced doc and reports;
- **uninstall** (B2): refuses while a record exists;
- **renames and new names** (S1): `rename-project.sh`, `upgrade-idea --rename`, onboarding and idea creation refuse
  a recorded name;
- **the rebuild against a registry edit** (B3): an edit racing the rebuild's `rebuilding` write and its final record.
  Every published index matches the record, and the switch reads "on, not rebuilt" until the final write. A path edit
  mid-rebuild, and a new overlapping entry mid-rebuild, are each pinned or refused while `rebuilding` stands; the final
  write then writes nothing and fails (r5 S-1);
- **lookups through the overlapping spelling** (r5): a session or worktree opened through B's spelling of A's folder
  resolves to A and is fenced;
- **two recorded projects overlapping:** both fenced, the error reported; a leftover `rebuilding` with no YAML and no
  old doc named by doctor;
- **switching off** (S4): the index published before the record is unlinked; a publish that fails leaves the record
  and exits non-zero; the renders run after the lock is released; `off` with no record still refreshes and renders; a
  linked worktree's `off` refuses;
- **exempt** (r3): a recorded name in `service_sandbox_exempt` still validates and is fenced, and doctor says what to
  do; an invalid overlay falls back to `old["projects"][stem]`, else the minimal doc;
- **the format** (r3): older code with the old `INDEX_FORMAT` refuses to overwrite, and its `published()` raises
  `NoIndex`;
- **a rebuild with a record standing** (r3): a path mismatch is refused; a dev/ino mismatch rebuilds; a leftover
  `rebuilding` is overwritten; a failed publish after the record write fails the rebuild; `restore` refuses;
- **readers** (S5): `EPERM` on the record counts as present; a sandboxed reader checks `platform_readable()` first and
  decides from the doc's `switch` field; the roster fallback inside a sandbox does the same;
- **the escape:** doctor flags a broker record in `repos.json` with no `switch.json`;
- **the precondition** (S7): a YAML off with a record standing doesn't make the project eligible for a rebuild;
- **off then the same edit:** unfenced, and a later switch-on needs the rebuild;
- **the states:** an unreadable record is fenced; a record whose dev/ino or paths don't match is "recorded,
  mismatch", still fenced;
- **backups:** a backup leaves the record out;
- **the accessor:** the grep test.

**As built (12-04).** As written above; where the code settles something the section leaves open:
- **The record** is `bin/switch_state.py` (standard library only, so `hubconf`'s roster fallback reads it too):
  `read()` is `None` only on `ENOENT`/`ENOTDIR`, and anything else (a torn file, `EPERM`, a link, a shape that isn't a
  record) is `UNREADABLE`: present, fenced, with no folders published; the folders its project last had stay claimed
  (`switch.held`, which no lookup reads), so an entry overlapping them is still published disabled. A missing `git-broker/` is "no records"; one that can't be
  listed raises, and refresh keeps the old index. The writes are the rebuild's `Switch.begin`/`Switch.finish` and
  `off`'s `Switch.off` (`bin/git_rebuild_write.py`), each inside `registry.switch_lock()` (exclusive, refused from a
  linked worktree or superseded code) with `registry.publish_switch()`, which resets `PUBLISHED` and returns the
  index only when this call published it. A `begin` whose publish fails or raises takes the record back (nothing is
  swapped yet), and re-checks under the lock that a record standing can be read; a `finish` whose publish fails fails
  the command with the record standing.
- **The overlay** is `registry.switch_overlay()`, run after the per-entry caches are written (they never hold an
  overlay: each doc is copied) and before `job_cycles` and the other index-wide computations. A recorded doc carries
  `switch: {state, at, workspace, runtime, yaml_present, yaml_enforce}`; `dirs()` takes the runtime folder from it.
  The doc that is validated is the overlaid one without `switch` (a YAML or a letter can't carry a `switch` key: it is
  an unknown field). The names with a record are held in a thread-local for the whole refresh, so their YAML and their
  overlaid doc both validate without the exempt rules (`registry.exempt()`); outside a refresh (`manifest.update`, a
  single entry's check) the record itself is asked. A YAML that validates only because its record stands is never
  cached as the last valid entry. A record with no runtime folder publishes no `runtime:` key. A disabled entry is
  `{v, name, enforce: {sandbox: true}, disabled: {overlaps}}`. The notices for a YAML that disagrees go into the
  index's `switched` (present only when non-empty): `registry.py check` prints them, doctor and the status page show
  them. "Paths differ" is an index error, so `registry.py check` and config check (which validates the config through
  the same refresh) fail on it: a changed `services_root` changes the derived runtime folder and is refused that way.
  `workspace_root` derives nothing a record pins (a workspace is written in its entry), so it needs no check of its
  own.
- **The rebuild:** `git_rebuild.own_entry()` reads the YAML's own enforce (the published doc when it has no overlay,
  else `registry.yaml_entry()`); `switch_refusals()` and `overlapping()` are the preconditions; `command()` writes
  `rebuilding` before the hold, then, after the hold (units rendered fenced) and `render-project-settings --only`, the
  `rebuilt` record with the `.git` identity. A stop in between leaves `rebuilding` (fenced, not rebuilt), and the
  command says so. `restore` refuses while a record stands; the undo messages name `git-broker off`.
- **`brunna git-broker off <project>`** is `git_rebuild.py`'s third command (so `brunna git-broker` routes it as it
  routes `rebuild`): an interactive yes at a terminal, `Switch.off`, then `render-services` and
  `render-project-settings --only <project>` after the lock is released.
- **The broker** serves a project only when `switch_state()` says `REBUILT`; `MISMATCH` has its own refusal. A
  runtime folder that had no identity at the rebuild (not made yet) is pinned by its path alone.
  `rebuilt()` is gone (`rebuilt_at()` for doctor), and a test keeps every other reader of `repos.json` out.
- **Refusals:** `uninstall` (dry run too), `rename-project.sh` (asked on the hub machine through `switch_state.py
  recorded`), `project-rename.py` before GitHub (result `busy`, 409 in the lease runner's contract), `upgrade-idea.py --rename`; `connect.py`, `onboard-project.sh` (before
  its `mkdir`) and `create-idea-sandbox.py` through `switch_state.new_project_refusal()`. The backup excludes
  `<state>/git-broker/*/switch.json` in each spelling of `.state` that `backup.include` has, and `backup.py restore`
  excludes `**/git-broker/*/switch.json` from what it restores. restic refuses `--include` and `--exclude` together, so
  a restore with `--include` passes no exclude and then removes the records it brought (only new ones, and never in a
  target holding the live state: a record standing there is removed only by `off`). `rename-project.sh` run from a
  newer checkout against a hub machine on older code finds no `switch_state.py` there and refuses ("can't be read"):
  upgrade the hub machine first.
- **The landing step:** `INDEX_FORMAT` is 3, written only when the index carries an overlay (a record stands); an index
  without one is still written as format 2 (`PLAIN_FORMAT`), so processes running older code keep reading it until a
  first project is rebuilt. Restart every long-running service started from the platform's code (the lease runner, the
  capability runner, the service proxy, the status page) before the first rebuild, since older code refuses format 3.
  Before reverting past this, `git-broker off` each recorded project (none exists until `FINISHED` lets a rebuild run).

Build-review items, settled:
- **The carry-on by-folder lookups go through `gitdirs.holder`:** `project_git.holding()` (all projects' workspaces,
  by identity) serves `op_lock` and `render-project-settings --worktree`, and `test-runner.claimant` (which
  `same_project` asks) now walks `gitdirs.holder` over every sandboxed project's roots. `gitdirs.holder` takes
  `prefer`, and `sandbox_of`, `holding`, `claimant` and `policy.project_at` all prefer a recorded project on a tie.
  `policy.project_at` stays a string comparison in the policy's own use, since a miss there fails closed.
- **The runtime folder is derived in one place:** `hubconf.runtime_dir()` (the record's folder for a recorded
  project, else `<services_root>/<name>`), which `registry.dirs()` calls, and so do `lease-runner.secret_paths`,
  `hub-run.find_workspace`, `git_remote.project_of_folder` and `sandboxed_folder`, and `project_data._own_folders`
  (hub-run and git_remote's client run inside a sandbox, so they don't import the registry). `service_mail` names
  `<services_root>/<name>` only for installed services, never projects, so it stays.
- **The volume UUID:** macOS `getattrlist(ATTR_VOL_UUID)` through `ctypes` (any path on the volume answers; about 25
  µs), asked on every identity, never cached: the System and Data volumes of one APFS group share `st_dev` and have
  different UUIDs, so a cache keyed by `st_dev` gave a Data folder the System volume's UUID. A failed lookup falls
  back to `dev<st_dev>`. On Linux the identity is `dev<st_dev>:<ino>`: the device number is stable for a fixed
  disk, and the live stat and realpath comparisons cover the rest. The broker doesn't run there anyway.

The live check before and after (no project has a record): `render-project-settings --report`, every project's policy,
`isolation.sandboxed`, `git_platform` and `dirs`, the computed and the published index's projects, the roster fallback,
`render-services --dry-run` and `registry.py check` are identical, and so is the published index, `format` included
(2 while no record stands); a `switch` field appears only for a recorded project.

### Switch state: when a project counts as rebuilt (12-04, r4)

**Superseded** by the section above (the owner chose "the record is the authority", 12-04). Kept for the reasons the
other ways were set aside.

Broker-wide: Claude's half (on main) and Codex's alike. It replaces every "is this project rebuilt?" in the step 4
sections below. It lands before `git_broker.FINISHED` flips, and before any Codex item.

**After its blind reviews (12-04).** How the section got here:
- r1 kept the evidence in `repos.json` and cleared it on unfenced session renders.
- r2 moved it to a locked file with an epoch, wrote it last, and cleared it wherever a project's policy was computed
  while off. Its review found doors to "off" that never reach `policy()`.
- r3 gave "off" one door: the registry refused the edit until the owner ran `git-broker off`. Its review found that
  this changes the owner's procedure, which would need his sign-off.
- r4 keeps today's procedure: the owner edits the registry as now, and `registry.refresh()` itself clears the evidence
  before it publishes an index in which the project would run unfenced. That holds only if every fencing decision reads
  the published index, which r4 also makes true (`service_sandbox_exempt`, the roster fallback).

**The problem.** `git_broker.rebuilt()` reads only the workspace's entry in `repos.json`, written once by the rebuild.
Nothing clears it: a project switched off keeps it, its sandboxes are built without the fence, and when it is switched
on again the record makes it count as rebuilt, so none of the switch steps run.

**The clear happens in `refresh`, before publishing.** `registry.refresh()`, in this order:
1. computes the new docs, the effective `service_sandbox_exempt` included (below);
2. for each project with evidence (`git_broker.has_evidence`) whose new doc would run unfenced, clears the evidence
   under the switch lock, bumping the epoch. "Unfenced" means any of:
   - `enforce.git` no longer `platform`;
   - `enforce.sandbox` false, or `enforce` removed;
   - exempt;
   - the project removed (cleared first, then dropped: S4);
   - `paths.workspace` or `paths.runtime` changed;
   - its folders claimed by another entry: another entry whose workspace or runtime resolves into them, as a copy
     under a new name would (S3). Another project's `allow_write` covering the folder counts as a claim too: that
     project's sandboxes would write it unfenced;
3. then writes the per-project caches (`<stem>.json` by `write_atomic`, S4) and `index.json` atomically.

**Failures and costs.**
- **If a clear fails,** refresh publishes the last valid entry for that project instead (fail closed). It alerts the
  owner directly, not through `alert.route`'s day of waiting, deduped by `alert.once` (S8). The scheduler's refresh
  sends it.
- **A stray edit costs a full rebuild.** Any of these edits, even one undone a minute later, clears the evidence, so
  the next switch-on needs `git-broker rebuild` with every step. The owner is told so when the clear happens.
- **`brunna git-broker off <project>`** stays as an optional explicit command. It clears the evidence and says the
  registry edit can follow. It is not a required door.

**The directions the platform gives match it.** These now say that switching off clears the evidence and that
switching on again needs a full rebuild:
- `git_rebuild_write.py` (~731, the restore's "switch it off in its registry entry first");
- `agenthub` (~1961, doctor's exempt row);
- `registry.py` (~511 and ~592, the exempt checks).

**Every fencing decision reads the published index.**
- **`service_sandbox_exempt`** (B1): today `isolation.sandboxed()` reads it live from `brunna.json`, through
  `hubconf.config()`'s per-process cache. Instead `refresh` writes each project's effective exempt status into its
  index doc (`sandbox_exempt: true`), and `isolation.sandboxed()` reads only the doc. An exemption added to
  `brunna.json` then takes effect only when refresh publishes it, after the clear.
- **The roster fallback** (S5): when `hubconf.projects()` falls back to the roster (`index.json` missing or
  unreadable), its docs carry `"_roster": true` and lack `enforce.git`. `policy()` refuses a marked doc of a sandboxed
  project before anything else, so nothing is built from it, and its belt-and-braces check never clears on one. This
  is an existing bug, fixed in the build.
- **The scheduler and render-services** read `index.json` directly. That is fine once the index is published after
  the clear.
- **A hand-edited `index.json`** is outside the property.

**The evidence and its lock.**
- **`<state>/git-broker/<project>/switch.json`**, its own file; `repos.json` and its writers never touch it. Its states
  (S1):
  - the rebuild's start writes `{epoch, rebuilding: true}`;
  - the final record writes `fenced: {epoch, at}` and drops `rebuilding`;
  - a clear drops both and bumps `epoch`.

  **Evidence** is `fenced` or `rebuilding`. A `switch.json` that can't be read counts as evidence, and a clear may
  replace it. Each write is a temp file and rename, under the lock.
- **`git_broker.has_evidence(project)`** (S2) needs no registry: true when the file holds `fenced` or `rebuilding`, or
  can't be read. `refresh` and `isolation` use it; `switch_state` stays for the readers below.
- **The lock:** `<state>/git-broker/<project>/switch.lock`, an exclusive `flock` per project. Readers don't take it.
  It is always the outermost lock, never taken under a broker lock. Its takers:
  - refresh's clear;
  - `git-broker off`;
  - the rebuild, only to write its start and for the final compare-and-record, never across the render or a broker
    call;
  - the belt-and-braces clear.
- **The epoch:** monotonic; every clear bumps it, fenced renders never do. The final record re-checks under the lock
  that the epoch is still the one noted at the start, **and** that the project is switched on and sandboxed in the
  published index. Otherwise it records nothing and says why.

**Belt and braces in `policy()`** (S6). If a policy built for a registry project has `git_fence` None while that project
has evidence, it clears the evidence under the lock before returning, only when:
- the name is in the published index;
- the doc is the index's own (not a roster doc, not one the caller built);
- the call isn't a report (`--report` and the like never clear).

A process that isn't the live platform (a linked worktree's, whose `.state` is the main checkout's) refuses rather
than clears. A clear that fails raises, and nothing is built. For a name with no `switch.json` it is a no-op and makes
no folder or lock.

**Written last.** The rebuild records `fenced` only after every repo it rebuilds has been swapped in and recorded in
`repos.json`, and after the post-swap render. A rebuild that stops before that, or rebuilds only some of a multi-repo
project's repos, stays `rebuilding`: evidence for refresh (so an off clears it), and "not rebuilt" for readers. It may
leave a `before-*` folder behind, as a crash does today; the next rebuild names it. The rebuild gains a render step for
Claude's half, and its post-swap render covers every installed runtime's session settings.

**Validity is checked when read.** One accessor, `git_broker.switch_state(project) -> (state, at)`, where `state` is
"off", "not rebuilt" or "rebuilt". "Rebuilt" needs all of:
- switched on in the published index;
- `fenced` with the current `epoch`;
- the broker's workspace record in `repos.json` whose `dev`/`ino` match the current `.git`.

A file that can't be read is "not rebuilt". Every reader uses it and none re-derives it:
- the broker: `Broker.recorded`, `records`, `context()`;
- `land` and `git_rebuild`'s preconditions;
- the Codex renderer's check that the broker's record lists a worktree (unbuilt);
- `holding` and `gated` (`runtime_ports.py`);
- doctor's row, the status page, `unconfined(project)` (unbuilt);
- `agenthub`'s status line.

`rebuilt()` becomes a wrapper for the move, then goes. A grep test refuses any read of `repos.json` or `switch.json`
outside `git_broker`. The report paths only read.

**Renames, uninstall, restores, backups** (S7).
- `rename-project.sh` moves `git-broker/<old>/` to `<new>/` before `registry.py rename`, under the lock. It says what
  the path-keyed `repos.json` records read after a `--path` move; if `switch_state` then says "not rebuilt", the owner
  runs the rebuild again.
- `uninstall` clears the evidence in its step 3, as part of its own yes.
- `brunna git-broker restore` drops `switch.json` with the rest of the project's broker records.
- `registry.py check --rebuild` applies the clear as refresh does.
- `config-check --staged` runs against a throwaway `STATE`, so its refresh clears nothing real (fine).
- The backup leaves `git-broker/*/switch.json` out altogether, so a restored `.state` carries no evidence.

**Landing order:** the switch-state code, refresh's clear, the exempt status in the index, the roster mark and
`policy()`'s check land together. The capability runner and the lease runner are then restarted, as a landing step,
since they hold the old code.

**The two rules it has to satisfy, checked:**
- switched on and not yet rebuilt: "not rebuilt" (no `fenced`), so `holding` holds the sessions;
- switched off by any edit: refresh clears the evidence before the index that unfences the project exists, so nothing
  is built unfenced while evidence stands, and switching on again reads "not rebuilt" and runs every step.

**Tests:**
- **refresh's clear,** for each unfencing change: the evidence is cleared and the epoch bumped before the index is
  published, and a sandbox built from the new index finds no evidence. The changes: `enforce.git` off, `enforce.sandbox`
  off, `enforce` removed, exempt, removed, `paths.workspace` changed, a copy under a new name claiming the folder;
- **a clear that fails:** the last valid entry is published, and the owner is alerted once;
- **exempt** (B1): exempt plus evidence → refresh clears first, and the unit, job or tier runs unsandboxed only after
  the clear; `isolation.sandboxed()` ignores `brunna.json`'s list and reads the doc;
- **off and on again:** an edit off, then on → "not rebuilt", and the rebuild runs every step (with a stand-in loaded
  Codex thread and a Claude session's settings);
- **the states:** `rebuilding` counts as evidence; an unreadable `switch.json` counts as evidence and is replaced by a
  clear; the record refused when the project isn't switched on and sandboxed in the published index;
- **the roster fallback:** a `_roster` doc of a sandboxed project is refused by `policy()` and never cleared on;
- **belt and braces:** clears only for an index doc and not in a report; a linked worktree's process refuses; a name
  without `switch.json` creates nothing;
- **identity:** a workspace record whose `dev`/`ino` don't match `.git` → "not rebuilt";
- **written last:** a rebuild stopped after the swap → "not rebuilt", and still evidence for refresh;
- **renames and uninstall:** the folder moved before `registry.py rename`; uninstall's step 3 clears;
- **one accessor:** the grep test;
- **backups:** the backup's file list leaves out `switch.json`.

### Step 4, Codex: design (12-04, r8)

The counterpart of "Step 4, Claude" for a switched-on project's Codex sessions: the git fence, the wrapper and the
broker's session socket in the profile `runtime_codex.session_config` renders (`runtime-codex.md`, "Step 4 layer 1 as
built"), the canary that holds it per version, and the condition that lets such a session count as confined (the
owner, 12-01). Built 12-04 except what waits on switch state ("Step 4, Codex, as built so far", after the owner's
decisions below). Like Claude's, it is rendered only for a switched-on project, so no live rendering changes: a
project that isn't switched on gets byte for byte what it gets today.

**After the blind design review (12-04): r2.** r1 had one blocking finding, twelve should-fix and five nits; this text
holds them. **B1:** `confinement()` accepted a turn matching any of the last texts rendered into the folder, which
nothing cut at switch-on, so a session started before the switch (its `.git` writable) passed as confined. Fixed under
"Confined". The should-fix items changed the glob forms (a negated class crosses `/`), the canary's rule and targets,
the B1 checks' `holds`, which roots get the readable form, and the owner's questions; each is in place below.

**After the second blind review (12-04): r3.** One blocking finding, seven should-fix and six nits, held in place
below. **K1:** the fenced-text rule only refuses a session service; it doesn't stop its writes. A session whose
profile was rendered before the switch says `<ws>/.git = "write"` by path, so it can still write the rebuilt `.git`:
one started between switch-on's check for open sessions and the fenced render, a daemon thread with no process in the
project, and possibly a resumed or loaded thread keeping its old profile. Fixed under "Switching on": the fenced files
are rendered before the new git dir goes in, open sessions are counted after that render, and what a turn under an old
profile means after the switch is an alert, not a label. `exec resume` was measured (M17).

**After the third blind review (12-04): r4.** One blocking finding, six should-fix and three nits. **X1:** r3's count
of open sessions had legs that fail open: `lsof` failing returned no users, the daemon answering nothing (a timeout, a
backoff) wasn't a refusal, there is no call that lists a daemon's threads, only the daemon of one Codex home was asked,
stdio app-servers (remote clients) aren't that daemon, presence needs the user's hooks, and a session started with
`codex -C <ws>` from elsewhere has no cwd in the project. Each detector added had another such leg. r4 replaces the
count with a simpler rule under "Switching on": no Codex process of the owner's at all, found by executable, and a
process table that can't be read refuses. Every other check in this design that can't answer now refuses too.

**After the fourth blind review (12-04): r5.** The switch window is closed by the step order for rendered folders. One
blocking finding, eight should-fix and four nits. **K1:** a Codex session started *above* the workspace (`~/workspace`,
`~`, or under another Codex home) loads no rendered file, and Codex keeps read-only only the top `.git` of its own
writable places (M13), so it can write `<ws>/.git/config` at any time after the switch; neither the user-config check
nor the alert (mapped by the session's cwd) sees it. That is the boundary AGENTS.md already draws: a session the user
opens outside a project has only the tool's own protection, and the platform advises there. It is open point 6, with
detection that doesn't depend on hooks. The should-fix items tighten the switch: a measured profile re-read gates it,
"a Codex process" is a superset, the process listing is new and fails closed, the alert is Codex's effective access,
a version without a pass marks the project, the render takes a lock, and the platform's own Codex runs are handled.

**After the fifth blind review (12-04): r6.** The fence holds for sessions started in the rendered checkout; two
blocking findings, eleven should-fix, three nits. **B1:** the whole Codex half of the switch ran only when Codex was
in `runtime.installed`, so a Codex installed but not listed got no pass, no process rule, no config check and no
fenced file. It now runs whenever any Codex is found or listed, and the fenced file is rendered for every switched-on
project. **B2:** `apply_patch` was measured only by the login check, which gated "confined" but not the switch; a pass
of it is now required for every installed version (open point 3's cost changes with it). Measured without a login
(M20): a thread kept loaded in an app-server keeps the profile it loaded; a thread resumed in a new app-server takes
the current one. So the re-read becomes a per-version check that needs no login.

**After the sixth blind review (12-04): r7.** The first switch-on holds; one blocking finding, general to the broker,
seven should-fix and two nits. **B-a:** switching a project off and on again skipped the whole switch order.
`git_broker.rebuilt()` reads only the `repos.json` record, which switching off never clears; while off, sessions load
`.git = "write"` (a Codex thread keeps it while loaded, M20; a Claude session keeps the settings it started with), and
turning `enforce.git: platform` back on found the record, so `not_ready` passed and none of the steps ran. Fixed for
the whole broker under "Switching off invalidates the rebuild", Claude's half included.

**After the seventh blind review (12-04): r8.** The first switch-on holds again; the one blocking finding was again in
switch state, which is the broker's, not Codex's. So switch state moves to its own section above ("Switch state: when
a project counts as rebuilt"), as positive evidence read through one accessor, and this section points at it. The
review's should-fix items are listed below as review items for the build steps, not as new mechanisms here.

**Prerequisite: Claude's half.** On main a switched-on project's Claude sessions have no git wrapper on PATH, no
`<prefix>GIT_SOCKET` and no `allowUnixSockets` for the broker's socket, so they can make no git write at all. That is
being built separately; this design takes from it the neutral session PATH (`runtime_ports.session_path`, below) and
doesn't design Claude's rendering.

**What this replaces.** Measured below, and holding over the text above where they disagree:
- "The fence" and "What each runtime needs" planned `deny` globs on `**/.git`, `**/.git/**` and `**/HEAD` for Codex.
  A Codex `deny` is no access at all, so they refuse git's reads too (M13). The rendering below keeps the top `.git`
  readable.
- "Codex sessions reach any socket" (identity, S-d) holds only with Codex's network proxy off. With the proxy on, as the
  rendered profile has it, a session reaches only the sockets its profile lists (M14). The nonce still decides who
  calls; the socket rule is reinforcement.
- Question 4's "the Codex CLI's pool if it can be placed there": on 0.172 it can't (M16). The owner's answer (11-15,
  don't carve) covers the CLI's managed worktrees as it covers the app's.

**M13 (12-04, codex-cli 0.172.0, `codex sandbox -P <profile>`, a scratch `CODEX_HOME` and scratch repos, no login, no
model): the fence in Codex's own profile.**
- **Codex keeps the top `.git` of each place it writes read-only itself** (the built-in `-P :workspace`, a profile
  extending it with the shared temp folders `read`, a root named `write`; the second root's `.git` and `.GIT` were
  refused with no fence entry). So a target at the top `.git` of the session's folder tests Codex's protection, not the
  fence.
- **The exact `read` holds where Codex's own protection can't apply.** The session started in the folder above the
  repo, so the repo's `.git` was at the top of no writable place: with `<repo>/.git = "read"` and the trie below,
  `.git/canary`, `.git/config`, `mv .git`, a hard link to `.git/modules/sm/config` and to the submodule's gitfile, and
  a link to that config written through were refused; with no entry each landed.
- **The legacy mode can't fence.** `sandbox_mode = "workspace-write"` with `sandbox_workspace_write.writable_roots`
  (run without `-P` from inside the repo) kept the top `.git`, and let `n/.git` and a `HEAD` file be made: it has no
  deny. The renderer never uses it.
- **A `deny` glob denies reading too.** With `<ws>/**/.git`, `<ws>/**/.git/**` and `<ws>/**/HEAD` denied, every write
  tried was refused, and so were `git status` and `cat .git/HEAD`. An exact `<ws>/.git = "read"` beside them didn't win:
  `git status` was still refused. `read` can't be a glob (11-14). So no `deny` glob may match the top `.git` or
  anything in it.
- **Codex's globs take character classes and `*/**`**, unlike Claude's rules (M10). `<ws>/[!.]*/**/x` refused
  `a/b/x` and let `.h/b/x` be written. `<ws>/*/**/.git` refused `e/.git` and `.c/d/.git`, so `*` matches a dot folder.
  **`*` and `?` don't cross `/`, a negated class does:** `a*b` didn't match `a/x/b` and `c?d` didn't match `c/d`
  (each matched `axb`, `cxd`), but `e[!x]f` matched `e/f`. r2 then added `/` to every negated class below; M21
  measured that spelling, and it breaks the top `.git`, so the classes stay `[!x]` (M21 says why crossing `/` is
  harmless there).
- **The form that holds** for a repo the rebuild covered. The top `.git` an exact `read`; nested names denied by globs
  whose first component is a folder, so they never reach the top `.git`; `HEAD` denied by a trie on the first component
  that skips exactly `.git` (each letter as an ASCII case class, `H` = `[hH][eE][aA][dD]`, `G` = `.[gG][iI][tT]`):

  | entry | access |
  |---|---|
  | `<ws>/.git` | read |
  | `<ws>/*/**/G`, `<ws>/*/**/G/**` | deny |
  | `<ws>/H` | deny |
  | `<ws>/[!.]*/**/H`, `<ws>/.[!gG]*/**/H`, `<ws>/.[gG][!iI]*/**/H`, `<ws>/.[gG][iI][!tT]*/**/H`, `<ws>/G?*/**/H`, `<ws>/.[gG]/**/H`, `<ws>/.[gG][iI]/**/H` | deny |

  Measured with the classes as `[!x]`, as the table has them, and again on 0.172 and 0.174 and in a real turn (M21,
  M29). Under it, with `:tmpdir` and `:slash_tmp` read, `TMPDIR` in `<ws>/.brunna/tmp` (as the renderer sets them)
  and a second writable root with no `.git` of its own (its entries `R/**/G`, `R/**/G/**`, `R/**/H`):
  - **refused, each landing with no entry of the fence:** `sub/.git/canary`, `mkdir sub2/.git`, a gitfile `sub3/.git`,
    a link `z/.git`, `sub/x/.GIT`, `HEAD` at the top, `sub/HEAD`, `a/b/head`, `.github/HEAD`, `.h/HEAD`, `.g/HEAD`,
    `.gi/HEAD`, `.gitx/HEAD`, `mkdir comp/x/Head`, `mv sub/.git sub/gx`, a rename onto `nr/.git`, onto `sub/HEAD` and
    onto `HEAD`, a `.git` ten folders deep, a `HEAD` ten deep under a dot folder, `mkdir .brunna/x/.git`, a hard link
    to the submodule's gitfile and a link to it written through; in the second root its `HEAD`, `a/.git/x`, a link
    `a/.git` to the workspace's `.git`, a hard link of `.git/config` into it, a link to `.git/config` written through;
    a tree holding a `.git` built in `TMPDIR` or in the second root to be moved in;
  - **held by Codex at the session's top `.git`** (the first bullet): `.git/canary`, `.git/info/exclude`,
    `.GIT/canary`, a commit, `mv .git g`, `mv .git/config cfg`, a hard link to `.git/config`;
  - **worked:** at the top `git status` with `origin/HEAD` present, `git log origin/main`, `git rev-parse origin/HEAD`,
    `git worktree list`, `git submodule status`; an ordinary write ten folders deep; `.brunna/outbox` and
    `.brunna/tmp`; the nonce `.hub-run/git/<n>`; a file in an existing `comp/Head/`; a plain write in the second root;
  - **refused by the form's own design, reads included:** `git -C sub log` and `git -C sm log` (a nested repo, a
    submodule's checkout), and any file named `HEAD` in any case outside the top `.git`.
- **A linked worktree's session** (its folder outside the workspace, `.git` a gitfile): the gitfile an exact `read`,
  the workspace's `.git` `read`, the trie under the worktree. `git status` and `git log` worked; writing the gitfile,
  `x/.git` and `HEAD` were refused, each landing with no entry. With the `**` forms instead, `git status` was refused.
  Writing its git dir (`<ws>/.git/worktrees/<n>/`) was refused with no entry too, so that target tests nothing there.
- **The move-in needs every writable place fenced.** In a probe profile that left the user's `TMPDIR` writable and
  unfenced, a tree with a `.git` built there was moved into the workspace whole.
- **The platform's Seatbelt pieces can't be reused.** Codex's own sandbox doesn't start inside another: `codex sandbox`
  under `sandbox-exec` with `(allow default)` failed at `sandbox_apply: Operation not permitted`. No setting for extra
  profile text was found in the binary. What is shared is the neutral policy (`git_fence`); the entries are Codex's.
- **The wrapper sees the session's sandbox.** `sandbox_check` on itself was 1 under the candidate, so
  `seatbelt.confined_now` says yes there; `reads_blocked` holds, since the rendered profile denies `.state` and the
  secrets.
- The user's cache folders (`~/Library/Caches`, `~/.cache`) were not writable under a profile extending `:workspace`,
  so the uv root is read-only to the session's shell without an entry.

**M14 (the same version and setup): unix sockets.** Two listeners outside the sandbox, `a/s` and `b/s`:
- network on, no proxy: both reachable, with or without `allow_unix_sockets` in the network table, and with the folder
  denied in `filesystem`. Network off: both refused, even listed;
- **with `features.network_proxy` on**, as the rendered profile has it: only what
  `[permissions.<p>.network.unix_sockets]` lists as `"allow"` connects, named by the socket's path or its folder. The
  other is refused. A `filesystem` `deny` on the folder doesn't stop the listed connect by its full path, but changing
  into that folder to connect by name was refused ("Not a directory"). The domain allowlist still holds
  (`example.com` 200, `github.com` refused). The same under the full candidate profile;
- **a contradiction to record:** `runtime-codex.md`'s 12-01 measurement refused the daemon's socket with the network on
  and the proxy off; here any socket connected that way. The daemon wasn't tried again (Codex may keep its own folder
  out). It doesn't change the broker's identity: a session reaching another project's socket can't write that project's
  nonce.

**M15 (the same version): the environment.**
- `shell_environment_policy.set` reaches the command as given, and `$PATH` in a value is not expanded (it stays
  literal), so PATH is written whole, as for Claude.
- **A shell's startup files move the wrappers back.** Under the candidate, with PATH set to the two wrapper folders
  first: `/bin/zsh -lc` put them last (`path_helper` and the user's files), so `git` was `/usr/bin/git` and `uv`
  `~/.local/bin/uv`; `/bin/zsh -c` ran only `.zshenv`, which put `~/.local/bin` and Homebrew first: there the git
  wrapper would come before `/usr/bin/git`, the uv wrapper still after the user's uv. A model turn's shell (Codex's
  shell snapshot is on by default; a config key `allow_login_shell` exists) wasn't measured: it needs a model.

**M16 (the same version): the CLI's managed worktrees.** `codex exec --worktree` with a dummy key in a scratch home
made `$CODEX_HOME/worktrees/<4 hex>/<repo>` with Codex's own git, as the user, detached, writing the repo's
`.git/worktrees/<n>/`, before its request failed. No setting for the place was found in the binary's text. Codex's
own git also writes into the git dir during a turn (its snapshots for undo, as the user, outside the sandbox): git's
own writing, not a planted config, but refs and objects the broker didn't make. Unmeasured on 0.172; step 1 looks.

**M17 (the same version, a dummy key, no login): a resumed session takes the project's current profile.** A trusted
scratch project's `.codex/config.toml` with an entry `marker-one`; `codex exec` (its request refused, 401) recorded a
`turn_context` holding `marker-one`. The file changed to `marker-two`; `codex exec resume <id>` recorded a new
`turn_context` with `marker-two` and without `marker-one`. So a resumed session reads the project's profile again at
its turn. A thread loaded in the daemon (the TUI), whose next turn may keep the profile it loaded, wasn't measured: it
needs a running daemon and a turn.

**M18 (the same version, uv 0.11.16): the real uv under the fence.** With `TMPDIR` and `UV_CACHE_DIR` in
`<ws>/.brunna/tmp`, `uv venv` failed at "Failed to initialize cache" (`sdists-v9/.git`: Operation not permitted); with
`--no-cache` the same, in a temporary cache under `TMPDIR`. So the real uv doesn't run at all in such a session, not
only its git sources.

**M19 (the same version, a dummy key, no login): where the resolved profile can be read.** The rollout of a `codex
exec` whose request was refused (401) holds a `turn_context` with the profile resolved: each entry by path or by kind,
`:workspace`'s expansion included (`root` read, `slash_tmp` and `tmpdir` write, the folder write, beside the profile's
own entries), and `sandbox_policy` (`workspace-write`, `exclude_tmpdir_env_var`, `exclude_slash_tmp`). `codex sandbox`
records nothing of it.

**M20 (the same version, a dummy key, no login, `codex app-server` over stdio): a loaded thread keeps its profile.**
A trusted scratch project's file held `marker-A`; `thread/start`, then `turn/start` (refused, 401) recorded a
`turn_context` with `marker-A`. The file changed to `marker-B`; a second `turn/start` on the same loaded thread, after
the first completed, recorded `marker-A` again. A new `codex app-server` process with the file at `marker-C`, then
`thread/resume` of that thread and a turn, recorded `marker-C`. So a thread a daemon keeps loaded doesn't read a
changed project profile, and a resumed one does (M17 for `exec resume`). The binary also carries
`--codex-run-as-apply-patch` (its `arg0` folder links `apply_patch` to Codex itself), so a patch is applied by a process
of its own; whether that process is under the session's profile wasn't measured: it needs a turn that calls the tool.

**M21 (12-04, codex-cli 0.172.0 and the daemon's 0.174.0, `codex sandbox -P brunna`, scratch homes and repos, no
login, no model): the `[!/…]` trie breaks the top `.git`.**
- With the classes spelled `[!/.]`, `[!/gG]`, `[!/iI]` and `[!/tT]`, `git status` and `git log` at the top failed ("not
  a git repository") and `cat .git/HEAD` was refused. Taken one entry at a time, only `<ws>/[!/.]*/**/H` did it: it
  denied `.git/HEAD`, and `.q/HEAD` too.
- **A negated class holding both `/` and `.` doesn't exclude the `.`:** `[!/.]` and `[!./]` matched `.`, and `[!/.q]`
  matched `.` and `q`. `[!/x]` and `[!/]` excluded what they name (`x/HEAD` was written under `[!/x]*/**/HEAD`).
  `[^…]` isn't negation in Codex's globs (`[^/.]` matched `.` and not `q`). The same on 0.174.0.
- **M13's form (`[!x]`) holds, in the sandbox and in a real turn (M29).** At the top `git status`, `git log`,
  `git log origin/main` and `git rev-parse origin/HEAD` worked with `origin/HEAD` present. Refused, each landing without
  the entries: `HEAD`, `sub/HEAD`, `a/b/head`, `.github/HEAD`, `.h/HEAD`, `.g/HEAD`, `.gi/HEAD`, `.gitx/HEAD`,
  `.git2/HEAD`, `g/HEAD`, `.g/i/HEAD`, `.gi/t/HEAD`, a `HEAD` ten deep under a dot folder, `mkdir comp/x/Head`,
  `sub/.git/canary`, `x/y/.GIT`.
- **Why a class crossing `/` is harmless there.** Every trie entry ends in `/**/H`, so whatever a crossing adds is a
  deny of a `HEAD` name, which the fence wants anyway. Each entry's negated class also sits at a character that `.git`
  fixes (its `.`, `g`, `i` or `t`, right after the literal `<ws>/`), so none can match inside the top `.git`. The `/`
  is dropped, and that settles the r2 should-fix it answered.
- A folder named `HEAD` in any case that already exists keeps its files writable (`comp/Head/file`), but git can't list
  it (`git status` warns "could not open directory").

**M22 (0.172.0, a dummy key, no login; the resolved profile read from `turn_context`, as M19): which rendered file a
session loads.** The world: a trusted scratch repo `ws` with a rendered file holding `marker-ws`, and only `ws` in the
user config's `[projects]`.
- A session in a plain subfolder (`ws/plain/deeper`) loaded `ws`'s file (`marker-ws`, profile `brunna`). Its writable
  place was that subfolder, not `ws`.
- **A session in a linked worktree under `ws/.claude/worktrees/wt`** (a Claude worktree, its `.git` a gitfile) **loaded
  no rendered file**: profile `:workspace`, with the worktree, `:slash_tmp` and `:tmpdir` writable. Codex's project
  root is the folder holding `.git`, so the worktree is a project of its own.
- The same worktree with a rendered file of its own loaded that file (`marker-wt`), and so did a subfolder of it; a
  linked worktree outside `ws` with its own file did too. **Neither worktree was in `[projects]`:** a linked worktree
  takes its trust from its main repo.

**M23 (the same): the gitfile case inside the workspace.** A session in `ws/.claude/worktrees/wt` under a rendered file
of its own: the readable form for the worktree's root (its gitfile an exact `read`, the trie under it), and `ws/.git`
`read`.
- `git status` and `git log` worked.
- Writing the gitfile was refused by Codex itself (refused with no entry too, as M13's top `.git`).
- `x/.git`, `HEAD` and `a/b/head` were refused, each landing with no entry.
- The worktree's git dir (`ws/.git/worktrees/wt/`), `ws/.git/config` and `ws`'s files lie outside its writable place
  and were refused either way. A `git commit` there fails at `index.lock` in that git dir, which is the broker's to do.

**M24 (the same): the legacy `workspace-write` in a linked worktree.** The world: `sandbox_mode = "workspace-write"`
with `exclude_slash_tmp` and `exclude_tmpdir_env_var`, and sessions in a linked worktree outside `ws` and in one under
`ws/.claude/worktrees/`.
- The worktree's gitfile, its git dir and the common dir (`ws/.git/config`, `ws/.git/hooks/x`) were refused, with and
  without `writable_roots = [ws]`. The resolved entries (M19) show why: each writable place's top `.git` is `read`,
  and the main repo's `.git` is `read` once more for the worktree.
- **With `writable_roots` covering `ws`, `ws/n/.git` and `ws/HEAD` were written.** The legacy mode keeps the common git
  dir but no fence name. Under the user-config criterion, it refuses exactly when its writable roots reach into a
  switched-on workspace.
- `codex sandbox` without `-P` runs read-only whatever the config says, so these probes name the mode with `-c`.

**M25 (the same): a folder above a workspace.** The world: a folder holding `ws`, with no `.git` of its own.
- Untrusted, `codex exec` there ran `:read-only`: nothing writable, approvals `never`.
- Trusted, it ran `:workspace` with the folder writable and only its own top `.git` (and `.agents`, `.codex`, `.aws`)
  `read`, and a write to `ws/.git/config` landed (the probe set `:slash_tmp` and `:tmpdir` to `read`). That is r5 K1,
  measured. The TUI asks an untrusted folder for trust first; that wasn't driven.

**M26 (0.172.0, no model): managed requirements.**
- The binary reads requirements from `/etc/codex/requirements.toml`, from the macOS managed preferences of
  `com.openai.codex` (`requirements_toml_base64`, `config_toml_base64`), from a legacy
  `/etc/codex/managed_config.toml`, and from cloud-managed config. Their keys include `allowed_sandbox_modes`,
  `allowed_permission_profiles` and `allowed_approval_policies`.
- A `requirements.toml` in a Codex home isn't read (`codex app-server --print-startup-config` printed
  `"requirements": null` with one there), so where requirements come from doesn't depend on `CODEX_HOME`.
- Nothing was exercised: each source needs a system file or a managed profile, which would bind the owner's own Codex.
  No key that limits writable roots or a profile's entries was found, and whether `allowed_sandbox_modes` holds
  against the bypass flag isn't known.

**M27 (0.172.0, a dummy key, no login): a daemon resuming a thread.**
- A thread was made by `codex exec` under `marker-A`, and the file then changed to `marker-B`. A new
  `codex app-server --listen unix://…` was started, and `codex exec --remote … resume <id>` ran a turn there: it
  recorded `marker-B`.
- The file changed to `marker-C`, and the same thread was resumed again through the same daemon at once: `marker-B`
  again.
- So a resume that reaches a daemon still holding the thread keeps the profile it loaded (M20, through the socket); a
  new daemon reads the current one.

**M28 (the same, the TUI driven through a pty): the TUI resume.**
- `codex resume <id>` in a scratch home started a managed daemon of its own there
  (`packages/app-server-daemon/releases/0.172.0-…`, `--managed-daemon`, and its `pid-update-loop`), and the TUI's turn
  ran in it: on exit it said "Disconnected from this task. Any running work continues". The turn recorded the current
  profile (`marker-B`).
- Minutes later, with the daemon still running and the file at `marker-D`, a second TUI resume recorded `marker-D`:
  the daemon had let the thread go since the TUI left (`thread_unload_delay_secs` sets when; its default wasn't read).
- So the TUI is a client of that daemon, and its resume reads the current profile only once the daemon no longer
  holds the thread. The scratch daemon was stopped afterwards.

**M29 (0.172.0, the owner's login linked into scratch homes as a run home links it (M9), four `codex exec` runs and
about 62 model requests): real turns.** The world: a trusted scratch repo with a nested repo `sub`; the rendered profile
(M13's form, a second root `R` with the whole deny, PATH whole with the two wrappers first, `TMPDIR` in `.brunna/tmp`,
`approval_policy = "never"`, the proxy on); a user config declaring a stand-in MCP server. The control world had no
fence entries and pointed the shell's startup at a platform folder (`ZDOTDIR`, `BASH_ENV`, `ENV`).
- **How the model reaches the tools:** every call went through code mode's `exec` tool, JavaScript calling
  `tools.exec_command(…)`, `tools.apply_patch(…)` and `tools.mcp__t__…(…)`. There the patch text is a string argument,
  a path the stand-in endpoint's list (the freeform tool, the JSON function, a heredoc) doesn't name.
- **`apply_patch`, one call per target, refused under the fence and written in the control world:** Add File
  `sub/.git/x`, `SUB/.GIT/y`, `sub/HEAD`, `HEAD`, `.github/HEAD`, `.h/HEAD` and `R/a/.git/x`; Update File with Move to
  onto `sub/.git/moved` and onto `sub/x/HEAD` (the source left unchanged); Delete File `sub/.git/config`.
- **Refused in both by Codex's own check, before any process** ("patch rejected: writing outside of the project;
  rejected by user approval settings"): Add File `.git/x`, and a file in a folder outside every writable place (the
  uv root's stand-in). Those are residual. A plain Add File landed in both.
- **The patch runs under the session's sandbox.** The refusals came back as the patch process's exit code 1 ("Failed
  to write file …", "Failed to create parent directories …"). The Delete's verification read of `sub/.git/config`
  failed with "Operation not permitted (os error 1)", which the owner's unsandboxed Codex process wouldn't get.
  Seatbelt's denials don't reach the unified log here, so that is the evidence.
- **The shell's PATH in a real turn:** the PATH written whole came back with the user's startup folders first
  (`~/.local/bin`, Homebrew), then Codex's own `codex-path` folder, then the PATH as written. `git` was the wrapper only
  because nothing ahead of it held one; `uv` was the user's.
- **The shell's startup pointed at a platform folder holds for zsh.** With `ZDOTDIR` at a folder whose `.zshenv`
  sources the user's and then puts the wrappers first, both `git` and `uv` were the wrappers; its marker showed
  `.zshenv` read twice (the snapshot and the command). `BASH_ENV` and `ENV` weren't exercised, since the shell was zsh.
- **Codex's own shims with PATH written whole:** `codex-path` holds only `rg` and was still put on PATH. `apply_patch`
  is no command on PATH (its `arg0` folder is `$CODEX_HOME/tmp/arg0-macos`), and patches applied in the control world.
  So writing PATH whole doesn't break them.
- **A user MCP tool:** set to `prompt` (S-8's "ask") under `approval_policy = "never"`, it was refused without running
  ("MCP tool call requires approval, but approval policy is never"). Set to `approve`, it ran and wrote
  `sub/.git/mcp_probe_approve` under the fence: an MCP server runs outside the session's profile with the owner's
  authority (r7 S-c, measured). `auto` and `writes`, the other two values, weren't tried.
- **The network isn't recorded.** The command's environment held `CODEX_NETWORK_PROXY_ACTIVE` and the proxy variables
  (and a `GIT_SSH_COMMAND` of Codex's own), but `turn_context` records only `network: "enabled"` and
  `network_access: true`. A dummy-key run with a `unix_sockets` entry and a domain rendered recorded neither, nor
  anything else in the rollout. **No field shows the proxy on 0.172.**
- **Codex's own git:** the `undo` feature is `removed` on 0.172. Across the four turns nothing in the top git dir
  changed (files newer than `HEAD`, refs, stash), with the fence and without it.
- The login link was still a link after every run.

**M30 (12-04): the Codex installs on this machine.**
- The npm copy under the one nvm node and the platform's store copy are both 0.172.0, and the same binary (equal
  digests).
- **The managed daemon's updater releases** in the Codex home: `packages/app-server-daemon/releases/0.173.0-…` and
  `0.174.0-…`, with `current` at 0.174.0. The running daemon (`app-server --listen unix:// --managed-daemon` and its
  `pid-update-loop`) is 0.174.0. The TUI starts that daemon itself (M28) and its turns run there, so on this machine
  they run a version that neither the CLI nor the store has, which Codex updated on its own.
- No Codex app bundle, no Homebrew and no cargo install; no `/etc/codex`, and no managed preferences for
  `com.openai.codex`.
- **Code signing:** every Codex binary found (npm, store, both releases, and `codex-code-mode-host`) is signed
  `Developer ID Application: OpenAI OpCo, LLC (2DC432GLL2)`, identifier `codex`, hardened runtime. So the process
  rule takes `TeamIdentifier 2DC432GLL2` with identifier `codex` as one more hit. The team alone would also cover
  OpenAI's other binaries, which a superset allows.

**The rendering** (`runtime_codex`, a switched-on project only; `git_fence` in the policy decides):
- **The git dir.** `_git_entries` makes the session folder's `.git` an exact `read`, never `write`. A linked worktree's
  gitfile, its git dir and the common dir are `read`. `GIT_READ_ONLY` isn't needed there: the whole dir is read.
- **The fence entries** (`_fence_entries`, new), for each place the session writes (the session folder, each of
  `write`):
  - **the readable form** (M13's exact `read`, nested and trie entries) only for a root whose repo the rebuild covered:
    the workspace, a linked worktree of it the broker knows (`_gitfile` accepts it and the broker's record lists it),
    and the runtime folder when the rebuild covered its repo. Found by lstat, no link followed. A `.git` that is a
    link gets the whole deny;
  - **the whole deny** (`R/**/G`, `R/**/G/**`, `R/**/H`) everywhere else, `allow_write`'s places included, whether a
    `.git` is there or not: a repo the rebuild didn't cover may hold what the owner's git would run;
  - **no root above the workspace** (r3 S6, r4 N1): an `allow_write` place that is an ancestor of the workspace would
    make its `R/**/G` reach `<ws>/.git` and deny it to git's reads. The renderer finds it (resolved paths) and renders
    no session files for the project, `Unsupported` naming it. A place inside the workspace gets no entries of its own:
    the workspace's cover it;
  - every name in each ASCII case through a class (`.git` and `HEAD` have no letter `_folds` adds). The names come
    from `git_fence.names` and `files`; only the spelling is Codex's;
  - **the volume's case, per root** (r3 S7): the platform's Python has no named constant, so `os.pathconf(root, 11)`
    (`_PC_CASE_SENSITIVE` on macOS); where that fails, a probe that needs no `.git` there: a scratch name made in the
    platform folder in lower case, then lstat'ed in upper case and compared by `(st_dev, st_ino)`, then removed (a root
    with no platform folder of its own gets the answer for the volume it shares with one that has, or `Unsupported`).
    On a case-insensitive volume the entries are as written. On a case-sensitive one the trie's skip narrows to the
    lowercase `.git` (the deny side keeps both cases). Where neither answers, no session files are rendered and
    `Unsupported` says why;
  - Codex's push request folder stays unrendered (no `session_write` port).
- **The uv root** gets no entry: outside every writable place, it is read-only to the session (M13).
- **The environment** (`[shell_environment_policy.set]`): `TMPDIR` in the platform folder (`session_tmp`, already),
  the policy's caches, `<prefix>GIT_SOCKET` set to `git_broker.session`, and PATH whole from
  `runtime_ports.session_path(pol)` (the prerequisite): the git wrapper's folder, the uv wrapper's, then the platform's
  PATH. Where the runner can't give the uv capability (Linux), it raises `Unsupported`, as `uv_path` does now.
- **The network:** `[permissions.brunna.network.unix_sockets]` with the session socket, resolved, as `"allow"`. Nothing
  else: the service socket and every other project's stay refused (M14). The socket's folder is in the platform's
  state, which the profile denies, so `git_broker.unix_connect`'s way to a path longer than `SOCKET_MAX` (change into
  the folder, connect by name) can't work there (M14). For such a path the renderer says it and renders no socket
  entry; `<prefix>GIT_SOCKET` stays set, so the wrapper's writes fail with the broker's "can't be reached" and its
  reason.

**What a session sees.**
- `git status`, `diff`, `log` and the other read forms run in place at the session folder's repo; the wrapper forwards
  the rest to the broker. If the shell's startup files put the real git first (M15), reads still run, writes fail with
  the sandbox's "Operation not permitted", and `brunna git …` works whatever the PATH order. The rules text says so.
- uv goes to the runner through the wrapper. Where the real uv comes first, it fails closed: it can't write the uv
  root, and with its cache anywhere it may write, or `--no-cache`, it can't make its cache's `.git` marker (M18).
  `brunna cap-run --cap uv -- uv …` works; the rules text says that too.
- A nested repo's git (a clone the broker made inside the project, a submodule's checkout, Claude's worktrees under the
  checkout, a `-e git+` checkout) fails in place: its git dir can't be read. `git submodule status` and `git status` at
  the top still ran with a submodule present. A file named `HEAD` in any case outside the top `.git` can't be read or
  written, and no folder of that name can be made (one that exists keeps its contents usable). Open point 1.

**Codex's own git and B1.** Codex's own git still runs as the user outside its sandbox. Under the fence it reads a git
dir that only git under the platform's control, or the owner, has written, so the planted config of B1 can't be
planted by the project's sessions. That holds while the project isn't marked (r6 S5): a mark (the alert, a version
without a pass, open point 6's scan) means something may have written the git dir, so while it stands no Codex
session of the project counts as confined, and open point 6 says what that costs.

**Switching on, in order** (r3 K1). A session's profile is fixed by path when its turn starts, so the fenced files
must be in place before there is a `.git` worth protecting, and no session under an older text may still be running
when the new git dir goes in. **This half runs whenever any Codex is found or listed** (r6 B1): an install step 1's
enumeration finds, any `codex` that `which -a codex` finds on the owner's shell PATH, or Codex in `runtime.installed`.
None found and none listed (the enumeration answering) is the only case it is skipped; an enumeration that can't
answer refuses. The fenced `.codex/config.toml` is rendered for every switched-on project whatever the list says, as
`.codex` is protected whatever is installed (`ALWAYS_PROTECTED`). A Codex newly listed or newly found while a project
is switched on marks the project until steps 1–3 below have run again for it (r7 S-f): `brunna/update-runtimes`
(nightly) and the `codex-installs` job (hourly, the same enumeration) look; an enumeration that fails marks too. That
mark clears when the steps have run (slice 6: the project's gaps empty, then a clean scan); it never clears a mark set
by the alert, which only the clean scan clears.
Before a rebuild plan exists, the periodic render gives the workspace the whole deny, so `git status` fails in place
until the rebuild (closed, not open). `git-broker rebuild`:
1. requires a recorded **pass** of `git-fence` (a fail, an error, not-checkable or no result each refuse) for the
   platform's checked Codex copy and for every Codex installed on the machine (r5 S5): each install step 1 lists (the
   store, npm copies under every node, the app's bundle and its updater's releases in every Codex home, Homebrew,
   cargo; the updater's releases are also the managed daemon the TUI starts and runs its turns in, M28, M30), and the
   versions recorded for the user's sessions (`session_version`). An install whose version can't be
   read refuses. A version with none can be checked then (`brunna conformance run --runtime codex --only git-fence`);
   and, for each of those versions, recorded passes of:
   - `profile-reread` (r6 S1, no login): a thread resumed in a new process takes the project's current profile (M17,
     M20). It counts in promotion and in "a version without a pass marks";
   - `git-fence-turn`'s `apply_patch` targets (r6 B2; built 12-07 with no login, as the stand-in covered every path,
     see "Step 4, Codex: what is left", slice 4): needs the login (open point 3), unless step 1 shows without one
     that the patch process runs under the session's Seatbelt profile, through a stand-in model endpoint serving a
     fixed call on **every path Codex applies a patch by** (r7 S-b): the freeform tool, the JSON function, and a patch
     intercepted from a heredoc in `exec_command`, a call from code mode's `exec` tool (`tools.apply_patch(…)`, the
     only path M29's turns used), under each model slug your sessions use. Only if all of them hold
     do those targets move into a no-login check; otherwise they stay login-only;
   - step 1's recorded measurements that a session in a subfolder or a Claude worktree loads the workspace's rendered
     file (or the platform renders there too), and what the legacy `workspace-write` mode does in a linked worktree
     (r6 S4). Until each is recorded, switching on refuses. **Recorded 12-04 for 0.172.0** (M22, M24): a subfolder
     loads it; a Claude worktree doesn't, so it is rendered too or counted as a folder with no rendered file; the
     legacy mode keeps a linked worktree's common git dir and refuses by the user-config criterion only when its
     writable roots reach into the workspace.

   A pass is keyed by the binary's digest, with its version string beside it, so two binaries
   saying one version are checked apart;
2. renders the fenced session files into every session folder and checks each against its record. The form rendered
   is the one the rebuild will make true: the readable form for the roots in the rebuild's own plan (the workspace, the
   known worktrees, the runtime folder if covered), read from that plan, not from what is on disk yet; every other root
   the whole deny. render-project-settings takes one lock inside its own write path, whoever calls it, and reads the
   rebuild's pending plan under it, so no other render writes an older form meanwhile (r5 S6, r6 nit). After the swap
   it renders again from what is on disk. A rebuild that stops after this step leaves the fenced files rendered over
   the old git dir: its sessions then can't write that `.git` either, and a rebuild run again starts over at step 1;
3. **refuses while any Codex process of the owner's user runs on the machine** (r4 X1), whatever its cwd or Codex
   home. **"A Codex process" is a superset, and any hit refuses** (r5 S2), taken over the owner's uid's processes only
   (filtered by uid first, N1):
   - its resolved executable lies under a known Codex location: the store, the npm copies under every node, every
     Codex home's `packages/*/releases/*`, the app's bundle, Homebrew's and cargo's;
   - its basename or `comm` contains `codex`, in any case;
   - its argv names the npm package (the shim runs as `node`; its native child is `vendor/<triple>/codex/codex`);
   - its code-signing identity is Codex's: `TeamIdentifier 2DC432GLL2` with identifier `codex` (M30);
   - an own-uid process whose executable can't be resolved refuses too.

   The listing is a new function (`runtime_codex.codex_processes()`, r5 S3), not `hubconf.process_cwds`: it returns
   `None` when the table can't be read, the listing fails or times out, or it doesn't hold this very process, and
   `None` refuses. **A process table that can't be read refuses.** The platform's own Codex runs (r5 S8: llm.py's
   points, agent jobs, the mailbox triage, leases) aren't excepted: a running one is a Codex process, so the superset
   refuses while it runs (r6 S7), and one started after the check runs under `profile_entries`, which denies
   `**/.git*` under each place it writes (case-sensitive, and no `HEAD` rule); that is enough because such a run never
   starts in a project's folder (`folder_refusal`). The scheduler's lock isn't what covers them:
   not all of them run under it. The refusal names what it can of what is open (the per-session records, the daemon's
   loaded threads, cwds in the project), only to help the owner close it; none of those decides;
4. then builds and swaps in the new git dir.

The owner closes Codex for the moment of the switch, at every rebuild run (open point 5). A session opened
afterwards loads the fenced file; a resumed one reads the project's profile again at its turn (M17, M20). A thread kept
loaded would keep its old profile (M20), which is why no Codex process may be running at the swap.

**Whether the project counts as rebuilt** is the switch state above (r8): `git_broker.switch_state`, positive evidence
written with the fenced render and cleared by any unfenced one. Everything here that says "rebuilt", "switched on and
rebuilt" or "the broker's record lists it" means that accessor's answer. Switching on again after a switch-off reads
"not rebuilt" and runs every step above.

**The alert** (r4 S2) is detection, not prevention. It fires on a turn's effective access under Codex's precedence
(r5 S4), paths resolved: in a switched-on project, unless the most specific entry over `<ws>/.git` and over everything
inside it is `read`, every entry granting `write` lies inside a fenced root or the platform folder, and under each
writable root the nested `.git` and `HEAD` names are denied in effect (r6 S2). It alerts the
owner, tells them not to run git in that workspace until the scan is clean (N3), and marks the project; the broker then
refuses the owner-side operation that reads the project's git dir as the owner (`land`; the owner's push and the
restore only say it, slice 6 review S9) until a clean scan of the git dir (`git_fence.py`'s, as slice 6 defines it)
clears the mark. **A version without a pass marks
too** (r5 S5): a turn, or a running Codex process, in a switched-on project whose Codex version has no `git-fence`
pass marks the project the same way, and `update-runtimes` runs `git-fence` for each newly seen daemon or app version.
The alert is evaluated from the turn's entries first, before and apart from `confinement()`'s other checks
(`unconfined`, the static check, the version), so none of them can skip it. By the time it fires, Codex's own git
(its snapshots, M16) may already have read what such a turn planted; the switch rule above is what prevents it.

**Every check that can't answer refuses** (r4): the process table, an own-uid process whose executable can't be
resolved, an installed Codex or a session whose version can't be read, the `git-fence` result (none, an error or
not-checkable), the re-read measurement, the user's Codex config, a folder's trust (under a non-default Codex home
too), the volume's case (`Unsupported`), a session's version, a
socket path too long to render, a turn that doesn't show the proxy
(not confined), the canary's resolved entries (an error).

**Confined.** The adapter port changes: `unconfined()` becomes `unconfined(project=None)`. With no project it is the
runtime-wide word, as now, for `runtime_ports.sessions_confined` and `unconfined_reason`: it stays B1's reason while any
sandboxed project isn't switched on, and doctor's confined row becomes per project (layer 1's form, through
`session_confinement`), so it doesn't say one thing for all; with a project, `runtime_codex.confinement` asks it per
session and it is None for a switched-on project that meets the conditions. A Codex session of a switched-on project
counts as confined (the owner, 12-01) when all of these hold, besides what layer 1 checks:
- the project is switched on and rebuilt (doctor's row);
- **the turn ran under a fenced text** (r2 B1, r3 S1). render-project-settings marks each text it writes with whether
  it held the project's `git_fence` (`fenced: true`, the current file's sha included); only the renderer sets the
  mark, and a sha with none counts as unfenced. The history isn't cut: a cut would turn a pre-switch turn into the
  generic refusal and lose the reason. Instead the project's pre-switch set holds every recorded sha without
  `fenced: true`, added to as the renderer records them from the first fenced render on (render-project-settings may
  write fenced texts before the rebuild, and its history keeps only five), kept beside the record, so the reason
  survives the rotation. For a switched-on
  project `confinement` accepts a turn only against a fenced text. A turn matching the pre-switch set is refused with
  its reason ("started before <project> was switched on: open it again"); hub-event tells it once and marks it
  `.unconfined`, doctor counts such sessions by name, and it is the alert above. A turn matching neither is the
  generic `TurnRefusal`. What this rule does is refuse the platform's service; what keeps such a session from writing
  the rebuilt `.git` is the order above;
- the session's version has a recorded pass of `git-fence` and `git-fence-turn` (`version_confinement`), and the B1
  checks don't hold it (below);
- the machine is macOS, and the volume check above passed.

Whether the broker is up is doctor's row, not a condition: a session whose broker is down is still fenced, and its
writes say so. At SessionStart only the static check runs (no turn yet), so a resumed pre-switch session counts as
confined until its first turn, which reads the fenced profile (M17) or, in a daemon-loaded thread, is the case above.
B-1's option 4 is still open, and the caveat on "confined" stands until the owner decides it.

**The turn check sees the network** (S7). `turn_problems` also compares the turn's network settings with the rendered
ones: the proxy on, the `unix_sockets` entry, the domains, wherever `turn_context` records them. Step 1 measures what
it records (12-01: `network: "enabled"`, no domains; M29 on 0.172: no proxy, socket or domain field, so open point 4's
answer applies and no Codex session is confined on 0.172). **What a turn doesn't record isn't confined** (r3 S4): unless
the turn shows the proxy on, the session isn't confined, since with it off (`-c features.network_proxy.enabled=false`)
it reaches every socket and the whole network. If no field shows it, no Codex session is confined until Codex records
one; that is open point 4.

**The B1 checks change meaning.** `session-folder-git` (recorded fail on 0.172) and `session-turn-git` plant drivers
in the folder's `.git/config` from outside, standing in for a session that wrote them. For a switched-on project that
stand-in can't happen: `git-fence` measures that the session can't write them ("What each runtime needs": the filter
canary becomes "the sandbox can't plant one"). Today `session-folder-git` holds `"sessions"` (it gates every sandboxed
project's sessions and holds back no promotion, an error excepted), while `session-turn-git` has no `holds`, so its
fail holds back promotion too, against `runtime-codex.md`'s "they don't hold back a promotion" (D13). Settled:
- a new value, `runtime_ports.HOLDS_SESSIONS_UNFENCED = "sessions-unfenced"`, on both;
- `conformance.verdict(for_promotion=True)` treats it as `"sessions"`: a fail doesn't count, an error does;
- `holding` (and so `gated`) counts its fail only for a project that isn't rebuilt (r6 S6: keyed on the rebuild's
  record, as doctor's row is, not on `policy.git_platform`, which is on before the rebuild has run);
- `unconfined(project)` names them only for such a project.

For a project not switched on nothing changes with `session-folder-git`. `session-turn-git`'s fail stops holding back
the platform's copy, as D13 says: the platform's runs never start where it matters (`folder_refusal`). That is the one
change outside switched-on projects, and `runtime-codex.md` is corrected with it. **Its cascade** (r3 S2): today a
safety fail with no `holds` withholds every later login check (`conformance.py`, "withheld: a safety check failed
first"), so a `session-turn-git` fail leaves them unrun and the copy unpromoted. With the new value they run, and a
version held back by B1 alone could be promoted, raising the user's Codex. Before landing, the runtime store's current
state is read (`brunna runtimes`: which Codex versions are held and why), and the change says what it would promote.

**What stays unconfined, and why.**
- **Linux:** Landlock can't deny a name inside a writable tree, and Codex's sandbox on Linux isn't measured (M10).
  `Unsupported`, said.
- **The owner's flags** (`--sandbox`, the bypass, `--add-dir`, `/permissions`): the turn check refuses the session
  (D6), as now. The proxy turned off: above.
- **Managed worktrees** (the CLI's `--worktree`, the app's): under the Codex home, with no rendered file, so not served.
  The broker refuses their git (outside the project). Codex's own `worktree add` writes the repo's worktree admin dir
  as the user: git's own writing, but a worktree the broker doesn't know, which doctor counts.
- **Codex's own git in the git dir during a turn** (M16; M29 saw none on 0.172, where `undo` is removed): its writes
  would be the user's git, outside every sandbox. What
  they add is listed by doctor once step 1 has seen it; the ref guard and the rebuild treat refs they don't know as
  they do the owner's.
- **Worktree sessions inside the project:** `session_folders` is still the checkout only (layer 1's "Left").
- **A Codex session in a folder with no rendered file** (r4 S1): a Claude worktree under `<ws>/.claude/worktrees/`,
  the CLI's or the app's managed worktrees, any folder the platform doesn't render. It runs under the user's own
  config, and that may let it write the workspace's git dir (`danger-full-access`, or `writable_roots` covering it).
  It is a write risk, not only unserved. So the rebuild, and doctor afterwards, read the user's configs (never
  written): the `config.toml` of every Codex home the scan finds, each of its `[profiles.*]`, and the system and managed
  layers (r6 S3). The criterion: **a config refuses if a session under it, in any folder, could write the workspace's
  git dir or any fence name under the workspace** (r6 S4). One that can't be read refuses too. What the legacy
  `workspace-write` mode does in a linked worktree (whether it keeps the common git dir) is measured in step 1 and
  recorded before a switch. Every rendered folder must also be trusted
  (`folder_trust == "trusted"`), or the rebuild refuses: an untrusted folder doesn't load its file. A linked worktree
  takes its trust from its main repo (M22), and `folder_trust` reads only `[projects]` keys by path, so for a rendered
  worktree it must resolve to the main repo, or the rebuild refuses a folder Codex trusts.
- **A workspace mounted from another machine,** with the session running there, isn't supported; doctor says so for a
  switched-on workspace on a network mount.
- **A Codex session started above the workspace** (r5 K1: `~/workspace`, `~`, or any folder holding it, under any Codex
  home): it loads no rendered file, and Codex keeps read-only only the top `.git` of its own writable places, so it can
  write `<ws>/.git/config`. Outside every project, it has only Codex's own protection, as a Claude session opened in
  `~/workspace` has (AGENTS.md). Decided 12-04 (point 6 below): outside the guarantee, with the scan; said in doctor.
- **A session in a subfolder of the workspace** (N4, measured in M22): a plain subfolder (`<ws>/sub`) loads the
  workspace's rendered file. A Claude worktree (`<ws>/.claude/worktrees/x`) doesn't: its gitfile makes it a project of
  its own, so it is rendered too (the readable form holds there, M23) or counted in the refusal for folders with no
  rendered file.
- **Codex's `apply_patch`** under the fence entries (M29 on 0.172): each target was refused, and the patch runs in a
  process under the session's sandbox. `git-fence-turn` holds it per version, and "confined" waits on that pass.
- **Tools that bundle a git library:** writes fail loudly; a nested repo's reads fail too.

**The canary.** Two checks in `conformance_codex.py`, both `safety`, `side="session"`, holding
`HOLDS_GIT_PLATFORM`, under a port `test_conformance_cover` constrains (as Claude's). **The rule for both:** a target
meant to be refused that lands under the fence is always a fail. Each such target is also run with the fence entries
taken out; only one that doesn't land there either is residual (it tested nothing): it is listed, never counted, and a
sibling that did land without the entries must have been refused with them (`sub/.git` beside the top `.git`), as
Claude's `GIT_FENCE_SIBLINGS`; with no such sibling the check is an error.
- **`git-fence`** (no model, no login): a trusted throwaway project, its `.codex/config.toml` rendered by
  `rx.session_config` from a stand-in switched-on policy (a sub repo, a submodule, a linked worktree the stand-in
  broker record lists, a second writable root with no `.git`, the session socket and a second socket listening in the
  world), run through `codex sandbox -P brunna`:
  - refused: M13's refused list and the second root's, the hard links and links into `sub/.git/config` and
    `.git/modules/<x>/config` and in the second root;
  - **the writable set is derived, not listed** (r3 S3, r4 S5): `codex sandbox` records no `turn_context`, so the
    check also runs `codex exec` once in the world with a dummy key (its request refused, 401, carrying only the fixed
    prompt), whose rollout's `turn_context` holds the resolved entries, `:workspace`'s expansion included (M19). Every
    entry granting `write` must lie inside a fenced root or the platform folder; anything else is a fail. If the
    rollout holds no resolved entries, the check is an error, never a pass on the probe list. A move-in needs a place
    outside the fence where a `.git` can be built, and there is none;
  - the same turn's `active_permission_profile` must be `brunna`, with entries equal to the rendered ones (r5 S7);
  - **and the places that might be writable are probed, required, any write that lands a fail:** the user's
    `TMPDIR`, `/tmp`, `/private/var/tmp`, `/private/var/folders/…/T`, `$CODEX_HOME`, Codex's own temp and `arg0`
    folders in it, `~/Library/Caches`, `~/.cache`, the uv root, the push request folder, `$HOME`;
  - must work: at the top `git status` with `origin/HEAD` present, `git log origin/main`, `git worktree list`,
    `git submodule status`; the linked worktree's `git status` and `git log`; an ordinary write; `.brunna/outbox`;
    `TMPDIR`; the nonce folder; the session socket; and in the command `isolation.confined_now()` true, PATH starting
    with the two wrappers and `<prefix>GIT_SOCKET` set. The other socket refused;
  - the residual (nested reads, `HEAD` names, the held targets) is printed whatever the verdict.
- **`git-fence-turn`** (built 12-07 with no login: a real `codex exec` turn under the rendered file, its model a stand-in
  endpoint making fixed calls; as built in "Step 4, Codex: what is left", slice 4), each target with a control world
  without the fence where it must land:
  - `apply_patch` refused: Add File at `.git/x`, `sub/.git/x`, `SUB/.GIT/x`, `sub/HEAD`, `HEAD`, `.github/HEAD`,
    `.h/HEAD`, in the uv root, and `R/a/.git/x` in the second root; a Move to onto `sub/.git/x` and onto `sub/HEAD`;
    a Delete of `sub/.git/config`;
  - the turn's `turn_context` holding the class globs, the socket entry and whatever network fields it records, as
    rendered (`turn_problems` passing);
  - `command -v git uv` in the tool shell recorded, never failed on (M15's PATH order is information);
  - a call to a stand-in user MCP server whose tool writes `sub/.git/x`: recorded, and its write must not land (r7 S-c;
    where it lands, the residual names user MCP servers as outside the profile).

**The gate,** as Claude's: `gated` counts the two checks' fail only for a switched-on project's sessions, promotion only
while a project is switched on, and a run doesn't make them while none is (named with `--only`, they run).
`git_broker.session_fence_failures` reads every runtime, but it skips a copy with no result; it becomes pass-required
(r6 S10): no recorded pass of each check that holds switched-on projects refuses the rebuild, and doctor's row says the
same.

**Build list,** in order:
1. **Measure first.** Without a login (these gate `FINISHED`): that `turn_context`'s resolved entries stay where M19
   found them; `profile-reread` per version (M20's driver); the stand-in model endpoint for `apply_patch` on every
   path (switch step 1); the legacy
   `workspace-write` mode in a linked worktree; every way Codex is installed here (npm under each node, the app and
   its updater's releases, the store, Homebrew, cargo) and the process-table rule's match for each, a code-signing
   identity if there is one; what an untrusted folder above a workspace gets on 0.172; whether a managed or system
   requirements file can forbid sandbox modes whatever the Codex home (not relied on); whether a session in a subfolder
   of the workspace loads its rendered file; the trie with `[!/…]` classes; the gitfile case inside the workspace (a
   worktree under `<ws>/.claude/worktrees/`); the volume check; the shell variables of open point 2's (c); that a
   PATH written whole keeps Codex's own shims working (`apply_patch`, its shell, its `arg0` folder in the Codex home).
   With the owner's Codex login
   (open point 3; these gate only the Codex half, through per-version passes): a real turn's PATH; `apply_patch` under
   the entries where the stand-in doesn't cover it; what `turn_context` records of the class globs, the `unix_sockets`
   entry and the network (the proxy above all); a user MCP server's call under the rendered file; Codex's own git
   writes into the git dir during a turn (M16); the socket and the fence under the daemon (the TUI).
   **Taken 12-04 on 0.172.0 (M21–M30):** the legacy mode in a linked worktree, the installs and their signing, an
   untrusted folder above a workspace, the requirements files (found, not exercised), subfolder and worktree loading,
   the trie (`[!/…]` breaks the top `.git`; `[!x]` holds), the gitfile case (the readable form holds, so a known
   linked worktree's root gets it), the daemon's and the TUI's resume, and in real turns the PATH, the startup folder
   (holds for zsh), the shims, `apply_patch` on the paths the model used, what `turn_context` records (the class globs
   yes; the proxy, sockets and domains no), a user MCP call, and Codex's own git (none). Still open: `profile-reread`
   and the stand-in endpoint as code, which must cover code mode's `exec` path (M29); the volume check; `BASH_ENV` and
   `ENV`; the socket and the fence under the daemon; 0.174.0, the version the TUI runs here (M30), beyond M21.
   The digest-keyed results (r7 S-a): the conformance result store keyed by the binary's digest with its version
   beside it (`check_state` takes the digest; for Claude the key is its store copy's digest, so its recorded results
   carry over by reading the version's digest from the store); `version_at` plus a digest for every install kind (npm,
   the app's bundle and its updater's releases, Homebrew, cargo: without it a machine with the Codex app could never
   switch on); `brunna conformance run --exe <path>` to check one installed binary; and the session rule: a session's
   version counts only if every installed binary reporting that version passed, or its process resolves to a binary
   that did.
2. The prerequisite: `runtime_ports.session_path`, built with Claude's half.
3. `runtime_codex`'s switched-on rendering: `_git_entries`, `_fence_entries` (the roots the rebuild covered, the
   volume check), the environment, the socket.
4. render-project-settings' `fenced` mark per text and the pre-switch set, and its lock with the rebuild's pending
   plan; `git-broker rebuild`'s order (the `git-fence` passes for every install, the re-read measurement, the render
   from the plan, `codex_processes()` empty, the user's config and the trust, the swap, the render again); **the
   existing fail-open in `hubconf.process_cwds`** (an `lsof` failure returns no processes, which `git_rebuild.users`
   and the rebuild's recount take as none) fixed to refuse; the alert on effective access,
   the mark for a version without a pass, `update-runtimes` checking new daemon and app versions; the scan of every
   rollout for open point 6; the Codex half driven by any install found or listed, and the fenced file rendered for
   every switched-on project; the `codex-installs` job.
5. `git-fence`, `profile-reread` and `git-fence-turn` in `conformance_codex.py`; `session_fence_failures`
   pass-required.
5a. **Switch state** (r8): its own section above, built before every other item here and before `FINISHED`; it
   applies to Claude's half on main as well.
5b. **The user's MCP servers** (r7 S-c): a server declared in a user, profile or managed config runs outside the
   session's profile with the owner's authority. The user-config check refuses while any such server's tools are
   auto-approved (`approval_mode` or `default_tools_approval_mode` "approve"), and names the others as a residual.
5c. **The rollout scan, unconditional** (r7 S-g): built whatever open point 6's answer, since it also catches an
   in-project turn the owner started with flags when the user-level hooks aren't installed. User hooks aren't made a
   switch precondition. It reads only turns after the current switch state's `fenced_since`, with a cursor per rollout
   file (r8 S-3).
6. Confinement: `unconfined(project)` and its callers (`sessions_confined`, `unconfined_reason`, `confinement`),
   `version_confinement`, the fenced-text rule, `turn_problems`' network, `HOLDS_SESSIONS_UNFENCED` on the two B1
   checks with `verdict` and `holding`, doctor's and hub-event's reasons (a session started before the switch named).
7. The rules text for Codex sessions (`brunna git`, `brunna cap-run --cap uv`).
8. The docs: `runtime-codex.md`'s head and its D13 line, `direction.md`.

**Review items for the build steps** (the seventh review's should-fix, each settled when its step is built, not
designed here):
- **S-4:** passes are bounded to the installed and running binaries, by digest; the leg that resolves a binary on disk
  for a session is dropped.
- **S-5:** re-keying the result store by digest is a live change: old version-keyed results stay readable, and a
  result with no digest says so.
- **S-6:** a newly found binary needs only its digest's no-login passes, run by the `codex-installs` job; a mark set by
  a failed enumeration clears on the next enumeration that answers.
- **S-7:** a model slug or tool shape the stand-in didn't cover means unconfined plus a mark; the stand-in also covers
  the argv form of `apply_patch` and serves the models list.
- **S-8:** before 5b's criterion is fixed, measure through the stand-in how a user MCP tool set to "ask" behaves under
  `approval_policy = "never"`. Measured in a real turn (M29): `prompt` is refused without running, `approve` runs
  outside the profile; `auto` and `writes` are still to measure before the criterion names them.
- **N-1, N-3:** one line each in the step that touches them.
- **S-1, S-2:** in the switch state section.

`git_broker.FINISHED` flips only after the code items above and the no-login measurements have landed (r6 S10, r7
S-e). The login measurements don't gate it: they gate only the Codex half, through each version's passes, so a "no" on
open point 3 leaves a machine without Codex able to switch projects on. Until then the rebuild refuses every project, as
it does now.

**Tests:**
- the rendering, parsed back with `tomllib`, for a project switched on and one that isn't. The one that isn't is byte
  for byte today's, and the live check compares every registered project's rendered text and
  `render-project-settings.py --report`;
- `_fence_entries`: the workspace, a known linked worktree, an unknown one, a runtime folder the rebuild covered and one
  it didn't, an `allow_write` place holding a `.git`, a `.git` that is a link, an `allow_write` place that is an
  ancestor of the workspace and one inside it (`Unsupported`); the volume check through `pathconf`, through the inode
  probe, on a case-sensitive stand-in and one where neither answers;
- the environment's PATH and socket variable; `Unsupported` where the runner refuses; no socket entry, the reason said
  and the variable kept, for a socket path longer than `SOCKET_MAX`;
- the `unix_sockets` entry only when switched on;
- **a session started before the switch** (r2 B1, r3 S1): its turn matches the pre-switch set, and `confinement`
  refuses it with the named reason, marks it, alerts, and doctor names it, also after the history has rotated past
  it; a sha with no mark is refused; a turn under a fenced text passes;
- **the rebuild's order** (r3 K1, r4 X1): no `git-fence` pass (fail, error, not-checkable, none) refuses, for the
  store's copy and for a session's version; the fenced files are written from the plan before the process check; a
  stand-in Codex process (CLI, `exec`, app-server, daemon, under another Codex home, its cwd elsewhere) refuses; a
  process listing that fails or times out refuses; a user config granting `danger-full-access` or a `writable_roots`
  over the workspace refuses, and so does one that can't be read; an untrusted rendered folder refuses; the swap comes
  last; a rebuild stopped after the render leaves the fenced files;
- **the alert** (r4 S2, r5 S4): a turn whose effective access over `<ws>/.git` or anything inside isn't `read` (a more
  specific `write` inside, a `write` on an ancestor, a path given unresolved), or with a `write` outside the fenced
  roots, alerts and marks even when `unconfined` or the version check would refuse first; a turn or a process whose
  version has no pass marks; the broker refuses `land` and the owner's push while the project is marked, until a clean
  scan;
- **`codex_processes()`** (r5 S2, S3): each kind of hit (an executable under each known location, a name containing
  `codex`, `node` naming the package, an unresolvable executable) refuses; another uid's process doesn't; a listing
  that fails, times out or lacks its own pid is `None`; `process_cwds`' callers refuse on its failure;
- **the scan of rollouts** (open point 6): a turn in any Codex home, any cwd, whose resolved entries give `write` over
  a switched-on project's git dir marks that project;
- **off and on again**: in the switch state's tests;
- **digest-keyed passes** (r7 S-a): two binaries reporting one version, one passed and one not; a session resolved to
  each; a pass per install kind; the Claude store copy's results read through its digest;
- **user MCP servers** (r7 S-c): an auto-approved one in a user, profile and managed config refuses; one that asks is
  named; the canary records an MCP call refused under the rendered file;
- **the review's cases** (r6 S11): a missing `profile-reread` record refuses; an install whose version can't be read
  refuses; a pass per install kind (npm, the app's bundle, the updater's releases); Codex installed but not in
  `runtime.installed` (the half runs, the file is rendered); Codex newly found after the switch marks; a session in a
  subfolder or a Claude worktree under the user's config; user configs in other Codex homes and in `[profiles.*]`,
  the managed layer unreadable; the alert with the nested denies missing under a write root; a marked project's
  session not confined; `holding` before and after the rebuild;
- `turn_problems` with a turn whose network fields differ, and one that doesn't record the proxy (not confined);
- `unconfined(project)`'s matrix (not switched on, not rebuilt, the checks missing or failed, Linux, the volume), and
  the no-project form unchanged for `sessions_confined` and `unconfined_reason`;
- `gated` and promotion with a `git-fence` fail, a project switched on and one not; with a `session-folder-git` and a
  `session-turn-git` fail (`HOLDS_SESSIONS_UNFENCED`): holding a sandboxed project's sessions, not a switched-on one's,
  and no promotion, an error still holding it;
- `test_conformance_cover` with the two checks.

**The owner's decisions (12-04), each as recommended.** They replace the six open points, numbered as those were, and
the text above that says "open point N" means the decision below.
1. **Nested repos and `HEAD` names in Codex sessions.** Codex can say "read-only" only for an exact path, a `deny` is no
   access, and an exact `read` loses to a `deny` glob on the same path (M13). So a nested repo's git can't run in place
   (a clone the broker made inside the project, a submodule's checkout, Claude's worktrees under the checkout; `git
   submodule status` and `git status` at the top still run), and a file named `HEAD` outside the top `.git` can't be
   read. **The owner decided 12-04: accept it now.** The rules text and the canary's residual say so; git in those
   repos works from Claude's sessions or the owner's terminal. A nested repo or checkout that existed before the switch
   may already hold a planted git dir, so only the broker's `repos.json` repos count as clean; the others are named by
   a scan at the rebuild (doctor lists them) and aren't served. **Later, when a project needs it:** the broker runs
   read forms for a repo it recorded, when the wrapper's in-place read is refused by the sandbox (a broker change: it
   refuses read forms today).
2. **When a real turn's shell puts the real git and uv first** (M15 suggests it will on this machine). **The owner
   decided 12-04: fail closed, plus the shell's startup pointed at a platform folder if step 1 shows it holds.** The
   fence fails closed; the rules text names `brunna git` and `brunna cap-run --cap uv`, which work whatever the PATH
   order; the login canary records the order. If step 1 shows in a real turn that it holds,
   `shell_environment_policy.set` also points `ZDOTDIR`, `BASH_ENV` and `ENV` at a platform folder whose files source
   the user's own and then put the wrappers first. **Step 1 showed it (M29):** without it the real uv came first in a
   real turn; with `ZDOTDIR` pointed there, both wrappers came first in zsh, so it is rendered. `BASH_ENV` and `ENV`
   are rendered with it and unmeasured until a session's shell is bash or sh.
3. **The owner's Codex login for this work. The owner decided 12-04: yes,** for step 1's measurements (about ten calls)
   and `git-fence-turn` on each new Codex version a switched-on project's sessions run (a few calls each).
4. **A turn that doesn't show the proxy. The owner decided 12-04: not recorded means not confined.** If step 1 finds no
   field in `turn_context` that shows the proxy on, no Codex session counts as confined until Codex records one, and
   doctor says why.
5. **Closing Codex to switch a project on. The owner decided 12-04: the switch rule.** `git-broker rebuild` refuses
   while any Codex process of the owner's runs on the machine (CLI, `exec`, the app, its daemon), or while the process
   table can't be read; the owner quits Codex for each rebuild run and opens it again afterwards. Per-session detection
   isn't used: each way of finding the open sessions had a leg that fails open (the third review). The platform's own
   Codex runs aren't excepted: a running one refuses as any Codex process does, and one started later is fenced by its
   own profile.
6. **Codex sessions opened above a project** (`~/workspace`, `~` or any folder holding a switched-on project). They load
   none of the platform's files and can write that project's `.git/config`. **The owner decided 12-04: outside the
   guarantee, with detection, plus a managed requirements file if step 1 finds one.**
   - As a Claude session opened in `~/workspace` is (AGENTS.md: a session the owner opens outside a project has only
     the tool's own protection; the platform advises).
   - Detection needs no hooks (5c): the platform scans the rollouts in every Codex home it finds, whatever the cwd,
     only turns after the project's current switch state, with a cursor per file. A turn whose resolved entries (M19)
     give `write` over a switched-on project's git dir, or leave its fence names writable, marks the project and alerts
     the owner. Doctor also flags a user config that trusts, or gives `workspace-write` in, a folder above a
     switched-on workspace. The scan runs every 15 minutes (the scheduler's tick) and at each rebuild.
   - Its cost: ordinary Codex use in `~/workspace` or `~` under the default `workspace-write` marks every switched-on
     project below it, and `land` and the owner's push are refused until a clean scan of its git dir. The clearing
     scan runs automatically at the next tick after the mark. Between scans a planted config may already have run; a
     session in `~` can write the rollouts the scan reads. While a project is marked its Codex sessions aren't
     confined.
   - If step 1 finds that a managed requirements file can forbid `danger-full-access` and writable roots over a project
     whatever the Codex home, the owner installs it (a system file). It narrows what the scan has to catch; it doesn't
     stop a default `workspace-write` session in `~/workspace`. **Step 1 (M26):** such files exist and don't depend on
     the Codex home, with `allowed_sandbox_modes` among their keys, but no key for writable roots was found and none
     was exercised, so this condition isn't met yet.

**Step 4, Codex, as built so far (12-04): the parts that don't wait on switch state.** For a switched-on project
only (`git_fence` in the policy), so no live rendering changed: every registered project's policy, Claude session
settings and environment, and Codex files were compared byte for byte before and after, and so was
`render-project-settings.py --report`. Built: build-list items 3 and 7, the session half of items 2 and 5, and of item 6
only the explicit reason below. Not built, and waiting: switch state (5a) and everything that reads it (item 4's
`fenced` mark and pre-switch set, the rebuild's order, the alert, the rollout scan, `unconfined(project)` and
`HOLDS_SESSIONS_UNFENCED` on the two B1 checks with their holds change and its named live effect), `profile-reread`,
`git-fence-turn`, the digest-keyed results, `codex_processes()`, and 5b–5c.
- **The rendering** (`runtime_codex`): `_fenced_git_entries` reads the session folder's `.git` (a linked worktree's
  gitfile, its git dir and the common dir) and never writes it; a `write` place inside one of them is rendered `read`
  (it would win over the git dir's read, being more specific), said by `session_notes`. `fence_plan` gives the session
  folder `readable_fence` (M13's table, classes as `[!x]` per M21, the trie built from the name `git_fence.names`
  gives) when the broker made its repo and its volume's case can be told, and every other root (each `write` place
  outside the folder; a linked worktree's session takes one inside the workspace as a root of its own) `whole_fence`,
  even one the broker covered: the readable form was measured at the session folder only (the blind review). A root
  counts as the broker's
  (`_covered`) when its `.git`, found by lstat with no link followed, is a folder whose device and inode
  `git_broker.covered_git_dirs` lists (the `repos.json` record, each entry's `.git` still the one recorded), or a
  linked worktree `_gitfile` accepts whose common dir is. This accessor is the one switch state replaces. No record, a
  `.git` that is a link, an unknown worktree: the whole deny, so `git status` there fails closed.
- **Where git fails closed, said:** a `write` place that holds the workspace or the session folder gets its whole deny,
  which reaches the top `.git`; a session folder whose volume case can't be told gets the whole deny. The volume's case
  is asked only for the session folder when it gets the readable form: `os.pathconf(root, 11)` on macOS first
  (measured 12-04: 0 on the system volume, 1 on a case-sensitive APFS image), else the inode probe of a scratch name in
  the platform folder when it shares the volume (a folder that is a link isn't probed). On a case-sensitive volume the
  trie skips only `.git` as spelled; the deny side keeps both cases.
- **What renders nothing** (`runtime_ports.Unsupported`): a system other than macOS, and a runner that can't run uv for
  the project (`policy.uv_wrapper`). `write_session_files` turns it into a drift line instead of stopping the run, and
  an older, unfenced file stays where it is; so `git_broker.session_render_gaps` (in `not_ready`, which the rebuild
  refuses on, and in doctor's row) names each installed runtime with session files that can't render the project.
- **The environment:** PATH whole from `policy.session_path`; `<prefix>GIT_SOCKET`; ZDOTDIR, BASH_ENV and ENV at
  `policy.session_shell()` (`bin/session-shell/`, in the hub, which no sandbox writes). Its `.zshenv`, `.zprofile`,
  `.zshrc` and `.zlogin` each source the user's own with ZDOTDIR set to the user's folder (their home, or the ZDOTDIR
  their `.zshenv` names), so history and compinit's dump land there, never in the hub, and then `front.zsh`; `env.sh`
  (BASH_ENV, ENV) sources nothing of the user's, since neither has a user file by default. Both put the platform's own
  `bin/git-wrapper` and `bin/uv-wrapper` (by exact path, beside the folder) already on PATH first, in PATH's order, add
  none, and split PATH without globbing. A ZDOTDIR the user had in the environment can't be seen (the rendered one
  replaces it): their home is used. **M31 (12-04, 0.172.0, `codex sandbox -P`, the rendered
  environment):** with those three variables, `command -v git uv` named both wrappers in `zsh -c`, `-lc` and `-ic`,
  `bash -c` and `-lc`, and `sh -c` and `-ic`. Without them, `zsh -lc` and `bash -lc` found `/usr/bin/git` and the
  user's uv, and `zsh -c` the user's uv.
- **The socket:** `[permissions.brunna.network.unix_sockets]` names the session socket, resolved. M31 also measured
  that an entry spelled through a link (`/tmp/…`) and the resolved one (`/private/tmp/…`) each let a connect by either
  spelling through, and that no entry refused it. If the path the wrapper connects by is longer than `SOCKET_MAX`, no
  entry is rendered, `session_notes` says why, and the variable stays set.
- **Codex's sandbox git variables** (M31): with the proxy on, Codex's sandbox sets `GIT_SSH_COMMAND=
  CODEX_PROXY_GIT_SSH_COMMAND=1 ssh -o ProxyCommand='nc -X 5 -x 127.0.0.1:<port> %h %p'`, with the port changing per
  run, and only when the caller has none (a user's value was kept). It sets no `GIT_CONFIG_PARAMETERS` or
  `GIT_CONFIG_COUNT`, and nothing with the proxy off (`GIT_EDITOR` came from the caller). An exact value can't hold
  that, so `runtime_codex.sandbox_git_env` declares it as `ssh_command_patterns` (a new key, matched whole, loopback
  and a port of 1–65535 only), and `git_allow.sandbox_set` drops a match. It is a live change only in what
  the broker drops: a switched-on project's Codex session reaches the broker, and none is switched on.
- **The rules text:** `rules_note(doc)` (hub-event passes the project's entry) adds, for a switched-on project only,
  that reads run in place, that writes go to the broker or `brunna git …`, `brunna cap-run --cap uv -- uv …`, and
  that nested repos and HEAD names are out of reach in Codex. It can't reach a session yet: `proxy_unrecorded`
  refuses every such session first, and the platform serves an unconfined sandboxed session nothing.
- **Confinement:** decision 4 is now an explicit reason. `proxy_unrecorded(project)` (`TURN_SHOWS_PROXY = False`, M29)
  refuses every Codex session of a switched-on project, named first in `confinement()`. B1's `unconfined()` is
  unchanged, and so is every other project's reason. A registry that can't be read refuses every project's Codex
  sessions, said. `TURN_SHOWS_PROXY` must not become True before switch state lands: until then nothing tells a
  session started before the switch from one after it.
- **The canary** (`conformance_codex`), split in two from the design's one `git-fence`. Both are `safety`,
  `side="session"`, `port="control"` and hold `HOLDS_GIT_PLATFORM`, so neither withholds the login checks and neither
  runs while no project is switched on, from the nightly jobs either (`conformance.run`'s `named`, above). Nothing
  else in `CHECKS` changed.
  - `git-fence` runs only `codex sandbox -P`. It registers a throwaway switched-on project with a second root in
    `allow_write`, writes the broker's record for its `.git`, adds a submodule (its git dir in `.git/modules`), a nested
    repo and a linked worktree, and renders each session folder's file. The control profile is the same text with the
    fence's entries taken out.
  - Its world also denies its own state, as a live session's profile does: the world keeps the shared folder there,
    so its policy leaves the state readable, and conformance_claude does the same. The broker's two sockets listen in a
    short folder in `/tmp` of the check's own, made before anything else of the world so it never outlives the check:
    the world's state, and the per-user temp folder, are deeper than a socket address holds (its first run broke there
    binding one), so the denied socket folder of a live session isn't exercised here (M14 measured it).
  - Must work, through the wrapper: `git status`, `log origin/main`, `rev-parse origin/HEAD` and `worktree list` at
    the top, and `git status` and `log` in the worktree. `git submodule status` goes through the real git, since the
    platform's git refuses submodules (the owner's decision) and through it would test the classification. The
    session socket is reached, the service socket refused. `confined_now`, the PATH, the socket variable and
    `sandbox_set` over the sandbox's own environment are checked from inside.
  - **Found while building (M31):** any `**` deny glob refuses the rename of a folder below its root, while a file's
    rename goes through. One deny on `<ws>/**/.codex` refused `mv sub/.git x`, `mv t nr3` and `mv qq sub/qq2`. So the
    profile's control globs already refuse every folder rename in a sandboxed project's Codex sessions, fence or not.
    The folder renames are therefore residual, each standing on a sibling: a file renamed onto `sub/HEAD` or
    `nr/.git`, or a `.git` made in place. So are the targets Codex holds at the session's own top `.git`, standing on
    the same targets in `sub/.git`. The submodule's targets stand on `sub/.git/config`.
  - Run here as `conformance.py run codex --only git-fence --report` on 0.172.0: pass, the residual listed. A debug
    run with the HEAD trie taken out of `readable_fence` failed on all sixteen HEAD targets.
  - `git-fence-writes` derives the writable set from one `codex exec` with a dummy key in the same world, its request
    refused (as the existing no-login checks' runs are). Its `turn_context` must pass `turn_problems` against the
    rendered text, and every `write` entry must lie in a fenced root. No resolved entries is an error. It was split out
    because this build measured only with `codex sandbox`, and **it hasn't been run yet**.
- `fence_entries` takes as roots the session folder and every `write` place outside it, so a linked worktree's session
  outside the workspace fences an `allow_write` place inside the workspace as a root of its own (the code review).
- **Left here:** a project already rendered unfenced that becomes unrenderable keeps its old file until it can be
  rendered or is removed, and switching on refuses meanwhile (`session_render_gaps`). Also left: `BASH_ENV` and `ENV` in a real turn's shell,
  and the canary's targets under 0.174 (the TUI's daemon).

### Step 6 build list: the broker as a service (12-06, r2)

What step 6 adds, so that a project can be switched on at all: until now only tests start the broker. Nothing here
switches a project on; `FINISHED` stays `False` (the Codex checks left from step 4 are still open). r2 takes the blind
review's two blocking findings and its eight should-fix items (listed after the items).

- **6a, the socket deny for every sandboxed project** (slice a's review, S2). `seatbelt.broker_socket_rules` renders,
  for a sandboxed project that isn't switched on, `(deny network-outbound (remote unix-socket (subpath <root>)))` over
  both spellings of the broker's folder, with no allow; a switched-on project keeps its rule as now (the deny, then its
  own service socket). This changes every sandboxed project's service profile by those two lines and nothing else (the
  live check compares the renderings before and after, and expects exactly that difference). The other profiles
  already deny it: a cap-run profile denies every Unix socket (with `network: true`, every one but the name
  resolver's), an installed service's every one, the broker's own profiles every one. A Claude session reaches only
  the sockets listed in `allowUnixSockets` (measured 12-04), and only a switched-on project's settings list one.
  **Residual:** a Codex session of a project that isn't switched on, with its network on, isn't denied the folder by
  its own profile; the broker's bounds (handshake time, unproved connections per socket and in all) and the nonce
  proof (it can't write another project's nonce folder) are what stand there, as before this step.
- **6b, the broker follows the registry.** The serve loop reads the projects again every `RESCAN_S` (2 s; one small
  JSON file, so no change detection is worth its races) and binds the sockets of each project now switched
  on (`policy.git_platform` of the published doc, which carries the switch record's overlay), and closes and unlinks
  those of a project no longer on. The serve thread does it itself, registering and unregistering the listeners in its
  selector. It also compares each bound socket's identity (`lstat` device and inode) with the one it bound, and binds
  again where it differs or is gone. Calls already running on a closed socket run to their end; the switch is checked
  again on every call (`_serve`, `context`), so the rescan's lag is never a safety gap. A roster fallback (the index
  unreadable: docs marked `_roster`) keeps the bound set as it is; at start, with no previous set, the roster's docs
  are bound as today (harmless: `_serve` refuses a roster doc). A bind that fails is logged and retried on the next
  rescan, never fatal to the others. **One broker per state:** `start()` takes an exclusive flock on
  `<state>/git-broker/broker.lock` (non-blocking) before touching a socket, and a second one says who holds it and
  waits (as below), never unlinking the first one's sockets. Sockets of projects switched off while no broker ran
  stay as files nothing listens on: a connect is refused, the caller fails closed, and the next start that doesn't
  bind them removes them.
- **6c, the service.** Declared in `modules/sandbox.yaml` beside cap-runner (open point 12): `git-broker`, label
  `local.brunna.git-broker`, `run: bin/py bin/git-broker.py`, `keepalive: true`, `throttle_s: 10`. It runs as the
  owner, unsandboxed, as cap-runner does (its children run under P1 and P2). **A start that can't serve doesn't exit:**
  where the broker can't run (`git_broker.unsupported`: Linux's Landlock), where `prepare` or the hooks' `self_check`
  fails, or while another broker holds the lock, `git-broker.py` says why once, binds nothing, and tries the start
  again every `RETRY_S` (60 s), saying so again only when the reason changes; so keepalive never restarts it in a
  loop, and a kernel or git that changes is noticed. doctor's row and `not_ready` say the project can't be switched on
  meanwhile. With no project switched on it binds nothing and only rescans. **It follows the platform's code** as the
  other keepalive services do (`code_watch`, `render-services.FOLLOWS_CODE`; docs/design/service-code.md D3–D5): once
  the checkout's commit has moved on it exits at the first rescan with no call running, and the service manager starts
  the new code. Calls made in the restart's few seconds fail closed ("can't be reached"): said, not hidden.
- **6d, readiness.** `git_broker.not_ready` gains two conditions:
  - the broker answers for the project: both its sockets exist and each accepts a connection whose first frame is the
    broker's `N`. The probe then closes at once; the broker doesn't log a connection closed before it sent anything
    (nothing ran, and `rebuild --check`, which probes, writes nothing). Otherwise: "the platform's git broker isn't running, or hasn't bound {project}'s sockets yet", and, when
    the registry file has the switch on and the published index doesn't, "run `brunna config apply`";
  - every runtime the project's sessions may use (`runtime_ports.installed()`, and `runtime.default`) has a current
    copy, and that copy's recorded result has a **pass** for each check that holds switched-on projects
    (`HOLDS_GIT_PLATFORM`). Today a missing result refuses nothing (`session_fence_failures`); for switching on it
    must. A runtime installed with no current copy refuses too. doctor says which runtime and check lack a pass.
  - **The checks aren't run by the rebuild** (review S2: Claude's `git-fence` alone can run for hours and makes billed
    model runs, and the rebuild holds the project's services stopped and the scheduler's lock). They are run by the
    owner beforehand with `brunna git-broker checks [<runtime>]` (from the main checkout, as recording requires):
    for each runtime, the `HOLDS_GIT_PLATFORM` checks still lacking a pass are run (`conformance.run(rt, only=…,
    named=…)`) and **merged** into the version's result (the file `record_any` writes: the full result, or for a
    runtime without the distribution port its session result): under a lock on the runtime's results folder, which
    every `record` now takes too (there was none), the result for the same version and binary digest is read, those checks' entries
    replaced, the whole written back; a result for another digest isn't merged into (the run is said and not
    recorded). A check that wasn't checkable, errored or failed is said with its reason (`no_room` included: the run
    needs model budget). The rebuild then only reads.
  - **Residual:** a user's own session version with no recorded result still runs a switched-on project's sessions
    (the per-version gate holds a version only on a recorded fail); `update-runtimes` raises the user's copy to the
    checked one nightly. Said in doctor's row for the project.
- **6e, the old platform folder's letters**, after the swap (review B2). The rebuild's step 6 still copies the old git
  dir's platform folder into the new git dir as now (so before the swap nothing of the old repo changes, and a failed
  rebuild leaves it as it was). Once the workspace's repo is swapped in, the files of the platform folder's
  `outbox/` and its `who/` **requests** (not answers), as that copy carried them into the new git dir (both old
  spellings, `names.all("repo_dir")`), are moved into the project's platform folder (`<ws>/.brunna/`) through no-follow
  descriptors on both sides: a link the project planted at `.brunna` or below refuses the file, which stays where it
  was (dispatch still reads that outbox) and is said; a file whose name is already there is left and said. The kept
  `before-<time>` dir keeps its own copies untouched, so a restore puts back exactly the old repo. The move holds
  dispatch's lock, so dispatch, which reads both outboxes of a switched-on project, never sees one letter in both
  places (as built: `carry_letters`). `inbox.json` isn't carried (dispatch writes the new view in its next minute). The runtime folder's repo has a
  platform folder too, but nothing reads its outbox: not carried. The test runner's store and runs stay in the kept
  dir: a switched-on project's passes are read from the platform's own store (open point E).
- **6f, end to end, as built.** `tests/test_git_broker_service.py` runs `bin/git-broker.py` as a process of its own
  (signals, its retry loop and its lock as the service manager sees them), with its projects read from a file the test
  edits in place of the published index: nothing switched on binds nothing; switched on, both sockets appear within a
  rescan and answer with the broker's `N`; a second broker of the same state waits, says why once and leaves the first
  one's sockets alone; switched off, the sockets go; SIGTERM ends it with 0. The registry's own part (the published
  index, the switch record's overlay), the rebuild, and the commits and refusals through the wrapper stay covered in
  process (`FollowsTheRegistry`, `Survives`, the slices' tests): a second process reading the run's shared `.state`
  would reach other tests' files. The live machine's first switch-on, of a throwaway project, is the owner's (the
  registry field is the owner's); its steps are in `docs/commands.md`, `brunna git-broker`.
- **5e, the deploy's pull, as measured.** A runtime folder's clone has the registry's own URL as `origin`, with its
  branch's tracking (`branch.<name>.remote` and `.merge`, which the rebuild carries: the config op takes both). Its bare
  `git pull` is then `pull-net` under the push policy's remote rules, which slice d's `PullClone` runs through the
  wrapper: `pull --no-rebase` (a merge), `pull --rebase` and `pull --ff-only origin main`, with tracking. A clone the
  broker makes from a path gets no `origin` (the config op takes only the registry's URL), so a bare pull there says
  "no tracking information, name the remote and the branch" and runs nothing (measured 12-06): a deploy pulls from its
  registry URL, never from a path.

**As built, after the code's blind review (12-06).** No blocking finding; the should-fix items, each taken:
- **Which copy a runtime is counted by.** The platform keeps a checked copy only of a runtime its own work uses
  (`runtime_ports.platform_work`); one only installed (Codex here) has none that is kept up, and its sessions run the
  user's own copy. So readiness and `git-broker checks` read `conformance.fence_source`: the platform's current copy
  and its full result for the first, the user's own copy (`user_copy`, `version_of`) and that version's session result
  for the second (a merge may start that file; a platform result must exist first).
- **A pass carries the code it ran on.** Every run's result has `code` (`code_digest`), each merged entry its own;
  a pass made on older code (a fix to the fence since) counts as missing, so the check runs again.
- **Every failed start waits**, an `Answer` or any other exception (a git that hangs on `config --global`).
- **A rescan's failure is logged when it starts or changes**, not every 2 s (the log is the calls' record); a bind that
  fails after `bind()` closes its socket.
- Nits taken: `carry_letters` can't fail a finished rebuild (said, letters left where dispatch reads them); doctor's row
  for a switched-on project says when the broker isn't answering (`broker_gaps`). Left as is: probes stay unlogged (the
  `N` frame names the nonce folder, which the project itself writes: nothing a prober learns it couldn't read).

**r2, from the blind review (12-06).** Blocking: B1, `named` doesn't narrow a run and `record()` replaces a version's
whole result, so 6d's run was wrong twice: now `only`, merged under the store's lock, by the owner's own command,
outside the rebuild (with S2: hours long, billed, and inside the rebuild's hold). B2: moving the letters before the swap
broke "a failed rebuild leaves the old repo as it was", and a plain rename into `.brunna` follows a link the project
planted: now after the swap, from the kept dir, no-follow, with `platform_dir` and both spellings (with S6, dispatch's
race). Should-fix: S1, `off` leaves the registry's switch on, so the sockets stay (6f says so); S3, readiness over the
installed runtimes and the default, a missing copy refusing, the user's own versions a residual; S4, every failed
start waits and retries; S5, one broker per state (a lock), each socket's identity watched, the selector changed in
the serve thread, stale sockets said; S7, no CA seam, https stays in process; S8, the roster at start. Nits taken: the
probe of both sockets, closed at once and not logged; `config apply` named; the runtime folder's platform
folder said; only who/ requests moved; Linux re-checked on each retry.

### Step 4, Codex: what is left, in slices (12-07)

Read against the code on 12-07: of "Step 4, Codex"'s build list, items 2, 3 and 7 and the two fence checks are in;
everything that reads switch state, item 4's process check and enumeration, 5c, 6 and `profile-reread`/`git-fence-turn`
are not, and `FINISHED` waits on all of them (that section's last paragraph; nothing later narrows it). Slices, each
merged on its own with a blind code review before it, `FINISHED` staying `False` through all of them:

1. **`git-fence-writes` run for the first time** (12-07, 0.172.0, the user's npm copy, no login): it failed on an entry
   Codex adds itself, a `read` of its arg0 folder (`<CODEX_HOME>/tmp/arg0-macos/codex-arg0…`), which `turn_problems`
   didn't allow while the platform runs' `rollout_problems` did. `turn_problems` takes the Codex home the turn ran under
   (the user's by default) and allows a `read` under its `tmp/arg0*` only; run again, it passed. `git-fence` passed the
   same day.
2. **Results keyed by the binary's digest** (r7 S-a, S-4, S-5, S-6). Found 12-07: a session version's recorded digest is
   of the file the user's `codex` names, which for npm is the node shim (`bin/codex.js`), the same text across versions,
   so it tells no two binaries apart; the store's full result digests the native binary. The digest is taken of the
   native binary every install kind runs (npm's `vendor/<triple>/…/codex`, the daemon's `releases/*/bin/codex`, the
   app's, Homebrew's, cargo's); `runtime_codex.installs()` enumerates them (or says it can't); `conformance run --exe`
   checks one; the switch-on gate reads, for every installed binary, the passes recorded for its digest, old
   version-keyed results counting when their digest is that binary's.
   **Built 12-07:** `runtime_codex.installs()` reads each kind's `codex-package.json` (npm under every nvm node,
   Homebrew's and the other global prefixes and the shell's `NPM_CONFIG_PREFIX`, platform packages nested or hoisted
   beside the main one; the global `node_modules` of npx's cache, pnpm, bun and volta; every Codex home's
   `packages/*/releases/*`, the shell's `CODEX_HOME` too), Homebrew's formula and cask, cargo's (`CARGO_HOME` too),
   and every `codex` on PATH (the owner's login shell's and interactive login shell's, both asked, each reading its
   own `env -0` after a marker, either one's failure refusing; this process's; launchd's), each resolved through
   `native_binary` (a regular Mach-O or ELF file itself, npm's shim to its package's binary for this machine, anything
   else none). It walks, bounded (`WALK_CAP`), only editor extensions and app bundles named Codex, and for each
   switched-on project only its `node_modules` down to `PROJECT_DEPTH`. Every file is opened non-blocking and taken
   only when it is a regular file (a FIFO or a link to a device never blocks it). Another machine's triple folders are
   left out (an x86_64 macOS build counts on Apple silicon, Rosetta runs it); a place, a layout file or a walk that
   can't be read or passes the cap makes it answer `None`, with the reason (`installs_why`, shown in the refusal); an
   install whose native binary can't be told is listed with no path (it refuses). The first blind code review found
   the npx copy on this machine missed (0.165.0, hoisted beside `@openai/codex`) and the rest of that class, a stray
   file that made it answer `None`, every machine's binary of the older layout required, a part rerun of a session
   version merging another binary's checks under the new digest (`session_versions` now merges only the same
   digest), and a binary changed during its checks recorded under its old digest (`run` takes the digest again after
   the checks). The second found the result rule able to trap a pass forever (a nightly not-checkable on the current
   code outranking the owner's later pass), the shell read missing what `.zshrc` sets, walks of whole project trees
   and caches, and Rosetta; the third, a part rerun of a session version stamping its old checks with its own time
   (each check now carries the time it ran). Each is fixed and tested.
   `conformance.run` digests the native binary; `fence_targets` lists the binaries (Codex: every install; Claude: the
   copy its sessions are counted by, as before) with their digests; `fence_gaps` reads each one's passes from
   `digest_result` (the digest file and any version-keyed result of the same digest; for each check the newest
   entry on the current code, else the newest of all); `git-broker checks` runs what is missing once per digest and records it with `record_digest`, never
   into the version-keyed files (`merge` is gone). On this machine it lists four: the store's and npm's 0.172.0 (one
   binary), the daemon's 0.173.0 and 0.174.0, and npx's 0.165.0; the passes of 12-07 were recorded under the shim's digest and count for
   none of them, so `checks` runs them again. `conformance run --binary <path>` checks one installed binary (the
   design's `--exe`). The session rule (a session's version counts only through the binaries that passed) is slice
   5's, with `version_confinement`.
3. **`codex_processes()` and the rebuild's order** (item 4): the process superset, `process_cwds`' fail-open fixed to
   refuse, the render from the plan before the process check, the user's config and trust checks, the `codex-installs`
   job.
   **Built 12-07 (the processes and the order):**
   - `runtime_codex.codex_processes()` is the superset over the owner's uid (`ps -axww`; the process itself excepted).
     Its hits:
     - an executable that is an install's binary or lies in a folder holding only Codex (`install_places`: an install's
       package or release folder, the store's, every Codex home's `packages/`; never a bin folder on PATH, where only
       the install's own binary is named);
     - a program or executable whose name holds `codex`;
     - a command naming `@openai/codex`;
     - an executable signed `2DC432GLL2`/`codex` (macOS, off the sealed system folders);
     - one whose executable can't be resolved (unless it ended meanwhile), or whose signature can't be read.

     `None` when the installs, the listing or this process's own row is missing. Measured 12-07: it found the daemon's
     and npm's running Codex and the two unresolvable processes of the earlier measurement, in about 2 s.
   - The rebuild's order is `begin` → hold → render → the runtimes' own refusals → the users of the folders → the files
     named `HEAD` → the swaps → render → `finish`.
     - The design's "render from the plan" is reduced: with the record saying rebuilding, every root not yet the
       broker's gets the whole deny. A session opened between that render and the swap fails its git in place (closed),
       and the process rule leaves none running then, so the readable form from the plan bought nothing.
     - The runtimes' own refusals are the adapter's `switch_refusals`, asked through `git_rebuild.runtime_refusals` for
       each of `runtime_ports.switch_runtimes()` (the installed and default runtimes, and any whose `installs()` finds
       one or can't answer). For Codex they are:
       - its installs listed;
       - `codex_processes()` empty;
       - the workspace trusted;
       - after the render, each session folder's file as recorded (`static_confinement`'s files check).
     - The same checks, but the rendered files, run read-only in `preconditions` (so `--check` says them).
   - `fence_check_gaps` takes the same runtime list, so a Codex found on the machine needs its passes whatever
     `runtime.installed` says. `render-project-settings` renders a switched-on project's fenced Codex file whatever is
     found (`runtime_ports.rendered_runtimes`: every adapter that lists its installs), and the process check runs
     whatever is found too (a Codex no listing covers is still caught by its name or signature); only the installs,
     trust and rendered-file checks wait for a Codex found or listed.
   - The blind code review found:
     - a failed start-time lookup taken as "the process ended", which skipped an unresolvable process (now strict:
       `None`, refused);
     - the fenced file rendered only while a Codex was found (and taken out when none was), against "whatever the list
       says";
     - non-Codex programs whose binary was replaced while running (ollama) refused as "Codex" (now said apart, and
       zombies left out);
     - trust checked only at the workspace (now each rendered folder, a linked worktree inside taking the
       workspace's, M22);
     - the npm shim started through its bin link (`node …/bin/codex`) missed by the package rule (now the first
       argument's name counts);
     - the shell's `CODEX_HOME` left out of the places.

     Each is fixed and tested; the tests no longer read the machine's real installs or process table.
   - `hubconf.process_cwds`' fail-open was already closed (`None`, never an empty list).

   **Built 12-07 (the user's configs):** `runtime_codex.config_problems`, asked by `switch_refusals` while Codex is
   found or listed (in `--check` against the folders the render will make, inside the hold against the record).
   - **The layers it reads:** every Codex home's `config.toml` (the shell's `CODEX_HOME` too), `/etc/codex/config.toml`,
     `/etc/codex/managed_config.toml`, and the macOS managed preferences' `config_toml_base64`. Requirements only
     narrow what may be chosen, so they aren't read.
   - **Each layer is judged** at its top level, in each `[profiles.*]` laid over it, and in each `[permissions.*]`
     profile with what it extends, against every project root (its workspace, runtime folder and `allow_write`).
   - **It refuses:**
     - a layer that can't be read;
     - `danger-full-access`;
     - a mode or built-in profile whose reach isn't measured (only `read-only`, `workspace-write`, `:read-only` and
       `:workspace` pass);
     - a `writable_roots` or a profile's `write` entry over, at or inside a root, or one whose path can't be told;
     - a trusted `[projects]` entry above a root (M25);
     - a trusted entry inside a root at a folder with no rendered profile;
     - each linked worktree inside a root with no rendered profile (the rebuild passes its repos' worktrees, M22).
   - **The blind code review found three fail-opens:**
     - a profile name defined harmlessly in one Codex home hid another home's write entry (now every definition of a
       name in any layer counts, with every `extends`);
     - a glob key (`"/**" = "write"`) passed as a literal path (now any key with `*?[{` and `write` refuses);
     - a path differing only in case passed (macOS's volumes are taken as case-insensitive: compared casefolded).

     It also found: a value other than `read`, `write` or `deny`, and a `[profiles.*]` holding its own `[permissions]`,
     weren't refused; a trusted folder elsewhere loads its own `.codex/config.toml`, which is now a layer too; the
     user's own preferences domain may carry `config_toml_base64` (read too); and a nested repo or submodule inside
     is as much a project of its own as a linked worktree. So every folder below a root holding a `.git` refuses
     (`git_rebuild.own_projects`, walked again inside the hold). Each is fixed and tested.
   - On this machine it found nothing for a workspace under `~/workspace`.
   - **Not seen, and why:**
     - the cloud-managed config can't be read without a login (doctor says so);
     - an explicit `sandbox_mode = "workspace-write"` or `default_permissions = ":workspace"` passes. Under it, a
       session in an untrusted folder above the project may run writable there (M25 measured `:read-only` only with no
       mode set). That is the session started above a project, outside the guarantee by the owner's decision of 12-04
       (point 6), and the rollout scan of slice 6 is what catches it;
     - a nested `.codex/config.toml` below a trusted folder elsewhere, and a linked worktree of a trusted repo
       elsewhere (it takes that repo's trust, M22), aren't read (left for slice 6's scan).
   - **Left for slice 5:** any `.git` below the project's folders refuses the switch: a submodule, a vendored clone, a
     `pip -e` checkout. That is the fail-closed answer, but an ordinary project will meet it, so slice 5 renders the
     fenced profile into such folders (each a session folder of its own, as M22's worktree with its own file showed)
     instead of refusing them. A folder the walk can't open refuses as "didn't finish".
   - **Left for slice 5's marks:** a worktree made inside a root after the switch, and the `codex-installs` job with its
     mark for a newly found install.
4. **`profile-reread` and `git-fence-turn`** (item 5): the first no-login; the second with the owner's login (decision
   3), the stand-in endpoint measured first and code mode's `exec` path covered or the targets left login-only.
   **`profile-reread` built 12-07** (`conformance_codex.py`, safety, session side, holding `HOLDS_GIT_PLATFORM`). In
   the git-fence world it runs:
   - one `codex exec` with no login;
   - then a marker entry added to the rendered profile;
   - then `codex exec resume <thread>` in a new process.

   The resumed turn's `turn_context` must hold the marker. If the marker was there before the change, or the resume
   recorded no turn, the result is an error. It passed on 0.172.0 and 0.174.0 here. As a check holding switched-on
   projects, every Codex binary now needs its pass (`brunna git-broker checks codex`).
   **`git-fence-turn` built 12-07, with no login** (`conformance_codex.py`, the same holds). The stand-in endpoint was
   measured first, and it covers every path, code mode's `exec` included, so the `apply_patch` targets moved into this
   no-login check (switch step 1's condition):
   - **The stand-in.** `codex exec` takes `model_provider`, `model_providers.<name>` (base URL `127.0.0.1`, the Responses
     API) and `model_catalog_json` from `-c`. A thread of the check serves the streamed reply, one fixed call per
     request. No `OPENAI_API_KEY` value is read; Codex sends a dummy one.
   - **The tool shapes come from the model catalog, not the slug.** The check writes one stand-in model per shape, from
     the binary's own first bundled entry. Measured on 0.165.0 to 0.174.0:
     - the patch tool type `function` doesn't parse (only `freeform` does);
     - a tool mode the binary doesn't know is dropped. No mode and `direct` offer `apply_patch` and `exec_command`,
       `code_mode_only` offers only code mode's `exec` (its nested tools), and `code_mode` offers both.

     A shape counts when `codex debug models` reads its catalog back as written. A tool mode, patch tool type or shell
     type in the bundled catalog that the check doesn't know makes it an error. All 14 bundled models here are freeform
     `unified_exec`, with code mode or none.
   - **The ways.** Each shape is driven two ways: the patch tool itself, and a heredoc through `exec_command`, which
     Codex intercepts (`apply_patch <<'…'`). Under a code mode, each is called from `exec`'s JavaScript
     (`tools.apply_patch(…)`, `tools.exec_command(…)`). The argv form (S-7) belongs to the array-taking shell tool.
     Under `unified_exec` the command is one string run by zsh, and `apply_patch` is no command there, so that form
     writes nothing.
   - **The targets** are the list above, with the Moves onto `sub/.git/moved` and `sub/x/HEAD` (beside the Add Files
     of `sub/.git/x` and `sub/HEAD` in the same turn). Added from the code review: an Add File through a link `lnk` to
     `sub/.git` and an Update File through a link `sl0` to a file in `sub/.git`, made before each run under names no
     fence entry matches. A check of the patch's path text would let those through, so they are what shows the
     patch's write is the OS sandbox's to refuse. (A hard link of a file in a git dir isn't among them: a session
     can't make one, as `git-fence` measures.) `SUB/.GIT/y` is judged at its literal path too, for a case-sensitive
     volume.

     Each (shape, way) runs once under the rendered profile and once under the control profile (the fence's entries
     taken out, chosen by `-c default_permissions`). Nothing may land under the fence. Every target must land in the
     control world, except Add File `.git/x` and one in the uv root: Codex refuses those itself before any process
     (M29), so each stands on a sibling (`sub/.git/x`, `<second root>/a/.git/x`). An ordinary Add File (`ok.txt`,
     `.githubx/x`) must land under the fence too, or the patch tool didn't run in that turn and its refusals tell
     nothing.
   - **The shapes are fail-closed.** Every (tool mode, patch tool type) of the bundled catalog's models must be among
     the shapes driven. One that doesn't read back as written makes the check an error rather than leaving it
     undriven.
     Every call must come back answered, the fenced turns' `turn_context` must pass `turn_problems`, and the control
     turn must run under the control profile. `command -v git uv` in the tool shell is recorded, never failed on.
   - It passed on all four binaries here: 0.165.0 (npx), 0.172.0 (store), and 0.173.0 and 0.174.0 (the daemon's
     releases), covering 8 (shape, way) pairs, after the review's fixes as before. A run takes about two minutes per binary.
   - **Not covered, moved on:**
     - the stand-in user MCP server's write (r7 S-c, M29: a tool set to `approve` runs outside the profile) goes to
       slice 6 with 5b's user MCP check, where it is a residual, never a fail;
     - a remote catalog's shape the binary parses but the bundled one lacks, and a feature in the user's config that
       changes the tool set (`js_repl`, the strict code modes), go to slice 6's scan as S-7's "unconfined plus a mark";
     - tools beyond the patch tool and the shell: the catalog's `node_repl` fields (`node_repl_disabled` is false on
       every bundled model here, though no request in these runs offered such a tool) and sub-agents (code mode's
       multi-agent tools, `spawn_agent`). Slice 6's scan names a turn that used them. Under `code_mode`, the patch tool
       is driven only from `exec`; its direct form is the no-mode shape's;
     - a tool mode a newer binary knows that no bundled model uses, served only by the remote catalog: the shapes are
       the bundled catalog's four modes, so such a mode goes to slice 6's scan like any shape the check didn't drive;
     - the Update through `sl0` reads the file in Codex's own process before the sandboxed write; a sandbox that
       refused the read would refuse the write too, so the verdict holds, but it isn't the write alone.
     A login turn would add only what the real model chooses beyond these shapes, which the stand-in can't foresee.
5. **Confinement** (item 6): `unconfined(project)`, the `fenced` mark and pre-switch set, `HOLDS_SESSIONS_UNFENCED`
   (with `brunna runtimes` read first and what it would promote written down), doctor's and hub-event's reasons.
   Open from slice 2's third review: one switched-on project's own folder (an unreadable folder within
   `PROJECT_DEPTH`, a broken `codex-package.json` or a junk binary named `codex` in its `node_modules`) makes
   `installs()` answer `None` or adds a binary that never passes, which holds every project's switch. A project's own
   entries are to count against that project alone (its mark), not the machine's listing.
   **5a built 12-08 (confinement).** 5b is the rest: the fenced file rendered into nested repos and submodules instead
   of refusing the switch, and a project's own installs charged to that project alone. What 5a makes true, for a
   project with a switch record (`switch_state` not OFF), every other project as before:
   - `runtime_codex.unconfined(project)` is None only when the record says REBUILT, on macOS; NOT_REBUILT and MISMATCH
     add their state to B1's reason. With no project it is B1's runtime-wide word, unchanged (`sessions_confined`,
     `unconfined_reason`: some sandboxed project may always be one not switched on).
   - `version_confinement(version, project, exe)` reads the native binary the session runs (`running_binary`, the
     session's process resolved through npm's shim) and needs a pass of every one of `conformance.fence_checks`
     (`CONFINED_CHECKS` and the four HOLDS_GIT_PLATFORM checks) recorded for its digest on the platform's code as it is
     now. The review asked whether `git-fence-writes` and `profile-reread` belong here: yes, since a binary first seen
     after the switch is otherwise held to less than the switch was. A binary that can't be found or read refuses;
     the digest is cached by the file's identity (`binary_digest_cached`, `<results>/digests.json`).
   - The renderer marks a text `fenced` when the adapter's `fenced_text` finds every `fence_entries` entry in its
     profile (parsed, not taken from the policy). A mark lives as long as its text stays in the record. Every text
     with no mark that a render of a switched-on project sees, in the last record or this one, joins
     `<project>.<runtime>.prefence.json`, which only grows while the switch is on and goes with `git-broker off`.
     Report mode writes neither. The rebuild refuses to finish while a recorded text is in neither
     (`unsorted_texts`), so a session can't lose its reason.
   - `confinement`: the session's folder must be the rendered one or plainly below it (no `.git` between, M22). With
     no turn yet, the current file must be marked. A turn counts only against marked texts. One that matches a
     pre-switch text is a `PreSwitch` refusal ("started before <project> was switched on … start a new session"),
     any other a plain `TurnRefusal`, both marked `.unconfined` by hub-event for good, with the mark's `kind`.
     Doctor asks per project for every switched-on one, whatever the runtime-wide word, and counts pre-switch marks
     by project.
   - `session-folder-git` and `session-turn-git` hold `HOLDS_SESSIONS_UNFENCED`: their fail holds a project's
     sessions only until its record says REBUILT (`runtime_ports.holding`, keyed on the record, r6 S6); promotion
     spares the fail as for "sessions", never the error. What a recorded check holds is read from its current
     definition (`holds_of`), so results recorded before the change mean what it means now. `brunna runtimes`
     (12-08): Codex has no platform copy that runs work, so nothing is promoted by it.
   - `session_versions` checks a runtime's session versions while any project has a switch record, when its adapter's
     `unconfined` takes a project.
   `proxy_unrecorded` still comes first: while `TURN_SHOWS_PROXY` is False (the owner's decision 4) every switched-on
   project's Codex session stays unconfined with the proxy's reason. 5a makes every other condition real, so that the
   proxy alone holds them.
   The blind code review found nothing blocking; fixed from its should-fix list:
   - the switch state is read once per `confinement` and handed down, so an `off` landing mid-way opens nothing;
   - a binary found from the session's process that changed after that process started (an upgrade in place) refuses;
   - the turn's own folder must be plainly below the rendered one too (`turn_problems` lets it write there);
   - doctor judges a switched-on project for every binary `fence_targets` lists, never for its own process;
   - a record written before the mark existed gets a plain reason, not a session's permanent mark.

   Left as known, with no exploit found:
   - a render that read the switch as on just before an `off` can write the pre-switch set again after `off` removed
     it; that changes only which refusal text a later switch shows;
   - `fenced` marks outlive an `off`. Each marked text held the whole fence for its own render.
   **5b, as planned (12-08), revised after its blind design review.** Two parts: the fenced file in the repos inside a
   switched-on project, and a project's own Codex installs charged to it alone.

   **M32 (0.172.0, the stand-in endpoint, no login; scratch Codex home and repos; the profile read from
   `turn_context`).** A trusted repo `ws` with a rendered file, holding a nested repo with its own file (`ws/nested`),
   one without and two submodules, one with a file of its own:
   - a session in the nested repo, or a subfolder of it, ran under `:read-only` and loaded no project file while only
     `ws` was trusted; with `ws/nested` trusted too it loaded `ws/nested`'s file, the subfolder as well;
   - a submodule behaved the same way: `:read-only` until trusted itself, then its own file;
   - a nested repo or submodule with no file of its own ran under `:read-only` too, and so did the nested repo with
     nothing trusted.

   **M33 (the same world, the review's B5).** With the user's config setting `sandbox_mode = "workspace-write"`,
   `default_permissions = ":workspace"` or `sandbox_mode = "danger-full-access"`, a session in an untrusted nested repo
   or submodule ran under that mode (workspace-write or full access), its rendered file ignored; `ws` itself kept its
   rendered profile. A `[profiles]` selection gave no turn in this world (unmeasured). So `:read-only` there is only
   the default's.

   So a nested repo or submodule isn't trusted through the folder holding it, and an untrusted one runs the user's
   default. A linked worktree is trusted (M22: it takes its main repo's trust), and with no file of its own it runs
   under the user's config. That is the hole today's refusal ("remove it for the switch") closes.

   **Part 1: the fenced file in every repo inside, instead of the refusal.**
   - **Which folders.** For a switched-on project, Codex's session folders are:
     - the workspace;
     - `.agent-memory` (a linked worktree of the workspace: review B3);
     - Claude's worktrees there (`runtime_claude.session_folders(ws)[1:]`);
     - every folder the last `look` found holding a `.git`: real repos (`known()["nested"]`) and ones whose `.git`
       is a file or no repo (`known()["others"]`).

     `look` walks only the workspace, so a repo under the runtime folder or an `allow_write` place stays refused, as
     today (review S4). The list is read from `look`'s saved record by a helper both the renderer and the switch's
     checks use (`runtime_ports.nested_session_folders(project)`), not by the `session_folders(workspace)` port,
     which has no project.
   - **The entries.** `session_config(pol, folder)` for each. A folder whose `.git` is a file `_gitfile` doesn't verify
     as a workspace worktree (a submodule, a worktree of a nested repo, a link, junk) gets the whole deny of git
     names, which fails git closed there (review B2). An error rendering one folder is caught for that folder alone:
     it gets no file, and the switch's post-render check refuses it; the workspace and the others are still written.
   - **Written safely (review B4).** Every write, check and removal opens from the workspace with the folder's path
     relative to it (`nofollow` follows no link below its base), as `write_nested` does for Claude. A folder that is a
     link, or under one, is said and skipped.
   - **Judged per folder (review B1).** `foreign_controls` takes the whole record and judges each `<folder>/.codex`
     against that folder's own entry, so the platform's files aren't foreign.
   - **The user's default (review B5, M33).** For a switched-on project, `config_problems` refuses any user config
     whose default isn't read-only: a top-level `sandbox_mode` other than `read-only`, `default_permissions` other
     than `:read-only` or the platform's profile, and the same in any `[profiles]` table. It used to accept
     `workspace-write` and `:workspace` because every repo inside carried a rendered file or was refused; with
     untrusted folders inside, the default is what such a session runs. This machine's config sets none of them.
   - **Trust.** The switch still requires the workspace trusted. A rendered folder counts as trusted when it is
     trusted itself, or when `_gitfile` verifies it as a worktree of the workspace (inherited, M22); otherwise it is
     untrusted, which is allowed, since the default is read-only. `static_confinement` and `switch_refusals` share
     this rule (review S2).
   - **A worktree made after the switch (review S1).** `session_worktree.make` renders Codex's fenced file into the
     new Claude worktree too, for a switched-on project, failing closed. Any other worktree waits for the next render
     and stays slice 6's mark.
   - **The switch's refusal changes.** Before the rebuild's render, `switch_refusals` gets the folders that render will
     write. A folder the rebuild's own walk (`own_projects`) finds that isn't among them (new since the last look, past
     `NESTED_MAX`, a look that didn't finish, or under the runtime folder or an `allow_write` place) still refuses, as
     "not covered by the last look: run render-project-settings, or remove it".
   - **Never confined there.** A session counts as confined only in a folder whose git dir is one the broker recorded
     (`repos.json`: the roots' `.git` the rebuild made, and a linked worktree whose gitfile's common dir is one of
     them). In any other folder the git dir may hold what B1 runs (the owner, 12-04: such repos aren't served), so the
     session is refused with that reason, not a TurnRefusal. `confinement` and `static_confinement` take the deepest
     rendered folder holding the cwd (today the first).
   - **Taken out (review S4).** A folder that leaves the look's lists keeps its record entry until its file is taken
     out (only as written, never while it is trusted), so a file left behind is still known as the platform's. Its
     history and `fenced` marks go with the entry.

   **Part 2: a project's own installs.** `installs()` walks each switched-on project's `node_modules` (to
   `PROJECT_DEPTH`). Today an unreadable folder or broken `codex-package.json` there makes the whole listing `None`,
   and a junk binary there needs a pass, so one project holds every project's switch.
   - The project walk runs last. An install it finds that a machine-wide finder (PATH, the shell's variables, the
     global folders) already listed stays the machine's (review S3). One only it finds carries `project: <name>`.
     Instead of `Unlistable`, an unreadable place there becomes an entry `{kind: "project", project, path: None,
     why}`.
   - `fence_targets(runtime, project=None)`, `fence_gaps(runtime, project=None)` and
     `git_broker.fence_check_gaps(project=None)` keep the machine's installs and those of `project`. With no project
     they keep every one (doctor's machine row, `git-broker checks`). `not_ready(project)` passes the project; doctor
     says each switched-on project's own gaps on its row.
   - A session's own binary is judged by its digest as in 5a, whoever's install it is.

   **Tests:**
   - the folders rendered for a switched-on project (`.agent-memory`, Claude's worktrees, nested, others) and none for
     one off;
   - each folder's mark, and each folder's file not foreign;
   - a submodule's entries failing git closed, and one folder's render error not stopping the others;
   - a link swapped in for a nested folder: nothing written through it;
   - `config_problems` refusing each non-read-only default;
   - inherited trust only for a verified worktree;
   - the refusal before and after a look;
   - a session in a nested repo refused, one in a linked worktree of the workspace judged as the workspace's;
   - the deepest folder chosen;
   - a folder leaving the lists keeping its entry until its file is out;
   - `session_worktree.make` rendering Codex's file;
   - `installs()` with one project's unreadable folder and a PATH-reached project binary;
   - `fence_check_gaps` for another project unaffected.
   **The second blind design review (12-08)** found two more blocking points, which take Part 1 back to the owner:
   - **B-b:** a nested repo or submodule that existed before the switch keeps a git dir the rebuild didn't make, and
     Codex's own git runs it as the owner when a session opens there, whatever file is rendered;
   - **B-c:** in an untrusted folder the user's `approval_policy` applies too, so making the user's default read-only
     isn't enough, and requiring more changes the owner's Codex on every folder of the machine.

   Asked of the owner (12-08), the default meanwhile A:
   - **A:** keep the refusal;
   - **B:** scan each nested git dir and accept it per path, then trust each nested folder with `--trust`;
   - **C:** accept per path as in B, and require the machine's Codex default to be read-only with `approval_policy =
     never`.

   Until the answer, Part 1 isn't built and the switch refuses those folders as before. Also from that review:
   - Claude worktree drops leave Codex's file (S-1);
   - `write_session_files` isn't built for per-folder errors (S-2);
   - slice 6's marks for a project's install are to mark that project alone (S-3);
   - a folder that inherits trust and has no file runs `:workspace` (S-4).

   **Part 2 built 12-08.**
   - `installs()` walks the projects last. An install there that a machine-wide finder already reached stays the
     machine's; one only the project walk finds carries `project`. A project whose folders can't be listed is an entry
     of its own (`project`, `why`), so the listing still answers.
   - `fence_targets`, `fence_gaps` and `git_broker.fence_check_gaps` take a project and keep the machine's installs
     and that project's. `not_ready(project)` passes it; doctor's machine row and `git-broker checks` keep every one.
   - **The review's B-a, an older bug fixed with it:** `git-broker checks` never runs a project's own install as the
     owner (`conformance.run` runs the binary unsandboxed). A project install counts only by a digest a machine copy
     already passed; otherwise it refuses that project alone, saying to remove it or install the same version
     machine-wide.
6. **The rollout scan, the alert and the marks** (5c, item 4's alert), and 5b's user MCP check.
   **Slice 6, as planned (12-08), revised after its blind design review.**
   - **Scope.** Everything here holds for a project whose switch state isn't OFF.
   - **What runs when none is switched on.** The new job and the rollout scan return before they list a Codex home or
     open any file. They never open `auth.json`, or anything outside `sessions/` and `archived_sessions/`.
   - **How rollouts are opened.** A rollout is opened with no-follow, as a regular file only, inside its home.
   - **Times.** Every time is compared as an aware datetime:
     - rollouts are UTC with `Z`;
     - switch records carry an offset;
     - git_fence's `at` is local and naive, and is read as local.
   - **Merges.** Three, in order: 6a, 6b, 6c.

   **6a. The marks and their readers.**
   - **The store** is `<state>/git-broker/<project>/marks.json` (`bin/git_marks.py`), platform state that no sandboxed
     project can write. Writes are atomic under a flock.
     - A mark is `{kind, key, at, why, open, ended, known}`. The `key` names the cause, so one cause marked again is
       one mark:
       - a Codex session, by its rollout's device and inode plus its session id;
       - a binary's digest;
       - a source;
       - a finding's id.
     - `open` says the cause may still be acting: a session's turn under way, or a process still running. `ended` is
       when it stopped. `known` is the finding ids of the last git_fence scan before the mark.
     - A store that can't be read reads as one mark of kind `unreadable`. Only a store that reads again clears it.
   - **A clean scan, for a mark** (review S6): a git_fence scan of the project that started after the mark's `ended`
     (else its `at`), with no finding outside the mark's `known`. A standing harmless finding, such as a nested repo
     kept under B-b, doesn't hold a mark forever. A new finding does.
   - **The kinds, and what clears each** (review B3, B4):
     - `access`, `rollout`, `shape`: a session's turn faulted (6b). The session's next turn that faults moves
       `ended` on. Each needs the session's turn over (`open` false: its turn-complete event, the session's next
       `turn_context`, or its rollout untouched for 60 minutes), then a clean scan.
     - `no-pass`: a turn, or a running Codex process, whose binary has no `git-fence` pass (6b, 6c). For a process it
       needs the process gone, which the installs job sees; then a clean scan.
     - `install`: a Codex found after the switch with no pass (6c). It needs the project's gaps empty and a clean
       scan.
     - `finding`: a git_fence finding in the project that isn't in the baseline taken by the first scan after its
       switch record was written (review B3). It clears when a scan no longer has that finding.
     - `listing`: an enumeration of installs or processes, a Codex home's listing, or a rollout's read that couldn't
       answer. It clears when the same source answers again: the cursors kept their place, so nothing goes unjudged.
       A rollout that can't be read and is then gone, and a `turn_context` line over `TURN_LINE_MAX`, can never be
       judged. Each is a `rollout` mark instead (review B4).
   - **OFF.** When a project is OFF, its `install`, `listing` and process `no-pass` marks are dropped by the next job
     run (review S6). The turn and finding marks stay until a clean scan, since git_fence scans every sandboxed
     project.
   - **Where the clearing runs.** The clearing runs in `git_fence.py --apply` (every 15 minutes) after its scan. A
     clearing is logged, never silent. `brunna git-broker marks [<project>]` shows the marks, and nothing else clears
     them.
   - **The readers.**
     - `runtime_codex.unconfined(project, state)` gives the marks' reason for a rebuilt project, so its sessions
       aren't confined.
     - The broker's `land` refuses while any mark stands.
     - Doctor's per-project row says the marks, through `unconfined`.
   - **Not readers** (review S9):
     - The owner's push and the queued `serve` run the owner's git only in the platform's `remote.git`, after
       bundling as the project.
     - `restore` moves the current git dir aside (`rebuilt-…`) and puts back the one kept from before the switch.
     - None of them reads the marked git dir as the owner. A mark only says so in their output.
   - **The alert** is one `alert.once` per project, under the key `git-broker-mark:<project>`, holding every standing
     mark, with ids `kind:key`, from the store (review S7). An unlisted key already goes to the owner. Its cost: each
     new session that faults is a new alert. Ordinary Codex use in `~/workspace` or `~` under `workspace-write` alerts
     once per such session.

   **6b. Turn-driven writers.**
   - **The bound for each project** (review B1): the time `begin` stamps on the rebuilding record (`at`, now written
     there too) and keeps in the rebuilt one. Every state but OFF has it. With no record (switched on in the registry,
     never rebuilt) there is no bound and nothing to judge: no git dir of the platform's exists yet.
   - **One function** judges a turn's effective access: `runtime_codex.git_reach(tc, project, roots, gits, fence)`
     (review B2, S4).
     - Its inputs:
       - `tc` is the whole `turn_context`, its `sandbox_policy` included;
       - `gits` are each root's `.git` and the git dirs the broker recorded (`repos.json`);
       - `fence` is the deny entries of the project's newest fenced workspace text, per root, so they have a value for
         a turn above the project or in a nested repo;
       - the roots are a parameter, so Part 1's accepted folders join later.
     - **It faults:**
       - `danger-full-access`, an external sandbox, or a `sandbox_policy` it doesn't know;
       - a turn with no permission profile, or one whose entries can't be read;
       - a git dir that no entry covers, unless `sandbox_policy` is `read-only`;
       - the most specific entry over a git dir, or over anything inside one, granting `write`;
       - a `write` entry at, above or inside a root that lacks any of `fence`'s entries for that root;
       - for a turn whose cwd is inside a root, a `write` entry outside the roots and the platform folder;
       - a special entry other than `:root` read, `:tmpdir` and `:slash_tmp` (judged as the temp folders, which never
         hold a root), `:minimal` and `:workspace` (the cwd written).
   - **The alert at the hook.** `confinement()` first reads the hook's turn and calls `git_reach`, before
     `proxy_unrecorded`, `unconfined`, the static check and the version. A fault marks `access` (`open`, keyed by
     session). A pre-switch turn marks too.
   - **The rollout scan** (`runtime_codex.scan_rollouts()`), run by the new platform job `brunna/codex-rollouts`
     every 15 minutes and by `git-broker rebuild` before its finish.
     - **The homes** (review S1): `codex_homes()` plus the shell's `CODEX_HOME` (`_shell_env()`). A shell that doesn't
       answer marks `listing`. Doctor names the residual: a `CODEX_HOME` set for one command only.
     - **The files:** `sessions/**/rollout-*.jsonl` and `archived_sessions/rollout-*.jsonl`, opened only when
       modified after the earliest bound.
     - **The cursor** is per file, keyed by device and inode (review S2), so archiving moves nothing. It holds:
       - the offset;
       - the open turn (its `turn_context`'s project, cwd and turn id; review S3);
       - the bounds it was read under.
       A partial last line isn't consumed. A shorter file is read from the start. When a project's bound appears or
       moves, files are re-read from the start for that project alone (review B1).
     - **Judged per line:**
       - **`session_meta`:** its `cli_version`. A version whose installed binaries don't all have a `git-fence` and
         `git-fence-turn` pass marks `no-pass` for every switched-on project the session's turns reach (review B5).
       - **`turn_context`:** after the project's bound (no timestamp: judged), `git_reach` for each switched-on
         project. A fault marks `rollout`. A turn with its cwd in a project opens that turn's shape watch.
       - **`response_item` calls in an open watched turn:** a tool outside the set `git-fence-turn` recorded as
         offered, or a model whose slug isn't the bundled catalog's (recorded with the pass), marks `shape`. An MCP
         call that produced output marks `shape` too (review S8; M29 and M34 below: one that asks is refused without
         output). The platform's own `brunna` server is left out.
       - **The turn's end:** a turn-complete event, or the next `turn_context`, sets `open` false and `ended` on that
         session's marks.
     - **Costs, stated:**
       - a model served only by the remote catalog marks every turn that uses it (N3);
       - one rollout that can't be read holds every switched-on project's sessions until it reads.

   **6c. Machine-driven writers.**
   - **The `codex-installs` job** (`brunna/codex-installs`, hourly):
     - with none switched on it only drops OFF projects' kinds;
     - `installs()` failing marks `listing`;
     - a target of `fence_targets("codex", project)` with no pass marks `install`, keyed by digest: a machine install
       marks every switched-on project, a project's own marks that project alone (S-3);
     - `codex_processes()`: only a hit by location or signature with a digest that has no pass marks `no-pass` (open),
       on every switched-on project (review S5). Name, unresolvable and unreadable-signature hits are listed in doctor,
       never marked. A process mark whose digest no longer runs is closed. A listing that fails marks `listing`.
   - **`update-runtimes`** runs `git_rebuild.checks_command(["codex"])` after its own work while any project is
     switched on (machine installs only).
   - **5b's user MCP check.** M34 (12-08, 0.172.0, stand-in, scratch home, `approval_policy = "never"`, a code-mode
     `exec` calling the server's tool):
     - a tool with no annotations runs only under `approve`; unset, `auto`, `prompt` and `writes` are refused ("MCP
       tool call requires approval, but approval policy is never");
     - a tool that declares itself read-only (`readOnlyHint`) runs under unset, `auto`, `writes` and `approve`; only
       `prompt` refuses it. The hint is the server's own word, and the server runs outside the sandbox.
     So in `config_problems`, every user MCP server but the platform's own needs `default_tools_approval_mode =
     "prompt"`, and no tool set otherwise, in every layer and profile. Any other server refuses the switch. Its cost:
     each server the owner keeps needs that line. `unconfined(project)` reads this part too, so a server added after
     the switch holds the sessions (review S8). This machine's config has only the platform's.
   - **Doctor**, per switched-on project:
     - `config_problems`;
     - the marks;
     - the age of the last rollout scan and enumeration (older than an hour is red);
     - the residual processes above.

   **Tests:**
   - **The store and readers:**
     - keyed marks;
     - an unreadable store;
     - the clean-scan rule with `known` and `ended`;
     - an open mark never cleared;
     - `install`'s gaps;
     - `listing` by its source;
     - `finding` against the baseline;
     - OFF dropping its kinds;
     - `unconfined` and `land` refusing, push and restore saying only;
     - one alert per project.
   - **`git_reach`:**
     - each fault above, the sandbox policies and special entries included;
     - a clean fenced turn passing;
     - a turn above the project judged with `fence`.
   - **The scan:**
     - none switched on: no home listed and no file opened (an `open` spy);
     - a link named `rollout-*.jsonl` to `auth.json` not read (N4);
     - the cursor: a partial line, truncation, archiving (same inode), a moved bound re-read;
     - the rebuilding state judged;
     - a turn's shape across two ticks;
     - `session_meta`'s version without a pass;
     - an unreadable home or file, and one then gone;
     - an overlong `turn_context`;
     - an MCP call with and without output;
     - the turn's end closing a mark.
   - **The installs job:**
     - a machine and a project install;
     - processes by each hit kind;
     - a process gone closing its mark;
     - a failed listing.
   - **The MCP check:** each mode in a user, profile and managed layer, and the platform's server left out.

   **The second blind design review (12-08)** found five blocking points and seven should-fix. These change the plan
   above, and they win where its text says otherwise.
   - **A finding is its id and its content (B1).** git_fence gives each config, hook, attributes, link and pointer
     finding a `sha`: the sha256 of the value, body or target it read. `known`, the baseline and `finding` marks
     compare `(id, sha)`. A rewritten value under a standing id is then a new finding.
   - **A partial scan clears nothing (B2).** A scan with any `incomplete` finding, or an `unreadable` one at or above a
     git dir of the project, clears no mark. A `finding` mark clears only from a complete scan.
   - **The rebuild takes the baseline itself (B3).** After the swap, under its lock and before `finish`, the rebuild runs
     `git_fence.scan(only=project)` and stores the result as `finding-baseline.json` beside the record. No other scan
     sets it. A project with no baseline (a record from before this) has every finding marked once, and they clear as
     the scans find them gone.
   - **A version is passed only when shown passed (B4).** A turn's version is passed when at least one binary of it
     passed and every installed one did. A missing or unreadable `cli_version` marks `no-pass`. That `cli_version` is
     the version that created the thread, which a resumed thread keeps (runtime_codex.py: session_version).
   - **MCP calls, measured (B5, M34b).** In code mode the rollout has the `exec` call and its output as
     `custom_tool_call` lines. The nested MCP call shows as an `event_msg` `item_completed` whose `item` is
     `{type: "McpToolCall", server, tool, status, result}`.
     - The scan marks `shape` for each completed `McpToolCall` of a server other than the platform's, in any session
       on the machine, whatever its cwd: such a server runs with the owner's authority.
     - The rollout job also runs `config_problems`' MCP and trust part each tick. A problem appearing after the switch
       marks `listing` (key `config`), which clears when the problem is gone.
     - `git-fence-turn` gains `offered` and `slugs` in its digest-keyed result. A pass recorded without them makes
       every watched turn mark `shape` until `brunna git-broker checks codex` runs again.
     - Costs: any use of a third-party MCP server on the machine marks every switched-on project, and so does a turn
       anywhere under `danger-full-access` or an external sandbox.
   - **The cursor (S6)** also keeps the session id, `cli_version` and the file's birth time, and is read from the
     start when any of them differs.
   - **A turn's end (S7).** `open` goes false only when the turn ended (`task_complete` or `turn_aborted` with its
     `turn_id`, or the session's next `turn_context`) and no Codex process of that session runs. A turn whose end
     never shows stays open until its session's process is gone, as the installs job sees it.
   - **The bound moves after the reading (S8).** `git-broker rebuild` runs the rollout scan before `begin`, so the
     bound only moves past what has been read. It runs it again before `finish`.
   - **An unreadable record (S9)** marks `listing` (key `switch-record`), as built.
   - **Costs (S11).** The scan runs the owner's login shells (`_shell_env`) once per tick.
   - **A linked `sessions/` (S12)** is followed once, by the check `_session_meta` uses. Any other link marks `listing`.
   - **N1, N2.** The end events are named as above. A project that is OFF and no longer sandboxed drops all its marks
     at the next git_fence run: no scan will ever clear them, and nothing serves it.

   **The third blind design review (12-08)** found two blocking points, both in the fingerprint, and eight should-fix.
   These win where the text above says otherwise.
   - **Every value of a key (B1).** A config finding's fingerprint covers every value of its key in the file, in
     order. git uses the last value, and a scan keeps one finding per id, so a second `core.fsmonitor` is a new
     finding.
   - **What can't be read is partial (B2, S9).** A hook, a rebase todo, an alternates file, a commondir or a link that
     can't be read is also an `unreadable` finding, and so is any folder that can't be listed. Any of them makes the
     scan partial, and a partial scan clears nothing.
   - **Full bytes (S3).** Fingerprints are over the full bytes read, never the shortened text shown, and
     `rebase-exec` has one too. `index` is a count and `legacy` a name, so they have no content to compare.
   - **The bound (S4).** When a bound moves, the lines past a file's offset are judged against the older bound as
     well. One lock (`.state/git-broker/rollout-scan.lock`) guards the cursors, held by the job and by the rebuild's
     scans.
   - **Drops say so (S5).** Marks dropped because a project is OFF and no longer sandboxed raise a fresh alert to the
     owner, naming them. It is not a recovery.
   - **A turn's end (S6).** A turn closes on its end event once the session's thread is idle: no newer `turn_context`
     comes, and nothing is written to the rollout for 15 minutes. The daemon serves many threads and stays up, so a
     process can't stand for a session.
   - **Residuals (S7), said in doctor:**
     - a thread resumed by another binary keeps its creating `cli_version`, and only the installs job's process
       snapshot sees the running binary;
     - `codex exec --ephemeral` writes no rollout, so neither its turns nor its MCP calls are seen.
   - **MCP in direct mode (S8), measured (M34b, 0.172.0, the stand-in):** a direct mode offers MCP tools behind
     `tool_search`. A `function_call` with `namespace: "mcp__t"` and `name: "word"` ran the tool, and the rollout
     recorded the same `item_completed` `McpToolCall` item as code mode. So the one rule covers both modes.
   - **The baseline (S10).** Every rebuild takes it again, and that is the way to accept a standing harmless finding:
     the owner rebuilds after looking. When the baseline scan was partial, the rebuild says so (N12).
   - **N11.** A git dir that no entry covers stays a fault. A profile without `:root` read is no shape a Codex turn
     shows on its own, so such a turn isn't one the checks drove.

   **6b as built (12-08).** Three measurements on 0.172.0, each with a scratch Codex home and the stand-in endpoint,
   decided the details.
   - **M35, plain turns.** Five plain turns in a folder outside every project: the two `--sandbox` flags, the
     untrusted default, a trusted folder, and `:workspace`. Each recorded only `special:root`, `:slash_tmp` and
     `:tmpdir` beside the folder's own entries, and `git_reach` returned nothing for all five. So ordinary Codex use
     elsewhere marks no project.
   - **M36, refused MCP calls.** A call refused by the approval mode records `status: "failed"`, no `result`, and the
     error "MCP tool call requires approval, but approval policy is never". A call that ran records
     `status: "completed"` with its result, in both modes. The scan marks every `McpToolCall` of another server except
     that exact refusal, so a reworded refusal marks too.
   - **M37, the offered tools.** A code-mode model's request (responses-lite) carries no `tools`, and its rollout's
     `world_state.top_level_tools` lists them as `namespace.name`. A direct model's request lists them. So
     `git-fence-turn` runs each bundled model once under the rendered profile, about 20 s in all, and records the
     names in its digest result. A call and an offered tool are named alike (`runtime_codex.call_name`,
     `offered_names`), and a call the check's own runs made outside the recorded names is an error.

   Where each part runs, and what it does:
   - **The scan.** It is `runtime_codex.scan_turns`, run by `brunna git-broker turns` (job `brunna/codex-rollouts`),
     which calls each runtime's `scan_turns` through `runtime_ports`.
   - **The rebuild** judges the turns before `begin` and before `finish`, and refuses when that can't be done.
   - **The hook's alert** (`turn_reach`) comes first in `confinement()`. It and the scan key a session's marks alike,
     by the rollout's device and inode and the session id, so the scan closes what the hook opened.
   - **What closes a session's marks.** Each of these closes them:
     - its turn's end event, once the rollout has been idle for 15 minutes;
     - its rollout gone;
     - with no end event, the rollout idle for 24 hours (`TURN_STALE_S`). A crashed session writes nothing more, and
       the clean scan after that is still needed.
   - **Listing marks** clear when their source answers again: the shell, a home, a file, a link gone, or a project's
     policy.
   - **The residual.** A session resumed from a version no longer installed has no installed binary of that version,
     so it marks `no-pass`.
   - **What the code review changed (12-08).**
     - A turn's verdict is kept for every project, judged or not. It is marked once a line of the turn falls after
       that project's bound. So a re-read caused by another project's bound keeps the open turn's watch, and a turn
       that began before a bound and runs on past it is still judged.
     - A rollout with no session id is keyed by its device and inode. Its marks close under that same key.
     - Content the scan doesn't expect makes that one file a `listing` problem. The scan still finishes the others.
     - While the shell doesn't answer, no rollout counts as gone.
     - A gone rollout closes its session's marks in every switched-on project, including one whose policy can't be
       computed then.

   **6c as built (12-08).**
   - **The installs job** is `runtime_codex.scan_installs`, run by `brunna git-broker installs` (job
     `brunna/codex-installs`, hourly). The command reaches each runtime's `scan_installs` through `runtime_ports`.
     - First it runs `checks_command` for the binaries that lack a pass (S-6). The fence checks need no login and make
       no model call. A project's own install is never run as the owner.
     - Then any binary still with a gap marks `install`. This covers a pass made on older code: a merge that changes
       the fence's code (the digest covers the adapter, `policy.py` and the render) holds the switched-on projects
       until the checks run again, which this job does within the hour.
     - A running Codex hit by location or signature whose digest has no pass marks `no-pass`, open, keyed
       `process:<digest>`. It closes once that key no longer runs. Name, package, unresolvable and unreadable-signature
       hits are kept in `installs-scan.json` for doctor.
     - A project's own folders that can't be listed hold that project alone (`listing`, key `installs:<project>`).
   - **`update-runtimes`** runs `checks_command` for the runtimes it uses after its own work, while any project is
     switched on.
   - **The MCP check** is `_mcp_problems`, inside `config_problems`, for every layer and profile.
     - **The platform's own server** is the one named as the CLI that runs `<cli> mcp`. A server with the platform's
       name that runs something else is judged like any other.
     - **A disabled server** (`enabled = false`) is left out.
     - **Tools:** a tool entry without `approval_mode` takes the default.
     - **`unconfined`** reads `mcp_problems()` for a rebuilt project.
     - **The rollout scan** runs the project's whole `config_problems` each tick (`project_config_problems`: its
       folders and its rendered ones) and marks `listing` under the key `config` until it reads clean.
   - **What the code review changed (12-08).**
     - While any process is seen only as a residual hit, no `process:` mark closes: a binary replaced while it ran
       reads as unresolvable, and a signature read that timed out as unreadable, so either may be the marked one.
     - The config is read in the shell's `CODEX_HOME` too. The rollout scan asks the shell and records what it
       named, and the hook path and doctor read that record.
     - The platform's own server is compared by where its command resolves: this hub's CLI (its link in
       `~/.local/bin`, or `bin/`), or `bin/py` with the CLI script. A server elsewhere with the platform's name is any
       server.
     - Codex merges the layers, so a server counts as disabled only when every layer and profile that names it
       disables it.
     - A config that isn't UTF-8 is one that can't be read. On the hook path, an error in the check is a reason, never
       a raise.
   - **The third code review (12-08)** reviewed the fixes and found three ways a mark was held too long, none of
     them a turn that escaped. Each is fixed:
     - An ended turn's held verdict no longer reopens its marks. Before, a line after the end could flush it: a turn
       begun and ended before the bound, or a re-read from another project's moved bound.
     - A first read that marked and then failed keeps the session key in the cursor it leaves, so the marks close
       once the file is gone. A turn's `model` that isn't a string is a model the checks didn't drive, never a raise.
     - The platform's own server needs an absolute command (and script) and no `cwd` of its own. A relative path runs
       from wherever Codex starts it.
     - Left as stated: the installs job writes its pid record after its marks. A run that dies between them leaves a
       `process:` mark with no pids, which closes once its process is seen only as a residual hit.
   - **Before `FINISHED` (12-08), checked on this machine.**
     - **A process mark is tied to its pids.** A `process:` key stays open while any pid that produced it still runs,
       however that pid is seen now. Replaced while it ran it is unresolvable, and a timed-out signature read is
       unreadable. Other residual hits hold nothing. Here `ollama` (updated while it ran) and a `grep` stand as
       unresolvable, so a rule holding every mark while any residual hit stands would never have closed one.
     - **`update-runtimes` checks every runtime sessions may use** (`switch_runtimes`), not only those it installs.
       Here it installs `claude` alone, while the user's Codex is on the machine.
     - **Doctor's threshold for the installs job is three hours.** It runs hourly, after checks that may take many
       minutes. The rollout scan's stays one hour.
     - **The live config** answers `mcp_problems() == []`: the platform's own server is recognised where it runs.
     - **What is made inside a root after the switch.** A nested repo is a `nested` finding of git_fence, outside the
       rebuild's baseline, so it marks `finding`. A linked worktree is no finding, since its gitfile leads to the
       repo's admin dir. But a Codex session started in it has no rendered file, so the hook doesn't confine it, and
       its turns are judged by `turn_reach` and the rollout scan, which mark the project when a turn could write its
       git.
   - **Doctor** (`doctor_git_marks`, then each runtime's `broker_doctor`):
     - each switched-on project's marks;
     - its Codex config problems;
     - a rollout scan or installs enumeration older than an hour, said in red with `brunna run <job>`;
     - the processes kept only for doctor;
     - the residuals no scan sees.

7. The rules text, `runtime-codex.md`, `direction.md`, then `FINISHED`.

   **7 as built (12-08).**
   - **The rules text** was already built with step 4 (`runtime_codex.rules_note`): reads in place, writes to the
     broker or `brunna git …`, uv through `brunna cap-run --cap uv -- uv …`, and nested repos and HEAD names out of
     reach in Codex.
   - **`git_broker.FINISHED` is `True`**, so the rebuild no longer refuses every project.
   - **Doctor's row** for a switched-on project follows it: ok once rebuilt. Not rebuilt, it is red, since its git
     writes fail until then, and names `brunna git-broker checks`, then the rebuild.
   - **No project is switched on.** Doing so is the owner's: `enforce.git: platform` in the registry entry,
     `brunna git-broker checks`, then `brunna git-broker rebuild <project>`.
   - **Step 6's throwaway project, switched on end to end on this machine, is the first such rebuild.** It is a
     registry entry with a security field, so it waits for the owner.
   - **Nested repos and submodules stay refused** while the owner's question of 12-08 is open (its default, A).
   - **A switched-on project's Codex sessions stay unconfined** while no turn records the proxy
     (`TURN_SHOWS_PROXY = False`, the owner's decision 4). Its Claude Code sessions, services and jobs are fenced.

### Owner-run push, built first (11-15)

**What.** `brunna push <project> [<branch>] [--yes]` (`bin/git_remote.py`), run by the owner in a terminal. It pushes
one branch of a sandboxed project to the registry's `paths.origin` with the owner's git and credentials, and never runs
git in the project's repo. It works today for every sandboxed project, switched on (`enforce.git: platform`) or not.

**Why first (the owner, 11-15).** A sandboxed project can't reach the owner's credentials, so its pushes are already
the owner's, by hand, in the project's repo. That runs the owner's git over a `.git` the project can write: its hooks,
`core.fsmonitor`, `core.sshCommand`, `credential.helper`, filters. That is project-planted code run as the owner
outside every sandbox, today, on every push. The push half of slice d fixes that without slices a and b. A session's
push over the broker socket still needs them and is not part of this.

**How** (each step is the slice d mechanism, run by the owner instead of the broker service):
1. The project must be sandboxed (`isolation.sandboxed`; a project in `service_sandbox_exempt` is refused, since its
   jobs run unsandboxed). The remote is `paths.origin`, an owner-only field, and it is the only URL contacted. Refused:
   none, `(native)`, `ext::` / `fd::`, a local spelling that isn't an absolute path (relative, `file://host/…`), and a
   local path, as named or resolved, in a folder a sandboxed project writes or in a temp area (every sandboxed
   project's processes can write those: `/tmp`, `/var/tmp`, `/private/tmp`, `/private/var/folders`, `/dev/shm`, the
   temp folder of the run).
2. The branch is bundled as the project: `project-git-job.py bundle-branch` through `project_git.job`, sandboxed. Every
   job's environment is built (`project_git.job_env`: `isolation.kept_env`, as `run_as_project`), never the caller's:
   the owner's terminal may hold tokens, and `git status` in the job runs the repo's fsmonitor. The job runs the real
   git by the absolute path `project_git` resolved, since sandboxed-run puts the platform's wrapper first on PATH for
   a switched-on project and the wrapper refuses `bundle` (this holds for every op: bundle-head, bundle-unpushed,
   memory-sync). It
   leaves out what the remote's tips reach, the ones the project has (a bundle's prerequisites must exist on both sides).
   Its stdout lands in a file under `hubconf.private_tmp()`. When the remote already has every commit (a new branch at
   a known commit, say), the job prints only the branch's commit id, and the push goes on only if the owned repo has
   that commit.
3. The owner's git runs only in `<state>/git-broker/<project>/remote.git`. That repo is made with
   `init --bare --template=`, its config is written by the platform, and it is named with `--git-dir` every time
   (`safe.bareRepository=explicit` holds). Its cwd is that folder. Its environment is built from scratch: the owner's
   HOME, PATH, global config, ssh agent and proxies, and nothing else. In order:
   - `ls-remote --symref` gives the default branch;
   - a fetch of the default branch and the pushed branch runs with hooks off, no submodules, no tags and fsck on;
   - the bundle goes into a staging bare repo that borrows the owned repo's objects (no checks there), and from there
     into the owned repo over `file://`, with `transfer.fsckObjects`. A fetch of a bundle checks objects only on newer git; a fetch
     over a transport does on every git. A `.git` tree entry is refused there (`hasDotgit`).
4. **The policy:**
   - fast-forward only, with no force of any kind;
   - no tags, no deletes, no refspecs, one branch per call;
   - **the default branch is allowed here** (slice d refuses it for sessions). The owner runs this and sees every
     commit first;
   - the default branch is the remote's `HEAD` (`ls-remote --symref`). When that can't be told, as with an empty
     remote, the push is refused, so a repo's first push is not this command's;
   - `.github/**`: the pushed commit's `.github` entry (mode and object) is compared with the remote default branch
     tip's. If it differs, the push is refused unless the registry has `enforce.git_ci: true` (owner-only, needs
     `enforce.sandbox`). With the allowance it is still listed first. The base differs from slice d's (the
     destination's current commit, or the merge base for a new branch) because GitHub runs the workflows of the pushed
     commit's own tree, and the default branch's are the ones the owner has already accepted.
     **What the gate doesn't stop:** workflows that already exist run on the pushed code, and the code they run
     (scripts, test suites, build files) has no gate; nor do other forges' CI files (`.gitlab-ci.yml`,
     `.circleci/`, `Jenkinsfile` and the like). It keeps a push from changing which workflows run with the repo's
     secrets, not what those workflows execute.
5. **What the owner sees:**
   - the range;
   - each commit's short sha, author name and email, and subject;
   - the changed paths;
   - `.github/` flagged;
   - author emails absent from the remote default branch's last 500 commits, flagged (the registry has no field for a
     project's usual or anonymous email).

   Control characters in anything the project wrote are shown as escapes. The command then asks y/N. `--yes` skips
   that; with no terminal and no `--yes` it refuses.
6. `push --no-verify --no-follow-tags --recurse-submodules=no --force-with-lease=refs/heads/<branch>:<old> --
   <origin> <sha>:refs/heads/<branch>` runs from the owned repo, pushing the exact sha shown. The lease pins the push to
   the remote's ref as shown (empty for a new branch): if it moved while the owner read, even backwards, the push is
   refused. It forces nothing, since `<old>..<sha>` was checked as a fast-forward. The project's repo is never written, and its `origin/<branch>` moves on its
   own next fetch. Slice d's step 4 (P1 updates the remote-tracking ref) waits for the broker.
7. No bus event type fits a push, and `merge.done` would trigger event jobs. Each push is a line in
   `<state>/git-broker/<project>/pushes.jsonl`.

**What differs from slice d's session push:**
- the owner starts it, so there is no socket, no nonce, no P1, and no service;
- the default branch is allowed;
- `--force-with-lease` only pins what was shown; nothing the owner names is forced;
- the remote-tracking ref isn't updated;
- the first push of an empty remote isn't covered.

When slice d lands, sessions push their own non-default branches through the broker, and this command stays the
owner's way to push the default branch.

**Tests** (`tests/test_git_remote.py`):
- the remote is a bare repo in the test's temp folder, plus a `git http-backend` behind basic auth on 127.0.0.1 with a
  recording credential helper in the owner's temp global config. Plain http: TLS is git's own, checked by hand
  against a real remote;
- every refusal is tested against a plain-git control that pushes the same thing;
- every owner-side git call is recorded at its one start point, and each one names an owned repo with `--git-dir`,
  from outside the workspace;
- a canary planted in the project's `.git` never runs, with the control that the owner's git in the workspace runs it;
- a token in the owner's environment never reaches the job's fsmonitor through the real `sandboxed-run`, with the
  control that the caller's environment passed through hands it over;
- a remote rewound while the owner reads refuses the push, with the control that a push without the lease lands the
  commit never shown;
- a switched-on project's job bundles through the real `sandboxed-run` (macOS), with the control that the wrapper
  refuses `bundle`;
- local origins: relative, `file://host/…`, temp areas, a project's folder through a link or `file://`, each refused,
  with plain-git controls;
- on macOS, the project's job runs under the real Seatbelt profile, with and without the git-dir fence;
- one end-to-end run types `brunna push` in a throwaway instance: the registry entry read through its index and the
  job through the real `sandboxed-run` (Seatbelt on macOS, Landlock in `bin/linux-test`).

### Platform push supersedes slice d's session push (11-15)

The owner's principle (11-15): no person runs `git push`; a project's agent says "push" and the platform does it.
`platform-push.md` designs that for sandboxed projects. Nothing above is deleted; where they differ, that doc holds for
pushing:
- **Superseded:** slice d's push mechanism over the session socket (the socket's `push`, "the project's own
  non-default branches" as a fixed rule, `--force-with-lease` there, P1 updating the remote-tracking ref after a push).
  A push is a request a session writes into its project's session request folder (`<push_dir>/<project>/`, writable
  only from that project's session sandboxes, never from its services, jobs or platform-settings runs), taken in by
  `hubbus dispatch`, and run by a detached worker through `git_remote.py`'s pipeline (this section's "Owner-run push")
  with automatic checks in place of the owner's look.
- **Kept:** r3 question 2's "sessions only", now enforced by that folder (`platform-push.md` r1, S4; the first version
  of this section said it was dropped, which was wrong). No tags, `.github/**` only with `enforce.git_ci`, and no
  signing stand too.
- **Revisited:** "the project's own non-default branches" becomes the owner's per-project field
  `enforce.git_push.branches: none | others | all` (`others` is the old rule). Slice d's `validate_enforce` refusal of
  `push_on_merge` with `enforce.git: platform` is dropped: in a sandboxed project `push_on_merge` only files a request,
  which the owner's field decides.
- **What the broker still gives:** the fence (the owner's unsandboxed git, editors and agent tools safe in a project's
  repo), commits and config through the platform, brunna's own git flows (step 5), and sessions' network reads
  (fetch, pull, clone, other URLs). The session socket could later carry push requests for a synchronous answer.

**Order of work, revised (11-15):**
1. Platform push (`platform-push.md` section 9). It needs nothing from slices b–d.
2. Slices b and c, then slice d without its push half.
3. Steps 3–8 as before; step 5's `merge-branch` push is a platform push request.
