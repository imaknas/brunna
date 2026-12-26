# A project's own service, run from a prepared copy

Status: r1, 12-26, design. Nothing built. The owner decided the direction on 12-26: a new version of a project's own
service is taken up only once its setup has passed; a failing one leaves the version before in place and the project is
told.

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
and `setup` is that same project's committed command. Without it, everything is as today. A sandboxed project's
`copies` is refused by the registry check with the reason (its setup would have to run in its sandbox and write
outside its folder; no such service exists).

**What the service is told.** `BRUNNA_SERVICE_FOLDER`: the project's live folder, set for every own service, copy or
not (setup too). Settings, keys and data are found there. A service sets `copies` only once its committed code reads
that variable for all of them.

**Where.** `~/.local/share/brunna/service-copies/<name>/` (`hubconf`, a setting can move it; not under `.state`, which
is backed up: a copy can always be made again). In it: `<commit>/` (the code and what setup made), `inuse/<commit>`
(shared locks, as installed code has), `current.json` `{commit, at}`, `failed.json` `{commit, why, at, tries, told}`,
`build.lock`, `build.log`.

**Preparing a version**: `brunna service prepare <name>` (platform code, `bin/service_copies.py`):

1. Takes `build.lock` without waiting; held: exits, the holder finishes and then looks at HEAD again.
2. Reads the live folder's HEAD through `project_git` (`rev`). It is `current`, or it failed and isn't due: done.
3. Refuses under 10 GB free (counted as a failure).
4. Exports that commit (`project_git` `export`) into `<commit>/`, at its final path, since a virtual environment holds
   absolute paths. A folder with no `current` naming it, left by a stopped run, is removed first.
5. Reads the manifest **from the copy** and checks it: name and interface as the registry says.
6. Runs its `setup` commands in the copy, with the environment the service itself gets (`service_index.platform_env`),
   its own process group, 30 minutes in all; output to `build.log`.
7. Makes the exported files and folders read-only. What setup made is left alone (a package installer may hard-link
   its cache there). A service that would write its data next to its code fails visibly instead of losing it later.
8. Starts the MCP server once from the copy and completes the handshake within `START_S`, then stops it.
9. Writes `current.json` in one step (a temporary file renamed), removes `failed.json`.
10. Removes copies that are neither current, nor the one before, nor held.

**Failing** at any of 3 to 8: the copy is removed, `failed.json` is written, `current` is untouched, and the project
gets one `request` per commit with the step and the end of the log. The nightly-length causes (network, disk) are given
another go: at most 3 tries for one commit, an hour apart; then not until HEAD moves or somebody runs `prepare --again`.

**When.** The one command, started detached from three places, so that none has to be reliable:
- `merge-branch`, after main moved, for a project whose service has `copies`;
- a relay whose timer reads a HEAD that is not `current` (it reads it every minute already for a draining service);
- a platform job `brunna/service-copies` every 15 minutes, for a commit made another way with no session open.

**Running.** `service_index.services()` gives such a service `cwd` = its current copy, and takes its words, tools'
interface and `drain` from the copy's manifest. The relay's version of it is `current`'s commit, never HEAD, so a swap
happens when a copy is ready and not before. Its child holds the copy (`hold`), as an installed one's does;
`brunna service run` holds it for as long as the command runs. No copy ready yet (the first time, or the first one
failed): the live folder, as today, and `brunna service list` says so.

**Uncommitted work** in the live folder no longer reaches consumers. That is wanted; `brunna service check` in the live
folder is how an author tries it.

## What a service promises when it sets `copies`

In `docs/service-authors.md`: everything it reads or keeps outside git is found through `BRUNNA_SERVICE_FOLDER`; nothing
is written next to its code; `setup` needs no key and no question answered; two versions may run at once on the same
data (already promised by `drain`).

## Tests

A fixture project with a lock-like file its setup turns into an environment: the new version served only once prepared;
a failing setup keeps the old one, one letter; a server that doesn't start counts as a failure; two `prepare` at once
make one copy; a run killed in setup leaves nothing taken for ready; a held copy isn't removed; the variable names the
live folder; without `copies` nothing changes; no copy yet runs live; a sandboxed project is refused; the current
version's manifest decides the words.

## Order

1. Build, with `copies` off everywhere.
2. The project that asked reads `BRUNNA_SERVICE_FOLDER`, then sets `copies: true` by manifest.update.
3. The other own service when its project wants it.
