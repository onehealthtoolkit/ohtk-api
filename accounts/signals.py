from django.db.models.signals import post_save
from django.dispatch import receiver

from accounts.auth_revocation import revoke_user_refresh_tokens
from accounts.models import AuthorityUser, User


@receiver(
    post_save,
    sender=User,
    dispatch_uid="accounts.revoke_tokens_on_user_deactivate",
)
@receiver(
    post_save,
    sender=AuthorityUser,
    dispatch_uid="accounts.revoke_tokens_on_authority_user_deactivate",
)
def revoke_tokens_when_user_inactive(sender, instance, using=None, **kwargs):
    if not instance.is_active:
        revoke_user_refresh_tokens(instance.pk, using=using)
