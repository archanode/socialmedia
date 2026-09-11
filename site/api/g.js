// The per-post redirector: /g/<post-uuid> -> the right app store (D-70).
//
// WHY THIS EXISTS
// ---------------
// The north-star metric had no sensor. Measured 2026-09-10 against the live
// Singular account: over 180 days every attributed row is paid Facebook, the
// organic bio link produced 3 tracker clicks in 90 days, and `creative_id` is
// populated by ad networks rather than by a parameter on a link. Appending a
// per-post parameter to that link decorates something that attributes nothing,
// and Stage 6 would read an honest zero for every post forever -- which is
// indistinguishable from content that never works.
//
// Singular's Dynamic Short Links were considered and rejected on 2026-09-11
// against their own docs: "once created, short links remain active for 30
// days". A social post is evergreen; every post older than a month would carry
// a dead call to action.
//
// THE OPEN-REDIRECT RULE, which is the only security property that matters here
// ---------------------------------------------------------------------------
// The destination is chosen from a FIXED table in this file. Nothing about the
// request -- not a query parameter, not a header, not the path -- can influence
// WHERE we send somebody. The uuid selects only what we RECORD. A redirector
// that takes its target from the request is an open redirect, and an open
// redirect on a domain that also serves our OAuth callback is a phishing
// primitive pointed at our own users.
//
// DEGRADE TOWARD THE HUMAN
// ------------------------
// Every failure path still redirects. If the uuid is malformed, if logging
// fails, if the environment is not configured -- the person still reaches the
// store. Analytics must never stand between a click and the thing it was for.
// The failures are surfaced in the function log instead, where they cost
// nobody a session.

const STORE = {
  // Fixed destinations. `config/assets/ginrummysuper.yaml::store_ids`.
  android:
    "https://play.google.com/store/apps/details?id=com.zarzilla.GinRummy",
  ios: "https://apps.apple.com/app/id1485220209",
};

// Where a request that is neither iOS nor Android goes. A desktop visitor is
// a real visitor -- most of them are the operator checking a link, or somebody
// on a laptop who will install later -- so they get the Play listing, which
// renders fine on desktop, rather than an error.
const FALLBACK = STORE.android;

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function destinationFor(userAgent) {
  const ua = String(userAgent || "").toLowerCase();
  // iOS first: an iPad user agent can contain "mac", and iPadOS reports as a
  // Mac in desktop mode, so the more specific test has to run first.
  if (/iphone|ipad|ipod/.test(ua)) return "ios";
  if (/android/.test(ua)) return "android";
  return "unknown";
}

// Coarse family only. No IP, no full user agent, no cookie, no device id --
// this is a first-party click counter, and collecting less is what keeps it
// from being a tracker.
function userAgentFamily(userAgent) {
  const ua = String(userAgent || "").toLowerCase();
  if (/bot|crawler|spider|preview|facebookexternalhit|slackbot/.test(ua)) {
    // Link unfurlers hit every URL a caption contains, usually within seconds
    // of publishing. Recorded as what they are so a post's click count is not
    // quietly inflated by Meta fetching its own preview.
    return "bot";
  }
  if (/iphone|ipad|ipod/.test(ua)) return "ios";
  if (/android/.test(ua)) return "android";
  if (/windows|macintosh|linux/.test(ua)) return "desktop";
  return "other";
}

async function recordClick({ postUuid, destination, userAgentFamily: family, refererHost }) {
  const url = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !key) {
    // NAMED, not silent. An unconfigured redirector still works as a
    // redirector, and the absence of rows would otherwise read as "nobody
    // clicked" -- the one misreading this whole table exists to prevent.
    console.warn("link_clicks: SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY unset; click not recorded");
    return;
  }
  const response = await fetch(`${url}/rest/v1/link_clicks`, {
    method: "POST",
    headers: {
      apikey: key,
      Authorization: `Bearer ${key}`,
      "Content-Type": "application/json",
      Prefer: "return=minimal",
    },
    body: JSON.stringify({
      post_uuid: postUuid,
      destination,
      user_agent_family: family,
      referer_host: refererHost,
    }),
  });
  if (!response.ok) {
    console.warn(
      `link_clicks: insert failed ${response.status} ${await response.text()}`
    );
  }
}

export default async function handler(request, response) {
  const uuid = String(request.query.uuid || "").trim();
  const userAgent = request.headers["user-agent"];
  const destination = destinationFor(userAgent);
  const target = destination === "unknown" ? FALLBACK : STORE[destination];

  let refererHost = null;
  try {
    const referer = request.headers["referer"];
    if (referer) refererHost = new URL(referer).host;
  } catch {
    // A malformed Referer is a fact about the caller, not an error of ours.
    refererHost = null;
  }

  if (UUID_RE.test(uuid)) {
    try {
      // AWAITED, not fire-and-forget. A serverless function can be frozen the
      // instant it responds, so an unawaited insert is a click that is
      // sometimes recorded and sometimes not -- and a counter that drops rows
      // unpredictably is worse than one that does not exist, because it still
      // produces a number.
      await recordClick({
        postUuid: uuid,
        destination,
        userAgentFamily: userAgentFamily(userAgent),
        refererHost,
      });
    } catch (error) {
      console.warn(`link_clicks: ${error}`);
    }
  } else {
    // Somebody typed, truncated or fuzzed the path. They still get the app.
    console.warn(`link_clicks: ignoring non-uuid path segment ${JSON.stringify(uuid).slice(0, 80)}`);
  }

  // 302, not 301: a permanent redirect is cached by the browser and by every
  // intermediary, so the SECOND click from the same person would never reach
  // this function and would never be counted.
  response.setHeader("Cache-Control", "no-store, max-age=0");
  response.redirect(302, target);
}
