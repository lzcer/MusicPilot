"""Artist library service.

Handles artist alias resolution, canonical name lookup, and automatic
population of the artist database from existing media files and external
sources such as MusicBrainz.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

import httpx
from opencc import OpenCC

from musicpilot.ports.metadata import TrackMetadata

logger = logging.getLogger(__name__)

_t2s = OpenCC("t2s")  # Traditional -> Simplified
_s2t = OpenCC("s2t")  # Simplified -> Traditional
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_BRACKETED_ARTIST_RE = re.compile(
    r"^\s*(?P<outer>.+?)\s*[（(]\s*(?P<inner>[^()（）]+)\s*[）)]\s*$"
)


@dataclass(frozen=True, slots=True)
class ArtistInfo:
    id: int
    name: str
    normalized_name: str
    aliases: tuple[str, ...]
    musicbrainz_id: str | None = None


@dataclass(frozen=True, slots=True)
class MusicBrainzArtist:
    id: str
    name: str
    aliases: tuple[str, ...]
    sort_name: str


@dataclass(frozen=True, slots=True)
class ArtistLibraryBuildResult:
    created: int
    affected_names: frozenset[str]


def normalize_artist_name(name: str | None) -> str:
    """Normalize an artist name for comparison.

    - Traditional -> Simplified (OpenCC)
    - Fullwidth -> Halfwidth
    - Lowercase
    - Strip whitespace/punctuation
    """
    if not name:
        return ""
    text = name.strip()
    text = _t2s.convert(text)

    # Fullwidth to halfwidth
    result: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            result.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            result.append(" ")
        else:
            result.append(ch)
    text = "".join(result).casefold()

    # Collapse whitespace and strip non-alphanumeric (keep CJK)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_compare(a: str | None, b: str | None) -> bool:
    """Check if two artist names are equivalent after normalization."""
    return bool(normalize_artist_name(a) == normalize_artist_name(b))


def split_artist_credit(value: str | None) -> list[str]:
    if not value:
        return []
    pattern = re.compile(
        r"\s*(?:/|、|,|，|&|＆|\+|•|×|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b)\s*",
        re.IGNORECASE,
    )
    names: list[str] = []
    seen: set[str] = set()
    for item in pattern.split(value):
        name = item.strip()
        if not name:
            continue
        normalized = normalize_artist_name(name)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        names.append(name)
    return names


def _unique_artist_names(values: tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        name = value.strip()
        normalized = normalize_artist_name(name)
        if not name or not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(name)
    return result


def _unique_exact_artist_names(values: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        name = value.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        result.append(name)
    return tuple(result)


def artist_identity_candidates(name: str | None) -> tuple[str, ...]:
    if not name or not name.strip():
        return ()
    original = name.strip()
    values: list[str] = []

    def add_script_variants(value: str) -> None:
        values.extend((value, _t2s.convert(value), _s2t.convert(value)))

    add_script_variants(original)
    match = _BRACKETED_ARTIST_RE.match(original)
    if match is not None:
        outer = match.group("outer").strip()
        inner = match.group("inner").strip()
        if bool(_CJK_RE.search(outer)) != bool(_CJK_RE.search(inner)):
            add_script_variants(outer)
            add_script_variants(inner)
    return _unique_exact_artist_names(tuple(values))


def _identity_candidates_for_names(names: tuple[str, ...]) -> tuple[str, ...]:
    values: list[str] = []
    for name in names:
        values.extend(artist_identity_candidates(name))
    return _unique_exact_artist_names(tuple(values))


def _group_artist_identity_names(raw_names: list[str]) -> list[tuple[str, ...]]:
    parts = _unique_exact_artist_names(
        tuple(
            part
            for raw_name in raw_names
            for part in split_artist_credit(raw_name)
        )
    )
    parents = list(range(len(parts)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = root(left)
        right_root = root(right)
        if left_root != right_root:
            parents[right_root] = left_root

    identity_owner: dict[str, int] = {}
    for index, part in enumerate(parts):
        identity_keys = {
            normalized
            for candidate in artist_identity_candidates(part)
            if (normalized := normalize_artist_name(candidate))
        }
        for identity_key in identity_keys:
            owner = identity_owner.get(identity_key)
            if owner is None:
                identity_owner[identity_key] = index
            else:
                union(index, owner)

    groups: dict[int, list[str]] = {}
    for index, part in enumerate(parts):
        groups.setdefault(root(index), []).append(part)
    return [
        tuple(sorted(names, key=lambda item: (len(item), item)))
        for names in groups.values()
    ]


class ArtistService:
    """Service for managing artist names, aliases, and canonical names."""

    def __init__(
        self,
        repository: Any,
        musicbrainz_user_agent: str = "MusicPilot/0.1.0",
    ) -> None:
        self._repo = repository
        self._musicbrainz_user_agent = musicbrainz_user_agent
        self._local_artist_creation_lock = asyncio.Lock()
        self._alias_write_lock = asyncio.Lock()
        self._musicbrainz_enriched_artist_ids: set[int] = set()
        self._musicbrainz_enrichment_lock = asyncio.Lock()
        self._last_musicbrainz_enrichment_at = 0.0
        self._library_revision = 0

    # -- Public API --

    async def get_aliases(self, name: str | None) -> list[str]:
        """Get all known names (canonical + aliases) for an artist.

        If the name is found in the local DB, returns all aliases including
        the canonical name. If not found, returns only the name itself.
        """
        if not name:
            return []
        name = name.strip()
        if not name:
            return []
        candidates = artist_identity_candidates(name)
        artists = await self._find_identity_artists(candidates)
        if artists:
            artist = self._select_identity_artist(
                artists,
                candidates=candidates,
                fallback=name,
            )
            aliases = await self._repo.list_artist_aliases(artist.id)
            return _unique_artist_names(tuple(aliases))
        return _unique_artist_names(candidates or (name,))

    async def get_canonical_name(self, name: str | None) -> str | None:
        """Resolve an artist name to its canonical (authoritative) name.

        Returns the original name when it is unknown, or None when empty.
        """
        if not name:
            return None
        name = name.strip()
        if not name:
            return None

        candidates = artist_identity_candidates(name)
        artists = await self._find_identity_artists(candidates)
        if artists:
            return self._select_identity_artist(
                artists,
                candidates=candidates,
                fallback=name,
            ).name
        return name

    async def resolve_performer_credit(self, name: str, lineup: tuple[str, ...]) -> str | None:
        key = normalize_artist_name(name)
        matches = set()
        for performer in lineup:
            aliases = await self.get_aliases(performer)
            for alias in (performer, *aliases):
                full_name = normalize_artist_name(alias)
                if full_name == key or (
                    key.isascii() and key.isalpha() and len(key) > 1
                    and full_name.startswith(key + " ")
                ):
                    matches.add(normalize_artist_name(performer))
                    break
        if matches:
            if len(matches) != 1:
                return None
            return next(p for p in lineup if normalize_artist_name(p) in matches)
        candidates = artist_identity_candidates(name)
        artists = await self._find_identity_artists(candidates)
        return str(artists[0].name) if len(artists) == 1 else None

    async def has_artist_name(self, name: str | None) -> bool:
        if not name:
            return False
        name = name.strip()
        if not name:
            return False
        candidates = artist_identity_candidates(name)
        return bool(await self._find_identity_artists(candidates))

    async def get_or_create_canonical_name(
        self,
        name: str,
        *,
        source: str = "scraping",
    ) -> str:
        names = split_artist_credit(name)
        if not names:
            raise ValueError("Artist name cannot be empty")
        artist, _created = await self._ensure_artist_local(
            names[0],
            source=source,
        )
        return artist.name

    async def ensure_artist(
        self,
        name: str,
        *,
        source: str = "manual",
        external_ids: dict[str, str] | None = None,
        on_name_changed: Callable[[int], Awaitable[None]] | None = None,
    ) -> ArtistInfo:
        """Ensure an artist exists in the database.

        Resolves structured identity candidates against the local library,
        creates a local record when needed, then enriches safe aliases from
        MusicBrainz without holding the local creation lock.

        If the name contains separators (feat., &, /, etc.), each part is
        handled independently and only the first part is returned as primary.
        """
        name = name.strip()
        if not name:
            raise ValueError("Artist name cannot be empty")
        names = split_artist_credit(name)
        if len(names) > 1:
            primary: ArtistInfo | None = None
            for item in names:
                info = await self.ensure_artist(
                    item,
                    source=source,
                    external_ids=external_ids if item == names[0] else None,
                    on_name_changed=on_name_changed,
                )
                if primary is None:
                    primary = info
            if primary is None:
                raise ValueError("Artist name cannot be empty")
            return primary

        library_revision = self._library_revision
        artist, _created = await self._ensure_artist_local(
            name,
            source=source,
            external_ids=external_ids,
        )
        enriched = await self._enrich_artist_from_musicbrainz(
            artist,
            lookup_name=name,
            library_revision=library_revision,
        )
        if enriched.name != artist.name and on_name_changed is not None:
            await on_name_changed(enriched.id)
        return enriched

    async def clear_library(self) -> tuple[int, int]:
        async with self._musicbrainz_enrichment_lock, self._local_artist_creation_lock:
            async with self._alias_write_lock:
                result = await self._repo.clear_all_artists()
                self._musicbrainz_enriched_artist_ids.clear()
                self._library_revision += 1
                return cast(tuple[int, int], result)

    async def merge_artists(self, target_id: int, source_id: int) -> ArtistInfo:
        async with (
            self._musicbrainz_enrichment_lock,
            self._local_artist_creation_lock,
            self._alias_write_lock,
        ):
            await self._repo.merge_artist_records(target_id, (source_id,))
            self._musicbrainz_enriched_artist_ids.discard(source_id)
            return await self._get_artist_info(target_id)

    async def update_artist(
        self,
        artist_id: int,
        *,
        name: str,
        aliases: tuple[str, ...],
    ) -> ArtistInfo:
        canonical_name = name.strip()
        if not canonical_name:
            raise ValueError("Artist name cannot be empty")
        normalized = normalize_artist_name(canonical_name)
        async with self._local_artist_creation_lock:
            artist = await self._repo.get_artist(artist_id)
            if artist is None:
                raise ValueError("Artist not found")
            canonical_matches = await self._find_identity_artists(
                artist_identity_candidates(canonical_name)
            )
            if any(item.id != artist_id for item in canonical_matches):
                raise ValueError(f"Artist name already exists: {canonical_name}")

            clean_aliases: list[str] = []
            for alias in _unique_exact_artist_names((*aliases, artist.name)):
                if alias == canonical_name:
                    continue
                alias_matches = await self._find_identity_artists(
                    artist_identity_candidates(alias)
                )
                if any(item.id != artist_id for item in alias_matches):
                    raise ValueError(
                        f"Artist alias already belongs to another artist: {alias}"
                    )
                clean_aliases.append(alias)

            updated = await self._repo.update_artist_profile(
                artist_id,
                name=canonical_name,
                normalized_name=normalized,
                aliases=(
                    (canonical_name, "primary"),
                    *((alias, "user") for alias in clean_aliases),
                ),
            )
        if updated is None:
            raise ValueError("Artist not found")
        return await self._get_artist_info(artist_id)

    async def build_library_from_media_files(
        self,
        user_agent: str | None = None,
    ) -> ArtistLibraryBuildResult:
        """Build local artist identities and confirm them against MusicBrainz."""
        raw_names = await self._repo.list_distinct_artists()
        if not raw_names:
            logger.info("No existing artists found to build library from.")
            return ArtistLibraryBuildResult(0, frozenset())

        identity_groups = _group_artist_identity_names(raw_names)

        created = 0
        skipped = 0
        affected_names: set[str] = set()
        agent = user_agent or self._musicbrainz_user_agent
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            enriched_artist_ids: set[int] = set()
            group_count = len(identity_groups)
            for i, ordered_names in enumerate(identity_groups):
                lookup_name = ordered_names[0]
                logger.info(
                    "Artist build [%d/%d]: processing %s",
                    i + 1,
                    group_count,
                    lookup_name,
                )
                artist, was_created = await self._ensure_artist_local(
                    lookup_name,
                    source="media_file",
                    identity_names=ordered_names,
                )
                if was_created:
                    created += 1
                else:
                    skipped += 1
                if artist.id in enriched_artist_ids:
                    continue
                if i > 0:
                    await asyncio.sleep(1)
                musicbrainz_artist = await _lookup_musicbrainz_artist(
                    client, artist, lookup_name, agent,
                )
                if musicbrainz_artist is None:
                    if artist.musicbrainz_id:
                        affected_names.update((artist.name, *artist.aliases))
                    continue
                merged = await self._merge_musicbrainz_duplicates(
                    client, artist, musicbrainz_artist, agent,
                )
                if merged is not None:
                    enriched_artist_ids.add(merged.id)
                    affected_names.update((merged.name, *merged.aliases))
                elif await self._apply_musicbrainz_artist(artist.id, musicbrainz_artist):
                    enriched_artist_ids.add(artist.id)
                    enriched = await self._get_artist_info(artist.id)
                    affected_names.update((enriched.name, *enriched.aliases))

        logger.info(
            "Artist build done: %d created, %d skipped (from %d names, %d groups)",
            created, skipped, len(raw_names), group_count,
        )
        return ArtistLibraryBuildResult(created, frozenset(affected_names))

    async def add_alias(self, artist_id: int, alias: str, source: str = "user") -> None:
        """Add an alias to an existing artist."""
        alias_name = alias.strip()
        if not alias_name:
            raise ValueError("Artist alias cannot be empty")
        async with self._local_artist_creation_lock:
            artist = await self._repo.get_artist(artist_id)
            if artist is None:
                raise ValueError("Artist not found")
            matches = await self._find_identity_artists(
                artist_identity_candidates(alias_name)
            )
            if any(item.id != artist_id for item in matches):
                raise ValueError(
                    f"Artist alias already belongs to another artist: {alias_name}"
                )
            await self._repo.add_alias(artist_id, alias_name, source)

    async def _apply_musicbrainz_artist(self, artist_id: int, match: MusicBrainzArtist) -> bool:
        async with self._local_artist_creation_lock, self._alias_write_lock:
            artist = await self._repo.get_artist(artist_id)
            if artist is None:
                return False
            mbid = (artist.external_ids or {}).get("musicbrainz")
            if mbid and mbid != match.id:
                return False
            names = (match.name, *match.aliases)
            if not mbid:
                verified_names = {normalize_artist_name(name) for name in names}
                local_names = artist_identity_candidates(artist.name)
                if not any(normalize_artist_name(name) in verified_names for name in local_names):
                    return False
                bound_artists = await self._repo.list_artists_by_musicbrainz_id(match.id)
                if any(bound.id != artist_id for bound in bound_artists):
                    return False

            await self._add_aliases_safely_locked(
                artist_id, tuple((name, "musicbrainz") for name in (*names, match.sort_name)),
            )
            if mbid:
                return True

            conflicts = await self._find_identity_artists(artist_identity_candidates(match.name))
            if any(conflict.id != artist_id for conflict in conflicts):
                return False
            await self._repo.bind_musicbrainz_artist(
                artist_id,
                musicbrainz_id=match.id,
                name=match.name,
                normalized_name=normalize_artist_name(match.name),
            )
            return True

    async def _merge_musicbrainz_duplicates(
        self,
        client: httpx.AsyncClient,
        artist: ArtistInfo,
        match: MusicBrainzArtist,
        user_agent: str,
    ) -> ArtistInfo | None:
        names = (match.name, *match.aliases)
        verified_names = {normalize_artist_name(name) for name in names}
        candidates = await self._find_identity_artists(_identity_candidates_for_names(names))
        independently_verified: dict[int, str] = {}
        for candidate in candidates:
            if candidate.id == artist.id or (candidate.external_ids or {}).get("musicbrainz"):
                continue
            if not any(
                normalize_artist_name(name) in verified_names
                for name in artist_identity_candidates(candidate.name)
            ):
                continue
            await asyncio.sleep(1)
            detail = await _lookup_musicbrainz_artist(
                client,
                ArtistInfo(candidate.id, candidate.name, candidate.normalized_name, ()),
                candidate.name,
                user_agent,
            )
            if detail is not None and detail.id == match.id:
                independently_verified[candidate.id] = candidate.name

        async with (
            self._musicbrainz_enrichment_lock,
            self._local_artist_creation_lock,
            self._alias_write_lock,
        ):
            current = await self._repo.get_artist(artist.id)
            if current is None or current.name != artist.name:
                return None
            current_mbid = (current.external_ids or {}).get("musicbrainz")
            if current_mbid not in (None, "", match.id):
                return None
            bound = {
                row.id: row for row in await self._repo.list_artists_by_musicbrainz_id(match.id)
            }
            duplicates = {**bound, current.id: current}
            for artist_id, verified_name in independently_verified.items():
                row = await self._repo.get_artist(artist_id)
                if row is not None and row.name == verified_name and not (
                    row.external_ids or {}
                ).get("musicbrainz"):
                    duplicates[row.id] = row
            if len(duplicates) < 2:
                return None

            canonical_matches = await self._find_identity_artists(
                artist_identity_candidates(match.name)
            )
            if any(row.id not in duplicates for row in canonical_matches):
                return None
            target = min(
                duplicates.values(),
                key=lambda row: (row.id not in bound, row.name != match.name, row.id),
            )
            sources = tuple(sorted(duplicates.keys() - {target.id}))
            await self._repo.merge_artist_records(
                target.id, sources, musicbrainz_id=match.id, canonical_name=match.name,
            )
            self._musicbrainz_enriched_artist_ids.difference_update(sources)
            await self._add_aliases_safely_locked(
                target.id, tuple((name, "musicbrainz") for name in (*names, match.sort_name)),
            )
            logger.info("Merged MusicBrainz artist %s: %s -> %s", match.id, sources, target.id)
            return await self._get_artist_info(target.id)

    async def list_artists(self) -> list[ArtistInfo]:
        """List all artists with their aliases."""
        artists = await self._repo.list_all_artists()
        result = []
        for artist in artists:
            aliases = await self._repo.list_artist_aliases(artist.id)
            result.append(
                ArtistInfo(
                    id=artist.id,
                    name=artist.name,
                    normalized_name=artist.normalized_name,
                    aliases=tuple(a for a in aliases if a != artist.name),
                    musicbrainz_id=(artist.external_ids or {}).get("musicbrainz"),
                )
            )
        return result

    def resolve_metadata_artist(self, metadata: TrackMetadata) -> TrackMetadata:
        """Resolve the artist in a TrackMetadata to its canonical name.

        Does NOT perform async lookups -- returns quickly if already canonical.
        To do a full async resolve, call get_canonical_name separately.
        This is a convenience for cases where the name is already canonical.
        """
        if not metadata.artist:
            return metadata
        return TrackMetadata(
            title=metadata.title,
            artist=metadata.artist,
            album=metadata.album,
            album_artist=metadata.album_artist,
            year=metadata.year,
            track_number=metadata.track_number,
            lyrics=metadata.lyrics,
            cover_url=metadata.cover_url,
            has_cover=metadata.has_cover,
            extra=metadata.extra,
        )

    # -- Internal --

    async def _find_identity_artists(self, candidates: tuple[str, ...]) -> list[Any]:
        aliases = _unique_exact_artist_names(candidates)
        normalized_names = tuple(
            dict.fromkeys(
                normalized
                for candidate in aliases
                if (normalized := normalize_artist_name(candidate))
            )
        )
        return await self._repo.list_artists_by_identity_candidates(
            aliases=aliases,
            normalized_names=normalized_names,
        )

    def _select_identity_artist(
        self,
        artists: list[Any],
        *,
        candidates: tuple[str, ...],
        fallback: str,
    ) -> Any:
        exact_matches = [artist for artist in artists if artist.name == fallback]
        selected = min(exact_matches or artists, key=lambda artist: artist.id)
        if len(artists) > 1:
            logger.warning(
                "Artist identity conflict: candidates=%s, matches=%s, selected_id=%s, "
                "selected_name=%r",
                candidates,
                [(artist.id, artist.name) for artist in artists],
                selected.id,
                selected.name,
            )
        return selected

    async def _ensure_artist_local(
        self,
        name: str,
        *,
        source: str,
        external_ids: dict[str, str] | None = None,
        identity_names: tuple[str, ...] | None = None,
    ) -> tuple[ArtistInfo, bool]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Artist name cannot be empty")
        lookup_names = _unique_exact_artist_names(
            (clean_name, *(identity_names or ()))
        )
        candidates = _identity_candidates_for_names(lookup_names)
        if not candidates:
            raise ValueError("Artist name cannot be empty")

        async with self._local_artist_creation_lock:
            matches = await self._find_identity_artists(candidates)
            if matches:
                artist = self._select_identity_artist(
                    matches,
                    candidates=candidates,
                    fallback=clean_name,
                )
                created = False
            else:
                artist = await self._repo.create_artist(
                    name=clean_name,
                    normalized_name=normalize_artist_name(clean_name),
                    external_ids=external_ids or {},
                )
                created = True
            alias_names = _unique_exact_artist_names((artist.name, *candidates))
            await self._add_aliases_safely(
                artist.id,
                tuple(
                    (
                        alias,
                        "primary" if alias == artist.name else source,
                    )
                    for alias in alias_names
                ),
            )
            return await self._get_artist_info(artist.id), created

    async def _add_aliases_safely(
        self,
        artist_id: int,
        aliases: tuple[tuple[str, str], ...],
    ) -> None:
        async with self._alias_write_lock:
            await self._add_aliases_safely_locked(artist_id, aliases)

    async def _add_aliases_safely_locked(
        self,
        artist_id: int,
        aliases: tuple[tuple[str, str], ...],
    ) -> None:
        alias_sources: dict[str, str] = {}
        for alias, source in aliases:
            alias_name = alias.strip()
            if alias_name and alias_name not in alias_sources:
                alias_sources[alias_name] = source
        if not alias_sources:
            return

        current_aliases = set(await self._repo.list_artist_aliases(artist_id))
        candidate_map = {
            alias: artist_identity_candidates(alias)
            for alias in alias_sources
        }
        lookup_aliases = _unique_exact_artist_names(
            tuple(
                candidate
                for candidates in candidate_map.values()
                for candidate in candidates
            )
        )
        owners = await self._repo.list_artist_alias_owners(
            tuple(dict.fromkeys(normalize_artist_name(name) for name in lookup_aliases))
        )
        matching_artists = await self._find_identity_artists(lookup_aliases)
        safe_aliases: list[tuple[str, str]] = []
        for alias, source in alias_sources.items():
            if alias in current_aliases:
                continue
            candidates = candidate_map[alias]
            normalized_candidates = {
                normalized
                for candidate in candidates
                if (normalized := normalize_artist_name(candidate))
            }
            owner_ids = {
                owner_id
                for candidate in normalized_candidates
                for owner_id in owners.get(candidate, ())
            }
            owner_ids.update(
                artist.id
                for artist in matching_artists
                if artist.normalized_name in normalized_candidates
            )
            conflicting_ids = sorted(owner_ids - {artist_id})
            if conflicting_ids:
                logger.warning(
                    "Artist alias conflict skipped: artist_id=%s, alias=%r, source=%s, "
                    "owner_ids=%s",
                    artist_id,
                    alias,
                    source,
                    conflicting_ids,
                )
                continue
            safe_aliases.append((alias, source))
            current_aliases.add(alias)
        await self._repo.add_aliases(artist_id, tuple(safe_aliases))

    async def _get_artist_info(self, artist_id: int) -> ArtistInfo:
        artist = await self._repo.get_artist(artist_id)
        if artist is None:
            msg = f"Artist {artist_id} not found after creation"
            raise RuntimeError(msg)
        aliases = await self._repo.list_artist_aliases(artist_id)
        return ArtistInfo(
            id=artist.id,
            name=artist.name,
            normalized_name=artist.normalized_name,
            aliases=tuple(a for a in aliases if a != artist.name),
            musicbrainz_id=(artist.external_ids or {}).get("musicbrainz"),
        )

    async def _enrich_artist_from_musicbrainz(
        self,
        artist: ArtistInfo,
        *,
        lookup_name: str,
        library_revision: int,
    ) -> ArtistInfo:
        async with self._musicbrainz_enrichment_lock:
            if library_revision != self._library_revision:
                raise RuntimeError("Artist library was cleared during enrichment.")
            if artist.id in self._musicbrainz_enriched_artist_ids:
                return await self._get_artist_info(artist.id)
            if await self._repo.get_artist(artist.id) is None:
                candidates = artist_identity_candidates(artist.name)
                matches = await self._find_identity_artists(candidates)
                if not matches:
                    raise ValueError("Artist not found")
                target = self._select_identity_artist(
                    matches, candidates=candidates, fallback=artist.name,
                )
                artist = await self._get_artist_info(target.id)
                if artist.id in self._musicbrainz_enriched_artist_ids:
                    return artist
            loop = asyncio.get_running_loop()
            delay = 1.0 - (loop.time() - self._last_musicbrainz_enrichment_at)
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(10.0, connect=5.0)
                ) as client:
                    match = await asyncio.wait_for(
                        _lookup_musicbrainz_artist(
                            client, artist, lookup_name, self._musicbrainz_user_agent,
                        ),
                        timeout=15,
                    )
            except TimeoutError:
                logger.debug("MusicBrainz enrichment timed out for %r", lookup_name)
                match = None
            self._last_musicbrainz_enrichment_at = loop.time()
            if match is not None:
                await self._apply_musicbrainz_artist(artist.id, match)
            self._musicbrainz_enriched_artist_ids.add(artist.id)
            return await self._get_artist_info(artist.id)


def _musicbrainz_artist_names(artist: dict[str, Any]) -> set[str]:
    names = {(artist.get("name") or "").strip()}
    names.update((alias.get("name") or "").strip() for alias in artist.get("aliases") or [])
    names.discard("")
    return names


async def _lookup_musicbrainz_artist(
    client: httpx.AsyncClient, artist: ArtistInfo, lookup_name: str, user_agent: str,
) -> MusicBrainzArtist | None:
    if artist.musicbrainz_id:
        return await _fetch_musicbrainz_detail(client, artist.musicbrainz_id, user_agent)

    local_names = {
        normalize_artist_name(name) for name in artist_identity_candidates(artist.name)
    }
    names = _identity_candidates_for_names((lookup_name, artist.name))
    for name in names:
        match = await _search_musicbrainz_artist(client, name, user_agent)
        if match and any(
            normalize_artist_name(name) in local_names for name in (match.name, *match.aliases)
        ):
            return match
    return None


async def _search_musicbrainz_artist(
    client: httpx.AsyncClient, name: str, user_agent: str,
) -> MusicBrainzArtist | None:
    normalized_name = normalize_artist_name(name)
    if len(normalized_name) < 2:
        return None

    headers = {"User-Agent": user_agent}
    search_url = "https://musicbrainz.org/ws/2/artist/"
    for query in (f'artist:"{name}"', f'alias:"{name}"', name):
        try:
            response = await client.get(
                search_url,
                params={"query": query, "limit": "5", "fmt": "json"},
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.debug("MusicBrainz search failed for %r using %r: %s", name, query, exc)
            continue

        matches = [
            candidate
            for candidate in data.get("artists") or []
            if candidate.get("id") and any(
                normalize_artist_name(candidate_name) == normalized_name
                for candidate_name in _musicbrainz_artist_names(candidate)
            )
        ]
        for candidate in sorted(matches, key=lambda item: item.get("score") or 0, reverse=True):
            detail = await _fetch_musicbrainz_detail(client, candidate["id"], user_agent)
            if detail is None:
                return None
            if any(
                normalize_artist_name(candidate_name) == normalized_name
                for candidate_name in (detail.name, *detail.aliases)
            ):
                return detail
    return None


async def _fetch_musicbrainz_detail(
    client: httpx.AsyncClient, musicbrainz_id: str, user_agent: str,
) -> MusicBrainzArtist | None:
    try:
        response = await client.get(
            f"https://musicbrainz.org/ws/2/artist/{musicbrainz_id}",
            params={"inc": "aliases", "fmt": "json"},
            headers={"User-Agent": user_agent},
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("MusicBrainz detail fetch failed for %s: %s", musicbrainz_id, exc)
        return None

    name = (data.get("name") or "").strip()
    if not name or data.get("id") != musicbrainz_id:
        return None
    aliases = _musicbrainz_artist_names(data)
    sort_name = (data.get("sort-name") or "").strip()

    expanded = _unique_exact_artist_names(
        tuple(
            variant
            for alias in sorted(aliases)
            for variant in (alias, _t2s.convert(alias), _s2t.convert(alias))
        )
    )
    return MusicBrainzArtist(
        musicbrainz_id, name, tuple(alias for alias in expanded if alias != name), sort_name,
    )
