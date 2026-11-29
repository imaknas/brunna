# Provider batch and prompt caching for the platform's own model calls

Status: design r3 (11-29), step 0 built 11-29 (its code reviewed blind before merging); r3 after a blind review of r2's step 0 (three blocking findings, all in 0b
and 0c, taken in). `direction.md` §9 item 1. r1 was reviewed blind the same day by two reviewers
(the code; the providers' documentation): fourteen findings, eight blocking, all in caching and batch. r2 builds
step 0 now, and holds caching and batch back with the measurements that would reopen them ("Not now" below).

## Why, and what it is worth

A provider's batch interface answers within hours at half the price, and a long prompt that repeats can be cached and
read back at a fraction of the input price. The platform's nightly judgment points looked like the case for both.

Measured on the author's machine before planning (11-29, `.state/llm-usage.jsonl`, 14 days): every platform call ran
through Claude Code on the subscription (about $21 of the tool's own estimates, nothing metered); the nightly bulk is
agent-shaped (`consolidate`, the librarian's agent versions, `mailbox-escalation`), which a batch can't serve; the
completion points are `reflect-week` (weekly), `first-look`, `question-check` and `mailbox-route` (someone waits on
these two) and the librarian's `*-edits` versions, still in shadow mode. So batch and caching save money only where
completion points are metered on an API provider, and the reviews found less there than r1 claimed (below).

What the reviews confirmed, and what step 0 is for: the Anthropic provider fails today on current models, the usage
log can't say what is cached, and the budget has a gap. Those are wrong whatever is decided about batch.

## Step 0 (built now)

**0a. Structured output from the Anthropic provider.** `provider_anthropic.py` gets JSON by forcing one tool
(`tool_choice: {type: tool}`); Claude Opus 5.5, Sonnet 5.5 and the Fable/Mythos 5.1 and later models refuse that with
a 400 (Anthropic's reference, "forced tool use", Batches included). Change, all inside the adapter:
- send `output_config: {format: {type: json_schema, schema}}` with the schema made acceptable: walking the schema's
  own positions (never matching key names: a property can be called `pattern`), every object with `properties` gets
  `additionalProperties: false`, and the keywords the API doesn't support are taken out (`minimum`, `maximum`,
  `multipleOf`, `minLength`, `maxLength`, and array constraints other than `items`). That is safe because
  `completion.py` still validates the reply against the full schema with minischema and retries once with the errors,
  so a constraint the API didn't enforce is still enforced;
- a schema that can't be made acceptable goes in the prompt form (`provider_http.schema_in_prompt`, as the OpenAI
  provider already does): a recursive one; an object that declares `additionalProperties` as true or as a schema; an
  object with no `properties` (closing it would force `{}`, which the original schema accepts: a silently wrong
  answer); an object whose `required` names a key it doesn't list; objects joined by `allOf` (closed one by one, they
  admit together only what each lists). A project's own schemas (`llm.py` passes them through) are treated the same;
- a 400 that names the output format falls back to the prompt form within the same call, as `provider_openai.py`
  does; nothing is remembered between calls (a refused request costs nothing).
Fixtures pin the request shape for each platform schema (`contracts/llm/*.schema.json`): which go as a format, which
in the prompt.

**0b. Token counts that mean one thing.** Today the runtime adds the cache tokens into `input_tokens`
(`runtime_claude.py`, three places), the Anthropic provider passes the API's `input_tokens`, which leaves them out,
and OpenAI's `prompt_tokens` includes cached ones. One meaning for every implementation: `input_tokens` is every
input token the model read; `cache_read_tokens` and `cache_write_tokens` are the parts of it read from and written
to a cache, absent when the implementation can't tell. Each implementation works its numbers out from its own
fields: `runtime_claude` and `provider_anthropic` add Anthropic's three; `provider_openai` reads
`prompt_tokens_details.cached_tokens` (and `cache_write_tokens` where present); `runtime_codex` its cached input
count where its usage has one; `provider_ollama` reports neither. `CompletionResult` and the runtime's run result
gain the two fields, `completion.record` and `record_run` write them on the row, and `usage_log` keeps them when it
adopts rows. Nothing that reads `input_tokens` changes.

Pricing stays where prices already are: the owner's settings. A model's `price` (`llm.providers.<name>.models.<group>
.price`, today `{in, out}`) gains optional `cache_write` and `cache_read` multipliers, which `brunna llm setup` asks
for alongside the prices. `completion.record` prices uncached input at `in`, writes and reads at their multipliers,
and when a multiplier is missing, writes at 1.25 and reads at 1.0 (a rule about not underpricing, not a provider fact:
never under). No model or provider name enters the code, so the tool-neutrality ratchets stay as they are. Step 0
sends no cache marker, so on Anthropic nothing is written to a cache yet; OpenAI caches on its own, and those rows are
now priced.

**0c. Metered provider calls in the ledger.** For a provider, `completion.run` checks only `today_cost() >= budget`,
and `today_cost` adds up settled rows: open requests aren't seen, so a provider call and a metered runtime's run (which
reserves through `spending.reserve`) can pass the budget together. Change, for exactly the calls that are metered
and not already held (`metered(target) and not on_budget(target)`), and only when a budget is set:
- before each request, `spending.reserve` (the check and the hold in one step, under its lock) holds an estimate:
  the request's tokens as if all were written to a cache (at `in` × `cache_write`, 1.25 when unset, as the pricing
  counts a write), plus `max_tokens` at `out`; the retry with the errors attached is longer, so it is estimated again;
- settling: a reply with usage settles at its real cost; a provider answer that carries no usage (a 429, an HTTP
  error) settles at 0, since nothing was billed; a request that never reached the provider (it couldn't connect) was
  never started, so its row is dropped and the hold released; only a request that never came back (a timeout, a
  killed process) settles at the estimate, marked assumed;
- the hold has its own variable in `run`; `capped` and what it drives (`stopped`, `max_cost_usd`, `login_told`,
  `note_stop`) stay the runtime's;
- the tidy-up's share (`spending.KEEP`) is held back from these calls only when the tidy-up itself is metered (its
  points route to a metered target); otherwise `question-check` and `mailbox-route` would be refused after midnight
  for a tidy-up that costs nothing;
- a metered model with no `price` is refused when a budget is set (it can't be held), as a metered runtime with an
  unknown cost already is.
Subscription runtimes and local providers are untouched: no hold, no refusal. Left as today, and said so in the
code: a metered runtime that doesn't report its cost (Codex on an API key) is still checked only against the
settled rows, and the per-point caps (`spending.terms`) stay the runtime's.

**0d. A week of rows.** With 0b in place, the author's machine records what Claude Code already caches on its own
runs (the subscription path, where the platform controls nothing). That is the first real number on caching.

## Not now: caching

The reviews' findings, which r2 accepts:
- the fixed part of the librarian's `*-edits` prompts is roughly 700 to 900 tokens: over the 512 minimum of the
  newest models, under the 1024 or 4096 of older ones; and the templates put per-project text first (`{{project}}` on the first
  line, the rules after the project's `STATE.md`): a cacheable prefix needs the prompt reordered, which is a prompt
  change that needs evals;
- the calls that would share a prefix are more than 5 minutes apart: in shadow mode each `librarian-state-edits` runs
  right after that project's agent run (up to 20 minutes); `librarian-index-edits` and `reflect-week` run once;
- OpenAI caches on its own, but on its newer models charges 1.25 for a write, so "no request change" isn't free.

Reopens when: a completion point's fixed prefix is over the model's minimum, and 0b's rows show its calls start
within 5 minutes of each other. Then: the template split at a position the template declares (never by searching the
text: a memory diff can contain any marker), `fits()` and `redact` covering `system` as well, the marker removed for
runtime targets, one `cache_control` on the last system block, and the hit rate checked from the rows before it stays.

## Not now: batch

The reviews found that r1's batch design couldn't work for the points it named:
- the librarian's three `*-edits` points depend on each other (the to-do format repair runs on the `STATE.md` the
  state step just wrote; the index is built from every project's digest), so one batch can't hold them;
- `reflect-week`'s job isn't a background job and is killed at 30 minutes, and its schema has array constraints the
  structured format drops, so it would gain little;
- moving the librarian's start couples the scheduler to model settings, and `consolidate` runs before it anyway;
- a resumed batch after a crash was billed twice (an open reservation settled as assumed, plus the items), a rerun
  with changed prompts submitted a second batch, and two runs could both submit;
- sending unfinished items at the deadline while a cancelled batch is still finishing pays twice;
- OpenAI's batch takes an uploaded JSONL file and returns one, which `provider_http.call` can't send or read;
- a batch's prompts stay with the provider (Anthropic keeps results 29 days; OpenAI's input file 30), and they carry
  private memory notes.

The shape it would take, when it reopens:
- a provider batch port in the adapters (submit, status, results, cancel, delete), `Unsupported` where a provider
  has none; `provider_http` learns a file upload and a JSONL body; `impl: openai` turns it on only for a base URL the
  adapter knows to be OpenAI's own;
- a submit job and a collect job on the scheduler's existing tick, not a process that polls for hours; one state
  file per item, created exclusively; reservations per item in the 0c ledger, settled per item, never assumed;
- only items that don't depend on one another: `librarian-state-edits` per project once the completion version is in
  charge, each applied only if the project's `STATE.md` and memory head are what they were when it was submitted
  (otherwise discarded and run synchronously); the to-do repair and the index stay synchronous after;
- cancel waits for the batch to end before anything is resent; an `invalid_request` item is never resent unchanged;
- the batch and its files deleted at the provider once read.

Reopens when: an install has completion points metered on an API provider and the librarian's completion versions
are in charge there. Neither holds on the author's machine; that is the owner's decision, not this design's.

## Order of work

1. 0a, with the per-schema fixtures, and a fake 400 that switches to the prompt form once.
2. 0b, the runtime's and each provider's usage parsed into the new fields, priced with the multipliers from the settings.
3. 0c, with tests of a provider call and a runtime run open together, a 429 settling at 0, a timeout at the
   estimate, and a subscription call untouched with a budget set.
4. 0d: a week of rows, read and written into `direction.md` §9.

The code is reviewed blind before `merge-branch`.

## Tests

Fake HTTP for both providers: request shapes per schema, the 400 fallback and its memory, usage fields with and
without cache, prices with and without the cache multipliers in the settings. The runtime: a `claude -p` result with cache fields gives the
same `input_tokens` as today plus the two new fields. The ledger: a provider estimate and a runtime reservation open
together can't pass the budget. The tool-neutrality tests stay as they are: provider-specific facts are in
`provider_anthropic.py` and `provider_openai.py` only.
