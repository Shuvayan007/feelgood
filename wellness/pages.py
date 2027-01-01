"""The Wellness pages: an overview, and a week each for Nutrition and Activity. The logs of
body measurements and lifted weights are in ``log_pages``.

The two weeks work the same way, so they share their views and templates; ``Page`` holds what
differs. The page and its PDF are both built from ``_week``, so they cannot disagree.
Everything is a plain form that redirects when it is done, so it works without JavaScript and
reloading never repeats anything.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core import llm

from . import forms, pdf, progress, runs, services, units
from .exercises import alternatives, dose, key_of
from .log_pages import lift_url
from .models import ActivityEntry, Day, LiftEntry, MealEntry, WellnessRecord
from .suggest.activity import KIND_OF
from .suggest.activity_library import ITEMS
from .suggest.facts import Facts
from .suggest.nutrients import split
from .suggest.rules import FINISH_ONBOARDING
from .suggest.targets import WEIGHT, NoTarget, Target

RECENT_RECORDS = 50


@dataclass(frozen=True)
class Page:
    key: str                          # also the name of its URL
    title: str
    part: services.Part
    add_form: type
    edit_form: type
    unit: tuple[str, str]
    add_title: str
    add_text: str
    generate_text: str
    # What the heavy model is told, when there is one. Keep it true (suggest/ai_*.py).
    ai_text: str
    caution: str
    # The answers worth showing as what a week was based on: (question, label).
    based_on: tuple[tuple[str, str], ...]


PAGES = {
    'activity': Page(
        key='activity', title='Activity', part=services.ACTIVITY,
        add_form=forms.AddActivityForm, edit_form=forms.EditActivityForm,
        unit=('session', 'sessions'),
        add_title='Add what you already do',
        add_text='Running on Mondays, a walk after dinner, leg day at the gym: put in what your week looks like now.',
        generate_text='We put a week together from what you told us about your goals, time, equipment and limits.',
        ai_text=(
            'An AI model plans it from your goals, experience, free time and the weights you logged, and we check every '
            "exercise. It only sees exercises that suit you: it isn't told your name or your health answers."
        ),
        caution=(
            'These are general ideas, not medical advice. Stop if something hurts or you feel unwell. Talk to a '
            'doctor first if you are pregnant, have a health condition or are unsure.'
        ),
        based_on=(
            ('goals.focus_areas', 'Focus'), ('activity.current_level', 'How active you are'),
            ('activity.training_history', 'Experience'), ('schedule.weekly_availability', 'Time'),
            ('environment.locations', 'Places'), ('environment.equipment', 'Equipment'),
            ('activity.preferred_activities', 'You enjoy'), ('activity.disliked_activities', 'You avoid'),
        ),
    ),
    'nutrition': Page(
        key='nutrition', title='Nutrition', part=services.NUTRITION,
        add_form=forms.AddMealForm, edit_form=forms.EditMealForm,
        unit=('meal', 'meals'),
        add_title='Add what you already eat',
        add_text='Put in the meals and snacks your week already has, on one day or on several.',
        generate_text='We choose meals that fit the way you eat, your allergies, your kitchen and your time.',
        ai_text=(
            'An AI model plans it from your goals, tastes, kitchen and daily target, and we check every ingredient. It '
            "only sees foods that suit you: it isn't told your name, your allergies or your health answers."
        ),
        caution=(
            'These are general ideas, not medical or dietary advice. Where a meal says olive oil, use whichever oil '
            'suits you. We only know about the ingredients listed, so read labels if you have an allergy. Talk to a '
            'doctor or dietitian first if you are pregnant or have a health condition.'
        ),
        based_on=(
            ('food.dietary_pattern', 'How you eat'), ('goals.focus_areas', 'Focus'),
            ('food.liked_foods', 'You enjoy'), ('food.disliked_foods', 'You avoid'),
            ('food.meal_slots', 'Meals and snacks'), ('food.cooking_resources', 'Kitchen'),
            ('food.cooking_time', 'Time to cook'), ('food.budget', 'Budget'),
        ),
    ),
}
# Why the heavy model did not make a week, and what there is instead.
_TROUBLE = {
    services.NO_ANSWER: "Our AI planner couldn't put your week together just now",
    services.ENOUGH: "You've asked our AI planner for as many weeks as it makes for one person in a day",
}
_SLOTS = list(MealEntry.Slot)
_TIMES = ['', *ActivityEntry.Time]


# ── what the templates show ─────────────────────────────────────

def _minutes(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f'{rest} min'
    return f'{hours} h {rest} min' if rest else f'{hours} h'


def _order(entry) -> tuple:
    if isinstance(entry, MealEntry):
        return _SLOTS.index(entry.slot), entry.pk
    return _TIMES.index(entry.time_of_day), entry.pk


def _exercises(entry, lifts: dict[str, LiftEntry], imperial: bool) -> list[dict]:
    """What a session asks for and, where it was logged, the weight each exercise was last done with."""
    rows = []
    for exercise in entry.exercises:
        names = alternatives(exercise['name'])
        done = [lifts[key_of(name)] for name in names if key_of(name) in lifts]
        last = max(done, key=lambda e: e.date, default=None)
        rows.append({'name': exercise['name'], 'dose': dose(exercise), 'last': last and {
            'text': (f'{last.exercise}: ' if len(names) > 1 else '') + units.lift(last, imperial),
            'date': last.date, 'url': lift_url(last.exercise),
        }})
    return rows


def _row(entry, page: Page, advice: services.Advice, lifts: dict[str, LiftEntry] | None = None) -> dict:
    exercises, numbers = [], ''
    if isinstance(entry, MealEntry):
        badge, facts = entry.get_slot_display(), [f'{_minutes(entry.minutes)} to make' if entry.minutes else '']
        if entry.calories is not None:
            numbers = f'{entry.calories:,} kcal'
            if None not in (entry.protein_g, entry.carbs_g, entry.fat_g):
                numbers += f' \u00b7 P {entry.protein_g} g \u00b7 C {entry.carbs_g} g \u00b7 F {entry.fat_g} g'
    else:
        badge = entry.get_activity_display()
        facts = [
            _minutes(entry.minutes), entry.get_effort_display() if entry.effort else '',
            entry.get_time_of_day_display() if entry.time_of_day else '',
        ]
        exercises = _exercises(entry, lifts or {}, units.is_imperial(advice.facts))
    return {
        'id': entry.pk, 'badge': badge, 'title': entry.title, 'facts': ' \u00b7 '.join(f for f in facts if f),
        'details': entry.details, 'suggested': entry.is_suggested, 'exercises': exercises, 'numbers': numbers,
        'amounts': isinstance(entry, MealEntry) and (entry.calories, entry.protein_g, entry.carbs_g, entry.fat_g),
        'fits': services.still_fits(entry, page.part, advice),
        'url': reverse(f'{page.key}_entry', args=[entry.pk]),
        'log_url': reverse('activity_log', args=[entry.pk]) if exercises else '',
        'unlisted': not exercises and page.key == 'activity' and KIND_OF.get(entry.activity) == 'strength',
        'day': entry.get_day_display(),
    }


def _entries(user, page: Page) -> list:
    return sorted(page.part.model.objects.filter(user=user), key=_order)


def _session_name(entry, several: bool) -> str:
    """One session as the week's overview names it: "Upper A", "Short easy run (35 min)"."""
    extra = [] if KIND_OF.get(entry.activity) == 'strength' else [f'{_minutes(entry.minutes)}']
    if several and entry.time_of_day:
        extra.append(entry.get_time_of_day_display().lower())
    return f'{entry.title} ({", ".join(extra)})' if extra else entry.title


def _nutrition_totals(entries) -> dict | None:
    """Calories and macros of the meals that have numbers, and how many do not."""
    counted = [e for e in entries if e.calories is not None]
    if not counted:
        return None
    grams = {name: sum(getattr(e, f'{name}_g') or 0 for e in counted) for name in ('protein', 'carbs', 'fat')}
    protein, carbs, fat = split(grams['protein'], grams['carbs'], grams['fat'])
    return {
        'kcal': sum(e.calories for e in counted), **grams,
        'shares': {'protein': protein, 'carbs': carbs, 'fat': fat},
        'uncounted': len(entries) - len(counted),
    }


def _average(days: list[dict]) -> dict | None:
    """A typical day of the week, over the days that have numbers."""
    totals = [day['totals'] for day in days if day['totals']]
    if not totals:
        return None
    average = {name: round(sum(t[name] for t in totals) / len(totals)) for name in ('kcal', 'protein', 'carbs', 'fat')}
    protein, carbs, fat = split(average['protein'], average['carbs'], average['fat'])
    average['shares'] = {'protein': protein, 'carbs': carbs, 'fat': fat}
    average['days'] = len(totals)
    average['uncounted'] = sum(t['uncounted'] for t in totals)
    return average


def _week(user, page: Page, advice: services.Advice) -> dict:
    """The seven days, with what a page or a PDF says about each."""
    entries = _entries(user, page)
    today = advice.facts.today()
    walking_is_fine = page.key == 'activity' and advice.limits.allows(ITEMS['easy_walk'])
    lifts = progress.latest_lifts(user, [
        name for e in entries if page.key == 'activity' for x in e.exercises for name in alternatives(x['name'])
    ])
    days = []
    for day in Day:
        mine = [e for e in entries if e.day == day]
        days.append({
            'name': day.label, 'today': day == today,
            'rows': [_row(entry, page, advice, lifts) for entry in mine],
            'totals': _nutrition_totals(mine) if page.key == 'nutrition' else None,
            'session': '; '.join(_session_name(e, len(mine) > 1) for e in mine) if page.key == 'activity' else '',
            'rest': 'Ordinary walking is fine.' if walking_is_fine and entries and not mine else '',
        })
    return {
        'entries': entries, 'days': days,
        'outdated': sum(not row['fits'] for day in days for row in day['rows']),
        'average': _average(days) if page.key == 'nutrition' else None,
    }


def _summary(page: Page, week: dict, target) -> list[dict]:
    entries = week['entries']
    days = len({entry.day for entry in entries})
    if page.key == 'activity':
        lifting = len({e.day for e in entries if KIND_OF.get(e.activity) == 'strength'})
        return [
            {'label': 'Active days', 'value': days}, {'label': 'Strength days', 'value': lifting},
            {'label': 'Sessions', 'value': len(entries)},
            {'label': 'Time in the week', 'value': _minutes(sum(e.minutes for e in entries))},
        ]
    average = week['average']
    return [
        {'label': 'Calories a day', 'value': f'{average["kcal"]:,}' if average else '\u2014'},
        {'label': 'Daily target', 'value': f'{target.kcal:,}' if isinstance(target, Target) else '\u2014'},
        {'label': 'Protein a day', 'value': f'{average["protein"]} g' if average else '\u2014'},
        {'label': 'Meals and snacks', 'value': len(entries)},
    ]


def _target(target, page: Page) -> dict | None:
    """The daily estimate, or why there is none, with links to what would change that."""
    links = {
        WEIGHT: (reverse('body'), 'Log your weight'),
        FINISH_ONBOARDING: (reverse('onboarding'), 'Continue getting started'),
    }

    def link(fix):
        if not fix:
            return None
        url, action = links.get(fix) or (_answer_url(fix, page), 'Go to that question')
        return {'url': url, 'action': action}

    if isinstance(target, NoTarget):
        return {'reason': target.reason, 'link': link(target.fix)}
    if target is None:
        return None
    protein, carbs, fat = split(target.protein, target.carbs, target.fat)
    return {
        'target': target, 'shares': {'protein': protein, 'carbs': carbs, 'fat': fat},
        'notes': [{'text': text, 'link': link(fix)} for text, fix in target.notes],
    }


def _answer_url(field_id: str, page: Page) -> str:
    return f'{reverse("onboarding_answer", args=[field_id])}?{urlencode({"next": reverse(page.key)})}'


def _stop(stop, page: Page) -> dict:
    if stop.fix == FINISH_ONBOARDING:
        return {'text': stop.text, 'url': reverse('onboarding'), 'action': 'Continue getting started', 'primary': True}
    if stop.fix:
        return {'text': stop.text, 'url': _answer_url(stop.fix, page), 'action': 'Go to that question', 'primary': True}
    return {'text': stop.text, 'url': reverse('onboarding_review'), 'action': 'Has this changed? Update your answers'}


# ── pages ───────────────────────────────────────────────────────

@login_required
@require_GET
def overview_view(request):
    """Both halves of the week at a glance, with what is on today."""
    facts = Facts.of(request.user)
    today = facts.today()
    halves = []
    for key in ('nutrition', 'activity'):
        page = PAGES[key]
        entries = _entries(request.user, page)
        advice = page.part.advise(facts)
        count = len(entries)
        halves.append({
            'key': key, 'title': page.title, 'url': reverse(key), 'count': count,
            'unit': page.unit[count != 1],
            'today': [_row(entry, page, advice) for entry in entries if entry.day == today],
        })
    imperial, history = units.is_imperial(facts), progress.body_history(request.user)
    body = [
        {'label': label, 'value': show(trend.latest, imperial), 'date': trend.points[0][0]}
        for name, label, show in (('weight_kg', 'Body weight', units.body_weight), ('waist_cm', 'Waist', units.waist))
        if (trend := progress.trend(history, name))
    ]
    # Exercise weights is part of Activity, not a section of its own: shown on its half.
    next(half for half in halves if half['key'] == 'activity')['lifts'] = [
        {'name': entry.exercise, 'text': units.lift(entry, imperial), 'date': entry.date}
        for entry in LiftEntry.objects.filter(user=request.user)[:3]
    ]
    return render(request, 'wellness/overview.html', {
        'halves': halves,
        'today': Day(today).label,
        'body': body,
        # Logged through the API: workouts, measurements, meals and sleep on a given date.
        'records': WellnessRecord.objects.filter(user=request.user)[:RECENT_RECORDS],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def week_view(request, page):
    """One half of the week. Posting to it adds an entry to one or more days."""
    page = PAGES[page]
    form = page.add_form(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        added, there = services.add(request.user, page.part, form.cleaned_data['days'], form.values())
        if added:
            flash.success(request, f'Added to {_day_list(added)}.')
        if there:
            flash.info(request, f'Already on {_day_list(there)}, so it was not added again.')
        return redirect(page.key)

    advice = page.part.advise(Facts.of(request.user))
    week = _week(request.user, page, advice)
    return render(request, 'wellness/week.html', {
        'page': page, 'form': form,
        'generate_url': reverse(f'{page.key}_generate'), 'clear_url': reverse(f'{page.key}_clear'),
        'pdf_url': reverse(f'{page.key}_pdf'),
        'summary': _summary(page, week, advice.target),
        'days': week['days'],
        'average': week['average'],
        'target': _target(advice.target, page),
        'has_entries': bool(week['entries']),
        'has_suggestions': any(entry.is_suggested for entry in week['entries']),
        'outdated': week['outdated'],
        'ai': llm.has_heavy_model(),
        'in_flight': runs.in_flight(request.user, page.key),
        'stops': [_stop(stop, page) for stop in advice.stops],
        'notes': advice.notes,
        'unknown': [{'label': u.label, 'url': _answer_url(u.field_id, page)} for u in advice.limits.unknown],
        'based_on': [
            {'label': label, 'value': advice.facts.shown(field_id)}
            for field_id, label in page.based_on if advice.facts.value(field_id)
        ],
    })


@login_required
@require_GET
def pdf_view(request, page):
    """The week as a PDF to download."""
    page = PAGES[page]
    advice = page.part.advise(Facts.of(request.user))
    week = _week(request.user, page, advice)
    facts = advice.facts
    name = facts.value('communication.preferred_name', '')
    on = timezone.localdate(timezone=facts.zone())
    if page.key == 'activity':
        content = pdf.activity_plan(week, name=name, on=on, notes=advice.notes, caution=page.caution)
    else:
        content = pdf.nutrition_plan(
            week, _target(advice.target, page), name=name, on=on, notes=advice.notes, caution=page.caution,
        )
    response = HttpResponse(content, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{page.key}-plan-{on.isoformat()}.pdf"'
    return response


@login_required
@require_POST
def generate_view(request, page):
    """Suggest a week. With the heavy model this takes a minute or more; if the person leaves in
    the meantime, the week is still there when they come back."""
    page = PAGES[page]
    outcome = services.generate(request.user, page.part)
    if outcome.trouble == services.BUSY:
        flash.info(request, 'Your week is already being put together. It will be here in a minute or two.')
    elif outcome.kept:
        flash.warning(request, f'{_TROUBLE[outcome.trouble]}, so your week is as it was. Please try again later.')
    elif outcome.trouble and outcome.suggested:
        flash.warning(
            request, f'{_TROUBLE[outcome.trouble]}, so this is a simpler one from our built-in planner. '
                     'Generate again later for a more personal one.')
    if outcome.suggested:
        count = outcome.suggested
        flash.success(request, f'Your week is ready: we suggested {count} {page.unit[count != 1]}.')
    elif outcome.full:
        flash.info(request, 'What you added already fills your week, so there was nothing to suggest.')
    elif not outcome.stops and not outcome.trouble:
        flash.warning(request, "Nothing in our list fits everything you've told us. You can still add your own.")
    if outcome.suggested and outcome.gaps:
        names = ', '.join(MealEntry.Slot(slot).label.lower() for slot in outcome.gaps)
        flash.warning(request, f"We had nothing that fits for: {names}. You can add your own.")
    # When something stops it, the page itself explains what and where to go.
    return redirect(page.key)


@login_required
@require_POST
def clear_view(request, page):
    page = PAGES[page]
    if services.clear_suggestions(request.user, page.part):
        flash.success(request, 'Suggestions removed. What you added is still here.')
    return redirect(page.key)


@login_required
@require_http_methods(['GET', 'POST'])
def entry_view(request, page, pk):
    """Edit or remove one entry of the person's own week."""
    page = PAGES[page]
    entry = get_object_or_404(page.part.model, pk=pk, user=request.user)
    if request.method == 'POST' and request.POST.get('action') == 'remove':
        entry.delete()
        flash.success(request, 'Removed.')
        return redirect(page.key)
    if request.method == 'POST' and request.POST.get('action') != 'save':
        return HttpResponseBadRequest('Unknown action.')
    form = page.edit_form(
        request.POST if request.method == 'POST' else None,
        initial={name: getattr(entry, name) for name in page.edit_form.base_fields},
    )
    if request.method == 'POST' and form.is_valid():
        services.change(entry, {'day': form.cleaned_data['day'], **form.values()})
        flash.success(request, 'Saved.')
        return redirect(page.key)
    return render(request, 'wellness/entry.html', {
        'page': page, 'form': form, 'entry': entry, 'back': reverse(page.key),
    })


def _day_list(days) -> str:
    names = [Day(day).label for day in sorted(days)]
    return ', '.join(names[:-1]) + ' and ' + names[-1] if len(names) > 1 else names[0]
