# Contributing to brunna

Thanks for looking. brunna is run day to day on one machine by its author, so the bar for a change is that it keeps
working there and on any other install. A few rules keep it that way.

## Before you start

Read [AGENTS.md](AGENTS.md): it is the rulebook every coding agent working in this repo follows, and it applies to
people too. The design documents behind each part are in [docs/design/](docs/design/). For anything larger than a fix,
open an issue first and say what you want to change and why.

## The rules that matter most

- **Tool neutrality.** Tool-specific syntax (a coding agent's flags, settings format, model names) lives only in the
  adapters (`bin/runtime_<name>.py`, `bin/provider_<name>.py`). Everything else uses the neutral interfaces in
  `bin/runtime_ports.py`. `tests/test_runtime_boundary.py` and `tests/test_tool_agnostic.py` check this.
- **No paths, names or personal data in code.** Paths, names and the owner come from `bin/hubconf.py` (settings in the
  instance's `brunna.json`). Never hard-code a home directory, a project name or a person.
  `tests/test_personal_boundary.py` checks this.
- **English in code, comments and docs.** Text the owner reads goes through the catalog (`_()` in Python, `hub_msg` /
  `hub_say` in shell); translations live in `locales/`. No other place may contain Chinese text
  (`tests/test_i18n_static.py`).
- **Python 3.13, through the platform's Python.** Run scripts with `bin/py`; build it once with `bin/setup-python`
  (needs [uv](https://docs.astral.sh/uv/)).
- **Tests before rewrites.** When you change behaviour that no test covers, first add a test that pins today's
  behaviour, then change it. Behaviour visible from outside is pinned by golden files under `tests/fixtures/`;
  regenerate them only on purpose and check the diff.

## Checks

```bash
bin/setup-python     # once
bin/lint             # ruff, pyflakes rules only
bin/run-tests        # every test, in parallel, under a throwaway HOME
bin/linux-test       # the same suite in a Linux container (Docker)
```

CI runs `bin/lint`, the tests on Linux (in Docker and on a real Ubuntu runner) and on macOS, the installer on both, and a
gitleaks scan, on every pull request.

`bin/run-tests` runs the suite as a zh-Hant instance, and CI runs it as an English one on macOS and on Linux
(`bin/linux-test`), so a test that
assumes the instance's language fails in one of them: a test that checks text in one language sets that language
itself (`BRUNNA_LANG_UI` / `BRUNNA_LANG_CONTENT`).

## How changes reach main

Contributions come as pull requests: fork, branch, open a PR. A PR merges only when every CI job passes (lint, the
Linux and macOS test suites, the installer, the secret scan). The maintainer works in git worktrees and lands changes
with `brunna merge-branch`, which runs the full suite before it moves main, then pushes main directly; CI runs again
on the push. Nobody can force-push or delete main.

## Commits

Commit titles follow [Conventional Commits](https://www.conventionalcommits.org/):
`<type>[(<scope>)][!]: <description>`, where type is one of feat, fix, perf, refactor, test, docs, build, ci, chore or
revert. A breaking change adds `!` and explains itself in a `BREAKING CHANGE:` paragraph. Release notes are generated
from these titles with [git-cliff](https://git-cliff.org/) (`cliff.toml`), so the description should say what the
change makes different for a user.

A title never carries the work's own bookkeeping: a design document's step or slice, a review round, "the review's
findings", an open point's letter, what the owner answered. Someone reading the history or the release notes has seen
none of that. Say what the change does (`fix(mcp): a cancel before the answer also stops the service's call`, not
`fix(mcp): the review's findings on step 13b`); where it came from goes in the body. The commit-msg hook and
`brunna merge-branch` refuse such titles in this repo (`bin/commit_title.py`).

A commit that fixes something a user should upgrade for quickly, a way past a protection brunna promises, also ends with a
`Security:` footer, whatever its type. It is listed first in the changelog, under `### Security`, and machines that run an
older release tell their owner of it (bin/upgrade.py reads only whether that heading is there). The title and the
footer are public before most people have upgraded: they say what is protected ("a project's letters can't be sent in
another's name"), never how to attack it.

## Releasing

Versions follow the commits: `feat` raises the minor version, `fix` and `perf` the patch, `!` the major
(`git cliff --bumped-version` says which). Nothing in `CHANGELOG.md` is written by hand.

1. `git cliff --tag vX.Y.Z -o CHANGELOG.md`, and commit it as `chore(release): vX.Y.Z` (through
   `brunna merge-branch`).
2. `git tag -a vX.Y.Z -m vX.Y.Z` on that commit, and push the commit and the tag. `brunna --version` reads the tag.
3. `gh release create vX.Y.Z --title "brunna X.Y.Z" --notes "$(git cliff --latest --strip header)"`.
4. The shared OAuth client (`oauth/client*.json`; docs/design/platform-credentials.md C2a), when the release adds or
   changes a document, or is the one that adds `oauth/published`:
   - **Before tagging**, publish the documents from the release commit. Open a pull request in
     `brunna-dev/brunna-dev.github.io` that copies `oauth/client*.json` exactly as they are in that commit, review its
     diff, and merge it.
   - A change to a security field (`client_id`, `redirect_uris`, `client_name`, `grant_types`, the auth method fields)
     is a new document, `oauth/client-2.json` with that URL as its `client_id`, never an edit of a published one. The
     old document stays published. The Pages workflow publishes every `oauth/client*.json` it finds, each checked on
     its own, so it doesn't change.
   - Run `brunna credentials check-published` on a machine at the release commit. It must say the published document
     matches.
   - `oauth/published` ships only in a release made after that check passed, and is never added before.

Users upgrade only to tags (`brunna upgrade`), so a fix merged on main reaches them only when it is released. Release
whenever main has user-visible changes (anything `git cliff --unreleased` lists), rather than holding them back. What
`brunna upgrade` shows a user before moving is the release's `CHANGELOG.md`, with the breaking entries first, so a
breaking change needs its `BREAKING CHANGE:` paragraph to say what the user has to do. A release must keep
`bin/upgrade.py --steps --from <ref>` working: the version a user upgrades from runs it after moving the checkout.

## License

By contributing you agree that your contribution is licensed under [Apache-2.0](LICENSE), like the rest of the project.
