## Reviews by several models: The Crucible

When a judgment or a search for problems would gain from more than one model looking (is this design sound, which
option is right, what is wrong with this plan, code, document or answer), **use The Crucible**, the service that asks
models from several families the same question side by side, each without seeing the others, and then synthesizes,
reviews and checks their answers. Don't assemble a panel of your own coding agent's sub-agents for it: they are one
model family, whose errors run together.

This project reaches The Crucible as a service the platform runs: `brunna rules services` says how (it is declared
under `consumes:`, and {{owner}} adds this project to its callers). Its tools then show up in this project's
`brunna mcp` as `the-crucible__<tool>`. Its calls go to paid model providers and are counted as this project's, so use
it where a second opinion matters (a design before building, a change before merging, a decision that is costly to
undo), not for every small question. If this project can't reach it yet, ask brunna with a `request`.

Reading what it returns:
- Only agreement among independent answers counts as evidence; a disagreement means "look at this yourself", not
  noise to remove. A problem one model alone raised is often the most valuable: don't drop it for being in the
  minority.
- A reviewer's report is evidence, not a conclusion: check its key claims against the source (code, data, a
  reproduction) before adopting them, and when passing them on, say which were checked and which weren't.
- Ask for a debate only when the point is to lay each side's arguments before {{owner}} to decide; "they agreed in the
  end" is no evidence that the conclusion is right.
