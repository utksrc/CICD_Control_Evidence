"""Login and entitlements (demo only, not real security).

Where it sits: front of the query path, and NFR "Security & entitlements".
Passwords are stored as salted PBKDF2 hashes in config/users.json. Each user
has a list of applications they may see ("*" = all). Retrieval, the evidence
chain and the control checks only ever use records from those applications.
In production this would be enterprise SSO with entitlements from the IAM system.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass

from . import settings

ITERATIONS = 200_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, iters, salt, digest = stored.split("$")
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    return hmac.compare_digest(dk.hex(), digest)


@dataclass
class User:
    username: str
    display_name: str
    role: str
    apps: list[str]

    def can_see(self, app: str | None) -> bool:
        """Records with no application (shared infrastructure logs) are visible to all-app users only."""
        if "*" in self.apps:
            return True
        return app is not None and app in self.apps

    @property
    def allowed_apps(self) -> list[str]:
        return list(settings.APPS) if "*" in self.apps else list(self.apps)


def load_users() -> dict:
    return json.loads(settings.USERS_FILE.read_text())


def authenticate(username: str, password: str) -> User | None:
    u = load_users().get(username.strip())
    if not u or not verify_password(password, u["password_hash"]):
        return None
    return User(username.strip(), u["display_name"], u["role"], u["apps"])


def get_user(username: str) -> User:
    u = load_users()[username]
    return User(username, u["display_name"], u["role"], u["apps"])
