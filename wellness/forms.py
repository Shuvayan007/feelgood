"""The forms for a week (adding to it, editing one entry) and for the two logs."""
from __future__ import annotations

from django import forms

from .exercises import as_text, key_of, parse
from .models import ActivityEntry, BodyMeasurement, Day, LiftEntry, MealEntry, WeekEntry
from .units import CM_PER_INCH, KG_PER_LB

_DAYS = [(day.value, day.label) for day in Day]


def _choices(choices, blank):
    return [('', blank), *choices]


class _Form(forms.Form):
    """Styled inputs, each tied to what is wrong with it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxSelectMultiple):
                field.widget.attrs.setdefault('class', 'form-control')

    def add_error(self, field, error):
        super().add_error(field, error)
        if field in self.fields:
            # The id the templates give the message, so that it is read out with the field.
            self.fields[field].widget.attrs['aria-describedby'] = f'{self[field].auto_id}_error'


class _EntryForm(_Form):
    """What the forms of a week share. ``values`` is what an entry stores, without the day."""

    details = forms.CharField(
        label='Details', required=False, max_length=WeekEntry.MAX_DETAILS,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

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
    exercises = forms.CharField(
        label='Exercises', required=False, max_length=3000,
        widget=forms.Textarea(attrs={'rows': 6, 'placeholder': 'Barbell bench press 3×5-8\nLat pulldown 3×8-12'}),
        help_text='For strength sessions: one per line, with sets × reps.',
    )
    field_order = ['days', 'day', 'activity', 'minutes', 'title', 'exercises', 'effort', 'time_of_day', 'details']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if isinstance(self.initial.get('exercises'), list):
            self.initial['exercises'] = as_text(self.initial['exercises'])
        self.fields['details'].widget.attrs['placeholder'] = 'Optional: distance, route, anything to remember'

    def clean_exercises(self):
        try:
            return parse(self.cleaned_data['exercises'])
        except ValueError as error:
            raise forms.ValidationError(str(error)) from None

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
    calories = forms.IntegerField(label='Calories (kcal)', required=False, min_value=0, max_value=5000)
    protein_g = forms.IntegerField(label='Protein (g)', required=False, min_value=0, max_value=500)
    carbs_g = forms.IntegerField(label='Carbs (g)', required=False, min_value=0, max_value=800)
    fat_g = forms.IntegerField(label='Fat (g)', required=False, min_value=0, max_value=500)
    field_order = ['days', 'day', 'slot', 'title', 'minutes', 'calories', 'protein_g', 'carbs_g', 'fat_g', 'details']
    # Shown together, under one heading.
    grouped_names = ('calories', 'protein_g', 'carbs_g', 'fat_g')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['details'].widget.attrs['placeholder'] = 'Optional: ingredients, a recipe, where you get it'

    @property
    def grouped(self):
        return [self[name] for name in self.grouped_names]

    def clean(self):
        cleaned = super().clean()
        parts = [cleaned.get(name) for name in ('protein_g', 'carbs_g', 'fat_g')]
        if cleaned.get('calories') is None and None not in parts:
            cleaned['calories'] = 4 * parts[0] + 4 * parts[1] + 9 * parts[2]
        return cleaned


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


class _LogForm(_Form):
    """Something logged for a day that has already come."""

    date = forms.DateField(label='Date', widget=forms.DateInput(attrs={'type': 'date'}))

    def __init__(self, *args, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today
        self.fields['date'].widget.attrs['max'] = today.isoformat()

    def clean_date(self):
        on = self.cleaned_data['date']
        if on > self.today:
            raise forms.ValidationError("That day hasn't happened yet.")
        if on.year < 2000:
            raise forms.ValidationError('Enter a date from 2000 onwards.')
        return on


def _decimal(step):
    return forms.NumberInput(attrs={'step': step, 'inputmode': 'decimal'})


class BodyForm(_LogForm):
    """Body weight, waist or both. ``weight_kg`` and ``waist_cm`` in ``cleaned_data`` are what
    gets stored, ``None`` for what was left out."""

    weight = forms.FloatField(label='Body weight', required=False, min_value=1, max_value=1000, widget=_decimal('0.1'))
    waist = forms.FloatField(label='Waist', required=False, min_value=1, max_value=1000, widget=_decimal('0.1'))
    units = forms.ChoiceField(label='Units', choices=[('metric', 'kg and cm'), ('imperial', 'lb and inches')])
    note = forms.CharField(
        label='Note', required=False, max_length=BodyMeasurement.MAX_NOTE,
        widget=forms.TextInput(attrs={'placeholder': 'Optional, for example after a holiday'}),
    )

    def clean(self):
        cleaned = super().clean()
        imperial = cleaned.get('units') == 'imperial'
        for name, stored, factor, low, high, unit in (
            ('weight', 'weight_kg', KG_PER_LB, BodyMeasurement.MIN_KG, BodyMeasurement.MAX_KG, 'lb' if imperial else 'kg'),
            ('waist', 'waist_cm', CM_PER_INCH, BodyMeasurement.MIN_CM, BodyMeasurement.MAX_CM, 'inches' if imperial else 'cm'),
        ):
            value, factor = cleaned.get(name), factor if imperial else 1
            cleaned[stored] = None if value is None else round(value * factor, 1)
            if value is not None and not low <= cleaned[stored] <= high:
                self.add_error(name, f'Enter a value between {low / factor:.0f} and {high / factor:.0f} {unit}.')
        if not self.errors and cleaned['weight_kg'] is None and cleaned['waist_cm'] is None:
            self.add_error('weight', 'Enter your body weight, your waist or both.')
        return cleaned


class LiftDayForm(_LogForm):
    """The day a set of weights was lifted on, and the unit they are in."""

    unit = forms.ChoiceField(label='Weights in', choices=[('kg', 'kg'), ('lb', 'lb')])


class LiftForm(_Form):
    """The heaviest set of one exercise. All blank means it was not done."""

    exercise = forms.CharField(
        label='Exercise', required=False, max_length=LiftEntry.MAX_NAME,
        widget=forms.TextInput(attrs={'placeholder': 'For example Hip thrust'}),
    )
    weight = forms.FloatField(label='Weight', required=False, min_value=0, widget=_decimal('any'))
    reps = forms.IntegerField(
        label='Reps', required=False, min_value=1, max_value=LiftEntry.MAX_REPS,
        widget=forms.NumberInput(attrs={'inputmode': 'numeric'}),
    )
    load = forms.ChoiceField(label='Weight counted as', choices=LiftEntry.Load.choices, initial=LiftEntry.Load.EACH)

    def clean_exercise(self):
        return ' '.join(self.cleaned_data['exercise'].split())

    @property
    def is_filled(self) -> bool:
        return self.cleaned_data.get('weight') is not None or self.cleaned_data.get('reps') is not None

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        if self.is_filled and not cleaned['exercise']:
            self.add_error('exercise', 'Enter the name of the exercise.')
        elif cleaned['exercise'] and not self.is_filled and self.empty_permitted:
            # The free row. In the rows of a session, blank simply means it was not done.
            self.add_error('weight', 'Enter the weight, the reps or both.')
        return cleaned


class _LiftRows(forms.BaseFormSet):
    """One row for each exercise of a session, and a free one. ``in_pounds`` comes from the
    day's form, which is why the limit is checked here."""

    in_pounds = False

    def clean(self):
        filled = set()
        for form in self.forms:
            weight = form.cleaned_data.get('weight')
            form.weight_kg = None if weight is None else round(weight * (KG_PER_LB if self.in_pounds else 1), 2)
            if form.weight_kg is not None and form.weight_kg > LiftEntry.MAX_KG:
                most = LiftEntry.MAX_KG / (KG_PER_LB if self.in_pounds else 1)
                form.add_error('weight', f'Enter at most {most:.0f} {"lb" if self.in_pounds else "kg"}.')
            key = form.is_filled and key_of(form.cleaned_data.get('exercise', ''))
            if key in filled:  # only one of them would be kept
                form.add_error('exercise', 'This exercise is already filled in above. Enter its heaviest set only.')
            if key:
                filled.add(key)

    def sets(self) -> list[dict]:
        """What to store, for the rows that were filled in."""
        return [
            {
                'exercise': form.cleaned_data['exercise'], 'weight_kg': form.weight_kg,
                'load': form.cleaned_data['load'], 'reps': form.cleaned_data['reps'],
            }
            for form in self.forms if form.is_filled
        ]


LiftFormSet = forms.formset_factory(LiftForm, formset=_LiftRows, extra=1, max_num=100, absolute_max=100)
