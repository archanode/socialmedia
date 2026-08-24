"""
A mock of TikTok's POST /v2/oauth/token/ refresh grant.

Field names and lifetimes are copied from the live docs so the harness exercises
the real shape:
    https://developers.tiktok.com/doc/oauth-user-access-token-management

    request : client_key, client_secret, grant_type=refresh_token, refresh_token
    response: open_id, scope, access_token, expires_in, refresh_token,
              refresh_expires_in, token_type

Two behaviours are configurable because TikTok documents one and leaves the
other unstated:

  rotate            -- documented as "may be different". always / never / alternate
  invalidate_old    -- UNDOCUMENTED. Whether spending a refresh token kills it.
                       This is the whole reason the spike exists: the design has
                       to be correct when this is True, because we cannot prove
                       it is False without live credentials.
"""

import itertools
import time

ACCESS_TTL = 86400        # documented: 24 hours
REFRESH_TTL = 31536000    # documented: 365 days


class MockTikTokOAuth:
    def __init__(self, open_id="mock-open-id", scope="video.publish,video.upload",
                 rotate="always", invalidate_old=True):
        self.open_id = open_id
        self.scope = scope
        self.rotate = rotate
        self.invalidate_old = invalidate_old
        self._counter = itertools.count(1)
        self._issued_refresh = set()
        self._dead_refresh = set()
        self.calls = []
        seed = "rt-0"
        self._issued_refresh.add(seed)
        self.seed_refresh = seed

    def initial_payload(self):
        n = next(self._counter)
        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL,
            "refresh_token": self.seed_refresh,
            "refresh_expires_in": REFRESH_TTL,
            "token_type": "Bearer",
        }

    def _should_rotate(self, n):
        if self.rotate == "always":
            return True
        if self.rotate == "never":
            return False
        return n % 2 == 1   # "alternate" -- models the documented "may be different"

    def transport(self, refresh_token):
        """Stand-in for the HTTP POST. Raises on rejection, like a 4xx would."""
        self.calls.append({"ts": time.time(), "refresh_token": refresh_token})

        if refresh_token in self._dead_refresh:
            # TikTok returns an OAuth error object; the client raises.
            raise RuntimeError("invalid_grant: refresh token has been revoked")
        if refresh_token not in self._issued_refresh:
            raise RuntimeError("invalid_grant: unknown refresh token")

        n = next(self._counter)
        if self._should_rotate(n):
            new_refresh = "rt-%d" % n
            self._issued_refresh.add(new_refresh)
            if self.invalidate_old:
                self._dead_refresh.add(refresh_token)
        else:
            new_refresh = refresh_token

        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL,
            "refresh_token": new_refresh,
            "refresh_expires_in": REFRESH_TTL,
            "token_type": "Bearer",
        }

    def is_dead(self, refresh_token):
        return refresh_token in self._dead_refresh
