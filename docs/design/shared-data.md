# Reading another project's data

Status: draft r1 (11-29), not reviewed, nothing built. Asked by hetero-compute (letter m11291522-0f9e, 11-29): a project
that hands a compute job to another needs to pass inputs of hundreds of MB to 10 GB (virtual-cell's `.h5ad` files) and
get outputs of a few MB back; an MCP tool returns at most 16 MB, and projects can't read each other's folders. The owner
(11-29): every project is on the same machine, so give a location instead of moving files.

## The decision

No exchange mechanism: no shared folder the platform copies into, no relay through the bus or the platform. A project
that has data for another project **declares the folder and who may read it**; the reader is given that folder's
location and reads it where it is, read-only. Nothing is copied, so a 10 GB input costs nothing.

- A reader that isn't sandboxed can already read the folder; the declaration only records it (so the platform knows the
  folder is shared, keeps it through a rename, and checks it exists).
- A sandboxed reader can't: its sandbox denies every other project's folders (`policy.other_projects`). The grant opens
  exactly that folder, read-only, in every place the reader's policy is rendered (its sessions' settings, its services
  and command jobs under `bin/isolation.py`, its confined agent runs). That widens a sandbox the owner set, so it waits
  for the owner, as `allow_write` does.
- Never a write into another project's folder. Results go the other way by the same rule: the project that made them
  keeps them in a folder of its own and shares that with the one that asked.

## The shape

The producer, on one of its `data:` entries (docs/design/project-data.md), names who may read it:

```yaml
# virtual-cell
data:
- path: ~/workspace/virtual-cell/data/processed
  what: the cleaned Replogle datasets
  backup: false
  why: rebuilt from data/raw
  readers: [hetero-compute]
```

```yaml
# hetero-compute: one folder per caller, so callers don't see each other's results
data:
- path: ~/workspace/hetero-compute/results/virtual-cell
  what: finished jobs' outputs for virtual-cell
  readers: [virtual-cell]
```

The sandboxed reader, in its own entry, the owner's field:

```yaml
# a sandboxed reader
allow_read:
- ~/workspace/virtual-cell/data/processed
```

- `readers` is the producer's consent: changed with `manifest.update`, no owner step. It gives nothing to a sandboxed
  reader alone.
- `allow_read` is a security field (manifest.update can't change it; a project asks brunna with a `request`, the owner
  confirms, as for `allow_write`). It gives nothing alone either: the grant is rendered only for a path that a
  producer's entry shares with this reader. An unsandboxed reader needs no `allow_read`.
- The path rules: a shared path is inside the producer's own workspace or one of its own `data:` paths, never the
  workspace root itself, never a folder holding `.git`, the project's rules files, `.agent-memory`, `.env*` or a
  declared secret (`policy.secret_paths`, `credential_names`); `registry.py check` refuses one that does. A folder, not a
  glob. The same spelling rules as `data:` (`~/…` or absolute, no `..`).
- Job and run outputs stay where the producer keeps them; the reader copies what it wants to keep into its own folder.

## How a job passes a file

The job (hetero-compute's `docs/job-contract.md`) carries a path and its sha256, never the bytes:

- the caller writes the input under its shared folder, finished before it is named (written elsewhere, then renamed in),
  and sends `{path, sha256}`;
- the worker reads it, checks the sha256 first (a producer may change its folder at any time: the hash is what makes
  the job's input fixed), refuses a mismatch;
- the worker writes outputs under `results/<caller>/<job id>/`, the same way (renamed in when complete), and names them
  with their sha256 in the letter it sends when the job ends.

Public data stays as hetero-compute planned: a public URL and a sha256, fetched by whoever runs it. The worker's own
devices on other machines (a PC, a laptop) are hetero-compute's transport; the platform has no part in that.

## What the grant gives, and what it doesn't

- The reader gets at most what the producer chose to put in the folder. A producer could put anything it can read there
  (an unsandboxed one could copy another project's files in): the grant is as trustworthy as the producer, which is why
  the producer names its readers and the owner confirms each sandboxed one.
- Symbolic links inside the folder: Seatbelt and Landlock check the path a link resolves to, so a link out of the folder
  reads nothing the grant didn't open. Each adapter's conformance gets a probe for this.
- Hard links: a hard link into the shared folder to another of the producer's files would be readable. Only files the
  producer itself could link; open below.
- Writing: none. Every adapter renders the grant read-only, and the folder stays in the reader's `deny_write`.

## Per adapter

The grant is an exception inside a folder already denied:

- Claude Code's settings: an `allowRead` inside a `denyRead` wins (`runtime_claude`, `session_settings` comment). But the
  `credentials.files` deny the same function writes for `_unread` (every other project's folder included) holds whatever
  any file allows: it must leave a granted folder out, or name other projects' folders without it. To be measured.
- Seatbelt (`bin/seatbelt.py read_denies`): a read allow for the folder after the denies (later rules win).
- Landlock (`bin/landlock.py denied`/`read_roots`): the denied list stays, the granted folder is walked into and allowed
  whole; nothing outside it under the other project's folder.
- A runtime or adapter that can't express the exception says so (`runtime_ports.Unsupported`, doctor) and the grant is
  not rendered there; the reader is told it can't read the folder, never left to fail on a permission error.

## Steps

1. Registry: `readers` on `data:` entries, `allow_read` as a security field, the path rules, `registry.py check`; a
   project rename rewrites both (`bin/rename-project.sh`). `brunna manifest` shows a project what is shared with it.
2. Policy: `policy.read_grants(name)`, the folders both sides agree on; each adapter renders them (above), with a
   conformance probe each (reads inside, can't write, can't read beside it, a link out reads nothing).
3. Checks: `brunna/data` reports a shared folder that is gone, and a grant whose producer no longer shares it.
4. Docs: `docs/design/project-data.md` and the project rules that explain `data:`; the rules section on credentials
   points out that a shared folder is never a place for secrets.

## Open

- The Claude Code `credentials.files` deny (above): how a granted folder inside another project's folder is left out.
- Whether Seatbelt lets a sandboxed producer make a hard link to a file it can't read; if it does, a sandboxed producer
  could share a file it couldn't read itself.
- Installed services (other people's, docs/design/service-ecosystem.md) reading a caller's file: not in this design. A
  service's tools take text; a file from a caller would need the same grant made per call, which waits for a real need.
