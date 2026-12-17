"""The session cookie: a signed Account id plus the time it was issued.

The expiry is checked against the injected Clock rather than inside the signer,
so tests can move time forward instead of waiting.
"""

from datetime import timedelta

from fastapi import Response
from itsdangerous import BadSignature, URLSafeSerializer

from export_service.ports.clock import Clock

COOKIE_NAME = "session"


class SessionCookies:
    def __init__(self, secret_key: str, ttl: timedelta, clock: Clock, secure: bool) -> None:
        self._serializer = URLSafeSerializer(secret_key, salt="export-service-session")
        self._ttl = ttl
        self._clock = clock
        self._secure = secure

    def account_id(self, cookie_value: str | None) -> int | None:
        """The Account id in a valid, unexpired cookie, else None."""
        if not cookie_value:
            return None
        try:
            payload = self._serializer.loads(cookie_value)
            account_id = int(payload["a"])
            issued_at = float(payload["iat"])
        except (BadSignature, KeyError, TypeError, ValueError):
            return None
        if self._clock.now().timestamp() - issued_at >= self._ttl.total_seconds():
            return None
        return account_id

    def issue(self, account_id: int) -> str:
        """A signed cookie value for this Account, issued now."""
        return self._serializer.dumps({"a": account_id, "iat": self._clock.now().timestamp()})

    def start(self, response: Response, account_id: int) -> None:
        response.set_cookie(
            COOKIE_NAME,
            self.issue(account_id),
            max_age=int(self._ttl.total_seconds()),
            path="/",
            httponly=True,
            samesite="lax",
            secure=self._secure,
        )

    def end(self, response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=self._secure)
