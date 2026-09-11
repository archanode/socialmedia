-- 022: what the operator has already been told, so they are not told it again.
--
-- WHY. On 2026-09-11 `claude.exe` was missing from LocalSystem's PATH and every
-- generation tick paged Telegram with a byte-identical failure, thirty minutes
-- apart, for hours. The operator's words: "please fix these generation problems
-- so they don't keep happening all the time."
--
-- Repetition is its own defect in an unattended system. An operator who learns
-- that the pager repeats starts skimming it, and the next page -- the one about
-- something new -- arrives inside that noise and is skimmed too.
--
-- WHAT THIS IS NOT: it is not a mute. Every page is still RECORDED here and in
-- `events` whether or not it was delivered, so "how long has this been broken"
-- and "how many times did it fire" stay answerable by query. Suppression only
-- decides whether a phone buzzes, and the page that eventually gets through
-- carries the count of what it stands for -- "failed 12 times since 11:26" is
-- strictly more informative than twelve identical messages.
CREATE TABLE IF NOT EXISTS operator_pages (
    -- The dedupe key: stage + error class, never the message text. Messages
    -- carry run and stage ids that differ on every repeat, so keying on them
    -- would dedupe nothing at all -- which is exactly the bug being fixed.
    dedupe_key      TEXT        PRIMARY KEY,

    -- When a page for this key was last actually DELIVERED. The cooldown is
    -- measured from here, not from the last occurrence, so a condition failing
    -- every minute still only pages on the cooldown.
    last_paged_at   TIMESTAMPTZ NOT NULL,

    -- Occurrences swallowed since `last_paged_at`. Reported in the next
    -- delivered page and then reset; this is what turns silence back into
    -- information.
    suppressed      INTEGER     NOT NULL DEFAULT 0,

    -- Kept for the forensic question "what did it actually say", which the key
    -- alone cannot answer.
    last_title      TEXT        NOT NULL,
    last_body       TEXT        NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
