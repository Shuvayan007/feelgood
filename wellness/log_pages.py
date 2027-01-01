"""The two logs under Wellness: body measurements, and the weights lifted for each exercise.

Like the weeks (``pages``), everything is a plain form that redirects when it is done. What the
entries add up to is worked out in ``progress``; this only shows it.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as show_date
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import forms, progress, units
from .exercises import alternatives, dose, key_of, usual_load
from .models import ActivityEntry, BodyMeasurement, Day, LiftEntry
from .suggest.facts import Facts

RECENT = 200  # entries listed on a page; older ones still count in the chart and the totals
_LONG_DATE = 'l j F Y'


def _today(facts: Facts) -> date:
    return timezone.localdate(timezone=facts.zone())


def _chart(points, show: Callable[[object], str], what: str) -> dict | None:
    """A line in an SVG 600 wide and 200 high. ``points`` are (date, value), newest first."""
    if len(points) < 2:
        return None
    dates, values = zip(*points[::-1])
    values = [float(value) for value in values]
    span = max((dates[-1] - dates[0]).days, 1)
    low, high = min(values), max(values)
    pad = max((high - low) * 0.15, 0.5)
    spots = [
        (round(10 + 580 * (on - dates[0]).days / span, 1),
         round(10 + 180 * (high + pad - value) / (high - low + 2 * pad), 1))
        for on, value in zip(dates, values)
    ]
    return {
        'line': ' '.join(f'{x},{y}' for x, y in spots), 'points': spots,
        'low': show(low), 'high': show(high), 'start': dates[0], 'end': dates[-1],
        'label': (
            f'{what} from {show(values[0])} on {show_date(dates[0], "j F Y")} to '
            f'{show(values[-1])} on {show_date(dates[-1], "j F Y")}.'
        ),
    }


# ── body measurements ───────────────────────────────────────────

_MEASURES = (('weight_kg', 'Body weight', units.body_weight), ('waist_cm', 'Waist', units.waist))


@login_required
@require_http_methods(['GET', 'POST'])
def body_view(request):
    """Log body weight and waist, for today or an earlier day, and see how they have moved."""
    facts = Facts.of(request.user)
    imperial, today = units.is_imperial(facts), _today(facts)
    form = forms.BodyForm(
        request.POST if request.method == 'POST' else None, today=today,
        initial={'date': today, 'units': 'imperial' if imperial else 'metric'},
    )
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        entry, created = progress.log_body(
            request.user, data['date'], weight_kg=data['weight_kg'], waist_cm=data['waist_cm'], note=data['note'],
        )
        logged = [
            f'{label.lower()} {show(data[name], data["units"] == "imperial")}'
            for name, label, show in _MEASURES if data[name] is not None
        ]
        flash.success(
            request,
            f'{"Logged" if created else "Updated"} {" and ".join(logged)} for {show_date(entry.date, _LONG_DATE)}.',
        )
        return redirect('body')

    history = progress.body_history(request.user)
    measures, changes = [], {}
    for name, label, show in _MEASURES:
        trend = progress.trend(history, name)
        if trend is None:
            continue
        month = trend.past_month
        figures = [
            {'label': 'Since you started', 'value': show(trend.since_first, imperial, change=True)},
            {'label': 'Past 4 weeks', 'value': '\u2014' if month is None else show(month, imperial, change=True)},
        ]
        if name == 'weight_kg':  # it moves from day to day, a waist does not
            figures.append({'label': '7-day average', 'value': show(trend.week_average, imperial)})
        measures.append({
            'label': label, 'latest': show(trend.latest, imperial), 'date': trend.points[0][0], 'figures': figures,
            'chart': _chart(trend.points, lambda value, show=show: show(value, imperial), label),
        })
        for (on, value), (_, before) in zip(trend.points, trend.points[1:]):
            changes[on, name] = show(value - before, imperial, change=True)
    rows = [{
        'entry': entry,
        'weight': entry.weight_kg is not None and units.body_weight(entry.weight_kg, imperial),
        'weight_change': changes.get((entry.date, 'weight_kg')),
        'waist': entry.waist_cm is not None and units.waist(entry.waist_cm, imperial),
        'waist_change': changes.get((entry.date, 'waist_cm')),
    } for entry in history[:RECENT]]
    in_profile = facts.value(progress.WEIGHT_FIELD)
    return render(request, 'wellness/body.html', {
        'form': form, 'measures': measures, 'rows': rows, 'more': len(history) > RECENT,
        'from_profile': in_profile and not history and units.body_weight(in_profile, imperial),
    })


@login_required
@require_POST
def body_remove_view(request, pk):
    progress.remove_body(get_object_or_404(BodyMeasurement, pk=pk, user=request.user))
    flash.success(request, 'Removed.')
    return redirect('body')


# ── weights for each exercise ───────────────────────────────────

def lift_url(exercise: str) -> str:
    """The page with everything logged for an exercise."""
    return f'{reverse("lift")}?{urlencode({"name": exercise})}'


def _planned(session: ActivityEntry | None) -> dict[str, tuple[str, str]]:
    """The exercises of a session by ``key_of``: their name, and the sets and reps planned.
    "Back squat or hack squat" gives both."""
    planned = {}
    for exercise in session.exercises if session else ():
        for name in alternatives(exercise['name']):
            planned.setdefault(key_of(name), (name, dose(exercise)))
    return planned


@login_required
@require_http_methods(['GET', 'POST'])
def lift_log_view(request, pk=None):
    """Log the weights used: a row for each exercise of a session of the week, and a free one.

    Each row carries the name of its exercise. So what someone typed in is saved under the right
    name even when their week was changed or generated again in the meantime.
    """
    session = ActivityEntry.objects.filter(pk=pk, user=request.user).first() if pk else None
    if pk and session is None and request.method == 'GET':
        raise Http404
    facts = Facts.of(request.user)
    imperial, today = units.is_imperial(facts), _today(facts)
    # The last time that day of the week came round, which is today on the day itself.
    usual = today - timedelta(days=(today.weekday() - session.day) % 7) if session else today
    planned = _planned(session)

    if request.method == 'POST':
        day = forms.LiftDayForm(request.POST, today=today)
        rows = forms.LiftFormSet(request.POST, prefix='lift')
        rows.in_pounds = request.POST.get('unit') == 'lb'
        if day.is_valid() and rows.is_valid():
            on, sets = day.cleaned_data['date'], rows.sets()
            if sets:
                progress.log_lifts(request.user, on, sets)
                count = f'{len(sets)} exercise{"s" if len(sets) > 1 else ""}'
                flash.success(request, f'Logged {count} for {show_date(on, _LONG_DATE)}.')
            else:
                flash.warning(request, 'Nothing was filled in, so nothing was saved.')
            if pk and session is None:
                return redirect('lifts')
            url = reverse('activity_log', args=[pk]) if pk else reverse('lift_log')
            # Stay on the day they chose: many people log one exercise at a time.
            return redirect(url if on == usual else f'{url}?{urlencode({"date": on.isoformat()})}')
    else:
        latest = progress.latest_lifts(request.user, [name for name, _ in planned.values()])
        day = forms.LiftDayForm(today=today, initial={
            'date': _asked_for(request.GET.get('date', ''), today) or usual, 'unit': 'lb' if imperial else 'kg',
        })
        rows = forms.LiftFormSet(prefix='lift', initial=[
            {'exercise': name, 'load': latest[key].load if key in latest else usual_load(name)}
            for key, (name, _) in planned.items()
        ])

    names = [form['exercise'].value() or '' for form in rows]
    latest = progress.latest_lifts(request.user, filter(None, names))
    return render(request, 'wellness/lift_log.html', {
        'session': session, 'day': day, 'formset': rows,
        'rows': [{
            'form': form,
            'name': name if i < rows.initial_form_count() else '',
            'dose': planned.get(key_of(name), ('', ''))[1],
            'last': _last_time(latest.get(key_of(name)), imperial),
        } for i, (form, name) in enumerate(zip(rows, names))],
    })


def _asked_for(text: str, today: date) -> date | None:
    try:
        on = parse_date(text)
    except ValueError:
        return None
    return on if on and on <= today else None


def _last_time(entry: LiftEntry | None, imperial: bool) -> dict | None:
    return entry and {'text': units.lift(entry, imperial), 'date': entry.date, 'url': lift_url(entry.exercise)}


@login_required
@require_GET
def lifts_view(request):
    """Every exercise with something logged, and how the weight has moved."""
    facts = Facts.of(request.user)
    imperial, today = units.is_imperial(facts), _today(facts).weekday()
    return render(request, 'wellness/lifts.html', {
        'lifts': [{
            'name': lift.latest.exercise, 'url': lift_url(lift.latest.exercise), 'date': lift.latest.date,
            'latest': units.lift(lift.latest, imperial), 'best': units.lift(lift.best, imperial),
            'since_last': units.lift_change(lift.latest, lift.previous, imperial),
            'since_first': units.lift_change(lift.latest, lift.first, imperial),
        } for lift in progress.lifts(request.user)],
        'sessions': [
            {'title': entry.title, 'day': Day(entry.day).label, 'today': entry.day == today,
             'url': reverse('activity_log', args=[entry.pk])}
            for entry in ActivityEntry.objects.filter(user=request.user) if entry.exercises
        ],
    })


@login_required
@require_GET
def lift_view(request):
    """Everything logged for the exercise in ``?name=``."""
    lift = progress.lift(request.user, request.GET.get('name', ''))
    if lift is None:
        raise Http404
    imperial = units.is_imperial(Facts.of(request.user))
    by_weight = lift.latest.weight_kg is not None
    return render(request, 'wellness/lift.html', {
        'name': lift.latest.exercise,
        'cards': [
            {'label': 'Latest', 'value': units.lift(lift.latest, imperial)},
            {'label': 'Since last time', 'value': units.lift_change(lift.latest, lift.previous, imperial) or '\u2014'},
            {'label': 'Since you started', 'value': units.lift_change(lift.latest, lift.first, imperial) or '\u2014'},
            {'label': 'Best', 'value': units.lift(lift.best, imperial)},
        ],
        'chart': _chart(
            [(e.date, e.weight_kg if by_weight else e.reps) for e in lift.comparable],
            (lambda value: units.gym_weight(value, imperial)) if by_weight else (lambda value: f'{value:.0f} reps'),
            lift.latest.exercise,
        ),
        'rows': [
            {'entry': entry, 'text': units.lift(entry, imperial),
             'change': units.lift_change(entry, lift.before(entry), imperial)}
            for entry in lift.entries[:RECENT]
        ],
        'more': len(lift.entries) > RECENT, 'mixed': len(lift.comparable) < len(lift.entries),
    })


@login_required
@require_POST
def lift_remove_view(request, pk):
    entry = get_object_or_404(LiftEntry, pk=pk, user=request.user)
    entry.delete()
    flash.success(request, 'Removed.')
    left = LiftEntry.objects.filter(user=request.user, key=entry.key).exists()
    return redirect(lift_url(entry.exercise) if left else 'lifts')
