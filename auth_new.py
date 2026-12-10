# Authentication + role tagging layer.

import hmac
import hashlib
from dataclasses import dataclass
from typing import Literal
from fixtures import USERS

Role = Literal["owner", "registered", "guest"]
AuthMethod = Literal["api_token", "device_id", "voiceprint", "none"]

@dataclass(frozen=True)
class AuthContext:
    user_id: str
    role: Role
    is_authenticated: bool
    method: AuthMethod
    reason: str

def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

class UserDirectory:
    def __init__(self):
        self._users = {
            uid: {"role": u["role"], "token_hash": _hash_token(u["token"]),
                  "devices": set(u["devices"]), "voiceprints": set(u["voiceprints"])}
            for uid, u in USERS.items()
        }

    def match_token(self, token):
        if not token:
            return None
        candidate_hash = _hash_token(token)
        for user_id, rec in self._users.items():
            if hmac.compare_digest(candidate_hash, rec["token_hash"]):
                return AuthContext(user_id, rec["role"], True, "api_token", "Valid API token")
        return None

    def match_device(self, device_id):
        if not device_id:
            return None
        for user_id, rec in self._users.items():
            if device_id in rec["devices"]:
                return AuthContext(user_id, rec["role"], True, "device_id", "Trusted device ID")
        return None

    def match_voiceprint(self, voiceprint_id):
        if not voiceprint_id:
            return None
        for user_id, rec in self._users.items():
            if voiceprint_id in rec["voiceprints"]:
                return AuthContext(user_id, rec["role"], True, "voiceprint", "Voiceprint match")
        return None

class Authenticator:
    def __init__(self, directory: UserDirectory):
        self.directory = directory

    def authenticate(self, api_token = "", device_id = "", voiceprint_id = ""):
        ctx = self.directory.match_token(api_token)
        if ctx:
            return ctx
        ctx = self.directory.match_device(device_id)
        if ctx:
            return ctx
        ctx = self.directory.match_voiceprint(voiceprint_id)
        if ctx:
            return ctx
        return AuthContext("unknown", "guest", False, "none", "No valid credentials; defaulting to guest")
