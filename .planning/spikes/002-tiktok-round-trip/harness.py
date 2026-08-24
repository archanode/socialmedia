"""
SPIKE-002 interactive harness.

    python harness.py     ->  http://127.0.0.1:8402

Drive the refresh cycle by hand and watch what the token store knows after each
crash. The point is to *see* the difference between "we lost the token" and "we
lost the token and we know it".

Pure stdlib: http.server + sqlite3. No pip install.
"""

import http.server
import json
import os
import socketserver
import tempfile
import urllib.parse

from mock_tiktok import MockTikTokOAuth
from token_store import (
    CrashInjected,
    NeedsOperator,
    RefreshFailed,
    TokenStore,
    fresh_store,
)

PORT = 8402
DB = os.path.join(tempfile.gettempdir(), "spike002_harness.db")
ACCT = "acct"

STATE = {"store": None, "tt": None}


def reset(rotate="always", invalidate_old=True):
    if STATE["store"] is not None:
        try:
            STATE["store"].close()
        except Exception:
            pass
    tt = MockTikTokOAuth(rotate=rotate, invalidate_old=invalidate_old)
    store = fresh_store(DB)
    store.seed(ACCT, tt.initial_payload())
    STATE["store"] = store
    STATE["tt"] = tt
    return "Reset. rotate=%s, invalidate_old=%s" % (rotate, invalidate_old)


def snapshot():
    store, tt = STATE["store"], STATE["tt"]
    tok = store.get(ACCT) or {}
    marker = store.inflight(ACCT)
    return {
        "tokens": {
            "access_token": tok.get("access_token"),
            "refresh_token": tok.get("refresh_token"),
            "generation": tok.get("generation"),
        },
        "inflight": marker,
        "held_token_dead_on_server": (
            tt.is_dead(tok["refresh_token"]) if tok.get("refresh_token") else None
        ),
        "server_calls": len(tt.calls),
        "events": store.events()[-40:],
        "config": {"rotate": tt.rotate, "invalidate_old": tt.invalidate_old},
    }


def do_action(action):
    store, tt = STATE["store"], STATE["tt"]
    try:
        if action == "refresh":
            store.refresh(ACCT, tt.transport)
            return "OK", "Refresh completed and persisted."
        if action in ("crash_after_marker", "crash_after_post", "crash_before_commit"):
            crash_at = {
                "crash_after_marker": "after_marker",
                "crash_after_post": "after_post",
                "crash_before_commit": "before_commit",
            }[action]
            try:
                store.refresh(ACCT, tt.transport, crash_at=crash_at)
            except CrashInjected as exc:
                # Simulate a real restart: drop the handle, reopen from disk.
                store.close()
                STATE["store"] = TokenStore(DB)
                return "CRASH", "Process died: %s  (store reopened from disk)" % exc
            return "OK", "No crash fired?"
        if action == "network_fail":
            def flaky(_t):
                raise RuntimeError("connection reset by peer")
            try:
                store.refresh(ACCT, flaky)
            except RefreshFailed as exc:
                store.close()
                STATE["store"] = TokenStore(DB)
                return "CRASH", "POST failed: %s  (outcome on TikTok unknown)" % exc
            return "OK", "unexpected"
        if action == "recover":
            res = store.recover(ACCT, tt.transport)
            return "OK", "recover(): %s" % res["status"]
        if action == "preflight":
            token = store.preflight(ACCT, tt.transport)
            return "OK", "preflight() handed out %s" % token
    except NeedsOperator as exc:
        return "PAGE", "OPERATOR PAGED: %s" % exc
    except Exception as exc:
        return "ERR", "%s: %s" % (type(exc).__name__, exc)
    return "ERR", "unknown action %s" % action


PAGE = """<!doctype html>
<meta charset="utf-8"><title>SPIKE-002 token rotation</title>
<style>
 body{font:14px/1.5 ui-monospace,Consolas,monospace;margin:0;padding:24px;
      background:#0f1115;color:#d7dae0;max-width:1100px}
 h1{font-size:17px;margin:0 0 4px} h2{font-size:13px;margin:22px 0 8px;color:#8b93a3;
      text-transform:uppercase;letter-spacing:.08em}
 p.sub{margin:0 0 20px;color:#8b93a3}
 button{font:inherit;background:#1c2029;color:#d7dae0;border:1px solid #2f3542;
      padding:7px 11px;margin:0 6px 6px 0;border-radius:5px;cursor:pointer}
 button:hover{background:#252b36;border-color:#3d4557}
 button.danger{border-color:#7a3b3b;color:#ffb4b4}
 button.good{border-color:#3b6b4a;color:#a9e5bd}
 .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
 .card{background:#151922;border:1px solid #232936;border-radius:7px;padding:12px 14px}
 .k{color:#8b93a3;display:inline-block;min-width:190px}
 .v{color:#e8eaf0} .dead{color:#ff8f8f;font-weight:bold} .live{color:#a9e5bd}
 .warn{color:#ffcf8f;font-weight:bold}
 #msg{padding:9px 12px;border-radius:5px;margin:14px 0;border:1px solid #2f3542;
      background:#171c25}
 pre{margin:0;white-space:pre-wrap;font-size:12.5px;color:#a8b0c0;
      max-height:280px;overflow:auto}
 code{color:#8fc7ff}
</style>
<h1>SPIKE-002 &mdash; TikTok refresh-token rotation under crash</h1>
<p class="sub">Every button kills the process at a different point, then reopens the
store from disk. Watch <code>inflight</code> and <code>held token dead on server</code>.</p>

<h2>Setup</h2>
<button onclick="go('reset_pessimistic')">Reset &mdash; TikTok rotates &amp; kills old token (pessimistic)</button>
<button onclick="go('reset_optimistic')">Reset &mdash; rotates, old token stays alive (optimistic)</button>
<button onclick="go('reset_norotate')">Reset &mdash; never rotates</button>

<h2>Normal operation</h2>
<button class="good" onclick="go('refresh')">refresh()</button>
<button class="good" onclick="go('preflight')">preflight()</button>

<h2>Crash injection</h2>
<button class="danger" onclick="go('crash_after_marker')">Crash after intent, before POST</button>
<button class="danger" onclick="go('crash_after_post')">Crash after POST, before persist &nbsp;&larr; the dangerous one</button>
<button class="danger" onclick="go('crash_before_commit')">Crash inside the transaction</button>
<button class="danger" onclick="go('network_fail')">Network reset mid-POST</button>

<h2>Startup recovery</h2>
<button onclick="go('recover')">recover()</button>

<div id="msg">Ready.</div>

<div class="grid">
 <div class="card"><h2 style="margin-top:0">Token store</h2><div id="tokens"></div></div>
 <div class="card"><h2 style="margin-top:0">In-flight marker</h2><div id="inflight"></div></div>
</div>

<h2>Event log</h2>
<div class="card"><pre id="events"></pre></div>

<script>
async function go(action){
  const r = await fetch('/act?a='+action);
  const d = await r.json();
  const m = document.getElementById('msg');
  m.textContent = d.status + ' -- ' + d.message;
  m.style.borderColor = d.status==='PAGE' ? '#7a3b3b'
                      : d.status==='CRASH' ? '#7a6a3b' : '#3b6b4a';
  render(d.snapshot);
}
function row(k,v,cls){return '<div><span class="k">'+k+'</span><span class="v '+(cls||'')+'">'+v+'</span></div>';}
function render(s){
  let t = row('access_token', s.tokens.access_token);
  t += row('refresh_token', s.tokens.refresh_token);
  t += row('generation', s.tokens.generation);
  t += row('held token dead on server',
        s.held_token_dead_on_server ? 'YES -- locked out' : 'no',
        s.held_token_dead_on_server ? 'dead' : 'live');
  t += row('POSTs TikTok received', s.server_calls);
  t += row('mock config', 'rotate='+s.config.rotate+', invalidate_old='+s.config.invalidate_old);
  document.getElementById('tokens').innerHTML = t;

  document.getElementById('inflight').innerHTML = s.inflight
    ? row('attempt_id', s.inflight.attempt_id)
      + row('spent_refresh', s.inflight.spent_refresh)
      + row('generation at start', s.inflight.generation)
      + '<div class="warn">MARKER SET &mdash; a refresh may have completed on '
      + 'TikTok that we never recorded. This is the state that makes the outage '
      + 'loud instead of silent.</div>'
    : '<div class="live">clean &mdash; no refresh in flight</div>';

  document.getElementById('events').textContent =
    s.events.map(e => e.category.padEnd(22) + JSON.stringify(e.detail)).join('\\n');
}
go('noop');
</script>
"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/act":
            action = urllib.parse.parse_qs(parsed.query).get("a", ["noop"])[0]
            if action == "reset_pessimistic":
                status, message = "OK", reset("always", True)
            elif action == "reset_optimistic":
                status, message = "OK", reset("always", False)
            elif action == "reset_norotate":
                status, message = "OK", reset("never", False)
            elif action == "noop":
                status, message = "OK", "Ready."
            else:
                status, message = do_action(action)
            body = json.dumps(
                {"status": status, "message": message, "snapshot": snapshot()}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)


if __name__ == "__main__":
    reset()
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), Handler) as httpd:
        print("SPIKE-002 harness -> http://127.0.0.1:%d   (ctrl-c to stop)" % PORT)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")
