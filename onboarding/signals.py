"""Keep the rest of the system consistent when an answer row is deleted out of band.

``ProfileService`` is the only normal writer, but staff can delete an answer in the admin
(an erasure request) and accounts are deleted by cascade. A deleted answer must not leave
a copy behind in the legacy profile column the mentor still reads, and deleting a required
answer must not leave the user marked as having finished.
"""
from django.db.models.signals import post_delete
from django.dispatch import receiver

from . import catalog as catalog_registry
from .models import ProfileAnswer
from .services import MIRROR_DEFAULTS, reopen_sessions


@receiver(post_delete, sender=ProfileAnswer, dispatch_uid='onboarding_forget_deleted_answer')
def forget_deleted_answer(sender, instance, **kwargs):
    from core.models import UserProfile

    field = catalog_registry.get_catalog().get(instance.field_id)
    if field is None:
        return
    if field.projection:
        UserProfile.objects.filter(user_id=instance.user_id).update(
            **{field.projection: MIRROR_DEFAULTS[field.projection]}
        )
    if field.is_required:
        reopen_sessions(instance.user_id)
