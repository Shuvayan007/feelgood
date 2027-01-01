"""Deployment checks: ``python manage.py check --deploy``.

These do not block anything. They put the release prerequisites in front of whoever is
about to deploy, in the same place Django reports its own security warnings.
"""
from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def release_prerequisites(app_configs, **kwargs):
    problems = []
    if not settings.PRIVACY_REVIEW_COMPLETED:
        problems.append(Warning(
            'The legal and privacy review of processing wellness and health information has '
            'not been recorded as completed.',
            hint=(
                'Before real people use this with real sensitive data, the responsible owner '
                'must review the lawful basis, the language model provider agreement, its '
                'retention and access settings, and backups (docs/privacy-and-operations.md). '
                'Consent collection is deliberately not built, so it does not stand in for '
                'that review. Set PRIVACY_REVIEW_COMPLETED=true once it is done.'
            ),
            id='feelgood.W001',
        ))
    if not settings.ONBOARDING_GATE_ENABLED:
        problems.append(Warning(
            'The onboarding gate is switched off: signed-in users can reach every part of the '
            'app without finishing the questionnaire.',
            hint=(
                'That is only meant for rolling the migrations out first. Set '
                'ONBOARDING_GATE_ENABLED=true (or remove it) once they are applied '
                '(docs/rollout.md).'
            ),
            id='feelgood.W002',
        ))
    for name in ('AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_HEAVY_ENDPOINT'):
        endpoint = getattr(settings, name)
        if endpoint and not endpoint.lower().startswith('https://'):
            problems.append(Warning(
                'A language model endpoint is not an HTTPS address, so what is sent to the '
                'provider about users would travel unencrypted.',
                hint=f"Use the provider's https:// endpoint in {name}.",
                id='feelgood.W003',
            ))
    return problems
