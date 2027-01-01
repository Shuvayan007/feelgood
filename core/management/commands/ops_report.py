"""Operational metrics: counts only.

Nothing here reads, prints or returns an answer, a message, a memory, an e-mail address or
a user id. It answers the questions a rollout needs answered (are people completing
onboarding, are turns failing or getting stuck, is anything piling up) and nothing else.
"""
import json
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Count, Sum
from django.utils import timezone

from core.llm import has_heavy_model
from memory.models import ConversationSummary, MemoryEntry
from mentor.limits import limit, memory_enabled, summary_enabled
from mentor.models import ChatTurn
from onboarding.catalog import get_catalog
from onboarding.catalog.schema import ELIGIBILITY_FIELD
from onboarding.models import OnboardingSession, ProfileAnswer
from wellness.models import PlannerRun


def collect(hours: int = 24, now=None) -> dict:
    now = now or timezone.now()
    since = now - timedelta(hours=hours)
    version = get_catalog().version
    sessions = OnboardingSession.objects.filter(questionnaire_version=version)
    total = get_user_model().objects.count()
    completed = sessions.filter(status=OnboardingSession.Status.COMPLETED).count()
    in_progress = sessions.filter(status=OnboardingSession.Status.IN_PROGRESS).count()
    underage = (
        ProfileAnswer.objects.filter(field_id=ELIGIBILITY_FIELD, status='confirmed', value=False)
        .values('user').distinct().count()
    )

    turns = ChatTurn.objects.filter(created_at__gte=since)
    by_status = {row['status']: row['n'] for row in turns.values('status').annotate(n=Count('id'))}
    failed_by_code = {
        row['error_code'] or 'unknown': row['n']
        for row in turns.filter(status=ChatTurn.Status.FAILED).values('error_code').annotate(n=Count('id'))
    }
    stale_before = now - timedelta(seconds=limit('turn_stale_seconds'))
    stuck = ChatTurn.objects.filter(status=ChatTurn.Status.PENDING, updated_at__lt=stale_before).count()

    asked = PlannerRun.objects.filter(started_at__gte=since)
    unanswered = asked.filter(status=PlannerRun.Status.FAILED)

    return {
        'generated_at': now.isoformat(),
        'window_hours': hours,
        'questionnaire_version': version,
        'accounts': {
            'total': total,
            'onboarding_completed': completed,
            'onboarding_in_progress': in_progress,
            'onboarding_not_started': max(total - completed - in_progress, 0),
            'under_18': underage,
        },
        'onboarding': {
            'started_in_window': sessions.filter(started_at__gte=since).count(),
            'completed_in_window': sessions.filter(completed_at__gte=since).count(),
        },
        'chat_turns': {
            'in_window': turns.count(),
            'completed': by_status.get('completed', 0),
            'failed': by_status.get('failed', 0),
            'pending': by_status.get('pending', 0),
            'failed_by_code': failed_by_code,
            # Pending far longer than any provider call can take: a request that was lost.
            'stuck_pending_now': stuck,
        },
        'memory': {
            'entries': MemoryEntry.objects.count(),
            'unchecked_entries': MemoryEntry.objects.filter(evidence_checked_at__isnull=True).count(),
            'summaries': ConversationSummary.objects.count(),
        },
        # Weeks of activity and meals asked of the heavy model. Tokens are what they cost.
        'planner': {
            'asked': asked.count(),
            'answered': asked.filter(status=PlannerRun.Status.DONE).count(),
            'failed': unanswered.count(),
            'failed_by_code': {row['error_code']: row['n'] for row in unanswered.values('error_code').annotate(n=Count('id'))},
            'tokens': asked.aggregate(total=Sum('tokens'))['total'] or 0,
        },
        'switches': {
            'onboarding_gate_enabled': settings.ONBOARDING_GATE_ENABLED,
            'memory_enabled': memory_enabled(),
            'summaries_enabled': summary_enabled(),
            'heavy_model': has_heavy_model(),
        },
    }


class Command(BaseCommand):
    help = (
        'Print non-sensitive operational counts: onboarding completion, chat turns that '
        'failed or got stuck, weeks asked of the heavy model and the tokens they took, and '
        'what has accumulated. Counts only: no content, no ids. '
        'Failed deletions are not counted here: they log "chat.conversation.delete_failed".'
    )

    def add_arguments(self, parser):
        parser.add_argument('--hours', type=int, default=24, help='Window for the "recent" counts.')
        parser.add_argument('--json', action='store_true', help='Print JSON instead of text.')

    def handle(self, *args, **options):
        report = collect(hours=options['hours'])
        if options['json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            return
        self.stdout.write(f"Feel Good operational report (last {report['window_hours']} hours)")
        for section, values in report.items():
            if not isinstance(values, dict):
                continue
            self.stdout.write(f'\n[{section}]')
            for key, value in values.items():
                if isinstance(value, dict):
                    value = ', '.join(f'{k}={v}' for k, v in sorted(value.items())) or 'none'
                self.stdout.write(f'  {key}: {value}')
