from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from musicpilot.core.network import proxy_url
from musicpilot.ports.metadata import TrackMetadata

TagField = Literal[
    "title", "artist", "album", "album_artist", "year", "track_number", "lyrics", "cover",
]


def required_tag_fields(fields: tuple[TagField, ...]) -> tuple[TagField, ...]:
    return fields if "title" in fields else ("title", *fields)


def artist_tag_values(value: str | None) -> list[str]:
    return [name.strip() for name in (value or "").split(",") if name.strip()]


class TorrentAiReviewError(RuntimeError):
    """The batch reviewer could not produce a response for this torrent."""


class AiSettings(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    enabled: bool = False
    use_proxy: bool = False
    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    api_key: str = Field(default="", repr=False)
    max_concurrency: int = Field(default=2, ge=1, strict=True)


class AiRuntimeSettings(AiSettings):
    proxy_url: str | None = Field(default=None, exclude=True, repr=False)

    @classmethod
    def from_system(cls, saved: dict[str, Any], ai: AiSettings | None = None) -> AiRuntimeSettings:
        ai = ai or AiSettings.model_validate(saved.get("ai") or {})
        return cls(**ai.model_dump(), proxy_url=proxy_url(saved) if ai.use_proxy else None)


@dataclass(frozen=True)
class ScrapeReview:
    metadata: TrackMetadata
    changed_fields: tuple[TagField, ...]
    reason: str
    candidate_count: int = 0
    query: TrackMetadata | None = None
    candidate: TrackMetadata | None = None


@dataclass(frozen=True)
class TorrentReviewFile:
    relative_path: str
    tags: TrackMetadata | None
    read_error: str | None = None
    source_directory: Path | None = None


ReviewFile = Callable[
    [TrackMetadata, dict[str, Any], tuple[TagField, ...], tuple[TagField, ...]],
    Awaitable[ScrapeReview],
]

ReviewBatch = Callable[
    [dict[int, TorrentReviewFile], dict[str, Any], tuple[TagField, ...], tuple[TagField, ...]],
    Awaitable[dict[int, ScrapeReview | str]],
]
