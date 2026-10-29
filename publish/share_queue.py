"""
The Facebook group share queue: the system prepares, a human shares.

Plan: `.planning/PLAN-facebook-group-share-queue.md`. Migration 039.

WHY A QUEUE AND NOT A BOT. Meta removed the Groups API in Graph v19 (`[V]`), so
there is no API path into a group, and the only automatic path left is a browser
session logged in as the operator. That breaks REQ-003 (no automated outbound
engagement), REQ-013 (no browser fingerprint on the publishing identity) and
D-29, and it is also Meta's own Terms: automated access needs Meta's permission.
The operator asked on 2026-10-29 whether a browser extension or Playwright could
do it; the answer recorded here is no, for those reasons, and nothing in this
module drives a browser or calls a platform write endpoint.

What the system DOES do, so the human's part is taps and one paste:

  1. the rotation picks the groups (deterministic, no model call);
  2. Zernio's read-only GET supplies the real post URL (spike 1);
  3. one bounded copywriter call writes a short intro for that group;
  4. a Telegram card carries a one-tap "Copy intro" button, a button that opens
     the post, a button that opens the group, and Shared / Skip / Declined.

Native share, not a link post: the operator opens the Page's post and uses
Facebook's Share -> Group, so reactions and comments accrue to the post the
learning loop scores (operator decision "mark and keep", section 5 of the plan).

Caps (operator, 2026-10-29, the looser set -- chosen knowing it raises the
spam-restriction risk; the dashboard's per-group decline count is the signal to
tighten). These are governance values, not findings: Meta publishes no safe
number (`[F]` any figure claiming one).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import html
from decimal import Decimal
from typing import Any, Callable, Iterable, Sequence

from pydantic import BaseModel, Field

from db.client import log_event

__all__ = [
    "GROUPS_PER_POST",
    "GROUP_COOLDOWN",
    "PAGE_SHARES_PER_DAY",
    "SHARE_VERBS",
    "TASK_TTL",
    "GroupCandidate",
    "build_share_card",
    "choose_groups",
    "expire_stale_tasks",
    "parse_share_callback",
    "record_share_outcome",
    "rule_allows_today",
    "run_share_queue",
]

#: Groups one post may go to.
GROUPS_PER_POST = 2
#: Group shares per Page per rolling 24 hours, across all groups.
PAGE_SHARES_PER_DAY = 4
#: Minimum gap between two shares into the same group URL, across brands --
#: the chess groups appear on both Blitzmate's and E4's rosters.
GROUP_COOLDOWN = dt.timedelta(days=5)
#: A share days late is noise in the group (plan section 4).
TASK_TTL = dt.timedelta(hours=48)
#: Only posts this fresh get tasks; older ones are left alone.
FRESH_WINDOW = dt.timedelta(hours=24)

#: Statuses that mean something was (or is about to be) posted in the group,
#: so they count against cooldowns and caps. `skipped` and `expired` put nothing
#: in front of the group and do not.
COUNTED_STATUSES = ("pending", "shared", "declined")

#: Telegram's `copy_text` button holds at most 256 characters.
COPY_TEXT_LIMIT = 256
#: The model's line, before the disclosure is appended.
INTRO_MAX_CHARS = 180
INTRO_MAX_BUDGET_USD = 0.30
#: Reservation written before the call and reconciled by the SDK's measured
#: cost -- `generation/copy.py`'s COPY_LLM_COST_USD shape.
INTRO_LLM_COST_USD = Decimal("0.1500")

#: callback_data verb -> share_tasks.status. Prefixed so `_parse_decision_
#: callback`'s approve/reject vocabulary can never collide with it.
SHARE_VERBS = {
    "share_done": "shared",
    "share_skip": "skipped",
    "share_declined": "declined",
}


# ---------------------------------------------------------------------------
# The rotation -- pure, so the cap and cooldown rules are testable without a DB
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class GroupCandidate:
    id: int
    name: str
    url: str
    status: str
    promo_rule: str | None
    weekly_cap: int
    #: Most recent counted share into this URL, by ANY brand.
    last_shared_at: dt.datetime | None
    #: Counted shares into this URL in the last 7 days, by any brand.
    shares_last_7d: int


def rule_allows_today(rule: str | None, weekday: int) -> bool:
    """`weekday` is Python's (Mon=0), in UTC. NULL means not checked: no."""
    if rule in ("allowed", "approval_required"):
        return True
    if rule and rule.startswith("promo_day:"):
        return rule.removeprefix("promo_day:") == str(weekday)
    return False


def _eligible(group: GroupCandidate, now: dt.datetime) -> bool:
    if group.status != "joined":
        return False
    if not rule_allows_today(group.promo_rule, now.weekday()):
        return False
    if group.last_shared_at is not None and now - group.last_shared_at < GROUP_COOLDOWN:
        return False
    return group.shares_last_7d < group.weekly_cap


def _tiebreak(publication_id: int, group_id: int) -> str:
    # Stable across processes, unlike hash(): same input, same answer.
    return hashlib.sha256(f"{publication_id}:{group_id}".encode()).hexdigest()


def choose_groups(
    publication_id: int,
    candidates: Iterable[GroupCandidate],
    *,
    now: dt.datetime,
    page_shares_today: int,
) -> list[GroupCandidate]:
    """
    The groups this post goes to: eligible, least recently shared first.

    Returns an empty list when nothing is eligible or the Page is at its daily
    cap. That is the anti-spam rule working, not an error.
    """
    slots = min(GROUPS_PER_POST, PAGE_SHARES_PER_DAY - page_shares_today)
    if slots <= 0:
        return []
    never = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    chosen: list[GroupCandidate] = []
    seen_urls: set[str] = set()
    for group in sorted(
        (g for g in candidates if _eligible(g, now)),
        key=lambda g: (g.last_shared_at or never, _tiebreak(publication_id, g.id)),
    ):
        if group.url in seen_urls:
            continue
        seen_urls.add(group.url)
        chosen.append(group)
        if len(chosen) == slots:
            break
    return chosen


# ---------------------------------------------------------------------------
# Telegram: the card and its callbacks
# ---------------------------------------------------------------------------


def parse_share_callback(data: Any) -> tuple[str, int] | None:
    """`"share_done:12"` -> `("shared", 12)`, or None for anything else."""
    verb, sep, task_text = str(data or "").partition(":")
    if not sep or verb not in SHARE_VERBS or not task_text.isdigit():
        return None
    return SHARE_VERBS[verb], int(task_text)


def build_share_card(
    *,
    task_id: int,
    brand: str,
    group_name: str,
    group_url: str,
    post_url: str,
    intro_text: str | None,
) -> tuple[str, dict[str, Any]]:
    """
    (HTML text, reply_markup) for one share task.

    The intro goes on a `copy_text` button so one tap puts it on the clipboard,
    and in a `<code>` block as well, which Telegram also copies on tap, for
    clients too old to show the button.
    """
    lines = [
        f"📣 <b>Share to group:</b> {html.escape(group_name)}",
        f"Brand: {html.escape(brand)}",
        "",
    ]
    if intro_text:
        lines += [
            "1. Tap 📋 <b>Copy intro</b>",
            "2. Tap 📘 <b>Open post</b> → Share → Group → pick "
            f"<b>{html.escape(group_name)}</b> (as the Page)",
            "3. Paste, post, then tap ✅ <b>Shared</b>",
            "",
            f"<code>{html.escape(intro_text)}</code>",
        ]
    else:
        lines += [
            "1. Tap 📘 <b>Open post</b> → Share → Group → pick "
            f"<b>{html.escape(group_name)}</b> (as the Page)",
            "2. Post it (no intro this time), then tap ✅ <b>Shared</b>",
        ]
    lines += ["", "Expires in 48 hours."]

    keyboard: list[list[dict[str, Any]]] = []
    if intro_text:
        keyboard.append(
            [{"text": "📋 Copy intro", "copy_text": {"text": intro_text[:COPY_TEXT_LIMIT]}}]
        )
    keyboard.append(
        [
            {"text": "📘 Open post", "url": post_url},
            {"text": "👥 Open group", "url": group_url},
        ]
    )
    keyboard.append(
        [
            {"text": "✅ Shared", "callback_data": f"share_done:{task_id}"},
            {"text": "⏭ Skip", "callback_data": f"share_skip:{task_id}"},
            {"text": "🚫 Declined", "callback_data": f"share_declined:{task_id}"},
        ]
    )
    return "\n".join(lines), {"inline_keyboard": keyboard}


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------


def record_share_outcome(
    conn: Any, task_id: int, outcome: str, *, via: str
) -> str:
    """
    Apply the operator's answer to one task. Returns the line to show them.

    `shared` and `declined` are accepted on an EXPIRED task too: if the
    operator shared late, the truth about what reached the group matters more
    to scoring than the deadline did. `skipped` applies only to a pending task.

    A decline pauses the group after one report (plan section 1); a human
    decides whether it comes back.
    """
    if outcome not in SHARE_VERBS.values():
        raise ValueError(f"unknown share outcome {outcome!r}")
    from_states = ("pending",) if outcome == "skipped" else ("pending", "expired")
    with conn.transaction():
        row = conn.execute(
            "UPDATE share_tasks SET status = %s, decided_at = now(), decided_via = %s "
            "WHERE id = %s AND status = ANY(%s) "
            "RETURNING publication_id, share_group_id",
            (outcome, via, task_id, list(from_states)),
        ).fetchone()
        if row is None:
            return "Already recorded"
        publication_id, group_id = int(row[0]), int(row[1])
        if outcome == "shared":
            conn.execute(
                "UPDATE publications SET shared_to_groups_at = "
                "COALESCE(shared_to_groups_at, now()) WHERE id = %s",
                (publication_id,),
            )
        elif outcome == "declined":
            conn.execute(
                "UPDATE share_groups SET status = 'paused', notes = "
                "concat_ws(E'\\n', notes, %s::text) WHERE id = %s AND status = 'joined'",
                (f"paused {dt.date.today().isoformat()}: share task {task_id} declined",
                 group_id),
            )
    log_event(
        conn,
        "share.outcome",
        share_task_id=task_id,
        publication_id=publication_id,
        share_group_id=group_id,
        outcome=outcome,
        via=via,
    )
    return {
        "shared": "Marked shared ✓",
        "skipped": "Skipped",
        "declined": "Declined - group paused",
    }[outcome]


def expire_stale_tasks(conn: Any) -> int:
    return conn.execute(
        "UPDATE share_tasks SET status = 'expired', decided_via = 'auto', "
        "decided_at = now() WHERE status = 'pending' AND expires_at < now()"
    ).rowcount


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def due_publications(conn: Any, asset_id: int) -> list[dict[str, Any]]:
    """
    Fresh Facebook posts of this asset that have no share task yet.

    Stories are excluded (they cannot be shared into a group), and so are test
    items. A post that found no eligible group is looked at again on the next
    tick while it is still fresh, in case a cooldown has ended.
    """
    rows = conn.execute(
        """
        SELECT p.id, p.platform_post_id, p.channel_id,
               acc.credential_ref,
               (SELECT v.caption_text FROM content_variants v
                 WHERE v.content_item_id = p.content_item_id
                 ORDER BY v.is_selected DESC, v.id DESC LIMIT 1)
          FROM publications p
          JOIN channels c ON c.id = p.channel_id
          JOIN content_items i ON i.id = p.content_item_id
          LEFT JOIN content_attributes ca ON ca.content_item_id = i.id
          LEFT JOIN accounts acc ON acc.channel_id = c.id AND acc.status = 'active'
         WHERE c.asset_id = %s AND c.platform = 'facebook'
           AND p.status = 'published' AND p.platform_post_id IS NOT NULL
           AND p.published_at > now() - %s
           AND NOT i.is_test
           AND coalesce(ca.format, '') NOT ILIKE '%%story%%'
           AND NOT EXISTS (SELECT 1 FROM share_tasks t WHERE t.publication_id = p.id)
         ORDER BY p.published_at
        """,
        (asset_id, FRESH_WINDOW),
    ).fetchall()
    return [
        {
            "publication_id": int(r[0]),
            "platform_post_id": r[1],
            "channel_id": int(r[2]),
            "credential_ref": r[3],
            "caption": r[4] or "",
        }
        for r in rows
    ]


def load_candidates(conn: Any, asset_id: int) -> list[GroupCandidate]:
    rows = conn.execute(
        """
        SELECT g.id, g.name, g.url, g.status, g.promo_rule, g.weekly_cap,
               (SELECT max(t.created_at) FROM share_tasks t
                  JOIN share_groups g2 ON g2.id = t.share_group_id
                 WHERE g2.url = g.url AND t.status = ANY(%s)),
               (SELECT count(*) FROM share_tasks t
                  JOIN share_groups g2 ON g2.id = t.share_group_id
                 WHERE g2.url = g.url AND t.status = ANY(%s)
                   AND t.created_at > now() - interval '7 days')
          FROM share_groups g
         WHERE g.asset_id = %s AND g.status = 'joined'
        """,
        (list(COUNTED_STATUSES), list(COUNTED_STATUSES), asset_id),
    ).fetchall()
    return [
        GroupCandidate(
            id=int(r[0]), name=r[1], url=r[2], status=r[3], promo_rule=r[4],
            weekly_cap=int(r[5]), last_shared_at=r[6], shares_last_7d=int(r[7]),
        )
        for r in rows
    ]


def page_shares_today(conn: Any, asset_id: int) -> int:
    row = conn.execute(
        "SELECT count(*) FROM share_tasks t JOIN share_groups g ON g.id = t.share_group_id "
        "WHERE g.asset_id = %s AND t.status = ANY(%s) "
        "AND t.created_at > now() - interval '24 hours'",
        (asset_id, list(COUNTED_STATUSES)),
    ).fetchone()
    return int(row[0]) if row else 0


# ---------------------------------------------------------------------------
# The intro line -- one bounded call per task
# ---------------------------------------------------------------------------


class GroupIntro(BaseModel):
    intro: str = Field(min_length=10, max_length=INTRO_MAX_CHARS)


def build_intro_prompt(rules: Any, voice: dict[str, Any] | None, *, group_name: str, caption: str) -> str:
    """Static per asset first, the group and the post last (prefix caching)."""
    voice = voice or {}
    adjectives = ", ".join(str(a) for a in (voice.get("adjectives") or []))
    lines = [
        "You write ONE short line a brand's Facebook Page adds when it shares its "
        "own post into a Facebook group. Return only the structured object.",
        "",
        "Rules:",
        f"- At most {INTRO_MAX_CHARS - 20} characters. One or two sentences.",
        "- Speak to this group's members about what they already care about. "
        "No hard sell, no hashtags, no links, no emoji walls.",
        "- Never claim to be a member, a fan or a person; you are the Page.",
        "- Do not write any AI disclosure; it is appended for you.",
    ]
    if adjectives:
        lines.append(f"- Brand voice: {adjectives}.")
    for item in rules.must_never_imply:
        lines.append(f"- Never imply: {item}")
    for item in rules.topics_off_limits:
        lines.append(f"- Off limits: {item}")
    if rules.deny_terms:
        lines.append("- Never use these words: " + ", ".join(rules.deny_terms))
    lines += [
        "",
        f"Group: {group_name}",
        "The post being shared (its own caption):",
        caption[:800],
    ]
    return "\n".join(lines)


def write_intro(
    conn: Any,
    *,
    asset_id: int,
    asset_slug: str,
    group_name: str,
    caption: str,
    model_call: Callable[..., Any] | None = None,
) -> str | None:
    """
    The intro, disclosure appended and compliance-checked, or None.

    None on ANY failure: a card without an intro is still a useful card, and a
    retry loop against the compliance filter ends at the wording that slips
    past it (`generation/copy.py`'s rule). REQ-002: this is AI-written text going
    to Facebook, where the disclosure lives in the words (D-49).
    """
    from config import settings
    from db.spend_guard import check_spend_cap
    from generation import compliance
    from generation.copy import AGENT_ROLE, COPY_MODEL, DISCLOSURE_SENTENCE

    try:
        rules = compliance.load_compliance_rules(asset_slug)
        voice = compliance.load_asset_record(asset_slug).get("voice")
        prompt = build_intro_prompt(rules, voice, group_name=group_name, caption=caption)
        cap_usd, window_days = settings.get_spend_cap()
        check_spend_cap(conn, asset_id, cap_usd, window_days)
        ledger = conn.execute(
            "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, amount_usd, ref_id) "
            "VALUES (%s, %s, 'anthropic', 'llm', %s, 'share_intro') RETURNING id",
            (asset_id, AGENT_ROLE, INTRO_LLM_COST_USD),
        ).fetchone()
        ledger_id = int(ledger[0])

        def _cost_sink(amount_usd: Any) -> None:
            if amount_usd is not None:
                conn.execute(
                    "UPDATE cost_ledger SET amount_usd = %s WHERE id = %s",
                    (Decimal(str(amount_usd)), ledger_id),
                )

        if model_call is None:
            from orchestrator.agent_stage import run_structured_call

            raw = run_structured_call(
                prompt, GroupIntro, model=COPY_MODEL,
                max_budget_usd=INTRO_MAX_BUDGET_USD, on_cost=_cost_sink,
            )
        else:
            raw = model_call(prompt, GroupIntro)
        intro = (raw if isinstance(raw, GroupIntro) else GroupIntro.model_validate(raw)).intro
        text = f"{intro.strip()} {DISCLOSURE_SENTENCE}"
        if rules.mandatory_footer:
            text = f"{text}\n{rules.mandatory_footer}"
        if len(text) > COPY_TEXT_LIMIT:
            raise ValueError(f"intro is {len(text)} chars; the copy button holds {COPY_TEXT_LIMIT}")
        verdict = compliance.check_caption(text, platform="facebook", rules=rules, conn=conn)
        if not verdict.selectable:
            raise ValueError(f"intro refused by compliance: {verdict.status} {list(verdict.reasons)}")
        return text
    except Exception as exc:  # noqa: BLE001 -- see the docstring
        log_event(
            conn, "share.intro_failed", asset_slug=asset_slug,
            group=group_name, error=f"{type(exc).__name__}: {exc}"[:500],
        )
        return None


# ---------------------------------------------------------------------------
# The tick step
# ---------------------------------------------------------------------------


def _zernio_post_url(pub: dict[str, Any]) -> str | None:
    from connectors.zernio_client import ZernioPublisher

    account_id = (pub.get("credential_ref") or "").strip()
    if not account_id:
        return None
    return ZernioPublisher(account_id=account_id, platform="facebook").platform_post_url(
        pub["platform_post_id"]
    )


def _send_card(conn: Any, notifier: Any, task: dict[str, Any]) -> bool:
    if not hasattr(notifier, "send_buttons"):
        return False
    text, markup = build_share_card(
        task_id=task["id"], brand=task["brand"], group_name=task["group_name"],
        group_url=task["group_url"], post_url=task["post_url"],
        intro_text=task["intro_text"],
    )
    try:
        notifier.send_buttons(text, markup)
    except Exception as exc:  # noqa: BLE001 -- re-carded next tick
        log_event(conn, "share.card_failed", share_task_id=task["id"],
                  error=f"{type(exc).__name__}"[:200])
        return False
    conn.execute("UPDATE share_tasks SET carded_at = now() WHERE id = %s", (task["id"],))
    return True


def pending_uncarded(conn: Any, asset_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT t.id, a.name, g.name, g.url, t.post_url, t.intro_text "
        "FROM share_tasks t JOIN share_groups g ON g.id = t.share_group_id "
        "JOIN assets a ON a.id = g.asset_id "
        "WHERE g.asset_id = %s AND t.status = 'pending' AND t.carded_at IS NULL "
        "ORDER BY t.id",
        (asset_id,),
    ).fetchall()
    return [
        {"id": int(r[0]), "brand": r[1], "group_name": r[2], "group_url": r[3],
         "post_url": r[4], "intro_text": r[5]}
        for r in rows
    ]


def run_share_queue(
    conn: Any,
    asset_id: int,
    *,
    notifier: Any,
    now: dt.datetime | None = None,
    post_url_for: Callable[[dict[str, Any]], str | None] | None = None,
    intro_for: Callable[..., str | None] | None = None,
) -> dict[str, Any]:
    """
    Expire stale tasks, create new ones for fresh posts, card anything uncarded.

    Called from the publish tick after publishing. Bounded work, no deliberation
    (CLAUDE.md cost discipline): at most PAGE_SHARES_PER_DAY intro calls per
    asset per day.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    post_url_for = post_url_for or _zernio_post_url
    expired = expire_stale_tasks(conn)

    candidates = load_candidates(conn, asset_id)
    created: list[int] = []
    if candidates:
        slug_row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
        asset_slug = slug_row[0]
        shares_today = page_shares_today(conn, asset_id)
        for pub in due_publications(conn, asset_id):
            groups = choose_groups(
                pub["publication_id"], candidates, now=now, page_shares_today=shares_today
            )
            if not groups:
                continue
            try:
                post_url = post_url_for(pub)
            except Exception as exc:  # noqa: BLE001 -- retried next tick
                log_event(conn, "share.post_url_failed", publication_id=pub["publication_id"],
                          error=f"{type(exc).__name__}: {exc}"[:300])
                continue
            if not post_url:
                log_event(conn, "share.post_url_missing", publication_id=pub["publication_id"])
                continue
            for group in groups:
                intro = (intro_for or write_intro)(
                    conn, asset_id=asset_id, asset_slug=asset_slug,
                    group_name=group.name, caption=pub["caption"],
                )
                row = conn.execute(
                    "INSERT INTO share_tasks (publication_id, share_group_id, post_url, "
                    "intro_text, expires_at) VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (publication_id, share_group_id) DO NOTHING RETURNING id",
                    (pub["publication_id"], group.id, post_url, intro, now + TASK_TTL),
                ).fetchone()
                if row is None:
                    continue
                created.append(int(row[0]))
                shares_today += 1
                log_event(conn, "share.task_created", share_task_id=int(row[0]),
                          publication_id=pub["publication_id"], share_group_id=group.id)
            # Freshly counted: the next post's rotation must see these.
            candidates = load_candidates(conn, asset_id)

    carded = [t["id"] for t in pending_uncarded(conn, asset_id) if _send_card(conn, notifier, t)]
    return {"expired": expired, "created": created, "carded": carded}


def share_queue_rows(conn: Any, *, asset_id: int | None = None, statuses: Sequence[str] = ("pending",)) -> list[dict[str, Any]]:
    """Tasks for the dashboard, newest first."""
    rows = conn.execute(
        "SELECT t.id, a.name, g.name, g.url, t.post_url, t.intro_text, t.status, "
        "t.created_at, t.expires_at FROM share_tasks t "
        "JOIN share_groups g ON g.id = t.share_group_id JOIN assets a ON a.id = g.asset_id "
        "WHERE t.status = ANY(%s) AND (%s::bigint IS NULL OR g.asset_id = %s) "
        "ORDER BY t.created_at DESC LIMIT 100",
        (list(statuses), asset_id, asset_id),
    ).fetchall()
    keys = ("id", "brand", "group_name", "group_url", "post_url", "intro_text",
            "status", "created_at", "expires_at")
    return [dict(zip(keys, r)) for r in rows]


def roster_rows(
    conn: Any, *, asset_id: int | None = None, group_id: int | None = None
) -> list[dict[str, Any]]:
    """Every group, with how often it was shared and declined."""
    rows = conn.execute(
        """
        SELECT g.id, a.name, g.name, g.url, g.status, g.promo_rule, g.privacy,
               g.member_count, g.notes,
               count(t.id) FILTER (WHERE t.status = 'shared'),
               count(t.id) FILTER (WHERE t.status = 'declined')
          FROM share_groups g JOIN assets a ON a.id = g.asset_id
          LEFT JOIN share_tasks t ON t.share_group_id = g.id
         WHERE (%s::bigint IS NULL OR g.asset_id = %s)
           AND (%s::bigint IS NULL AND g.status <> 'retired' OR g.id = %s)
         GROUP BY g.id, a.name
         ORDER BY a.name, CASE g.status WHEN 'joined' THEN 0 WHEN 'approved' THEN 1
                  WHEN 'candidate' THEN 2 ELSE 3 END, g.name
        """,
        (asset_id, asset_id, group_id, group_id),
    ).fetchall()
    keys = ("id", "brand", "name", "url", "status", "promo_rule", "privacy",
            "member_count", "notes", "shared", "declined")
    return [dict(zip(keys, r)) for r in rows]


#: Roster transitions the dashboard offers. The system never sets `joined` on
#: its own: only a human knows the Page's join request was accepted.
ROSTER_STATUSES = ("candidate", "approved", "joined", "paused", "retired")
PROMO_RULES = ("allowed", "approval_required", "not_allowed") + tuple(
    f"promo_day:{d}" for d in range(7)
)


def update_group(conn: Any, group_id: int, *, status: str | None = None,
                 promo_rule: str | None = None, verified_by: str) -> None:
    if status is not None and status not in ROSTER_STATUSES:
        raise ValueError(f"unknown status {status!r}")
    if promo_rule is not None and promo_rule not in PROMO_RULES:
        raise ValueError(f"unknown promo rule {promo_rule!r}")
    if status == "joined":
        rule = promo_rule or (conn.execute(
            "SELECT promo_rule FROM share_groups WHERE id = %s", (group_id,)
        ).fetchone() or [None])[0]
        if rule is None:
            raise ValueError(
                "set the group's promotion rule first: a joined group with an "
                "unchecked rule would never get a task"
            )
    conn.execute(
        "UPDATE share_groups SET status = COALESCE(%s::text, status), "
        "promo_rule = COALESCE(%s::text, promo_rule), verified_by = %s, verified_at = now() "
        "WHERE id = %s",
        (status, promo_rule, verified_by, group_id),
    )
    log_event(conn, "share.group_updated", share_group_id=group_id,
              status=status, promo_rule=promo_rule, by=verified_by)
