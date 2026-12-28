import importlib
from decimal import Decimal

from django.apps import apps as real_apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from core.models import UserProfile
from goals.models import Goal
from memory.models import MemoryEntry
from mentor.models import Conversation, Message
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService, is_onboarded

BEFORE = [('core', '0001_initial'), ('onboarding', '0001_initial')]
BACKFILL = 'onboarding.migrations.0002_backfill_legacy_drafts'


class LegacyUserMigrationTests(TransactionTestCase):
    """Run the real migrations against data shaped like the pre-questionnaire app."""

    def setUp(self):
        self.addCleanup(self.migrate_to_latest)
        self.migrate(BEFORE)
        self.old = MigrationExecutor(connection).loader.project_state(BEFORE).apps
        self.seed()

    # ── helpers ─────────────────────────────────────────────────

    @staticmethod
    def migrate(targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)

    def migrate_to_latest(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def seed(self):
        User = self.old.get_model('core', 'User')
        Profile = self.old.get_model('core', 'UserProfile')

        def user(email, **profile):
            account = User.objects.create(email=email, password='!')
            Profile.objects.create(user=account, **profile)
            return account.pk

        self.full = user(
            'full@example.com', display_name='Asha  Rao', age_range='25-34', timezone='Asia/Kolkata',
            schedule_type='fixed', available_hours_per_week=Decimal('12.5'),
            onboarding_completed=True, profile_data={'note': 'keep me'},
        )
        self.untouched = user('defaults@example.com')
        self.incompatible = user(
            'bad@example.com', display_name='Bad\x00Name', age_range='banana', timezone='Mars/Base',
            schedule_type='weird', available_hours_per_week=Decimal('500.0'), onboarding_completed=True,
        )
        self.mixed = user('mixed@example.com', display_name='Dee', age_range='55+', timezone='UTC')
        self.no_profile = User.objects.create(email='noprofile@example.com', password='!').pk

        # Unrelated user data that must come through untouched.
        conversation = Conversation.objects.create(user_id=self.full, purpose='general', summary='hello')
        Message.objects.create(conversation=conversation, role='user', content='hi')
        Goal.objects.create(
            user_id=self.full, title='Run 5k', category='fitness', time_horizon='short', status='active',
        )
        MemoryEntry.objects.create(user_id=self.full, memory_type='fact', content='likes tea')
        self.footprint = self.footprint_of_other_data()

    @staticmethod
    def footprint_of_other_data():
        return {
            'conversations': list(Conversation.objects.values_list('pk', 'summary')),
            'messages': list(Message.objects.values_list('pk', 'content')),
            'goals': list(Goal.objects.values_list('pk', 'title', 'status')),
            'memories': list(MemoryEntry.objects.values_list('pk', 'content')),
        }

    def drafts(self, user_id):
        return {
            d.field_id: d for d in ProfileAnswerDraft.objects.filter(user_id=user_id)
        }

    # ── tests ───────────────────────────────────────────────────

    def test_compatible_legacy_values_become_drafts_only(self):
        self.migrate_to_latest()
        drafts = self.drafts(self.full)
        self.assertEqual(
            {fid: d.value for fid, d in drafts.items()},
            {
                'communication.preferred_name': 'Asha Rao',
                'body.age_range': '25-34',
                'communication.timezone': 'Asia/Kolkata',
                'schedule.work_pattern': 'fixed',
                'schedule.weekly_hours_budget': 12.5,
            },
        )
        for draft in drafts.values():
            self.assertEqual((draft.source, draft.question_version), ('legacy_profile', 1))
            self.assertIsNone(draft.source_conversation_id)
        self.assertEqual(drafts['schedule.weekly_hours_budget'].unit, 'hours_per_week')
        self.assertEqual(drafts['communication.preferred_name'].unit, '')

    def test_nothing_is_invented_for_defaults_or_incompatible_values(self):
        self.migrate_to_latest()
        self.assertEqual(self.drafts(self.untouched), {})
        self.assertEqual(self.drafts(self.incompatible), {})
        self.assertEqual(self.drafts(self.no_profile), {})
        self.assertEqual(
            {fid: d.value for fid, d in self.drafts(self.mixed).items()},
            {'communication.preferred_name': 'Dee', 'body.age_range': '55+'},
            'the default timezone is not user data',
        )

    def test_no_answers_sessions_or_eligibility_are_created(self):
        self.migrate_to_latest()
        self.assertFalse(ProfileAnswer.objects.exists())
        self.assertFalse(OnboardingSession.objects.exists())
        for user_id in (self.full, self.mixed):
            user = get_user_model().objects.get(pk=user_id)
            self.assertEqual(ProfileService(user).eligibility(), 'unknown')

    def test_every_account_has_to_complete_the_questionnaire_even_with_the_old_flag(self):
        self.migrate_to_latest()
        for user_id in (self.full, self.incompatible, self.untouched, self.mixed, self.no_profile):
            self.assertFalse(is_onboarded(get_user_model().objects.get(pk=user_id)), user_id)

    def test_the_old_completion_flag_and_all_profile_data_are_retained(self):
        self.migrate_to_latest()
        full = UserProfile.objects.get(user_id=self.full)
        self.assertIs(full.legacy_onboarding_completed, True)
        self.assertEqual(
            (full.display_name, full.age_range, full.timezone, full.schedule_type,
             full.available_hours_per_week, full.profile_data),
            ('Asha  Rao', '25-34', 'Asia/Kolkata', 'fixed', Decimal('12.5'), {'note': 'keep me'}),
        )
        bad = UserProfile.objects.get(user_id=self.incompatible)
        self.assertIs(bad.legacy_onboarding_completed, True)
        self.assertEqual((bad.age_range, bad.timezone, bad.schedule_type), ('banana', 'Mars/Base', 'weird'))
        self.assertIs(UserProfile.objects.get(user_id=self.untouched).legacy_onboarding_completed, False)

    def test_chats_goals_and_memories_are_untouched(self):
        self.migrate_to_latest()
        self.assertEqual(self.footprint_of_other_data(), self.footprint)

    def test_the_backfill_can_be_run_again_without_duplicating_anything(self):
        self.migrate_to_latest()
        before = ProfileAnswerDraft.objects.count()
        module = importlib.import_module(BACKFILL)
        module.backfill_legacy_drafts(real_apps, None)
        self.assertEqual(ProfileAnswerDraft.objects.count(), before)

    def test_a_backfilled_draft_is_reviewed_and_confirmed_like_any_other_suggestion(self):
        self.migrate_to_latest()
        user = get_user_model().objects.get(pk=self.full)
        service = ProfileService(user)
        service.answer('eligibility.adult_confirmed', True)
        item = {i['field_id']: i for i in service.review()['items']}['communication.timezone']
        self.assertEqual((item['status'], item['draft']['value']), ('unknown', 'Asia/Kolkata'))
        row = service.confirm_draft('communication.timezone')
        self.assertEqual((row.status, row.source), ('confirmed', 'legacy_profile'))

    def test_the_migrations_are_reversible_and_the_old_flag_survives_the_round_trip(self):
        self.migrate_to_latest()
        self.migrate([('onboarding', '0001_initial')])
        self.assertFalse(ProfileAnswerDraft.objects.filter(source='legacy_profile').exists())
        self.migrate([('core', '0001_initial')])
        with connection.cursor() as cursor:
            cursor.execute('SELECT user_id, onboarding_completed FROM user_profiles ORDER BY user_id')
            flags = dict(cursor.fetchall())
        self.assertEqual(
            {self.full: 1, self.untouched: 0, self.incompatible: 1, self.mixed: 0},
            {uid: int(flag) for uid, flag in flags.items()},
        )
        self.migrate_to_latest()
        self.assertIs(UserProfile.objects.get(user_id=self.full).legacy_onboarding_completed, True)
