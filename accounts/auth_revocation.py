from django.utils import timezone
from graphql_jwt.refresh_token.utils import get_refresh_token_model


def revoke_user_refresh_tokens(user_id, *, using=None):
    """Revoke all unrevoked GraphQL JWT refresh tokens for a user."""
    refresh_token_model = get_refresh_token_model()
    queryset = refresh_token_model.objects.filter(
        user_id=user_id,
        revoked__isnull=True,
    )
    if using:
        queryset = queryset.using(using)
    return queryset.update(revoked=timezone.now())
