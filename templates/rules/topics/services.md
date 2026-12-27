<!-- about: before keeping a program running (a viewer, a webhook, a bot) or running one on a schedule, or using another project's tools -->
## Long-running programs and ports (the platform runs them as services)

For something that should keep running (a viewer, a webhook, a bot) or run on a schedule, **don't give {{owner}} commands
to start it**. Declare it in this project's registry entry under `services:` (`name`, `run`, `keepalive: true`; add
`expose: {local_port: <port>}` to reach it from other machines) or `jobs:`, and send that list with
`brunna send --to brunna --type manifest.update` (`brunna rules registry` says how). That letter is internal to
the platform and **needs no approval from {{owner}}**: once it validates, the platform creates the service within 15
minutes (`brunna status <project>` shows it).
A job is `{name, run, at: "08:00" | every: 15m, days?: [mon, …], timeout?: 20m, cwd?: workspace}`: `at` (local time)
or `every`, never a cron line; `run` starts in the project's runtime folder, or in its workspace with `cwd: workspace`.
Declare it even before the script it runs exists, and say so. `brunna runs` (the MCP tool `runs`) shows when each of
this project's jobs last ran and how it ended, `brunna runs <job>` what it printed: look there, rather than asking
brunna, whether a job that says nothing when all is well did run. `at` is the earliest time: the scheduler looks every
15 minutes.
In a sandboxed project, services and jobs run sandboxed too: they can write only the project's own folders, can't read
other projects, credentials or the Keychain, and may listen only on the declared `local_port`, accepting local
connections only. Making it reachable from other machines (a VPN, a tunnel) is still done by hand on the brunna side:
write to brunna with the service and port. Before declaring it, you can test the server on 127.0.0.1 in your session.

**Using another project's tools.** Another project's (or an installed service's) tools reach this project only as a
service the platform runs: declare `consumes: [{contract: service, from: <service>, v: <its interface>}]` in this
project's registry entry (a `manifest.update`), and the service's own entry must name this project among its `callers`
(that is {{owner}}'s to set: ask with a `request` to brunna). The tools then appear in this project's `brunna mcp` as
`<service>__<tool>`; the platform tells the service which project calls (so its costs are this project's). Never
register that project's MCP server in your coding agent's settings, or run its code from its folder: that skips who may
call it, and the service can't tell who called.

**A session with `brunna mcp` uses the `<service>__<tool>` tools**, not `brunna service run <service> -- …`: the CLI
runs a fresh process for each call, one at a time, without the jobs, the parallel calls or the answers kept past a
timeout the service's MCP server may have, so the choice decides cost and reliability. `brunna service run` is for
{{owner}}, scripts, and a coding agent with no MCP. When a service consumed or allowed just now isn't in your tool list
yet (the platform adds it within a minute, and tells your coding agent), reconnect `brunna mcp`, or ask {{owner}} to
reopen the session; don't take the CLI instead.

**Call a service's tool directly, however long it runs.** Don't take a service's own way of starting a job and
asking how it goes (a `start_job` and a `job_status` that waits) in its place: each such wait holds your turn, while a
direct call is the platform's to keep going. A coding agent that supports MCP tasks (Claude Code) puts the call in the
background, goes on with other work, and gets the result when it ends; with one that doesn't, the call waits as below.
Use the service's own job tools only where its tool says there is no other way to get what you need.

**A long service call goes on as a task.** A call still running after about five minutes (290 seconds) is answered with
a short text naming a task id, and goes on (up to two hours): get its result with `task_result` (it waits a few
minutes; call it again while it says the task is still working), its state with `task_status`, stop it with
`task_cancel`. A coding agent that supports MCP tasks gets the task itself and is told when it ends. Tasks end with
the session: a task id from before `brunna mcp` was reconnected answers that it was lost; call again.
