"""
Turn a short-lived Meta token into the two stored Instagram research secrets.

WHY A SCRIPT AND NOT INSTRUCTIONS. Setting this up by hand means reading a
numeric account id off a dashboard and pasting a 200-character token into a
terminal. Both are error-prone in ways that fail LATER and confusingly: the
Facebook Page id and the Instagram Business account id are both long numbers
shown near each other, and the wrong one returns an error that reads exactly
like a permissions problem. So this asks the API which is which.

NOTHING SECRET IS EVER PRINTED OR PASSED ON argv. The short-lived token is read
from a hidden prompt, for `ops/store_secret.py`'s reason -- a secret in argv is
in your shell history and visible to any process that can list the process
table. The stored token is written straight into the machine-scoped store and
never shown. What IS printed is the discovery: which Pages the token can
see, which of them have an Instagram account attached, and which one was
chosen.

WHAT IT DOES, in order:

  1. Exchanges the short-lived USER token for a long-lived one (~60 days). A
     Graph Explorer token expires in about an hour, so an exchange is not
     optional -- and the exchange has to happen on the USER token, which is
     the only one `fb_exchange_token` accepts.
  2. Walks `/me/accounts`, reading `access_token` and
     `instagram_business_account` off each Page. That second field is present
     only on a Page with an IG Business or Creator account connected, which is
     exactly `business_discovery`'s precondition -- so its absence is the
     diagnosis rather than a mystery.
  3. Confirms the chosen account can actually run a `business_discovery`
     query, USING THE PAGE TOKEN, against a competitor handle from our own
     database. Everything before this proves the credential EXISTS; only this
     proves it WORKS.
  4. Stores the PAGE token and the IG account id.

THREE TOKENS PASS THROUGH HERE AND ONLY ONE IS STORED, which is the thing most
likely to be got wrong by hand:

  * the SHORT-LIVED USER token you paste -- an input, discarded;
  * the LONG-LIVED USER token -- used only to call `/me/accounts`, discarded;
  * the PAGE token, read off that Page -- THE ONE THAT IS STORED.

`business_discovery` is an edge on an IG Business account, and an IG Business
account is reached through the Page it is connected to, so the Page token is
the credential those calls take. Storing the user token instead would leave a
setup that passes every check here and then fails on the first real ingest.

The Page token is also the better one to keep: a Page token derived from a
LONG-LIVED user token does not carry the user token's ~60-day clock, so this
credential outlives the one it came from.

Run:  python -m ops.discover_instagram_ids
      python -m ops.discover_instagram_ids --dry-run     (discover, store nothing)
"""

from __future__ import annotations

import argparse
import getpass
import sys
from typing import Any

import httpx

from research.instagram_graph import (
    ACCOUNT_ID_ENTRY,
    API_VERSION,
    GRAPH_BASE,
    TOKEN_ENTRY,
)

#: A probe target for step 3. Any public IG BUSINESS account works; this one is
#: a seeded competitor, so a success here is evidence about the query this
#: system will actually make rather than about a well-known account that may be
#: special-cased.
DEFAULT_PROBE = "ginrummystars"


def _scrub(text: str, *secrets: str) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _get(client: httpx.Client, path: str, token: str, **params: Any) -> dict:
    params["access_token"] = token
    response = client.get(f"{GRAPH_BASE}/{path}", params=params)
    body = _scrub(response.text, token)
    if response.status_code != 200:
        raise SystemExit(
            f"Graph API returned HTTP {response.status_code} for /{path}:\n"
            f"  {body[:500]}"
        )
    try:
        return response.json()
    except ValueError:
        raise SystemExit(f"Graph API returned non-JSON for /{path}: {body[:300]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="discover and verify, but store nothing",
    )
    ap.add_argument(
        "--probe",
        default=DEFAULT_PROBE,
        help=f"competitor username to verify business_discovery with "
             f"(default: {DEFAULT_PROBE})",
    )
    args = ap.parse_args()

    print(f"Graph API {API_VERSION}\n")
    print("Paste the SHORT-LIVED user token from the Graph API Explorer.")
    print("It is read hidden and never echoed, logged or passed on argv.\n")
    short_token = getpass.getpass("short-lived token: ").strip()
    if not short_token:
        print("nothing entered; aborting.")
        return 2

    app_id = input("app id: ").strip()
    app_secret = getpass.getpass("app secret (hidden): ").strip()
    if not app_id or not app_secret:
        print("app id and secret are both required for the exchange; aborting.")
        return 2

    with httpx.Client(timeout=30, follow_redirects=True) as client:
        # -- 1. long-lived exchange ------------------------------------------
        print("\n[1/4] exchanging for a long-lived token...")
        exchange = client.get(
            f"{GRAPH_BASE}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": short_token,
            },
        )
        scrubbed = _scrub(exchange.text, short_token, app_secret)
        if exchange.status_code != 200:
            raise SystemExit(
                f"      exchange failed (HTTP {exchange.status_code}):\n"
                f"      {scrubbed[:500]}"
            )
        long_token = (exchange.json() or {}).get("access_token")
        if not long_token:
            raise SystemExit(f"      no access_token in the response: {scrubbed[:300]}")
        expires = (exchange.json() or {}).get("expires_in")
        print(
            f"      ok -- long-lived token acquired"
            + (f", expires in ~{int(expires) // 86400} days" if expires else "")
        )

        # -- 2. pages and their attached IG accounts -------------------------
        print("[2/4] listing Pages this token can see...")
        pages = _get(
            client,
            "me/accounts",
            long_token,
            fields=(
                "id,name,access_token,"
                "instagram_business_account{id,username}"
            ),
        ).get("data") or []

        if not pages:
            raise SystemExit(
                "      this token can see NO Pages. business_discovery is an "
                "edge on an IG Business account reached through a Page, so "
                "there is nothing to query as. Check that the token carries "
                "pages_show_list and that the user administers the Page."
            )

        candidates = []
        for page in pages:
            ig = page.get("instagram_business_account") or {}
            marker = "  <-- has IG" if ig.get("id") else ""
            print(
                f"      page {page.get('id')}  {str(page.get('name'))[:40]:<42}"
                f"{marker}"
            )
            if ig.get("id"):
                candidates.append((page, ig))

        if not candidates:
            raise SystemExit(
                "      no Page has an instagram_business_account attached.\n"
                "      That field appears only when an IG BUSINESS or CREATOR\n"
                "      account is connected to the Page -- which is exactly\n"
                "      what business_discovery requires. Connect one in the\n"
                "      Page settings, or re-authorise with instagram_basic if\n"
                "      the connection exists but the scope is missing."
            )

        if len(candidates) == 1:
            page, ig = candidates[0]
        else:
            print("\n      more than one candidate:")
            for index, (page, ig) in enumerate(candidates, start=1):
                print(f"        {index}) @{ig.get('username')} on {page.get('name')}")
            choice = input("      choose [1]: ").strip() or "1"
            try:
                page, ig = candidates[int(choice) - 1]
            except (ValueError, IndexError):
                raise SystemExit("      not a listed choice; aborting.")

        account_id = str(ig["id"])
        page_token = page.get("access_token")
        if not page_token:
            raise SystemExit(
                "      this Page returned no access_token. business_discovery "
                "is called with a PAGE token, not the user token -- see the "
                "module docstring. The field is missing when the token lacks "
                "pages_show_list, or when the user is not an admin of this "
                "Page."
            )
        print(f"      using @{ig.get('username')} (id {account_id})")
        print(f"      page token derived from Page {page.get('id')}")

        # -- 3. the only step that proves it WORKS ---------------------------
        print(f"[3/4] verifying business_discovery against @{args.probe}...")
        probe = client.get(
            f"{GRAPH_BASE}/{account_id}",
            params={
                "fields": (
                    f"business_discovery.username({args.probe})"
                    f"{{followers_count,media.limit(1){{permalink,like_count}}}}"
                ),
                "access_token": page_token,
            },
        )
        probe_body = _scrub(
            probe.text, page_token, long_token, short_token, app_secret
        )
        if probe.status_code != 200:
            raise SystemExit(
                f"      business_discovery FAILED (HTTP {probe.status_code}):\n"
                f"      {probe_body[:500]}\n\n"
                f"      The credential exists but does not work, which is the\n"
                f"      state worth catching here rather than at 3am. Common\n"
                f"      causes: the app lacks instagram_basic, the account is\n"
                f"      Personal rather than Business/Creator, or @{args.probe}\n"
                f"      is itself not a business account (try --probe with a\n"
                f"      handle you know is one)."
            )
        discovered = (probe.json() or {}).get("business_discovery") or {}
        media = ((discovered.get("media") or {}).get("data") or [])
        print(
            f"      ok -- @{args.probe}: "
            f"{discovered.get('followers_count')} followers, "
            f"{len(media)} media returned"
        )

    # -- 4. store ------------------------------------------------------------
    if args.dry_run:
        print("\n[4/4] --dry-run: nothing stored.")
        print(f"      would store {TOKEN_ENTRY} and {ACCOUNT_ID_ENTRY}"
              f" (= {account_id})")
        return 0

    from ops.secrets import set_secret

    print("[4/4] storing...")
    set_secret(TOKEN_ENTRY, page_token)
    set_secret(ACCOUNT_ID_ENTRY, account_id)
    print(f"      {TOKEN_ENTRY}: stored (not shown)")
    print(f"      {ACCOUNT_ID_ENTRY}: {account_id}")
    print("\nVerify with:  python -m ops.store_secret --list")
    print("Then:         python -m pytest tests/test_instagram_graph.py -q")
    print(
        "\nThe long-lived token expires in about 60 days. `--list` will still "
        "say SET when it does -- only the live test can tell you it still "
        "works."
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
