# Privacy, protection and operations

What Feel Good stores about a person, what it sends to the language model provider, how the
code protects it, and what the people operating it still have to review and decide. It
describes what the code does today; it is not legal advice and it does not replace the
review in section 6.

> **No consent has been captured by this application.** The consent flow was deliberately
> deferred. Answering a question, sending a message or continuing a conversation is not
> consent, nothing in the product says it is, and the absence of a consent step is not
> evidence that processing is lawful. Section 6 lists what must be settled, by the
> responsible owner, **before real people use this with real sensitive data**.

## 1. What is stored, and where

| Data | Model (table) | Sensitive | Removed when |
|---|---|---|---|
| Account: e-mail, password hash | `core.User` | personal | the account is deleted (cascades to everything below) |
| Basic profile (name, age range, timezone, schedule type, weekly hours), plus legacy JSON | `core.UserProfile` | personal | the answer it mirrors is cleared, or the account is deleted |
| Questionnaire answers: value, status, source, version, time | `onboarding.ProfileAnswer` | **some are health or body data** (`sensitivity: sensitive` in the catalog) | the user edits or deletes the answer (profile page or API); the account is deleted |
| Suggested answers not yet confirmed | `onboarding.ProfileAnswerDraft` | as above | confirmed, discarded, or the conversation they came from is deleted |
| Onboarding progress | `onboarding.OnboardingSession` | no | the account is deleted |
| Messages, verbatim | `mentor.Message` (`messages`) | **may contain anything the user types, including health details** | the conversation is deleted. The admin hides the text of onboarding messages; other messages are visible to staff |
| Delivery record of a turn: key, status, error code (no text) | `mentor.ChatTurn` (`chat_turns`) | no | the conversation is deleted |
| Conversation summary (model-written text) | `memory.ConversationSummary` | may echo what was said | the conversation is deleted, or the source changes |
| Remembered facts, preferences, constraints (checked against the user's own words) | `memory.MemoryEntry` | health, body, money and similar are refused by the model's own flag and an English keyword screen; the screen can miss things, so the user can see and delete every entry | the conversation they came from is deleted, the user deletes the entry (`DELETE /api/memory/<id>/`), it expires, or the account is deleted |
| Goals, habits, finance and wellness records | their apps | personal | the user deletes them, or the account is deleted |
| The normal week: activities and meals the user added, and suggested ones | `wellness.ActivityEntry`, `wellness.MealEntry` | personal; **a suggested week can hint at a health answer** (only seated exercise, or no dairy) | the user removes them; suggestions are replaced when a new week is generated, and erased by an under-18 answer; the account is deleted |
| Body measurements: weight and waist by date, with a short note | `wellness.BodyMeasurement` | **health data.** The admin shows who and when, never the numbers or the note. The newest weight is also a questionnaire answer | the user removes them; an under-18 answer; the account is deleted |
| Exercise weights: weight and repetitions by exercise and date | `wellness.LiftEntry` | personal, about the body; hidden in the admin in the same way | as above |
| Each time the heavy model was asked for a week: when, how it went, tokens | `wellness.PlannerRun` | no (not what was asked or answered) | the account is deleted |
| Sessions | `django_session` | personal | sign-out, expiry |

Deleting a conversation removes its messages, summary, turns and the memories taken from it, in
one transaction, and keeps the confirmed profile ([chat-context.md](chat-context.md) section 4).
**Backups are separate** (section 5).

## 2. What is sent to the language model provider

Everything the provider sees goes through [`core/llm.py`](../core/llm.py), which logs only the
class of a failure. There are two models: a light one for conversation and a heavy one for planning
weeks, which can be in a different Azure resource. Each call, and what is in it:

| Call | In it |
|---|---|
| Mentor reply (`mentor/orchestrator.py`) | The user's message; up to 20 recent messages of **that** conversation (3000 tokens); a summary of its older part; the preferred name; a *minimal* set of **confirmed, non-sensitive** profile values (always: name, language, style, timezone, goal areas; others only when the conversation is about their topic; free text and tags are screened for health detail first); up to 5 active goals (titles as the user wrote them); up to 8 checked memories. |
| Remembering (`memory/services.py`) | The user's message (up to 2000 characters), the mentor's previous message (500), and up to 12 current memory lines, so the model can propose facts and say which it replaces. |
| Summarising (`memory/summaries.py`) | Up to 6000 tokens of the older messages of one conversation, and the previous summary. |
| Reading an onboarding reply (`onboarding/chat.py`) | The question being asked and the user's reply (up to 1000 characters), with a tool schema per question in scope. Never the eligibility question. |
| Acknowledging an onboarding answer | A few words about what was saved: **non-sensitive values only**; sensitive ones are replaced by "shared; just say it is noted". |
| Planning a week of activity (heavy model, `wellness/suggest/ai_activity.py`) | Goals, experience, free time, preferences; **the exercises that are open to the person** and limits such as "gentle only"; their own week as kinds and minutes; **the weights and repetitions they logged** for exercises of our library. |
| Planning a week of meals (heavy model, `wellness/suggest/ai_meals.py`) | Goals, way of eating, budget, cooking time; foods they like and dislike as typed, screened for health detail; **the foods that are open to the person**; a daily calorie and macro target; the dishes suggested last time. |

**Never sent:** stored answers to the sensitive (health and safety) questions; the onboarding
transcript as chat history; another user's data; credentials; a message that triggered a safety
notice (it is not sent for remembering); body measurements; what someone wrote in their week of
activity and meals.

**What planning a week gives away.** The server reads the sensitive answers and sends what they
*leave*: a list of foods without dairy, a limit of gentle effort, a calorie target that follows from
the body weight. It does not send the answer or the reason, but a reader could guess at one. Count
it as personal data about health when you settle section 6, together with the logged weights
([wellness.md](wellness.md) section 2 has the full list).

**What the user types is sent while it is being answered or interpreted.** If someone types a
health detail into the chat, or into an onboarding reply, that text goes to the provider with
that one request, even though stored sensitive answers do not. The model is told not to
remember health or body details and the server screens them out (the model's flag and an
English keyword list, which can miss things), but the provider still
receives the message. Whether that is acceptable, and under what agreement, is a review item
(section 6).

## 3. How the code protects it

* **Owner scoping.** Every query is filtered by the signed-in user; a record that is not yours
  is `404`, not `403`. References between records (a habit's goal, a record's category, a
  goal's life direction) are limited to your own: someone else's id is refused exactly like an
  id that does not exist. `core/test_owner_isolation.py` goes after every route as a second
  user.
* **Authentication and CSRF.** API routes require a session or a bearer token. A browser
  session must send the CSRF token on every unsafe request (`403` otherwise); the pages that
  need it set the cookie. Bearer-token clients are not asked for it (the token is not sent
  automatically).
* **Onboarding gate.** One policy for every page and API ([profile-contract.md](profile-contract.md)
  section 6); `ONBOARDING_GATE_ENABLED` switches it for staged rollout.
* **Request size.** A request body over `REQUEST_MAX_BYTES` (256 KiB) is `413` before anything
  reads it. Chat messages are limited to 4000 characters, onboarding replies to 1000, and every
  field has its own validation.
* **Caching.** Every API response and every signed-in page is `Cache-Control: no-store`.
* **Cookies and transport.** With `DJANGO_DEBUG` off, session and CSRF cookies are `Secure`;
  `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS` and `TRUST_PROXY_SSL_HEADER` are opt-in
  settings for the proxy in front of the app. `python manage.py check --deploy` lists what is
  missing.
* **Prompt-injection hygiene.** Anything stored that is later put in a prompt (memories,
  summaries, goal titles) is single-line, stripped of markup and links, screened for
  instructions, and labelled as data ([chat-context.md](chat-context.md)).

## 4. Logging

Logs hold **ids, counts, error classes and outcomes only**, never a message, an answer, a
memory, a summary, a prompt or a reply, and no e-mail address. The events:

| Event | Meaning |
|---|---|
| `llm.failed error=<class>` | A provider call failed. With `model=heavy`, one to the heavy model; then `Incomplete`, `Refused` and `NotJSON` are answers that could not be used. |
| `wellness.week.planned part=<part> suggested=<n> replaced=<n>` | A week from the heavy model: how many suggestions it came to, and how many of the model's did not pass and were replaced. |
| `chat.turn.failed code=<code> attempt=<n>`, `chat.turn.interrupted count=<n>`, `chat.turn.retried attempt=<n>`, `chat.turn.error error=<class>` | Delivery states. |
| `chat.conversation.delete_failed error=<class>` | A conversation delete failed (nothing was removed). |
| `mentor.safety_notice kind=<kind>` | A fixed safety notice was sent. |
| `mentor.context.partial part=<part> error=<class>`, `mentor.after_turn.failed`, `memory.remember.failed`, `memory.summary.failed` | A best-effort step failed; the reply was unaffected. |
| `memory.remembered user=<id> ... stored=<n> rejected={reason: n}` | What remembering did, by count. |
| `onboarding.completed user=<id> version=<n>`, `onboarding.gate.blocked user=<id> route=<name>` | Onboarding events. |

`python manage.py ops_report` prints non-sensitive counts (completion, failed and stuck turns,
what has accumulated). Never log questionnaire answers for analytics. Tests assert that no log
line contains message or answer text.

## 5. Operational review checklist

These are decisions and checks for the people running the deployment. Nothing in the code can
do them.

**Database and backups**
- [ ] PostgreSQL (not the development SQLite file, which is git-ignored and must never hold real data).
- [ ] Encryption at rest and in transit; access limited to the application and named operators.
- [ ] Backup retention is written down, **and matches what users are told about deletion**: a
      deleted conversation or answer remains in backups until they expire.
- [ ] Backups are encrypted, access-controlled, and a restore has been rehearsed.
- [ ] A way to apply a deletion again after a restore (the account or conversation was deleted
      in the app, then the database was restored to an earlier point).

**Provider (read the agreement and the provider's current documentation; do not assume)**
- [ ] How long prompts and responses are kept by the provider, and for what (for example abuse
      monitoring), and whether that can be reduced or switched off for this use.
- [ ] Whether data is used to train or improve models, and how to opt out.
- [ ] Where it is processed (region) and which sub-processors are involved. In Azure the type of
      the deployment decides: *Global* types, where new models appear first, may process prompts
      in any region; *Data Zone* and *Standard* ones keep them in a zone or a geography.
- [ ] Who at the provider and in your organisation can read prompts, and how that is logged.
- [ ] The endpoint is HTTPS (`check --deploy` warns otherwise) and the API key is held in a
      secret store, rotated, and scoped to this deployment.
- [ ] Content-filter and rate-limit behaviour is understood: a refusal or a rate limit appears
      to the user as a failed turn that can be retried.

**Access and operations**
- [ ] Few staff accounts; the Django admin is not exposed to the public internet; staff access
      to the admin (which lists memories and conversations; the text of onboarding messages is
      hidden there, other conversation text is not) is justified and reviewed.
- [ ] Logs are retained for a stated period, are access-controlled, and are checked for
      content leaks after any logging change.
- [ ] An incident process exists for a suspected leak, including telling users.
- [ ] `ops_report` and the log events in section 4 are monitored and someone owns the alerts.

## 6. Before real sensitive data is processed

Collecting health-related answers and sending conversation text to a third-party model are the
parts of this product that need a deliberate decision. The responsible owner must complete and
record, with the organisation's privacy and legal advisers:

1. The **lawful basis** for each kind of processing, and whether the law that applies treats
   health and body information as a special category needing more than the ordinary basis.
2. The **provider agreement**: roles, retention, training, region, sub-processors, deletion on
   request, breach notification (section 5).
3. Whether a **data protection impact assessment** or equivalent is required.
4. How users will be **told** what is processed and by whom (the introduction page explains
   topics, optional questions, saving and resuming; it deliberately makes no claim of consent),
   and how their **rights** are met (access, correction, deletion: the profile page, the
   profile API and conversation delete cover the product side; backups and the provider are
   covered by sections 1 and 5).
5. The **age** policy: the questionnaire is for adults and an under-18 answer ends it
   (kept nothing); confirm that matches the law and the product's position.
6. Whether **consent** (or another mechanism) is needed after all, and if so, building it. Its
   deferral is a product decision, not a legal conclusion.
7. The **exercise and meal suggestions**: have a clinician, a dietitian and a physiotherapist or
   qualified trainer review the rules and both libraries ([wellness.md](wellness.md) sections 3
   and 4), and a number of weeks from the heavy model. The rules and libraries were written by
   developers from general knowledge.

When that is done, set `PRIVACY_REVIEW_COMPLETED=true`. It changes nothing at runtime; it only
stops `python manage.py check --deploy` reporting `feelgood.W001`.

## 7. What the product does not do

It does not diagnose, prescribe, assess symptoms or promise that anything is safe. It suggests a
general week of exercise and meals within fixed rules, whichever planner makes it, and suggests
nothing where those rules cannot check what a person told us ([wellness.md](wellness.md)). A
completed questionnaire is **not** a medical clearance: the profile contract reports missing
allergy, injury, condition and clinician-guidance information, and a consumer must limit
recommendations accordingly. For a message describing a possible medical emergency or thoughts of self-harm, the chat gives a fixed
notice pointing to professional help ([chat-context.md](chat-context.md) section 7).
