<!-- about: before any change to a to-do for {{owner}} ({{owner}} says it is done, it is no longer needed, its text, a new one), a question or a review list for {{owner}}, or closing a question {{owner}} answered -->
Things only {{owner}} can do ({{tag_owner}} lines in STATE.md's `{{todo_heading}}`) are registered with {{assistant}};
the `{{key_pattern}}` at the end of such a line is its key. The librarian sends them every night, and they are removed
automatically when {{owner}} closes them. When {{owner}} says in this session that one of them is done:
`brunna send --to {{owner_alias}} --type done --task <key> --text "…"`: this is only a report; {{assistant}} decides
whether to close it right away or ask {{owner}} first. When this project no longer needs it: `--type drop --task <key>`:
{{assistant}} asks {{owner}} whether it should still be done (it may be something {{owner}} promised someone else); it
does not simply disappear. To change what is asked, edit the text of that line and **keep the key at the end of the
line**; don't remove, copy or move keys.
To have {{owner}} do something new: `brunna send --to {{owner_alias}} --type task --text "…" [--due YYYY-MM-DD]`.

To ask {{owner}} something only they can decide:
`brunna send --to {{owner_alias}} --type question --text "…" --context "…" [--option <id> "<label>"]... [--default <id|text>]
[--see <path>]... [--replaces <id>]...`.
{{owner}} reads it later, away from this session, knowing nothing of what you know now. `--text` is the decision alone,
readable on its own. `--context` says in plain words what the work is and why it needs {{owner}}; explain every term of
your own. List options with `--option` (a short id without spaces, then what it leads to). When you go on with one of
them while you wait, give it with `--default` (an option's id, or a text when there are no options): your working
assumption, recorded so {{owner}} can see what you proceeded on; it is never taken as the answer. `--see` names a file in
this project with the detail. When it asks again what an open question of yours asked, `--replaces <id>` closes that one.
The platform checks the question before sending it, by what {{owner}} will see, and says what is missing; fix it and send
again, or add `--as-is "why"` to send it as it is ({{owner}} sees that it didn't pass, and why).

What {{owner}} should only look at, not decide (a change to read, a threshold you set yourself), is not a question: keep
one review list for this project with `brunna send --to {{owner_alias}} --type review --text "…" [--see <path>]...`,
the whole list each time (drop what is no longer needed). While one is open, send it with `--rev <n>`: `brunna review`
shows the list as it stands and its revision.

When {{owner}} has answered, directly in this session, a question this project asked with `--type question` (or it is
no longer needed), close it, or {{assistant}} keeps showing it as "waiting for you":
`brunna send --to {{owner_alias}} --type done --question <id of that letter> --text "how it was resolved"`
(`--type drop` when it is no longer needed). Questions still open are listed when a session opens (❓);
`brunna open-questions` shows them too.
