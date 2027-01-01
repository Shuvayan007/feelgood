# Wellness: a week of activity, a week of meals, and two logs

Wellness has three parts. **Activity** and **Nutrition** each hold a person's normal week, Monday
to Sunday: what they already do or eat, what was suggested from their questionnaire, or both.
Activity also has the log of exercise weights, and **Body measurements** is the other log of how
it is going. Code: [`wellness/`](../wellness/).

> **What this is not.** Suggestions are general ideas and the numbers are estimates. They are not
> medical or dietary advice, and nothing here clears anyone for anything: the answers they are
> built on are what people said about themselves, unverified
> ([profile-contract.md](profile-contract.md)). The rules in section 3 and the libraries in
> section 4 were written by developers from general knowledge. **A clinician, a dietitian and a
> physiotherapist or qualified trainer must review them before real people rely on them.**

## 1. What is stored

| Model | What it is |
|---|---|
| `ActivityEntry` | One session in the week: day, activity, title, minutes, effort, time of day, details, and a list of exercises with sets and repetitions |
| `MealEntry` | One meal or snack in the week: day, slot, title, minutes to make, details, calories and grams of protein, carbohydrate and fat |
| `LiftEntry` | The weight used for one exercise on a **date** (section 5) |
| `BodyMeasurement` | Body weight, waist or both on a **date** (section 5) |
| `WellnessRecord` | Anything else that happened on a date. It is written through the API, as before, and has nothing to do with the rest |
| `PlannerRun` | One time the heavy model was asked for a week: when, how it went, and the tokens it took. Never what was asked or answered |

The week repeats. It is not a calendar and it does not record what was done.

Each entry of the week has a `source`, and one rule follows from it: **generating replaces
suggestions and nothing else.**

| `source` | Set when | Generating again | "Remove all suggestions" |
|---|---|---|---|
| `added` | the person added it, **or edited a suggestion** | keeps it and plans around it | keeps it |
| `suggested` | it was generated | replaces it, unless there is nothing to replace it with | removes it |

`built_from` holds what a suggestion was made of: library items, or for a dish the heavy model
composed its ingredients with their grams (`rice:75`). The page uses it to check every suggestion
again each time it is shown: when someone reports a new allergy or injury, what no
longer fits is crossed out, with a warning at the top. Nothing is deleted unless they ask for it.

Suggestions are made from someone's answers, so an under-18 answer erases them together with
those answers, and both logs as well. What the person added to their week themselves is kept.

Each week can be downloaded as a PDF. It is made on the server from the same data as the page
(`wellness/pdf.py`), so the two cannot disagree.

## 2. How a week is generated

There are two planners, and one set of rules.

* **The heavy model** plans the week when it is set up (`AZURE_OPENAI_HEAVY_DEPLOYMENT`; GPT-6.2
  Astra unless you name another). It chooses the exercises with their sets and repetitions,
  composes the dishes, and lays out the week.
* **The built-in planner** works by rules from fixed libraries, and needs no provider. It makes the
  week when there is no heavy model or no usable answer, and fills the gaps in an answer.

**The model chooses. It does not decide what is safe, and it hardly gets to write.** It can only
compose dishes of foods, and sessions of exercises, that this person can have. That is what keeps
"no peanuts" a promise: every ingredient of every dish is one we know. Everything people read is
our own text; the only words of the model's are the names of dishes and strength sessions, and
only when every word is one we understand (`name_for`). "Kimchi rice bowl" becomes "Tofu, cabbage
and rice".

### What the heavy model is told

It gets **what someone's answers leave to choose from, and never the answers about their health**
(`suggest/ai_activity.py`, `suggest/ai_meals.py`; a test looks for leaks).

| For a week of activity | For a week of meals |
|---|---|
| Goals, experience, how active they are, what they enjoy and how they like to work | Goals, way of eating, foods they like and dislike as they typed them (not if it touches on health), budget, cooking time |
| The minutes they have each day, and the times that suit them | Which meals to fill, and the calories of their own that are known |
| The exercises and sessions that are open to them, and limits such as "at most 2 hard sessions" or "10 repetitions or more" | The foods that are open to them, with calories, protein and the most for one serving; "keep it plain" where that applies |
| Their own week as kinds, minutes and muscles, not as they wrote it | The daily target, and the dishes suggested last time |
| Of those exercises, how it is going with the ones they logged: "60 kg x 8, +5 kg since the first time" | |

Not their name, e-mail, age, body weight or measurements, conditions, medicines, injuries,
allergies, or what a clinician said. Somebody could still guess at a reason from what is missing
(no dairy, nothing but gentle exercise), so treat it as personal data all the same.

### What becomes of its answer

The answer is a proposal. By the time it arrives the profile may have changed, so it is checked
against the profile and the week as they are then. Each session and dish has to pass the rules in
section 3 and the ones below; what does not is replaced from the library. Servings are sized to
the daily target, and calories and macros worked out, by the server.

If there is no usable answer, a week that still fits is kept as it was. Otherwise the built-in
planner makes one, and the page says so.

### When it is asked

Each week costs real money and can take a minute or more. So a second press while the first is out
asks for nothing, one person can ask for `WELLNESS_AI_WEEKS_PER_DAY` weeks in 24 hours (a failure
counts when it was paid for, such as a time-out), and every request is made once, without retries.
Nothing is locked while it runs, and the week is saved even when the person has left the page
(`wellness/runs.py`).

| Setting | Default | Effect |
|---|---|---|
| `AZURE_OPENAI_HEAVY_DEPLOYMENT` | `gpt-6.2-astra` | The name of your deployment ([rollout.md](rollout.md) section 2 has more on that). Empty switches the heavy model off |
| `AZURE_OPENAI_HEAVY_ENDPOINT`, `AZURE_OPENAI_HEAVY_API_KEY` | those of the light model | For a deployment in another Azure resource |
| `AZURE_OPENAI_HEAVY_REASONING_EFFORT` | the model's own | `low`, `medium`, `high` or `xhigh`: how long it thinks, and what that costs |
| `AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS` | `180` | How long to wait. The web server has to allow it ([rollout.md](rollout.md) section 2) |
| `WELLNESS_AI_WEEKS_PER_DAY` | `10` | For one person, activity and meals together |

### What both keep to

**Activity.** How active someone is, their experience and what they do now set how many
sessions, how long and how hard. Each session goes on a day with enough time, built from what
their limits, places, equipment and dislikes leave.

* **Strength work is a plan**: named sessions with exercises, sets and repetitions. The built-in
  planner takes them from `wellness/suggest/splits.py`. Someone with experience, something to lift
  and a goal such as building muscle gets a split: push, pull and legs on three days; upper and
  lower body, twice each, on four; Upper A, Lower A, Push, Pull and Lower B on five. Everyone else
  gets full-body sessions. Endurance or mobility as the first goal means no split. The heavy model
  divides the week as it sees fit, within the limits below.
* **The same muscles are never trained on two days in a row**, counting the sessions someone
  added themselves as far as their names say what they train. Hard cardio is never next to another
  day of it, or to a day someone marked as hard themselves.
* **There is always a day off**, and never a suggestion on a day that already has something of
  theirs. A day gets one session, except for very active, experienced people who lift and run:
  they can get a run in the morning and lifting later, on a day with at least 80 minutes.
* What they already do counts towards the week. Poor sleep, very high stress or being often tired
  between workouts makes it lighter.
* **From the heavy model**, a session is at most half as long again as the built-in planner would
  make it, with 3 to 8 exercises of up to 5 sets (3 for someone new to it, in a lighter week, or
  when nothing heavy is allowed), and never fewer than 5 repetitions (8 for someone new to it).

**Nutrition.** What a meal contains is settled first (section 3). Of what is left, meals are
chosen for the time, budget and kitchen someone has, what they like, and variety. With a daily
target, servings are made smaller or bigger (three quarters to one and three quarters of an
ordinary one) to come close to it, and a snack or more is added when someone's usual meals would
fall well short. A meal or snack that nothing fits is left empty and named. No dish from the heavy
model is served more than 3 times in the week, or twice in a day.

## 3. The safety rules

One principle: **apply what can be checked, and step aside where it cannot.** "No dairy" can be
checked against a list of ingredients. "Low sodium" cannot, so nothing is suggested and the
person is pointed to whoever gave the advice. *Unknown* is never read as "nothing to report",
and an answer that is out of date counts as unknown. When several rules apply, the strictest
wins. The page says what was applied, without naming a condition or a medicine.

These tables restate [`rules.py`](../wellness/suggest/rules.py) and
[`targets.py`](../wellness/suggest/targets.py). Change them together.

### Activity

Effort is gentle, moderate or hard. *Impact* is running and jumping. *Heavy* is substantial
weights, or holding up or lifting much of your own (a plank, a pull-up). *Contact* is sports and
bike rides with a risk of blows or falls.

| What the person told us | What it does |
|---|---|
| A clinician said: only with supervision, or another restriction | **Nothing is suggested** |
| Pregnant, after a birth, or breastfeeding | **Nothing is suggested** |
| A clinician said: avoid high impact / heavy lifting | No impact / nothing heavy |
| A clinician said: low intensity only, or a heart-rate limit | Gentle effort only |
| A clinician said: avoid heat | Never at midday or in the afternoon |
| Heart or circulatory condition, heart medicine, a condition listed as "other" | Gentle effort only; no impact, nothing heavy, no contact |
| High blood pressure, or medicine for it | At most moderate; nothing heavy |
| Bone or joint condition, a medicine listed as "other" | At most moderate; no impact, nothing heavy |
| Blood thinners | At most moderate; no contact |
| Diabetes or blood sugar, breathing or asthma, kidney, thyroid or hormonal, history of disordered eating, and the medicines for diabetes and asthma | At most moderate |
| Digestive condition | No change |
| An injury that is current, recovering or recurring; limited movement in an area | Nothing that loads that area. If the area is "other": gentle effort only; no impact, nothing heavy, no contact |
| A past injury | No impact and nothing heavy for that area. If the area is "other": none at all |
| Uses a mobility aid, or prefers to sit | Seated movements only |
| Difficulty with balance | Nothing that depends on balance |
| Injuries, conditions, medicines or clinician advice **unknown**; or pain given as an obstacle without saying where | At most moderate; no impact, nothing heavy, no contact. The page lists what is unknown |

Where heavy weights or anything beyond gentle effort are ruled out, strength sessions also use
10 or more repetitions and do not say to add weight.

### Nutrition

| What the person told us | What it does |
|---|---|
| Food allergies **unknown**, or out of date | **Asks first.** Nothing is suggested until there is an answer, which can be "none" |
| A food allergy we do not understand | **Asks first**, and says which word |
| A food allergy | No meal that contains it, or has a packaged ingredient that often carries traces of it. An allergy to one nut leaves out all tree nuts, and one to one fish leaves out all fish |
| A clinician said: gluten-free or dairy-free | As an allergy |
| A clinician said: high protein | Meals with more protein come up more |
| Any other advice about food from a clinician | **Nothing is suggested** |
| Diabetes or blood sugar, kidney disease, history of disordered eating; insulin or other diabetes medicine, blood thinners | **Nothing is suggested**: food is part of how these are looked after, or interferes with them |
| Pregnant, after a birth, or breastfeeding | **Nothing is suggested** |
| Any other condition or medicine, except asthma and bone or joint conditions | Nothing salty, sweet or rich |
| A food intolerance | No meal that contains it. One we do not understand is named, so they can look for it |
| Intolerances, conditions, medicines or clinician advice **unknown** | Nothing salty, sweet or rich. The page lists what is unknown |
| Way of eating; halal, kosher, no pork, beef, alcohol, onion or garlic | Left out by ingredient. A way of eating we have no list for gets plant-based meals |

A dish in the library was tagged by hand. One that the heavy model composed is judged by what is
in it ([`nutrition.py`](../wellness/suggest/nutrition.py)):

| | |
|---|---|
| Salty | it has soy sauce or cheese |
| Sweet | more than 20 g of dates and raisins |
| Rich | it has cheese, or more than 25 g of fat that is over 40% of its energy |
| Cooked without heat, or only in a microwave | only what the library eats or cooks that way. So no raw chicken, eggs, fish or dals |
| Amounts | never more of a food than the biggest serving in the library stretched as far as it goes, or a 30 g handful of nuts |

Pregnancy is not a question everyone is asked, so not hearing about it changes nothing. Both
pages tell anyone who is pregnant to talk to a doctor first.

### The daily calorie and macro target

| Part | How it is worked out |
|---|---|
| When there is none | No body weight given, or any health reason in the table above for not suggesting meals. The page says why |
| Energy to hold weight | 29, 31, 34 or 37 kcal for each kg, from sedentary to very active; 2 less from age 55. Above a BMI of 30, only 40% of the weight over a BMI of 25 counts |
| Losing fat comes first | Up to 500 kcal or 20% less, whichever is smaller, and not below 1,500 kcal (or what holds their weight, if that is lower) |
| ... but never a deficit | without a height, below a BMI of 20, with a condition or medicine that can affect food, or with the health questions unanswered |
| Building muscle / gaining weight comes first | 250 / 350 kcal more |
| Protein | 1.6 g for each kg when muscle, strength, fat loss, sport or gaining weight is a goal, or a clinician advised more protein, and the health answers are known and clear; otherwise 1.2 g. At most 35% of the energy |
| Fat, carbohydrate | 28% of the energy, and at least 0.6 g for each kg; the rest |

"Comes first" means ranked highest among those three goals.

## 4. The libraries

[`food_library.py`](../wellness/suggest/food_library.py) has over 100 meals,
[`nutrients.py`](../wellness/suggest/nutrients.py) what their ingredients contain and how much of
each a serving uses, and [`activity_library.py`](../wellness/suggest/activity_library.py) nearly
100 sessions and exercises. The rules only work as well as the lists in them, so when adding
something:

* **A meal lists every ingredient**, the oil and the garnish included. A new ingredient gets its
  food groups, every group its packaged versions often carry traces of, and its values per 100 g.
* **A meal says how much of each ingredient one serving uses.** Grains, flours and dals are weighed
  dry; beans and chickpeas cooked.
* **An exercise lists every part of the body it loads.** Holding a band or a bar loads the hands,
  and standing work loads the feet. When in doubt, list one more.
* **A general word means everything it can mean.** "Dry fruits" includes nuts, and "spices"
  includes cinnamon and pepper (`GENERAL_WORDS`).

`wellness/tests/` checks meals against their titles, values against the energy their macros add up
to, exercises against their descriptions, and the weeks of 2,000 random people against what they
said, using a second set of lists written by hand. Another 2,200 random people get random answers
from a made-up model, most of them wrong in some way, and those weeks have to pass the same
checks. A new option in the questionnaire fails a test until it has a rule.

## 5. The logs

**Exercise weights.** Every exercise of a session has its own row on that session's *Log weights*
page, and any other exercise can be logged too. What is stored is the heaviest set: the weight,
the repetitions, and **how the weight was counted**: each dumbbell, plates, bar and plates
together, machine, band, or added to body weight. Weights counted differently are never compared,
because 20 kg in each hand is not less than 40 kg on a bar.

* A weight belongs to the **name** of the exercise, not to a session. Generating a new week
  replaces its sessions, and the history stays. "Lat pulldown" and "Lat pull-downs" are the same
  exercise (`exercises.key_of`); "Bench press" and "Barbell bench press" are not.
* "Back squat or hack squat" has a row for each.
* There is one entry for an exercise and a date. Logging it again replaces it.
* Without a weight, as for pull-ups, the repetitions are the progress.

**Body measurements.** Body weight, waist or both, one entry for a date. Leaving one out keeps
what that date already had. The newest weight is also the profile's weight answer, which the
calorie target uses: logging a weight updates the profile, and removing the newest entry takes the
profile back to the one before. An older date never overrides a later change made on the profile
page. The waist is only kept in the log. Nothing is concluded from it.

**How they change a plan.** [`progress.py`](../wellness/progress.py) is the one place that says
what the logs add up to: `trend()` for a body measurement (latest, change since the start and over
four weeks, seven-day average) and `lifts()` for the exercises (latest, previous, first and best
of what can be compared). Read from there, not from the tables.

* **Exercise weights** go to the heavy model with the next week of activity (`lifted()`), so that it
  can keep the exercises someone is progressing in and change the ones that have stalled. Only
  exercises of the library that are open to them are sent, under our names for them.
* **Body measurements are not sent.** They are health data. The newest weight sets the daily target,
  and only the target is sent. Sending more than that is a decision for the review in
  [privacy-and-operations.md](privacy-and-operations.md) section 6.

## 6. Known limits

* **Allergy words are English**, with common Hindi food names in Latin letters. Anything else is
  "not understood", which asks first, so it costs a question and not a mistake.
* **Only listed ingredients are known**, not brands or kitchens. The page says to read labels.
* **Calories and macros are estimates** from rounded, typical values. A meal someone adds counts
  only when they give its numbers; the page says how many were left out.
* **What a person adds is not checked.** It is their own routine, and it can go beyond what would be
  suggested to them.
* **A plan changes when someone presses Generate**, not by itself. Neither the week nor the logs
  have an API.
* **How good the heavy model's weeks are has not been evaluated.** The rules make them safe by the
  standard of section 3, not good. Have the professionals who review the rules look at some too.
* **Its request runs inside a web request.** That is simple and loses nothing, but it holds a
  worker for as long as it takes. With many people generating at once it needs a job queue.
* **The PDF prints Western European letters only.** Other text, Hindi for example, comes out as
  black boxes.
* **The mentor in the chat sees neither the week nor the logs.** It says where to find the week, and
  still does not write plans itself ([chat-context.md](chat-context.md) section 7).
