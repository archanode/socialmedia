"""
Store and inspect secrets in the machine-scoped DPAPI store.

This is the D-22 secrets layer. Secrets NEVER live in the repo, in .planning/,
in .env files, or anywhere an agent can read them (REQ-008's sibling concern).

    python ops/store_secret.py --list
    python ops/store_secret.py supabase_db_url        # prompts, input hidden
    python ops/store_secret.py --check supabase_db_url
    python ops/store_secret.py --delete some_key

The value is ALWAYS read from a hidden prompt, never from argv. Passing a secret
as a command-line argument would put it in your shell history and make it visible
to any process that can list the process table -- which is the whole thing this
module exists to prevent.

SCOPE (amended 2026-08-24). This originally used `keyring` -> Windows Credential
Manager, which is DPAPI in USER scope: only the account that stored a secret can
read it. That forced the service to run as the operator's account, which needs a
service-usable password -- and this machine is Windows Hello-only
(`DevicePasswordLessBuildVersion = 2`), so no such password exists. The service
logon failed with "user name or password is incorrect" twice before the cause was
found.

The store is now MACHINE-scoped, so the service runs as LocalSystem with no
password in its configuration at all. The reasoning, the security trade-off, and
the conditions that would make it the wrong choice are documented in
`ops/secrets.py` -- read that before changing anything here.
"""

import argparse
import getpass
import pathlib
import sys

# Running this as a SCRIPT (`python ops/store_secret.py`) puts `ops/` on sys.path
# rather than the repo root, so `from ops.secrets import ...` would fail with
# ModuleNotFoundError. Running it as a MODULE (`python -m ops.store_secret`)
# works without this. Both invocations are supported deliberately: the script
# form is what the setup instructions tell an operator to type, and a setup tool
# that only works when invoked the less obvious way is a tool that gets
# abandoned at the first error message.
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ops.secrets import (  # noqa: E402  (import follows the sys.path bootstrap)
    SERVICE,
    delete_secret,
    get_secret,
    list_secret_names,
    set_secret,
    store_location,
)

# Secrets the system expects. Listed so --list can show what is still missing
# rather than only what happens to be present.
KNOWN = {
    "supabase_db_url": (
        "Supabase SESSION POOLER connection URI, port 5432. "
        "NOT the Direct Connection (IPv6-only, unreachable from this machine) "
        "and NOT the Transaction Pooler (breaks prepared statements and "
        "advisory locks, which the outbox and reaper depend on)."
    ),
    "supabase_db_url_test": (
        "Session Pooler URI of a SEPARATE Supabase project -- the one the test "
        "suite owns and the one a backup is restore-verified into "
        "(ops/backup.py's restore_scratch schema). It must NOT resolve to the "
        "same database as supabase_db_url: both callers destroy what they point "
        "at (the suite TRUNCATEs REQ-001's anti-double-post ledger, the restore "
        "DROPs a schema before rebuilding it), and db.client."
        "assert_entry_is_not_production refuses if the two resolve alike. "
        "Reported MISSING here is the honest state on a machine that has not "
        "provisioned one: `-m ops.backup --verify-restore` cannot run without "
        "it, and a backup nobody has restored is an unverified belief about one."
    ),
    "supabase_url": (
        "Supabase project API URL, https://<ref>.supabase.co -- the STORAGE "
        "endpoint (D-34). NOT the database path: supabase_db_url above is the "
        "Session Pooler URI and the two are not interchangeable. Assets are "
        "published from a public bucket here because Zernio's Instagram docs "
        "require media URLs be publicly accessible with no authentication."
    ),
    "supabase_service_key": (
        "Supabase service_role key. Also the STORAGE WRITE credential (D-34) -- "
        "it carries BYPASSRLS, so it is the one secret whose leak reads every "
        "table with no policy evaluated. Never in a repo, an .env or a log."
    ),
    "zernio_api_key": (
        "Zernio bridge API key (D-30). ONE key covers every connected account; "
        "the per-account Zernio accountId is NOT a secret and lives in "
        "accounts.credential_ref. Fetch at call time, never in a constructor."
    ),
    "soundza_api_key": (
        "Soundza REST API key (2026-11-21), free at soundza.com/developers/keys. "
        "Read only by ops/audio_library.py when filling the music/SFX library "
        "(downloads and generation); searching works without it. Never used "
        "at render time."
    ),
    "tiktok_client_key": (
        "TikTok developer app client key (REQ-015/REQ-032 direct-OAuth track, "
        "plans 02-02/02-06). Separate from the Zernio bridge -- publishing does "
        "NOT need it (D-29), and threading it through the bridge path is an "
        "anti-pattern 02-RESEARCH names explicitly."
    ),
    "tiktok_client_secret": (
        "TikTok developer app client secret (plans 02-02/02-06). The token "
        "endpoint's RESPONSE BODY also contains secrets, so any exception raised "
        "around it must be scrubbed the way notify/telegram.py scrubs its own."
    ),
    "telegram_bot_token": "Telegram bot token from @BotFather (plan 01-06).",
    "telegram_chat_id": "Telegram chat id to page (plan 01-06).",
    "youtube_api_key": (
        "YouTube Data API v3 key, restricted to that API (plan 04-05). Create "
        "it in the Google Cloud Console under APIs & Services -> Credentials. "
        "NOT YET CREATED, and `--list` reporting this MISSING is the honest "
        "state: the live YouTube path is UNVERIFIED until it is stored, and "
        "tests/test_youtube.py's live check SKIPS with a reason naming this "
        "entry rather than passing by absence. Nothing changes in the code when "
        "it appears. The key is injected as an `X-goog-api-key` REQUEST HEADER, "
        "never as a query parameter -- google-api-python-client's own "
        "`developerKey=` route puts it in the URL, where it lands in HttpError "
        "reprs and in a DEBUG log line on every successful call (measured)."
    ),
    "instagram_graph_token": (
        "Instagram Graph API access token for COMPETITOR READS via "
        "business_discovery (research/instagram_graph.py). Needs "
        "instagram_basic + pages_show_list on an app with the Instagram "
        "product and Facebook Login for Business. This is a READ-ONLY "
        "research credential and is NOT the publishing path -- publishing "
        "goes through Zernio (D-29), and the two must not be merged: a token "
        "that can post is a token whose leak posts. A Page token derived from "
        "a long-lived user token outlives that user token's ~60-day clock, but "
        "is still revocable by a password change or a permissions edit; "
        "`--check` tells you it is present, not that it is still valid, and "
        "only the live test in tests/test_instagram_graph.py can say that. "
        "PER-ASSET VARIANTS: this entry with a `__<asset-slug>` suffix "
        "overrides it for that asset. One credential normally serves the whole "
        "portfolio -- business_discovery returns the same public numbers about "
        "a target whoever asks -- so reach for a suffixed pair only when assets "
        "sit under different Meta apps or Business portfolios, or when one "
        "asset deserves its own rate-limit budget."
    ),
    "instagram_business_account_id": (
        "The numeric IG Business account id the business_discovery query is "
        "made AS -- an edge on our own account, not a global lookup, which is "
        "why it is required alongside the token. NOT the @handle and not the "
        "Facebook Page id. `ops/discover_instagram_ids.py` finds it from a "
        "token rather than having anyone read it off a dashboard."
    ),
    "research_proxy_url": (
        "Residential proxy URL for the SCRAPER worker, with credentials -- "
        "http://user:pass@host:port (REQ-013 clause 1, plan 04-03). NOT YET "
        "PURCHASED, and `--list` reporting this MISSING is the honest state: "
        "REQ-013 is PARTIAL until it is set. The orchestrator reads it and "
        "passes it to the worker in the job spec on STDIN -- never on argv, "
        "which every process on the machine can read, and never in the child's "
        "environment. Until it is stored, worker_scraper/proxy.py refuses to "
        "open a browser session at all rather than scraping from the home IP "
        "the publishing identity posts from."
    ),
}


def _backend_ok():
    return "machine-scoped DPAPI at %s" % store_location()


def cmd_list():
    print("store: %s" % _backend_ok())
    print("service: %s\n" % SERVICE)
    width = max(len(k) for k in KNOWN)
    missing = 0
    for name, desc in KNOWN.items():
        present = get_secret(name) is not None
        if not present:
            missing += 1
        print("  [%s] %-*s  %s" % ("SET" if present else "   ", width, name,
                                   "" if present else "MISSING"))
    print()
    for name, desc in KNOWN.items():
        if get_secret(name) is None:
            print("%s:\n    %s\n" % (name, desc))
    print("%d of %d set." % (len(KNOWN) - missing, len(KNOWN)))
    print("Values are never printed by this tool. Use --check to verify one is readable.")
    return 0


def cmd_check(name):
    value = get_secret(name)
    if value is None:
        print("MISSING: %s is not stored." % name)
        return 1
    # Never print the value. Show only enough to confirm it is the right one.
    print("OK: %s is stored (%d chars, ends ...%s)" % (name, len(value), value[-4:]))
    if name == "supabase_db_url":
        if ":6543" in value:
            print(
                "\nWARNING: this looks like the TRANSACTION pooler (port 6543).\n"
                "         The outbox primitive needs the SESSION pooler (port 5432) --\n"
                "         the transaction pooler breaks prepared statements and advisory locks."
            )
        elif ":5432" not in value:
            print("\nWARNING: no port 5432 found. Confirm this is the Session Pooler URI.")
    return 0


def cmd_delete(name):
    if not delete_secret(name):
        print("Not stored: %s" % name)
        return 1
    print("Deleted %s" % name)
    return 0


def cmd_store(name):
    _backend_ok()
    if name in KNOWN:
        print("%s\n" % KNOWN[name])
    if get_secret(name) is not None:
        reply = input("%s is already stored. Overwrite? [y/N] " % name)
        if reply.strip().lower() not in ("y", "yes"):
            print("Unchanged.")
            return 0
    value = getpass.getpass("Value for %s (input hidden): " % name)
    if not value.strip():
        print("Empty value, nothing stored.")
        return 1
    set_secret(name, value.strip())
    print("Stored %s in the machine-scoped store." % name)
    return cmd_check(name)


def main():
    ap = argparse.ArgumentParser(
        description="Store secrets in the machine-scoped DPAPI store. "
                    "Values are entered at a hidden prompt, never via argv."
    )
    ap.add_argument("name", nargs="?", help="secret name to store")
    ap.add_argument("--list", action="store_true", help="show which secrets are set")
    ap.add_argument("--check", metavar="NAME", help="verify a secret is readable")
    ap.add_argument("--delete", metavar="NAME", help="remove a secret")
    args = ap.parse_args()

    if args.list:
        return cmd_list()
    if args.check:
        return cmd_check(args.check)
    if args.delete:
        return cmd_delete(args.delete)
    if args.name:
        return cmd_store(args.name)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
