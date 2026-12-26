# A project's own service, run from a prepared copy

Status: r2, 12-26, built (`bin/service_copies.py`); off until a project sets it. The owner decided the direction on
12-26: a new version of a project's own service is taken up only once its setup has passed; a failing one leaves the
version before in place and the project is told.

> r2 follows r1's blind review. Blocking in r1: the copies lay where every sandboxed project could read them; a copy still
> in use could be taken for a stopped run's and removed; raising the interface took the service away from everyone until
> the next copy. Also changed: the main branch, not HEAD; holds of their own; the live folder and a copy of the same
> commit are two versions; a killed preparer's setup keeps the lock; low disk isn't the version's failure; no relay
> starts a preparation.

## What went wrong

A project's own service (kind 1 in service-ecosystem.md) runs in the project's live folder. Its manifest's `setup` is
run only for an installed service. On 12-26 a project merged a commit that raised a package (its lock file changed);
within a minute the open sessions' relays started the new code (step 11's swap) in the live folder, whose packages were
still the old ones, and every call that needed the new package failed until somebody synced by hand. Running `setup`
in the live folder is no fix:

- servers of the version before still run from the same packages, and Python loads modules late;
- a setup made for running (`--no-dev`) removes what the project's own developers keep there;
- the live folder also holds work in progress: a half-edited file reaches every consumer at the next start.

## What a live folder gives that a copy doesn't

Both services in use today read things next to their code that are not in git: settings and keys (`.env`, a local
settings file) and data (a database, uploads). A plain copy would start with no keys and a new, empty database, and
nothing would say so. `BRUNNA_SERVICE_STATE` can't be used for this: it tells a service it is installed, with its keys
in the environment. So a copy is used only when the project says its service can run from one, and the service is told
where the live folder is.

## The design

**Opting in.** The project's `provides` item for its service takes `copies: true`:

    provides: [{contract: service, v: 1, copies: true}]

It is in the registry, not the manifest: it says how the owner's own project is run here, nothing an installer of the
service needs. It is no security field: the project's code already runs with the owner's rights from its live folder,
and `setup` is that same project's committed command. Without it, everything is as before. On a sandboxed project the
registry refuses it (its setup would have to write outside its folders; no such service exists).

**What the service is told.** `BRUNNA_SERVICE_FOLDER`: the project's live folder, set for every own service, copy or not
(its setup too). Settings, keys and data are found there; when the variable is absent (a session opened before the
platform knew it) the service uses its own folder, as before. A project sets `copies` only once its committed code does
this for everything it reads or keeps outside git.

**Where.** `<services_root>/.copies/<name>/`: the services root is denied to every sandbox already, and nothing in it is
backed up unless listed. In it `<commit>/`, `ready/<commit>` (written last: only a commit named here is a finished copy),
`inuse/<commit>` (shared locks), `current.json` `{commit, previous, at}`, `failed.json`, `build.lock`, `build.log`.

**Preparing** (`service_copies.prepare`; `brunna service prepare <name>`):

1. `build.lock`, without waiting; held: the holder looks at the main branch again when it is done. The setup inherits the
   descriptor, so a preparer killed outright leaves the lock held until its setup has ended.
2. The commit of the project's main branch (`project_git` `rev --base`), whatever is checked out. A finished copy of it
   is used again; one that failed waits until it is due.
3. Under 10 GB free nothing is made: said as the platform's problem (the job fails), not counted against the version.
4. The commit is exported to its final path (a virtual environment holds absolute paths), its manifest checked. An
   interface other than the registry's `v` waits until the registry's changes, and the project is told; the copy in use
   goes on at its own interface.
5. Its `setup` commands, with the environment the service gets and nothing of the caller's, 30 minutes in all, each in a
   process group killed at its end.
6. The exported files and their folders are made read-only; what setup made isn't touched. A service that writes next to
   its code fails visibly instead of losing it with the copy.
7. Its MCP server is started twice, once with a minute (nothing of a new environment is in the disk's cache), once within
   the time a session gives it.
8. `ready/<commit>`, then `current.json`; then copies that are neither current, nor the one before, nor held are removed.

**Failing** in 4 to 7: the copy is removed, the current one stays, and the project gets one `request` per commit with the
end of the log. Tried again hourly up to three times, then daily, or at once with `--again`; `brunna service list` shows it. A copy uses things outside itself (an interpreter, a node
version); when one of them is gone the copy no longer starts, and `--again` makes another of the same commit
(`<commit>-2`) beside it. A served copy whose manifest a newer platform refuses is reported the same way, and the
service isn't started from the live folder instead.

**When.** `merge-branch` starts it in a process of its own after main moved (never from inside a sandbox). The platform
job `brunna/service-copies`, every 15 minutes in the background, takes the rest, and removes the copies of a project that
no longer wants them. An open session's relay starts nothing: it reads `current.json` once a minute.

**Running.** The service's folder, words, interface and `drain` come from the current copy. The relay's version of it is
the copy's, so a session moves when a copy is ready and not before; from the live folder to the copy of the same commit
too. A server and a CLI run hold their copy. No copy yet: the live folder, as before, and `service list` says so.

## What changes for the project

- Uncommitted work and other branches no longer reach consumers.
- In a copy there is no git repo, and the working folder isn't the project's: `brunna send` needs `--from`, and `brunna
  complete` or `cap-run` must be run from `BRUNNA_SERVICE_FOLDER`.
- The new version is started twice against the live data before it serves: starting must not change data in a way the
  version before can't read (as `drain` already asks). Submodules aren't in a copy.
- Sessions opened before the platform had this go on as before until they are restarted.
- A new version is served some time after its merge: as long as its setup and two starts take.

## Order

1. Built, `copies` off everywhere.
2. The project that asked reads `BRUNNA_SERVICE_FOLDER`, then sets `copies: true` by manifest.update.
3. The other own service when its project wants it.
