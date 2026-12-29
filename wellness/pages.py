"""The Wellness pages: an overview, and a week each for Nutrition and Activity.

The two weeks work the same way, so they share their views and templates; ``Page`` holds what
differs. Everything is a plain form that redirects when it is done, so it works without
JavaScript and reloading never repeats anything.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import forms, services
from .models import ActivityEntry, Day, MealEntry, WellnessRecord
from .suggest.facts import Facts
from .suggest.rules import FINISH_ONBOARDING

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


def _row(entry, page: Page, advice: services.Advice) -> dict:
    if isinstance(entry, MealEntry):
        badge, facts = entry.get_slot_display(), [f'{_minutes(entry.minutes)} to make' if entry.minutes else '']
    else:
        badge = entry.get_activity_display()
        facts = [
            _minutes(entry.minutes), entry.get_effort_display() if entry.effort else '',
            entry.get_time_of_day_display() if entry.time_of_day else '',
        ]
    return {
        'id': entry.pk, 'badge': badge, 'title': entry.title, 'facts': ' \u00b7 '.join(f for f in facts if f),
        'details': entry.details, 'suggested': entry.is_suggested,
        'fits': services.still_fits(entry, page.part, advice),
        'url': reverse(f'{page.key}_entry', args=[entry.pk]),
        'day': entry.get_day_display(),
    }


def _entries(user, page: Page) -> list:
    return sorted(page.part.model.objects.filter(user=user), key=_order)


def _summary(page: Page, entries) -> list[dict]:
    days = len({entry.day for entry in entries})
    if page.key == 'activity':
        return [
            {'label': 'Active days', 'value': days}, {'label': 'Sessions', 'value': len(entries)},
            {'label': 'Time in the week', 'value': _minutes(sum(e.minutes for e in entries))},
        ]
    return [
        {'label': 'Days with meals', 'value': days}, {'label': 'Meals and snacks', 'value': len(entries)},
        {'label': 'Suggested', 'value': sum(e.is_suggested for e in entries)},
    ]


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
            'title': page.title, 'url': reverse(key), 'count': count,
            'unit': page.unit[count != 1],
            'today': [_row(entry, page, advice) for entry in entries if entry.day == today],
        })
    return render(request, 'wellness/overview.html', {
        'halves': halves,
        'today': Day(today).label,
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
    entries = _entries(request.user, page)
    today = advice.facts.today()
    rows = [(entry.day, _row(entry, page, advice)) for entry in entries]
    return render(request, 'wellness/week.html', {
        'page': page, 'form': form,
        'generate_url': reverse(f'{page.key}_generate'), 'clear_url': reverse(f'{page.key}_clear'),
        'summary': _summary(page, entries),
        'days': [
            {'name': day.label, 'today': day == today, 'rows': [row for on, row in rows if on == day]}
            for day in Day
        ],
        'has_entries': bool(entries),
        'has_suggestions': any(entry.is_suggested for entry in entries),
        'outdated': sum(not row['fits'] for _, row in rows),
        'stops': [_stop(stop, page) for stop in advice.stops],
        'notes': advice.notes,
        'unknown': [{'label': u.label, 'url': _answer_url(u.field_id, page)} for u in advice.limits.unknown],
        'based_on': [
            {'label': label, 'value': advice.facts.shown(field_id)}
            for field_id, label in page.based_on if advice.facts.value(field_id)
        ],
    })


@login_required
@require_POST
def generate_view(request, page):
    page = PAGES[page]
    outcome = services.generate(request.user, page.part)
    if outcome.suggested:
        count = outcome.suggested
        flash.success(request, f'Your week is ready: we suggested {count} {page.unit[count != 1]}.')
    elif outcome.full:
        flash.info(request, 'What you added already fills your week, so there was nothing to suggest.')
    elif not outcome.stops:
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
