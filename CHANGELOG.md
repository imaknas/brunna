# Changelog

What changed in each version, generated from the commit messages (git cliff) when it is tagged; only new features,
fixes, speed-ups and reverts are listed.

## v0.28.0 (2026-12-13)

### Security

- **sandbox:** A sandboxed project can no longer swap one of its writable folders for a link elsewhere

### New

- **services:** A consumes or callers change taken up by the sessions already open
- **rules:** A session with brunna mcp uses a service's MCP tools
- **codex:** A Codex session's status and last reply, read from its rollout
- **codex:** A Codex session is told of letters at its turns too, as measured on 0.172
- **codex:** A strict schema is sent with --output-schema once the version's check passed
- **codex:** Render a sandboxed project's Codex session profile, and check what loads before serving one
- **codex:** Wake a Codex session through its daemon, taking back a message queued as its thread unloaded
- **mailbox:** A fork runs on its session's own runtime, and only a session its hooks recorded in an unsandboxed recipient project is forked
- **codex:** Fork a Codex session in the background for a reply, bound to the folder it began in, with no shell
- **git-broker:** Composed operations' protocol, with switch, checkout, reset and restore
- **git-broker:** Merge, rebase, cherry-pick and revert composed, with git's own stop state
- **git-broker:** Stash, apply, am, rm and mv composed
- **git-broker:** Pull, fetch and clone from a path, init, worktrees, and the by-name ref and index writers
- **git-broker:** The composed operations' messages in zh-Hant, and their goldens
- **git-broker:** Slice c, the rebuild of a switched-on project's repos and its restore
- **tests:** Retry a failed test once alone, count the flaky ones, and run whole-repo rules at commit
- **rename:** A service project's runtime folder, labels and references move with it
- **backup:** A project's declared secrets in its own folders are backed up
- **mcp:** Brunna mcp and its relay serve both protocol eras
- **worktrees:** A sandboxed project's worktree outside its folder is said, not silent
- **services:** Service check names a server silent to server/discover
- **git-broker:** Slice d, the network reads through the owned repo and the fetch profile
- **mcp:** Long service calls as MCP tasks, at both sides of brunna mcp
- **test-runner:** Export into the run's own object folder, and take the staged index on stdin
- **test-runner:** Its own git past the platform's wrapper, and the project its caller means
- **git-broker:** Step 3 slice 1, the platform's commit checks through a compiled hook forwarder
- **commits:** A title in the platform's repo says what the change does, not the work's bookkeeping
- **git-broker:** A project's own commit hooks run in its sandbox, after which the platform's checks read the result
- **session-hosts:** The port for apps that run the agents' terminals
- **session-hosts:** Herdr's panes counted per project on the status page, glance and surface
- **session-hosts:** Agent panes matched to the sessions the platform recorded, checked from the process table
- **git-broker:** Hook tools stage their fixes into the commit's in-flight index while its pre-commit hook runs
- **git-broker:** A hook tool's revert puts the in-flight index and the worktree back, and its unsaved hide is refused
- **session-hosts:** Each project's open letters in herdr's sidebar, and herdr's own notice for what newly needs you
- **session-hosts:** A session's pane shows when the platform answers its mail in the background
- **git-broker:** A switched-on project whose attributes select a driver of the owner's git is refused and named in doctor
- **git-broker:** A switched-on project's platform locks, markers and excludes stay out of its git dir
- **git-broker:** A switched-on project's memory notes are committed and synced through the broker
- **git-broker:** A switched-on project's session worktrees are made through the broker
- **git-broker:** A ref guard keeps a switched-on project's default branch and memory branch to the platform
- **git-broker:** Land fast-forwards a switched-on project's default branch once the broker's own checks and the merge tiers pass
- **cap-runner:** Capability jobs run under Landlock on Linux, and capabilities carry a neutral definition
- **runtime-claude:** A switched-on project's sessions are rendered the git fence, with a canary that measures it
- **runtime-claude:** A switched-on project's sessions deny every case spelling of .git and HEAD, with no platform-folder exception
- **policy:** A switched-on project's platform folder is <top>/.brunna/, so none of its sandboxes writes a .git
- **runtime-ports:** A check can hold only switched-on projects' sessions, and switching on refuses while the platform's copy failed one
- **policy:** A switched-on project's uv caches in a root of its own, where its sessions may write .git names
- **policy:** A switched-on project's sessions run uv through the platform's runner, and never write its uv root
- **cap-runner:** The uv capability reaches the network only through the allowlisting proxy, with the session's domains
- **cap-runner:** The uv capability has a neutral definition, and a switched-on project's sessions get no uv wrapper where the runner can't run it
- **git-broker:** Serve the pre-commit framework's clone of a hook repo for a switched-on project
- **codex:** Fence a switched-on project's sessions off every git dir and give them the platform's git and uv
- **conformance:** Check Codex's session git fence per version
- **registry:** A project's switch record overrides its registry entry
- **git-broker:** The rebuild writes the switch record and git-broker off removes it
- Keep a switched-on project's record out of renames, uninstall, new projects and backups
- **landlock:** Bind what a sandboxed project's sessions load read-only in a user and mount namespace on Linux
- **conformance:** Name what the transcript reader skipped when sessions-read fails
- **modules:** Container-vm starts Colima on demand and stops it when idle
- **seatbelt:** Deny every sandboxed project the git broker's sockets, switched on or not
- **git-broker:** Run the broker as a service that follows the registry
- **git-broker:** Switching on needs the broker answering and a recorded pass of every fence check
- **git-broker:** The rebuild moves the old outbox letters and who requests into the platform folder
- **git-broker:** Require a fence pass for every Codex binary on the machine, keyed by its digest
- **git-broker:** Refuse a rebuild while any process may be Codex, after rendering the fenced settings
- **git-broker:** Refuse a rebuild while a user's Codex config could let a session write the project's git dir
- **conformance:** Check that a Codex thread resumed in a new process takes the project's current profile
- **conformance:** Check Codex's patch tool against the git fence in a turn driven by a stand-in model endpoint
- **runtime-codex:** Count a switched-on project's Codex sessions as confined only when rebuilt, fenced and checked by digest
- **runtime-claude:** Install the platform's Claude Code from the vendor's native builds, with no node
- **git-broker:** Mark a switched-on project whose git dir may have been written, and hold its Codex sessions and land until a clean scan
- **git-broker:** Judge Codex turns for switched-on projects at the hook and by a rollout scan, and record what a checked turn is offered
- **git-broker:** Mark switched-on projects for Codex installs and running binaries without a fence pass, and refuse MCP servers a session could call unasked
- **git-broker:** Let the rebuild switch a project onto the git broker, and say in doctor whether a switched-on project is rebuilt
- **runtime-codex:** Install the platform's Codex from the vendor's release package, with no node
- **watchdog:** Stay quiet during a name migration and tell of one left half-done
- **runtimes:** Move a folder's entries in the user-level settings on request
- **units:** A write-only mode for the renderers
- **project-git:** Move a repo's platform folders and refs to the other spelling
- **names:** An inventory of what an instance still finds by the old names, and the migrated stamp
- **project-git:** Let a new-spelling folder that holds only caches give way to the old one
- **names:** Brunna migrate-names moves an instance from before the rename to the new names
- **names:** Migrate-names registers the MCP server again and checks the AppArmor profile
- **hooks:** Refuse pushing the memory branch anywhere but the memory repo
- **doctor:** Report CPU cores that take no work

### Fixed

- **status:** Show the MCP service a project provides; brunna run's note fits every-N jobs
- **services:** The review's points on taking a consumes change up
- **runtime:** A run on the headless token gets it on a pipe, so a project's hook can't read it from the process table
- **runtime:** A lease resumed in a terminal gets the token on a pipe too, and the token check proves ps can see its parent
- **runtime:** A session inside Codex's own sandbox is found when the process table can't be read
- **codex:** The login refresh interval is Codex's own, and what the guard can't see is said
- **codex:** The fork's ports get conformance checks, and doctor, the registry and model pins read them right
- **git-broker:** A failed check puts the worktree back with read-tree --reset -u, and the slice's refusals are tested with their controls
- **git-broker:** A timeout while P2 writes puts back what it wrote before the lock is dropped
- **git-broker:** The owner's opens of a repo's common dir are checked against its record, and the review's other findings
- **git-broker:** The slice's test modules import on their own, and the temp-area refusal says where without naming TMPDIR
- **git-broker:** The rebuild keeps every repo's old git dir, and the review's other findings
- **mcp:** A method brunna mcp doesn't serve is refused, not answered empty
- **tests:** Retry nothing when the tests changed their own folder, and count flaky runs per week
- **merge:** Merge the commit the tests ran on, not the branch's name
- **rename:** The review's findings on moving a service project's runtime
- **tests:** The en golden pass stands aside under bin/run-tests again
- **config:** A removed file's deletion goes into its commit on a retry
- **rename:** Sessions kept at the old path find their folder and their records
- **rename:** The review's findings on moving the agents' records
- **push:** The owned config read with its includes, and a config git can't read fails as such
- **mcp:** The era review's findings, and step 13a recorded as built
- **git-broker:** The review's findings on slice d's network reads
- **mcp:** A cancel before the answer reaches the task, and a cancelled held call frees its slots
- **git-broker:** The code review's findings on step 3 slice 1
- **hubbus:** A notice wakes its session only once it is idle
- **test-runner:** A sandboxed project can no longer record its own test pass
- **test-runner:** A tier can no longer write the relay a sandboxed run reports on
- **git-broker:** A call accepted before a commit began can't run inside it, and a stopped project hook goes with its launcher
- **session-hosts:** A broken host adapter can't stop doctor, and an unchecked host stays off
- **session-hosts:** A slow herdr is checked again instead of switched off, and the socket warning shows while herdr is closed
- **merge:** A worktree changed while its merge waited for another is named, not called a conflict
- **session-hosts:** A pane is matched only through a shell the host's own server started, and never two panes to one session
- **git-broker:** A combined -f no longer gets a forced checkout into a commit's hook, and a call past its window can't install
- **session-hosts:** A closed herdr workspace or pane no longer stops what is shown in the others
- **git-broker:** Which drivers a project uses is asked of git in its repo, every config scope and attributes source included
- **git-broker:** A worktree's platform folder is excluded and rebuildable, and exclude-add loses no update
- **git-broker:** A memory commit holds its worktree, so no call moves its HEAD to another branch mid-commit
- **git-broker:** Two lands at once can't move the default branch backwards, and land's checks fail closed
- **cap-runner:** A Linux capability job refuses a writable folder its sandbox could have swapped for a link
- **cap-runner:** A capability's declared network on macOS is outbound IP only, and rules that can't be computed are a refusal
- **cap-runner:** Linux jobs that declare network connect out over TCP only, and a write root swapped for a link is refused
- **cap-runner:** Capability folders are reached without following a link the project could have made, and stay clear of its policy's denies
- **cap-runner:** The platform's own runs get a private temp folder of their own
- **cap-runner:** A platform run's temp folder is kept in the runner's state beside its request
- **policy:** A switched-on project's platform folder has one spelling, and the owner's lock there follows no link
- **conformance:** A check that holds switched-on projects only is not run, and holds no install back, while none is
- **runtime-claude:** A canary the tool guards by running nothing counts as held, its sibling measuring the rules
- **runtime-claude:** A switched-on project's sessions are denied its uv root whole, so their file tools plant no git dir there
- **hubbus:** Dispatch reads the old outbox only for a project whose git goes through the platform
- **runtime-claude:** A missing uv wrapper is said by the settings report, and the canary writes into the uv root under other spellings
- **scheduler:** The projects' nightly test runs go one after another instead of all at 04:00
- **git-broker:** Scratch-remove follows no link at PRE_COMMIT_HOME and keeps any repo or worktree inside a hook repo
- **git-network:** The broker's https fetch follows no redirect
- **backup:** A repository restic can't read is said as it is, never taken for a missing one
- **runtime-claude:** A switched-on project's sessions get the platform's git first on PATH and reach the broker's session socket
- **git-allow:** The exact git variables a session's own sandbox sets are dropped, not refused
- **registry:** Refresh runs one at a time and returns only the published index
- **hubconf:** The registry fallback keeps enforce whole and builds no sandbox
- **hubconf:** A process listing that fails is unknown, not empty
- **git-rebuild:** Services start again only from their sandboxed units
- **sandboxed-run:** Build the registry index before refusing a project it hasn't
- **git-rebuild:** A rebuild that leaves services stopped still says what it rebuilt
- **registry:** An index newer code published is not used, and a held lock names its holder
- **hubconf:** A registry folder that can't be listed raises instead of reading as empty
- **git-broker:** Making a repo for an entry read line by line answers with the refusal
- **rename:** A process listing that fails refuses the rename
- **registry:** Check --rebuild knows whether it published, not by a timestamp a second wide
- **codex:** Fence a write place inside the workspace for a worktree's session, and refuse when the registry can't be read
- **conformance:** Run Codex's git-fence check with the broker's sockets in a short folder
- **conformance:** Keep the nightly jobs from running and alerting on checks that hold only switched-on projects
- **codex:** Fail git closed instead of rendering nothing, and refuse switching on while a runtime can't render the fence
- **git-broker:** Restore, connect and runtime lookups leave a switch record's project alone
- **backup:** A restore with --include works again and leaves out switch records
- **registry:** Keep a plain index in format 2 and tighten how switch records are read
- **conformance:** The Codex fence check records its repo through the broker, and doctor's tests keep their own index
- **landlock:** Hold the protected binds wherever the workspace is mounted, pin checkouts, retry a failed probe
- **landlock:** Run a project's processes without binds when its workspace isn't on this machine
- **landlock:** Observe mounts by effect, skip unreachable mount routes, tell init without launchd
- **landlock:** Probe the namespace on a tmpfs of its own and try a nested one from inside for real
- **landlock:** Pin checkouts on any bind, read-only checkouts for services and jobs, restart services whose protected files moved
- **landlock:** Hand on descriptors named with --keep-fd past exec_service's close
- **landlock:** Pin the workspace, inherit binds in nested runs, alert on planted links, steadier service records
- **sessions:** Pass over Claude Code's request route lines
- **git-broker:** Count each runtime by the copy its sessions run and require a pass on the current code
- **codex:** Accept Codex's own read of its arg0 folder in a session turn's settings
- **git-broker:** Find every Codex install a session could run, and keep a fail from being hidden
- **git-broker:** Let the newest result on the current code count, and list Codex installs without walking whole trees
- **conformance:** Stamp each check with the time it ran so a merged old pass never looks newer
- **git-broker:** Render a switched-on project's Codex file whatever is found, and never take a failed lookup as a process gone
- **git-broker:** Judge every definition of a Codex permission profile, globs and case-differing paths as reaching the project
- **git-broker:** Refuse when a folder inside the project can't be looked into for nested repos
- **conformance-claude:** Session-write reports a run that never reached the push request folder as an error, not a fail
- **conformance:** Test Codex's patch tool through links, require a write that lands under the fence, and refuse a bundled tool shape left undriven
- **conformance:** Close the patch check's stand-in endpoint whatever fails after it starts
- **runtime-codex:** Read a project's switch state once per session check and judge doctor's row per installed binary
- **git-broker:** Charge a project's own Codex installs to that project alone and never run them as the owner
- **git-broker:** Never run a binary inside a sandboxed project's folders as the owner and judge doctor's row by the project's own installs
- **git-broker:** Fault exact and pattern writes on a git dir, accept rendered fences below a fenced folder, and clear marks the rebuild's baseline holds
- **codex:** Resolve only absolute entries when judging a turn's settings
- **tests:** Take the folder to return to before os.getcwd is patched in the Codex installs test
- **codex:** Keep a turn's verdict for every project, close marks under the key they were opened with, and hold the projects on rollout content the scan can't judge
- **codex:** Keep a running Codex's mark open while it is seen only as an unresolvable hit, read the shell's Codex home for the config, and tell the platform's MCP server by where it runs
- **codex:** Hold a running Codex's mark by the pids that produced it, check every runtime sessions may use after installing, and give the hourly job three hours before doctor calls it stale
- **codex:** Keep an ended turn's verdict from reopening its marks, close a failed first read's marks under its session key, and trust the platform's MCP server only by an absolute path
- **runtime-codex:** Refuse a Codex package naming the store's files however it spells them, and one listed with no sha256
- **backup:** Group retention by host and tags, and hold it while a name migration is unfinished
- **names:** Migrate-names removes only the other spelling's units and recovers from a stop that can't finish
- **names:** The mod blanks the migration's variables
- **names:** Migrate-names closes or hands on only an fd that is the scheduler's lock
- **units:** A system without loginctl can't tell linger instead of failing init
- **names:** Migrate-names verifies only after the start and runs one at a time
- **names:** The migration journal is written through a temporary file of its own
- **names:** Migrate-names rolls back what its render changed, and refuses agent settings it can't read
- **names:** Migrate-names leaves the units the owner had stopped, and verifies every unit and the watchdog
- **watchdog:** The half-done migration alert names the resume command by its full path
- **names:** Migrate-names --rollback undoes exactly what the forward run journalled
- **names:** The names inventory reads what it used to pass over, and keeps a declined move declined
- **names:** Migrate-names journals each act before it is done, and starts the units the render wrote
- **names:** A fenced project's live folder is never replaced, and unread hooks are named
- **migrate-names:** Roll back only the MCP registrations and user-settings lines the migration changed
- **migrate-names:** Keep the platform stopped when a refused rollback finds a half-undone layout
- **migrate-names:** Make the new settings file from the old one as it is when the step runs
- **migrate-names:** Put the config repo's hooks path back as it was on a rollback
- **migrate-names:** Say on a rollback that records made under the new checkout stay there
- **migrate-names:** Take the config repo's hooks path before the render's init sets it
- **migrate-names:** Leave ambiguous user-settings lines, a global hooks path and --resume alone on a rollback
- **migrate-names:** Undo user-level settings by path with hashes in the journal, and never call a partial rollback done
- **migrate-names:** Finish an interrupted user-settings update, and look again at what a rollback left
- **migrate-names:** Check every runtime's user-level hooks and look at a rollback the way --verify looks at the migration
- **migrate-names:** Judge owner's files against what the owner had, ask about projects' own tool files, and let the preflight pass the platform's running units
- **migrate-names:** Refuse a project's tool file that already names a new path or a file it can't read, and turn back only what the migration rewrote
- **migrate-names:** Put owners' lines back by position, never read a silent service manager as stopped, and turn back a tool file a killed run rewrote
- **claude-code-mod:** Blank migrate-names' crash-test variables like its other test variables
- **migrate-names:** Find a config file's written lines by the journalled hash, and count each crash point once
- **migrate-names:** Keep an owner's edit made between a stop and the resume, and restore the owner's own MCP registration
- **migrate-names:** Bring the files it changes back byte for byte, and keep an MCP registration's environment and secrets out of the journal
- **migrate-names:** Keep an owner's change through a rollback stopped right after turning it back, and move an MCP registration only in a form matched under either checkout path
- **migrate-names:** Refuse what an apply would lose, and never take an unknown hash for its own
- **migrate-names:** Write the old command's wrapper back once its place is empty again
- **user-settings:** Write CRLF only into a file whose every line ends so
- **migrate-names:** Refuse every MCP registration it can't read or check, and journal the look's config writes
- **migrate-names:** Read MCP registrations with a reader of its own that never takes an unreadable file for none
- **migrate-names:** Say the platform stays stopped and how to go on when a step after the stop is refused
- **backup:** Group retention by host and tags only on a migrated instance
- **rename-project:** Re-point origin with --origin and keep the old mirror
- **rename-project:** Replace every origin URL and re-point it after the hub step
- **hooks:** Keep a project's own pre-push under its name and catch the notes pushed under another
- **rename-project:** Move data folders named after the project and say when the registry commit is refused
- **rename-project:** Move a data folder spelled two ways once and say what stays moved when the hub step fails
- **render-project-settings:** Remove what was kept for a project no longer registered once its folder is gone

### Faster

- **tests:** Run the commit gate's rule modules side by side
- **tests:** Test_state_restore builds only its own project
- **push:** The owned repos' config in one read, the CI entries in one ls-tree per side

## v0.27.0 (2026-11-30)

### New

- **rules:** A review by several models goes to The Crucible
- **services:** A new version taken up by the sessions already open

### Fixed

- **services:** A session's server checked and kept at the commit it runs
- **services:** The restart's refusal translated
- **services:** The review's findings on taking a new version up

## v0.26.0 (2026-11-30)

### New

- **hubbus:** Brunna manifest shows a project its own registry entry
- **mcp:** A manifest tool shows the project its own registry entry
- **mcp:** A manifest_update tool changes the project's own registry entry
- **services:** The service manifest contract and its check
- **services:** Install a service, and run it under a stranger's read model
- **services:** Follow release tags, back up state and secrets, check required secrets
- **services:** A project's sessions call the services it consumes through brunna mcp
- **services:** Sandboxed projects call services when named, and serve their own
- **services:** An installed service asks the owner with its own records (experimental)
- **services:** A session runs a service's CLI as its project, through cap-runner when confined
- **services:** Init and check for authors, and a catalog to add by name
- **services:** An installed service's outbound only through the platform's proxy, on macOS
- **llm:** Token counts mean every input token read, with the cached parts apart
- **llm:** A metered provider's requests are held in the spending ledger
- **services:** Withdrawals, three days before a release, follow by notice, the catalog's weekly check
- **data:** The nightly data check asks about big ignored folders inside a workspace
- **rules:** The project rules' procedures are topics an agent reads with brunna rules
- **services:** An installed service's outbound only to its proxy on Linux too
- **rules:** Platform messages that meet an agent at the moment of need name the topic to read
- **mailbox:** Brunna who, which projects likely know about a question
- **rules:** Merging, tests, services, model calls, blocked programs and the registry leave the always-loaded block
- **rules:** Credentials, the mailbox and the owner's tasks leave the always-loaded block
- **services:** A nightly check for another project's MCP server registered directly
- **rules:** Data outside the folder leaves the always-loaded block, the last procedure to
- **services:** Brunna service import, a service's earlier data brought in
- **services:** Service check tries the import on an empty and a tiny folder
- **services:** Service check --import tries a sample of the service's old data

### Fixed

- **hubbus:** Brunna manifest writes shared values out and names every security field
- **mcp:** The manifest tool runs only in its project's folder, and says how a change is sent
- **mcp:** Manifest_update sends only as the folder's project, and as the platform will read it
- **mcp:** No variable name written out in a comment
- **mcp:** A server named to one project serves none in another project's folder
- **mcp:** The refusal names every spelling of the variable that is set
- **contracts:** JSON Schema's $ and const in minischema; the manifest check's review findings
- **services:** The platform's variable prefixes from names, and the temp-name allowance
- **registry:** The platform's own entry is not changed by a manifest.update
- **registry:** A manifest.update under a project's former name writes no second entry
- **services:** A service's folders stay its own, setup leaves nothing running; asking the owner is the caller's
- **services:** Config-check's goldens show the services folder; no variable name in the module text
- **services:** A pin by hand stays a pin, nothing is taken on a stale check, the secrets check reads modes
- **services:** The mod blanks the services' two switches; registry goldens count the new job
- **services:** A confined brunna mcp answers as before, a closed child fails fast, sessions' sandbox decides
- **services:** An uninstalled runtime's session reads as unknown; structured-only results arrive; titles checked
- **services:** A folder in an outbox jams nothing; the grant follows the manifest on update; a removed name stays kept
- **services:** A CLI's output is cut, not its files; its own pool, a time limit, and 3b's runtime rule in an unconfined shell
- **services:** The proxy's sends and headers time out, the whole ClientHello is read, ::/96 refused; Linux unchanged
- **services:** The proxy follows the platform's code; registry goldens count its service
- **services:** Check runs its own proxy and runs in an agent's session; the-crucible listed
- **landlock:** A datagram socket pair is refused too; it could send to any local datagram socket
- **llm:** The Anthropic provider asks for structured output as a format, not a forced tool
- **llm:** The Codex conformance wrapper reads the three-part token tuple, and review fixes
- **services:** Step 8 review fixes: no release-date fallback, keep ends with its withdrawal, notify told once
- **services:** A lifted keep ends for every service, in the withdrawal pass; one failure never stops the job
- **services:** The catalog's check finds a state file to probe on a fresh clone
- **evals:** Eval runs find the checked coding-agent copies, and the old tree is made once
- **data:** Ignored files are grouped and measured by the project's own job
- **data:** Ignored folders are grouped under the folder they sit in
- **data:** Ignored data is grouped by the workspace's top folder
- **data:** Names made again are left out of the walk too, and the header says how the check works
- **rules:** A topic's about line is its first line only, and the handler tool list in the design names rules
- **services:** The review's findings on the connect supervisor
- **rules:** A reattached run names both topics, the old-letters notice names mailbox, the design names owner-tasks alone
- **rules:** The wake notice stays one line, its topic joined as the language joins sentences
- **mailbox:** The review's findings on brunna who
- **rules:** The core keeps a worktree for when several sessions write at once, and e3 finds a model call wherever the code was written
- **rules:** The core says what the moved topics say: the merge note isn't a question, child sessions and services as before, model calls with the platform's credentials
- **mcp:** A client's parallel service calls run in parallel
- **rules:** The core sends an agent adding a credential to the credentials topic, which e3 showed it needs
- **rules:** The core sends an owner's to-do change to its topic, and says the moved rules as the topics do
- **services:** Ctrl-C ends a service's run, and the installed fence's names in any case
- **services:** The review's findings on brunna service import
- **evals:** E3 stops what an agent leaves working in its throwaway project
- **rules:** Declaring a credential is a core line of its own, which English agents skipped at the end of a long one
- **evals:** E3 finds a run's leftover processes on Linux too, through /proc

## v0.25.0 (2026-11-27)

### New

- **questions:** A question for the owner is checked before it is sent, and carries what answers it
- **backup:** A project declares its data outside its folder, and the backup and a daily check follow

### Fixed

- **questions:** The capability runner checks one question at a time per project, and what a send names reaches the owner
- **lease:** A question whose state can't be read is answered, and one closed meanwhile says its answer wasn't sent
- **questions:** The Claude Code mod blanks MCP_ASKER, and a runner built without question threads drains
- **questions:** A review list's text is one line, and the list is its record's context
- **worktrees:** The nightly cleanup finds dependencies one folder down
- **backup:** What the code review of declared data found
- **check-data:** The scan never reads the folders macOS guards
- **test-runner:** A stopped or finished tier leaves no server running
- **hubbus:** A question already closed isn't answered again
- **data,test-runner:** Declared data under a home reached through a link, and leftover servers found on Linux

## v0.24.0 (2026-11-25)

### Security

- **runtime:** A run's login isn't changed by the environment or the settings files it loads

### New

- **usage:** Every model run the platform starts is counted
- **runtime:** The platform's agent runs log in with the owner's API key, held to a daily budget

### Fixed

- **init:** What is said of the Claude token is what brunna does
- **runtime:** A refused login, a reached spend limit and a small cap are said right

## v0.23.0 (2026-11-25)

### New

- **codex:** Brunna's own decisions can be made with your Codex login

### Fixed

- **conformance-codex:** The agent profile's control writes where the check's world is
- **conformance-codex:** Checks whose controls a newer Codex, or the model, kept from landing
- **status:** The status page's server keeps more connections waiting

## v0.22.1 (2026-11-25)

### Security

- **status:** The status page opens only under an address with a key in it
- **mailbox:** A run started by a letter or an event reads no file that holds credentials by convention

## v0.22.0 (2026-11-25)

### Security

- **services:** A sandboxed project's services and jobs carry nothing out of its sandbox, and brunna touches only units it wrote
- **sandbox:** The platform's settings hold beside a project's own, and the user's files are kept whole

### New

- **tests:** A stopped test run says what was running
- **status:** A nightly tidy-up with no model says it is off
- **upgrade:** A new release is told to the user, once a day

### Fixed

- **registry:** The platform's own nightly tests run only where the settings say so
- **testguard:** A time limit ends the wait whatever the command started
- **connect:** A first connect says what it did, and why not
- **cli:** Init, doctor and help for someone new to it
- **glance:** A reminder is said beside Health: ok
- **connect:** The setup's warnings stay on the screen, and a choice with capitals can be typed
- **connect:** --remote without an owner says so only for a folder with no remote of its own
- **scheduler:** A scheduler that stops completing its ticks is noticed, and one broken thing stops only what it concerns
- **install:** Installing, connecting and removing brunna keep what is the user's
- **memory:** Notes are pushed only to the platform's memory repo, and cleanup keeps every worktree's work

## v0.21.0 (2026-11-24)

### New

- **ideas:** The platform notices an idea sandbox that has grown into a project
- **seatbelt:** The git broker's profiles, its socket rule and policy entry
- **git:** The git broker's allowlists, pure
- **git:** The git broker's channel, writer and config op, and the wrapper
- **git:** Brunna push, the owner's push of a sandboxed project
- **git:** The platform's push grant, a write deploy key per repo
- **onboard:** Onboarding asks whether to sandbox and what the platform may push
- **cli:** The owner's help and to-dos ask nothing of the owner but answers
- **registry:** Enforce.git_push, push_dir and git_push settings
- **push:** The checks that replace the owner's look
- **push:** The platform pushes a sandboxed project on its session's request
- **policy:** The push request folder, writable by a sandboxed project's sessions only
- **push:** Doctor probes each project's push credential as the worker would
- **alerts:** A login nothing on the machine uses can be left unalerted
- **push:** Brunna push <project> works from any folder that isn't a sandboxed project's
- **release:** Brunna release publishes a GitHub release of a sandboxed project
- **release:** The owner's decisions: reads before the question, help all only, a rules line
- **alert:** An alert goes first to whoever can fix it
- **conformance:** No plugin loads in a platform run
- **glance:** Needs_you items carry the platform's prompt or command
- **surface:** Brunna surface, a session's view for surface adapters
- **integrations:** A display-only Claude Code mod, installed from the hub's checkout
- **capabilities:** Pdf, a sandboxed project's page printed to PDF by the platform
- **registry:** Manifest.update takes the part of an entry that changes

### Fixed

- **git:** Name the platform's bare repos with --git-dir, never -C
- **git:** Bare repos by --git-dir only where they are bare
- **git:** Memory_paths and the last callers name a bare repo, never enter it
- **overview:** Status lists the registry's services, not only services.tsv
- **hubbus:** A busy session holds a letter only briefly, and idle sessions are picked first
- **hubbus:** A busy-ended session's hook doesn't take the letter back, and an ack mid-tick isn't overruled
- **ideas:** The rules text says what an idea sandbox really blocks
- **git:** The broker's limits and checks after slice a's code review
- **git:** Brunna push moves a ref to commits the remote already has
- **project-git:** A project's job gets a built environment and the real git
- **git:** Brunna push pinned to what was shown, local origins checked
- **git:** The push grant stages its new key in the private temp area
- **git:** Push setup repairs a grant GitHub dropped and keeps the policy it has
- **git:** The push grant after its code review
- **git:** Push setup writes only the git_push block of a registry entry
- **policy:** Deny only sandboxed projects' push request folders
- **push:** Review fixes before the merge
- **push:** The grant's key copy in the run's own folder
- **push:** Declared values as substrings; a tree walked once per tree
- **push:** A bounded take-in, leases that never push, the worker's memory
- **git:** The probe's http and git origins; setup records the visibility
- **push:** An append-only store that fails closed; paths bounded in bytes
- **push:** Leases deny every session command; to-dos close when settled
- **push:** No joined path under the request root
- **push:** A store no name can split; a matcher that can't fail
- **lease:** Leases ask before every session command
- **push:** An unremovable entry blocks nothing; a stuck worker is stopped
- **push:** Dotenv's bad statements skipped; raw name bytes; the deadline per place
- **git:** Push setup reads gh's read_only as well as readOnly
- **git:** Ask before the owner's gh login adds a deploy key
- **git:** Read a gh login with an underscore or quotes
- **scheduler:** A manual run's result clears or sets the job's failing mark
- **git-fence:** An empty .git file is no finding
- **release:** A failed tag read-back never skips the record and the letter
- **push:** A branch named like a commit id isn't pushed
- **release:** The tag is pinned at the shown commit before any release exists
- **release:** Re-review: honest wording, the remaining window, after-pin recovery
- **conformance:** Session-write's control lifts the folder's writability too
- **alert:** One alert per failing job, and a recovery is not pushed to the owner
- **alert:** No log line when no channel is set up; step 2's checks answered
- **alert:** A changing list still escalates, a failed take-back is retried
- **alert:** The git fence's findings and safety refusals stay the owner's
- **skills:** A plugin's manifest inside a skill is refused
- **worktree:** A sandboxed project's worktree has its settings from the make
- **claude:** The foreign-control check names plugins and plugin keys
- **claude:** A run without --restricted never starts beside a plugin
- **integrations:** The Claude Code mod handles its own failed calls
- **surface:** The read-only label names the assistant as the catalogs do
- **glance:** A needs_you command is brunna and plain words, by the schema
- **integrations:** The Claude Code mod blanks what a project's settings env hands brunna
- **testguard:** A test run leaves no disk image attached
- **sessions:** Claude Code 2.1.330's data-flow ledger is passed over, not skipped
- **capabilities:** Pdf after its code review
- **onboard:** A linked worktree's roster is the machine's, and a roster failure no longer skips the registration's commit
- **alerts:** A check that found something hasn't failed
- **alerts:** A check that couldn't check isn't a finding
- **alerts:** The secrets check declares found_exit
- **registry:** Code the checkout has moved on from doesn't write the live index
- **services:** Long-running services follow the platform's code once it is landed
- **services:** What the code review of following new code found
- **hubconf:** The start's commit never stops a process from starting

### Reverted

- **push:** Branches named like a commit id are pushed again

## v0.20.0 (2026-11-15)

### New

- **git-broker:** The git fence behind enforce.git: platform

### Fixed

- **llm:** A credentials job's folder is the one run-agent-job.sh starts llm.py in
- **credentials:** The agent stopping the bridge at the end of a run isn't a crash
- **agent-jobs:** A run's status clears the last run's exit and stderr when it starts
- **git-broker:** The fence never resolves a path below the .git
- **git-broker:** A swap can't land a HEAD file, nor a folder uv's marker
- **git-broker:** A switched-on project is red until the broker exists
- **seatbelt:** Nothing mounted, attached or unmounted from inside a sandbox
- **seatbelt:** No-mounts tests count and detach only their own disks
- **seatbelt:** Raw disk devices denied, no-mounts routes each with a control

## v0.19.0 (2026-11-14)

### New

- **credentials:** Brunna's shared OAuth client is published, so route (a) is offered
- **llm:** The owner can pin a project's model call to a local provider

### Fixed

- **llm:** Going back to the runtime keeps a provider a pin names
- **llm:** No silent truncation, agent-call provider pins refused, calls end before cap-runner's deadline

## v0.18.0 (2026-11-14)

### New

- **registry:** Platform credentials and credentials: on agent jobs
- **credentials:** The platform's own grants, kept fresh, with per-episode owner to-dos
- **llm:** The platform's bridge gives a credentials job its server
- **credentials:** Brunna's shared OAuth client, its Pages template and the daily tripwire

### Fixed

- **credentials:** A refused bridge's status is where llm.py reads it
- **credentials:** --port=0, one send for a refused token, no registry refresh in the bridge
- **credentials:** The review's hardening of the bridge, refresh, grant and revoke
- **credentials:** The shared client's tripwire, grant-time pin and Pages checks, after review

## v0.17.0 (2026-11-14)

### New

- **runtime-codex:** A per-version session probe and the version from the rollout
- **runtimes:** A runtime only installed for sessions gets no platform copy or session copies, and login checks run last
- **runtime-store:** Every executable of a checked copy is recorded at promotion and verified
- **runtime-codex:** The platform's own runs on a checked copy of Codex
- **conformance-codex:** The platform side's checks, model-free, and the login checks named
- **codex:** Its preset runs the platform on Codex, an hourly login check, and doctor's own rows
- **git-fence:** The fence's scan, report only, as a nightly platform job
- **conformance-codex:** The login checks run with the user's login linked into the world, and MODELS what a ChatGPT plan serves
- **isolation:** Sandboxed services and jobs make no symbolic links in their checkouts
- **worktrees:** The platform makes Claude Code's worktrees in sandboxed projects, as the project
- **tests:** A test run started by hand gets bin/run-tests' throwaway platform
- **skills:** A project's skills developed in skills/, installed by the owner's brunna skills sync

### Fixed

- **alert:** A test on the live instance sends no alert; the memory-sync tests no longer reach Discord
- **alert:** A test that reaches a real channel sends nothing, whatever state files it replaced
- **control:** Protect .codex and .agents in every sandbox, whatever is installed
- **control:** Close the staged-move and long-s gaps, and make the canaries count only real refusals
- **runtime-codex:** The running daemon's version, and a folder-git probe of every config source
- **conformance:** A positive control leaves out the long-s spellings too, as Claude's sandbox folds them
- **test-runner:** A sandboxed project's tiers run in its sandbox, whoever starts them
- **cap-runner:** A request swapped for a FIFO can't hold the shared service
- **codex:** Nothing red for a sessions-only Codex, no default before a copy can be promoted, a wider profile deny
- **cap-runner:** No open in a job folder blocks or follows a link, at start-up and pruning too
- **doctor:** The folder-git row stays for a runtime without a store, as before
- **test-runner:** A sandboxed project's run is decided by its folder, in a fixed environment, in a sandbox that holds
- **cap-runner:** Prune and recover walk the job folders as one chain of fds
- **runtime-codex:** Every sandbox denies the platform's Codex run homes and Claude's platform config dir
- **test-runner:** Say why a nested unsandboxed checkout is refused, and call a signal death that
- **runtimes:** A runtime that leaves platform work ends its alerts, and a sessions-only one gets no secret, row or version run
- **runtime-codex:** A run's profile from the policy's own sources, wider denies, and stricter checks around it
- **conformance:** The results folder follows hubconf.STATE at each call, never frozen at import
- **git-fence:** The scan says what it can't check, and reads pointers, shapes and indexes as git does
- **git-fence:** Pointers, index entries and split indexes read as git does, and a best-effort check said as one
- **isolation:** The tool caches may hold symbolic links
- **worktrees:** A failed make leaves nothing behind, and tracked links stay in the worktree
- **isolation:** The link rule is friction, not a boundary
- **worktrees:** Links from the branch checked out, nothing left by a killed hook, names with slashes
- **worktrees:** A drop clears the platform's own files first and never unregisters a folder it can't delete
- **tests:** Every temp folder a test makes is removed after it
- **tests:** The test-run guard looks at the tests folder, and AGENTS.md says where it holds
- **linux-test:** The container's tests get a private temp folder, and an alert without curl isn't a crash
- **isolation:** Linux CI: the tests' temp folder where Landlock can hide platform state, and refusals that say which part is missing
- **skills:** The review shows everything against what the owner approved, and only the owner approves

### Reverted

- **isolation:** Remove the link rule for sandboxed services and jobs

## v0.16.0 (2026-11-13)

### New

- **confine:** A confined run's own rules are checked when it starts (rule_check port)
- **confine:** Declare which confined runs get the mail tools
- **mailbox:** The platform's MCP server serves a confined run's mail
- **confine:** Attach the platform's MCP server to a run that gets the mail tools
- **confine:** Confined runs have no shell for mail; the handlers' prompts name the tools (**breaking:** a confined agent job's run no longer gets Bash unless one of its allow:
rules names it, and it sends mail only through the platform's tools when its registry entry
declares mail: true.)
- **confine:** A run whose prompt anyone can write is held to the sandboxed list
- **confine:** A job's model tier behind a billing gate; declared secrets kept from confined runs
- **services:** Services and scheduled commands find brunna by name
- **registry:** A project declares its own confined agent calls (agents:, agents_per_day)
- **llm:** Judgment point project-agent and llm.py agent, a project's declared agent call
- **cap-runner:** Agent calls, in their own pool, with daily minutes; hub-run --agent
- **cli:** Brunna agent for project sessions, services and jobs
- **alert:** Alert.once can tell problems apart by stable ids, not their wording
- **hooks:** Hub-event logs an input that gave no event as unusable, with its reason and runtime
- **sessions:** Each entry says which tool version wrote it, and the readers count per version what they skip
- **mailbox:** A session whose listing failed is unlisted, routed to but never woken
- **runtime:** A distribution port, and the binary a run starts chosen in process only
- **runtime:** A conformance runner, its results store, and brunna runtimes
- **runtime:** Claude Code's conformance checks, and the step 1 review's fixes
- **runtime:** The store of checked copies and update-runtimes, which keeps it; update-claude retired
- **runtime:** One hold per process on the version in use, and a stand-in store for tests
- **runtime:** Platform runs start the store's checked copy, never one on PATH
- **lease:** Lease-resume resumes with the platform's checked copy
- **sandbox:** The tool's folder is one rule for services, its present entries denied to sessions
- **conformance:** The control and confine-sandbox checks
- **conformance:** Session-side checks, a sessions-fork check, and session copies in the store
- **sessions:** Each session's version recorded, checked when first seen, and the per-version gate
- **conformance:** --pair names the copy a session-side check pairs the binary with
- **runtime-claude:** The native installer's copy is read as a version too
- **runtime-codex:** The Codex adapter's lifecycle and sessions ports
- **hub-event:** Serve a Codex session through its hooks
- **agenthub:** User-settings --install --runtime, and doctor's rows for Codex

### Fixed

- **confine:** A project's registry text can't widen an unattended agent run
- **confine:** Check every step of a linked rule, and keep legacy_name the owner's
- **confine:** A confined run starts only in the project's own folders, and no two jobs share a state folder
- **runtime:** An agent run's prompt goes on stdin, never as an argument
- **registry:** Every agent job names its project, and a sandboxed project's runs only confined
- **registry:** A sandboxed project's agent job without allow: is listed, not a config error
- **confine:** Each confined run gets its own folder, and no confined run writes a .git
- **confine:** An untrusted run in a worktree keeps its notes writable
- **confine:** Deny the long-s spellings of the names an untrusted run may not write
- **merge-branch:** Refuse a project's memory branch; a dry run moves no ref
- **merge-branch:** A dry run's rebase moves no other branch under update-refs
- **reflect:** A day and the week run from 06:00
- **services:** Cap-runner's wait read from its own state; path-started services get the folder at start
- **cap-runner:** Agent minutes held whatever id a project reuses; a job ends cleanly however its folder fares
- **services:** The settings and services appliers write nothing from a linked worktree, and run on no argument they don't know
- **claude-login:** Check the subscription login only while a job declares connectors: true, one alert per problem
- **claude-login:** Trim only the cut ends of an error, and an unreadable registry index is not "no connector jobs"
- **mailbox:** Dispatch says while sessions are unlisted, and the hook parser keeps the message function
- **runtime:** The lifecycle check's hooks start in the world, and a version with no folder git is not-checkable
- **runtime:** The store's and update-runtimes' zh-Hant catalogs
- **runtime:** Merge A's review: a rollback holds, what is promoted is what was checked, nothing stalls in silence
- **runtime:** One copy per run, a first install's checks, and what a missing copy isn't
- **lease:** Lease-resume imports nothing from the lease's folder
- **mailbox:** Mailbox-route is off with no checked copy of its runtime
- **runtime:** A completion's tools are refused unless read, and cleared only by a clean run
- **runtime:** The agents listing runs with the refusing security stub
- **check-claude-login:** With no request made, what the last requests found stands
- **runtime:** The updater's npm prefix is a sink beside the copies, not the copy
- **conformance:** A control leaves out folder-entry and Read denies too; the rendered settings file isn't a present entry
- **conformance:** A canary run that didn't try is asked once more
- **sandbox:** A present entry's name goes into a rule only from an allowlist, under both spellings of its folder
- **sandbox:** Worktree names held to the rule allowlist, worktrees' own tool folders locked, merge-branch refuses before moving
- **conformance:** A refusal only from the run's own word; canaries for a present entry and the user's tool folder
- **conformance:** A canary's Write is asked for whatever its Read said
- **sessions:** Unusable hook lines counted with hub-event's own timestamps, and a version that can't be read never gates
- **hubbus:** A gated session's ack or told from its outbox is read past by the id it names, presence or not
- **hub-event:** The gate reads the version on the session's process record, not files that can change under it
- **sessions:** Session-side checks run again when added, checkable at last, or when the code they rest on changes; brunna runtimes recheck
- **leases:** A lease's own resume checks its pair, its recorded version moves only when that pair holds, and every lease by another version is checked
- **mcp:** No letters-open notice for a gated session
- **runtime-codex:** A hook after the start only touches its record, and notices carry no question text
- **runtime-codex:** A hooks writer that refuses what it can't edit safely, and fewer false alarms
- **hubbus:** A session told only at its start holds a letter ten minutes
- **agenthub:** Doctor goes on past one runtime's failure, and says more about Codex
- **prompts:** Only rule names are read from RULES

## v0.15.0 (2026-11-09)

### New

- **memlock:** One writer at a time in a memory copy
- **state:** Restore keeps today's to-do list and publishes with a compare-and-swap
- **librarian,registrar,consolidate:** Take the memory copy's writer lock

### Fixed

- **state:** Restore refuses a copy a fast-forward can't move, and lists every open item it leaves out

## v0.14.0 (2026-11-09)

### New

- **hubbus:** Done closes only letters to this project; a sender takes one back with --withdraw
- **hubbus:** Questions to the owner carry options and a default

## v0.13.1 (2026-11-08)

### Fixed

- **worktree-memory:** Write memory notes from a worktree without a prompt
- **worktree-memory:** Exclude the worktree's settings file it now writes itself
- **hubconf:** Move the bus and relink .logs/hubbus.log only for the root's own instance

## v0.13.0 (2026-11-08)

### Fixed

- **seatbelt:** Deny a linked path by its target too
- **hooks:** A sandboxed project's tool call with nothing to nudge is no failure
- **seatbelt:** A write entry under a linked folder is allowed by its target
- **policy:** One deny set for a sandboxed project's services and its sessions
- **sandbox:** A sandboxed project's sessions are denied what its services are
- **backup:** Verify restores into the private temp folder
- **policy:** Name the platform's Python variable through names.env
- **state:** What sandboxed code reads moves out of .state
- **policy:** .state is denied whole to a sandboxed project
- **state:** The move out of .state only from the main checkout, at land, and never silently
- **policy:** A confined job's own folder as its cwd stays readable
- **state:** Two renames records are merged by key, never picked between
- **test-runner:** A sandboxed project's tested copy leaves out the files its sandbox may not create
- **runtime:** The worktree hooks name their runtime, so another runtime.default can't take them
- **runtime:** The command runtime runs only mailbox-propose in the throwaway copy (**breaking:** runtime.default: command is refused; brunna upgrade moves it
to none. Judgment points no longer run on a command template: set up an LLM
provider, or another default runtime with mailbox-propose pinned on command.)
- **doctor:** The feature table asks for the ports the code needs
- **hub-event:** A hook that doesn't name its runtime is Claude Code's, never runtime.default's
- **config:** Config migrate brings every setting v0.12.0 took in line, and never commits the owner's edits (**breaking:** brunna upgrade (config migrate) removes llm.points pins of
command on any point but mailbox-propose, and llm.providers entries with `impl: command` together with the llm.use groups and point pins naming them.
Going back to an earlier release doesn't restore them.)
- **doctor:** The librarian's row counts its answer-only fallback, consolidate gets its own
- **completion:** A target runtime with no completion interface is a refusal, not an exception

## v0.12.0 (2026-11-08)

### New

- **upgrade:** Keep the platform's own entries in the user's tool settings current

### Fixed

- **runtime:** Odd hook shapes crash neither upgrade nor doctor, and the owner's text keeps its form

## v0.11.0 (2026-11-08)

### New

- **ph:** Read Principal Handoff 0.6 and fold in it
- **alert:** Platform alerts can also go to the personal assistant
- **hubbus:** A letter's state is per session, and a route, an ack and a fork all end
- **hubbus:** A headless handler triages and takes nothing
- **alerts:** Say so on the other channels when the assistant's pushes stop reaching the phone
- **alerts:** No phone subscribed is a problem, and a phone off all day is allowed for
- **hubbus:** The session record: project, waiter lifetime, last reply, status ports
- **hubbus:** Mail and a session's record give one answer for its project
- **hubbus:** Pass, for a session a letter was routed to and isn't its
- **registry:** Mailbox.wake, an off switch manifest.update can't change
- **hubbus:** Route a request to a live session first, and wake it
- **doctor:** Say which memory branch holds more than notes, and what a runtime leaves
- **llm:** Max_attempts for completion points, and an answer that says nothing when it fails
- **hubbus:** Mailbox-route, a small model's pick of which live session gets a letter

### Fixed

- **reflect:** Re-running a week keeps the analysis the model wrote
- **ph:** Send 0.5 records as 0.6 after the switch; a malformed 0.4 record is invalid, not an error
- **hubbus:** A batch kept for resending is judged when it goes
- **ph:** A record that names no extension is invalid, not kept
- **records:** The platform's former name goes on being pulled
- **hubbus:** One outbox file can't stop the outbox or the next project
- **hubbus:** A session is judged closed only on good evidence
- **hubbus:** Old letters keep alerting, leases stay quiet, a fork gets credit only for its own
- **runtime:** One process record ps rejects is gone, not a failed lookup
- **hubbus:** Nothing in one outbox file stops the rest, a point isn't an outbox's word, worktree sessions end cleanly
- **hubbus:** What the cold review of triage found
- **jobs:** A failed detach is a failed start
- **hubbus:** What breaks on one project stays with that project
- **hubbus:** A confined run's question on a handoff letter is no answer
- **hubbus:** A linked worktree's mail goes through hub-event, outside any sandbox
- **hooks:** A pointer a sandboxed project wrote decides nothing that runs as the user
- **hubbus:** What the cold review of step 3 found in the session record
- **hooks:** What runs as the user goes by the folder the hook names and the registry, not by anything under it
- **hooks:** A real worktree runs no memory planted beside it
- **hooks:** A platform run's agent runs no git of its own in a project's folder, and what a remembered folder may lead to
- **hooks:** A worktree under workspace_root or its main checkout keeps the reminder and local setup
- **hooks:** Nothing run as the user sits in a folder a sandbox writes, and a project is asked by its name
- **hooks:** A probe that can't clean up says so, like anything else that breaks it
- **hubbus:** No propose run for a sandboxed project, and the copy where a runtime looks for it
- **hooks:** The private temp folder fails visibly, gets pruned, and no test leaves anything in it
- **hubbus:** A name the registry's index lacks is couldn't tell, not not sandboxed
- **llm:** Restricted is honoured or the run fails, and the check after an update exercises it
- **hooks:** The roster script's temp folder makes a missing secrets folder 700 too
- **llm:** Restricted goes back on mailbox-propose, and a runtime that can't is held to the throwaway copy
- **hooks:** An old claude can upgrade, and the flag is asked of the version being installed
- **hubbus:** A propose refusal isn't a failed start
- **hooks:** The prune keeps what it can't be sure of, and says so
- **runner:** The leak check looks only at what this run's own tests could write
- **hooks:** Only making the folder reads as could not make a folder
- **hooks:** The name scan of an exported tree leaves out what a running test made
- **hubbus:** A wake's five minutes end only the route it was for
- **hubbus:** Read what sessions are doing once a tick, and bound it
- **hubbus:** What a woken session reads counts as read, and the texts say so
- **agent-jobs:** A job's status file is replaced whole, never read half written
- **test-runner:** A tier's temp folder is one no other project can write
- **project_git:** A memory bundle holding more than notes is refused
- **llm:** Agents in a copy of a memory branch run only on what is notes
- **test-runner:** A project whose jobs are exempt from the sandbox tests in the private folder
- **memory:** A stray file in memory/ no longer stops a project's notes
- **test-runner:** Remove only the temp folder it made; run-tests by hand doesn't run without a private one
- **hubbus:** A route call is marked before it starts, and only dispatch touches its file
- **hubbus:** Mailbox-route goes by the project's name now, not the one a letter was sent to
- **hubbus:** A broken mailbox-route shows as a job.failed, and a pick gone since is said so
- **mailbox-route:** Keep the calls and answers in a secrets folder of their own
- **hubbus:** A mailbox-route record that can't be kept spends the call, not the project's tick
- **mailbox-route:** The call's kill takes only its own process group
- **mailbox-route:** A call killed at its time leaves a usage row
- **systemd:** An interval unit doesn't kill what its tick started to outlive it
- **mailbox-route:** The model sees each candidate by a label, since the mask took every id
- **run-tests:** No bytecode is written, so macOS's python3 leaves no cache in the tests' HOME

### Faster

- **hubbus:** A hook judges its letters before the write lock, and reads the registry once

## v0.10.0 (2026-11-03)

### New

- **sessions:** Read the owner's sessions from every agent, not from the runtime
- **gate:** The platform's commit messages never name a private project

### Fixed

- **reflect:** The weekly page declares UTF-8 and a viewport
- **reflect:** The weekly review is brunna's, not one tool's
- **sessions:** Count each entry once across sources and copies
- **sessions:** A worktree's last activity counts sessions that moved into it
- **sessions:** What a cold review found in the session sources
- **gate:** Read the private-names location through names.env
- **gate:** The private-name check holds on every path to the public history
- **state:** A restore is all or nothing, and says what it can't do yet

### Reverted

- Keep the README lean; restore is in docs/commands.md and docs/features.md

## v0.9.0 (2026-11-03)

### New

- **state:** Brunna state history and restore

### Fixed

- **state:** The description is a module-level string, as the catalog check reads

## v0.8.2 (2026-11-03)

### Fixed

- A fresh install starts healthy
- **onboard:** Apply the config quietly after registering

## v0.8.1 (2026-11-03)

### Fixed

- **mods:** Share the herdr mod as herdr lists it, in herdr/brunna
- **registry:** A project is known as soon as it is added

## v0.8.0 (2026-11-03)

### New

- **glance:** Brunna glance, what needs you and the platform's health in one look
- **mods:** A herdr mod that shows brunna glance beside your agents
- **mods:** The brunna panel drawn with herdr's own elements
- **mods:** The brunna panel shows a refresh you asked for
- **status-page:** A designed overview in the herdr panel's look

### Fixed

- **mods:** The brunna panel shows item texts as written, with headings herdr renders

## v0.7.0 (2026-11-02)

### New

- **names:** The switch: the platform writes brunna
- **names:** The platform's own services take the new label too
- **i18n:** Messages name brunna, and the settings file as the instance has it
- **templates:** Project rules, prompts and setup name brunna
- **install:** A new install is ~/brunna from imaknas/brunna; upgrade stops at v0.6.0

### Fixed

- **names:** Presence, the handler guard, the run folder and the leak check read both spellings
- **names:** --version and the test runner's errors name brunna

## v0.6.1 (2026-11-02)

### Fixed

- **confine:** An unattended job can write its own state folder
- **hubbus:** Letters to the platform's other name stay in its mailbox

## v0.6.0 (2026-11-02)

### New

- **names:** One table of old and new names, and hubconf reads env vars through it
- **names:** The settings file is hub.json or brunna.json, whichever exists
- **names:** The platform's folder in each repo is .git/agent-hub or .git/brunna, whichever exists
- **names:** Rules-file blocks, hook marks and the CLI are recognised in both spellings
- **names:** The platform answers to either name, and its party ids are their own class
- **registry:** The platform's own entry is type: platform
- **names:** Job state, core units and services carry over between the platform's two names
- **names:** The shell side and the watchdog read both spellings
- **names:** Services.tsv, recover-service and contracts consumes take either platform name
- **hubbus:** A notice replying to a live session wakes it

### Fixed

- **upgrade:** An install-cli wrapper is recognised by its exec line too
- **watchdog:** It loads on the system python3 again
- **llm:** A docstring that names print-mode claude no longer trips the call lint
- **hubconf:** A HOME that isn't the account's has no service manager
- **render-services:** A generated unit that isn't loaded is loaded again

## v0.5.0 (2026-11-01)

### New

- **uninstall:** Agenthub uninstall takes agent-hub off a machine
- **wake:** An idle Claude Code session is woken for a letter by an asyncRewake waiter
- **connect:** A first summary the day a project is connected
- **sessions:** A forked Claude session counts as live from its hooks' record
- **test-runner:** A run log of every tier result, hits and callers included
- **test-waiting:** The waiting report, nightly and on the status page
- **librarian:** Switch each part to its completion version, shadow the to-do format fix

### Fixed

- **wake:** A claude -p run never arms the waiter, told from its own arguments
- **schedulectl:** Run without a service manager closes the job's output pipe
- **ph_records:** A 0.4 record is validated by 0.4's rules, not as its 0.5 form
- **render-settings:** A platform update to its own hooks is not reported as drift
- **init:** An answered question isn't listed again, and the agent steps say what a test run found
- **sessions:** Agent-hub's own sessions record their process too
- **mailbox:** Mailbox handlers and allow: clock jobs load only the platform's settings
- **mailbox:** A confined handler can withdraw its own question, and an Edit rule brings Write

## v0.4.0 (2026-11-01)

### New

- **init:** The language is the first question
- **install:** One line installs and goes on into init
- **scheduler:** A machine that sleeps catches up
- **init:** Init asks which AI agent the platform runs, and sets up its login
- **connect:** Agenthub connect brings existing folders in as projects
- **mcp:** Every session can reach agent-hub, and connect folders the owner named
- **ph_wire:** Canonical() is RFC 8785 in full
- **init:** An agent can drive init, and the owner still answers consents and secrets
- **install:** Install.sh --for-agent, and the README steps an agent follows
- **ux:** Plain words for what a newcomer reads

### Fixed

- **tests:** The README's personal-name baseline counts the install line's repo URL
- **records:** Read a renamed project's records filed under its former names
- **hubbus:** Question views read Decisions records through the settlement view
- **alert:** Every channel is tried when one fails
- **evals:** A tagged old arm sends the recorded prompt
- **propose:** The change listing compares bytes, so a planted attribute can't make it copy back an untouched file
- **mcp:** Connect_project's happy path is pinned, and add_root refuses what it should
- **registrar:** A record id already sent is not re-created and sent again
- **hubbus:** A record id sent with other content is kept; the greater RFC 8785 form prevails
- **init:** An answer can't be an option, and no key page opens without a model
- **init:** Agent-hub never receives or writes the Claude setup token

## v0.3.0 (2026-11-01)

### New

- **install:** A one-line installer, and CI on macOS
- **records:** Read Principal Handoff 0.5, send the version hub.json names
- **acts:** The registrar follows the Acts Markdown binding 0.5
- **registrar:** Migrate-v1 gives each owner to-do that exists only as a v1 letter a need record under its key

### Fixed

- **seatbelt:** A sandboxed process can stat the folders above its own
- **upgrade-idea:** A git that fails is not read as a detached HEAD

### Changed (breaking)

- **registrar:** Retire v1_compat; only records count (**breaking:** an owner to-do that exists only as a v1 task letter is no longer held; its line is raised again.
Run registrar.py migrate-v1 --apply (the previous commit) before this one lands.)

## v0.2.0 (2026-11-01)

### New

- **agenthub:** Upgrade to a release in one command
- **mailbox:** An MCP agent's presence holds back dispatch
- **agenthub:** Without a model, init leaves the LLM-only modules off
- **mailbox:** A wake port that nudges a live session once per letter
- **runtime:** Runtime.installed, session ids per runtime, and calls routed by runtime_of

### Fixed

- **agenthub:** Init acts only on arguments it knows; core services only from the main checkout
- **jobs:** Connectors jobs no longer die on macOS's bash before running
- **jobs:** Connectors jobs deny every MCP server they don't use
- **jobs:** A connectors job's deny also covers MCP resources
- **registry:** A connectors job needs an allow: list
- **no-llm:** A judgment point with no model is switched off once, with the reason
- **status:** Features that are off or not set up no longer turn the status page red
- **reflect:** The weekly report counts hours in the owner's time zone, and runs without system tzdata
- **reflect:** The no-transcripts notice goes to stderr, so the wrapper commits the json it wrote
- **schedule:** Without a service manager a job runs by hand, and the hints are absolute and per OS
- **todo:** Todo.md points at openclaw-migration-status.md only where that file exists
- **services:** The memory-sync service takes its default label, without the author's machine name
- **onboard:** Onboarding says only what it set up, and AGENT.md stops naming Claude Code's files
- **agenthub:** Init commits the config repo, and says when git has no identity
- **agenthub:** Doctor and init say plainly what runtime none and an uninstalled scheduler mean
- **agenthub:** Without a service manager, init and doctor give the absolute scheduler command

## v0.1.0 (2026-11-01)

### New

- Add onboarded-projects.tsv — central manifest of every onboarded project
- Add recover-project.sh; move templates/ into agent-hub
- Harden onboard-project.sh — auto-create everything mechanizable
- Add services.tsv + recover-service.sh — mirrors onboarded-projects.tsv for launchd services
- Add overview.sh — live aggregated view of projects+services+memory
- **merge-branch:** Conventional Commits for commit titles
- **evals:** Record the librarian's nightly inputs as eval cases
- **evals:** E2 and E3 harnesses for the translation work
- **i18n:** Language settings, per-script catalogs, commit_title first
- **i18n:** Hub_msg and hub_say for shell scripts
- **i18n:** Plural choices, and module descriptions through a catalog
- **i18n:** Plural choices in the mailbox, lease and runtime messages
- **librarian:** English prompts that pass E2 against the Chinese ones
- **sandbox:** Sandboxed projects' services and jobs run isolated on Linux too
- **llm:** Projects' own model calls through the platform (agenthub complete)
- **llm:** Usage rows say how a call is paid; the status page marks subscription cost as not billed
- **consolidate:** English prompt that passes E2 against the Chinese one
- **reflect-week:** English prompt that passes E2 against the Chinese one
- **mailbox-propose:** English prompt that passes E2 against the Chinese one
- **lease-handover:** English prompt that passes E2 against the Chinese one
- **evals:** E3 scenarios for the mailbox prompt and the MCP instructions
- **evals:** E3 reports STATE.md edits in note and memory notes per letter
- **rules:** English agent rules that pass E3 against the Chinese ones
- **hubbus:** Questions to the owner go as Decisions records
- **evals:** E3 scenarios for the branch copies and the lease preamble
- **hubbus:** English prompts for the background branch copies
- **mcp:** English tool and parameter descriptions
- **lease:** English lease instructions with the configured names
- **contracts:** State-todo.v2 and todo-md.v2
- **todo:** Readers accept the English to-do tokens
- **todo:** Writers follow the content language
- **evals:** E3 owner_todo checks the to-do token set
- **todo:** The English set is agent-ops-specs' en profile
- **isolation:** Adapters declare their guarantees, one conformance run checks them
- **lease:** A handover names the to-dos already waiting instead of raising them again
- **anchors:** Resolve STATE.md code anchors against the base branch
- **librarian:** Write code anchors in STATE.md and check them nightly
- **librarian:** Admit only anchors that resolve when written
- **scheduler:** Event-triggered jobs
- **scheduler:** Every run has a time limit
- **runtime:** An Agent Client Protocol runtime adapter
- **i18n:** Match another process's text in every catalog language
- **consolidate:** Hedge lists are per-language data
- **i18n:** Hub_content for content a shell script writes
- **reflect-week:** V2, fixed English values; the page in the UI language (**breaking:** weeks written from now on carry "v": 2 and English
classification values; a reader of v1 (the assistant vendors it) reads the
fields it knows unchanged, but the three classifications only through v2.)
- **hub:** Agent-hub works from linked worktrees
- **registry:** Project v2 schema and its validation, not yet live
- **tests:** Agenthub test, the test runner and the result store
- **hooks:** The platform's git hooks follow gate, commit_gate and conventional commits
- **tests:** Agent-hub switches to the test runner (**breaking:** agent-hub's commit gate is the platform's pre-commit in its
git dir; githooks/pre-commit, post-commit and commit-msg are gone.)
- **acts:** The registrar and the to-do readers follow Principal Handoff Acts 0.4
- **records:** Agent-hub sends Principal Handoff 0.4 records
- **registry:** Upgrade-files rewrites v1 files as v2; a nightly test job per project
- **registry:** New entries are written as project v2
- **templates:** Every project's agents are told how tests run
- **modules:** Testcontainers removes test containers more than a day old
- **runtime:** Transcripts carry entry ids, folders, subagents and command calls
- **agenthub:** --version prints the release tag the checkout is at

### Fixed

- Onboard-project.sh keeps .claude/settings.json from being hidden by the project's own .gitignore
- Overview.sh also looks for STATE.md in the hub machine's memory-only clone
- Agent-hub's own SessionEnd hook was still using git-sync-push.sh
- **test:** The CJK ratchet checked nothing inside the commit gate
- **evals:** Seal E3's agent runs from the environment's MCP servers
- **i18n:** A bad language in hub.json is reported, not raised
- **registry:** Owner tag from settings in the security-field message
- **i18n:** Messages still print when hub.json does not parse
- **gen-status-page:** The page's lang attribute follows language.ui
- **render-services:** A space after the colon of a changed-keys detail in English
- **merge-branch:** Refuse a project the validated registry does not have
- **registry:** An index is not rebuilt from another or an empty registry dir
- **i18n:** A usage docstring's braces are text, not placeholders
- **sync-all-memory:** No stray "1" in the offline commit log line
- **onboard-project:** The hub-machine origin check needs a server name and an ssh host
- **recover-service:** Exit 0 when a service has no recreate notes
- **contracts-check:** Close the bus connection after reading events
- **check-secrets:** Say expired N days ago / expires today, not negative days left
- **i18n:** English wording and plurals in the librarian and consolidate
- **i18n:** English wording and plurals in backup and the nightly checks
- **i18n:** English schedules and status page wording
- **i18n:** English wording and plural choices in agenthub and the platform tools
- **i18n:** English wording in migrate, idea sandbox, rename and commit-title messages
- **i18n:** English wording in the project and setup shell scripts
- **i18n:** English wording in the mailbox, lease, runtime and LLM messages
- **i18n:** Hubbus names the assistant where a bare noun reads right
- **consolidate:** Check the to-do block with the platform's Python, not python3 from PATH
- **i18n:** Hub-runtime's usage through the catalog; English comment in the CLI wrapper
- **i18n:** Module secrets' rotate text through the catalog
- **config:** Hub.example.json leaves the assistant's name unset
- **registry:** A refused rebuild records who tried
- **sandbox:** A sandboxed project's own services and jobs run sandboxed
- **memory:** The session-end sync commits only memory/ and STATE.md, in its own checkout
- **sandbox:** Landlock run test leaves HOME alone; a missing command exits 127
- **linux:** The 11 golden failures on Linux
- **librarian:** The to-do format repair keeps every existing tag
- **evals:** U+9AA8 is not a Simplified-only character
- **propose:** Changes a hook committed inside the worktree are still adopted
- **evals:** U+96C7 is not a Simplified-only character
- **registrar:** Read every to-do section of a file
- **registrar:** A key on any to-do line counts as present
- **edits:** Compare protected markers by key
- **todo:** Report a to-do label without its checkbox
- **registrar:** Only claim or relink items raised from a line
- **registrar:** Strike only in the to-do section; a warning is not forever
- **hubbus:** A task sent again under its key amends it; withdrawals name the need
- **memory:** Check memory copies out without symlinks
- **policy:** Own tool caches per repo, other projects' memory unreadable
- **sandbox:** Run git in a project's repo only as the project
- **worktrees:** The nightly cleanup names a project it could not read
- **sandbox:** Bound every project job; no git in a sandboxed repo hourly
- **anchors:** Ignored build output is not deleted; the stale note keeps statements
- **anchors:** Submodules resolve; removing an anchor means the sign and its path
- **evals:** Stale_kept leaves out statements that are only an anchor
- **evals:** Anchor retention leaves out the anchors the stale note named
- **librarian:** An edit undone by admission still completes the run
- **registry:** Paths is a security field
- **hubconf:** The registry fallback keeps enforce.sandbox
- **sandbox:** Hooks, upgrades and runners touch a sandboxed repo only as the project
- **merge:** --project must name the project that owns the repo
- **sandbox:** Nudge only after a git write; every YAML true counts as sandboxed
- **scheduler:** Agent event jobs run in the workspace; review round 3
- **scheduler:** Agent event jobs load only the platform's settings
- **scheduler:** Confine agent event jobs on every runtime; review round 5
- **scheduler:** Sandboxed Bash isn't auto-approved in event jobs
- **hubbus:** Confined runs mail only as and for their own project
- **hubbus:** A confined run can't pick ids, reply across projects or list others' questions
- **sandbox:** Find a hook's repo from the .git pointer files, not git
- **sandbox:** The settings file in a project's folder is never followed or waited on
- **reflect-week:** V2 values named after v1's words; E2 against main
- **sandbox:** A sandboxed project can't write what its sessions load hooks from
- **hubbus:** A sandboxed project's letters go through its own outbox
- **hubbus:** Outbox only for the project itself, views on delivery, task keys kept
- **tests:** The runner's runs live in the main checkout, not under .git
- **tests:** Tiers get a TMPDIR outside every repo and the admin tools on PATH
- **hubbus:** A project's own task keys leave the registrar's prefix; STATE.md items change only by their line
- **hubbus:** An assistant record not taken in is never acked past; 0.4 records are taken
- **i18n:** Translations name the owner and assistant from the settings
- **memory:** A project's memory remote is called memory, not the hub machine's nickname
- **hooks:** The gate's refusal names the branch in every language
- **contracts:** The project schemas name models and metered_models
- **tests:** The Linux container reaps orphans like a real host
- **hooks:** Hooks and shipped config name the hub where it is, not ~/agent-hub

### Faster

- **test-gate:** Run the tests in parallel, one process per module
- **test-gate:** Skip a tree that already passed; run slow modules test by test
- **tests:** Tiers keep a cache folder; the Landlock plan tests walk their own folder
- **tests:** Agent-hub's full tier keeps run-tests' durations in its tier cache

### Changed (breaking)

- Remove knas-tasks.py, replaced by registrar.py (**breaking:** bin/knas-tasks.py is gone; run bin/registrar.py.)

