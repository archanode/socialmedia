"""
Fake adapters. Every one of them is failure-injectable by constructor argument.

There is no live adapter anywhere in this package or its siblings, and Phase 1
introduces no credential for one. When the first live adapter lands (Phase 2,
after D-11's three-way decision is made), it goes in `connectors/` proper --
NOT here -- and the composition root selects between them explicitly. Keeping
the fakes behind a package literally named `fakes` is what makes a leak into a
production path visible in an import line (threat T-01-16).
"""

from connectors.fakes.base import FakeAdapterBase
from connectors.fakes.fake_creative_center import FakeCreativeCenter
from connectors.fakes.fake_generation import FakeGenerationBackend
from connectors.fakes.fake_higgsfield import FakeHiggsfieldCLI
from connectors.fakes.fake_instagram_graph import FakeInstagramGraph
from connectors.fakes.fake_notification import FakeNotificationPort
from connectors.fakes.fake_research import FakeResearchBackend
from connectors.fakes.fake_tiktok import (
    ADAPTERS,
    FakeTikTokPublisher,
    get_tiktok_publisher,
)
from connectors.fakes.fake_youtube import FakeYouTube
from connectors.fakes.fake_zernio import FakeZernioPublisher

__all__ = [
    "ADAPTERS",
    "FakeAdapterBase",
    "FakeCreativeCenter",
    "FakeGenerationBackend",
    "FakeHiggsfieldCLI",
    "FakeInstagramGraph",
    "FakeNotificationPort",
    "FakeResearchBackend",
    "FakeTikTokPublisher",
    "FakeYouTube",
    "FakeZernioPublisher",
    "get_tiktok_publisher",
]
