"""
Operator growth directives, read from the asset's own YAML record.

`config/assets/<slug>.yaml` carries a `facebook_growth_directives` block --
an operator-supplied growth guide (2026-09-11), admissible precisely BECAUSE it
is an operator directive: every algorithm claim inside it is `[M]` at best (no
primary source), so the asset file encodes each one as a TACTIC UNDER TEST with
its REQ-011 hypothesis named, never as a fact about the algorithm. This module
is the strategy cascade's reader for that block and nothing else.

Why a third YAML reader exists rather than reusing an existing one
--------------------------------------------------------------------
`generation/compliance.py` and `generation/brand_kit.py` each read the asset
file for THEIR slice (compliance record, brand kit), and both live in a package
`strategy/` must not depend on -- the cascade runs monthly before any
generation exists, and importing a generation module for a YAML read would put
the whole generation import graph behind a strategy prompt. The file path
convention (`settings.ASSETS_DIR / f"{slug}.yaml"`) is shared through
`config.settings`, which all three import, so the one thing that must agree --
where the record lives -- has one owner.

Fail-open by absence, deliberately: an asset with no directives block, or no
YAML file at all, gets `None` and the cascade prompt simply carries no
operator-directives region. Directives are OPTIONAL guidance an operator chose
to write; their absence is the ordinary state of every asset except the one
whose operator wrote some. A malformed block, by contrast, RAISES -- an
operator wrote something and the system cannot honestly say what it binds.
"""

from __future__ import annotations

from typing import Any

import yaml

from config.settings import ASSETS_DIR

__all__ = [
    "growth_directives_for",
]

#: Which platforms have a directives block key in the asset schema today.
#: Keyed by platform so a second platform's guide (should the operator write
#: one) is a one-line addition here rather than a new reader.
_DIRECTIVE_KEYS_BY_PLATFORM: dict[str, str] = {
    "facebook": "facebook_growth_directives",
}


def growth_directives_for(
    conn: Any, *, asset_id: int, platform: str
) -> dict[str, Any] | None:
    """
    The operator's growth-directives block for one (asset, platform), or None.

    `None` covers every absence: unknown platform, no asset row, no YAML file,
    no block in the file. All of those mean "the operator wrote no directives
    here", which is not an error -- see the module docstring.

    A block that exists but is not a mapping raises `ValueError`: an operator
    wrote SOMETHING and handing the cascade a half-read of it would bind the
    SMM to whatever survived the misparse.
    """
    key = _DIRECTIVE_KEYS_BY_PLATFORM.get(str(platform or "").strip().lower())
    if key is None:
        return None

    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    slug = str(row[0])

    path = ASSETS_DIR / f"{slug}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    block = parsed.get(key)
    if block is None:
        return None
    if not isinstance(block, dict):
        raise ValueError(
            f"{path.name}:{key} is {type(block).__name__}, not a mapping. An "
            f"operator wrote a directives block this reader cannot represent, "
            f"and binding the cascade to a misparse would execute directives "
            f"nobody gave."
        )
    return dict(block)
