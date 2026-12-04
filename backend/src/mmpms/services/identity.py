"""Staff accounts in the sign-in service. Cognito in production; a no-op in development.

Our staff_users table decides roles and whether someone is active (checked on every request).
Cognito holds passwords and MFA. Admin actions here keep the two in step.
"""

import logging
import uuid
from functools import lru_cache
from typing import Protocol

import boto3

from mmpms.config import get_settings

log = logging.getLogger(__name__)


class IdentityAdmin(Protocol):
    def create_user(self, email: str, full_name: str, role: str) -> str: ...  # returns the user's "sub"
    def change_role(self, email: str, old_role: str, new_role: str) -> None: ...
    def disable(self, email: str) -> None: ...
    def enable(self, email: str) -> None: ...
    def reset_mfa(self, email: str) -> None: ...
    def find_user(self, email: str) -> str | None: ...  # the user's "sub", if they exist in this pool
    def ensure_group(self, email: str, role: str) -> None: ...  # exactly one role group


ROLE_GROUPS = ("ADMIN", "SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR", "AUDITOR")


class DevIdentity:
    """Development: there is no password store, so these only record what would happen."""

    def __init__(self) -> None:
        self.actions: list[tuple[str, str]] = []
        self.users: dict[str, str] = {}

    def create_user(self, email: str, full_name: str, role: str) -> str:
        self.actions.append(("create", email))
        self.users[email] = f"dev-{uuid.uuid4()}"
        return self.users[email]

    def find_user(self, email: str) -> str | None:
        return self.users.get(email)

    def ensure_group(self, email: str, role: str) -> None:
        self.actions.append((f"group:{role}", email))

    def change_role(self, email: str, old_role: str, new_role: str) -> None:
        self.actions.append((f"role:{old_role}->{new_role}", email))

    def disable(self, email: str) -> None:
        self.actions.append(("disable", email))

    def enable(self, email: str) -> None:
        self.actions.append(("enable", email))

    def reset_mfa(self, email: str) -> None:
        self.actions.append(("reset_mfa", email))


class CognitoIdentity:
    def __init__(self, region: str, user_pool_id: str) -> None:
        self._pool = user_pool_id
        self._client = boto3.client("cognito-idp", region_name=region)

    def create_user(self, email: str, full_name: str, role: str) -> str:
        # Cognito emails a temporary password; the first sign-in sets a password and the authenticator app.
        response = self._client.admin_create_user(
            UserPoolId=self._pool, Username=email, DesiredDeliveryMediums=["EMAIL"],
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"},
                            {"Name": "name", "Value": full_name}],
        )
        self._client.admin_add_user_to_group(UserPoolId=self._pool, Username=email, GroupName=role)
        attributes = {a["Name"]: a["Value"] for a in response["User"]["Attributes"]}
        return attributes["sub"]

    def change_role(self, email: str, old_role: str, new_role: str) -> None:
        self._client.admin_add_user_to_group(UserPoolId=self._pool, Username=email, GroupName=new_role)
        self._client.admin_remove_user_from_group(UserPoolId=self._pool, Username=email, GroupName=old_role)
        self._client.admin_user_global_sign_out(UserPoolId=self._pool, Username=email)

    def disable(self, email: str) -> None:
        self._client.admin_disable_user(UserPoolId=self._pool, Username=email)
        # Refresh tokens stop working too; the api already refuses their current token.
        self._client.admin_user_global_sign_out(UserPoolId=self._pool, Username=email)

    def enable(self, email: str) -> None:
        self._client.admin_enable_user(UserPoolId=self._pool, Username=email)

    def find_user(self, email: str) -> str | None:
        if '"' in email:
            raise ValueError("invalid email")
        users = self._client.list_users(UserPoolId=self._pool, Filter=f'email = "{email}"', Limit=1)["Users"]
        if not users:
            return None
        return {a["Name"]: a["Value"] for a in users[0]["Attributes"]}["sub"]

    def ensure_group(self, email: str, role: str) -> None:
        current = {g["GroupName"] for g in
                   self._client.admin_list_groups_for_user(UserPoolId=self._pool, Username=email)["Groups"]}
        if role not in current:
            self._client.admin_add_user_to_group(UserPoolId=self._pool, Username=email, GroupName=role)
        for stale in current & set(ROLE_GROUPS) - {role}:
            self._client.admin_remove_user_from_group(UserPoolId=self._pool, Username=email, GroupName=stale)

    def reset_mfa(self, email: str) -> None:
        # With MFA required, the next sign-in asks them to set up an authenticator app again.
        self._client.admin_set_user_mfa_preference(
            UserPoolId=self._pool, Username=email,
            SoftwareTokenMfaSettings={"Enabled": False, "PreferredMfa": False},
        )
        self._client.admin_user_global_sign_out(UserPoolId=self._pool, Username=email)


@lru_cache
def get_identity() -> IdentityAdmin:
    s = get_settings()
    if s.auth_mode == "cognito":
        return CognitoIdentity(s.cognito_region, s.cognito_user_pool_id)
    return DevIdentity()
