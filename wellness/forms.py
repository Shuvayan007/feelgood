"""The forms for adding to a week and for editing one entry."""
from __future__ import annotations

from django import forms

from .models import ActivityEntry, Day, MealEntry, WeekEntry

_DAYS = [(day.value, day.label) for day in Day]


def _choices(choices, blank):
    return [('', blank), *choices]


class _EntryForm(forms.Form):
    """What the forms share. ``values`` is what an entry stores, without the day."""

    details = forms.CharField(
        label='Details', required=False, max_length=WeekEntry.MAX_DETAILS,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxSelectMultiple):
                field.widget.attrs.setdefault('class', 'form-control')

    def add_error(self, field, error):
        super().add_error(field, error)
        if field in self.fields:
            # The id templates/wellness/_fields.html gives the message, so it is read with the field.
            self.fields[field].widget.attrs['aria-describedby'] = f'{self[field].auto_id}_error'

    def clean_title(self):
        return ' '.join(self.cleaned_data['title'].split())

    def clean_details(self):
        # Browsers send line breaks as \r\n; stored as they were written, so an untouched
        # text still compares equal to the one it came from.
        return self.cleaned_data['details'].replace('\r\n', '\n')

    def values(self) -> dict:
        return {name: value for name, value in self.cleaned_data.items() if name not in ('day', 'days')}


class ActivityForm(_EntryForm):
    activity = forms.ChoiceField(
        label='Activity', choices=_choices(ActivityEntry.Activity.choices, 'Choose one'),
        error_messages={'required': 'Choose an activity.'},
    )
    title = forms.CharField(
        label='Name', required=False, max_length=WeekEntry.MAX_TITLE,
        widget=forms.TextInput(attrs={'placeholder': 'Optional, for example Leg day or Park loop'}),
    )
    minutes = forms.IntegerField(
        label='Minutes', min_value=1, max_value=WeekEntry.MAX_MINUTES,
        error_messages={'required': 'Enter how many minutes.'},
    )
    effort = forms.TypedChoiceField(
        label='Effort', required=False, coerce=int, empty_value=None,
        choices=_choices(ActivityEntry.Effort.choices, 'Not sure'),
    )
    time_of_day = forms.ChoiceField(
        label='Time of day', required=False, choices=_choices(ActivityEntry.Time.choices, 'Any time'),
    )
    field_order = ['days', 'day', 'activity', 'minutes', 'title', 'effort', 'time_of_day', 'details']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['details'].widget.attrs['placeholder'] = 'Optional: exercises, sets, distance, route'

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('title') and cleaned.get('activity'):
            cleaned['title'] = ActivityEntry.Activity(cleaned['activity']).label
        return cleaned


class MealForm(_EntryForm):
    slot = forms.ChoiceField(
        label='Meal', choices=_choices(MealEntry.Slot.choices, 'Choose one'),
        error_messages={'required': 'Choose a meal.'},
    )
    title = forms.CharField(
        label='What you eat', max_length=WeekEntry.MAX_TITLE,
        widget=forms.TextInput(attrs={'placeholder': 'For example dal, rice and salad'}),
        error_messages={'required': 'Enter what you eat.'},
    )
    minutes = forms.IntegerField(
        label='Minutes to prepare', required=False, min_value=1, max_value=WeekEntry.MAX_MINUTES,
    )
    field_order = ['days', 'day', 'slot', 'title', 'minutes', 'details']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['details'].widget.attrs['placeholder'] = 'Optional: ingredients, a recipe, where you get it'


class _OnDays(forms.Form):
    days = forms.TypedMultipleChoiceField(
        label='Days', coerce=int, choices=_DAYS, widget=forms.CheckboxSelectMultiple,
        error_messages={'required': 'Choose at least one day.'},
    )


class _OnOneDay(forms.Form):
    day = forms.TypedChoiceField(label='Day', coerce=int, choices=_DAYS)


class AddActivityForm(ActivityForm, _OnDays):
    pass


class EditActivityForm(ActivityForm, _OnOneDay):
    pass


class AddMealForm(MealForm, _OnDays):
    pass


class EditMealForm(MealForm, _OnOneDay):
    pass
