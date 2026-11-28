# Services

Services are programs with a CLI and an MCP server that brunna installs, runs in a sandbox, and lets your projects'
agent sessions call ([docs/service-authors.md](service-authors.md) says how to make one;
[docs/design/service-ecosystem.md](design/service-ecosystem.md) is the design).

## Add one

```bash
brunna service list --available          # the catalog below
brunna service add the-crucible           # by name, at its newest release
brunna service add https://github.com/someone/their-service.git --ref v1.2.0   # any repository
```

`add` shows what the service asks for (models, secrets, the hosts it reaches) before anything is installed. On
macOS a service reaches only those hosts, through the platform's proxy; on Linux its outbound network isn't confined. Then
let a project use it: its registry entry's `consumes: [{contract: service, from: <service>, v: <interface>}]` (a
session can send that as a `manifest.update`), and, for a sandboxed project, `brunna service callers <service>
<project>`. The project's next session has the service's tools.

## The catalog

`catalog/services.yaml` in brunna's repository: services you can add by name. Until a service's outbound network
is confined on macOS (design step 7); on Linux it isn't, and a listed service is reviewed with that in mind.

None yet: the first entry, the maintainer's multi-model review service, is listed once it has a release tag. Until
then it can be added by its URL.

**To be listed:** a public repository with release tags, `brunna service check <url>` passing, and a manifest that
says what it reaches; open a pull request adding it to `catalog/services.yaml`. Services that aren't listed are found
by the GitHub topic `brunna-service`; any of them can be added by URL.
