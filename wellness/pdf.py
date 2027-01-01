"""The week as a PDF to print or keep, laid out like a training plan: the week at a glance,
then what is in each session or day. Built from the same data as the page (``pages._week``).

Every piece of text that came from a person is escaped: ``reportlab`` reads paragraphs as
markup. The standard fonts have Western European letters only; others print as black boxes.
"""
from __future__ import annotations

from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from django.utils.dateformat import format as show_date
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_HEAD, _LINE, _ALERT, _MUTED = (colors.HexColor(c) for c in ('#ECECEC', '#CCCCCC', '#B3261E', '#5F6368'))
_MARGIN = 15 * mm
# What a page has room for: a frame keeps 6 points free on every side.
_WIDTH, _HEIGHT = A4[0] - 2 * _MARGIN - 12, A4[1] - 2 * _MARGIN - 12

_BASE = getSampleStyleSheet()
_TITLE = ParagraphStyle('plan-title', parent=_BASE['Title'], alignment=0, fontSize=18, spaceAfter=2)
_HEADING = ParagraphStyle('plan-heading', parent=_BASE['Heading2'], fontSize=12, spaceBefore=10, spaceAfter=4)
_TEXT = ParagraphStyle('plan-text', parent=_BASE['BodyText'], fontSize=9.5, leading=13, spaceBefore=0)
_CELL = ParagraphStyle('plan-cell', parent=_TEXT, leading=12.5)
_SMALL = ParagraphStyle('plan-small', parent=_TEXT, fontSize=8, leading=10.5, textColor=_MUTED)
_NUMBER = ParagraphStyle('plan-number', parent=_CELL, alignment=2)
_WARNING = ParagraphStyle('plan-warning', parent=_CELL, textColor=_ALERT, fontName='Helvetica-Bold')
_STALE = 'No longer fits what you told us. Please do not use it.'


def _safe(text) -> str:
    return escape(str(text)).replace('\n', '<br/>')


def _p(markup: str, style=_CELL) -> Paragraph:
    return Paragraph(markup, style)


class _PlanTable(Table):
    """Rows move to the next page whole. Only one that is taller than a page, because of a very
    long note, is cut: otherwise there would be no page it fits on."""

    def split(self, width, height):
        self.splitInRow = height >= _HEIGHT - 1
        return super().split(width, height)


def _table(rows: list[list], widths: list[float], extra=()) -> Table:
    table = _PlanTable(rows, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), _HEAD),
        ('LINEBELOW', (0, 0), (-1, -1), 0.5, _LINE),
        ('LINEBEFORE', (0, 0), (-1, -1), 0.5, _LINE),
        ('LINEAFTER', (-1, 0), (-1, -1), 0.5, _LINE),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        *extra,
    ]))
    return table


def _bold(*words, style=_CELL) -> list[Paragraph]:
    return [_p(f'<b>{_safe(word)}</b>', style) for word in words]


def _document(title: str, name: str, on: date, story: list) -> bytes:
    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(_MUTED)
        canvas.drawString(_MARGIN, 9 * mm, 'Feel Good')
        canvas.drawRightString(A4[0] - _MARGIN, 9 * mm, f'Page {document.page}')
        canvas.restoreState()

    who = f'Prepared for {_safe(name)} on ' if name else 'Prepared on '
    buffer = BytesIO()
    SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=_MARGIN, rightMargin=_MARGIN, topMargin=_MARGIN, bottomMargin=_MARGIN,
        title=title, author='Feel Good',
    ).build(
        [_p(_safe(title), _TITLE), _p(f'{who}{show_date(on, "j F Y")}', _SMALL), Spacer(1, 4 * mm), *story],
        onFirstPage=footer, onLaterPages=footer,
    )
    return buffer.getvalue()


def _points(heading: str, lines) -> list:
    """A heading with bullet points, never a heading alone at the foot of a page."""
    return [CondPageBreak(25 * mm), _p(heading, _HEADING), *(_p(f'\u2022 {_safe(line)}', _TEXT) for line in lines)]


def _closing(notes, caution: str) -> list:
    story = _points('What we keep to', notes) if notes else []
    story += [Spacer(1, 3 * mm), _p(_safe(caution), _SMALL)]
    return story


def _warning(week) -> list:
    if not week['outdated']:
        return []
    return [_p(f'{week["outdated"]} suggestion(s) below are marked: they no longer fit what you told us.', _WARNING),
            Spacer(1, 2 * mm)]


# ── activity ────────────────────────────────────────────────────

def activity_plan(week: dict, *, name: str, on: date, notes, caution: str) -> bytes:
    glance = [_bold('Day', 'Session')]
    for day in week['days']:
        session = _safe(day['session']) if day['session'] else 'Rest' + ('; ordinary walking is fine' if day['rest'] else '')
        glance.append([_p(f'<b>{day["name"]}</b>'), _p(session)])
    story = [*_warning(week), _table(glance, [45 * mm, _WIDTH - 45 * mm])]

    how_to, sessions = [], [_bold('Session', 'Exercises')]
    for day in week['days']:
        for row in day['rows']:
            heading = [_p(f'<b>{day["name"]} \u2014 {_safe(row["title"])}</b>'), _p(_safe(row['facts']), _SMALL)]
            body = [] if row['fits'] else [_p(_STALE, _WARNING)]
            for e in row['exercises']:
                planned = f' <b>{_safe(e["dose"])}</b>' if e['dose'] else ''
                last = f' <font size="8" color="#5F6368">last {_safe(e["last"]["text"])}</font>' if e['last'] else ''
                body.append(_p(_safe(e['name']) + planned + last))
            if row['details']:
                if row['exercises'] and row['suggested']:
                    how_to += [line for line in row['details'].split('\n') if line not in how_to]
                else:
                    body.append(_p(_safe(row['details']), _SMALL if row['exercises'] else _CELL))
            sessions.append([heading, body or [_p(_safe(row['badge']))]])
    if len(sessions) > 1:
        story += [CondPageBreak(40 * mm), _p('Sessions', _HEADING), _table(sessions, [55 * mm, _WIDTH - 55 * mm])]
    if how_to:
        story += _points('Strength sessions', how_to)
    return _document('Activity plan', name, on, [*story, *_closing(notes, caution)])


# ── nutrition ───────────────────────────────────────────────────

def _macro_line(amounts: dict, shares: dict) -> str:
    return (
        f'Protein {amounts["protein"]} g ({shares["protein"]}%) \u00b7 Carbs {amounts["carbs"]} g '
        f'({shares["carbs"]}%) \u00b7 Fat {amounts["fat"]} g ({shares["fat"]}%)'
    )


def nutrition_plan(week: dict, target: dict | None, *, name: str, on: date, notes, caution: str) -> bytes:
    story = [*_warning(week)]
    if target and 'target' in target:
        goal = target['target']
        story += [
            _p(f'<b>Daily target: {goal.kcal:,} kcal</b>', _TEXT),
            _p(_macro_line(vars(goal), target['shares']), _TEXT),
            _p(_safe(goal.basis), _SMALL),
        ]
    elif target:
        story.append(_p(f'<b>Daily target:</b> {_safe(target["reason"])}', _TEXT))
    average = week['average']
    if average:
        story += [
            Spacer(1, 2 * mm),
            _p(f'<b>This week averages {average["kcal"]:,} kcal a day</b>', _TEXT),
            _p(_macro_line(average, average['shares']), _TEXT),
        ]
    story.append(_p('Estimates from typical food values for the listed amounts. Grains and dals are weighed dry, '
                    'beans and chickpeas cooked.', _SMALL))

    widths = [24 * mm, _WIDTH - 24 * mm - 4 * 16 * mm, 16 * mm, 16 * mm, 16 * mm, 16 * mm]
    for day in week['days']:
        rows = [_bold('Meal', 'What') + _bold('kcal', 'Protein', 'Carbs', 'Fat', style=_NUMBER)]
        for row in day['rows']:
            what = [_p(f'<b>{_safe(row["title"])}</b>')]
            if not row['fits']:
                what.append(_p(_STALE, _WARNING))
            if row['details']:
                what.append(_p(_safe(row['details']), _SMALL))
            kcal, protein, carbs, fat = row['amounts']
            numbers = [f'{kcal:,}' if kcal is not None else '\u2013']
            numbers += [f'{grams} g' if grams is not None else '\u2013' for grams in (protein, carbs, fat)]
            rows.append([_p(_safe(row['badge']), _SMALL), what, *(_p(n, _NUMBER) for n in numbers)])
        extra = []
        totals = day['totals']
        if totals:
            shares = totals['shares']
            left_out = f' ({totals["uncounted"]} without numbers)' if totals['uncounted'] else ''
            rows.append([
                _p('<b>Total</b>'),
                _p(f'Energy from protein {shares["protein"]}%, carbs {shares["carbs"]}%, fat {shares["fat"]}%{left_out}', _SMALL),
                _p(f'<b>{totals["kcal"]:,}</b>', _NUMBER),
                *(_p(f'<b>{totals[name_]} g</b>', _NUMBER) for name_ in ('protein', 'carbs', 'fat')),
            ])
            extra += [('BACKGROUND', (0, -1), (-1, -1), _HEAD), ('NOSPLIT', (0, -2), (-1, -1))]
        story += [CondPageBreak(45 * mm), _p(day['name'], _HEADING)]
        story.append(_table(rows, widths, extra) if day['rows'] else _p('Nothing planned', _SMALL))
    return _document('Nutrition plan', name, on, [*story, *_closing(notes, caution)])
