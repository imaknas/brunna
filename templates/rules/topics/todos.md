<!-- about: when a to-do of this project is done or no longer needed, or before going through its open to-dos -->
The open to-dos of this project are the lines of STATE.md's `{{todo_heading}}`. Nobody edits that file by hand; a to-do
is closed with a command, the moment it is done, not left for the nightly tidy-up to guess from the notes:

    brunna todo                                      # the open ones, each with its id
    brunna todo done <id>... --note "<evidence>"

The evidence says what was done and where it shows (a commit, a release, a result, the note of that day), or why it is
no longer needed. It is written into today's memory note, and the platform deletes the line that night. Close one only
when you have seen that it is done: check the notes, the code or the result, not only that the item is old. One closed by
mistake the same day: delete its `[todo-done …]` line from today's note.

- **A {{tag_owner}} line** is not closed this way: `brunna rules owner-tasks` says how it is reported.
- **An idea for some day** (nothing is waiting for it, nobody will do it in the coming weeks) is not a to-do: write it in
  a topic file under `.agent-memory/memory/reference/`, listed in its README.md, then close the to-do with a note naming
  that file.
- **A to-do that is partly done**: write what is left in today's note, as a new to-do in plain words, and close the old
  one; the nightly tidy-up adds the new one.
