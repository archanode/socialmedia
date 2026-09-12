-- 032: durable non-post redirector links -- Stage 1.2 of OPERATOR-ACTIONS-v2.
--
-- WHY. The /g/<uuid> redirector (site/api/g.js, D-70) sends any uuid to the app
-- store by user-agent and records the click in `link_clicks` under that uuid --
-- the uuid selects only what is RECORDED, never where the click goes. Per-post
-- links use `content_items.uuid`. The Facebook PAGE CTA button (v2 §7.1) has no
-- content item, so it needs a stable uuid that is NOT a post's and that this
-- table remembers, so its clicks in `link_clicks` are attributable to the page
-- CTA rather than read as an orphan post uuid.
--
--   source   what the link is for, e.g. 'fb_page_cta'. UNIQUE, so a source has
--            exactly one durable link and minting is idempotent.
--   post_uuid the uuid the redirector serves and `link_clicks.post_uuid`
--            records against -- named to match that column so the join is
--            obvious, even though this link has no post.
--
-- The redirector needs no row to function (it redirects any uuid); this table is
-- the RECORD of which non-post uuids exist and what each is, so a click can be
-- explained. Additive, tiny, and never in the request path.

CREATE TABLE IF NOT EXISTS cta_links (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source     TEXT        NOT NULL UNIQUE,
    post_uuid  TEXT        NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
