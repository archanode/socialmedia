-- 004_capability_probes.sql
--
-- Probe-then-trust flags (D-32, generalized).
--
-- What a row in this table means
-- ---------------------------------------------------------------------------
-- Exactly one thing: "this capability was OBSERVED working, for this platform
-- and this media type, and here is the evidence." Nothing else. A row is not a
-- configuration switch, not a feature flag, and not a statement of intent. It
-- is a record of an observation somebody made.
--
-- Two capabilities are defined by Phase 2. Both exist because a vendor claim or
-- a documented field is NOT the same thing as observed behaviour, and this
-- project's evidence discipline says an unconfirmed claim is a prior the system
-- tests -- never a fact it encodes.
--
--   public_visibility  (D-32)
--     A row exists ONLY after a PUBLIC_TO_EVERYONE post was observed publicly
--     visible from a LOGGED-OUT view. The failure mode this guards against is
--     specific and silent: TikTok's published rule is that "all content posted
--     by unaudited clients will be restricted to private viewing mode" [V], and
--     a 200 response cannot tell you that happened. Zernio's blog claims it
--     handles the TikTok side with no separate approval required -- that is a
--     vendor claiming how TikTok treats its own client, which is [M], and this
--     probe is the test of that prior. Until the row exists, the payload builder
--     and the publish guard both pin visibility to SELF_ONLY.
--
--   ai_disclosure  (REQ-002; 02-RESEARCH Open Question 2, Assumption A2)
--     A row exists ONLY after the platform's AI-disclosure flag was observed
--     working ON THE WIRE for that platform + media_type. Two known gaps:
--       * facebook -- Meta's Graph API documents `provenance_info` for the Page
--         /photos edge [V], but D-29 routes publishing through Zernio and
--         Zernio's Facebook docs expose no provenance field. Meta having the
--         field does not, by itself, satisfy REQ-002 on our path; the question
--         is whether the bridge forwards it, and that is [M] until observed.
--       * tiktok + media_type='photo' -- `video_made_with_ai` is named for
--         video; whether it applies to photo carousels is unconfirmed (A2).
--     Until the row exists, the guard REFUSES that publish rather than
--     publishing undisclosed. REQ-002 was NOT amended (operator, 2026-08-27).
--
-- Who may write here
-- ---------------------------------------------------------------------------
-- The operator, via `ops/record_probe.py`, and nothing else. No agent writes
-- this table. That is the REQ-008 spirit applied one table earlier than REQ-008
-- itself reaches: `config/invariants.yaml` is read-only to agents because an
-- agent that can edit its own constraints makes the governance model
-- decorative, and a probe row LIFTS a constraint (it is what turns SELF_ONLY
-- into PUBLIC_TO_EVERYONE, and a refused Facebook publish into a permitted
-- one). Agents arrive in Phase 5; Phase 5 must add the hook-level guard, which
-- is the WR-07 shape recorded against exactly this kind of table.
--
-- Why `evidence` is NOT NULL
-- ---------------------------------------------------------------------------
-- Because an unevidenced probe row is precisely the failure CLAUDE.md names as
-- the most likely way this project dies: an [M] claim laundered into a fact,
-- after which the system optimizes confidently toward something that was never
-- true. A NULLable evidence column would make "I assumed it works" and "I
-- watched it work from a logged-out browser" the same row. They are not the
-- same row, and the constraint is what keeps them from becoming one.
--
-- Deleting a row is a legitimate act: it re-arms the gate. That direction is
-- always safe (it refuses more), which is why no delete protection is needed
-- here while the insert path is guarded.

CREATE TABLE IF NOT EXISTS capability_probes (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Lowercase, matching the `channels.platform` convention already
    -- established by the seeding idiom in tests/test_outbox.py.
    platform     TEXT NOT NULL,

    -- 'public_visibility' | 'ai_disclosure' as of Phase 2. Deliberately plain
    -- TEXT rather than a CHECK vocabulary: the whole point of this table is to
    -- record observations of things we did not know in advance, and a
    -- vocabulary constraint would mean a migration every time reality names a
    -- new one. The guard reads specific values; an unrecognised capability is
    -- simply never consulted, which fails closed.
    capability   TEXT NOT NULL,

    -- 'any' means "observed for this platform regardless of media type".
    -- 'photo' / 'video' narrow it. A photo-specific observation must NOT lift
    -- the gate for video and vice versa -- that inference is exactly the kind
    -- of quiet generalization Assumption A2 exists to prevent.
    media_type   TEXT NOT NULL DEFAULT 'any',

    -- When the observation was made, not when the row was inserted. They are
    -- usually the same and occasionally not.
    verified_at  TIMESTAMPTZ NOT NULL,

    -- What was actually observed, in the operator's own words. Free text on
    -- purpose: a structured schema here would constrain what evidence is
    -- expressible, and the point is that a human describes what they SAW.
    evidence     TEXT NOT NULL,

    UNIQUE (platform, capability, media_type)
);
