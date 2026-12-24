# Closing to-dos

Status: built 12-24.

## What was wrong

A project's STATE.md kept to-dos that were long done. In one busy project the list had grown from 48 to 225 in four
weeks, more added than removed almost every night. Two causes:

1. **An owner's to-do the owner side had settled stayed listed.** The settlement is a record on the bus, and the
   project's sessions are shown it as a letter. A session that answered it with `brunna done` marked the record done,
   and the registrar applied only the records nobody had marked done: the line was never struck. Every later night the
   registrar logged that the line carries a settled key, and nothing acted on it.
2. **A project's own to-do had no way to be closed.** Sessions don't write STATE.md, so a finished item left the list
   only when the nightly model happened to see that in the notes of that one night.

## What holds now

- **The registrar reads what is due from the records and the document, never from a letter's done.** Every settlement
  whose key an owner line still carries is applied, whenever it came. The checks are the binding's as before: a
  settlement stale against the latest terms, or a line edited since, strikes nothing. Applying one twice changes
  nothing, so it needs no record of its own.
- **A reopening is applied once**, whoever marked it done: it adds a line, and adding it every night would bring back
  one the project has since finished. Which ones were applied is in `.state/registrar-applied.json`.
- **A session closes its project's own to-do with `brunna todo done <id> --note "<evidence>"`** (`bin/todo.py`). The id
  is the hash of the line's text, so the lines carry nothing new and the state-todo contract is unchanged. The command
  writes one line into the project's note of the day; the registrar deletes the STATE.md lines so closed, by id, each
  closing used once. The note keeps the evidence, a sandboxed project needs no new right, and the registrar stays the
  one that writes. It never deletes an owner's line for a note.
- A line the nightly model reworded between the closing and the registrar's run has another id: it stays, and
  `brunna todo` lists it again. It is not matched by likeness, since neighbouring items often differ by a date only.

## What stays as it was

A to-do for the owner that the project withdraws (`--type drop`) stays listed until the owner side answers: it may be
something the owner promised somebody else.
