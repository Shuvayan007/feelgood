# Shared profile: questionnaire and read contract

This document defines what Feel Good records about a user for future personalised
workout and nutrition applications, where that data lives, who may write it, and how
other applications read it. It describes **questionnaire v1** and **contract v1**.

It does **not** describe recommendations (the first consumer of this contract, the weekly
activity and meal suggestions, is in [wellness.md](wellness.md)), a consent flow (none is
built here), or any LLM prompting. Code: [`onboarding/`](../onboarding/).

> **What this is not.** Nothing in the profile is verified. A status such as
> `confirmed` or "none reported" means *the user told us so*. It is never a medical
> assessment, diagnosis or clearance, and a consumer must not conclude that an activity
> or food is safe from it. No consent has been captured by this layer, and answering a
> question is not consent. Legal and privacy review of the proposed processing (lawful
> basis, provider agreements and retention) is a release prerequisite, not something this
> code satisfies.

## 1. Concepts

| Concept | Meaning |
|---|---|
| **Question catalog** | The versioned, immutable list of questions: stable field ids, sections, requirement, sensitivity, type, unit, validation rules and wording. `onboarding/catalog/`. |
| **Answer** | The single canonical record for one (user, question). `ProfileAnswer`. |
| **Draft** | A *proposed* value (for example carried over from earlier profile data, or extracted from the onboarding chat) that the user has not confirmed. `ProfileAnswerDraft`. |
| **Session** | Progress through one questionnaire version: version, current section/question, in-progress or completed, optional onboarding conversation. `OnboardingSession`. |
| **Contract** | The read-only, versioned view of the confirmed answers for other applications. `GET /api/profile/v1/`. |

### Statuses

Every question has exactly one status per user. A value exists **only** when the status
is `confirmed`.

| Status | Meaning | Value |
|---|---|---|
| `confirmed` | The user gave and confirmed this value. | present (typed, in the canonical unit) |
| `skipped` | "Not now." Counts as resolved for optional questions; may be revisited. | none |
| `declined` | "I would rather not say." Any earlier value is removed. | none |
| `unknown` | Not answered, or cleared by the user. | none |
| `needs_review` | Answered under an earlier version of a question that has since changed incompatibly. Reported by the contract and review; treat as unknown. | withheld |

**"None" is not "unknown".** For list-valued questions the user saying *none* is the
confirmed empty list `[]` (the entry also carries `"none": true`); for choice questions
with an explicit option it is that option (for example `not_applicable`). A missing
allergy answer is `unknown`, `skipped` or `declined`, and a consumer must never read any
of those as "no allergies".

### Requirement levels and sensitivity

| Requirement | Behaviour |
|---|---|
| `required` | Must be confirmed. Cannot be skipped, declined or cleared. Limited to adult eligibility and the minimum non-sensitive information for a useful profile (timezone, focus areas, weekly availability, activity level, dietary pattern). |
| `optional` | Asked once. The user can answer, skip or decline. Must be *resolved* (confirmed, skipped or declined) before onboarding can complete. Never mandatory to answer. |
| `volunteered` | Never required and never blocks completion; recorded if the user raises it (mobility limitations, pregnancy-related considerations). Linking existing goals is offered only when the user already has linkable goals. |

`sensitive` questions are health- or wellbeing-related. They are always optional or
volunteered, support skip/decline/delete, are withheld from the read contract unless
explicitly requested, and are masked in the admin. Optional measurements (height,
weight) have explicit units and bounds and are never required. Free text is limited to
two short fields (preferred name and desired outcome); sensitive questions use fixed
options or short normalised labels, and chat excerpts are never stored with an answer.

### Provenance and freshness

Each answer records `source`, `question_version`, `updated_at`, `confirmed_at` and the
canonical `unit`.

| `source` | Meaning |
|---|---|
| `form` | Entered during onboarding through a structured control or the onboarding API. |
| `chat` | Extracted from the onboarding conversation and then confirmed by the user at review. |
| `profile_edit` | Changed later from the profile page or API (after onboarding completed), or by logging a body weight ([wellness.md](wellness.md) section 5). |
| `legacy_profile` | Carried over from profile data entered before the questionnaire existed, then confirmed. |

Questions that go out of date carry `refresh_after_days`; the contract reports
`refresh_due_at` and `stale`. See the appendix.

## 2. Ownership: one canonical place per fact

| Data | Single owner | Everyone else |
|---|---|---|
| Confirmed values, statuses, provenance | `onboarding.ProfileAnswer`, written only by `ProfileService` | read through the contract |
| Unconfirmed suggestions | `onboarding.ProfileAnswerDraft` | never treated as facts; not exposed by the contract |
| Version, progress, completion record | `onboarding.OnboardingSession`; access is **derived** (section 4) | |
| Actual goals | `goals.Goal` (the profile stores ids and resolves them live; onboarding never creates or edits goals) | link by id |
| Conversation messages | `mentor.Message` | context only, never a source of truth |
| Memories | `memory.MemoryEntry` | context only, never a source of truth |
| `core.UserProfile` columns `display_name`, `age_range`, `timezone`, `schedule_type`, `available_hours_per_week` | read-optimised **mirrors** of five answers, written by `ProfileService` in the same transaction | read, never assign |
| `core.UserProfile.legacy_onboarding_completed` | the old completion flag, retained for review | never used for access, not editable |
| `core.UserProfile.profile_data`, `privacy_settings` | legacy unvalidated JSON, retained | read-only through the API |

The only code that writes answers is [`onboarding/services.py`](../onboarding/services.py).
The profile page, the profile API and the onboarding API all call it, so validation,
the eligibility gate and provenance are identical everywhere. Models also validate on
`save()` and the database enforces the status/value rules with check constraints.

## 3. Eligibility

* The first question, `eligibility.adult_confirmed`, is an explicit "I am 18 or older".
  It is never inferred (an age range is not a confirmation), never drafted, and cannot be
  skipped, declined or cleared.
* Until it is `true`, **nothing else can be recorded**: the service refuses (`403
  eligibility_required`) every answer, skip, decline, section action, suggestion and
  review. Profile edits are refused the same way, so there is no bypass through the
  profile page or API.
* Answering `false` (under 18) stores only that declaration and **erases every other
  answer, suggestion and mirrored profile value** (and the legacy `profile_data`), and the
  activities and meals that were suggested from those answers, with the logs of body
  measurements and exercise weights. It also
  **deletes the user's onboarding conversation(s)**, because the chat holds those answers
  word for word and the explanation they are shown says nothing else was kept. The reply
  to that turn is returned but not stored. Other conversations are not part of onboarding
  and are left alone. Further writes return `403 ineligible`, including a chat turn when
  there is no conversation, and no onboarding conversation can be started for them. The
  API and the state expose a clear, respectful explanation (`eligibility.message`).
* The user can correct a mistaken answer; nothing erased is restored. This is a product
  decision that can be tightened (for example to require support) without a data change.
  Declaring under 18 also reopens a session that was already completed, so someone who
  later confirms they are an adult goes through the questionnaire and its review again;
  re-entering the required answers is not enough.

## 4. Completion is derived, not set

`ProfileService.complete(review_digest)` is the only way to finish, and it is
all-or-nothing. It succeeds only if, against the **live** answers:

1. the session is for the **current** questionnaire version;
2. eligibility is confirmed adult;
3. every `required` question is `confirmed` (valid under the current version);
4. every `optional` question is resolved (confirmed, skipped or declined);
5. the caller supplies the **review digest** of exactly what is stored, including any
   suggestions, which are then promoted to confirmed answers atomically.

`review_digest` (from `GET /api/onboarding/review/`) is a hash over the user, version and
every status, value and suggestion. If anything changed since the user saw the review,
completion fails with `409 review_mismatch` and the user reviews again. A digest cannot
be reused across users.

Access is re-derived each time (`is_onboarded`): a completed session for the current
version **and** adult eligibility **and** every required answer still confirmed. A stored
session row alone, the legacy flag, or a client-supplied value never unlocks anything.
Declaring under 18, removing a required answer, or a new questionnaire version revokes
it. Optional answers changed after completion do not. Deleting a required answer (for
example staff handling an erasure request) also reopens the session, so completion has
to be earned again through the review.

There is no write path for completion in any API: the profile serializer exposes
`onboarding_completed` read-only, derived from the above.

## 5. The read contract: `GET /api/profile/v1/`

* **Authenticated** (session or JWT) and **user-scoped**: it returns the caller's own
  profile; there is no user id parameter.
* **Available once onboarding is complete.** While it is not, the access policy (section 6)
  answers `403 onboarding_required` (or `ineligible`) instead, so another application
  never receives a half-finished profile. Check `onboarding.complete` in any response you
  do receive.
* `?include_sensitive=true` (also `1`, `yes`) includes values of sensitive questions.
  Without it they are withheld (`"redacted": true`) but their status remains.
* `Cache-Control: no-store`. Read-only: other applications must not write; changes go
  through the endpoints in section 6.

Abbreviated response:

```json
{
  "contract": {"name": "feelgood.profile", "version": 1},
  "generated_at": "2026-11-15T14:00:00Z",
  "include_sensitive": false,
  "questionnaire": {"version": 1, "fingerprint": "d5c9f6ec..."},
  "onboarding": {"complete": true, "status": "completed", "completed_at": "2026-11-15T13:58:10Z"},
  "eligibility": {"status": "adult_confirmed", "confirmed_at": "2026-11-15T13:40:02Z"},
  "sections": [{"id": "about_you", "title": "About you", "field_ids": ["eligibility.adult_confirmed", "..."]}],
  "fields": {
    "body.height_cm": {
      "section": "health_safety", "status": "confirmed", "requirement": "optional",
      "sensitivity": "sensitive", "unit": "cm", "source": "form", "question_version": 1,
      "updated_at": "2026-11-15T13:50:00Z", "confirmed_at": "2026-11-15T13:50:00Z",
      "refresh_due_at": "2028-11-14T13:50:00Z", "stale": false, "redacted": true
    },
    "activity.disliked_activities": {"status": "confirmed", "value": [], "none": true, "unit": null, "...": "..."},
    "food.intolerances": {"status": "skipped", "unit": null, "...": "..."},
    "...": "every other question has an entry like these"
  },
  "goals": {"owner": "goals.Goal", "linked": [{"id": 12, "title": "Run 5k", "category": "fitness",
            "status": "active", "target_date": null, "progress_pct": 40}]},
  "completeness": {
    "percent_resolved": 100, "missing_required": [], "unresolved_optional": [],
    "skipped": ["food.intolerances"], "declined": [], "needs_review": [], "stale": [],
    "pending_drafts": 0
  },
  "safety": {
    "clearance": "not_assessed",
    "topics": {"food_allergies": {"status": "not_provided", "incomplete": false,
               "fields": {"food.allergies": "confirmed", "food.intolerances": "skipped"}, "description": "..."},
               "...": "one entry per topic: injuries, health_conditions, clinician_guidance, pregnancy"},
    "unresolved_topics": ["food_allergies"],
    "limit_recommendations": true,
    "limit_reasons": ["food_allergies_not_provided"]
  },
  "disclaimer": "Everything here is what the user told us. ..."
}
```

### Field entries

| Key | Meaning |
|---|---|
| `status` | `confirmed`, `skipped`, `declined`, `unknown` or `needs_review`. |
| `value` | Present only when `confirmed` and not redacted. Typed, in the canonical `unit`. |
| `none` | With `value`: `true` when the user said "none". |
| `redacted` | `true` when a sensitive value is withheld. |
| `unit` | Canonical unit (`cm`, `kg`, `minutes`, `hours_per_week`, ...) or `null`. Values are always stored in it. |
| `source`, `question_version`, `updated_at`, `confirmed_at` | Provenance. `null` until answered. |
| `refresh_due_at`, `stale` | Freshness (confirmed answers with a refresh interval only). |
| `requirement`, `sensitivity`, `section` | Copied from the catalog for convenience. |

Until adult eligibility is confirmed every field other than eligibility is `unknown`,
whatever is stored.

### Safety summary

`safety.topics` groups the questions that matter for safe personalisation:
`food_allergies`, `injuries`, `health_conditions`, `clinician_guidance` and `pregnancy`.
Each has a status:

| Topic status | Meaning |
|---|---|
| `reported` | The user reported at least one item. Apply it. `incomplete: true` if other questions in the topic are still open. |
| `none_reported` | Every question asked in the topic was answered "none". Still unverified. |
| `not_provided` | Anything else: unknown, skipped or declined. **Not** the same as none. |

`limit_recommendations` is `true` (with `limit_reasons`) whenever adulthood is not
confirmed, onboarding is incomplete, or a topic that was asked is `not_provided`.
Completing onboarding does **not** clear it: a user can finish while skipping every
safety question.

### Rules for consumers

1. Treat anything that is not `confirmed` as **unknown**; never default it to "no".
2. `"none": true` is the only way the user said "none".
3. Do not rely on a `stale` value for a safety decision without asking again.
4. Treat `needs_review` as unknown.
5. If `safety.limit_recommendations` is `true`, withhold or limit recommendations and
   apply every `reported` topic.
6. Ask for `include_sensitive=true` only when the feature needs it.
7. Ignore keys you do not recognise: v1 grows additively (section 8).
8. Never present `clearance`/statuses to the user as a medical judgement.

## 6. Onboarding API

All endpoints are authenticated and user-scoped. Mutations by a session-authenticated
browser need a CSRF token.

| Endpoint | Purpose |
|---|---|
| `GET /api/onboarding/` | Section progress, where to resume (`resume.next_action`: `confirm_eligibility`, `answer`, `review`, `completed`, `ineligible`), pending suggestions, blockers. |
| `GET /api/onboarding/questionnaire/` | The catalog: wording, types, units, choices, bounds, skip/decline eligibility, fingerprint. |
| `GET /api/onboarding/review/` | Every answer and suggestion in order, blockers, and `review_digest`. |
| `PUT /api/onboarding/answers/<field_id>/` | `{"status": "confirmed", "value": ..., "unit": ...}` or `{"status": "skipped" \| "declined" \| "unknown"}`. |
| `DELETE /api/onboarding/answers/<field_id>/` | Remove the user's value (optional questions only): back to `unknown`. |
| `POST /api/onboarding/sections/<id>/skip/` and `.../decline/` | Resolve every unresolved *optional* question in a section. Required ones are untouched, and so is any value the user gave (including one that needs reconfirming after a questionnaire upgrade). Any pending suggestion for a question that is skipped or declined is discarded (an explicit choice outranks a passive suggestion, so review can never confirm it). Skipping leaves the earlier profile column as it was; declining clears it, because declining removes any earlier value. |
| `POST /api/onboarding/drafts/<field_id>/confirm/` | Accept a suggestion. |
| `DELETE /api/onboarding/drafts/<field_id>/` | Discard a suggestion (idempotent, `204`). |
| `POST /api/onboarding/complete/` | `{"review_digest": "..."}`. Completes or explains why not. |
| `GET /api/onboarding/conversation/` | The onboarding conversation so far and what to offer next (`ui`). **Never creates anything**: with no conversation it returns `conversation_id: null`. |
| `POST /api/onboarding/conversation/` | Start the onboarding conversation, or return the one that exists. Idempotent: `201` the first time, `200` after. See "The onboarding conversation". |
| `DELETE /api/onboarding/conversation/` | Delete the live onboarding conversation and the unconfirmed suggestions that came from it. Confirmed answers and progress stay. `204`, also when there is none. |
| `POST /api/onboarding/chat/` | One turn of the conversation. See "The onboarding conversation". |

Errors are `{"detail", "code", ...}`:

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Malformed body. |
| 400 | `invalid_value` | Value rejected; `field_id` and `reason` (`type`, `range`, `choice`, `unit`, `conflict`, `goal_not_found`, ...). The message never repeats the input. |
| 400 | `not_allowed` | For example skipping a required question. |
| 400 | `invalid_turn` | A chat turn that is malformed (unknown action, empty or over-long message, or a skip or decline without the `field_id` / `section_id` it is for). |
| 400 | `review_required` | `complete` without a digest. |
| 401 | | Not authenticated. |
| 403 | `onboarding_required` / `ineligible` | Onboarding is not complete (any route outside the allowed set below) / under 18. |
| 403 | `eligibility_required` / `ineligible` | Adulthood not confirmed / under 18. |
| 404 | `unknown_field` / `unknown_section` | |
| 409 | `state_conflict` | For example skipping an answered question (clear it first). |
| 409 | `conversation_required` | A chat turn before the conversation was started. |
| 409 | `turn_conflict` | The conversation is no longer at the question the turn was for (another window answered, skipped or went back), or it was deleted while the turn was handled. The turn was not applied (a choice that was already saved before the conversation was deleted is kept). Reload. |
| 409 | `turn_in_progress` | Another turn of this conversation (or this very turn, sent again) is still being handled. Turns are served one at a time. Nothing was applied: wait a moment and re-read the conversation. |
| 409 | `review_mismatch` | Answers changed since the review. |
| 409 | `onboarding_incomplete` | `blockers[]`: `required_unanswered`, `optional_unresolved`, `needs_reconfirmation`, `invalid_suggestion`. |
| 502 | `provider_unavailable` | The language model could not be used for a free-text turn. Nothing was saved. |

The existing `GET/PUT/PATCH /api/profile/` and the profile page remain, and now go
through the same service: only values the user actually changed are applied (saving a
form never silently confirms untouched suggestions; an untouched legacy value is compared
in canonical form), and one invalid field rejects the whole edit.

### Access while onboarding is incomplete

One policy ([`onboarding/access.py`](../onboarding/access.py)), applied by a middleware to
**every** request, so pages and API endpoints, session cookies and JWTs are held to the
same rule. A signed-in user who has not completed onboarding (including everyone under 18
and everyone whose adulthood is unconfirmed) can reach only:

| Allowed | Routes |
|---|---|
| Authentication | sign in, register, sign out, token refresh (`/login/`, `/register/`, `/logout/`, `/api/auth/*`) |
| Onboarding | the `/onboarding/*` pages and `/api/onboarding/*` |
| Reviewing and correcting their own answers | the profile page and `GET/PUT/PATCH /api/profile/` |

Everything else is blocked **by default**: a route nobody listed is protected, and a test
walks the URL configuration so a new route cannot be forgotten. That covers the dashboard,
chat and check-in, goals, habits, finance, wellness, memory, the mentor API and the read
contract `/api/profile/v1/`. The Django admin has its own staff login and is exempt.

A blocked request is answered consistently:

* **`/api/...`: `403` JSON, never an HTML redirect.** `code` is `onboarding_required`, or
  `ineligible` (with the explanation as `detail`) for someone who declared they are under
  18. `onboarding` says where to continue:

  ```json
  {
    "detail": "Finish the onboarding questionnaire to use this part of Feel Good.",
    "code": "onboarding_required",
    "onboarding": {
      "status": "in_progress", "complete": false,
      "eligibility": {"status": "adult_confirmed", "message": null},
      "next_action": "answer",
      "progress": {"resolved": 9, "total": 53, "percent": 16, "required_confirmed": 3, "required_total": 6},
      "conversation_id": 12,
      "links": {"continue": "/onboarding/chat/", "conversation": "/api/onboarding/conversation/",
                "state": "/api/onboarding/", "onboarding": "/onboarding/", "chat": "/onboarding/chat/",
                "profile": "/api/profile/"}
    }
  }
  ```

* **Pages:** a redirect to the onboarding conversation, or to the introduction when none
  has been started. The blocked page is remembered (a safe, local, same-session path) and
  offered as *Continue* on the completion screen.

For `/api/` a valid bearer token decides who is acting, an invalid one gets the normal
`401`. Sign in and registration send people where they belong: the conversation to resume
(or the introduction), or the dashboard once finished, honouring a `next` only if it is an
absolute path on this site (`/goals/`; anything else, such as another site or a bare word,
is ignored).
`POST /api/auth/register/` and `.../login/` return the same `onboarding` object.
`ONBOARDING_GATE_ENABLED=false` switches the gate off, which lets the migrations roll out
before it is enforced.

**Rolling out.** Run `python manage.py migrate` before enabling the gate. `mentor/0003`
closes (never deletes) any surplus live onboarding conversation so that `mentor/0004` can
add the one-live-conversation constraint; existing conversations, messages and their order
are not changed, and no greeting is added to them. Every existing account, including one
with an old completion flag, must complete the current questionnaire.

### The onboarding conversation

* **One live conversation per user**, enforced by a database constraint. Starting is an
  explicit, idempotent operation (`POST /api/onboarding/conversation/`, or *Start* on the
  introduction page), never a side effect of loading a page. It creates the conversation,
  the persisted greeting and the first question in one transaction. A refresh, a repeat
  request or two simultaneous requests all end up in the same conversation with a single
  greeting. Finishing onboarding closes every live onboarding conversation of the user
  (`is_active = false`; its place in the history does not change). After a questionnaire
  upgrade the live conversation carries over to the new version's session, so someone who
  was part-way through simply carries on.
* **The greeting.** Every new conversation, onboarding or not, begins with the same
  persisted assistant message: *"You are speaking with Feel Good, your AI personal mentor.
  I'm here to help you define meaningful goals and guide you toward achieving them through
  personalized, actionable steps. How can I assist you today?"* After onboarding, new chats
  and check-ins are created explicitly and idempotently (`POST /api/mentor/conversations/`
  with a `creation_key`, and `POST /api/mentor/check-in/`); the check-in prompt is the
  assistant message after the greeting. Existing conversations are never altered.
* **The server owns the flow.** A state machine over the catalog decides the next
  question, what is skippable, and when the review is due. A turn is
  `{"action": ..., ...}`:

  | `action` | Fields | Effect |
  |---|---|---|
  | `message` | `text`, `field_id?` | A free-text reply, read into candidate answers (below). |
  | `answer` | `field_id`, `value`, `unit?` | A structured answer to the **current** question. |
  | `skip` / `decline` | `field_id` | Optional questions only. `skip` never replaces a value the user gave; `decline` ("I'd rather not say") is the explicit way to remove one. |
  | `skip_section` / `decline_section` | `section_id` | Every unanswered optional question in the current section. A value the user gave is never touched; `decline_section` also clears an earlier profile value for those questions. |
  | `back` / `next` | `field_id?` | Revisit the previous answer; keep an answer and carry on. |
  | `eligibility` | `adult` | The only way adulthood is recorded in the chat. |
  | `review` | | A pointer to the review page. |

  **A turn says which question it was made for.** Another window may have answered, skipped
  or gone back since this one was drawn, so `skip`, `decline`, `skip_section` and
  `decline_section` must carry the `field_id` / `section_id` the person was looking at
  (without it: `400 invalid_turn`), `answer` always carries its `field_id`, and `message`,
  `back` and `next` may. Every entry in `ui.actions` already includes it: send its `id` as
  `action` together with its `field_id` / `section_id`. If the conversation is no longer on
  that question the turn is refused with `409 turn_conflict`, changes nothing, and no model
  call is spent on it. A typed phrase without a `field_id` ("skip") applies to the current
  question.

  The reply contains the two new messages, `saved` / `rejected` details and the next
  `ui` (question, control, progress, available actions). A few exact phrases typed by the
  user ("skip", "prefer not to say", "back") are matched by the server as the same actions.
  The one exception is `eligibility` with `adult: false`: that deletes the conversation
  (section 3), so its reply carries the explanation with `conversation_id: null` and
  message ids of `null`, and nothing is stored.

  **A turn can carry a `turn_key`** (8-64 characters of `A-Z a-z 0-9 _ -`, generated by the
  client for each turn). It makes the turn safe to repeat: sending the same key again after
  a timeout, a dropped connection or a double click returns the finished turn's messages
  (with `"replayed": true` and the `ui` as it is *now*) instead of applying it twice, and
  while a turn is still being handled any other turn is refused with `409 turn_in_progress`.
  A turn that failed (`provider_unavailable`, a conflict) is recorded as failed and nothing
  else is kept; send it again, with the same key or a new one. The same mechanism serves the
  mentor chat (see [chat-context.md](chat-context.md) section 6). Without a key the turn is
  still served one at a time but cannot be replayed.
* **Opening a resumed conversation.** A new conversation's first question is the first one
  still open. The opening message says "welcome back" only when there is saved progress
  (confirmed, skipped or declined answers, or suggestions) to come back to.
* **What the model may and may not do.** It may read a free-text reply into *candidate*
  answers (a tool per question in scope, generated from the catalog) and write a short
  acknowledgement. Everything it returns is re-validated by the server: types, units,
  ranges, cross-field rules and whether the question applies. Invalid values are rejected
  with feedback and the question is asked again; ambiguous or conflicting replies get a
  clarifying note rather than a guess (when the model reads two different values for one
  question, such as "call me Asha, no, Bob", neither is kept and the user is asked which; the
  same value twice counts once). A result is only ever stored as a **suggestion**:
  confirmed answers are written only when the user confirms the review. The model never
  sees or sets the adult confirmation, never skips or declines a question, and never
  advances or completes onboarding. Its wording is validated (short, no questions, no
  numbers it was not given) and falls back to fixed text.
* **Failure.** If the provider is unavailable (or slower than `ONBOARDING_LLM_TIMEOUT_SECONDS`,
  default 20), a free-text turn fails with `502 provider_unavailable`: nothing is saved and
  no assistant message is invented.
  Buttons and forms need no model. Each turn saves its user and assistant message together,
  and the saved `tool_results` hold field ids and outcomes, never answer values.
* **Review and completion.** When every question is addressed, the chat points to
  `/onboarding/review/`: every answer, suggestion, skip and decline in plain language, with
  a *Change* link per question. *Confirm and finish* posts the review digest to
  `/onboarding/confirm/`, which calls `complete`. Only then does the completion screen
  (`/onboarding/done/`, which re-validates on the server) open the rest of the app. Missing
  health and safety information is called out there: it may limit how personalised future
  suggestions can be.

### Pages

| Page | Purpose |
|---|---|
| `GET /onboarding/` | Introduction: topics, optional sensitive questions, saving and resuming, finishing first. It makes no claim of consent. |
| `POST /onboarding/start/` | Start or resume the conversation. |
| `POST /onboarding/eligibility/` | The adult answer as a plain form, without the chat's buttons: to correct it from the introduction (for example after choosing "under 18" by mistake), and to confirm it on the chat page when scripts are off or fail. It returns to a safe local `next` (the list of questions from the chat page), or to the introduction after "under 18". |
| `GET /onboarding/chat/` | The conversation. Redirects to the introduction when none was started. While adulthood is unconfirmed it also renders the plain eligibility form, which the script removes when it takes over. |
| `GET /onboarding/review/`, `POST /onboarding/confirm/` | Review and confirm. After onboarding the review page lists the answers for correction. |
| `GET /onboarding/done/` | Completion screen; redirects back if the server does not consider the user onboarded. |
| `GET/POST /onboarding/answers/<field_id>/` | Answer, skip, decline, remove, or accept/discard a suggestion for one question without JavaScript or the language model. |

## 7. Deletion and data handling

* **Deleting an onboarding conversation** (`DELETE /api/onboarding/conversation/`, or the
  general conversation delete once onboarded) removes its messages and the *unconfirmed
  suggestions sourced from it* (each suggestion has exactly one source, so this is a
  database cascade). Confirmed answers are retained. The session is detached from the
  conversation (`SET_NULL`), stays `in_progress`, and is never marked complete. The next
  entry attaches a new onboarding conversation and resumes at the unresolved questions.
* **Deleting a conversation** (of any kind) also removes what the mentor derived from it, in the
  same transaction: its summary and the memories taken from it. Confirmed answers are never
  derived data and are retained. See [chat-context.md](chat-context.md) section 4.
* **Editing or deleting a value** later: `PUT`/`DELETE` on the answer (optional
  questions), or the profile page/API. Declining removes the value and its mirror, and so
  does clearing (including for an account that predates the questionnaire, where the value
  exists only in the legacy profile column).
* **Erasure**: deleting the account cascades to answers, suggestions and sessions. Staff
  can delete individual answers in the admin, which is otherwise read-only and never
  displays sensitive values. The admin does not show the text of onboarding messages either
  (the transcript holds the answers word for word): staff see who and when, and the page says
  "[hidden: onboarding conversation]". Other conversations remain visible to staff, which is
  why admin access is reviewed ([privacy-and-operations.md](privacy-and-operations.md)).
  Deleting an answer also resets its mirrored legacy column
  (the mentor still reads those), and deleting a required answer reopens a completed
  session. Messages already stored in the conversation are separate data: delete the
  conversation to remove them.
* **Under 18**: see section 3.
* Validation errors, the admin and the logger never contain submitted answer values (a
  message's `str()` carries no excerpt either); the
  service logs only the completion event (user id and version).
* Free text is not retained as evidence: no conversation excerpt is stored with an answer.

## 8. Migration and versioning policy

### Existing accounts

The migration `onboarding/0002_backfill_legacy_drafts` carries over compatible profile
data the user entered before the questionnaire existed, **as suggestions only**:

| Legacy column | Question | Carried over when |
|---|---|---|
| `display_name` | `communication.preferred_name` | not blank and valid |
| `age_range` | `body.age_range` | one of the five ranges |
| `timezone` | `communication.timezone` | a valid IANA name **and not the column default `UTC`** (the default is indistinguishable from "never set") |
| `schedule_type` | `schedule.work_pattern` | one of the options |
| `available_hours_per_week` | `schedule.weekly_hours_budget` | 0-168 |

Nothing is invented: no answers, no sessions, and eligibility is never inferred from an
age range. Incompatible values stay in their legacy column. The old completion flag was
**renamed** (not dropped) to `legacy_onboarding_completed` so every value is retained for
review; it grants nothing, so **every account, including those flagged complete before,
must complete the current questionnaire**. Existing chats, goals and memories are not
touched. Both migrations are reversible, and the flag survives the round trip.

Existing users confirm each suggestion during review (or change it). Roll migrations out
before any access gate is switched on, and take a backup first.

### Questionnaire versions

* A released catalog version is **immutable** in everything that affects data: field ids,
  types, bounds, units, requirement, sensitivity, safety topic. `ReleasedCatalogTests`
  pins a fingerprint of v1; changing it fails the build. Wording (`question`, `why`,
  labels) may be edited.
* To change the questionnaire, add `onboarding/catalog/v2.py`, register it in
  `CATALOGS` and raise `CURRENT_VERSION`. For a question whose meaning changed
  incompatibly set `compatible_since=2`.
* On upgrade nothing is discarded or rewritten. Answers keep the `question_version` they
  were given under. Compatible answers still count as `confirmed`; answers older than the
  question's `compatible_since` become `needs_review` (value withheld, previous value
  shown to the user at review) until reconfirmed; new optional questions are unresolved.
  Every account needs a completed session for the new version, so access is earned again,
  quickly, because most answers carry over.
* Removing a question removes it from the contract; stored rows are kept for review and
  erasure.

### Contract versions

* The contract is versioned in the URL (`/api/profile/v1/`) and in `contract.version`.
* **Additive changes stay in v1**: new top-level keys, new field entries (a new
  questionnaire version), new keys inside an entry. Consumers must ignore unknown keys.
* **Breaking changes** (renaming or removing a key, changing a type or the meaning of a
  status) ship as `/api/profile/v2/` alongside v1; v1 is deprecated with notice and only
  then removed.
* The questionnaire `version` and `fingerprint` in the response identify exactly which
  field definitions the ids refer to.

## Appendix A: question catalog (v1)

Generated from the catalog; the full wording, options and bounds are served by
`GET /api/onboarding/questionnaire/`. "Stale after" is the freshness interval for a
confirmed answer. Sensitive questions are withheld from the contract unless requested.
Counts of options are shown instead of the option lists to avoid a second copy.

**About you** (`about_you`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `eligibility.adult_confirmed` | required | no | - | never | true / false |
| `communication.preferred_name` | optional | no | - | never | text, max 100 characters |
| `communication.timezone` | required | no | - | 365 days | IANA timezone name |
| `communication.language` | optional | no | - | never | BCP 47 language tag |
| `communication.style` | optional | no | - | never | one of 3 options |
| `communication.check_in_frequency` | optional | no | - | never | one of 4 options |
| `communication.unit_system` | optional | no | - | never | one of 2 options |
| `body.age_range` | optional | no | - | 730 days | one of 5 options |

**Goals and motivation** (`goals`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `goals.focus_areas` | required | no | - | 180 days | ranked 1-3 of 11 options |
| `goals.desired_outcome` | optional | no | - | never | text, max 280 characters |
| `goals.motivation` | optional | no | - | 180 days | 0-3 of 8 options (`[]` = none) |
| `goals.target_horizon` | optional | no | - | 180 days | one of 4 options |
| `goals.approach_preferences` | optional | no | - | 180 days | 0-4 of 6 options (`[]` = none) |
| `goals.linked_goal_ids` | volunteered | no | - | never | up to 5 ids of `goals.Goal` (`[]` = none) |

**Schedule and environment** (`schedule_environment`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `schedule.weekly_availability` | required | no | minutes | 180 days | minutes for each of mon-sun |
| `schedule.preferred_times` | optional | no | - | 180 days | 1-7 of 7 options |
| `schedule.work_pattern` | optional | no | - | 365 days | one of 9 options |
| `schedule.wake_time` | optional | no | - | 365 days | `HH:MM`, 24-hour |
| `schedule.bedtime` | optional | no | - | 365 days | `HH:MM`, 24-hour |
| `schedule.weekly_hours_budget` | optional | no | hours_per_week | 180 days | number 0-168 |
| `environment.locations` | optional | no | - | 180 days | 1-6 of 6 options |
| `environment.equipment` | optional | no | - | 180 days | 0-12 of 12 options (`[]` = none) |
| `environment.practical_constraints` | optional | no | - | 180 days | 0-8 of 8 options (`[]` = none) |

**Activity baseline** (`activity`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `activity.current_level` | required | no | - | 180 days | one of 4 options |
| `activity.sessions_per_week_now` | optional | no | sessions_per_week | 180 days | whole number 0-21 |
| `activity.training_history` | optional | no | - | 365 days | one of 4 options |
| `activity.preferred_activities` | optional | no | - | never | 0-15 of 15 options (`[]` = none) |
| `activity.disliked_activities` | optional | no | - | never | 0-15 of 15 options (`[]` = none) |
| `activity.mobility_limitations` | volunteered | yes | - | 180 days | 0-9 of 9 options (`[]` = none) |
| `activity.rest_days_per_week` | optional | no | days_per_week | 180 days | whole number 0-7 |
| `activity.recovery` | optional | no | - | 180 days | one of 4 options |

**Food context** (`food`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `food.dietary_pattern` | required | no | - | 365 days | one of 7 options |
| `food.liked_foods` | optional | no | - | never | up to 15 short labels (`[]` = none) |
| `food.disliked_foods` | optional | no | - | never | up to 15 short labels (`[]` = none) |
| `food.allergies` | optional | yes | - | 365 days | up to 12 short labels (`[]` = none) |
| `food.intolerances` | optional | yes | - | 365 days | up to 12 short labels (`[]` = none) |
| `food.cultural_preferences` | optional | yes | - | 365 days | 0-8 of 8 options (`[]` = none) |
| `food.meal_slots` | optional | no | - | 180 days | 1-6 of 6 options |
| `food.cooking_resources` | optional | no | - | 365 days | 0-8 of 8 options (`[]` = none) |
| `food.cooking_time` | optional | no | - | 365 days | one of 4 options |
| `food.access` | optional | no | - | 365 days | 1-6 of 6 options |
| `food.budget` | optional | no | - | 180 days | one of 3 options |

**Health and safety** (`health_safety`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `health.injuries` | optional | yes | - | 90 days | up to 8 {area, status} pairs (`[]` = none) |
| `health.conditions` | optional | yes | - | 365 days | 0-10 of 10 options (`[]` = none) |
| `health.medication_categories` | optional | yes | - | 180 days | 0-6 of 6 options (`[]` = none) |
| `health.clinician_activity_advice` | optional | yes | - | 180 days | 0-7 of 7 options (`[]` = none) |
| `health.clinician_dietary_advice` | optional | yes | - | 180 days | 0-10 of 10 options (`[]` = none) |
| `health.pregnancy_considerations` | volunteered | yes | - | 90 days | one of 4 options (none = `not_applicable`) |
| `body.height_cm` | optional | yes | cm | 730 days | number 100-250 |
| `body.weight_kg` | optional | yes | kg | 90 days | number 25-400 |

**Habits and barriers** (`habits_barriers`)

| Field id | Requirement | Sensitive | Unit | Stale after | Value |
|---|---|---|---|---|---|
| `habits.sleep_quality` | optional | no | - | 90 days | one of 4 options |
| `habits.stress_level` | optional | yes | - | 90 days | one of 4 options |
| `habits.support` | optional | no | - | 180 days | 0-5 of 5 options (`[]` = none) |
| `habits.current_routines` | optional | no | - | 180 days | 0-7 of 7 options (`[]` = none) |
| `habits.barriers` | optional | no | - | 90 days | 0-11 of 11 options (`[]` = none) |
| `habits.readiness` | optional | no | - | 90 days | one of 4 options |
