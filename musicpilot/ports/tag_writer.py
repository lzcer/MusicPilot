from __future__ import annotations

from pathlib import Path
from typing import Protocol

from musicpilot.core.scrape_review import TagField
from musicpilot.ports.metadata import AlbumIdentity, TrackMetadata


class TagWriter(Protocol):
    async def write(
        self,
        path: Path,
        metadata: TrackMetadata,
        album_identity: AlbumIdentity | None = None,
        *,
        fields: tuple[TagField, ...] | None = None,
        optional_fields: tuple[TagField, ...] = (),
        trigger_fields: tuple[TagField, ...] | None = None,
    ) -> TrackMetadata | None: ...
