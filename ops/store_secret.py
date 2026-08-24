"""
Store and inspect secrets in Windows Credential Manager (DPAPI) via keyring.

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

DPAPI scoping (the trap this project already planned around): secrets are
encrypted against the Windows account that stored them. The NSSM service must
therefore run as that same account, or it will start cleanly and then fail to
authenticate at 3am. `ops/install_service.ps1` sets ObjectName accordingly, and
`ops/verify_service_secret.py` is the canary that proves the SERVICE context --
not the interactive one -- can actually read a secret.
"""

import argparse
import getpass
import sys

try:
    import keyring
except ImportError:
    sys.exit(
        "keyring is not installed.\n"
        "Run:  .venv\\Scripts\\python.exe -m pip install keyring"
    )

SERVICE = "media-system"

# Secrets the system expects. Listed so --list can show what is still missing
# rather than only what happens to be present.
KNOWN = {
    "supabase_db_url": (
        "Supabase SESSION POOLER connection URI, port 5432. "
        "NOT the Direct Connection (IPv6-only, unreachable from this machine) "
        "and NOT the Transaction Pooler (breaks prepared statements and "
        "advisory locks, which the outbox and reaper depend on)."
    ),
    "supabase_service_key": "Supabase service_role key.",
    "telegram_bot_token": "Telegram bot token from @BotFather (plan 01-06).",
    "telegram_chat_id": "Telegram chat id to page (plan 01-06).",
}


def _backend_ok():
    kr = keyring.get_keyring()
    name = type(kr).__name__
    if "WinVault" not in name and "Windows" not in name:
        print(
            "WARNING: keyring backend is %s, not Windows Credential Manager.\n"
            "         Secrets may not be encrypted at rest as D-22 assumes." % name,
            file=sys.stderr,
        )
    return name


def cmd_list():
    print("backend: %s" % _backend_ok())
    print("service: %s\n" % SERVICE)
    width = max(len(k) for k in KNOWN)
    missing = 0
    for name, desc in KNOWN.items():
        present = keyring.get_password(SERVICE, name) is not None
        if not present:
            missing += 1
        print("  [%s] %-*s  %s" % ("SET" if present else "   ", width, name,
                                   "" if present else "MISSING"))
    print()
    for name, desc in KNOWN.items():
        if keyring.get_password(SERVICE, name) is None:
            print("%s:\n    %s\n" % (name, desc))
    print("%d of %d set." % (len(KNOWN) - missing, len(KNOWN)))
    print("Values are never printed by this tool. Use --check to verify one is readable.")
    return 0


def cmd_check(name):
    value = keyring.get_password(SERVICE, name)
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
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        print("Not stored: %s" % name)
        return 1
    print("Deleted %s" % name)
    return 0


def cmd_store(name):
    _backend_ok()
    if name in KNOWN:
        print("%s\n" % KNOWN[name])
    if keyring.get_password(SERVICE, name) is not None:
        reply = input("%s is already stored. Overwrite? [y/N] " % name)
        if reply.strip().lower() not in ("y", "yes"):
            print("Unchanged.")
            return 0
    value = getpass.getpass("Value for %s (input hidden): " % name)
    if not value.strip():
        print("Empty value, nothing stored.")
        return 1
    keyring.set_password(SERVICE, name, value.strip())
    print("Stored %s in Windows Credential Manager." % name)
    return cmd_check(name)


def main():
    ap = argparse.ArgumentParser(
        description="Store secrets in Windows Credential Manager. "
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
