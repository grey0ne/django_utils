from django.contrib.auth.backends import ModelBackend
from django.contrib.auth import get_user_model
from typing import Any

from social_core.backends.open_id_connect import OpenIdConnectAuth
from social_core.backends.yandex import YandexOAuth2

UserModel = get_user_model()

class AsyncModelBackend(ModelBackend):

    async def aget_user(self, user_id: int):
        try:
            user = await UserModel._default_manager.aget(pk=user_id)
        except UserModel.DoesNotExist:
            return None
        return user if self.user_can_authenticate(user) else None


class YandexOAuth2Backend(YandexOAuth2):
    # Setting this to false allows to use frontend auth flow
    STATE_PARAMETER = True


class GreyIDOpenIdConnect(OpenIdConnectAuth):
    """
    Grey ID (https://id.grey.one), the OpenID Connect provider of the Grey projects.
    Sign-in: POST /login/greyid/, redirect URI: https://<domain>/complete/greyid/.
    Settings: SOCIAL_AUTH_GREYID_KEY / SOCIAL_AUTH_GREYID_SECRET (the client of the project,
    env GREYID_CLIENT_ID / GREYID_CLIENT_SECRET); SOCIAL_AUTH_GREYID_OIDC_ENDPOINT points to
    another issuer (e.g. a local Grey ID in development).
    """
    name = 'greyid'
    OIDC_ENDPOINT = 'https://id.grey.one'
    DEFAULT_SCOPE = ['openid', 'profile', 'email']

    def get_user_details(self, response: dict[str, Any]) -> dict[str, Any]:
        details = super().get_user_details(response)
        verified = response.get('email_verified')
        if verified is None and self.id_token is not None:
            verified = self.id_token.get('email_verified')
        # An unverified email must not join an existing account (associate_by_email).
        if verified is not True:
            details['email'] = ''
        # Grey ID has no preferred_username: base it on the email or the name.
        if not details.get('username'):
            email = details.get('email') or ''
            details['username'] = email.split('@')[0] or details.get('fullname') or ''
        return details
