<!-- about: before merging a worktree into main, pushing, a tag or a release, or rewriting history -->
## Parallel sessions on the same project

When several sessions are writing in the same project at once, each writing session works in its own git
worktree/branch (Claude Desktop's worktree mode); the main checkout is kept for merging, plus {{owner}}'s own
interactive session. When you are done in a worktree, merge back into main through the merge gate; don't commit
directly to main:

    brunna merge-branch --note "what you did"

The note is read by no one as a question: something for {{owner}} to decide is asked on its own, before merging
(`brunna rules owner-tasks`).

It rebases onto main, runs this project's tests, fast-forwards main and records a completion report; **it does not
push** (pushing waits until {{owner}} says so). In a sandboxed project, push with `brunna push [<branch>]` from this
session, never `git push`: the platform checks and pushes it, and tells you why when it doesn't. If it says only
{{owner}} can do it, {{owner}} has a to-do already. Tags and releases aren't yours there: send brunna a request
(`brunna send --to brunna --type request`) naming the tag and the commit or branch, and {{owner}} publishes it with
`brunna release <project> <tag>`. On a conflict or a test failure it stops and tells you where; fix it and run it
again. Worktrees that no session has open are cleaned up by the platform every night (their dependencies; after
a while the whole worktree, the branch is kept), so you don't need to delete them yourself.

When the work is done but you are about to wait on something else first (a review, writing notes), start
`brunna merge-branch --dry-run` in the background: it runs the same tests on the rebased tree, and the merge after it
finds that pass recorded and doesn't run them again, as long as neither main nor the branch moved in between.

In a sandboxed project, commit with the name and email the repo's own git config has (`brunna push setup` sets them to
the address the platform's pushes allow): don't set another `user.email` or pass `--author`, since a commit carrying
another email is refused when the platform pushes it.

**Rewriting git history** (amend, rebase, squash, filter-repo, force push): **a repo that is already public is not
rewritten** (others may have cloned it; a rewrite can't be taken back); one that is not public yet (private, or only on
this machine) may be rewritten. Before a force push, make sure no other session is using that branch, and afterwards
have the other clones pull again. For a repo that is going public, rewrite out what must go (personal data, local paths)
before it goes public.

**Once a child session you opened (start_session) is done and you have checked its result (read the diff or the
report, merged it if needed), archive it** (archive_session); don't leave it idle: an idle child session keeps holding
its worktree, and the platform can't tell whether it is finished or {{owner}} is still using it. If its result isn't
checked yet, or {{owner}} still wants to continue in it, don't archive it yet.
