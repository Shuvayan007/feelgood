# Rolling out onboarding, chat context and reliable delivery

How to put this release in production without surprising anyone: migrations first, switches
second, a way back at every step. Read [privacy-and-operations.md](privacy-and-operations.md)
section 6 first: the legal and privacy review is a prerequisite for real sensitive data, not a
step in this list.

## 1. What changes

| Area | Migrations (all reversible) | New switches (environment) |
|---|---|---|
| Profile and onboarding | `core` 0002 (legacy completion flag kept for review), `onboarding` 0001-0002 (answers, suggestions, sessions; legacy values backfilled **as suggestions only**) | `ONBOARDING_GATE_ENABLED` (default on) |
| Conversations | `mentor` 0002-0006 (creation keys; surplus *live* onboarding conversations are **closed, never deleted**; one-live-onboarding-chat and one-key constraints; `chat_turns`; suggestions are deleted with their conversation, a Python-side rule with no database change) | none |
| Memory and summaries | `memory` 0002 (provenance, verification, supersession, summary coverage; older duplicate summaries of one conversation are dropped, they are derived data) | `MENTOR_MEMORY_ENABLED`, `MENTOR_SUMMARY_ENABLED` (default on) |
| Activity, Nutrition and the two logs | `wellness` 0002-0004 (new tables and columns; sessions generated before 0003 get their exercises as a list instead of text) | none, but a new dependency: install `requirements.txt` first (`reportlab`, for the PDFs). Before real people use it, the rules and libraries need professional review ([wellness.md](wellness.md)) |
| The heavy model for planning weeks | `wellness` 0005 (one new table) | `AZURE_OPENAI_HEAVY_DEPLOYMENT` (**default on**, `gpt-6.2-astra`; empty switches it off), `AZURE_OPENAI_HEAVY_ENDPOINT`, `AZURE_OPENAI_HEAVY_API_KEY`, `AZURE_OPENAI_HEAVY_REASONING_EFFORT`, `AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS`, `WELLNESS_AI_WEEKS_PER_DAY` |
| Protection | none | `REQUEST_MAX_BYTES`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS`, `TRUST_PROXY_SSL_HEADER`, `PRIVACY_REVIEW_COMPLETED` |

Existing users keep their profile, goals, chats and memories. Everyone, including accounts that
were marked "onboarded" before, must complete the current questionnaire to use the rest of the
app; what they had is kept and offered back as suggestions to confirm.

A copy of every variable, with its default, is in [`.env.example`](../.env.example).

## 2. Stages

Each stage can be stopped, and the next one waits for the checks.

**Stage 0: prepare**
1. Take a database backup and **restore it somewhere** to prove it works.
2. Rehearse on a copy of production data: `python manage.py migrate`, then the full test suite
   against a scratch database, then `python manage.py ops_report`. Check row counts of users,
   goals, conversations, messages and memories before and after: they must not change.
3. `python manage.py check --deploy` and read every line. `feelgood.W001` (privacy review) and
   `W002` (gate switched off) are expected until stages 3 and 5.
4. Decide who watches the metrics in section 3 and who can flip the switches.
5. For the heavy model:
   * Create the deployment in Azure, if your region offers the model, and put its name in
     `AZURE_OPENAI_HEAVY_DEPLOYMENT`. Azure may not let you name it after the model. Where it has
     *instant access* (a preview, in West US 3 only), the model's own name works without a
     deployment, so there the default costs money from the first week.
   * Let the web server wait for it. A week can take as long as
     `AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS`, and gunicorn stops a request after 30 seconds unless told
     otherwise: `gunicorn feelgood.wsgi --worker-class gthread --threads 8 --timeout 240`. A proxy
     in front needs the same patience (nginx: `proxy_read_timeout`). Azure App Service itself gives
     up after about 230 seconds.
   * Set a budget alert on the resource.

**Stage 1: ship the code with the new behaviour switched off**
Deploy with `ONBOARDING_GATE_ENABLED=false`, `MENTOR_MEMORY_ENABLED=false` and
`MENTOR_SUMMARY_ENABLED=false`, **then** run `python manage.py migrate` (or the other way
round; the old code does not touch the new tables). With the gate off nobody is held up, and
the chat already delivers safely and speaks to the provider through one wrapper.

**Stage 2: verify**
Sign in as a test account and as an existing account; send a message, retry a failed one
(stop the provider or set an invalid endpoint in staging), delete a conversation. Run
`ops_report`: turns are being recorded, nothing is `stuck_pending_now`.

**Stage 3: turn the gate on**
Set `ONBOARDING_GATE_ENABLED=true` (or remove the line). Existing users are guided into the
questionnaire on their next request; APIs answer `403 onboarding_required` with where to go.
Watch `onboarding_completed` and `onboarding_in_progress` rise and `failed_by_code` stay low.
The gate is one switch for everyone: to stage by audience, stage by **environment** (staging,
then a quiet hour in production), not by user.

**Stage 4: memory, then summaries**
Set `MENTOR_MEMORY_ENABLED=true`; watch `memory.entries` grow, `unchecked_entries` stay at the
legacy count, and provider latency. A day later, `MENTOR_SUMMARY_ENABLED=true`. They are
independent, and either can be switched off again without a deploy (existing entries stay and
remain deletable; stored summaries are ignored while off).

**Stage 5: record the review**
When the responsible owner has completed the review, set `PRIVACY_REVIEW_COMPLETED=true`.

## 3. What to watch

`python manage.py ops_report [--hours N] [--json]` prints **counts only**: accounts by
onboarding state, onboarding started/completed in the window, chat turns by outcome and
failure code, turns stuck in flight, memories and summaries held, and which switches are on.
Run it on a schedule and alert on:

| Signal | Why |
|---|---|
| `chat_turns.failed_by_code.provider_unavailable` rising | The provider is down or throttling; users see "No reply yet" and can retry. |
| `chat_turns.failed_by_code.internal_error` > 0 | A bug: it is logged as `chat.turn.error error=<class>`. |
| `chat_turns.stuck_pending_now` > 0 | Requests lost mid-flight (a process was killed). They recover on their own after `turn_stale_seconds`; many of them means workers are being killed. |
| `chat.conversation.delete_failed` in the logs | A delete failed and **nothing was removed**; investigate before users retry. |
| `onboarding_completed` flat after the gate is on | People are stuck: look at the questionnaire, not at users' answers. |
| `llm.failed` spikes | Same as the first row, from every call site. |
| `planner.failed_by_code` rising | `NotFoundError`: no deployment of that name. `AuthenticationError`: the key. `RateLimitError`: quota. `APITimeoutError` or `Incomplete`: it thinks too long; try a lower reasoning effort. `Interrupted`: the web server stopped the request (stage 0, step 5). People get the built-in planner's week meanwhile. |
| `planner.tokens` rising faster than `planner.asked` | What the weeks cost. Lower the effort or `WELLNESS_AI_WEEKS_PER_DAY`. |
| `replaced` in `wellness.week.planned` high compared with `suggested` | The model keeps breaking the rules: look at the prompt, or the model that is deployed. |

Never log questionnaire answers or message text for analytics; the report and the logs are built
so that they cannot ([privacy-and-operations.md](privacy-and-operations.md) section 4).

Housekeeping: `python manage.py prune_memories` (daily) removes expired memories; they are
already ignored and hidden before it runs.

## 4. Going back

**Soft rollback (no deploy, usually enough).** Set the switches back: `ONBOARDING_GATE_ENABLED=false`
lets everyone back into the app; `MENTOR_MEMORY_ENABLED=false` and `MENTOR_SUMMARY_ENABLED=false`
stop remembering and summarising. `AZURE_OPENAI_HEAVY_DEPLOYMENT=` (empty) goes back to the built-in
planner; weeks that were made stay. All data stays; nothing new is lost.

**Code rollback.** The previous release can run on the migrated database only if the columns it
expects exist, and the old completion flag was renamed. So roll the code back **and** reverse the
migrations, newest first:

```
python manage.py migrate wellness 0001
python manage.py migrate memory 0001
python manage.py migrate mentor 0001
python manage.py migrate onboarding zero
python manage.py migrate core 0001
```

Rehearsed on an empty database: every step reverses and re-applies cleanly. What reversal
**cannot** give back, which is why the backup comes first:

* Everything created by the new features is dropped with its table or column: questionnaire
  answers, suggestions, sessions, turn records, memory provenance and verification, summary
  coverage, and everyone's week of activities and meals, body measurements and exercise
  weights. (Messages, conversations, goals and the profile columns stay.) Going back only to
  `wellness` 0003 drops the exercise weights and the days with a waist but no body weight.
* Onboarding conversations that `mentor` 0003 closed stay closed; the duplicate summaries
  `memory` 0002 dropped are not restored (they were derived data).
* Users who had completed the questionnaire are no longer recorded as having done so.

Restoring the backup is the only way to undo those, and it also undoes everything users did
since it was taken. Prefer the soft rollback.

## 5. Checklist before each stage

- [ ] A fresh backup, and the last restore test is recent.
- [ ] `check --deploy` read; warnings understood.
- [ ] `ops_report` run before and after, counts compared.
- [ ] Someone is watching, and knows which switch to flip.
- [ ] No log line is being added that carries a message or an answer.
