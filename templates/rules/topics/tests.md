<!-- about: before running this project's tests, or declaring them -->
## Tests

- While you work, run the tests that touch what you changed (one module, one file, `-k`), not the whole suite.
- For the whole check, `brunna test`: it runs this project's declared test tiers (the registry's `tests`) on an
  exported copy of your worktree, uncommitted changes included, in a fresh environment; a tree that already passed is
  not run again. On a failure it prints the tail and the path of a file with the complete output: read that file
  rather than running again to see more.
- The tiers declared for `merge` are run by `brunna merge-branch` after its rebase, so there is no need to run them
  yourself just before merging. Write your memory note and your report before you call it, not after: it blocks
  while the tests run.
- A project with no declared tests has none run at merge. Declaring them is a registry change (a manifest.update,
  `brunna rules registry`): `tests: [{tier, run, when, paths?, jobs?}]`, `code`, `inputs`
  (docs/design/test-waiting.md B1 in brunna).
