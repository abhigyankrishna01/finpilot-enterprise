"""Password hashing, tokens, roles and permissions."""

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

import jwt

from finpilot.config import Settings

SUBMIT, VIEW, APPROVE, OVERRIDE, RECONCILE, AUDIT = (
    "submit", "view", "approve", "override", "reconcile", "audit",
)  # fmt: skip

ROLES: dict[str, frozenset[str]] = {
    "clerk": frozenset({SUBMIT, VIEW, RECONCILE}),
    "approver": frozenset({VIEW, APPROVE}),
    "controller": frozenset({VIEW, APPROVE, OVERRIDE, RECONCILE, AUDIT}),
    "auditor": frozenset({VIEW, AUDIT}),
}
# A higher approval role satisfies a lower requirement.
APPROVAL_RANK = {"approver": 1, "controller": 2}

DEMO_USERS = [
    ("asha", "Asha Verma", "clerk"),
    ("rohan", "Rohan Mehta", "approver"),
    ("kavya", "Kavya Iyer", "controller"),
    ("dev", "Dev Malhotra", "controller"),
    ("nisha", "Nisha Rao", "auditor"),
]
DEMO_PASSWORD = "finpilot-demo"


@dataclass(frozen=True)
class Principal:
    username: str
    role: str

    def can(self, permission: str) -> bool:
        return permission in ROLES.get(self.role, frozenset())


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${key.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


def issue_token(settings: Settings, username: str) -> str:
    now = int(time.time())
    claims = {"sub": username, "iat": now, "exp": now + settings.jwt_ttl_minutes * 60}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def read_token(settings: Settings, token: str) -> str | None:
    """Return the username, or None if the token is invalid or expired."""
    try:
        claims = jwt.decode(
            token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]}
        )
    except jwt.PyJWTError:
        return None
    return str(claims["sub"])
