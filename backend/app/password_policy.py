"""Account password policy; credential values must never be logged."""
import unicodedata
from threading import BoundedSemaphore

from fastapi import HTTPException
from pwdlib import PasswordHash

# Small offline denylist, not a password-strength score. Shared with frontend/src/passwordPolicy.ts.
COMMON_PASSWORDS = {"passwordpassword", "123456789012", "1234567890123456", "qwertyuiop12", "111111111111", "000000000000", "비밀번호비밀번호"}


def normalize_password(value: str):
    return unicodedata.normalize("NFC", value)


class BoundedPasswords:
    def __init__(self, slots=2):
        self.engine = PasswordHash.recommended()
        self.slots = BoundedSemaphore(slots)

    def call(self, method, *args):
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, "동시에 처리 중인 로그인 요청이 많습니다. 다시 시도하세요.", headers={"Retry-After": "2"})
        try:
            return getattr(self.engine, method)(*args)
        finally:
            self.slots.release()

    def hash(self, password):
        return self.call("hash", password)

    def verify(self, password, hashed):
        return self.call("verify", password, hashed)

    def verify_and_update(self, password, hashed):
        return self.call("verify_and_update", password, hashed)
