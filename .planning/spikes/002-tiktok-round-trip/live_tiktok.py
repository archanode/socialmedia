"""
SPIKE-002 half B: the real round trip against TikTok.

BLOCKED until credentials exist. See CHECKLIST-human-steps.md.

Endpoints and field names below are transcribed from the live docs (fetched
2026-08-24), not from memory:

  authorize    GET  https://www.tiktok.com/v2/auth/authorize/
               ?client_key=&scope=&response_type=code&redirect_uri=&state=
  token        POST https://open.tiktokapis.com/v2/oauth/token/
               form-encoded: client_key, client_secret, grant_type, code|refresh_token,
               redirect_uri
  creator_info POST https://open.tiktokapis.com/v2/post/publish/creator_info/query/
  init         POST https://open.tiktokapis.com/v2/post/publish/video/init/
  status       POST https://open.tiktokapis.com/v2/post/publish/status/fetch/

Hard constraint discovered during research: registered redirect URIs must be
absolute, must begin with https, must be static (no query parameters), must not
contain a fragment, and are capped at 10 per app / 512 chars each. A localhost
http callback is therefore NOT usable. Use the public site that REQ-032 already
requires for the audit, or an https tunnel.

Usage once credentials exist:

    set TIKTOK_CLIENT_KEY=...
    set TIKTOK_CLIENT_SECRET=...
    set TIKTOK_REDIRECT_URI=https://your-domain/callback

    python live_tiktok.py authorize          # prints the consent URL
    python live_tiktok.py exchange <code>    # seeds the token store
    python live_tiktok.py rotate             # exercises refresh once
    python live_tiktok.py rotate             # ...and again (kickoff wants two)
    python live_tiktok.py publish <file.mp4> # SELF_ONLY direct post
    python live_tiktok.py status <publish_id>

Every token write goes through the SAME TokenStore proven in half A. The live
run is not a second implementation -- it swaps the mock transport for a real
HTTP call and changes nothing else. That is the point.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

from token_store import NeedsOperator, TokenStore

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
CREATOR_INFO_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"

SCOPES = "user.info.basic,video.publish,video.upload"
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live_tokens.db")


def env(name):
    v = os.environ.get(name)
    if not v:
        sys.exit("Missing environment variable %s -- see CHECKLIST-human-steps.md" % name)
    return v


def _post_form(url, fields):
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def _post_json(url, token, payload):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={
            "Authorization": "Bearer %s" % token,
            "Content-Type": "application/json; charset=UTF-8",
        },
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def live_transport(refresh_token):
    """Drop-in replacement for MockTikTokOAuth.transport."""
    data = _post_form(TOKEN_URL, {
        "client_key": env("TIKTOK_CLIENT_KEY"),
        "client_secret": env("TIKTOK_CLIENT_SECRET"),
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })
    if "error" in data and data.get("error"):
        raise RuntimeError("%s: %s" % (data.get("error"), data.get("error_description")))
    return data


# ---------------------------------------------------------------------------

def cmd_authorize():
    params = {
        "client_key": env("TIKTOK_CLIENT_KEY"),
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": env("TIKTOK_REDIRECT_URI"),
        "state": os.urandom(8).hex(),
    }
    print("\nOpen this in a browser, approve, then copy the `code` query param:\n")
    print(AUTHORIZE_URL + "?" + urllib.parse.urlencode(params))
    print("\nThen:  python live_tiktok.py exchange <code>\n")


def cmd_exchange(code):
    # Docs are explicit: "The value should be URL decoded."
    code = urllib.parse.unquote(code)
    data = _post_form(TOKEN_URL, {
        "client_key": env("TIKTOK_CLIENT_KEY"),
        "client_secret": env("TIKTOK_CLIENT_SECRET"),
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": env("TIKTOK_REDIRECT_URI"),
    })
    if not data.get("access_token"):
        sys.exit("Exchange failed: %s" % json.dumps(data, indent=2))
    store = TokenStore(DB)
    store.seed(data["open_id"], data)
    print("Seeded open_id=%s scope=%s" % (data["open_id"], data.get("scope")))
    print("access expires_in=%s  refresh_expires_in=%s"
          % (data.get("expires_in"), data.get("refresh_expires_in")))


def _only_account(store):
    row = store._conn.execute("SELECT open_id FROM tokens LIMIT 1").fetchone()
    if row is None:
        sys.exit("No tokens stored. Run `exchange` first.")
    return row["open_id"]


def cmd_rotate():
    store = TokenStore(DB)
    open_id = _only_account(store)
    before = store.get(open_id)
    try:
        store.recover(open_id, live_transport)
    except NeedsOperator as exc:
        sys.exit("RECOVERY FAILED -- re-authorization required: %s" % exc)
    store.refresh(open_id, live_transport)
    after = store.get(open_id)
    print("generation %d -> %d" % (before["generation"], after["generation"]))
    print("refresh_token rotated: %s"
          % (before["refresh_token"] != after["refresh_token"]))
    print("  before: %s...%s" % (before["refresh_token"][:8], before["refresh_token"][-6:]))
    print("  after : %s...%s" % (after["refresh_token"][:8], after["refresh_token"][-6:]))
    print("\nRECORD THIS: whether the value changed answers the question the brief "
          "assumed. Run this twice and compare both transitions.")


def cmd_publish(path):
    if not os.path.exists(path):
        sys.exit("No such file: %s" % path)
    store = TokenStore(DB)
    open_id = _only_account(store)
    token = store.preflight(open_id, live_transport)

    # Docs: creator_info MUST be queried before a direct post (UX guidelines).
    info = _post_json(CREATOR_INFO_URL, token, {})
    print("creator_info: %s" % json.dumps(info.get("data", {}), indent=2)[:600])

    size = os.path.getsize(path)
    payload = {
        "post_info": {
            "title": "SPIKE-002 round trip (private)",
            "privacy_level": "SELF_ONLY",   # forced: unaudited clients cannot go public
            "disable_duet": True,
            "disable_stitch": True,
            "disable_comment": True,
            "is_aigc": True,                # REQ-002 -- AI disclosure, always set
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": size,
            "total_chunk_count": 1,
        },
    }
    init = _post_json(INIT_URL, token, payload)
    err = init.get("error", {})
    if err.get("code") not in (None, "ok"):
        sys.exit("init failed: %s" % json.dumps(err, indent=2))

    data = init["data"]
    upload_url = data["upload_url"]
    publish_id = data["publish_id"]
    print("publish_id = %s" % publish_id)

    with open(path, "rb") as fh:
        blob = fh.read()
    req = urllib.request.Request(upload_url, data=blob, method="PUT")
    req.add_header("Content-Type", "video/mp4")
    req.add_header("Content-Length", str(size))
    req.add_header("Content-Range", "bytes 0-%d/%d" % (size - 1, size))
    with urllib.request.urlopen(req) as resp:
        print("upload HTTP %s" % resp.status)

    print("\nNow: python live_tiktok.py status %s" % publish_id)


def cmd_status(publish_id):
    store = TokenStore(DB)
    open_id = _only_account(store)
    token = store.preflight(open_id, live_transport)
    out = _post_json(STATUS_URL, token, {"publish_id": publish_id})
    print(json.dumps(out, indent=2))


COMMANDS = {
    "authorize": (cmd_authorize, 0),
    "exchange": (cmd_exchange, 1),
    "rotate": (cmd_rotate, 0),
    "publish": (cmd_publish, 1),
    "status": (cmd_status, 1),
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    fn, argc = COMMANDS[sys.argv[1]]
    fn(*sys.argv[2:2 + argc])
