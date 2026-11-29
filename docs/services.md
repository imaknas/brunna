# Services

Services are programs with a CLI and an MCP server that brunna installs, runs in a sandbox, and lets your projects'
agent sessions call ([docs/service-authors.md](service-authors.md) says how to make one;
[docs/design/service-ecosystem.md](design/service-ecosystem.md) is the design).

## Add one

```bash
brunna service list --available          # the catalog below, and the withdrawn
brunna service add the-crucible           # by name, at its newest release out three days
brunna service add https://github.com/someone/their-service.git --ref v1.2.0   # any repository
```

`add` shows what the service asks for (models, secrets, the hosts it reaches) before anything is installed. On
macOS and Linux alike a service reaches only those hosts, through the platform's proxy; where that can't be done (a
Linux kernel that refuses what it needs: `add` and `brunna doctor` say why) it gets no network at all. Then
let a project use it: its registry entry's `consumes: [{contract: service, from: <service>, v: <interface>}]` (a
session can send that as a `manifest.update`), and, for a sandboxed project, `brunna service callers <service>
<project>`. The project's next session has the service's tools.

## Data from before

Used a service on its own before adding it here? Its installed copy starts with fresh data. If it declares an import,
`brunna service import <name> <folder>` brings the old data in: the folder (where it kept its data, never your whole
home) is checked and what it holds shown first, a copy is made that the service can only read, and the service's own
import runs on it in its sandbox, with no network. Stop the old copy first. Nothing is undone after.

## New releases

A service added at a release tag follows its author's releases. How, per service (`brunna service follow <name>`):

- `tags` (the default): the daily update job takes a new release on its own once it has been out three days (its tag
  naming the same commit all that time). The wait leaves time to withdraw a bad release before anyone installs it,
  for instance one pushed from an author's account someone else got into.
- `notify`: you are told once of each new release (out three days); `brunna service update <name>` takes it.
- `none`: it stays where it is.

`brunna service update <name>` always takes what you ask at once. An update that asks for more than you granted (a
host, a secret, a stronger model, asking you), changes the interface's major, or follows a tag that moved waits for
you whichever way it follows.

## The catalog

`catalog/services.yaml` in brunna's repository: services you can add by name. `brunna service list --available`
shows them, and the withdrawn ones after them. A service's outbound network is confined to the hosts it names, on
macOS and Linux alike.

**To be listed:** a public repository with a release tag; a pull request that changes only `catalog/services.yaml`
(the name, the repository's URL, one line of what it does, and its GitHub id: `gh api repos/<owner>/<repo> --jq
.id`); a manifest whose `network` names only what the service needs; `what` saying what it does; a name that is its
manifest's, isn't taken or withdrawn, and doesn't pass for another service's. First come, first listed. The pull
request's check installs and tries it on macOS; the reviewer reads what it says it does, its network list and its
name.

**What a passing check says:** that the service installs, its CLI and MCP server answer and its tools fit the rules:
that it works, not that it is safe (its code can tell it runs in a check). What keeps you safe is the sandbox, the
network list you grant, the three days, and withdrawals. A listed service's author can release new code at any time
within what you granted.

Every listed service is checked again each week at its newest release, and its GitHub id compared with the listing's
(a repository registered anew under an old name has another). Services that aren't listed are found by the GitHub topic
`brunna-service`; any of them can be added by URL.

## Withdrawn

`catalog/withdrawn.yaml`: services taken off the catalog, never deleted from it (a withdrawn name or repository isn't
listed again). Your platform reads it every day from brunna's newest release, so a withdrawal reaches you without an
upgrade. A withdrawal names a repository (whatever address you added it from) or only some bad commits (then the
service may still move to a release that isn't one of them).

- `unmaintained` (its repository gone or archived, or its check failing week after week): it keeps running as it is
  and is no longer updated.
- `unsafe` (found doing harm, or its author's account taken over): it no longer runs, you are told, and `add` refuses
  it. `brunna service remove <name>` removes it; `brunna service keep <name>` runs that commit anyway (asked, and
  never updated while kept; the keep ends when the withdrawal is lifted).

`brunna doctor` lists a withdrawn service you have. **To report a service** that does something it shouldn't: an issue
in brunna's repository, saying which service, which release, and what it did.
