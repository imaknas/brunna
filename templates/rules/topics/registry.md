<!-- about: before changing this project's registry entry (a manifest.update): its services, jobs, tests, model and agent calls, data or credentials -->
## Changing this project's registry entry (manifest.update)

What the platform runs and keeps for this project (services, jobs, tests, model and agent calls, data, credentials) is
declared in its registry entry; `brunna manifest`, run in this project's folder, prints it. To change it, send only the
part of the entry that changes, as YAML:

    brunna send --to brunna --type manifest.update --text "<the changed fields>"

It is merged into the entry: a mapping key by key, while a list (`secrets:`, `services:`, `jobs:`, `tests:`) or a
value replaces what was there, so send the whole list; `<field>: null` removes a field. Leave `v:` out: a letter with
`v:` is the whole entry and replaces it. `brunna manifest` prints the entry as a letter is merged onto it: copy a list
from it, change it, and send that one field back. The result is returned if it doesn't validate; `type`, `enforce`,
`network`, `allow_write`, `privacy`, `metered_models`, `paths` are security fields, and a letter that changes them is
returned whole: instead write to brunna with `--type request` and explain why, and {{owner}} confirms.
