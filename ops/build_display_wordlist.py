"""
Rebuild `config/dictionaries/common-en.txt` -- the words a story may DISPLAY.

    .venv/Scripts/python.exe -m ops.build_display_wordlist

KEPT RATHER THAN RUN ONCE AND DELETED. The output is a 5,900-line file with no
way to tell, from reading it, which of its exclusions were deliberate. This is
the account of that: change a rule here, re-run, and the header the file carries
updates itself with the new counts.

SOURCE: google-10000-english, the no-swears variant of the Google Trillion Word
Corpus frequency ranking, fetched 2026-09-27 to a temp file. Not vendored -- a
frequency ranking is somebody else's data with its own provenance, and this repo
already vendors the one word list it is entitled to (ENABLE1).

WHY A SECOND WORD LIST EXISTS AT ALL: `letter_sets` uses ENABLE1 to decide what
a player COULD have made, which is right for a count and wrong for a poster.
See `generation.story_concepts.DISPLAY_WORDLIST`.
"""
import os
import pathlib
import re
import sys

#: The repo root, derived rather than hard-coded, so this runs from anywhere.
PROJECT = pathlib.Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import yaml

SOURCE = pathlib.Path(os.environ.get("TEMP") or "/tmp") / "g10k.txt"
OUT = PROJECT / "config" / "dictionaries" / "common-en.txt"
ENABLE1 = PROJECT / "config" / "dictionaries" / "enable1.txt"
BLOCKLIST = PROJECT / "config" / "dictionaries" / "blocklist-en.txt"

MIN_LEN, MAX_LEN = 3, 8

frequency = [
    w.strip().lower()
    for w in SOURCE.read_text(encoding="utf-8").splitlines()
    if w.strip()
]
valid = {w.strip().lower() for w in ENABLE1.read_text(encoding="utf-8").splitlines()}
blocked = {
    w.strip().lower()
    for w in BLOCKLIST.read_text(encoding="utf-8").splitlines()
    if w.strip() and not w.startswith("#")
}

record = yaml.safe_load(
    (PROJECT / "config" / "assets" / "word-match.yaml").read_text(encoding="utf-8")
)
# THE PHRASES HAVE TO BE BROKEN INTO WORDS, and the first version did not.
# The record bans "win real money" and "cash prize" as PHRASES; squashing them
# to `winrealmoney` and `cashprize` let the bare words WIN, PRIZE and CASH
# through -- and a tile row reading WIN is precisely the appearance of
# real-world value `never_say.real_world_value` exists to prevent. A poster
# shows one word at a time, so the ban has to apply one word at a time.
NEUTRAL = {
    "real", "for", "the", "and", "you", "your", "with", "from", "that", "this",
    "get", "got", "can", "all", "out", "off", "app", "play", "game", "games",
    "free", "new", "now", "one", "per", "top", "big", "best", "more", "most",
}

banned = set()
raw: list[str] = []
for group in (record.get("never_say") or {}).values():
    if isinstance(group, dict):
        raw.extend(str(t).lower() for t in group.get("terms") or [])
for key in ("never_say", "blocked_terms", "must_not_say"):
    raw.extend(
        str(t).lower()
        for t in (record.get("gambling_positioning") or {}).get(key) or []
    )
for term in raw:
    cleaned = re.sub(r"[^a-z ]", " ", term)
    banned.add(cleaned.replace(" ", ""))
    for part in cleaned.split():
        # A component word is banned unless it is plainly neutral on its own.
        # Erring toward removal is cheap here -- 5,968 words is far more than
        # these concepts need -- and erring the other way puts a value claim on
        # a poster.
        if len(part) >= 3 and part not in NEUTRAL:
            banned.add(part)
# THE RULE, NOT ONLY ITS EXAMPLES. `never_say.real_world_value` bans creating
# "the appearance of a prize of real-world value"; its `terms` list is a set of
# EXAMPLES of that, written as advertising phrases. A single tile row is not a
# phrase, so the inflections and near-synonyms have to be named too -- `winner`
# and `reward` survived the phrase split and are exactly what the rule is about.
#
# Kept short and obvious on purpose. This is the one place in the build where
# judgement is applied rather than a record read, so it stays small enough to
# audit at a glance.
VALUE_AND_CHANCE = {
    "win", "wins", "winner", "winners", "winning", "won",
    "prize", "prizes", "reward", "rewards", "rewarded",
    "cash", "money", "payout", "payouts", "paid", "earn", "earns", "earnings",
    "bet", "bets", "betting", "odds", "stake", "stakes", "wager", "wagers",
    "jackpot", "casino", "lottery", "raffle", "gamble", "gambling",
    "luck", "lucky", "chance", "chances", "spin", "spins",
}
banned |= VALUE_AND_CHANCE
banned.discard("")

kept, seen = [], set()
counts = {"not_valid": 0, "length": 0, "blocked": 0, "banned": 0}
for word in frequency:
    if not word.isalpha():
        continue
    if word in seen:
        continue
    if not MIN_LEN <= len(word) <= MAX_LEN:
        counts["length"] += 1
        continue
    if word not in valid:
        counts["not_valid"] += 1
        continue
    if word in blocked:
        counts["blocked"] += 1
        continue
    if word in banned:
        counts["banned"] += 1
        continue
    seen.add(word)
    kept.append(word)

HEADER = f"""\
# Words a Word Match STORY CONCEPT may put on screen.
#
# THIS IS NOT THE GAME'S DICTIONARY AND MUST NOT BECOME IT. `letter_sets` uses
# ENABLE1 -- 172,823 words -- to decide what a player COULD have made, and that
# is the right authority for a count. This file decides what goes on a poster,
# which is a different question: sampling 24 real letter sets on 2026-09-27
# produced `supe`, `coden`, `codein`, `arf`, `carneys` and `recta` alongside
# `racket`, `gambit` and `trail`. The card never had that exposure because it
# shows a count; the duel and the ladder show the words.
#
# SOURCE: google-10000-english, the no-swears variant of the Google Trillion
# Word Corpus frequency ranking, in frequency order. Fetched 2026-09-27.
#
# FILTERED FOUR WAYS, each for its own reason:
#
#   1. Must be in ENABLE1. A word the game would not accept has no business
#      being shown as an answer to its own letter set. Removed {counts['not_valid']}.
#   2. {MIN_LEN}-{MAX_LEN} letters. `MIN_DISPLAY` is 3 and a tile row longer than
#      eight does not fit the frame. Removed {counts['length']}.
#   3. Not in `blocklist-en.txt`, the same list `letter_sets` already applies.
#      Removed {counts['blocked']}.
#   4. Not in Word Match's own `never_say` or `gambling_positioning` terms.
#      This one matters more than it looks: `never_say.real_world_value` is the
#      leg of Apple's three-part gambling test the product does not have, and a
#      ladder rung reading WIN, BET, ODDS, PAYOUT or STAKE would create the
#      appearance of it in the creative itself. Removed {counts['banned']}.
#
# {len(kept)} words. Order is frequency, most common first -- kept rather than
# sorted so a future filter can take the top N and mean something by it.
#
# Lines starting with # are ignored by `story_concepts.load_display_words`.
"""

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(HEADER + "\n".join(kept) + "\n", encoding="utf-8")
print(f"wrote {OUT} -- {len(kept)} words")
print("removed:", counts)
print("sample:", kept[:12])
print("by length:", {n: sum(1 for w in kept if len(w) == n) for n in range(MIN_LEN, MAX_LEN + 1)})
