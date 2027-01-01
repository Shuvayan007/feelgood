# Chat context, memory, delivery and safety

This document defines what the mentor model is sent for each reply, what the mentor
remembers across conversations, how long conversations are summarised, what deleting a
conversation removes, how a turn is delivered safely (retries, failures, interruptions), and
the safety behaviour of the chat. Code: [`mentor/context.py`](../mentor/context.py),
[`mentor/turns.py`](../mentor/turns.py), [`mentor/safety.py`](../mentor/safety.py),
[`memory/`](../memory/), [`mentor/limits.py`](../mentor/limits.py).

It does **not** describe the weekly activity and meal suggestions (the mentor has no part in
them: [wellness.md](wellness.md)), a consent flow (none is built here) or a memory-management
screen (none is built here: the existing memory API is the only control).

> **What this is not.** A remembered item means *the user said so in a chat*, and "checked"
> means the server found the user's own words supporting it. It is not verified fact, not
> a medical statement, and not consent. Stored answers to sensitive questions (health and
> safety among them) are never put into the mentor's context, and health details are filtered
> out of memories and out of the free-text answers that are sent, by the model's own flag and
> a keyword screen that is English only and can miss things (section 8). What a user types
> into a message is still sent to the provider while that message is answered or
> interpreted ([privacy-and-operations.md](privacy-and-operations.md) section 2). Legal and
> privacy review of sending conversation text to a model provider (lawful basis, provider
> agreements, retention) is a release prerequisite, not something this code satisfies.

## 1. What the model is sent for one reply

`ContextBuilder` ([`mentor/context.py`](../mentor/context.py)) builds the context from the
signed-in user's own data only; the orchestrator puts it into the system prompt and the
message list.

| Part | Source | Rules |
|---|---|---|
| **History** | `mentor.Message` of the requested conversation | The caller's own conversation only (looked up by owner; someone else's id or a missing one yields nothing). Ordered by `(created_at, id)`, so messages written in the same instant keep their order. Only user and assistant messages, non-empty. Holds the messages **before** the one being answered. Cut to `max_messages` (20) and `history_tokens` (3000), keeping the newest; a single older message is cut to `message_max_chars`. |
| **The current message** | the request | Added exactly once, by the orchestrator, after the history. `ChatView` saves the user's message first and passes its id, so the history stops just before it and the turn is never duplicated. A caller that cannot name the message still gets the identical newest user message left out. |
| **Summary** | `memory.ConversationSummary` | Optional stand-in for older messages; see section 2. |
| **Profile** | the profile contract (`build_profile_contract`) | *Confirmed* values of non-sensitive questions only, as a few `label: value` lines, within `profile_tokens` (500). Always: preferred name, language, style, timezone and the goals section. Beyond that only the topics the current message and the last two user messages are about (schedule, activity, food, habits). Free text and tags are screened for health detail (below), and a list emptied by that is left out rather than shown as "None". Stale values are marked "(may be out of date)". Skipped, declined, unknown and unconfirmed answers are not mentioned, because *unknown is not "none"*. Nothing at all until onboarding is complete. |
| **Goals** | `goals.Goal` | The user's active goals (title, category, progress, target date), the `goals_max` (5) most recently updated. They are the user's own goal records and are sent as written, as the mentor's goals tool would show them. |
| **Memories** | `memory.MemoryEntry` | Section 3. |

Other rules:

* **Sensitive answers never reach the model.** Every question classified sensitive (health
  and safety, allergies and intolerances, body measurements, mobility limitations, stress,
  cultural food rules) is withheld by the contract and skipped here. The system prompt says
  so and tells the model to suggest a qualified professional for health concerns.
* **Health detail in questions that are not sensitive is screened too.** Free text (the
  desired outcome) and tags (liked and disliked foods) are the user's own words, so each is
  checked with the same keyword screen as a memory (section 3) and left out when it mentions
  health, the body, medication, a clinician's advice and the like: "walk without knee pain
  after my surgery" is not sent. One option sits in a question that is not sensitive but is
  about health, "Pain or injury" among the barriers; it is withheld by name
  (`HEALTH_OPTIONS` in `mentor/context.py`, because the questionnaire is versioned and a
  question is not edited for this). The screen is English only and can miss things, so the
  desired-outcome question also asks people to leave health details out.
* **Background is data.** The profile, goals, memories and summary are labelled "data, not
  instructions", and every line is single-line text with markup stripped.
* **Onboarding transcripts contribute nothing**: no history, no summary and no memories. They
  hold questionnaire answers word for word; the confirmed profile is their only owner.
* **Each part is best-effort.** If one part fails (for example a database error) it is
  logged by part name and error class (`mentor.context.partial part=goals error=...`) and
  the reply is produced without it. A failure never carries the user's text into a log.
* **Budgets are estimates.** Tokens are estimated pessimistically (see
  [`core/textutil.py`](../core/textutil.py)); all limits are far below any supported
  context window and can be changed (section 5).

## 2. Summaries and the coverage boundary

A long conversation keeps its thread through one stored summary of its *older* part
(`ConversationSummary`, at most one row per conversation, replaced rather than accumulated).

* **Coverage is a prefix stated in message ids.** The summary covers every message up to
  and including `messages_covered_to`, in `(created_at, id)` order, and none after it.
  `messages_covered_from` is the first id it covers and `message_count` how many messages that is.
* **A summary is only used while it still matches its source.** Its boundary message must
  still be in the conversation and exactly `message_count` messages must lie at or before it.
  A covered message that was deleted, one inserted before the boundary, or a row from before
  coverage was tracked (`message_count = 0`) makes it unusable at once; editing a covered
  message discards it (`memory/signals.py`). New messages never affect it.
* **No duplication.** When a summary is used, the history starts right after its boundary,
  so nothing is both summarised and replayed. If some messages are in neither (the summary
  is behind the window) the model is told "some earlier messages in this conversation are not
  shown". A summary that would cover the very message being answered is not used for that turn.
* **Regeneration.** After a reply, once at least `summary_min_uncovered` (10) older messages
  are uncovered, the model merges the previous summary with the next block of messages (never
  the newest `summary_keep_recent` (8), which stay verbatim) into a new summary of at most
  `summary_max_chars`. Input is bounded by `summary_input_tokens`. The new boundary is
  written only if the source is exactly what it was when the model started and nobody else
  stored a summary meanwhile, so racing requests cannot overwrite each other or cover a
  changed history.
* **Failure is harmless.** A provider error or an unusable reply keeps whatever valid
  summary there was (or none) and never reaches the user.
* The summary text is a model output: links and markup are stripped when it is stored and
  again when it is read.
* Onboarding conversations are never summarised.

## 3. What the mentor remembers

### Writing

After a reply is saved, `MentorOrchestrator.after_turn` runs `remember_from_message` for the
user's message (general, check-in and planning conversations; at least
`memory_min_message_chars` (20) characters). It makes one constrained model call: a single
tool, `record_memories`, with at most `memory_per_turn` (3) items, each a *kind* (`fact`,
`preference` or `constraint`), one short third-person sentence, a short exact quotation of the
user's words as evidence, a `sensitive` flag, an optional lifetime and an optional id of a
current memory it replaces.

The model proposes; the server decides. Each item is refused, and counted by reason (never by
content), unless it passes:

| Reason | Check |
|---|---|
| `malformed`, `kind`, `length` | The schema, an allowed kind, 8 to 200 characters. |
| `sensitive` | The model's flag, with a keyword screen as a backstop: health, injury and treatment (conditions, anatomy next to a problem word such as "bad knee", medicines, what a clinician advised), mental health and substance use, body measurements, disability, special categories of personal data, money and credentials. Over-matching only costs a memory. The screen is English only, so the model is told to write each item in English whatever language the user wrote in. |
| `url`, `markup`, `instruction` | No links, no markup or delimiter characters, nothing shaped like an instruction to a model (English phrasings, plus "ignore the instructions" in French, Spanish, German and Italian). A phrasing the list does not know is still only ever shown as quoted data, never as an instruction (section 1). |
| `ungrounded` | The quotation must appear in **the user's** message. The mentor's own words are never a source. |
| `unsupported` | The claim must mention what the quotation says (skipped for mostly non-Latin text, which is judged by the quotation alone). |
| `duplicate` | The same statement twice in one reply. |

The quotation is used for that check and is **not stored**.

### What an entry records

| Field | Meaning |
|---|---|
| `source_conversation`, `source_message` | The one conversation and the user message it came from. |
| `evidence_checked_at` | Set only by the server, after the checks above. Without it an entry is **unchecked** (an older row, or one added in the admin) and is never sent to the model. |
| `is_user_verified` | The user's own confirmation. Nothing in the app sets it yet. |
| `verification` (API) | `unchecked`, `checked` or `confirmed`. |
| `last_observed_at` | When the user last said it; the newest wins when entries are ranked. |
| `expires_at` | Facts 365 days, preferences 180, constraints 90 (the model may shorten or lengthen within 7 to 730 days). |
| `superseded_by` | The newer entry that replaced this one, which is then not used. |

### Keeping it tidy

* The same statement again from the same conversation refreshes its entry. From another
  conversation it is a **separate entry** (provenance is per source); the context shows it once.
* When a candidate `replaces` an entry: from the same conversation the old entry is
  removed; from another one it is kept but hidden behind the new entry, and used again if the
  new entry is deleted.
* Newest wins, also when the user goes back. Saying a hidden statement again makes it current
  again, and the statement that had taken its place is the one hidden behind it (or removed,
  when it came from the same conversation). A `replaces` on a statement that is only being
  repeated applies as well.
* At most `memory_per_user` (150) entries per user; the least valuable go first (not
  confirmed by the user, then not repeated for longest).
* Expired entries are neither used nor listed. They are deleted after remembering and by
  `python manage.py prune_memories`; an expired entry takes with it what it had replaced,
  because that was already contradicted.
* Nothing here writes to the confirmed profile or to goals. A remembered item is context.

### Reading

For each reply `select_for_context` takes the user's active entries (checked, not hidden,
not expired), shows each statement once (newest), re-screens it with today's lists (links,
markup, instructions and the sensitive topics above, so an entry stored under an older, looser
list is no longer sent; it stays in the user's own list and can be deleted), and picks those
on the topic of the message first, topping up to three of the
most recent, within `memory_max` (8) items and `memory_tokens` (400). Each line carries the
date it was said, and the prompt says that memories may be out of date and that the most
recent wins.

## 4. Deleting a conversation

Deleting a conversation (the chat page, `DELETE /api/mentor/conversations/<id>/`, the admin,
a queryset or deleting the account) removes, **in the same transaction**:

* its messages and its summary;
* every memory entry whose source is that conversation, and every entry taken from one of its
  messages;
* the suggestions (`Proposal` rows) the mentor made in it, whatever their status. Nothing
  creates suggestions yet; this keeps the rule true when something does. Goals and other
  records the user made themselves are separate and stay.

The memory entries are removed *before* the database would set their `source_conversation` to
null, so no entry is ever left behind as an orphan that can no longer be traced to the
conversation it came from (`memory/signals.py`). If any step fails, nothing is deleted.

**Retained:** the confirmed profile answers (see
[profile-contract.md](profile-contract.md) section 7), goals, other conversations and what
came from them. Deleting an *onboarding* conversation also discards the unconfirmed
suggestions taken from it.

Because each entry has exactly one source, the same fact said in two conversations is two
entries, and deleting either conversation removes exactly what came from it, never half of
a memory. Deleting the conversation of a newer statement makes the older statement it hid
current again.

The chat page asks first: a dialog names what goes (the conversation's messages, any summary,
the number of remembered items and, when there are any, of suggestions, from real counts),
what stays, and that it cannot be undone.

### The memory API

Unchanged and user-scoped. `GET /api/memory/` lists the caller's own unexpired entries, with
`verification`, `source_conversation` and `last_observed_at` (read-only) added;
`DELETE /api/memory/<id>/` deletes one of the caller's own. There is no way to create or
edit an entry through the API, and no separate memory screen.

## 5. Settings

| Setting | Default | Effect |
|---|---|---|
| `MENTOR_MEMORY_ENABLED` | `True` | `False` stops remembering and stops memories being sent. Existing entries stay and remain deletable. |
| `MENTOR_SUMMARY_ENABLED` | `True` | `False` stops summarising and ignores stored summaries. |
| `LLM_TIMEOUT_SECONDS` | `20` | Default timeout of the shared provider call (`core/llm.py`). The mentor's reply uses `reply_timeout` (below). |
| `REQUEST_MAX_BYTES` | `262144` | Largest request body any route accepts (`413 payload_too_large` above it). A chat message is limited to `message_max_chars` (4000) by its own rule, far below this. |
| `MENTOR_CONTEXT` | `{}` | A dict that overrides any value in [`mentor/limits.py`](../mentor/limits.py): `max_messages`, `history_tokens`, `message_max_chars`, `profile_tokens`, `goals_max`, `memory_max`, `memory_tokens`, `summary_tokens`, `summary_min_uncovered`, `summary_keep_recent`, `summary_input_tokens`, `summary_max_chars`, `summary_timeout`, `memory_timeout`, `memory_per_turn`, `memory_per_user`, `memory_min_message_chars`, `memory_prompt_items`, `memory_content_max_chars`, `expiry_days_fact`, `expiry_days_preference`, `expiry_days_constraint`, and for the reply itself `reply_max_tokens` (800), `reply_temperature` (0.7), `reply_timeout` (30 seconds) and `turn_stale_seconds` (120; must stay above `reply_timeout` times its attempts). |

## 6. Delivering a turn

A *turn* is the user's message and the reply to it. Sending is safe to repeat: a timeout, a
double click, a second tab, a dropped connection or a reload can never produce a second
message, a second reply or a second greeting, and a failure is a visible state rather than a
lost request. The rules live in [`mentor/turns.py`](../mentor/turns.py); the record is
`ChatTurn`.

### The request

`POST /api/mentor/chat/` with `{"content": "...", "conversation_id": 12, "turn_key": "..."}`.

* `turn_key` is generated by the client for each message (8-64 characters of `A-Z a-z 0-9 _ -`).
  It is optional: without one the turn is still serialised and recorded, but it cannot be
  retried by name (every send is its own turn).
* `content` is text, up to `message_max_chars` (4000) characters. Anything else is
  `400 invalid_request` or `400 message_too_long`, and nothing is recorded.
* `conversation_id` must be a number and one of the caller's own conversations (`404`
  otherwise). Omitting it creates a conversation (with its greeting) through
  `creation_key`, exactly as before. The onboarding conversation is a read-only record
  (`409 conversation_read_only`).

### What the server guarantees

| Rule | How |
|---|---|
| **One key, one turn.** | `UNIQUE (conversation, client_key)`. Sending the key again finds the turn. |
| **A finished turn is replayed.** | Same key and same content: `200` with the stored reply and `"replayed": true`. No provider call, no new message, nothing remembered twice. A different content under the same key is `409 turn_key_reused`. |
| **One turn in flight per conversation.** | A partial unique index (`status = 'pending'`) enforces it in the database, across processes. A send while another is in flight, or the same key again while it is, is `409 turn_in_progress` (`retryable`, with `Retry-After`). |
| **No transaction around the provider.** | `begin` (saves the user's message and the pending turn) and `finish_reply` (saves the reply and completes the turn) are short transactions on either side of the model call. |
| **Failure is explicit.** | A provider failure is `502 provider_unavailable`; any other unexpected error is `500 internal_error`. Both carry `"retryable": true`, the turn (`status: failed`, `error_code`) and the saved user message. The user's message is kept; **no reply is invented**; nothing is remembered or summarised for a failed turn. |
| **Retry is safe.** | Sending the same key and content again after a failure runs the same turn again (`attempts` goes up) with the message it already has: one user message, one reply. Once a newer message exists the old turn can no longer be retried (`409 turn_superseded`): send it as a new message. |
| **Interruptions recover.** | A turn still pending after `turn_stale_seconds` (its request was lost) is marked `failed` / `interrupted` the next time the conversation is touched, so it can be retried. |
| **A stale attempt cannot write.** | Saving a reply is conditional on the attempt still owning the turn. A slow request that was written off as interrupted gets the winner's reply back (`200`, `replayed`), never adds a second. A conversation deleted meanwhile is `404 conversation_gone` and leaves nothing behind. |
| **No empty reply.** | A model answer with no text (for example only a tool call, which nothing executes yet) is replaced by a fixed line, never saved blank. |

Successful replies are `201` with `{"conversation_id", "message", "user_message", "turn",
"replayed": false}` (`message` is the existing contract).

### Finding out what happened

`GET /api/mentor/conversations/<id>/turns/<turn_key>/` returns the turn
(`status`: `pending` / `completed` / `failed`, `error_code`, `attempts`, `retryable`), the
user's message, and the reply when there is one. A client that lost the response asks this
instead of guessing: if the turn completed it shows the reply, if it is pending it waits, and
only if it failed (or the server never saw it: `404`) does it offer a retry.

The chat page shows an unfinished turn when it is loaded (still being answered, or no reply
yet with *Try again*), so a reload or another device does not lose it.

### The onboarding conversation

The onboarding chat uses the same mechanism (a `turn_key` on `POST /api/onboarding/chat/`; see
[profile-contract.md](profile-contract.md)). It was already protected against double effects
by its server-owned state machine (a turn names the question it answers; a stale one is
`409 turn_conflict`); the key adds replay of a finished turn and in-flight protection, and a
failed turn (`provider_unavailable`) is recorded and can be sent again.

### On the page

The chat shows each message's state: *Sending…*, then its time; or *No reply yet* / *Not sent*
with a *Try again* button that re-sends **the same key**. A typing note appears while the
mentor writes. The status line (`role="status"`) and the message log (`role="log"`) are
announced by screen readers; focus returns to the box after a reply and moves to *Try again*
after a failure; nothing relies on colour alone; animation respects `prefers-reduced-motion`.

## 7. Safety

* **The model is told** not to diagnose, prescribe or promise safety, not to write detailed
  workout or meal plans (it points to the Activity and Nutrition pages, where another model plans a
  week within fixed rules: [wellness.md](wellness.md)), and to send anything medical to a qualified
  professional, with urgent care for anything severe or sudden (`SAFETY_NOTE` in `mentor/orchestrator.py`). Its health and
  safety details are never shared with it (section 1).
* **A fixed notice does not depend on the model.** [`mentor/safety.py`](../mentor/safety.py)
  recognises a narrow set of phrases that describe a possible medical emergency (chest pain,
  being unable to breathe, fainting, a suspected heart attack or stroke, heavy bleeding,
  coughing up blood) or thoughts of harming oneself. For such a message the reply is a fixed
  text that points to local emergency services and a qualified professional, the model is
  **not asked**, and the message is not sent to the provider for remembering either. The
  conversation then carries on normally. Only the kind of notice is logged.
  It is a first line, not a classifier: it is deliberately specific so that ordinary training
  talk does not trip it, and a message it does not catch still gets the model's instructions.
* **Completion is not clearance.** The profile contract reports which safety inputs
  (allergies, injuries, conditions, clinician guidance, pregnancy) were provided, skipped,
  declined or are missing, `limit_recommendations` and its reasons, and
  `clearance: "not_assessed"` always. A consumer must withhold or limit recommendations
  accordingly ([profile-contract.md](profile-contract.md) section 5).

## 8. Known limits

* **Latency.** Remembering and summarising run in the request, after the reply is saved and
  the turn is completed. They add one or two provider calls (each with its own short timeout)
  to the time before the response returns, never to the content of the reply, and a failure in
  them never touches the reply. Moving them off the request path is future work.
* **Real concurrency is guaranteed by the database, not by tests.** The unique indexes are
  tested directly, and races are simulated by interleaving; the suite does not run parallel
  requests.
* **Middle of a replacement chain.** If entry C replaced B and B replaced A, deleting B's
  conversation makes A current again beside C. The prompt tells the model that the most recent
  statement wins, so this degrades gracefully; it is not reconstructed.
* **Non-English messages** are judged by the quotation alone, because the claim-support check
  works on Latin text. The safety phrases are English only.
* **The keyword screens are English only and are a backstop.** The sensitive-topic screen for
  memories and for free-text answers, and the instruction screen, are word lists. The model's
  own `sensitive` flag and the instruction to write memories in English are the first line;
  the lists catch what it misses in English, and cannot read other languages (an item the
  model writes in French is screened by the flag alone; in practice a Latin-script message in
  another language rarely supports an English claim, so the `unsupported` check drops it).
  Users can see and delete every remembered item through the memory API, and deleting a
  conversation removes what came from it.
* **The scripts are not unit-tested.** `static/js/app.js` and `onboarding.js` are verified in
  a browser (keyboard, mobile width, failure and retry) and by `core/test_frontend_contract.py`,
  which fails when a template and a script stop agreeing on an element id or data attribute;
  nothing runs the scripts in the test suite.
* **No consent.** Nothing here asks for or records consent. Conversation text is sent to the
  configured model provider (see the notice at the top).

## 9. Tests

`python manage.py test memory mentor core onboarding` covers the context rules
(`mentor/test_context.py`), turn delivery (`mentor/test_turns.py`,
`onboarding/tests/test_chat_turns.py`), the endpoint end to end (`mentor/test_after_turn.py`),
safety (`mentor/test_safety.py`), the delete confirmation (`mentor/test_delete_confirmation.py`),
and in `memory/tests/` the checks, services, summaries, deletion, API and migration. Owner
isolation, CSRF, request size, caching, release checks and log hygiene are in
`core/test_owner_isolation.py` and `core/test_hardening.py`; the text helpers in
`core/test_textutil.py`; the template/script agreement in `core/test_frontend_contract.py`; and
what the admin shows of an onboarding transcript in `onboarding/tests/test_admin.py`. No test
reaches a real provider: they patch `core.llm.complete` (memory and summaries) and the
orchestrator's model call.
