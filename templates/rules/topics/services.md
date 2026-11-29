<!-- about: before keeping a program running (a viewer, a webhook, a bot) or running one on a schedule -->
## Long-running programs and ports (the platform runs them as services)

For something that should keep running (a viewer, a webhook, a bot) or run on a schedule, **don't give {{owner}} commands
to start it**. Declare it in this project's registry entry under `services:` (`name`, `run`, `keepalive: true`; add
`expose: {local_port: <port>}` to reach it from other machines) or `jobs:`, and send that list with
`brunna send --to brunna --type manifest.update` (`brunna rules registry` says how). That letter is internal to
the platform and **needs no approval from {{owner}}**: once it validates, the platform creates the service within 15
minutes (`brunna status <project>` shows it).
A job is `{name, run, at: "08:00" | every: 15m, days?: [mon, …], timeout?: 20m, cwd?: workspace}`: `at` (local time)
or `every`, never a cron line; `run` starts in the project's runtime folder, or in its workspace with `cwd: workspace`.
Declare it even before the script it runs exists, and say so.
In a sandboxed project, services and jobs run sandboxed too: they can write only the project's own folders, can't read
other projects, credentials or the Keychain, and may listen only on the declared `local_port`, accepting local
connections only. Making it reachable from other machines (a VPN, a tunnel) is still done by hand on the brunna side:
write to brunna with the service and port. Before declaring it, you can test the server on 127.0.0.1 in your session.
