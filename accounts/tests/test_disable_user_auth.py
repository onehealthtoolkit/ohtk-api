import json

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase
from graphql_jwt.refresh_token.utils import get_refresh_token_model
from graphql_jwt.shortcuts import get_token

from accounts.models import Authority, AuthorityUser

RefreshToken = get_refresh_token_model()


class DisableUserImmediateAuthBlockTests(TestCase):
    graphql_url = "/graphql/"

    token_auth_mutation = """
        mutation TokenAuth($username: String!, $password: String!) {
            tokenAuth(username: $username, password: $password) {
                token
                refreshToken
            }
        }
    """

    refresh_token_arg_mutation = """
        mutation RefreshToken($refreshToken: String!) {
            refreshToken(refreshToken: $refreshToken) {
                token
                refreshToken
            }
        }
    """

    refresh_token_cookie_mutation = """
        mutation RefreshTokenCookie {
            refreshToken {
                token
                refreshToken
            }
        }
    """

    me_query = """
        query Me {
            me {
                id
                username
            }
        }
    """

    delete_user_mutation = """
        mutation AdminAuthorityUserDelete($id: ID!) {
            adminAuthorityUserDelete(id: $id) {
                success
            }
        }
    """

    delete_my_account_mutation = """
        mutation RequestToDeleteMyAccount {
            requestToDeleteMyAccount {
                success
            }
        }
    """

    verify_qr_mutation = """
        mutation VerifyLoginQRToken($token: String!) {
            verifyLoginQrToken(token: $token) {
                token
                refreshToken
                me {
                    id
                }
            }
        }
    """

    def setUp(self):
        self.authority = Authority.objects.create(name="Test District", code="TD01")
        self.admin = get_user_model().objects.create_user(
            username="admin-user",
            password="admin-password",
            is_superuser=True,
        )
        self.reporter = AuthorityUser.objects.create_user(
            username="reporter-user",
            password="reporter-password",
            authority=self.authority,
            role=AuthorityUser.Role.REPORTER,
        )

    def graphql_query(self, query, variables=None, token=None, client=None):
        http_client = client or self.client
        body = {"query": query}
        if variables is not None:
            body["variables"] = variables
        headers = {}
        if token:
            headers["HTTP_AUTHORIZATION"] = f"JWT {token}"
        return http_client.post(
            self.graphql_url,
            data=json.dumps(body),
            content_type="application/json",
            **headers,
        )

    def assertGraphQLNoErrors(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        content = json.loads(response.content)
        self.assertNotIn("errors", content, content)
        return content

    def assertGraphQLErrorContains(self, response, expected_substring):
        self.assertEqual(response.status_code, 200, response.content)
        content = json.loads(response.content)
        self.assertIn("errors", content, content)
        messages = [err.get("message", "") for err in content["errors"]]
        self.assertTrue(
            any(expected_substring in msg for msg in messages),
            f"Expected {expected_substring!r} in {messages!r}",
        )
        return content

    def login_user(self, username, password, client=None):
        response = self.graphql_query(
            self.token_auth_mutation,
            variables={"username": username, "password": password},
            client=client,
        )
        content = self.assertGraphQLNoErrors(response)
        return content["data"]["tokenAuth"], response

    def test_admin_delete_immediately_revokes_refresh_and_blocks_auth(self):
        reporter_client = self.client_class()
        admin_client = self.client_class()

        tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=reporter_client
        )
        admin_tokens, _ = self.login_user(
            self.admin.username, "admin-password", client=admin_client
        )

        # Sanity check: reporter can query `me` while active
        me_ok = self.graphql_query(
            self.me_query, token=tokens["token"], client=self.client_class()
        )
        self.assertEqual(
            self.assertGraphQLNoErrors(me_ok)["data"]["me"]["username"],
            self.reporter.username,
        )

        # Admin deletes (deactivates) the reporter
        delete_resp = self.graphql_query(
            self.delete_user_mutation,
            variables={"id": str(self.reporter.id)},
            token=admin_tokens["token"],
            client=admin_client,
        )
        self.assertTrue(
            self.assertGraphQLNoErrors(delete_resp)["data"]["adminAuthorityUserDelete"][
                "success"
            ]
        )

        # All refresh tokens for reporter are immediately revoked
        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )
        token_count_before = RefreshToken.objects.filter(
            user_id=self.reporter.id
        ).count()

        # 1. New login fails immediately
        login_resp = self.graphql_query(
            self.token_auth_mutation,
            variables={
                "username": self.reporter.username,
                "password": "reporter-password",
            },
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(login_resp, "valid credentials")

        # 2. Existing unexpired JWT fails immediately on protected query
        me_fail = self.graphql_query(
            self.me_query, token=tokens["token"], client=self.client_class()
        )
        self.assertGraphQLErrorContains(me_fail, "User is disabled")

        # 3. refreshToken via argument fails with mobile hardRefreshFailure string
        refresh_arg_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": tokens["refreshToken"]},
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(refresh_arg_resp, "Invalid refresh token")

        # 4. refreshToken via cookie fails with the same error
        refresh_cookie_resp = self.graphql_query(
            self.refresh_token_cookie_mutation,
            client=reporter_client,
        )
        self.assertGraphQLErrorContains(refresh_cookie_resp, "Invalid refresh token")

        # No new refresh tokens were minted
        self.assertEqual(
            RefreshToken.objects.filter(user_id=self.reporter.id).count(),
            token_count_before,
        )

    def test_self_delete_immediately_revokes_refresh_and_blocks_auth(self):
        reporter_client = self.client_class()
        tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=reporter_client
        )

        resp = self.graphql_query(
            self.delete_my_account_mutation,
            token=tokens["token"],
            client=reporter_client,
        )
        self.assertTrue(
            self.assertGraphQLNoErrors(resp)["data"]["requestToDeleteMyAccount"][
                "success"
            ]
        )

        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )
        refresh_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": tokens["refreshToken"]},
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(refresh_resp, "Invalid refresh token")

    def test_orm_and_admin_save_revoke_tokens_for_plain_user_and_authority_user(self):
        plain_user = get_user_model().objects.create_user(
            username="plain-user", password="plain-password"
        )
        plain_tokens, _ = self.login_user(
            plain_user.username, "plain-password", client=self.client_class()
        )
        auth_tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=self.client_class()
        )

        plain_user.is_active = False
        plain_user.save(update_fields=("is_active",))
        self.reporter.is_active = False
        self.reporter.save(update_fields=("is_active",))

        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=plain_user.id, revoked__isnull=True
            ).exists()
        )
        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )
        self.assertGraphQLErrorContains(
            self.graphql_query(
                self.refresh_token_arg_mutation,
                variables={"refreshToken": plain_tokens["refreshToken"]},
                client=self.client_class(),
            ),
            "Invalid refresh token",
        )
        self.assertGraphQLErrorContains(
            self.graphql_query(
                self.refresh_token_arg_mutation,
                variables={"refreshToken": auth_tokens["refreshToken"]},
                client=self.client_class(),
            ),
            "Invalid refresh token",
        )

    def test_bulk_queryset_update_bypassing_signals_still_blocked_by_refresh_guard(
        self,
    ):
        tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=self.client_class()
        )
        # Bulk update bypasses post_save signal so refresh token row is still unrevoked
        get_user_model().objects.filter(pk=self.reporter.pk).update(is_active=False)
        self.assertTrue(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )

        refresh_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": tokens["refreshToken"]},
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(refresh_resp, "Invalid refresh token")
        # Defense-in-depth: guard also revoked the presented token
        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )

    def test_verify_login_qr_token_rejects_disabled_user(self):
        qr_token = get_token(self.reporter)
        self.reporter.is_active = False
        self.reporter.save(update_fields=("is_active",))

        resp = self.graphql_query(
            self.verify_qr_mutation,
            variables={"token": qr_token},
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(resp, "User is disabled")
        self.assertFalse(
            RefreshToken.objects.filter(
                user_id=self.reporter.id, revoked__isnull=True
            ).exists()
        )

    def test_reactivated_user_cannot_reuse_old_refresh_token_but_can_login_fresh(self):
        old_tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=self.client_class()
        )
        self.reporter.is_active = False
        self.reporter.save(update_fields=("is_active",))

        # Re-enable account
        self.reporter.is_active = True
        self.reporter.save(update_fields=("is_active",))

        # Old refresh token stays permanently revoked
        old_refresh_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": old_tokens["refreshToken"]},
            client=self.client_class(),
        )
        self.assertGraphQLErrorContains(old_refresh_resp, "Invalid refresh token")

        # Fresh login succeeds and new refresh token works
        new_tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=self.client_class()
        )
        new_refresh_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": new_tokens["refreshToken"]},
            client=self.client_class(),
        )
        refreshed = self.assertGraphQLNoErrors(new_refresh_resp)["data"]["refreshToken"]
        self.assertTrue(refreshed["token"])
        self.assertTrue(refreshed["refreshToken"])

    def test_active_user_refresh_works_by_arg_and_cookie(self):
        reporter_client = self.client_class()
        tokens, _ = self.login_user(
            self.reporter.username, "reporter-password", client=reporter_client
        )

        # Cookie refresh succeeds for active user
        cookie_resp = self.graphql_query(
            self.refresh_token_cookie_mutation,
            client=reporter_client,
        )
        cookie_payload = self.assertGraphQLNoErrors(cookie_resp)["data"]["refreshToken"]
        self.assertTrue(cookie_payload["token"])
        self.assertTrue(cookie_payload["refreshToken"])

        # Argument refresh with the rotated token succeeds
        arg_resp = self.graphql_query(
            self.refresh_token_arg_mutation,
            variables={"refreshToken": cookie_payload["refreshToken"]},
            client=self.client_class(),
        )
        arg_payload = self.assertGraphQLNoErrors(arg_resp)["data"]["refreshToken"]
        self.assertTrue(arg_payload["token"])
        self.assertTrue(arg_payload["refreshToken"])


class DisableUserTenantIsolationTests(TransactionTestCase):
    def test_revoking_user_in_one_tenant_does_not_affect_other_tenant(self):
        from django_tenants.utils import schema_context
        from graphql_jwt.refresh_token.shortcuts import create_refresh_token
        from tenants.models import Client

        tenant_a = Client.objects.create(
            schema_name="au1_tenant_a", name="Tenant A"
        )
        tenant_b = Client.objects.create(
            schema_name="au1_tenant_b", name="Tenant B"
        )
        try:
            with schema_context(tenant_a.schema_name):
                user_a = get_user_model().objects.create_user(
                    username="shared-name", password="pw-a"
                )
                create_refresh_token(user_a)

            with schema_context(tenant_b.schema_name):
                user_b = get_user_model().objects.create_user(
                    username="shared-name", password="pw-b"
                )
                create_refresh_token(user_b)

            with schema_context(tenant_a.schema_name):
                user_a.is_active = False
                user_a.save(update_fields=("is_active",))
                self.assertFalse(
                    RefreshToken.objects.filter(
                        user_id=user_a.id, revoked__isnull=True
                    ).exists()
                )

            with schema_context(tenant_b.schema_name):
                self.assertTrue(
                    RefreshToken.objects.filter(
                        user_id=user_b.id, revoked__isnull=True
                    ).exists()
                )
        finally:
            tenant_a.delete(force_drop=True)
            tenant_b.delete(force_drop=True)

