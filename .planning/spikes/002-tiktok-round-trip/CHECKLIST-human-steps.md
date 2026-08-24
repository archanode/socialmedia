# SPIKE-002 half B — steps only you can do

Half A (transactional refresh persistence) is done and passing. Half B needs a TikTok
developer account and a browser consent, which I cannot do on your behalf. This is the
list, in order, with the gotchas found during research already flagged.

## 1. Register the developer app

<https://developers.tiktok.com/> → create an app.

Request scopes: `user.info.basic`, `video.publish`, `video.upload`.

You get a **client key** and **client secret**.

## 2. The redirect URI is the first real constraint

This one bites immediately, so deal with it before anything else. TikTok's registration
rules for redirect URIs:

| Rule | Consequence |
|---|---|
| Must begin with `https` | **`http://localhost:8080/callback` is rejected.** No local callback. |
| Must be absolute | No relative paths |
| Must be static | No query parameters in the registered value |
| No fragment (`#`) | — |
| Max 512 characters, max 10 per app | Fine at our scale |

So you need an HTTPS endpoint before you can complete OAuth even once. Two options:

- **Use the public site REQ-032 already requires.** You need a domain with a linked
  Privacy Policy and Terms of Service for the audit regardless. Adding a `/callback`
  path that echoes the `code` query parameter to the screen is a few lines. This kills
  two birds and is what I'd do.
- **An HTTPS tunnel** (Cloudflare Tunnel, ngrok) pointed at a local listener. Faster to
  set up, but the URL changes on restart and you only get 10 registered slots, so you
  will burn them. Fine for one-off spike use, wrong for anything durable.

Register the chosen URI on the app.

## 3. Set the environment

```
set TIKTOK_CLIENT_KEY=<from step 1>
set TIKTOK_CLIENT_SECRET=<from step 1>
set TIKTOK_REDIRECT_URI=<from step 2>
```

For the real build these move to `keyring` → Windows Credential Manager (Brief §B4).
Environment variables are spike-only.

## 4. Run the round trip

```
python live_tiktok.py authorize            # prints the consent URL
                                           # open it, approve, copy the `code` param
python live_tiktok.py exchange <code>
python live_tiktok.py rotate               # rotation #1
python live_tiktok.py rotate               # rotation #2
python live_tiktok.py publish sample.mp4   # SELF_ONLY direct post
python live_tiktok.py status <publish_id>
```

You need a small `sample.mp4` — 9:16, a few seconds, anything. It posts privately.

## 5. The one number to write down

`rotate` prints whether `refresh_token` actually changed. **Record the answer for both
rotations**, because it settles a question the brief got wrong and the docs leave half
open:

- If it changed both times → TikTok rotates on every refresh, as the brief assumed.
- If it changed once or never → rotation is conditional, matching the docs' "may be
  different" wording.

Then, separately and only if you're willing to risk the account's token: try
`live_tiktok.py rotate` twice **without** letting the store persist in between (kill it
mid-run) to see whether the *old* token still works. That answers whether rotation
invalidates the predecessor — the genuinely undocumented part. The token store already
handles both answers, so this is confirmation, not a dependency. Don't do it on an
account you care about.

## 6. What stays blocked after this

Public posting. Unaudited clients are restricted to private viewing mode, full stop.
That is the audit (REQ-032), and it is the 3–6 week item.
