# CLAUDE.md

## brunna

This project runs on brunna, the platform on this machine that does the risky things for agents (pushing, model calls,
programs a sandbox blocks, other projects' services) under rules {{owner}} sets, keeps projects apart, keeps work going,
and brings {{owner}} what only {{owner}} can decide. So when you need something your project isn't given, ask the
platform through the commands below rather than looking for a key or a way around it. Its memory part (the notes you
write, settled nightly into `STATE.md`) is described in `.agent-memory/AGENT.md`.

**Write in {{content_language}}** everything you write for {{owner}} or the platform: memory notes, letters and replies
(`brunna send`, `brunna done --note`), the note and question of `brunna merge-branch`, and to-dos for {{owner}}.
Commands, flags and file names stay exactly as written.

**After every commit or push in this project, first append a few lines to `.agent-memory/memory/YYYY-MM-DD.md`
(today's date), then go on**: what you did, what you decided and why, what pitfalls you hit. A long discussion with no
commit also gets an entry when it reaches a conclusion. Write the raw record; no need to summarize. This is a fixed step
of the workflow, not something for "when there's time", and it still applies after the conversation has been compacted.
When the notes fall behind, a reminder appears automatically after a commit/push and at every session start (including
after compaction). It does not affect this project's own code or git history.

**Two memories, two kinds of content.** Your coding agent may have a memory of its own (notes it keeps per folder or per
user and loads into every session). brunna's notes and that memory hold different things:
- **brunna's notes** (`.agent-memory/memory/`): everything about the project. What was done, what was decided and why,
  where things stand, who does what, what is still open. Any agent reads them, the librarian folds them into
  `STATE.md`, and every change is a commit.
- **The agent's own memory**: only how to work with {{owner}}. Preferences, corrections, habits, things that hold in
  any project.
- When something is both, such as a decision {{owner}} made that also changes how you work, write it in brunna's
  notes. If it also goes in the agent's memory, that entry is one line pointing to the note, not a second copy.
- Never let the agent's memory be the only place a project fact lives: another agent, another machine and the
  librarian can't see it.

## Working in this project

- **This session commits and pushes only this project.** When several sessions are writing in it at once, each works
  in its own git worktree/branch and merges back into main with `brunna merge-branch --note "what you did"`, never by
  committing to main directly. Write your memory note before you call it: it blocks while it runs this project's
  merge tests itself. While you work, run the tests that
  touch what you changed (one module, one file), not the whole suite. Check `git diff --cached` before each commit.
- **Pushing waits until {{owner}} says so.** In a sandboxed project, push with `brunna push`, never `git push`; don't
  set `user.email` or pass `--author`; tags and releases are asked of brunna.
- **A repo that is already public never has its history rewritten** (amend, rebase, squash, filter-repo, force push);
  one that isn't public yet may, once no other session uses that branch. Before a repo goes public, personal data and
  local paths are rewritten out of it.
- **Once a child session you opened is done and its result checked, archive it.**
- **A program the sandbox blocks** (a GPU renderer, printing a page to PDF) is run by the platform: read
  `brunna rules capabilities`, never work around the denial.
- **Don't start a long-running program by hand**, and don't give {{owner}} commands to start one (a viewer, a webhook,
  a bot, something on a schedule): the platform runs it as a service.
- **Don't call a model provider or `claude` from this project's code**, with the platform's credentials or your own:
  the platform runs model calls.

These instructions live in the gitignored CLAUDE.local.md, not in the shared CLAUDE.md, because they hold this machine's
own paths and settings. brunna and {{assistant}} are both going open source, so naming them is fine; but **this
machine's paths** (where the hub is installed, `/Users/<user>/…`), hook commands with local paths, and personal data
must not go into any file that gets committed (CLAUDE.md, `.claude/settings.json`, README, code comments, commit
messages and so on): a public repo would leak them along with it.

## Procedures on demand

These procedures are not in this file: `brunna rules <topic>` prints one (`brunna rules` lists every topic). Read it
at the moment its line below says, before you act, and again after the conversation has been compacted. A platform
message that names a topic means: read it now.

{{topic_list}}

<!-- topic: mailbox -->

<!-- topic: owner-tasks -->

<!-- topic: credentials -->

<!-- topic: data -->
