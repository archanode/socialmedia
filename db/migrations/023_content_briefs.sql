-- 023: the script an operator approved, and the one they have not yet.
--
-- WHY. Operator instruction 2026-09-11: "all videos get approved before being
-- rendered as videos just based on the instructions and script so we don't have
-- to waste the video generation budget on non approved videos."
--
-- The economics are lopsided and that is the whole point. A video is three to
-- six Kling clips at ~$0.33 each; the art-direction call that decides what those
-- clips SHOW costs a fraction of one clip. Every video refused after generation
-- -- garbled ranks, a casino table, invisible cards, all three happened on
-- 2026-09-11 -- threw away the expensive half to learn something the cheap half
-- already contained. The shot list said "green felt" before a single credit was
-- spent.
--
-- WHY THE BRIEF IS STORED AND NOT RE-DERIVED. Once an operator approves a
-- script, the clips must be generated from THAT script. Re-running the art
-- director would produce a different one -- these calls are not deterministic --
-- so the approved text would be a thing nobody ever rendered. Storing it also
-- means the per-tick cost of an item waiting for approval is zero rather than
-- another Opus call every thirty minutes.
CREATE TABLE IF NOT EXISTS content_briefs (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- One live brief per item. A second would make "which script was approved"
    -- ambiguous at exactly the moment the answer has to be certain.
    content_item_id BIGINT     NOT NULL UNIQUE REFERENCES content_items (id),

    -- The whole PostBrief: occasion_brief, scene_prompt, clip_prompts, aspect.
    -- Stored as JSON rather than columns because it is a contract with
    -- `generation/art_direction.py`, and a schema change there should not need
    -- a migration here to keep a pending approval readable.
    brief_json     JSONB       NOT NULL,

    -- NULL = asked, nobody has answered. The same tri-state `approvals.decision`
    -- uses, and for the same reason: "not yet" and "no" are different answers
    -- and only one of them should ever be retried.
    decision       TEXT,
    decided_at     TIMESTAMPTZ,
    decided_by     TEXT,
    -- Why, when a human rejects it. The next art-direction call can be told.
    notes          TEXT,

    requested_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The read every generation tick does: "is this item waiting on me?"
CREATE INDEX IF NOT EXISTS idx_content_briefs_pending
    ON content_briefs (content_item_id) WHERE decision IS NULL;
