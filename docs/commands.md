# Everyday commands

```bash
brunna status [project]       # project state, services, STATE.md
brunna state history <project>   # every night's STATE.md; `brunna state restore <project> <date>` brings one back
brunna config plan            # what a config change would do; `brunna config apply` applies it
brunna modules                # optional features; `brunna modules enable <name>`
brunna connect <folder>       # connect a project, or a folder of them; safe to run again. --verbose shows every step
brunna llm setup              # which provider/model the platform's judgment calls use
brunna jobs                   # all scheduled jobs; `brunna run <job>` runs one now
brunna recover <project>      # new machine or lost folder (never re-onboard an onboarded project)
brunna rename <old> <new>     # dry-run first, then --apply
brunna credentials status     # unattended jobs' sign-ins; a to-do gives the `brunna credentials grant …` to run
brunna credentials check-published   # does brunna's published shared sign-in app match this install's
brunna --version              # the release this checkout is at
brunna upgrade --check        # is there a newer release, and what changes; `brunna upgrade` installs it
brunna push <project> [branch]   # push a sandboxed project's branch yourself (it shows the commits and checks, and asks)
brunna release <project> <tag>   # publish a GitHub release of what a sandboxed project already pushed (it shows, then asks)
brunna push setup <project>   # what the platform may push for that project's sessions, and its push key
```

Inside a project session, agents use `brunna send / inbox / done …` for the mailbox, `brunna test` to run the
project's declared tests, and `brunna merge-branch` to land their branch. The rules they follow are written into each project's instructions file from `templates/`.

## When a night's STATE.md went wrong

The librarian rewrites each project's `STATE.md` every night with a model. A model can get it wrong, and the same notes
read again would not give back the version you had: every night's version is a commit on the project's memory branch,
so you go back instead.

```bash
brunna state history garden-app                  # who changed STATE.md when (the librarian, a session, a restore)
brunna state restore garden-app 2026-11-01       # the difference to how it was at the end of that day; nothing changes
brunna state restore garden-app 2026-11-01 --apply
```

Your to-do list stays exactly as it is today and everything else goes back to that day; an item you were waiting on
that was in the list that day and was deleted since, still open, comes back. Anything else restore leaves out, it
lists. The preview ends with the command to apply it, `--from` naming the version it was computed from: if `STATE.md`
changes before you run it, it refuses and you preview again.

`--apply` writes the result as a new commit (history is never rewritten) and logs it in `review-log.md`. The librarian
then folds the notes written since that day into the restored file on its next run; add `--keep-checkpoint` when those
notes are what it misread. While a nightly job is writing in the project's memory it refuses at once; try again later.
If a restore is stopped halfway (the machine slept), `brunna state restore garden-app` finishes it. Run it on the hub
machine.

## Pushing a sandboxed project

A sandboxed project's sessions can't reach your credentials, and nobody should run `git push` in its folder: your git
would read that repo's `.git`, which the project can write, and run its hooks and settings as you, outside the sandbox.
So the platform pushes for it (docs/design/platform-push.md).

**From the project's session.** The agent runs, in the project's folder:

```bash
brunna push              # the branch checked out; or: brunna push feature-x
```

It asks the platform to push that branch at its current commit and waits up to 90 seconds (`--wait <s>`, `--no-wait`)
for the answer: pushed (exit 0), refused with the reason and what to do (2), failed (1), or not answered yet (75; the
outcome comes as a letter). Only the project's sessions can ask: the request folder (`<push_dir>/<project>/`, outside
every workspace) is writable from its session sandbox and from nothing else of the project's (its services and jobs,
the platform's runs, `brunna agent`, `cap-run`). Codex sessions in sandboxed projects aren't served yet, so they can't
ask. In a sandboxed project with `push_on_merge: true`, `brunna merge-branch` asks the same way for the default branch.

What the platform pushes is yours to say, per project, in its registry entry (owner-only, like the rest of `enforce`):

```yaml
enforce:
  sandbox: true
  git_push:
    branches: all            # none (the default): nothing; others: every branch but the default; all
    emails: [1234+me@users.noreply.github.com]   # what a pushed commit's author and committer may be
```

`brunna push setup garden-app` sets it up: it asks what may be pushed, makes the platform's push key for that repo (a
write deploy key, added with your `gh`; GitHub only), asks with which email, writes the field, and sets the repo's
commit identity to that email. Before your `gh` login is used it says so: which gh account, on which repo, that the
key has write access to that repo only, that the platform keeps the private key in its secrets folder (not in the
cloud backup) and uses it only to push the branches the project's sessions ask for, after the checks below, and how to
undo it (`brunna push setup garden-app --revoke`, which deletes it at GitHub and here). Then it asks `[y/N]`, and only
`y` or `yes` goes on. Giving the branches yourself (`--branches others|all`) is your yes: the same text is printed and
nothing is asked. `--yes` alone, or a run with nobody at the terminal, never makes a key: it leaves the push at `none`
and gives you a to-do to run setup yourself. Onboarding works the same way: without `--push` a sandboxed project starts
at `none` with that to-do, whatever its remote's visibility; `brunna connect` asks, and an `others` or `all` typed
there is followed by the same text and `[y/N]`. On a public remote every branch it may push is published as soon as it lands, and
`others` keeps only the default branch's CI and deploys yours. Before anything leaves, the platform checks every new
commit and file, not only what a diff shows: fast-forward only (no force, tags or deletes), the commit asked for and
nothing newer, no submodules, Git LFS or signed commits, size limits, no change to any forge's CI files unless
`enforce.git_ci`, the commit emails, the built-in secret rules plus gitleaks when installed (8.19 or newer), the values
of the project's declared secrets, and on a public remote no private project name or your home path. The project is
told which check refused and how to fix it; what only you can fix (the branch isn't allowed, no email list, the push
key, the remote's own rules) becomes a to-do for you. The push key is the platform's own, one per repo, never your
credential.

**Yourself.** The owner form, from the hub's folder or any folder that isn't a sandboxed project's:

```bash
brunna push garden-app feature-x     # or no branch: the one checked out
```

`brunna push --owner garden-app feature-x` is the same and works from anywhere. Inside a sandboxed project's folder
(its workspace or a worktree of its sessions) the first word after `brunna push` is always a branch, the session's
request, so a branch that happens to share a project's name is never read as one: the plain owner form applies only
outside every sandboxed project.

It sends only to the remote in the project's registry entry (`paths.origin`). The project's own sandboxed job bundles
the branch; your git then pushes it from a copy brunna keeps under its state folder, never from the project's folder.
Before anything leaves, it shows the commits (author, email, subject), the changed paths, any author email the remote
hasn't seen before, and every check above as a flag. A push that passes every check asks once; `--yes` answers that
question (a script, say). A failed check is pushed past only by your interactive `y` to "push anyway?", never by
`--yes`. Run inside a project's sandbox, it refuses before contacting anything: run it in your own terminal.

It only fast-forwards: no force, no tags, no deletes, one branch at a time. A branch the remote has moved past is
refused: merge or rebase in the project first. The CI check doesn't stop the workflows already there from running the
pushed code (its scripts and tests): read the changed paths before you say yes. A remote with no branches yet is
refused too (it has no default branch to compare with): give it a first commit on the forge, such as a README, then
push. The project's own `origin/<branch>` catches up at its next fetch. Run it again if the remote moved while you
read: it pushes only onto what it showed you.

## Releasing a sandboxed project

A sandboxed project's sessions aren't meant to reach gh, and `brunna push` never pushes tags. Archives such as Zenodo take their
copy when a GitHub *release* is published, not when a tag appears, so you make the release, in your own terminal:

```bash
brunna release garden-app v1.0.0 --title "First release" --notes-file notes.md
```

It tags a commit that is already on the remote: the default branch's tip, or `--target <branch|sha>` (4 to 64 hex
digits are a commit, refused if a remote branch has that very name; anything else a branch the remote has); never an
unpushed commit. Push first (`brunna push garden-app`). In order:

1. **The plan:** the repo and whether it is public, the tag, the commit (subject, author, date), the commits since the
   last tag, the title (the tag unless `--title`), the notes (`--notes-file <file>` or `--notes <text>`; without them
   the release has none; shown whole, so capped at 200 lines and 32 KB), and always a warning: if Zenodo (or another
   archive) is connected to the repo, publishing makes a permanent archived copy with a DOI that can't be withdrawn (a
   `.zenodo.json` or `CITATION.cff` in that commit is named as a sign one may be).
2. **The gh account** it read with, and what it read (the account's name, and that no release of that name exists
   yet: reads only), then what it will create on which repo, then `[y/N]`. Only your typed `y` publishes: `--yes`
   isn't taken, and unless both input and output are a terminal it refuses before contacting anything, because a
   release can't be taken back (watchers are notified and connected services run at once).
3. **The tag is pinned:** after your yes it checks again that no release of that name exists, then makes the tag at
   exactly the commit it showed. A tag already at that commit is used (a lightweight one left by a run that stopped,
   or someone's annotated one: the plan says which); a tag at another commit, already there or made meanwhile, stops
   it with nothing released.
4. **The release** is made on that tag (`gh release create --verify-tag`). If that fails, the tag stays at the commit
   and running the command again continues from it.
5. **Read back:** only when the remote's tag still names the commit you were shown is the release recorded and the
   project sent a letter with the link. If it names another one, it says plainly that the release went out on a
   different commit and exits 3 (look at it on GitHub; an archive may already have its copy).

It refuses a release of that name (a draft included), a remote that isn't on GitHub, and running where it can tell it
is inside a sandbox or a coding agent's session (a guard against routine use, not a wall against an agent that already
runs as you). One window stays: between the pin and the release, and after the read-back, someone with write access to
the repo can move the tag, since GitHub's release create has no compare-and-swap. Only someone who could publish a
release directly can do that; a tag ruleset on the repo that restricts updating and deleting tags closes it.


## Switching a sandboxed project's git onto the platform (not finished yet)

The git broker lets a sandboxed project's sessions, services and jobs write its git only through the platform. **It
isn't finished:** until it is, `rebuild` refuses every project and doctor says why. Once it is, switching a project on
takes these steps, all yours, in your own terminal, from the hub's main checkout:

1. Set `enforce: {git: platform}` in the project's registry entry (a field only you set), then `brunna config apply`.
   From here its git writes fail loudly ("switched on, not rebuilt") until step 4.
2. `brunna git-broker checks`: runs the fence checks the platform's copy of each coding agent needs a pass of and
   doesn't have one yet. They can take long, and they make model runs.
3. `brunna git-broker rebuild <project> --check`: what the rebuild would do and anything that stops it (open sessions
   and programs in its folders, worktrees the platform doesn't know, the broker service not answering…). It writes
   nothing.
4. `brunna git-broker rebuild <project>`: its repos rebuilt into ones the platform's git owns, the old ones kept.
5. `brunna doctor`: its row says when it was rebuilt.

To switch it off: `brunna git-broker off <project>` (asks for a typed yes), then take `git: platform` out of its entry.
While the rebuild's record stands, editing the registry alone doesn't switch it off. Try it first on a throwaway
project. Design: docs/design/git-broker.md.


## Services

```bash
brunna service list --available            # the catalog
brunna service add <url | name>            # shows what it asks for, then installs it in its sandbox
brunna service callers <name> <project>…   # who may call it (a sandboxed project only when named)
brunna service run <name> -- <args…>       # its CLI, as you or as the folder's project
brunna service update <name>               # by hand; new release tags are taken every night
brunna service secret <name> <SECRET>      # a key it asked for (the value on stdin)
brunna service remove <name> [--purge]
brunna service init / check                # making one: docs/service-authors.md
```

A project uses a service by consuming it in its registry entry (`consumes: [{contract: service, from: <name>, v:
<interface>}]`); its next session has the tools. More: [docs/services.md](services.md).


## brunna inside a Claude Code session

`brunna surface --runtime <name> --session <id> --cwd <folder> --json` is what a surface adapter reads: what brunna
shows and offers inside one coding agent session (contract `contracts/session-surface.v1.schema.json`,
docs/design/agent-surface.md). You don't run it yourself; it is listed under `brunna help all`. It is read-only, and
it answers only for a session whose hooks recorded it (`served: false` with a `why_not` otherwise).

Its first adapter is the Claude Code mod in `integrations/claude-code/`. It draws a band above the prompt while
something needs you, and a "needs you" pane. It adds `/inbox` and `/brunna`, which only fill the prompt box. To install
it, type this once at the prompt of a Claude Code session in a terminal, with `<hub>` the folder brunna is installed in:

```
/plugin install brunna --marketplace <hub>
```

It is read from that folder, so after `brunna upgrade` a `/reload-plugins` picks up the new one. Nothing in brunna
installs it for you, and nothing brunna guarantees depends on it (integrations/claude-code/README.md).
