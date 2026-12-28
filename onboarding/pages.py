"""The onboarding pages: introduction, conversation, review, completion and per-answer editing.

Thin views over ``ProfileService``, ``Planner`` and ``OnboardingChat``. Nothing here decides
whether someone is onboarded or what to ask next; it renders that decision and relays the
user's explicit actions. Loading a page never creates anything: the conversation is created
by the explicit ``POST /onboarding/start/``.
"""
from __future__ import annotations

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import access, forms
from .catalog.schema import ELIGIBILITY_FIELD, Requirement
from .chat import OnboardingChat
from .contract import build_profile_contract
from .conversation import active_conversation
from .display import SOURCE_LABELS, STATUS_LABELS, UNIT_LABELS, format_value, safety_topic_label
from .errors import (
    CompletionBlocked, EligibilityRequired, Ineligible, OnboardingError, ReviewMismatch,
    ReviewRequired, StateConflict,
)
from .messages import ELIGIBILITY_MESSAGES
from .planner import Planner
from .services import ADULT, UNDERAGE, ProfileService, Source, snapshot_status


def _summary_counts(items):
    counts = {'confirmed': 0, 'suggested': 0, 'skipped': 0, 'declined': 0, 'open': 0}
    for item in items:
        if item['draft']:
            counts['suggested'] += 1
        elif item['status'] == 'confirmed':
            counts['confirmed'] += 1
        elif item['status'] in ('skipped', 'declined'):
            counts[item['status']] += 1
        elif item['blocking']:
            counts['open'] += 1
    return counts


# ── introduction ────────────────────────────────────────────────

@login_required
@require_GET
@never_cache
def intro_view(request):
    service = ProfileService(request.user)
    planner = Planner(service)
    snap = planner.snap
    if snap.onboarded:
        return redirect('onboarding_done')
    overall, _ = planner.progress()
    return render(request, 'onboarding/intro.html', {
        'sections': [
            {
                'title': s.title, 'summary': s.summary,
                'sensitive': planner.section_has_sensitive(s.id),
            }
            for s in planner.catalog.sections
        ],
        'status': snapshot_status(snap),
        'progress': overall,
        'ineligible': snap.eligibility == UNDERAGE,
        'underage_message': ELIGIBILITY_MESSAGES['underage'],
        'has_conversation': active_conversation(request.user) is not None,
    })


@login_required
@require_POST
def start_view(request):
    """Start the onboarding conversation, or pick up the one that exists. Idempotent."""
    try:
        OnboardingChat.start(request.user)
    except Ineligible:
        return redirect('onboarding')
    except StateConflict:
        return redirect('onboarding_done')
    return redirect('onboarding_chat')


@login_required
@require_POST
def eligibility_view(request):
    """Answer the adult question without the chat's buttons.

    Two places use it: the introduction, where someone who picked "under 18" by mistake
    corrects it, and the chat page, where it is the way to confirm without JavaScript. It is
    a plain, explicit form post; nothing but the person's own choice sets it.
    """
    adult = request.POST.get('adult')
    if adult not in ('yes', 'no'):
        return HttpResponseBadRequest('Choose yes or no.')
    service = ProfileService(request.user)
    if service.is_onboarded():
        return redirect('onboarding_done')
    service.answer(ELIGIBILITY_FIELD, adult == 'yes', source=Source.FORM)
    access.forget_status(request)
    if adult == 'no':
        return redirect('onboarding')  # the introduction explains, whatever page they came from
    return redirect(_next_target(request, 'onboarding'))


# ── the conversation ────────────────────────────────────────────

@login_required
@require_GET
@never_cache
@ensure_csrf_cookie
def chat_view(request):
    conversation = active_conversation(request.user)
    planner = Planner(ProfileService(request.user))
    step = planner.step()
    if step.kind == 'complete':
        return redirect('onboarding_done')
    if conversation is None or step.kind == 'ineligible':
        return redirect('onboarding')
    state = OnboardingChat(request.user, conversation).state()
    return render(request, 'onboarding/chat.html', {
        'chat_messages': state['messages'],
        'ui': state['ui'],
        'progress': state['ui']['progress'],
    })


# ── review and completion ───────────────────────────────────────

def _review_rows(planner, review):
    """The review as a list of sections with readable rows (eligibility is shown separately)."""
    catalog = planner.catalog
    titles = planner.goal_titles()
    needing = {fid for blocker in review['blockers'] for fid in blocker['field_ids']}
    by_section = {s.id: [] for s in catalog.sections}
    for item in review['items']:
        field = catalog.field(item['field_id'])
        if field.id == ELIGIBILITY_FIELD:
            continue
        status, draft = item['status'], item['draft']
        # Volunteered topics that were never raised are not listed as "missing".
        if field.requirement is Requirement.VOLUNTEERED and status == 'unknown' and not draft:
            continue
        row = {
            'field_id': field.id,
            'question': field.question,
            'sensitive': field.is_sensitive,
            'status': 'draft' if draft else status,
            'status_label': STATUS_LABELS['draft' if draft else status],
            'value_text': (
                format_value(field, item['value'], goal_titles=titles)
                if status == 'confirmed' and item['value'] is not None else ''
            ),
            'draft_text': format_value(field, draft['value'], goal_titles=titles) if draft else '',
            'draft_source': SOURCE_LABELS.get(draft['source'], '') if draft else '',
            'previous_text': (
                format_value(field, item['previous_value'], goal_titles=titles)
                if item['previous_value'] is not None else ''
            ),
            'needs_attention': field.id in needing,
            'blocking': field.blocks_completion,
        }
        by_section[field.section].append(row)
    return [
        {'id': s.id, 'title': s.title, 'rows': by_section[s.id]}
        for s in catalog.sections if by_section[s.id]
    ]


@login_required
@require_GET
@never_cache
def review_view(request):
    service = ProfileService(request.user)
    try:
        review = service.review()
    except OnboardingError:
        return redirect('onboarding')
    planner = Planner(service)
    sections = _review_rows(planner, review)
    return render(request, 'onboarding/review.html', {
        'sections': sections,
        'counts': _summary_counts([
            {**row, 'draft': row['draft_text']} for s in sections for row in s['rows']
        ]),
        'blockers': review['blockers'],
        'ready': review['ready_to_confirm'],
        'digest': review['review_digest'],
        'onboarded': planner.snap.onboarded,
        'has_conversation': active_conversation(request.user) is not None,
    })


@login_required
@require_POST
def confirm_view(request):
    """Confirm the reviewed answers. Completion is decided by the service, not by this view."""
    service = ProfileService(request.user)
    try:
        service.complete(request.POST.get('review_digest'))
    except (ReviewMismatch, ReviewRequired, CompletionBlocked) as error:
        flash.error(request, error.message)
        return redirect('onboarding_review')
    except (Ineligible, EligibilityRequired):
        return redirect('onboarding')
    access.forget_status(request)
    return redirect('onboarding_done')


@login_required
@require_GET
@never_cache
def done_view(request):
    """The completion screen. Only reachable once the server has validated completion."""
    service = ProfileService(request.user)
    if not service.is_onboarded():
        return redirect(access.entry_url(request.user))
    contract = build_profile_contract(request.user)
    missing = [
        {'topic': topic, 'label': safety_topic_label(topic)}
        for topic in contract['safety']['unresolved_topics']
    ]
    remembered = request.session.get(access.SESSION_NEXT_KEY)
    destination = (
        remembered
        if remembered and access.safe_local_url(request, remembered)
        and access.classify_path(remembered) is access.Route.PROTECTED
        else None
    )
    return render(request, 'onboarding/done.html', {
        'missing_safety': missing,
        'destination': destination or reverse('dashboard'),
        'completeness': contract['completeness'],
    })


# ── editing one answer ──────────────────────────────────────────

def _next_target(request, default: str) -> str:
    wanted = request.POST.get('next') or request.GET.get('next') or ''
    return wanted if access.safe_local_url(request, wanted) else reverse(default)


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
def answer_view(request, field_id):
    """Answer, skip, decline, clear or confirm a suggestion for one question. Server-rendered,
    so every question can be answered without JavaScript or the language model."""
    service = ProfileService(request.user)
    field = service.catalog.get(field_id)
    if field is None or field.id == ELIGIBILITY_FIELD:
        raise Http404
    planner = Planner(service)
    if planner.snap.eligibility != ADULT:
        return redirect('onboarding')
    onboarded = planner.snap.onboarded
    done_url = _next_target(request, 'profile' if onboarded else 'onboarding_review')
    error = None

    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        source = service.default_source()
        try:
            if action == 'save':
                value, unit = forms.parse(field, request.POST)
                service.answer(field.id, value, unit=unit, source=source)
                flash.success(request, 'Saved.')
            elif action == 'skip':
                service.skip(field.id, source=source)
                flash.success(request, 'Skipped. You can come back to it any time.')
            elif action == 'decline':
                service.decline(field.id, source=source)
                flash.success(request, "Noted. We won't ask again unless you change your mind.")
            elif action == 'clear':
                service.clear(field.id, source=source)
                flash.success(request, 'Removed.')
            elif action == 'accept':
                service.confirm_draft(field.id)
                flash.success(request, 'Saved.')
            elif action == 'discard':
                service.discard_draft(field.id)
                flash.success(request, 'Suggestion discarded.')
            else:
                return HttpResponseBadRequest('Unknown action.')
        except forms.FormError as problem:
            error = str(problem)
        except OnboardingError as problem:
            error = problem.message
        else:
            access.forget_status(request)
            return redirect(done_url)
        planner = Planner(service)

    status = planner.status(field)
    current = planner.current_value(field)
    answer = planner.snap.answers.get(field.id)
    draft = planner.snap.drafts.get(field.id)
    return render(request, 'onboarding/answer.html', {
        'field': field,
        'section': planner.catalog.section(field.section),
        'widget': forms.widget(field, current, planner.goal_candidates()),
        'status': status,
        'status_label': STATUS_LABELS.get(status, status),
        'current_text': planner.current_display(field) or '',
        'source_label': SOURCE_LABELS.get(draft.source if draft else getattr(answer, 'source', ''), ''),
        'error': error,
        'next': done_url,
        'can_skip': field.can_skip,
        'has_draft': draft is not None,
        'has_value': status in ('confirmed', 'draft'),
        'unit_label': UNIT_LABELS.get(field.unit or '', field.unit or ''),
        'onboarded': onboarded,
    })
