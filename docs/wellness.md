# Wellness: a week of activity and a week of meals

Wellness has two halves, **Activity** and **Nutrition**. In each one a person has a normal week,
Monday to Sunday. They can add what they already do or eat, have the rest suggested from what
they told us in the questionnaire, or both. Code: [`wellness/`](../wellness/).

> **What this is not.** Suggestions are general ideas. They are not medical or dietary advice,
> and nothing here clears anyone for anything: the answers they are built on are what people
> said about themselves, unverified ([profile-contract.md](profile-contract.md)). The rules in
> section 3 and the two libraries in section 4 were written by developers from general
> knowledge. **A clinician, a dietitian and a physiotherapist or qualified trainer must review
> them before real people rely on them.**

## 1. What is stored

| Model | What it is |
|---|---|
| `ActivityEntry` | One session in the week: day, activity, title, minutes, effort, time of day, details |
| `MealEntry` | One meal or snack in the week: day, slot, title, minutes to make, details |
| `WellnessRecord` | Something that happened on a **date** (workout, measurement, meal, sleep). It is written through the API, as before, and has nothing to do with the week |

The week repeats. It is not a calendar and it does not record what was done.

Each entry has a `source`, and one rule follows from it: **generating replaces suggestions and
nothing else.**

| `source` | Set when | Generating again | "Remove all suggestions" |
|---|---|---|---|
| `added` | the person added it, **or edited a suggestion** | keeps it and plans around it | keeps it |
| `suggested` | it was generated | replaces it, unless there is nothing to replace it with | removes it |

`built_from` holds the library items a suggestion came from. The page uses it to check every
suggestion again each time it is shown: when someone reports a new allergy or injury, what no
longer fits is crossed out, with a warning at the top. Nothing is deleted unless they ask for it.

Suggestions are made from someone's answers, so an under-18 answer erases them together with
those answers. What the person added themselves is kept.

## 2. How a week is generated

By rules, on the server, from two fixed libraries. **The language model is not involved**, for
two reasons: health answers never leave the server for this, and "no peanuts" can only be
promised about meals whose ingredients are all known.

**Activity.** How active someone is, their experience and what they do now set how many
sessions, how long and how hard. Then: days with enough time, spread out; a mix of strength,
cardio and mobility that leans towards their goals; and sessions their limits, places,
equipment and dislikes leave. There is at most one suggestion a day, never on a day that
already has something of theirs, and never so many that there is no day off. Suggested strength
work, and anything hard, always has a day in between. What they already do counts towards the
week. Poor sleep, very high stress or being often tired between workouts makes it lighter.

**Nutrition.** What a meal contains is settled first (section 3). Of what is left, meals are
chosen for the time, budget and kitchen someone has, what they like, and variety. A meal or
snack that nothing fits is left empty and named. There are no calories, portions or targets.

## 3. The safety rules

One principle: **apply what can be checked, and step aside where it cannot.** "No dairy" can be
checked against a list of ingredients. "Low sodium" cannot, so nothing is suggested and the
person is pointed to whoever gave the advice. *Unknown* is never read as "nothing to report",
and an answer that is out of date counts as unknown. When several rules apply, the strictest
wins. The page says what was applied, without naming a condition or a medicine.

These tables restate [`wellness/suggest/rules.py`](../wellness/suggest/rules.py). Change them
together.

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

Pregnancy is not a question everyone is asked, so not hearing about it changes nothing. Both
pages tell anyone who is pregnant to talk to a doctor first.

## 4. The two libraries

[`food_library.py`](../wellness/suggest/food_library.py) has about 100 meals and
[`activity_library.py`](../wellness/suggest/activity_library.py) about 80 sessions and exercises.
The rules only work as well as the lists in them, so when adding something:

* **A meal lists every ingredient**, the oil and the garnish included. A new ingredient gets its
  food groups, and every group its packaged versions often carry traces of.
* **An exercise lists every part of the body it loads.** Holding a band or a bar loads the hands,
  and standing work loads the feet. When in doubt, list one more.
* **A general word means everything it can mean.** "Dry fruits" includes nuts, and "spices"
  includes cinnamon and pepper (`GENERAL_WORDS`).

`wellness/tests/` checks meals against their titles, exercises against their descriptions, and
the weeks of 2,000 random people against what they said, using a second set of lists written by
hand. A new option in the questionnaire fails a test until it has a rule.

## 5. Known limits

* **Allergy words are English**, with common Hindi food names in Latin letters. Anything else is
  "not understood", which asks first, so it costs a question and not a mistake.
* **Only listed ingredients are known**, not brands or kitchens. The page says to read labels.
* **What a person adds is not checked.** It is their own routine.
* **It does not adapt** to what was actually done, and the week has no API yet.
* **The mentor does not see the week.** In chat it says where to find it, and still does not
  write plans itself ([chat-context.md](chat-context.md) section 7).
