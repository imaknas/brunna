<!-- about: before code that calls a model, or work that needs an agent reading and editing this project's files -->
## Model calls (the platform runs them)

When this project's code needs a model (classify, summarize, judge: a prompt in, an answer out), don't call `claude`
or a provider with the platform's credentials, and don't read `~/.claude`. Declare the call in this project's registry
entry, `models: {<name>: {tier: fast|standard|strong}}` (a manifest.update, no approval needed; the platform picks the
model for the tier), then call `brunna complete <name> [--schema <file.json>] < prompt`: stdout is the JSON result
(`structured_output` when a schema is given), exit 1 means refused or failed with the reason in `llm_error`. It works
from sessions, services and jobs, sandboxed or not. Before a prompt is sent the platform masks what looks like a
credential as `[redacted]`: a known key prefix (`sk-`, `ghp_`, `AIza`…) and a run of 20 or more letters, digits, `_`
and `-` mixing letters and digits, unless it reads as a name joined by `_` or `-` (`test_jobs_command_2`), and says on
stderr how many it masked. A prompt
about text that may hold such strings should tell the model a mask is the platform's, not a finding. When it fails, fail visibly: don't switch to another model or
provider. A provider billed per use is only used if {{owner}} allowed it for this project (`metered_models`, which
only {{owner}} sets); calls show per project on the platform's status page. To have one call served by a particular
model (e.g. a local model from another family as an independent reviewer), ask {{owner}} with `brunna send --to
{{owner_alias}} --type task`: {{owner}} pins it in the platform's settings, and your code and registry entry stay the same.

When the work needs an agent that reads and edits this project's files or fetches pages, not only an answer, declare it
in `agents: {<name>: {tier: fast|standard|strong, allow: [<permission rules>], timeout: 45m}}` (a manifest.update) and
call `brunna agent <name> [--schema <file.json>] < prompt`. Its `allow:` rules are its whole boundary: paths in them are
relative to the folder it runs in, and a sandboxed project's may name only the file tools and `WebFetch(domain:…)` for
its own `network:` domains. It loads no tool servers and has no mail. It runs in the project folder the call is made from
(the workspace or the runtime folder), never in a folder below it: a call from a linked worktree runs in the main
checkout. The job id comes first on stderr; when a tool call times out, reattach with `brunna cap-run --wait <id>`. A
command job that calls it needs `background: true` and a `timeout:` longer than the agent's timeout plus its time in
the queue. One call per project at a time, within daily minutes (`agents_per_day` can lower this project's share): a
call the platform refuses exits 126 with the reason on stderr, a run that refused or failed exits 1 with `llm_error`.
For an agent that gives back a tested, reviewed branch instead of editing this folder: `brunna rules delegate`.
