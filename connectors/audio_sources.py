"""
Two free audio sources for the soundtrack and beat-SFX library (2026-11-21).

Operator, 2026-11-21: improve the music and the in-video sound effects on every
reel and story, using Soundza and Openverse.

THESE ARE LIBRARY SOURCES, NOT RENDER-TIME CALLS. `ops/audio_library.py` uses
them to download (or generate) files into `creatives/music/` and
`creatives/sfx/`, with the licence recorded beside each file in
`config/assets/{music,sfx}_sourced.yaml`. The renderers (`generation/
soundtrack.py`, `generation/sfx.py`) never touch the network: REQ-026 needs
every audio track in a published video to trace to a recorded licence, and a
post must never depend on a third-party API being up at 3am.

No third-party package is installed for either. Both are plain HTTPS JSON APIs
called through `httpx` (already pinned), so the supply-chain surface is zero.

LICENCES, checked 2026-11-21 against the vendors' own pages:

  Soundza   Soundza Standard License (soundza.com/license): royalty-free,
            commercial, "a video" / "advertisement" are covered New Works, no
            attribution required. AI-generated outputs are licensed under the
            same Standard License (soundza.com/terms s.3). No indemnity and no
            Content-ID guarantee -- same posture as Mixkit. Forbids
            redistributing sounds as sounds and using them to train AI.
  Openverse CC-licensed media aggregated from Freesound, Jamendo and Wikimedia
            (WordPress/openverse, MIT). The licence is PER TRACK, so only
            `cc0` and `pdm` (public domain) are admitted: CC BY needs a credit
            line our captions do not carry, and NC / ND / SA cannot be used in
            brand marketing that is edited and cross-posted.
"""

from __future__ import annotations

import dataclasses
import time
from typing import Any

import httpx

from ops.secrets import get_secret

SOUNDZA_BASE = "https://api.soundza.com/v1"
SOUNDZA_KEY_ENTRY = "soundza_api_key"
OPENVERSE_BASE = "https://api.openverse.org/v1"

#: Openverse licences we admit. Everything else is refused at search time.
OPENVERSE_LICENSES = ("cc0", "pdm")
OPENVERSE_LICENSE_URLS = {
    "cc0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "pdm": "https://creativecommons.org/publicdomain/mark/1.0/",
}

SOUNDZA_LICENSE = "Soundza Standard License"
SOUNDZA_LICENSE_URL = "https://soundza.com/license"

#: A generic client name, never the operator's identity (privacy rule).
USER_AGENT = "media-audio-library/1.0"
TIMEOUT = httpx.Timeout(60.0, connect=15.0)


class AudioSourceError(RuntimeError):
    """A source refused, timed out or answered in a shape we do not understand."""


class SoundzaNotConfigured(AudioSourceError):
    """Downloads and generation need a free key; searching does not."""


@dataclasses.dataclass(frozen=True)
class Candidate:
    """One sound a source offers, with everything the manifest row needs."""

    source: str  # "soundza" | "openverse"
    source_id: str
    title: str
    seconds: float
    download_url: str | None  # None for Soundza until a keyed download resolves it
    page_url: str
    license: str
    license_url: str
    creator: str | None = None
    tags: tuple[str, ...] = ()
    description: str = ""
    generated: bool = False
    bpm: float | None = None

    def text(self) -> str:
        """Everything a term filter must read (title, tags, description)."""
        return " ".join((self.title, self.description, *self.tags)).lower()


# ---------------------------------------------------------------------------
# Soundza
# ---------------------------------------------------------------------------


class Soundza:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self, keyed: bool) -> httpx.Client:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if keyed:
            key = (get_secret(SOUNDZA_KEY_ENTRY) or "").strip()
            if not key:
                raise SoundzaNotConfigured(
                    f"No {SOUNDZA_KEY_ENTRY!r} in the machine-scoped secret store. "
                    "Create a free key at https://soundza.com/developers/keys, then: "
                    f".venv\\Scripts\\python.exe -m ops.store_secret {SOUNDZA_KEY_ENTRY}"
                )
            headers["Authorization"] = f"Bearer {key}"
        return httpx.Client(
            base_url=SOUNDZA_BASE, headers=headers, timeout=TIMEOUT,
            transport=self._transport, follow_redirects=True,
        )

    def has_key(self) -> bool:
        return bool((get_secret(SOUNDZA_KEY_ENTRY) or "").strip())

    def search(self, query: str, *, kind: str, per_page: int = 20, **filters: Any) -> list[Candidate]:
        """`GET /sounds/search` [V observed live 2026-11-21]. `kind`: music | sound_effect."""
        params: dict[str, Any] = {"q": query, "type": kind, "per_page": min(per_page, 50)}
        params.update({k: v for k, v in filters.items() if v is not None})
        with self._client(keyed=self.has_key()) as c:
            r = c.get("/sounds/search", params=params)
        if r.status_code != 200:
            raise AudioSourceError(f"Soundza search answered {r.status_code}: {r.text[:300]}")
        return [_soundza_candidate(x) for x in r.json().get("sounds") or ()]

    def get(self, slug_or_id: str) -> Candidate:
        """`GET /sounds/{id}` -- accepts the page slug too [V observed 2026-11-22]."""
        with self._client(keyed=self.has_key()) as c:
            r = c.get(f"/sounds/{slug_or_id}")
        if r.status_code != 200:
            raise AudioSourceError(f"Soundza sound {slug_or_id} answered {r.status_code}: {r.text[:300]}")
        return _soundza_candidate(r.json())

    def download(self, source_id: str) -> bytes:
        """`GET /sounds/{id}/file` -> short-lived redirect to the file (keyed)."""
        with self._client(keyed=True) as c:
            r = c.get(f"/sounds/{source_id}/file")
        if r.status_code != 200 or not r.content:
            raise AudioSourceError(f"Soundza download of {source_id} answered {r.status_code}: {r.text[:300]}")
        return r.content

    # Generation. The REQUEST shapes are from soundza.com/developers [CITED
    # 2026-11-21]; the RESPONSE shapes were not observable without a key, so the
    # parsing below looks for the documented fields and fails LOUDLY on anything
    # else rather than guessing. [ASSUMED] until the first keyed call.

    def generate_sfx(self, prompt: str, *, seconds: float = 2.0, takes: int = 1) -> list[tuple[str, str, bytes]]:
        """`POST /generations` -> [(take id, file url, bytes)]. Free up to 250/week, <=10 s."""
        body = {"prompt": prompt[:200], "duration_seconds": max(0.5, min(10.0, seconds)),
                "takes": max(1, min(3, takes)), "wait": True}
        with self._client(keyed=True) as c:
            r = c.post("/generations", json=body)
            data = self._await(c, r, "/generations/{id}")
            return [(tid, url, self._fetch(c, url)) for tid, url in _urls_in(data)]

    def generate_music(self, description: str, *, seconds: int = 60, mood: str | None = None,
                       bpm: int | None = None, looping: bool = False) -> list[tuple[str, str, bytes]]:
        """`POST /music` (Lyria tracks 10-180 s; 8/week free) -> [(id, url, bytes)]."""
        body: dict[str, Any] = {"description": description[:200], "model": "lyria",
                                "duration_seconds": max(10, min(180, int(seconds))), "looping": looping}
        if mood:
            body["mood"] = mood
        if bpm:
            body["bpm"] = int(bpm)
        with self._client(keyed=True) as c:
            r = c.post("/music", json=body)
            data = self._await(c, r, "/music/{id}", poll_s=10, max_wait_s=600)
            return [(tid, url, self._fetch(c, url)) for tid, url in _urls_in(data)]

    @staticmethod
    def _await(c: httpx.Client, r: httpx.Response, path: str, *, poll_s: float = 3,
               max_wait_s: float = 180) -> dict[str, Any]:
        if r.status_code not in (200, 201, 202):
            raise AudioSourceError(f"Soundza generation answered {r.status_code}: {r.text[:300]}")
        data = r.json()
        deadline = time.monotonic() + max_wait_s
        while r.status_code == 202 or str(data.get("status") or "").lower() in ("queued", "pending", "running", "processing"):
            job = data.get("id") or data.get("job_id")
            if not job or time.monotonic() > deadline:
                raise AudioSourceError(f"Soundza generation did not finish: {str(data)[:300]}")
            time.sleep(poll_s)
            r = c.get(path.format(id=job))
            data = r.json()
        if str(data.get("status") or "").lower() in ("failed", "error"):
            raise AudioSourceError(f"Soundza generation failed: {str(data)[:300]}")
        return data

    @staticmethod
    def _fetch(c: httpx.Client, url: str) -> bytes:
        r = c.get(url) if url.startswith("/") else httpx.get(url, timeout=TIMEOUT, follow_redirects=True,
                                                             headers={"User-Agent": USER_AGENT})
        if r.status_code != 200 or not r.content:
            raise AudioSourceError(f"generated file fetch answered {r.status_code}")
        return r.content


def _soundza_candidate(s: dict[str, Any]) -> Candidate:
    lic = s.get("license") or {}
    return Candidate(
        source="soundza",
        source_id=str(s["id"]),
        title=str(s.get("title") or ""),
        seconds=float(s.get("duration") or 0),
        download_url=None,
        page_url=str(s.get("url") or ""),
        license=str(lic.get("name") or SOUNDZA_LICENSE),
        license_url=str(lic.get("url") or SOUNDZA_LICENSE_URL),
        tags=tuple(str(t) for t in s.get("tags") or ()),
        description=str(s.get("description") or ""),
        generated=str(s.get("ai_content") or "").lower() == "ai",
        bpm=s.get("bpm"),
    )


def _urls_in(data: dict[str, Any]) -> list[tuple[str, str]]:
    """(id, download url) for each take/track in a generation response."""
    # Music jobs answer `{"status": "succeeded", "track": {"url": ".../g/<id>",
    # "preview_url": ...?format=mp3}}`; `url` serves the full WAV, the preview is
    # for listening only (Soundza licence) [V observed 2026-11-22].
    single = data.get("track")
    items = (data.get("takes") or data.get("tracks") or data.get("results")
             or ([{"id": data.get("id"), **single}] if isinstance(single, dict) else [data]))
    out = []
    for i, t in enumerate(items):
        if not isinstance(t, dict):
            continue
        url = t.get("download_url") or t.get("file_url") or t.get("audio_url") or t.get("url")
        if url and not str(url).startswith("https://soundza.com/sound/"):
            out.append((str(t.get("id") or data.get("id") or i), str(url)))
    if not out:
        raise AudioSourceError(
            f"no downloadable file in the Soundza generation response: {str(data)[:400]}"
        )
    return out


# ---------------------------------------------------------------------------
# Openverse
# ---------------------------------------------------------------------------


class Openverse:
    """Anonymous: 20 requests/min, 200/day [V observed headers 2026-11-21]."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=OPENVERSE_BASE, timeout=TIMEOUT, transport=self._transport,
                            headers={"User-Agent": USER_AGENT}, follow_redirects=True)

    def search(self, query: str, *, length: str | None = None, page_size: int = 20) -> list[Candidate]:
        """
        `GET /audio/` restricted to CC0 / public domain, mature content excluded.

        `length` (shortest,short,medium,long), NOT `category`: Freesound -- most
        of Openverse's CC0 audio -- carries no category, so filtering on it
        returned zero results for "whoosh" while 240 CC0 matches existed
        [V observed 2026-11-21].
        """
        params: dict[str, Any] = {"q": query, "license": ",".join(OPENVERSE_LICENSES),
                                  "mature": "false", "page_size": min(page_size, 20)}
        if length:
            params["length"] = length
        with self._client() as c:
            r = c.get("/audio/", params=params)
        if r.status_code != 200:
            raise AudioSourceError(f"Openverse search answered {r.status_code}: {r.text[:300]}")
        out = []
        for a in r.json().get("results") or ():
            lic = str(a.get("license") or "").lower()
            if lic not in OPENVERSE_LICENSES or a.get("mature"):
                continue  # belt and braces: never trust the filter alone
            out.append(Candidate(
                source="openverse",
                source_id=str(a["id"]),
                title=str(a.get("title") or ""),
                seconds=float(a.get("duration") or 0) / 1000.0,
                download_url=str(a.get("url") or "") or None,
                page_url=str(a.get("foreign_landing_url") or a.get("detail_url") or ""),
                license=f"CC {lic.upper()}" if lic == "cc0" else "Public Domain Mark",
                license_url=str(a.get("license_url") or OPENVERSE_LICENSE_URLS[lic]),
                creator=a.get("creator"),
                tags=tuple(str(t.get("name")) for t in a.get("tags") or () if isinstance(t, dict)),
            ))
        return out

    def download(self, candidate: Candidate) -> bytes:
        if not candidate.download_url:
            raise AudioSourceError(f"Openverse {candidate.source_id} has no file url")
        r = httpx.get(candidate.download_url, timeout=TIMEOUT, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT})
        if r.status_code != 200 or not r.content:
            raise AudioSourceError(f"Openverse file {candidate.source_id} answered {r.status_code}")
        return r.content
