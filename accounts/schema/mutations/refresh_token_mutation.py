from django.utils.translation import gettext as _
import graphql_jwt
from graphql_jwt import exceptions
from graphql_jwt.refresh_token.decorators import ensure_refresh_token
from graphql_jwt.refresh_token.shortcuts import get_refresh_token


class ActiveUserRefresh(graphql_jwt.Refresh):
    """Reject refresh token rotation when the owning user is inactive."""

    @classmethod
    @ensure_refresh_token
    def mutate(cls, root, info, refresh_token=None, **kwargs):
        context = info.context
        old_refresh_token = get_refresh_token(refresh_token, context)
        if not getattr(old_refresh_token.user, "is_active", True):
            old_refresh_token.revoke(context)
            raise exceptions.JSONWebTokenError(_("Invalid refresh token"))
        return cls.refresh(root, info, refresh_token=refresh_token, **kwargs)
