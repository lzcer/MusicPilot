from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import String, and_, case, delete, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from musicpilot.core.artist import normalize_artist_name, split_artist_credit
from musicpilot.core.artist_directory import remap_library_path
from musicpilot.core.defaults import DEFAULT_SEARCH_EXCLUDE_KEYWORDS
from musicpilot.core.metadata import normalize_title
from musicpilot.infra.db.models import (
    AlbumIdentityAnchor,
    AlbumIdentityLocation,
    Artist,
    ArtistAlias,
    DownloaderConfig,
    IndexerSite,
    MediaFile,
    MediaServerConfig,
    MusicLibraryTrack,
    MusicPlatformConnection,
    NotifierChannel,
    Playlist,
    PlaylistLibrarySyncBinding,
    PlaylistTrack,
    Subscription,
    SystemSetting,
    SystemTask,
    SystemTaskResourceLease,
    TorrentRecord,
    TorrentRecordItem,
)
from musicpilot.infra.db.session import Database
from musicpilot.ports.media_server import MediaServerPlaybackStats
from musicpilot.ports.metadata import TrackMetadata

DEFAULT_SYSTEM_SETTINGS: dict[str, Any] = {
    "proxy": {},
    "discovery": {"lastfm_api_key": ""},
    "scraping": {
        "max_scrape_attempt": False,
        "ai_enabled": False,
        "auto_organize": "downloader",
        "directory_monitor_mode": "native",
        "directory_monitor_poll_interval_seconds": 60,
        "directory_monitor_notification_delay_seconds": 10,
        "track_version_control": False,
    },
    "search": {
        "ai_enabled": False,
        "exclude_keywords": DEFAULT_SEARCH_EXCLUDE_KEYWORDS,
        "minimum_seeders": 1,
        "auto_select_max_size_mb": 0,
        "metadata_concurrency": 3,
    },
}
LIBRARY_STORAGE_SNAPSHOT_KEY = "library_storage_snapshot"
MUSIC_LIBRARY_SYNC_RECOVERY_KEY = "music_library_sync_recovery"

logger = logging.getLogger(__name__)
SLOW_DB_OPERATION_SECONDS = float(os.getenv("MP_SLOW_DB_OPERATION_SECONDS", "0.5"))
SLOW_SYSTEM_TASK_SECONDS = int(os.getenv("MP_SLOW_SYSTEM_TASK_SECONDS", "300"))
SYSTEM_TASK_EXECUTION_MODE_KEY = "_musicpilot_execution_mode"
SYSTEM_TASK_EXECUTION_MODE_EXCLUSIVE = "exclusive"
PLAYLIST_TRACK_ACTIVE_STATUSES = {
    "queue", "searching", "submitted", "downloading", "completed", "refreshing_library",
}
PLAYLIST_TRACK_RETRYABLE_STATUSES = {"failed", "not_found", "deleted", "source_directory_not_found"}


def _playlist_track_id_batches(track_ids: Iterable[int]) -> Iterator[list[int]]:
    ids = list(track_ids)
    for offset in range(0, len(ids), 500):
        yield ids[offset:offset + 500]


def _torrent_ai_processing() -> ColumnElement[bool]:
    return or_(
        TorrentRecord.payload["ai_torrent_pending"].as_boolean().is_(True),
        TorrentRecord.payload["ai_torrent_files"].as_string().is_not(None),
    )


def _completed_download_needs_processing() -> ColumnElement[bool]:
    completed_mode = TorrentRecord.payload["auto_organize_mode"].as_string()
    return or_(completed_mode.is_(None), completed_mode != "directory", _torrent_ai_processing())


def _active_torrent_record() -> ColumnElement[bool]:
    return or_(
        TorrentRecord.status.in_(("queued", "submitted", "downloading", "refreshing_library")),
        and_(
            TorrentRecord.status == "completed",
            _completed_download_needs_processing(),
        ),
    )


def _retryable_torrent_record() -> ColumnElement[bool]:
    active_processing = select(SystemTask.id).where(
        SystemTask.task_type.in_((
            "DOWNLOAD_TORRENT_SCRAPE", "DOWNLOAD_TORRENT_ORGANIZE", "DOWNLOAD_FINALIZE_LIBRARY",
        )),
        SystemTask.payload["torrent_record_id"].as_integer() == TorrentRecord.id,
        SystemTask.status.in_(("WAIT", "RUNNING")),
    ).exists()
    return and_(
        TorrentRecord.status == "failed",
        TorrentRecord.payload["ai_torrent_review_failed"].as_boolean().is_(True),
        TorrentRecord.payload["ai_torrent_files"].as_string().is_not(None),
        ~active_processing,
    )


def _library_refresh_retryable_torrent_record() -> ColumnElement[bool]:
    active_processing = select(SystemTask.id).where(
        SystemTask.task_type.in_((
            "DOWNLOAD_REFRESH_LIBRARY", "DOWNLOAD_FINALIZE_LIBRARY",
            "DOWNLOAD_TORRENT_SCRAPE", "DOWNLOAD_TORRENT_ORGANIZE",
        )),
        SystemTask.payload["torrent_record_id"].as_integer() == TorrentRecord.id,
        SystemTask.status.in_(("WAIT", "RUNNING")),
    ).exists()
    non_terminal_item = select(TorrentRecordItem.id).where(
        TorrentRecordItem.torrent_record_id == TorrentRecord.id,
        TorrentRecordItem.status.not_in(("organized", "organize_skipped")),
    ).exists()
    has_item = select(TorrentRecordItem.id).where(
        TorrentRecordItem.torrent_record_id == TorrentRecord.id,
    ).exists()
    return and_(
        or_(
            TorrentRecord.status == "source_directory_not_found",
            and_(
                TorrentRecord.status == "failed",
                has_item,
                ~non_terminal_item,
            ),
        ),
        TorrentRecord.payload["ai_torrent_review_failed"].as_boolean().is_not(True),
        ~active_processing,
    )


def _playlist_track_download_active() -> ColumnElement[bool]:
    linked_download = select(TorrentRecord.id).where(
        TorrentRecord.id == PlaylistTrack.torrent_record_id, _active_torrent_record()
    ).exists()
    return or_(PlaylistTrack.download_status.in_(PLAYLIST_TRACK_ACTIVE_STATUSES), linked_download)


def _active_playlist_tracks(playlist_id: int) -> ColumnElement[bool]:
    return (
        select(PlaylistTrack.id)
        .where(
            PlaylistTrack.playlist_id == playlist_id,
            _playlist_track_download_active(),
        )
        .exists()
    )


def _playlist_jobs(playlist_id: int) -> ColumnElement[bool]:
    return and_(
        SystemTask.task_type == "PLAYLIST_TRACK_DOWNLOAD",
        SystemTask.payload["playlist_id"].as_integer() == playlist_id,
    )


def _active_playlist_jobs(playlist_id: int) -> ColumnElement[bool]:
    return (
        select(SystemTask.id)
        .where(_playlist_jobs(playlist_id), SystemTask.status.in_(("WAIT", "RUNNING")))
        .exists()
    )


@dataclass(frozen=True, slots=True)
class MusicLibraryPageSyncResult:
    total: int
    written: int
    unchanged: int
    changed_track_ids: tuple[int, ...]


def _artist_credit_keys(credit: str) -> set[str]:
    return {normalize_artist_name(name) for name in (credit, *split_artist_credit(credit))} - {""}


def _artist_search_condition(query: str) -> ColumnElement[bool]:
    pattern = f"%{query}%"
    normalized_pattern = f"%{normalize_artist_name(query)}%"
    alias_artist_ids = select(ArtistAlias.artist_id).where(
        or_(
            ArtistAlias.alias.ilike(pattern),
            ArtistAlias.normalized_alias.ilike(normalized_pattern),
        )
    )
    return or_(
        Artist.name.ilike(pattern),
        Artist.normalized_name.ilike(normalized_pattern),
        Artist.id.in_(alias_artist_ids),
    )


def _optional_nonnegative_int(value: object) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _music_library_play_frequency(
    rows: list[MusicLibraryTrack],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    songs = []
    artist_counts: Counter[str] = Counter()
    artist_names: dict[str, str] = {}
    for row in rows:
        payload = row.raw_payload if isinstance(row.raw_payload, dict) else {}
        play_count = _optional_nonnegative_int(
            payload.get("playCount", payload.get("play_count"))
        )
        if play_count <= 0:
            continue
        songs.append(
            {
                "id": row.navidrome_id,
                "title": row.title,
                "artist": row.artist,
                "album": row.album,
                "play_count": play_count,
            }
        )
        for artist_name in split_artist_credit(row.artist):
            key = normalize_artist_name(artist_name)
            if not key:
                continue
            artist_counts[key] += play_count
            artist_names.setdefault(key, artist_name)
    songs.sort(key=lambda item: (-item["play_count"], item["title"].casefold(), item["id"]))
    artists = [
        {"name": artist_names[key], "play_count": count}
        for key, count in sorted(
            artist_counts.items(),
            key=lambda item: (-item[1], artist_names[item[0]].casefold()),
        )
    ]
    return songs, artists


def _elapsed_ms(started_at: float) -> float:
    return (time.perf_counter() - started_at) * 1000


def _log_slow_db_operation(operation: str, started_at: float, **fields: Any) -> None:
    elapsed_ms = _elapsed_ms(started_at)
    if elapsed_ms < SLOW_DB_OPERATION_SECONDS * 1000:
        return
    details = " ".join(f"{key}={value!r}" for key, value in fields.items())
    logger.warning(
        "Slow DB operation: operation=%s elapsed_ms=%.1f %s",
        operation,
        elapsed_ms,
        details,
    )


class SqlAlchemyMediaRepository:
    def __init__(self, database: Database) -> None:
        self.database = database
        self._settings_lock = asyncio.Lock()

    async def get_album_identity_anchor_by_location(
        self,
        *,
        media_server_id: str,
        library_directory_key: str,
    ) -> AlbumIdentityAnchor | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(AlbumIdentityAnchor)
                .join(
                    AlbumIdentityLocation,
                    AlbumIdentityLocation.anchor_id == AlbumIdentityAnchor.id,
                )
                .where(
                    AlbumIdentityLocation.media_server_id == media_server_id,
                    AlbumIdentityLocation.library_directory_key == library_directory_key,
                )
                .limit(1)
            )
            return result.scalars().first()

    async def list_album_identity_anchors(
        self,
        *,
        media_server_id: str,
        normalized_album_name: str,
    ) -> list[AlbumIdentityAnchor]:
        async with self.database.session() as session:
            result = await session.execute(
                select(AlbumIdentityAnchor)
                .where(
                    AlbumIdentityAnchor.media_server_id == media_server_id,
                    AlbumIdentityAnchor.normalized_album_name == normalized_album_name,
                )
                .order_by(AlbumIdentityAnchor.id)
            )
            return list(result.scalars().all())

    async def create_album_identity_anchor(
        self,
        *,
        media_server_id: str,
        library_directory_key: str,
        album_name: str,
        normalized_album_name: str,
        album_artist: str | None,
        normalized_album_artist: str | None,
        musicbrainz_album_id: str | None,
        album_version: str | None,
        release_date: str | None,
        source: str,
    ) -> AlbumIdentityAnchor:
        async with self.database.session() as session:
            anchor = AlbumIdentityAnchor(
                media_server_id=media_server_id,
                album_name=album_name,
                normalized_album_name=normalized_album_name,
                album_artist=album_artist,
                normalized_album_artist=normalized_album_artist,
                musicbrainz_album_id=musicbrainz_album_id,
                album_version=album_version,
                release_date=release_date,
                source=source,
            )
            session.add(anchor)
            await session.flush()
            session.add(
                AlbumIdentityLocation(
                    anchor_id=anchor.id,
                    media_server_id=media_server_id,
                    library_directory_key=library_directory_key,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                result = await session.execute(
                    select(AlbumIdentityAnchor)
                    .join(
                        AlbumIdentityLocation,
                        AlbumIdentityLocation.anchor_id == AlbumIdentityAnchor.id,
                    )
                    .where(
                        AlbumIdentityLocation.media_server_id == media_server_id,
                        AlbumIdentityLocation.library_directory_key
                        == library_directory_key,
                    )
                    .limit(1)
                )
                existing = result.scalars().first()
                if existing is not None:
                    return existing
                raise
            await session.refresh(anchor)
            return anchor

    async def bind_album_identity_location(
        self,
        *,
        anchor_id: int,
        media_server_id: str,
        library_directory_key: str,
    ) -> AlbumIdentityAnchor:
        async with self.database.session() as session:
            session.add(
                AlbumIdentityLocation(
                    anchor_id=anchor_id,
                    media_server_id=media_server_id,
                    library_directory_key=library_directory_key,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
            result = await session.execute(
                select(AlbumIdentityAnchor)
                .join(
                    AlbumIdentityLocation,
                    AlbumIdentityLocation.anchor_id == AlbumIdentityAnchor.id,
                )
                .where(
                    AlbumIdentityLocation.media_server_id == media_server_id,
                    AlbumIdentityLocation.library_directory_key == library_directory_key,
                )
                .limit(1)
            )
            anchor = result.scalars().first()
            if anchor is None:
                raise RuntimeError("Album identity location could not be persisted.")
            return anchor

    async def update_album_identity_anchor(
        self,
        anchor_id: int,
        *,
        album_name: str,
        normalized_album_name: str,
        album_artist: str | None,
        normalized_album_artist: str | None,
        musicbrainz_album_id: str | None,
        album_version: str | None,
        release_date: str | None,
        source: str,
    ) -> AlbumIdentityAnchor | None:
        async with self.database.session() as session:
            anchor = await session.get(AlbumIdentityAnchor, anchor_id)
            if anchor is None:
                return None
            anchor.album_name = album_name
            anchor.normalized_album_name = normalized_album_name
            anchor.album_artist = album_artist
            anchor.normalized_album_artist = normalized_album_artist
            anchor.musicbrainz_album_id = musicbrainz_album_id
            anchor.album_version = album_version
            anchor.release_date = release_date
            anchor.source = source
            await session.commit()
            await session.refresh(anchor)
            return anchor

    async def record_processed_media(
        self,
        *,
        torrent_hash: str,
        source_path: Path,
        library_path: Path,
        metadata: TrackMetadata,
    ) -> None:
        async with self.database.session() as session:
            result = await session.execute(
                select(MediaFile).where(MediaFile.library_path == str(library_path))
            )
            media_file = result.scalars().first()
            if media_file is None:
                media_file = MediaFile(
                    torrent_hash=torrent_hash,
                    source_path=str(source_path),
                    library_path=str(library_path),
                )
                session.add(media_file)

            media_file.torrent_hash = torrent_hash
            media_file.source_path = str(source_path)
            media_file.title = metadata.title
            media_file.artist = metadata.artist
            media_file.album = metadata.album
            media_file.year = metadata.year
            media_file.track_number = metadata.track_number
            media_file.operation_type = "mapped"
            media_file.status = "success"
            media_file.error_message = None
            media_file.operation_reason = "下载处理流程已创建硬链接"
            media_file.metadata_payload = asdict(metadata)
            await session.commit()

    async def record_scraping_result(
        self,
        *,
        torrent_hash: str | None,
        source_path: Path,
        library_path: Path | None,
        operation_type: str = "mapped",
        operation_reason: str | None = None,
        metadata: TrackMetadata,
        status: str,
        error_message: str | None = None,
        reviewed_item_id: int | None = None,
    ) -> None:
        operation_started_at = time.perf_counter()
        result_path = str(library_path) if library_path is not None else None
        async with self.database.session() as session:
            media_file = None
            failed_file = None
            if reviewed_item_id is not None:
                failed_file = await session.scalar(select(MediaFile).where(
                    MediaFile.torrent_hash == torrent_hash,
                    MediaFile.source_path == str(source_path),
                    MediaFile.status == "failed",
                ))
                if status == "failed":
                    result_path = None
            if result_path is not None:
                result = await session.execute(
                    select(MediaFile).where(MediaFile.library_path == result_path)
                )
                media_file = result.scalars().first()
            if media_file is None:
                media_file = failed_file
            elif failed_file is not None and failed_file.id != media_file.id:
                await session.delete(failed_file)
            if media_file is None and reviewed_item_id is None:
                result = await session.execute(
                    select(MediaFile).where(MediaFile.source_path == str(source_path))
                )
                media_file = result.scalars().first()
            if media_file is None:
                media_file = MediaFile(
                    torrent_hash=torrent_hash,
                    source_path=str(source_path),
                    library_path=result_path,
                )
                session.add(media_file)

            media_file.torrent_hash = torrent_hash
            media_file.source_path = str(source_path)
            media_file.library_path = result_path
            media_file.operation_type = operation_type
            media_file.operation_reason = operation_reason
            media_file.title = metadata.title
            media_file.artist = metadata.artist
            media_file.album = metadata.album
            media_file.year = metadata.year
            media_file.track_number = metadata.track_number
            media_file.status = status
            media_file.error_message = error_message
            media_file.metadata_payload = asdict(metadata)
            if reviewed_item_id is not None and status in {"success", "skipped"}:
                item = await session.scalar(
                    select(TorrentRecordItem)
                    .join(TorrentRecord, TorrentRecord.id == TorrentRecordItem.torrent_record_id)
                    .where(TorrentRecordItem.id == reviewed_item_id,
                           TorrentRecord.torrent_hash == torrent_hash)
                )
                if item is not None:
                    item.status = "organized" if status == "success" else "organize_skipped"
                    item.metadata_title = metadata.title
                    item.metadata_artist = metadata.artist
                    item.metadata_album = metadata.album
                    item.metadata_payload = media_file.metadata_payload
                    item.last_error = error_message
            commit_started_at = time.perf_counter()
            await session.commit()
            _log_slow_db_operation(
                "record_scraping_result.commit",
                commit_started_at,
                status=status,
                torrent_hash=torrent_hash,
                source_path=str(source_path),
            )
        _log_slow_db_operation(
            "record_scraping_result.total",
            operation_started_at,
            status=status,
            torrent_hash=torrent_hash,
            source_path=str(source_path),
        )

    async def mark_torrent_completed(
        self,
        *,
        torrent_hash: str,
        save_path: Path | None,
        auto_organize: str = "downloader",
        ai_torrent: bool = False,
    ) -> TorrentRecord:
        async with self.database.session() as session:
            result = await session.execute(
                update(TorrentRecord)
                .where(
                    TorrentRecord.torrent_hash == torrent_hash,
                    TorrentRecord.completed_at.is_(None),
                    TorrentRecord.status.not_in((
                        "completed", "refreshing_library", "library_refreshed",
                        "library_refresh_skipped",
                    )),
                )
                .values(progress=1.0)
                .returning(TorrentRecord)
            )
            record = result.scalar_one_or_none()
            if record is None:
                existing: TorrentRecord | None = await session.scalar(
                    select(TorrentRecord).where(TorrentRecord.torrent_hash == torrent_hash)
                )
                if existing is not None:
                    return existing
                record = TorrentRecord(
                    torrent_hash=torrent_hash,
                    name=torrent_hash,
                    download_url="",
                )
                session.add(record)
            record.status = "completed"
            record.progress = 1.0
            if save_path is not None:
                record.save_path = str(save_path)
            record.completed_at = datetime.now(UTC)
            payload = dict(record.payload or {})
            payload["auto_organize_mode"] = auto_organize
            if auto_organize == "directory":
                payload["ai_torrent_pending"] = ai_torrent
            record.payload = payload
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(TorrentRecord).where(TorrentRecord.torrent_hash == torrent_hash)
                )
                if existing is None or existing.completed_at is None:
                    raise
                return existing
            await session.refresh(record)
            return record

    async def list_downloaders(self) -> list[DownloaderConfig]:
        async with self.database.session() as session:
            result = await session.execute(select(DownloaderConfig).order_by(DownloaderConfig.name))
            return list(result.scalars().all())

    async def default_downloader(self) -> DownloaderConfig | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(DownloaderConfig)
                .where(DownloaderConfig.enabled.is_(True), DownloaderConfig.is_default.is_(True))
                .order_by(DownloaderConfig.updated_at.desc())
            )
            return result.scalars().first()

    async def get_downloader(self, downloader_id: str) -> DownloaderConfig | None:
        async with self.database.session() as session:
            return await session.get(DownloaderConfig, downloader_id)

    async def delete_downloader(self, downloader_id: str) -> bool:
        async with self.database.session() as session:
            row = await session.get(DownloaderConfig, downloader_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def upsert_downloader(
        self,
        *,
        downloader_id: str | None = None,
        payload: dict[str, Any],
    ) -> DownloaderConfig:
        async with self.database.session() as session:
            row = await session.get(DownloaderConfig, downloader_id) if downloader_id else None
            if row is None:
                row = DownloaderConfig(name=str(payload.get("name") or "qBittorrent"), base_url="")
                session.add(row)
            _assign_config_fields(
                row,
                payload,
                (
                    "name",
                    "type",
                    "base_url",
                    "username",
                    "download_path",
                    "local_path",
                    "listen_mode",
                    "monitor_tag",
                    "is_default",
                    "enabled",
                ),
            )
            if payload.get("password"):
                row.password = str(payload["password"])
            if row.is_default:
                await session.flush()
                await _clear_other_defaults(session, DownloaderConfig, row.id)
            await session.commit()
            await session.refresh(row)
            return row

    async def list_media_servers(self) -> list[MediaServerConfig]:
        async with self.database.session() as session:
            result = await session.execute(
                select(MediaServerConfig).order_by(MediaServerConfig.name)
            )
            return list(result.scalars().all())

    async def get_media_server(self, server_id: str) -> MediaServerConfig | None:
        async with self.database.session() as session:
            return await session.get(MediaServerConfig, server_id)

    async def delete_media_server(self, server_id: str) -> bool:
        async with self.database.session() as session:
            row = await session.get(MediaServerConfig, server_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def default_media_server(self) -> MediaServerConfig | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(MediaServerConfig)
                .where(MediaServerConfig.enabled.is_(True))
                .order_by(MediaServerConfig.is_default.desc(), MediaServerConfig.updated_at.desc())
            )
            return result.scalars().first()

    async def upsert_media_server(
        self,
        *,
        server_id: str | None = None,
        payload: dict[str, Any],
    ) -> MediaServerConfig:
        async with self.database.session() as session:
            row = await session.get(MediaServerConfig, server_id) if server_id else None
            if row is None:
                row = MediaServerConfig(name=str(payload.get("name") or "Navidrome"), base_url="")
                session.add(row)
            _assign_config_fields(
                row,
                payload,
                ("name", "type", "base_url", "api_key", "username", "is_default", "enabled"),
            )
            if payload.get("password"):
                row.password = str(payload["password"])
            if row.is_default:
                await session.flush()
                await _clear_other_defaults(session, MediaServerConfig, row.id)
            await session.commit()
            await session.refresh(row)
            return row

    async def list_notifiers(self) -> list[NotifierChannel]:
        async with self.database.session() as session:
            result = await session.execute(            
                select(NotifierChannel).order_by(NotifierChannel.name)
            )
            return list(result.scalars().all())

    async def get_notifier(self, notifier_id: str) -> NotifierChannel | None:
        async with self.database.session() as session:
            return await session.get(NotifierChannel, notifier_id)

    async def delete_notifier(self, notifier_id: str) -> bool:
        async with self.database.session() as session:
            row = await session.get(NotifierChannel, notifier_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def upsert_notifier(
        self,
        *,
        notifier_id: str | None = None,
        payload: dict[str, Any],
    ) -> NotifierChannel:
        async with self.database.session() as session:
            row = await session.get(NotifierChannel, notifier_id) if notifier_id else None
            if row is None:
                row = NotifierChannel(name=str(payload.get("name") or "Telegram Bot"))
                session.add(row)
            _assign_config_fields(
                row,
                payload,
                (
                    "name",
                    "type",
                    "webhook_url",
                    "chat_ids",
                    "use_proxy",
                    "enable_download_notify",
                    "enable_library_notify",
                    "enabled",
                ),
            )
            if payload.get("bot_token"):
                row.bot_token = str(payload["bot_token"])
            await session.commit()
            await session.refresh(row)
            return row

    async def get_system_settings(self) -> dict[str, Any]:
        async with self.database.session() as session:
            rows = await session.scalars(
                select(SystemSetting).where(SystemSetting.key.in_(("runtime", "ai")))
            )
            sections = {row.key: row.value for row in rows}
            result = _merge_system_settings_defaults(sections.get("runtime"))
            if "ai" in sections:
                result["ai"] = sections["ai"]
            return result

    async def save_ai_settings(self, payload: dict[str, Any]) -> None:
        async with self.database.session() as session:
            await session.merge(SystemSetting(key="ai", value=payload))
            await session.commit()

    async def update_system_settings(
        self, payload: dict[str, Any], *, merge_sections: bool = False
    ) -> dict[str, Any]:
        async with self._settings_lock, self.database.session() as session:
            row = await session.get(SystemSetting, "runtime")
            if row is None:
                row = SystemSetting(key="runtime", value={})
                session.add(row)
            current = dict(row.value or {})
            for key, value in payload.items():
                if merge_sections and isinstance(value, dict):
                    current[key] = {**(current.get(key) or {}), **value}
                else:
                    current[key] = value
            current.pop("ai", None)
            row.value = current
            await session.commit()
        return await self.get_system_settings()

    async def get_music_library_sync_recovery(self) -> bool:
        try:
            async with self.database.session() as session:
                row = await session.get(SystemSetting, MUSIC_LIBRARY_SYNC_RECOVERY_KEY)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Music library sync recovery state could not be read; "
                "assuming incomplete: %s",
                exc,
            )
            return True
        if row is None:
            return False
        value = row.value
        incomplete = value.get("incomplete") if isinstance(value, dict) else None
        if not isinstance(incomplete, bool):
            logger.warning(
                "Music library sync recovery state is invalid; assuming incomplete."
            )
            return True
        return incomplete

    async def set_music_library_sync_recovery(self, *, incomplete: bool) -> None:
        async with self.database.session() as session:
            key = await session.scalar(
                select(SystemSetting.key).where(
                    SystemSetting.key == MUSIC_LIBRARY_SYNC_RECOVERY_KEY
                )
            )
            value = {"incomplete": incomplete}
            if key is None:
                session.add(SystemSetting(key=MUSIC_LIBRARY_SYNC_RECOVERY_KEY, value=value))
            else:
                await session.execute(
                    update(SystemSetting)
                    .where(SystemSetting.key == MUSIC_LIBRARY_SYNC_RECOVERY_KEY)
                    .values(value=value)
                )
            await session.commit()

    async def get_library_storage_snapshot(self) -> dict[str, Any] | None:
        async with self.database.session() as session:
            row = await session.get(SystemSetting, LIBRARY_STORAGE_SNAPSHOT_KEY)
            if row is None:
                return None
            return dict(row.value or {})

    async def update_library_storage_snapshot(
        self,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        async with self.database.session() as session:
            row = await session.get(SystemSetting, LIBRARY_STORAGE_SNAPSHOT_KEY)
            if row is None:
                row = SystemSetting(key=LIBRARY_STORAGE_SNAPSHOT_KEY, value={})
                session.add(row)
            row.value = dict(payload)
            await session.commit()
            await session.refresh(row)
            return dict(row.value or {})

    async def create_system_task(
        self,
        *,
        task_type: str,
        payload: dict[str, Any],
        resource_keys: list[str],
        chain_id: str | None = None,
        parent_task_id: int | None = None,
        inheritable_key: str | None = None,
        priority: int = 0,
        max_attempts: int = 1,
        available_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> SystemTask:
        async with self.database.session() as session:
            if idempotency_key:
                existing_result = await session.execute(
                    select(SystemTask).where(SystemTask.idempotency_key == idempotency_key)
                )
                existing = existing_result.scalars().first()
                if existing is not None:
                    return existing
            now = datetime.now(UTC)
            row = SystemTask(
                task_type=task_type,
                status="WAIT",
                chain_id=chain_id or uuid4().hex,
                parent_task_id=parent_task_id,
                priority=priority,
                resource_keys=_unique_strings(resource_keys),
                inheritable_key=inheritable_key,
                payload=payload,
                result={},
                error_message=None,
                attempts=0,
                max_attempts=max(1, max_attempts),
                available_at=available_at or now,
                idempotency_key=idempotency_key,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                if not idempotency_key:
                    raise
                existing_result = await session.execute(
                    select(SystemTask).where(SystemTask.idempotency_key == idempotency_key)
                )
                existing = existing_result.scalars().first()
                if existing is None:
                    raise
                return existing
            await session.refresh(row)
            return row

    async def list_ready_system_tasks(
        self,
        *,
        limit: int = 20,
        after: tuple[int, datetime, int] | None = None,
        excluded_task_types: Iterable[str] | None = None,
    ) -> list[SystemTask]:
        now = datetime.now(UTC)
        excluded_types = sorted(set(excluded_task_types or ()))
        async with self.database.session() as session:
            statement = select(SystemTask).where(
                SystemTask.status == "WAIT",
                SystemTask.available_at <= now,
            )
            if excluded_types:
                statement = statement.where(
                    SystemTask.task_type.not_in(excluded_types)
                )
            if after is not None:
                after_priority, after_created_at, after_id = after
                statement = statement.where(
                    or_(
                        SystemTask.priority < after_priority,
                        and_(
                            SystemTask.priority == after_priority,
                            SystemTask.created_at > after_created_at,
                        ),
                        and_(
                            SystemTask.priority == after_priority,
                            SystemTask.created_at == after_created_at,
                            SystemTask.id > after_id,
                        ),
                    )
                )
            result = await session.execute(
                statement
                .order_by(SystemTask.priority.desc(), SystemTask.created_at, SystemTask.id)
                .limit(limit)
            )
            return list(result.scalars().all())

    async def get_system_task(self, task_id: int) -> SystemTask | None:
        async with self.database.session() as session:
            return await session.get(SystemTask, task_id)

    async def list_system_tasks(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[SystemTask]:
        async with self.database.session() as session:
            statement = select(SystemTask)
            if status is not None:
                statement = statement.where(SystemTask.status == status)
            if status == "FAILED":
                statement = statement.where(SystemTask.failure_dismissed_at.is_(None))
            result = await session.execute(
                statement
                .order_by(SystemTask.priority.desc(), SystemTask.created_at, SystemTask.id)
                .limit(limit)
            )
            return list(result.scalars().all())

    async def clear_failed_system_tasks(self) -> int:
        async with self.database.session() as session:
            result = await session.execute(
                update(SystemTask)
                .where(SystemTask.status == "FAILED", SystemTask.failure_dismissed_at.is_(None))
                .values(failure_dismissed_at=datetime.now(UTC))
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def list_system_tasks_by_ids(self, task_ids: list[int]) -> list[SystemTask]:
        ids = sorted(set(task_ids))
        if not ids:
            return []
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask)
                .where(SystemTask.id.in_(ids))
                .order_by(SystemTask.created_at, SystemTask.id)
            )
            return list(result.scalars().all())

    async def list_active_system_tasks_by_types(
        self,
        task_types: set[str],
    ) -> list[SystemTask]:
        if not task_types:
            return []
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask)
                .where(
                    SystemTask.status.in_({"WAIT", "RUNNING"}),
                    SystemTask.task_type.in_(task_types),
                )
                .order_by(SystemTask.created_at, SystemTask.id)
            )
            return list(result.scalars().all())

    async def list_slow_running_system_tasks(
        self,
        *,
        threshold_seconds: int = SLOW_SYSTEM_TASK_SECONDS,
        limit: int = 200,
    ) -> list[SystemTask]:
        threshold = datetime.now(UTC) - timedelta(seconds=max(1, threshold_seconds))
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask)
                .where(
                    SystemTask.status == "RUNNING",
                    SystemTask.started_at.isnot(None),
                    SystemTask.started_at <= threshold,
                )
                .order_by(SystemTask.started_at, SystemTask.id)
                .limit(limit)
            )
            return list(result.scalars().all())

    async def get_system_task_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> SystemTask | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask).where(SystemTask.idempotency_key == idempotency_key)
            )
            return result.scalars().first()

    async def update_waiting_system_task(
        self,
        task_id: int,
        *,
        payload: dict[str, Any] | None = None,
        priority: int | None = None,
        available_at: datetime | None = None,
    ) -> SystemTask | None:
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if task is None or task.status != "WAIT":
                return None
            if payload is not None:
                task.payload = payload
            if priority is not None:
                task.priority = max(int(task.priority or 0), priority)
            if available_at is not None:
                task.available_at = available_at
            await session.commit()
            await session.refresh(task)
            return task

    async def try_claim_system_task(
        self,
        task_id: int,
        *,
        lease_seconds: int,
    ) -> SystemTask | None:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if task is None or task.status != "WAIT" or _as_utc(task.available_at) > now:
                return None
            current_attempt = int(task.attempts or 0)
            if current_attempt >= int(task.max_attempts or 1):
                await session.execute(
                    update(SystemTask)
                    .where(
                        SystemTask.id == task.id,
                        SystemTask.status == "WAIT",
                        SystemTask.attempts == current_attempt,
                    )
                    .execution_options(synchronize_session=False)
                    .values(
                        status="FAILED",
                        error_message="Task has no attempts remaining.",
                        finished_at=now,
                        heartbeat_at=now,
                        lease_until=None,
                    )
                )
                await session.commit()
                return None
            expected_attempt = current_attempt + 1
            holder_id = _task_lease_holder_id(task.id, expected_attempt)
            resource_keys = _unique_strings(task.resource_keys or [])
            if task.inheritable_key and task.inheritable_key not in resource_keys:
                resource_keys.append(task.inheritable_key)
            claimed_keys: list[str] = []
            try:
                claim_result = await session.execute(
                    update(SystemTask)
                    .where(
                        SystemTask.id == task.id,
                        SystemTask.status == "WAIT",
                        SystemTask.attempts == current_attempt,
                        SystemTask.available_at <= now,
                    )
                    .execution_options(synchronize_session=False)
                    .values(
                        status="RUNNING",
                        attempts=expected_attempt,
                        started_at=now,
                        heartbeat_at=now,
                        lease_until=lease_until,
                        error_message=None,
                    )
                )
                if claim_result.rowcount != 1:
                    await session.rollback()
                    return None
                for resource_key in resource_keys:
                    if resource_key == task.inheritable_key:
                        lease = await _get_active_resource_lease(session, resource_key, now)
                        if (
                            lease is not None
                            and lease.holder_kind == "chain"
                            and lease.holder_id == task.chain_id
                        ):
                            lease.lease_until = lease_until
                            continue
                        if lease is not None:
                            return None
                        session.add(
                            SystemTaskResourceLease(
                                resource_key=resource_key,
                                holder_kind="chain",
                                holder_id=task.chain_id,
                                task_id=None,
                                chain_id=task.chain_id,
                                lease_until=lease_until,
                            )
                        )
                        claimed_keys.append(resource_key)
                        continue
                    claimed_key = await _claim_task_resource_lease(
                        session,
                        resource_key=resource_key,
                        task_id=task.id,
                        holder_id=holder_id,
                        chain_id=task.chain_id,
                        lease_until=lease_until,
                        now=now,
                    )
                    if claimed_key is None:
                        await session.rollback()
                        return None
                    claimed_keys.append(claimed_key)
                await session.commit()
            except IntegrityError:
                await session.rollback()
                return None
            await session.refresh(task)
            logger.info(
                "System task claimed: id=%s type=%s resources=%s",
                task.id,
                task.task_type,
                claimed_keys,
            )
            return task

    async def try_start_system_task(
        self,
        *,
        task_type: str,
        payload: dict[str, Any],
        resource_keys: list[str],
        lease_seconds: int,
        chain_id: str | None = None,
        parent_task_id: int | None = None,
        inheritable_key: str | None = None,
        priority: int = 0,
        max_attempts: int = 1,
        idempotency_key: str | None = None,
    ) -> SystemTask | None:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        chain_value = chain_id or uuid4().hex
        claimed_keys: list[str] = []
        task_payload = dict(payload or {})
        task_payload[SYSTEM_TASK_EXECUTION_MODE_KEY] = (
            SYSTEM_TASK_EXECUTION_MODE_EXCLUSIVE
        )
        async with self.database.session() as session:
            resource_values = _unique_strings(resource_keys or [])
            if inheritable_key and inheritable_key not in resource_values:
                resource_values.append(inheritable_key)
            try:
                row = SystemTask(
                    task_type=task_type,
                    status="RUNNING",
                    chain_id=chain_value,
                    parent_task_id=parent_task_id,
                    priority=priority,
                    resource_keys=resource_values,
                    inheritable_key=inheritable_key,
                    payload=task_payload,
                    result={},
                    error_message=None,
                    attempts=1,
                    max_attempts=max(1, max_attempts),
                    available_at=now,
                    started_at=now,
                    heartbeat_at=now,
                    lease_until=lease_until,
                    idempotency_key=idempotency_key,
                )
                session.add(row)
                await session.flush()
                holder_id = _task_lease_holder_id(row.id, 1)
                for resource_key in resource_values:
                    if resource_key == inheritable_key:
                        lease = await _get_active_resource_lease(session, resource_key, now)
                        if lease is not None:
                            await session.rollback()
                            return None
                        session.add(
                            SystemTaskResourceLease(
                                resource_key=resource_key,
                                holder_kind="chain",
                                holder_id=chain_value,
                                task_id=None,
                                chain_id=chain_value,
                                lease_until=lease_until,
                            )
                        )
                        claimed_keys.append(resource_key)
                        continue
                    claimed_key = await _claim_task_resource_lease(
                        session,
                        resource_key=resource_key,
                        task_id=row.id,
                        holder_id=holder_id,
                        chain_id=chain_value,
                        lease_until=lease_until,
                        now=now,
                    )
                    if claimed_key is None:
                        await session.rollback()
                        return None
                    claimed_keys.append(claimed_key)
                await session.commit()
                await session.refresh(row)
                logger.info(
                    "System task started: id=%s type=%s resources=%s",
                    row.id,
                    row.task_type,
                    claimed_keys,
                )
                return row
            except IntegrityError:
                await session.rollback()
                return None

    async def complete_system_task(
        self,
        task_id: int,
        *,
        expected_attempt: int,
        result: dict[str, Any],
        next_tasks: list[dict[str, Any]],
    ) -> SystemTask | None:
        now = datetime.now(UTC)
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if (
                task is None
                or task.status != "RUNNING"
                or task.attempts != expected_attempt
            ):
                return None
            transition = await session.execute(
                update(SystemTask)
                .where(
                    SystemTask.id == task_id,
                    SystemTask.status == "RUNNING",
                    SystemTask.attempts == expected_attempt,
                )
                .execution_options(synchronize_session=False)
                .values(
                    status="SUCCEEDED",
                    result=result,
                    error_message=None,
                    finished_at=now,
                    heartbeat_at=now,
                    lease_until=None,
                )
            )
            if transition.rowcount != 1:
                await session.rollback()
                return None
            created_next: list[SystemTask] = []
            for payload in next_tasks:
                next_task = SystemTask(
                    task_type=str(payload["task_type"]),
                    status="WAIT",
                    chain_id=str(payload.get("chain_id") or task.chain_id),
                    parent_task_id=_optional_int(payload.get("parent_task_id")) or task.id,
                    priority=_optional_int(payload.get("priority")) or task.priority,
                    resource_keys=_unique_strings(payload.get("resource_keys") or []),
                    inheritable_key=_optional_string(payload.get("inheritable_key")),
                    payload=dict(payload.get("payload") or {}),
                    result={},
                    error_message=None,
                    attempts=0,
                    max_attempts=max(1, _optional_int(payload.get("max_attempts")) or 1),
                    available_at=payload.get("available_at") or now,
                    idempotency_key=_optional_string(payload.get("idempotency_key")),
                )
                session.add(next_task)
                created_next.append(next_task)
            await session.execute(
                delete(SystemTaskResourceLease).where(
                    SystemTaskResourceLease.holder_kind == "task",
                    SystemTaskResourceLease.holder_id
                    == _task_lease_holder_id(task.id, expected_attempt),
                )
            )
            await session.flush()
            if not created_next:
                active = await _system_task_chain_has_active_tasks(session, task.chain_id, task.id)
                if not active:
                    await session.execute(
                        delete(SystemTaskResourceLease).where(
                            SystemTaskResourceLease.holder_kind == "chain",
                            SystemTaskResourceLease.chain_id == task.chain_id,
                        )
                    )
            await session.commit()
            await session.refresh(task)
            return task

    async def fail_system_task(
        self,
        task_id: int,
        *,
        expected_attempt: int,
        error_message: str,
        retry_delay_seconds: int = 60,
    ) -> SystemTask | None:
        now = datetime.now(UTC)
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if (
                task is None
                or task.status != "RUNNING"
                or task.attempts != expected_attempt
            ):
                return None
            should_retry = task.attempts < task.max_attempts
            values: dict[str, Any] = {
                "status": "WAIT" if should_retry else "FAILED",
                "error_message": error_message,
                "heartbeat_at": now,
                "lease_until": None,
                "finished_at": None if should_retry else now,
            }
            if should_retry:
                values["available_at"] = now + timedelta(seconds=retry_delay_seconds)
            transition = await session.execute(
                update(SystemTask)
                .where(
                    SystemTask.id == task_id,
                    SystemTask.status == "RUNNING",
                    SystemTask.attempts == expected_attempt,
                )
                .execution_options(synchronize_session=False)
                .values(**values)
            )
            if transition.rowcount != 1:
                await session.rollback()
                return None
            await session.execute(
                delete(SystemTaskResourceLease).where(
                    SystemTaskResourceLease.holder_kind == "task",
                    SystemTaskResourceLease.holder_id
                    == _task_lease_holder_id(task.id, expected_attempt),
                )
            )
            await session.flush()
            if not should_retry:
                active = await _system_task_chain_has_active_tasks(session, task.chain_id, task.id)
                if not active:
                    await session.execute(
                        delete(SystemTaskResourceLease).where(
                            SystemTaskResourceLease.holder_kind == "chain",
                            SystemTaskResourceLease.chain_id == task.chain_id,
                        )
                    )
            await session.commit()
            await session.refresh(task)
            return task

    async def interrupt_waiting_system_tasks(
        self,
        task_ids: list[int],
        *,
        error_message: str,
    ) -> list[SystemTask]:
        ids = sorted(set(task_ids))
        if not ids:
            return []
        now = datetime.now(UTC)
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask)
                .where(SystemTask.id.in_(ids), SystemTask.status == "WAIT")
                .order_by(SystemTask.created_at, SystemTask.id)
            )
            tasks = list(result.scalars().all())
            if not tasks:
                return []
            for task in tasks:
                task.status = "INTERRUPTED"
                task.error_message = error_message
                task.finished_at = now
                task.heartbeat_at = now
                task.lease_until = None
            await session.execute(
                delete(SystemTaskResourceLease).where(
                    SystemTaskResourceLease.holder_kind == "task",
                    SystemTaskResourceLease.task_id.in_([task.id for task in tasks]),
                )
            )
            await session.flush()
            for chain_id in {task.chain_id for task in tasks}:
                active_result = await session.execute(
                    select(func.count())
                    .select_from(SystemTask)
                    .where(
                        SystemTask.chain_id == chain_id,
                        SystemTask.status.in_(("WAIT", "RUNNING")),
                    )
                )
                if int(active_result.scalar_one()) == 0:
                    await session.execute(
                        delete(SystemTaskResourceLease).where(
                            SystemTaskResourceLease.holder_kind == "chain",
                            SystemTaskResourceLease.chain_id == chain_id,
                        )
                    )
            await session.commit()
            for task in tasks:
                await session.refresh(task)
            return tasks

    async def interrupt_running_system_tasks(
        self,
        task_ids: list[int],
        *,
        error_message: str,
        restore_attempt: bool = False,
    ) -> list[SystemTask]:
        ids = sorted(set(task_ids))
        if not ids:
            return []
        now = datetime.now(UTC)
        async with self.database.session() as session:
            result = await session.execute(
                select(SystemTask)
                .where(SystemTask.id.in_(ids), SystemTask.status == "RUNNING")
                .order_by(SystemTask.created_at, SystemTask.id)
            )
            tasks = list(result.scalars().all())
            if not tasks:
                return []
            for task in tasks:
                task.status = "INTERRUPTED"
                task.error_message = error_message
                task.finished_at = now
                task.heartbeat_at = now
                task.lease_until = None
                if restore_attempt:
                    task.attempts = max(int(task.attempts or 0) - 1, 0)
            await session.execute(
                delete(SystemTaskResourceLease).where(
                    or_(
                        SystemTaskResourceLease.task_id.in_([task.id for task in tasks]),
                        SystemTaskResourceLease.chain_id.in_({task.chain_id for task in tasks}),
                    )
                )
            )
            await session.commit()
            for task in tasks:
                await session.refresh(task)
            return tasks

    async def refresh_system_task_lease(
        self,
        task_id: int,
        *,
        expected_attempt: int,
        lease_seconds: int,
    ) -> bool:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if (
                task is None
                or task.status != "RUNNING"
                or task.attempts != expected_attempt
            ):
                return False
            transition = await session.execute(
                update(SystemTask)
                .where(
                    SystemTask.id == task_id,
                    SystemTask.status == "RUNNING",
                    SystemTask.attempts == expected_attempt,
                )
                .execution_options(synchronize_session=False)
                .values(heartbeat_at=now, lease_until=lease_until)
            )
            if transition.rowcount != 1:
                await session.rollback()
                return False
            await session.execute(
                update(SystemTaskResourceLease)
                .where(
                    or_(
                        and_(
                            SystemTaskResourceLease.holder_kind == "task",
                            SystemTaskResourceLease.holder_id
                            == _task_lease_holder_id(task.id, expected_attempt),
                        ),
                        and_(
                            SystemTaskResourceLease.holder_kind == "chain",
                            SystemTaskResourceLease.chain_id == task.chain_id,
                        ),
                    )
                )
                .values(lease_until=lease_until)
            )
            await session.commit()
            return True

    async def requeue_system_task(
        self,
        task_id: int,
        *,
        expected_attempt: int,
        error_message: str,
        restore_attempt: bool = False,
    ) -> SystemTask | None:
        now = datetime.now(UTC)
        async with self.database.session() as session:
            task = await session.get(SystemTask, task_id)
            if (
                task is None
                or task.status != "RUNNING"
                or task.attempts != expected_attempt
            ):
                return None
            values: dict[str, Any] = {
                "status": "WAIT",
                "error_message": error_message,
                "available_at": now,
                "heartbeat_at": now,
                "lease_until": None,
            }
            if restore_attempt:
                values["attempts"] = max(expected_attempt - 1, 0)
            transition = await session.execute(
                update(SystemTask)
                .where(
                    SystemTask.id == task_id,
                    SystemTask.status == "RUNNING",
                    SystemTask.attempts == expected_attempt,
                )
                .execution_options(synchronize_session=False)
                .values(**values)
            )
            if transition.rowcount != 1:
                await session.rollback()
                return None
            await session.execute(
                delete(SystemTaskResourceLease).where(
                    SystemTaskResourceLease.holder_kind == "task",
                    SystemTaskResourceLease.holder_id
                    == _task_lease_holder_id(task.id, expected_attempt),
                )
            )
            await session.commit()
            await session.refresh(task)
            return task

    async def recover_stale_system_tasks(
        self,
        *,
        recover_all_running: bool = False,
        excluded_task_ids: Iterable[int] | None = None,
    ) -> int:
        now = datetime.now(UTC)
        recovered = 0
        excluded_ids = sorted(set(excluded_task_ids or ()))
        async with self.database.session() as session:
            filters = [SystemTask.status == "RUNNING"]
            if excluded_ids:
                filters.append(SystemTask.id.not_in(excluded_ids))
            if not recover_all_running:
                filters.extend(
                    [
                        SystemTask.lease_until.isnot(None),
                        SystemTask.lease_until <= now,
                    ]
                )
            result = await session.execute(
                select(SystemTask).where(*filters)
            )
            for task in result.scalars().all():
                expected_attempt = int(task.attempts or 0)
                payload = task.payload if isinstance(task.payload, dict) else {}
                exclusive = (
                    payload.get(SYSTEM_TASK_EXECUTION_MODE_KEY)
                    == SYSTEM_TASK_EXECUTION_MODE_EXCLUSIVE
                )
                restore_attempt = recover_all_running or exclusive
                max_attempts = max(int(task.max_attempts or 1), 1)
                restored_attempt = min(
                    max(expected_attempt - 1, 0),
                    max_attempts - 1,
                )
                exhausted = (
                    not restore_attempt
                    and expected_attempt >= max_attempts
                )
                transition_filters = [
                    SystemTask.id == task.id,
                    SystemTask.status == "RUNNING",
                    SystemTask.attempts == expected_attempt,
                ]
                if not recover_all_running:
                    transition_filters.extend(
                        [
                            SystemTask.lease_until.isnot(None),
                            SystemTask.lease_until <= now,
                        ]
                    )
                transition = await session.execute(
                    update(SystemTask)
                    .where(*transition_filters)
                    .execution_options(synchronize_session=False)
                    .values(
                        status=(
                            "INTERRUPTED"
                            if exclusive
                            else ("FAILED" if exhausted else "WAIT")
                        ),
                        attempts=restored_attempt if restore_attempt else expected_attempt,
                        lease_until=None,
                        heartbeat_at=now,
                        finished_at=now if exhausted or exclusive else None,
                        error_message=(
                            "Exclusive task interrupted after its execution owner was lost."
                            if exclusive
                            else (
                                "Task lease expired with no attempts remaining."
                                if exhausted
                                else (
                                    "Task restored after scheduler restart."
                                    if recover_all_running
                                    else "Task lease expired; restored to WAIT."
                                )
                            )
                        ),
                    )
                )
                if transition.rowcount != 1:
                    continue
                if not recover_all_running:
                    await session.execute(
                        delete(SystemTaskResourceLease).where(
                            SystemTaskResourceLease.holder_kind == "task",
                            SystemTaskResourceLease.holder_id.in_(
                                (
                                    _task_lease_holder_id(task.id, expected_attempt),
                                    str(task.id),
                                )
                            ),
                        )
                    )
                if exhausted or exclusive:
                    await session.flush()
                    active = await _system_task_chain_has_active_tasks(
                        session,
                        task.chain_id,
                        task.id,
                    )
                    if not active:
                        await session.execute(
                            delete(SystemTaskResourceLease).where(
                                SystemTaskResourceLease.holder_kind == "chain",
                                SystemTaskResourceLease.chain_id == task.chain_id,
                            )
                        )
                recovered += 1
            if recover_all_running:
                await session.execute(delete(SystemTaskResourceLease))
            await session.commit()
        return recovered

    async def create_download_task(
        self,
        *,
        resource: dict[str, Any],
        media_metadata: dict[str, Any],
        selected_site_ids: list[str],
        category: str,
        status: str = "queued",
        payload: dict[str, Any] | None = None,
    ) -> TorrentRecord:
        async with self.database.session() as session:
            record_payload = {"category": category}
            if payload:
                record_payload.update(payload)
            record = TorrentRecord(
                torrent_hash=f"pending:{uuid4().hex[:24]}",
                name=str(resource.get("title") or "MusicPilot download"),
                source=str(resource.get("source") or ""),
                download_url=str(resource.get("download_url") or ""),
                status=status,
                progress=0.0,
                resource_payload=resource,
                media_metadata=media_metadata,
                selected_site_ids=selected_site_ids,
                payload=record_payload,
            )
            session.add(record)
            await session.commit()
            await session.refresh(record)
            return record

    async def create_monitored_download_task(
        self,
        *,
        torrent_hash: str,
        name: str,
        progress: float,
        save_path: str | None,
        size_bytes: int | None,
        downloader_id: str | None,
    ) -> tuple[TorrentRecord, bool]:
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecord).where(TorrentRecord.torrent_hash == torrent_hash)
            )
            existing = result.scalar_one_or_none()
            if existing is not None:
                return existing, False
            resource_payload = {"size_bytes": size_bytes} if size_bytes is not None else {}
            record = TorrentRecord(
                torrent_hash=torrent_hash,
                name=name,
                source="qBittorrent",
                download_url="",
                creation_type="monitor_created",
                status="downloading",
                save_path=save_path,
                progress=progress,
                downloader_id=downloader_id,
                resource_payload=resource_payload,
                download_started_at=datetime.now(UTC),
                payload={"category": "MusicPilot"},
            )
            session.add(record)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                result = await session.execute(
                    select(TorrentRecord).where(TorrentRecord.torrent_hash == torrent_hash)
                )
                existing = result.scalar_one()
                return existing, False
            await session.refresh(record)
            return record, True

    async def list_download_tasks(self) -> list[TorrentRecord]:
        async with self.database.session() as session:
            result = await session.execute(select(TorrentRecord).order_by(TorrentRecord.id.desc()))
            return list(result.scalars().all())

    async def existing_download_task_hashes(
        self,
        torrent_hashes: set[str],
    ) -> set[str]:
        if not torrent_hashes:
            return set()
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecord.torrent_hash).where(
                    TorrentRecord.torrent_hash.in_(torrent_hashes)
                )
            )
            return {item for item in result.scalars().all() if item}

    async def get_download_task(self, task_id: int) -> TorrentRecord | None:
        async with self.database.session() as session:
            return await session.get(TorrentRecord, task_id)

    async def fail_torrent_processing(
        self, task_id: int, created_at: datetime, retry: int,
        status: str, error_message: str | None,
        *, ai_review_failed: bool = False,
    ) -> TorrentRecord | None:
        async with self.database.session() as session:
            record = await session.scalar(
                update(TorrentRecord)
                .where(
                    TorrentRecord.id == task_id, TorrentRecord.created_at == created_at,
                    TorrentRecord.status == "refreshing_library",
                    func.coalesce(TorrentRecord.payload["ai_torrent_retry"].as_integer(), 0)
                    == retry,
                )
                .values(status=status, last_error=error_message)
                .returning(TorrentRecord)
            )
            if record is not None and ai_review_failed:
                record.payload = {**record.payload, "ai_torrent_review_failed": True}
            await session.commit()
            return record

    async def list_unfinished_download_tasks(self) -> list[TorrentRecord]:
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecord)
                .where(_active_torrent_record())
                .order_by(TorrentRecord.id)
            )
            return list(result.scalars().all())

    async def update_download_task_if_status(
        self, task_id: int, statuses: tuple[str, ...], **changes: Any,
    ) -> TorrentRecord | None:
        async with self.database.session() as session:
            result = await session.execute(
                update(TorrentRecord)
                .where(TorrentRecord.id == task_id, TorrentRecord.status.in_(statuses))
                .values(**changes).returning(TorrentRecord)
            )
            row = result.scalar_one_or_none()
            await session.commit()
            return row

    async def update_download_task(self, task_id: int, **changes: Any) -> TorrentRecord | None:
        operation_started_at = time.perf_counter()
        async with self.database.session() as session:
            row = await session.get(TorrentRecord, task_id)
            if row is None:
                return None
            for key, value in changes.items():
                setattr(row, key, value)
            commit_started_at = time.perf_counter()
            await session.commit()
            _log_slow_db_operation(
                "update_download_task.commit",
                commit_started_at,
                task_id=task_id,
                fields=tuple(changes.keys()),
            )
            await session.refresh(row)
            _log_slow_db_operation(
                "update_download_task.total",
                operation_started_at,
                task_id=task_id,
                fields=tuple(changes.keys()),
            )
            return row

    async def claim_download_task_hash(
        self,
        task_id: int,
        *,
        torrent_hash: str,
        **changes: Any,
    ) -> tuple[TorrentRecord | None, bool]:
        async with self.database.session() as session:
            row = await session.get(TorrentRecord, task_id)
            if row is None:
                return None, False
            result = await session.execute(
                select(TorrentRecord).where(
                    TorrentRecord.torrent_hash == torrent_hash,
                    TorrentRecord.id != task_id,
                )
            )
            existing = result.scalar_one_or_none()
            if existing is not None:
                await session.delete(row)
                await session.commit()
                return existing, False
            row.torrent_hash = torrent_hash
            for key, value in changes.items():
                setattr(row, key, value)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                result = await session.execute(
                    select(TorrentRecord).where(
                        TorrentRecord.torrent_hash == torrent_hash,
                        TorrentRecord.id != task_id,
                    )
                )
                existing = result.scalar_one_or_none()
                if existing is None:
                    raise
                row = await session.get(TorrentRecord, task_id)
                if row is not None:
                    await session.delete(row)
                    await session.commit()
                return existing, False
            await session.refresh(row)
            return row, True

    async def list_download_task_items(self, task_id: int) -> list[TorrentRecordItem]:
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecordItem)
                .where(TorrentRecordItem.torrent_record_id == task_id)
                .order_by(TorrentRecordItem.id)
            )
            return list(result.scalars().all())

    async def get_download_task_item(self, item_id: int) -> TorrentRecordItem | None:
        async with self.database.session() as session:
            return await session.get(TorrentRecordItem, item_id)

    async def reviewed_download_sources(
        self, torrent_hashes: set[str]
    ) -> dict[tuple[str, Path], TorrentRecordItem]:
        if not torrent_hashes:
            return {}
        async with self.database.session() as session:
            rows = await session.execute(
                select(TorrentRecord, TorrentRecordItem)
                .join(TorrentRecordItem, TorrentRecordItem.torrent_record_id == TorrentRecord.id)
                .where(TorrentRecord.torrent_hash.in_(torrent_hashes))
            )
            return {
                (record.torrent_hash, Path(path)): item for record, item in rows
                if record.torrent_hash and (
                    (item.raw_payload or {}).get("ai_review")
                    or item.status in {"ai_review_failed", "organize_failed"}
                )
                and (path := (record.payload or {}).get("ai_torrent_files", {}).get(str(item.id)))
            }

    async def retryable_torrent_ids(self) -> set[int]:
        async with self.database.session() as session:
            ids = await session.scalars(
                select(TorrentRecord.id).where(_retryable_torrent_record())
            )
            return set(ids)

    async def library_refresh_retryable_torrent_ids(self) -> set[int]:
        async with self.database.session() as session:
            ids = await session.scalars(
                select(TorrentRecord.id).where(_library_refresh_retryable_torrent_record())
            )
            return set(ids)

    async def migrate_torrent_failure_history(self) -> None:
        async with self.database.session() as session:
            key = "torrent_file_failure_history_v1"
            if await session.get(SystemSetting, key) is not None:
                return
            session.add(SystemSetting(key=key, value={"version": 1}))
            try:
                await session.flush()
            except IntegrityError:
                await session.rollback()
                return
            failed_items = select(TorrentRecordItem.id).where(
                TorrentRecordItem.torrent_record_id == TorrentRecord.id,
                TorrentRecordItem.status.in_(("ai_review_failed", "organize_failed")),
            ).exists()
            records = (await session.scalars(select(TorrentRecord).where(
                TorrentRecord.payload["ai_torrent_files"].as_string().is_not(None),
                or_(TorrentRecord.status == "failed", and_(
                    TorrentRecord.status.in_(("library_refreshed", "library_refresh_skipped")),
                    failed_items,
                )),
            ))).all()
            for record in records:
                files = record.payload["ai_torrent_files"]
                items = [row for row in await session.scalars(select(TorrentRecordItem).where(
                    TorrentRecordItem.torrent_record_id == record.id,
                )) if str(row.id) in files]
                failures = [row for row in items if row.status in {
                    "ai_review_failed", "organize_failed"
                }]
                await self._save_torrent_failure_history(session, record, failures, "organize")
                if record.status != "failed" or not record.last_error:
                    continue
                if items and len(failures) == len(items) and record.last_error.startswith("全部 "):
                    record.status = "library_refreshed"
                    record.library_refreshed_at = record.updated_at
                    record.last_error = None
                elif not failures and record.last_error.startswith((
                    "AI 模型请求失败", "无法连接 AI 模型服务", "AI 服务余额不足",
                    "AI 服务频率受限", "AI 未返回结构化结果", "AI 刮削服务尚未配置",
                    "请在设置的 AI 标签页配置模型名称",
                )):
                    failed_call = await session.scalar(select(SystemTask.id).where(
                        SystemTask.task_type == "DOWNLOAD_TORRENT_SCRAPE",
                        SystemTask.payload["torrent_record_id"].as_integer() == record.id,
                        SystemTask.created_at >= record.created_at, SystemTask.status == "FAILED",
                        SystemTask.error_message == record.last_error,
                    ).limit(1))
                    if failed_call is not None:
                        record.payload = {**record.payload, "ai_torrent_review_failed": True}
            await session.commit()

    async def retry_torrent_processing(
        self, task_id: int, *, ai_enabled: bool,
    ) -> TorrentRecord | None:
        async with self.database.session() as session:
            record = (await session.execute(
                update(TorrentRecord)
                .where(TorrentRecord.id == task_id, _retryable_torrent_record())
                .values(status=TorrentRecord.status)
                .returning(TorrentRecord)
            )).scalar_one_or_none()
            if record is None:
                return None
            if not ai_enabled:
                raise ValueError("请先启用 AI 刮削，再重试种子 AI 刮削。")
            record.status = "refreshing_library"
            record.library_refreshed_at = None
            record.last_error = None
            record.payload = {
                **record.payload,
                "ai_torrent_retry": int(record.payload.get("ai_torrent_retry", 0)) + 1,
                "ai_torrent_review_failed": False,
                "ai_torrent_retry_stage": "scrape",
            }
            await session.commit()
            return record

    async def retry_library_refresh(self, task_id: int) -> TorrentRecord | None:
        async with self.database.session() as session:
            record = (await session.execute(
                update(TorrentRecord)
                .where(TorrentRecord.id == task_id, _library_refresh_retryable_torrent_record())
                .values(status="refreshing_library")
                .returning(TorrentRecord)
            )).scalar_one_or_none()
            if record is None:
                return None
            record.library_refreshed_at = None
            record.last_error = None
            record.payload = {
                **record.payload,
                "library_refresh_retry": int(record.payload.get("library_refresh_retry", 0)) + 1,
            }
            await session.commit()
            return record

    async def freeze_torrent_audio_files(
        self, task_id: int, files: list[dict[str, Any]],
    ) -> TorrentRecord | None:
        async with self.database.session() as session:
            result = await session.execute(
                update(TorrentRecord)
                .where(
                    TorrentRecord.id == task_id,
                    TorrentRecord.status.in_(("completed", "refreshing_library")),
                    TorrentRecord.payload["ai_torrent_files"].as_string().is_(None),
                )
                .values(status="refreshing_library")
                .returning(TorrentRecord)
            )
            record = result.scalar_one_or_none()
            if record is None:
                return await session.get(TorrentRecord, task_id)
            existing = list((await session.scalars(
                select(TorrentRecordItem).where(TorrentRecordItem.torrent_record_id == task_id)
            )).all())
            by_id = {item.id: item for item in existing}
            by_path = {item.file_path: item for item in existing}
            rows: list[tuple[TorrentRecordItem, str]] = []
            for file in files:
                item_id = file.get("item_id")
                row = by_id.get(item_id) if isinstance(item_id, int) else None
                if row is None:
                    row = by_path.get(file["file_path"])
                if row is None:
                    row = TorrentRecordItem(
                        torrent_record_id=task_id,
                        file_path=file["file_path"],
                        file_name=file["file_name"],
                        parsed_title=file["parsed_title"],
                        artist=_optional_string((record.media_metadata or {}).get("artist")),
                        raw_payload={"size": file["size"]},
                    )
                    session.add(row)
                rows.append((row, file["source_file"]))
            await session.flush()
            record.payload = {
                **(record.payload or {}),
                "ai_torrent_files": {str(row.id): path for row, path in rows},
                "organize_item_ids": [row.id for row, _ in rows],
            }
            await session.commit()
            return record

    async def record_torrent_file_capture(self, task_id: int, item_id: int, path: Path) -> None:
        async with self.database.session() as session:
            claimed = await session.scalar(
                update(TorrentRecord)
                .where(
                    TorrentRecord.id == task_id,
                    TorrentRecord.payload["ai_torrent_files"].as_string().is_(None),
                )
                .values(id=TorrentRecord.id)
                .returning(TorrentRecord.id)
            )
            if claimed is None:
                return
            item = await session.get(TorrentRecordItem, item_id)
            if item is None or item.torrent_record_id != task_id:
                return
            item.raw_payload = {**(item.raw_payload or {}), "captured_source_file": str(path)}
            await session.commit()

    async def save_torrent_reviews(
        self, record: TorrentRecord, results: dict[int, dict[str, Any] | str], *,
        operation_type: str, media_retry: bool = False,
    ) -> bool:
        async with self.database.session() as session:
            current = await session.scalar(
                update(TorrentRecord)
                .where(
                    TorrentRecord.id == record.id, TorrentRecord.created_at == record.created_at,
                    true() if media_retry else TorrentRecord.status == "refreshing_library",
                    func.coalesce(TorrentRecord.payload["ai_torrent_retry"].as_integer(), 0)
                    == int(record.payload.get("ai_torrent_retry", 0)),
                )
                .values(status=TorrentRecord.status)
                .returning(TorrentRecord.id)
            )
            if current is None:
                return False
            rows = (await session.scalars(
                select(TorrentRecordItem).where(TorrentRecordItem.torrent_record_id == record.id)
            )).all()
            if results.keys() - {item.id for item in rows}:
                raise ValueError("下载明细已变更，无法保存整批审核结果。")
            for item in rows:
                if item.id not in results:
                    continue
                result = results[item.id]
                if isinstance(result, str):
                    item.status = "ai_review_failed"
                    item.last_error = result
                    continue
                metadata = result["metadata"]
                item.status = "metadata_found"
                item.metadata_title = metadata["title"]
                item.metadata_artist = metadata.get("artist")
                item.metadata_album = metadata.get("album")
                item.raw_payload = {**(item.raw_payload or {}), "ai_review": result}
                item.last_error = None
            await self._save_torrent_failure_history(
                session, record,
                [item for item in rows if item.id in results and item.status == "ai_review_failed"],
                operation_type,
            )
            await session.commit()
            return True

    async def record_torrent_organization_failures(
        self, record: TorrentRecord, items: list[TorrentRecordItem], operation_type: str,
    ) -> None:
        async with self.database.session() as session:
            await self._save_torrent_failure_history(session, record, items, operation_type)
            await session.commit()

    async def settle_failed_file_tasks(self, record: TorrentRecord, generation: str) -> None:
        async with self.database.session() as session:
            rows = (await session.execute(
                select(TorrentRecordItem.id, TorrentRecordItem.updated_at, SystemTask.error_message)
                .join(SystemTask,
                      SystemTask.payload["item_id"].as_integer() == TorrentRecordItem.id)
                .where(
                    TorrentRecordItem.torrent_record_id == record.id,
                    TorrentRecordItem.status.in_(("metadata_found", "organizing")),
                    SystemTask.task_type == "FILE_ORGANIZE",
                    SystemTask.payload["mode"].as_string() == "reviewed_download",
                    SystemTask.payload["torrent_record_id"].as_integer() == record.id,
                    SystemTask.payload["torrent_record_generation"].as_string() == generation,
                    SystemTask.status.in_(("INTERRUPTED", "FAILED")),
                    TorrentRecordItem.updated_at <= SystemTask.finished_at,
                )
            )).all()
            if not rows:
                return
            failures = []
            for item_id, updated_at, error in rows:
                item = await session.scalar(
                    update(TorrentRecordItem)
                    .where(TorrentRecordItem.id == item_id,
                           TorrentRecordItem.torrent_record_id == record.id,
                           TorrentRecordItem.updated_at == updated_at,
                           TorrentRecordItem.status.in_(("metadata_found", "organizing")))
                    .values(status="organize_failed", last_error=error or "文件整理任务未完成。")
                    .returning(TorrentRecordItem)
                )
                if item is not None:
                    failures.append(item)
            await self._save_torrent_failure_history(session, record, failures, "organize")
            await session.commit()

    @staticmethod
    async def _save_torrent_failure_history(
        session: AsyncSession, record: TorrentRecord, items: list[TorrentRecordItem],
        operation_type: str,
    ) -> None:
        snapshot = (record.payload or {}).get("ai_torrent_files") or {}
        by_path = {
            snapshot[str(item.id)]: item for item in items
            if item.status in {"ai_review_failed", "organize_failed"} and str(item.id) in snapshot
        }
        if not by_path:
            return
        rows = await session.scalars(select(MediaFile).where(
            MediaFile.torrent_hash == record.torrent_hash, MediaFile.status == "failed",
        ))
        history = {row.source_path: row for row in rows}
        for path, item in by_path.items():
            row = history.get(path)
            if row is None:
                details = (item.raw_payload or {}).get("ai_review", {}).get("metadata") or {}
                row = MediaFile(
                    torrent_hash=record.torrent_hash, source_path=path, status="failed",
                    title=details.get("title") or item.metadata_title or item.parsed_title
                    or item.file_name, artist=details.get("artist") or item.artist,
                    album=details.get("album") or item.metadata_album,
                    operation_type=operation_type, metadata_payload=details,
                )
                session.add(row)
            row.error_message = item.last_error
            if not row.operation_reason:
                row.operation_reason = (
                    "单曲 AI 刮削失败" if item.status == "ai_review_failed" else "文件整理失败"
                )

    async def replace_download_task_items(
        self,
        task_id: int,
        items: list[dict[str, Any]],
        *,
        preserve_existing: bool = False,
    ) -> list[TorrentRecordItem]:
        async with self.database.session() as session:
            result = await session.execute(
                update(TorrentRecord).where(TorrentRecord.id == task_id)
                .values(id=TorrentRecord.id).returning(TorrentRecord)
            )
            record = result.scalar_one_or_none()
            if record is None:
                return []
            existing_result = await session.execute(
                select(TorrentRecordItem)
                .where(TorrentRecordItem.torrent_record_id == task_id)
                .order_by(TorrentRecordItem.id)
            )
            existing_rows = list(existing_result.scalars().all())
            if "ai_torrent_files" in (record.payload or {}):
                return existing_rows
            existing_by_path = {row.file_path: row for row in existing_rows}
            seen_paths: set[str] = set()
            rows: list[TorrentRecordItem] = []
            for item in items:
                file_path = str(item["file_path"])
                seen_paths.add(file_path)
                row = existing_by_path.get(file_path)
                if row is None:
                    row = TorrentRecordItem(
                        torrent_record_id=task_id,
                        file_name=str(item["file_name"]),
                        file_path=file_path,
                        artist=_optional_string(item.get("artist")),
                        parsed_title=_optional_string(item.get("parsed_title")),
                        playlist_track_id=_optional_int(item.get("playlist_track_id")),
                        status=str(item.get("status") or "pending"),
                        raw_payload=dict(item.get("raw_payload") or {}),
                    )
                    session.add(row)
                elif not preserve_existing:
                    row.file_name = str(item["file_name"])
                    row.artist = _optional_string(item.get("artist"))
                    row.parsed_title = _optional_string(item.get("parsed_title"))
                    row.raw_payload = {**(row.raw_payload or {}), **(item.get("raw_payload") or {})}
                    playlist_track_id = _optional_int(item.get("playlist_track_id"))
                    if playlist_track_id is not None:
                        row.playlist_track_id = playlist_track_id
                rows.append(row)
            if not preserve_existing:
                for row in existing_rows:
                    if row.file_path not in seen_paths:
                        await session.delete(row)
            await session.commit()
            if not preserve_existing:
                for row in rows:
                    await session.refresh(row)
            return rows

    async def update_download_task_item(
        self,
        item_id: int,
        **changes: Any,
    ) -> TorrentRecordItem | None:
        async with self.database.session() as session:
            row = await session.get(TorrentRecordItem, item_id)
            if row is None:
                return None
            for key, value in changes.items():
                setattr(row, key, value)
            await session.commit()
            await session.refresh(row)
            return row

    async def list_active_download_task_items(self) -> list[TorrentRecordItem]:
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecordItem)
                .join(TorrentRecord, TorrentRecordItem.torrent_record_id == TorrentRecord.id)
                .where(_active_torrent_record())
                .order_by(TorrentRecordItem.id.desc())
            )
            return list(result.scalars().all())

    async def list_download_tasks_without_items(self, *, ai_enabled: bool) -> list[TorrentRecord]:
        eligible = _torrent_ai_processing()
        if ai_enabled:
            eligible = or_(
                eligible,
                TorrentRecord.status.in_(("submitted", "downloading")),
                and_(
                    TorrentRecord.status == "refreshing_library",
                    TorrentRecord.payload["ai_torrent_pending"].as_boolean().is_(None),
                ),
            )
        async with self.database.session() as session:
            result = await session.execute(select(TorrentRecord).where(
                eligible,
                TorrentRecord.status.in_((
                    "submitted", "downloading", "completed", "refreshing_library",
                )),
                ~select(TorrentRecordItem.id).where(
                    TorrentRecordItem.torrent_record_id == TorrentRecord.id
                ).exists(),
            ))
            return list(result.scalars().all())

    async def list_directory_capture_download_task_items(
        self, *, include_ai: bool = False, file_name: str,
    ) -> list[tuple[TorrentRecord, TorrentRecordItem]]:
        completed_mode = TorrentRecord.payload["auto_organize_mode"].as_string()
        completion_ai = TorrentRecord.payload["ai_torrent_pending"].as_boolean()
        eligible_record = or_(
            TorrentRecord.status.in_(("queued", "submitted", "downloading")),
            and_(
                TorrentRecord.status == "completed",
                completed_mode == "directory",
                completion_ai.is_not(None) if include_ai else true(),
            ),
        )
        frozen = TorrentRecord.payload["ai_torrent_files"].as_string().is_not(None)
        ai_record = and_(
            TorrentRecord.status.in_(("completed", "refreshing_library")),
            _torrent_ai_processing(),
        )
        if include_ai:
            ai_record = or_(ai_record, and_(
                TorrentRecord.status == "refreshing_library", completion_ai.is_(None),
            ))
        async with self.database.session() as session:
            result = await session.execute(
                select(TorrentRecord, TorrentRecordItem)
                .join(TorrentRecordItem, TorrentRecordItem.torrent_record_id == TorrentRecord.id)
                .where(
                    func.lower(TorrentRecordItem.file_name) == file_name.lower(),
                    or_(
                        ai_record,
                        frozen,
                        and_(
                            eligible_record,
                            TorrentRecordItem.status.not_in(
                                ("organized", "organize_failed", "organize_skipped")
                            ),
                        ),
                    ),
                )
                .order_by(TorrentRecord.id.desc(), TorrentRecordItem.id.desc())
            )
            return [(record, item) for record, item in result.all()]

    async def delete_download_task(self, task_id: int) -> bool:
        async with self.database.session() as session:
            row = await session.get(TorrentRecord, task_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def list_music_platform_connections(self) -> list[MusicPlatformConnection]:
        async with self.database.session() as session:
            result = await session.execute(
                select(MusicPlatformConnection).order_by(
                    MusicPlatformConnection.platform,
                    MusicPlatformConnection.display_name,
                )
            )
            return list(result.scalars().all())

    async def get_music_platform_connection(
        self,
        connection_id: str,
    ) -> MusicPlatformConnection | None:
        async with self.database.session() as session:
            return await session.get(MusicPlatformConnection, connection_id)

    async def create_music_platform_connection(
        self,
        *,
        platform: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scopes: list[str],
    ) -> MusicPlatformConnection:
        async with self.database.session() as session:
            row = MusicPlatformConnection(
                platform=platform,
                display_name="",
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
                scopes=scopes,
                status="pending",
                payload={},
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row

    async def get_or_create_url_import_connection(self) -> MusicPlatformConnection:
        async with self.database.session() as session:
            row = await session.get(MusicPlatformConnection, "url_import")
            if row is None:
                row = MusicPlatformConnection(
                    id="url_import",
                    platform="url_import",
                    display_name="公开链接导入",
                    client_id="",
                    client_secret="",
                    redirect_uri="",
                    scopes=[],
                    status="connected",
                    payload={},
                )
                session.add(row)
            else:
                row.status = "connected"
            await session.commit()
            await session.refresh(row)
            return row

    async def update_music_platform_connection(
        self,
        connection_id: str,
        **changes: Any,
    ) -> MusicPlatformConnection | None:
        async with self.database.session() as session:
            row = await session.get(MusicPlatformConnection, connection_id)
            if row is None:
                return None
            for key, value in changes.items():
                setattr(row, key, value)
            await session.commit()
            await session.refresh(row)
            return row

    async def delete_music_platform_connection(self, connection_id: str) -> bool:
        async with self.database.session() as session:
            row = await session.get(MusicPlatformConnection, connection_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def list_playlists(self) -> list[Playlist]:
        async with self.database.session() as session:
            result = await session.execute(select(Playlist).order_by(Playlist.updated_at.desc()))
            return list(result.scalars().all())

    async def get_playlist(self, playlist_id: int) -> Playlist | None:
        operation_started_at = time.perf_counter()
        async with self.database.session() as session:
            get_started_at = time.perf_counter()
            playlist = await session.get(Playlist, playlist_id)
            _log_slow_db_operation(
                "get_playlist.get",
                get_started_at,
                playlist_id=playlist_id,
                found=playlist is not None,
            )
            _log_slow_db_operation(
                "get_playlist.total",
                operation_started_at,
                playlist_id=playlist_id,
                found=playlist is not None,
            )
            return playlist

    async def list_playlist_library_sync_bindings(
        self,
        playlist_id: int,
    ) -> list[PlaylistLibrarySyncBinding]:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistLibrarySyncBinding)
                .where(PlaylistLibrarySyncBinding.playlist_id == playlist_id)
                .order_by(PlaylistLibrarySyncBinding.media_server_id)
            )
            return list(result.scalars().all())

    async def list_enabled_playlist_library_sync_bindings(
        self,
        playlist_id: int | None = None,
    ) -> list[PlaylistLibrarySyncBinding]:
        conditions: list[Any] = [MediaServerConfig.enabled.is_(True)]
        if playlist_id is not None:
            conditions.append(PlaylistLibrarySyncBinding.playlist_id == playlist_id)
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistLibrarySyncBinding)
                .join(
                    MediaServerConfig,
                    MediaServerConfig.id == PlaylistLibrarySyncBinding.media_server_id,
                )
                .where(*conditions)
                .order_by(
                    PlaylistLibrarySyncBinding.playlist_id,
                    PlaylistLibrarySyncBinding.media_server_id,
                )
            )
            return list(result.scalars().all())

    async def get_playlist_library_sync_binding(
        self,
        playlist_id: int,
        media_server_id: str,
    ) -> PlaylistLibrarySyncBinding | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistLibrarySyncBinding).where(
                    PlaylistLibrarySyncBinding.playlist_id == playlist_id,
                    PlaylistLibrarySyncBinding.media_server_id == media_server_id,
                )
            )
            return result.scalar_one_or_none()

    async def upsert_playlist_library_sync_binding(
        self,
        *,
        playlist_id: int,
        media_server_id: str,
        public: bool,
        last_synced_existing_count: int,
        last_synced_song_ids: list[str],
    ) -> PlaylistLibrarySyncBinding:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistLibrarySyncBinding).where(
                    PlaylistLibrarySyncBinding.playlist_id == playlist_id,
                    PlaylistLibrarySyncBinding.media_server_id == media_server_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = PlaylistLibrarySyncBinding(
                    playlist_id=playlist_id,
                    media_server_id=media_server_id,
                )
                session.add(row)
            row.public = public
            row.last_synced_existing_count = last_synced_existing_count
            row.last_synced_song_ids = list(last_synced_song_ids)
            await session.commit()
            await session.refresh(row)
            return row

    async def update_playlist_library_sync_binding_state(
        self,
        binding_id: int,
        song_ids: list[str],
    ) -> PlaylistLibrarySyncBinding | None:
        async with self.database.session() as session:
            row = await session.get(PlaylistLibrarySyncBinding, binding_id)
            if row is None:
                return None
            row.last_synced_existing_count = len(song_ids)
            row.last_synced_song_ids = list(song_ids)
            await session.commit()
            await session.refresh(row)
            return row

    async def delete_playlist_library_sync_binding(
        self,
        playlist_id: int,
        media_server_id: str,
    ) -> bool:
        async with self.database.session() as session:
            result = await session.execute(
                delete(PlaylistLibrarySyncBinding).where(
                    PlaylistLibrarySyncBinding.playlist_id == playlist_id,
                    PlaylistLibrarySyncBinding.media_server_id == media_server_id,
                )
            )
            await session.commit()
            return bool(result.rowcount)

    async def delete_playlist(self, playlist_id: int) -> bool:
        async with self.database.session() as session:
            row = await session.get(Playlist, playlist_id)
            if row is None:
                return False
            await session.execute(
                delete(PlaylistTrack).where(PlaylistTrack.playlist_id == playlist_id)
            )
            await session.delete(row)
            await session.commit()
            return True

    async def update_playlist(self, playlist_id: int, **changes: Any) -> Playlist | None:
        async with self.database.session() as session:
            row = await session.get(Playlist, playlist_id)
            if row is None:
                return None
            for key, value in changes.items():
                setattr(row, key, value)
            await session.commit()
            await session.refresh(row)
            return row

    async def queue_playlist_tracks(
        self, playlist_id: int, resource_keys: dict[int, tuple[str, ...]], *, batch: bool
    ) -> int:
        if not resource_keys:
            return 0
        now = datetime.now(UTC)
        async with self.database.session() as session:
            await session.execute(
                update(Playlist)
                .where(Playlist.id == playlist_id)
                .values(status="downloading", last_download_started_at=now, last_error=None)
            )
            rows = []
            for track_ids in _playlist_track_id_batches(resource_keys):
                claimed = await session.execute(
                    update(PlaylistTrack)
                    .where(
                        PlaylistTrack.playlist_id == playlist_id,
                        PlaylistTrack.id.in_(track_ids),
                        PlaylistTrack.exists_in_library.is_(False),
                        PlaylistTrack.download_status.in_(
                            {"pending"} | PLAYLIST_TRACK_RETRYABLE_STATUSES
                        ),
                    )
                    .values(
                        download_status="queue",
                        torrent_record_id=None,
                        last_checked_at=now,
                        last_download_attempt_at=now,
                        last_error=None,
                    )
                    .returning(PlaylistTrack.id, PlaylistTrack.title, PlaylistTrack.artist)
                )
                rows.extend(claimed.all())
            if not rows:
                return 0
            for track_id, title, artist in rows:
                session.add(
                    SystemTask(
                        task_type="PLAYLIST_TRACK_DOWNLOAD",
                        chain_id=uuid4().hex,
                        resource_keys=list(resource_keys[track_id]),
                        payload={
                            "playlist_id": playlist_id,
                            "track_id": track_id,
                            "title": title,
                            "artist": artist,
                            "batch": batch,
                        },
                        available_at=now,
                    )
                )
            await session.commit()
            return len(rows)

    async def stop_playlist_batch(self, playlist_id: int) -> int:
        now = datetime.now(UTC)
        async with self.database.session() as session:
            stopped = await session.execute(
                update(SystemTask)
                .where(
                    _playlist_jobs(playlist_id),
                    SystemTask.payload["batch"].as_boolean().is_(True),
                    SystemTask.status == "WAIT",
                    SystemTask.attempts == 0,
                )
                .values(
                    status="INTERRUPTED",
                    finished_at=now,
                    heartbeat_at=now,
                    error_message="已终止歌单批量下载。",
                )
                .returning(SystemTask.payload)
            )
            track_ids = [payload["track_id"] for payload in stopped.scalars()]
            for batch_ids in _playlist_track_id_batches(track_ids):
                await session.execute(
                    update(PlaylistTrack)
                    .where(
                        PlaylistTrack.playlist_id == playlist_id,
                        PlaylistTrack.id.in_(batch_ids),
                        PlaylistTrack.download_status == "queue",
                    )
                    .values(
                        download_status=case(
                            (PlaylistTrack.exists_in_library, "existing"), else_="pending"
                        ),
                        torrent_record_id=None,
                        last_download_attempt_at=None,
                        last_error=None,
                    )
                )
            await session.commit()
            return len(track_ids)

    async def playlist_download_active(self, playlist_id: int) -> bool:
        async with self.database.session() as session:
            return bool(
                await session.scalar(
                    select(
                        or_(
                            _active_playlist_tracks(playlist_id), _active_playlist_jobs(playlist_id)
                        )
                    )
                )
            )

    async def finish_playlist_download_if_idle(self, playlist_id: int) -> bool:
        async with self.database.session() as session:
            result = await session.execute(
                update(Playlist)
                .where(
                    Playlist.id == playlist_id,
                    Playlist.status == "downloading",
                    ~_active_playlist_tracks(playlist_id),
                )
                .values(status="synced", last_error=None)
            )
            await session.commit()
            return bool(result.rowcount)

    async def reset_playlist_download_status(self, playlist_id: int) -> bool:
        async with self.database.session() as session:
            updated = await session.execute(
                update(Playlist)
                .where(
                    Playlist.id == playlist_id,
                    ~_active_playlist_tracks(playlist_id),
                    ~_active_playlist_jobs(playlist_id),
                )
                .values(status="synced", last_download_started_at=None, last_error=None)
            )
            if not updated.rowcount:
                return False
            await session.execute(
                update(PlaylistTrack)
                .where(PlaylistTrack.playlist_id == playlist_id)
                .values(
                    download_status=case(
                        (PlaylistTrack.exists_in_library, "existing"), else_="pending"
                    ),
                    torrent_record_id=None,
                    last_download_attempt_at=None,
                    last_checked_at=None,
                    last_error=None,
                )
            )
            await session.commit()
            return True

    async def upsert_playlist(
        self,
        *,
        platform_connection_id: str,
        platform: str,
        external_id: str,
        name: str,
        owner_name: str | None,
        description: str | None,
        cover_url: str | None,
        track_count: int,
        raw_payload: dict[str, Any],
    ) -> Playlist:
        synced_at = datetime.now(UTC)
        async with self.database.session() as session:
            result = await session.execute(
                select(Playlist).where(
                    Playlist.platform_connection_id == platform_connection_id,
                    Playlist.external_id == external_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = Playlist(
                    platform_connection_id=platform_connection_id,
                    platform=platform,
                    external_id=external_id,
                    name=name,
                )
                session.add(row)
            row.name = name
            row.owner_name = owner_name
            row.description = description
            row.cover_url = cover_url
            row.track_count = track_count
            if row.status != "downloading":
                row.status = "synced"
            row.last_synced_at = synced_at
            row.last_error = None
            row.raw_payload = raw_payload
            await session.commit()
            await session.refresh(row)
            return row

    async def list_playlist_tracks(
        self, playlist_id: int, *, track_ids: Iterable[int] | None = None
    ) -> list[PlaylistTrack]:
        query = select(PlaylistTrack).where(PlaylistTrack.playlist_id == playlist_id)
        if track_ids is not None:
            query = query.where(PlaylistTrack.id.in_(track_ids))
        async with self.database.session() as session:
            result = await session.execute(
                query.order_by(PlaylistTrack.position, PlaylistTrack.id)
            )
            return list(result.scalars().all())

    async def list_playlist_tracks_page(
        self,
        playlist_id: int,
        *,
        offset: int,
        limit: int,
        title: str | None = None,
        artist: str | None = None,
        download_status: str | None = None,
        exists_in_library: bool | None = None,
        track_id: int | None = None,
    ) -> tuple[list[PlaylistTrack], int]:
        conditions = [PlaylistTrack.playlist_id == playlist_id]
        if track_id is not None:
            conditions.append(PlaylistTrack.id == track_id)
        if title:
            pattern = f"%{title}%"
            conditions.append(
                or_(PlaylistTrack.title.ilike(pattern), MusicLibraryTrack.title.ilike(pattern))
            )
        if artist:
            pattern = f"%{artist}%"
            conditions.append(
                or_(PlaylistTrack.artist.ilike(pattern), MusicLibraryTrack.artist.ilike(pattern))
            )
        if download_status:
            conditions.append(PlaylistTrack.download_status == download_status)
        if exists_in_library is not None:
            conditions.append(PlaylistTrack.exists_in_library.is_(exists_in_library))
        filter_names = tuple(
            name
            for name, enabled in (
                ("title", bool(title)),
                ("artist", bool(artist)),
                ("download_status", bool(download_status)),
                ("exists_in_library", exists_in_library is not None),
                ("track_id", track_id is not None),
            )
            if enabled
        )
        operation_started_at = time.perf_counter()
        query = select(PlaylistTrack)
        if title or artist:
            query = query.outerjoin(
                MusicLibraryTrack, MusicLibraryTrack.id == PlaylistTrack.matched_library_track_id
            )
        query = query.where(*conditions)
        async with self.database.session() as session:
            count_started_at = time.perf_counter()
            total_result = await session.execute(
                query.with_only_columns(func.count(), maintain_column_froms=True)
            )
            total = int(total_result.scalar_one())
            _log_slow_db_operation(
                "list_playlist_tracks_page.count",
                count_started_at,
                playlist_id=playlist_id,
                filters=filter_names,
            )
            select_started_at = time.perf_counter()
            result = await session.execute(
                query.order_by(PlaylistTrack.position, PlaylistTrack.id)
                .offset(offset)
                .limit(limit)
            )
            tracks = list(result.scalars().all())
            _log_slow_db_operation(
                "list_playlist_tracks_page.select",
                select_started_at,
                playlist_id=playlist_id,
                offset=offset,
                limit=limit,
                filters=filter_names,
                rows=len(tracks),
            )
            _log_slow_db_operation(
                "list_playlist_tracks_page.total",
                operation_started_at,
                playlist_id=playlist_id,
                offset=offset,
                limit=limit,
                filters=filter_names,
                rows=len(tracks),
                total=total,
            )
            return tracks, total

    async def list_all_playlist_tracks(self) -> list[PlaylistTrack]:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack).order_by(PlaylistTrack.playlist_id, PlaylistTrack.position)
            )
            return list(result.scalars().all())

    async def get_playlist_track(self, track_id: int) -> PlaylistTrack | None:
        async with self.database.session() as session:
            return await session.get(PlaylistTrack, track_id)

    async def migrate_playlist_track_source_keys(self) -> int:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack)
                .where(PlaylistTrack.platform != "manual")
                .order_by(PlaylistTrack.playlist_id, PlaylistTrack.position, PlaylistTrack.id)
            )
            rows = list(result.scalars().all())
            counters: dict[int, dict[str, int]] = {}
            updated = 0
            for row in rows:
                original_title = row.original_title or row.title
                normalized = _normalize_playlist_source_title(original_title)
                playlist_counters = counters.setdefault(row.playlist_id, {})
                occurrence_index = playlist_counters.get(normalized, 0) + 1
                playlist_counters[normalized] = occurrence_index
                source_key = _playlist_track_source_key(original_title, occurrence_index)
                if row.original_title != original_title or row.source_key != source_key:
                    row.original_title = original_title
                    row.source_key = source_key
                    updated += 1
            if updated:
                await session.commit()
            return updated

    async def upsert_playlist_tracks(
        self,
        *,
        playlist_id: int,
        platform: str,
        tracks: list[dict[str, Any]],
    ) -> list[PlaylistTrack]:
        prepared_tracks = _playlist_tracks_with_source_keys(tracks)
        seen_source_keys = {item["source_key"] for item in prepared_tracks}
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack).where(
                    PlaylistTrack.playlist_id == playlist_id,
                    PlaylistTrack.platform == platform,
                )
            )
            existing = {item.source_key: item for item in result.scalars().all()}
            rows: list[PlaylistTrack] = []
            for item in prepared_tracks:
                external_id = str(item["external_id"])
                source_key = str(item["source_key"])
                original_title = str(item["original_title"])
                row = existing.get(source_key)
                if row is None:
                    row = PlaylistTrack(
                        playlist_id=playlist_id,
                        platform=platform,
                        external_id=external_id,
                        source_key=source_key,
                        original_title=original_title,
                        title=str(item["title"]),
                    )
                    session.add(row)
                    row.artist = _optional_string(item.get("artist"))
                    row.album = _optional_string(item.get("album"))
                    row.duration = _optional_int(item.get("duration"))
                    row.isrc = _optional_string(item.get("isrc"))
                    row.cover_url = _optional_string(item.get("cover_url"))
                row.platform = platform
                row.external_id = external_id
                row.position = int(item.get("position") or 0)
                row.raw_payload = dict(item.get("raw_payload") or {})
                rows.append(row)
            for source_key, row in existing.items():
                if source_key not in seen_source_keys:
                    await session.delete(row)
            await session.flush()
            count_result = await session.execute(
                select(func.count()).select_from(PlaylistTrack).where(
                    PlaylistTrack.playlist_id == playlist_id
                )
            )
            playlist = await session.get(Playlist, playlist_id)
            if playlist is not None:
                playlist.track_count = int(count_result.scalar_one())
            await session.commit()
            for row in rows:
                await session.refresh(row)
            return rows

    async def append_playlist_track(
        self, track: PlaylistTrack, *, provider: str | None = None
    ) -> tuple[PlaylistTrack, bool] | None:
        track.platform = "manual"
        async with self.database.session() as session:
            playlist = await session.get(Playlist, track.playlist_id, with_for_update=True)
            if playlist is None:
                return None
            duplicate_conditions = [
                and_(
                    PlaylistTrack.platform == track.platform,
                    PlaylistTrack.source_key == track.source_key,
                )
            ]
            if provider is not None:
                duplicate_conditions.append(
                    and_(
                        PlaylistTrack.platform == provider,
                        PlaylistTrack.external_id == track.external_id,
                    )
                )
            if track.matched_library_track_id is not None:
                duplicate_conditions.append(
                    PlaylistTrack.matched_library_track_id == track.matched_library_track_id
                )
            duplicate = await session.scalar(
                select(PlaylistTrack)
                .where(
                    PlaylistTrack.playlist_id == playlist.id,
                    or_(*duplicate_conditions),
                )
                .order_by(PlaylistTrack.position, PlaylistTrack.id)
                .limit(1)
            )
            if duplicate is not None:
                return duplicate, False
            position, count = (
                await session.execute(
                    select(func.max(PlaylistTrack.position), func.count()).where(
                        PlaylistTrack.playlist_id == playlist.id
                    )
                )
            ).one()
            track.position = (position or 0) + 1
            playlist.track_count = count + 1
            session.add(track)
            await session.commit()
            return track, True

    async def update_playlist_track(self, track_id: int, **changes: Any) -> PlaylistTrack | None:
        operation_started_at = time.perf_counter()
        async with self.database.session() as session:
            get_started_at = time.perf_counter()
            row = await session.get(PlaylistTrack, track_id)
            _log_slow_db_operation(
                "update_playlist_track.get",
                get_started_at,
                track_id=track_id,
                fields=tuple(changes.keys()),
            )
            if row is None:
                return None
            for key, value in changes.items():
                setattr(row, key, value)
            commit_started_at = time.perf_counter()
            await session.commit()
            _log_slow_db_operation(
                "update_playlist_track.commit",
                commit_started_at,
                track_id=track_id,
                fields=tuple(changes.keys()),
                status=changes.get("download_status"),
            )
            refresh_started_at = time.perf_counter()
            await session.refresh(row)
            _log_slow_db_operation(
                "update_playlist_track.refresh",
                refresh_started_at,
                track_id=track_id,
                fields=tuple(changes.keys()),
                status=changes.get("download_status"),
            )
            _log_slow_db_operation(
                "update_playlist_track.total",
                operation_started_at,
                track_id=track_id,
                fields=tuple(changes.keys()),
                status=changes.get("download_status"),
            )
            return row

    async def reset_waiting_playlist_tracks(self) -> int:
        now = datetime.now(UTC)
        async with self.database.session() as session:
            result = await session.execute(
                update(PlaylistTrack)
                .where(PlaylistTrack.download_status == "waiting")
                .values(
                    download_status="pending",
                    torrent_record_id=None,
                    last_error=None,
                    updated_at=now,
                )
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def sync_playlist_download_status(
        self, task_id: int, status: str, last_error: str | None, *,
        batch_item_ids: set[int] | None = None,
    ) -> set[int]:
        async with self.database.session() as session:
            values: dict[str, Any] = {
                "download_status": status,
                "torrent_record_id": None if status == "deleted" else task_id,
                "last_checked_at": datetime.now(UTC),
                "last_error": last_error,
            }
            if batch_item_ids:
                failures = await session.execute(
                    select(
                        TorrentRecordItem.id, TorrentRecordItem.playlist_track_id,
                        TorrentRecordItem.last_error,
                    ).where(
                        TorrentRecordItem.torrent_record_id == task_id,
                        TorrentRecordItem.playlist_track_id.is_not(None),
                        TorrentRecordItem.status.in_(("ai_review_failed", "organize_failed")),
                    )
                )
                errors = {
                    track_id: error or "歌单目标音轨审核或整理失败。"
                    for item_id, track_id, error in failures if item_id in batch_item_ids
                }
                if errors:
                    values["download_status"] = case(
                        (PlaylistTrack.id.in_(errors), "failed"), else_=status,
                    )
                    values["last_error"] = case(errors, value=PlaylistTrack.id, else_=last_error)
            updated = await session.execute(
                update(PlaylistTrack)
                .where(
                    PlaylistTrack.torrent_record_id == task_id,
                    PlaylistTrack.exists_in_library.is_(False),
                    PlaylistTrack.download_status != "existing",
                )
                .values(**values)
                .returning(PlaylistTrack.playlist_id)
            )
            playlist_ids = set(updated.scalars())
            await session.commit()
            return playlist_ids

    async def list_matched_playlist_library_tracks(
        self,
        playlist_id: int,
    ) -> list[tuple[PlaylistTrack, MusicLibraryTrack]]:
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack, MusicLibraryTrack)
                .join(
                    MusicLibraryTrack,
                    PlaylistTrack.matched_library_track_id == MusicLibraryTrack.id,
                )
                .where(
                    PlaylistTrack.playlist_id == playlist_id,
                    PlaylistTrack.exists_in_library.is_(True),
                    PlaylistTrack.matched_library_track_id.isnot(None),
                )
                .order_by(PlaylistTrack.position, PlaylistTrack.id)
            )
            return [(track, library_track) for track, library_track in result.all()]

    async def reconcile_playlist_library_song_counts(
        self,
        *,
        playlist_id: int,
        media_server_id: str,
        target_counts: Counter[str],
    ) -> tuple[int, int]:
        platform = f"navidrome:{media_server_id}"
        now = datetime.now(UTC)
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack, MusicLibraryTrack)
                .join(
                    MusicLibraryTrack,
                    PlaylistTrack.matched_library_track_id == MusicLibraryTrack.id,
                )
                .where(
                    PlaylistTrack.playlist_id == playlist_id,
                    PlaylistTrack.exists_in_library.is_(True),
                    PlaylistTrack.matched_library_track_id.isnot(None),
                )
                .order_by(PlaylistTrack.position, PlaylistTrack.id)
            )
            matched_rows = list(result.all())
            rows_by_song_id: dict[str, list[PlaylistTrack]] = {}
            for track, library_track in matched_rows:
                rows_by_song_id.setdefault(library_track.navidrome_id, []).append(track)

            requested_ids = tuple(
                song_id for song_id, count in target_counts.items() if count > 0
            )
            library_by_song_id: dict[str, MusicLibraryTrack] = {}
            if requested_ids:
                library_result = await session.execute(
                    select(MusicLibraryTrack).where(
                        MusicLibraryTrack.navidrome_id.in_(requested_ids)
                    )
                )
                library_by_song_id = {
                    item.navidrome_id: item for item in library_result.scalars().all()
                }
            missing_ids = [
                song_id for song_id in requested_ids if song_id not in library_by_song_id
            ]
            if missing_ids:
                raise RuntimeError(
                    "Music library is missing playlist tracks: "
                    + ", ".join(missing_ids[:5])
                )

            removed = 0
            for song_id, rows in rows_by_song_id.items():
                remove_count = max(0, len(rows) - target_counts.get(song_id, 0))
                candidates = sorted(
                    rows,
                    key=lambda row: (
                        row.platform != platform,
                        -row.position,
                        -row.id,
                    ),
                )
                for row in candidates[:remove_count]:
                    await session.delete(row)
                    removed += 1

            max_position_result = await session.execute(
                select(func.max(PlaylistTrack.position)).where(
                    PlaylistTrack.playlist_id == playlist_id
                )
            )
            next_position = int(max_position_result.scalar_one() or 0) + 1
            added = 0
            current_counts = Counter(
                library_track.navidrome_id for _, library_track in matched_rows
            )
            for song_id, target_count in target_counts.items():
                add_count = max(0, target_count - current_counts.get(song_id, 0))
                library_track = library_by_song_id.get(song_id)
                if library_track is None:
                    continue
                for _ in range(add_count):
                    session.add(
                        PlaylistTrack(
                            playlist_id=playlist_id,
                            platform=platform,
                            external_id=song_id,
                            source_key=f"{platform}:{song_id}:{uuid4().hex}",
                            position=next_position,
                            original_title=library_track.title,
                            title=library_track.title,
                            artist=library_track.artist,
                            album=library_track.album,
                            duration=library_track.duration,
                            exists_in_library=True,
                            matched_library_track_id=library_track.id,
                            download_status="library_refreshed",
                            last_checked_at=now,
                            raw_payload={
                                "source": "media_server_playlist",
                                "media_server_id": media_server_id,
                                "navidrome_id": song_id,
                            },
                        )
                    )
                    next_position += 1
                    added += 1

            await session.flush()
            count_result = await session.execute(
                select(func.count()).select_from(PlaylistTrack).where(
                    PlaylistTrack.playlist_id == playlist_id
                )
            )
            playlist = await session.get(Playlist, playlist_id)
            if playlist is not None:
                playlist.track_count = int(count_result.scalar_one())
            await session.commit()
            return added, removed

    async def playlist_track_counts(self, playlist_id: int) -> dict[str, int]:
        status = PlaylistTrack.download_status
        submitted = (
            "submitted",
            "downloading",
            "completed",
            "refreshing_library",
            "library_refreshed",
        )
        async with self.database.session() as session:
            totals = await session.execute(
                select(
                    func.count().label("track_count"),
                    func.count().filter(PlaylistTrack.exists_in_library).label("existing_count"),
                    func.count().filter(status == "queue").label("waiting_count"),
                    func.count().filter(status.in_(submitted)).label("submitted_count"),
                    func.count()
                    .filter(status.in_(PLAYLIST_TRACK_RETRYABLE_STATUSES))
                    .label("failed_count"),
                    or_(
                        func.count().filter(_playlist_track_download_active()) > 0,
                        _active_playlist_jobs(playlist_id),
                    ).label("download_active"),
                )
                .select_from(PlaylistTrack)
                .where(PlaylistTrack.playlist_id == playlist_id)
            )
            return {name: int(value) for name, value in totals.mappings().one().items()}

    async def list_subscriptions(self) -> list[Subscription]:
        async with self.database.session() as session:
            result = await session.execute(select(Subscription).order_by(Subscription.id))
            return list(result.scalars().all())

    async def scraped_album_tracks(self, directory: Path, album: str) -> tuple[TrackMetadata, ...]:
        release_id = MediaFile.metadata_payload["extra"]["netease_album_id"].as_string()
        prefix = os.path.join(str(directory), "")
        relative_path = func.substr(MediaFile.source_path, len(prefix) + 1)
        album_key = normalize_title(album)
        async with self.database.session() as session:
            rows = await session.execute(
                select(
                    MediaFile.source_path, MediaFile.title, MediaFile.artist, MediaFile.album,
                    MediaFile.track_number, release_id,
                )
                .where(
                    MediaFile.status == "success", MediaFile.album.is_not(None),
                    MediaFile.source_path.startswith(prefix, autoescape=True),
                    ~relative_path.contains(os.sep, autoescape=True),
                )
                .order_by(MediaFile.id.desc())
            )
            return tuple(
                TrackMetadata(
                    title=title, artist=artist, album=name, track_number=number,
                    extra={"netease_album_id": rid} if rid else {},
                )
                for path, title, artist, name, number, rid in rows
                if title and Path(path).parent == directory
                and normalize_title(name) == album_key
            )

    async def list_media_files(self) -> list[MediaFile]:
        async with self.database.session() as session:
            result = await session.execute(select(MediaFile).order_by(MediaFile.id.desc()))
            return list(result.scalars().all())

    async def list_download_scraping_results(
        self, torrent_hash: str, task_created_at: datetime
    ) -> list[MediaFile]:
        async with self.database.session() as session:
            result = await session.execute(
                select(MediaFile)
                .where(
                    MediaFile.torrent_hash == torrent_hash,
                    MediaFile.updated_at >= task_created_at,
                )
                .order_by(MediaFile.id)
            )
            return list(result.scalars().all())

    async def list_media_files_page(
        self,
        *,
        offset: int,
        limit: int,
        query: str | None = None,
        status: str | None = None,
        operation_type: str | None = None,
    ) -> tuple[list[MediaFile], int]:
        conditions = []
        if query:
            pattern = f"%{query}%"
            conditions.append(
                or_(
                    MediaFile.title.ilike(pattern),
                    MediaFile.artist.ilike(pattern),
                    MediaFile.album.ilike(pattern),
                    MediaFile.source_path.ilike(pattern),
                    MediaFile.library_path.ilike(pattern),
                    MediaFile.status.ilike(pattern),
                    MediaFile.error_message.ilike(pattern),
                )
            )
        if status:
            conditions.append(MediaFile.status == status)
        if operation_type:
            conditions.append(
                func.coalesce(func.nullif(MediaFile.operation_type, ""), "mapped") == operation_type
            )
        async with self.database.session() as session:
            total_result = await session.execute(
                select(func.count()).select_from(MediaFile).where(*conditions)
            )
            result = await session.execute(
                select(MediaFile)
                .where(*conditions)
                .order_by(MediaFile.id.desc())
                .offset(offset)
                .limit(limit)
            )
            return list(result.scalars().all()), int(total_result.scalar_one())

    async def dashboard_summary(self) -> dict[str, Any]:
        since = datetime.now(UTC) - timedelta(days=7)
        async with self.database.session() as session:
            active_download_condition = and_(
                TorrentRecord.status.not_in(
                    ("library_refreshed", "library_refresh_skipped", "interrupted")
                ),
                or_(
                    TorrentRecord.status != "completed",
                    _completed_download_needs_processing(),
                ),
            )
            library_total = await session.execute(
                select(func.count()).select_from(MusicLibraryTrack)
            )
            library_albums = await session.execute(
                select(func.count(func.distinct(func.lower(func.trim(MusicLibraryTrack.album)))))
                .select_from(MusicLibraryTrack)
                .where(
                    MusicLibraryTrack.album.isnot(None),
                    func.trim(MusicLibraryTrack.album) != "",
                )
            )
            library_artists = await session.execute(
                select(func.count(func.distinct(func.lower(func.trim(MusicLibraryTrack.artist)))))
                .select_from(MusicLibraryTrack)
                .where(
                    MusicLibraryTrack.artist.isnot(None),
                    func.trim(MusicLibraryTrack.artist) != "",
                )
            )
            recent_library = await session.execute(
                select(func.count())
                .select_from(MusicLibraryTrack)
                .where(MusicLibraryTrack.created_at >= since)
            )
            last_library_synced = await session.execute(
                select(func.max(MusicLibraryTrack.last_synced_at)).select_from(MusicLibraryTrack)
            )

            playlist_total = await session.execute(select(func.count()).select_from(Playlist))
            playlist_tracks = await session.execute(
                select(func.count()).select_from(PlaylistTrack)
            )
            playlist_existing = await session.execute(
                select(func.count())
                .select_from(PlaylistTrack)
                .where(
                    or_(
                        PlaylistTrack.exists_in_library.is_(True),
                        PlaylistTrack.download_status == "existing",
                    )
                )
            )
            playlist_pending = await session.execute(
                select(func.count())
                .select_from(PlaylistTrack)
                .where(PlaylistTrack.download_status.in_(("pending", "queue", "searching")))
            )
            playlist_failed = await session.execute(
                select(func.count())
                .select_from(PlaylistTrack)
                .where(
                    PlaylistTrack.download_status.in_(
                        ("failed", "not_found", "deleted", "source_directory_not_found")
                    )
                )
            )

            download_total = await session.execute(
                select(func.count()).select_from(TorrentRecord)
            )
            download_active = await session.execute(
                select(func.count())
                .select_from(TorrentRecord)
                .where(active_download_condition)
            )
            download_completed_7d = await session.execute(
                select(func.count())
                .select_from(TorrentRecord)
                .where(
                    or_(
                        TorrentRecord.completed_at >= since,
                        TorrentRecord.library_refreshed_at >= since,
                    )
                )
            )
            download_failed = await session.execute(
                select(func.count())
                .select_from(TorrentRecord)
                .where(TorrentRecord.status.in_(("failed", "source_directory_not_found")))
            )
            download_status_rows = await session.execute(
                select(TorrentRecord.status, func.count())
                .select_from(TorrentRecord)
                .group_by(TorrentRecord.status)
            )
            recent_downloads = await session.execute(
                select(TorrentRecord).order_by(TorrentRecord.updated_at.desc()).limit(5)
            )

            media_total = await session.execute(select(func.count()).select_from(MediaFile))
            media_success = await session.execute(
                select(func.count()).select_from(MediaFile).where(MediaFile.status == "success")
            )
            media_failed = await session.execute(
                select(func.count()).select_from(MediaFile).where(MediaFile.status == "failed")
            )
            media_recent_7d = await session.execute(
                select(func.count()).select_from(MediaFile).where(MediaFile.created_at >= since)
            )
            recent_media = await session.execute(
                select(MediaFile).order_by(MediaFile.updated_at.desc()).limit(5)
            )

            task_status_rows = await session.execute(
                select(SystemTask.status, func.count())
                .select_from(SystemTask)
                .where(SystemTask.failure_dismissed_at.is_(None))
                .group_by(SystemTask.status)
            )
            slow_task_threshold = datetime.now(UTC) - timedelta(seconds=SLOW_SYSTEM_TASK_SECONDS)
            slow_tasks = await session.execute(
                select(func.count())
                .select_from(SystemTask)
                .where(
                    SystemTask.status == "RUNNING",
                    SystemTask.started_at.isnot(None),
                    SystemTask.started_at <= slow_task_threshold,
                )
            )

            task_counts = {str(status): int(count) for status, count in task_status_rows.all()}
            return {
                "library": {
                    "songs": int(library_total.scalar_one()),
                    "albums": int(library_albums.scalar_one()),
                    "artists": int(library_artists.scalar_one()),
                    "recent_7d_songs": int(recent_library.scalar_one()),
                    "last_synced_at": last_library_synced.scalar_one(),
                },
                "playlists": {
                    "playlists": int(playlist_total.scalar_one()),
                    "tracks": int(playlist_tracks.scalar_one()),
                    "existing_tracks": int(playlist_existing.scalar_one()),
                    "pending_tracks": int(playlist_pending.scalar_one()),
                    "failed_tracks": int(playlist_failed.scalar_one()),
                },
                "downloads": {
                    "total": int(download_total.scalar_one()),
                    "active": int(download_active.scalar_one()),
                    "completed_7d": int(download_completed_7d.scalar_one()),
                    "failed": int(download_failed.scalar_one()),
                    "status_counts": {
                        str(status): int(count) for status, count in download_status_rows.all()
                    },
                    "recent": list(recent_downloads.scalars().all()),
                },
                "media": {
                    "total": int(media_total.scalar_one()),
                    "success": int(media_success.scalar_one()),
                    "failed": int(media_failed.scalar_one()),
                    "recent_7d": int(media_recent_7d.scalar_one()),
                    "recent": list(recent_media.scalars().all()),
                },
                "tasks": {
                    "waiting": task_counts.get("WAIT", 0),
                    "running": task_counts.get("RUNNING", 0),
                    "failed": task_counts.get("FAILED", 0),
                    "slow": int(slow_tasks.scalar_one()),
                },
            }

    async def get_media_file(self, media_id: int) -> MediaFile | None:
        async with self.database.session() as session:
            return await session.get(MediaFile, media_id)

    async def get_media_file_by_source_path(self, source_path: Path) -> MediaFile | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(MediaFile).where(MediaFile.source_path == str(source_path))
            )
            return result.scalars().first()

    async def delete_media_file(self, media_id: int) -> bool:
        async with self.database.session() as session:
            row = await session.get(MediaFile, media_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def get_music_library_track(self, navidrome_id: str) -> MusicLibraryTrack | None:
        async with self.database.session() as session:
            return await session.scalar(
                select(MusicLibraryTrack).where(MusicLibraryTrack.navidrome_id == navidrome_id)
            )

    async def list_music_library_tracks(self) -> list[MusicLibraryTrack]:
        async with self.database.session() as session:
            result = await session.execute(
                select(MusicLibraryTrack).order_by(
                    MusicLibraryTrack.artist,
                    MusicLibraryTrack.album,
                    MusicLibraryTrack.title,
                )
            )
            return list(result.scalars().all())

    async def delete_music_library_tracks(self, track_ids: Iterable[int]) -> int:
        ids = tuple(dict.fromkeys(track_ids))
        if not ids:
            return 0
        async with self.database.session() as session:
            await session.execute(
                update(PlaylistTrack)
                .where(PlaylistTrack.matched_library_track_id.in_(ids))
                .values(
                    matched_library_track_id=None,
                    exists_in_library=False,
                    download_status=case(
                        (PlaylistTrack.download_status == "existing", "pending"),
                        else_=PlaylistTrack.download_status,
                    ),
                )
            )
            result = await session.execute(
                delete(MusicLibraryTrack).where(MusicLibraryTrack.id.in_(ids))
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def list_playlist_ids_by_matched_library_tracks(
        self,
        track_ids: Iterable[int],
    ) -> tuple[int, ...]:
        ids = tuple(dict.fromkeys(track_ids))
        if not ids:
            return ()
        async with self.database.session() as session:
            result = await session.execute(
                select(PlaylistTrack.playlist_id)
                .where(PlaylistTrack.matched_library_track_id.in_(ids))
                .distinct()
                .order_by(PlaylistTrack.playlist_id)
            )
            return tuple(int(playlist_id) for playlist_id in result.scalars().all())

    async def list_music_library_tracks_page(
        self,
        offset: int,
        limit: int,
        query: str | None = None,
        artist_id: int | None = None,
    ) -> tuple[list[MusicLibraryTrack], int, int, int]:
        conditions = []
        if query:
            pattern = f"%{query}%"
            conditions.append(
                or_(
                    MusicLibraryTrack.title.ilike(pattern),
                    MusicLibraryTrack.artist.ilike(pattern),
                    MusicLibraryTrack.album.ilike(pattern),
                    MusicLibraryTrack.path.ilike(pattern),
                    MusicLibraryTrack.year.cast(String).ilike(pattern),
                )
            )
        async with self.database.session() as session:
            if artist_id is not None:
                name_rows = await session.execute(
                    select(Artist.normalized_name, ArtistAlias.normalized_alias)
                    .outerjoin(ArtistAlias, ArtistAlias.artist_id == Artist.id)
                    .where(Artist.id == artist_id)
                )
                names = {name for row in name_rows for name in row if name}
                if not names:
                    return [], 0, 0, 0

                credits = await session.scalars(
                    select(MusicLibraryTrack.artist)
                    .where(*conditions, MusicLibraryTrack.artist.is_not(None))
                    .distinct()
                )
                matched_credits = [
                    credit for credit in credits if credit and names & _artist_credit_keys(credit)
                ]
                if not matched_credits:
                    return [], 0, 0, 0
                conditions.append(MusicLibraryTrack.artist.in_(matched_credits))

            total_result = await session.execute(
                select(func.count()).select_from(MusicLibraryTrack).where(*conditions)
            )
            album_result = await session.execute(
                select(func.count(func.distinct(func.lower(func.trim(MusicLibraryTrack.album)))))
                .select_from(MusicLibraryTrack)
                .where(
                    *conditions,
                    MusicLibraryTrack.album.isnot(None),
                    func.trim(MusicLibraryTrack.album) != "",
                )
            )
            artist_result = await session.execute(
                select(func.count(func.distinct(func.lower(func.trim(MusicLibraryTrack.artist)))))
                .select_from(MusicLibraryTrack)
                .where(
                    *conditions,
                    MusicLibraryTrack.artist.isnot(None),
                    func.trim(MusicLibraryTrack.artist) != "",
                )
            )
            result = await session.execute(
                select(MusicLibraryTrack)
                .where(*conditions)
                .order_by(
                    MusicLibraryTrack.artist,
                    MusicLibraryTrack.album,
                    MusicLibraryTrack.title,
                    MusicLibraryTrack.id,
                )
                .offset(offset)
                .limit(limit)
            )
            return (
                list(result.scalars().all()),
                int(total_result.scalar_one()),
                int(album_result.scalar_one()),
                int(artist_result.scalar_one()),
            )

    async def sync_music_library_track_page(
        self,
        tracks: list[dict[str, Any]],
        *,
        synced_at: datetime,
    ) -> MusicLibraryPageSyncResult:
        payloads_by_id: dict[str, dict[str, Any]] = {}
        for payload in tracks:
            navidrome_id = str(payload.get("id") or "").strip()
            if navidrome_id and navidrome_id not in payloads_by_id:
                payloads_by_id[navidrome_id] = payload
        if not payloads_by_id:
            return MusicLibraryPageSyncResult(
                total=0,
                written=0,
                unchanged=0,
                changed_track_ids=(),
            )

        written = 0
        unchanged = 0
        changed_track_ids: tuple[int, ...] = ()
        async with self.database.session() as session:
            result = await session.execute(
                select(MusicLibraryTrack).where(
                    MusicLibraryTrack.navidrome_id.in_(tuple(payloads_by_id))
                )
            )
            existing = {item.navidrome_id: item for item in result.scalars().all()}
            changed_rows: list[MusicLibraryTrack] = []
            for navidrome_id, payload in payloads_by_id.items():
                row = existing.get(navidrome_id)
                title = str(payload.get("title") or payload.get("name") or "-")
                artist = _optional_string(payload.get("artist"))
                raw_payload = payload.get("raw_payload")
                values: dict[str, Any] = {
                    "title": title,
                    "artist": artist,
                    "album": _optional_string(payload.get("album")),
                    "duration": _optional_int(payload.get("duration")),
                    "size": _optional_int(payload.get("size")),
                    "year": _optional_int(payload.get("year")),
                    "suffix": _optional_string(payload.get("suffix")),
                    "path": _optional_string(payload.get("path")),
                    "content_type": _optional_string(
                        payload.get("contentType") or payload.get("content_type")
                    ),
                    "raw_payload": raw_payload if isinstance(raw_payload, dict) else payload,
                }
                match_fields_changed = (
                    row is None or row.title != title or row.artist != artist
                )
                if row is not None and all(
                    getattr(row, field) == value for field, value in values.items()
                ):
                    unchanged += 1
                    continue
                if row is None:
                    row = MusicLibraryTrack(navidrome_id=navidrome_id, title="")
                    session.add(row)
                if match_fields_changed:
                    changed_rows.append(row)
                for field, value in values.items():
                    setattr(row, field, value)
                row.last_synced_at = synced_at
                written += 1
            if written:
                await session.flush()
                changed_track_ids = tuple(row.id for row in changed_rows)
            await session.commit()
        return MusicLibraryPageSyncResult(
            total=len(payloads_by_id),
            written=written,
            unchanged=unchanged,
            changed_track_ids=changed_track_ids,
        )

    async def update_music_library_playback_stats(
        self,
        stats: MediaServerPlaybackStats,
    ) -> None:
        starred_song_ids = set(stats.starred_song_ids)
        starred_artist_keys = {normalize_artist_name(name) for name in stats.starred_artist_names}
        async with self.database.session() as session:
            result = await session.execute(select(MusicLibraryTrack))
            rows = list(result.scalars().all())
            for row in rows:
                payload = dict(row.raw_payload or {})
                if row.navidrome_id in stats.play_count_by_song_id:
                    payload["playCount"] = max(
                        int(stats.play_count_by_song_id[row.navidrome_id]),
                        0,
                    )
                payload["starred"] = row.navidrome_id in starred_song_ids
                artist_keys = _artist_credit_keys(row.artist or "")
                payload["starred_artist"] = bool(artist_keys & starred_artist_keys)
                row.raw_payload = payload
            await session.commit()

    async def get_music_library_statistics(self, *, limit: int = 5) -> dict[str, Any]:
        async with self.database.session() as session:
            result = await session.execute(
                select(MusicLibraryTrack).order_by(
                    MusicLibraryTrack.artist,
                    MusicLibraryTrack.album,
                    MusicLibraryTrack.title,
                    MusicLibraryTrack.id,
                )
            )
            rows = list(result.scalars().all())

        albums = {
            normalize_title(row.album)
            for row in rows
            if row.album and normalize_title(row.album)
        }
        artists = {
            normalize_artist_name(name)
            for row in rows
            for name in split_artist_credit(row.artist)
            if normalize_artist_name(name)
        }
        total_plays = 0
        total_duration = 0
        for row in rows:
            payload = row.raw_payload if isinstance(row.raw_payload, dict) else {}
            play_count = _optional_nonnegative_int(
                payload.get("playCount", payload.get("play_count"))
            )
            duration = max(int(row.duration or 0), 0)
            total_plays += play_count
            total_duration += duration * play_count
        play_frequency_songs, play_frequency_artists = _music_library_play_frequency(rows)
        return {
            "songs": len(rows),
            "albums": len(albums),
            "artists": len(artists),
            "play_count": total_plays,
            "play_duration_seconds": total_duration,
            "play_frequency_songs": play_frequency_songs[:limit],
            "play_frequency_artists": play_frequency_artists[:limit],
        }

    async def get_music_library_play_frequency(
        self,
        *,
        category: str,
        offset: int,
        limit: int,
    ) -> tuple[list[dict[str, Any]], int]:
        async with self.database.session() as session:
            result = await session.execute(select(MusicLibraryTrack))
            rows = list(result.scalars().all())
        songs, artists = _music_library_play_frequency(rows)
        items = songs if category == "songs" else artists if category == "artists" else None
        if items is None:
            raise ValueError(f"Unsupported music library frequency category: {category}")
        return items[offset : offset + limit], len(items)

    async def delete_music_library_tracks_missing_from(
        self,
        seen_ids: set[str],
        *,
        page_size: int = 500,
    ) -> tuple[int, ...]:
        deleted_track_ids: list[int] = []
        last_id = 0
        async with self.database.session() as session:
            async with session.begin():
                while True:
                    result = await session.execute(
                        select(MusicLibraryTrack.id, MusicLibraryTrack.navidrome_id)
                        .where(MusicLibraryTrack.id > last_id)
                        .order_by(MusicLibraryTrack.id)
                        .limit(page_size)
                    )
                    rows = result.all()
                    if not rows:
                        break
                    last_id = int(rows[-1].id)
                    page_deleted_ids = [
                        int(row.id) for row in rows if row.navidrome_id not in seen_ids
                    ]
                    if page_deleted_ids:
                        await session.execute(
                            delete(MusicLibraryTrack).where(
                                MusicLibraryTrack.id.in_(page_deleted_ids)
                            )
                        )
                        deleted_track_ids.extend(page_deleted_ids)
                    if len(rows) < page_size:
                        break
        return tuple(deleted_track_ids)

    async def create_subscription(
        self,
        *,
        kind: str,
        name: str,
        external_id: str | None = None,
        enabled: bool = True,
    ) -> Subscription:
        async with self.database.session() as session:
            subscription = Subscription(
                kind=kind,
                name=name,
                external_id=external_id,
                enabled=enabled,
                payload={},
            )
            session.add(subscription)
            await session.commit()
            await session.refresh(subscription)
            return subscription

    async def mark_subscription_checked(self, subscription_id: int) -> None:
        async with self.database.session() as session:
            result = await session.execute(
                select(Subscription).where(Subscription.id == subscription_id)
            )
            subscription = result.scalar_one_or_none()
            if subscription is None:
                return
            subscription.last_checked_at = datetime.now(UTC)
            await session.commit()

    async def list_indexer_sites(self) -> list[IndexerSite]:
        async with self.database.session() as session:
            result = await session.execute(
                select(IndexerSite).order_by(IndexerSite.priority, IndexerSite.name, IndexerSite.id)
            )
            return list(result.scalars().all())

    async def create_indexer_site(
        self,
        *,
        name: str,
        base_url: str,
        cookie: str | None = None,
        auth_type: str = "cookie",
        api_key: str | None = None,
        user_agent: str | None = None,
        priority: int = 100,
        max_concurrency: int = 2,
        use_proxy: bool = False,
        enabled: bool = True,
    ) -> IndexerSite:
        async with self.database.session() as session:
            site = IndexerSite(
                name=name,
                base_url=base_url,
                cookie=cookie,
                auth_type=auth_type,
                api_key=api_key,
                user_agent=user_agent,
                priority=priority,
                max_concurrency=max_concurrency,
                use_proxy=use_proxy,
                enabled=enabled,
            )
            session.add(site)
            await session.commit()
            await session.refresh(site)
            return site

    async def update_indexer_site(
        self,
        site_id: str,
        *,
        name: str,
        base_url: str,
        cookie: str | None = None,
        auth_type: str = "cookie",
        api_key: str | None = None,
        user_agent: str | None = None,
        priority: int = 100,
        max_concurrency: int = 2,
        use_proxy: bool = False,
        enabled: bool = True,
    ) -> IndexerSite | None:
        async with self.database.session() as session:
            result = await session.execute(select(IndexerSite).where(IndexerSite.id == site_id))
            site = result.scalar_one_or_none()
            if site is None:
                return None
            site.name = name
            site.base_url = base_url
            site.cookie = cookie
            site.auth_type = auth_type
            site.api_key = api_key
            site.user_agent = user_agent
            site.priority = priority
            site.max_concurrency = max_concurrency
            site.use_proxy = use_proxy
            site.enabled = enabled
            await session.commit()
            await session.refresh(site)
            return site

    async def reorder_indexer_sites(self, site_ids: list[str]) -> list[IndexerSite]:
        async with self.database.session() as session:
            result = await session.execute(select(IndexerSite))
            sites_by_id = {site.id: site for site in result.scalars().all()}
            if set(site_ids) != set(sites_by_id) or len(site_ids) != len(sites_by_id):
                raise ValueError("Site order must include every configured site exactly once.")
            for priority, site_id in enumerate(site_ids, start=1):
                sites_by_id[site_id].priority = priority
            await session.commit()
            return [sites_by_id[site_id] for site_id in site_ids]

    async def delete_indexer_site(self, site_id: str) -> bool:
        async with self.database.session() as session:
            site = await session.get(IndexerSite, site_id)
            if site is None:
                return False
            await session.delete(site)
            await session.commit()
            return True

    # ── Artist queries ──────────────────────────────────────────

    async def find_artist_id_by_alias(self, alias: str) -> int | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(ArtistAlias).where(ArtistAlias.alias == alias).limit(1)
            )
            row = result.scalars().first()
            return row.artist_id if row is not None else None

    async def find_artist_by_normalized(self, normalized: str) -> Artist | None:
        async with self.database.session() as session:
            result = await session.execute(
                select(Artist).where(Artist.normalized_name == normalized).limit(1)
            )
            return result.scalars().first()

    async def list_artists_by_identity_candidates(
        self,
        *,
        aliases: tuple[str, ...],
        normalized_names: tuple[str, ...],
    ) -> list[Artist]:
        alias_names = tuple(dict.fromkeys(alias for alias in aliases if alias))
        normalized_values = tuple(
            dict.fromkeys(value for value in normalized_names if value)
        )
        conditions = []
        if alias_names:
            alias_artist_ids = select(ArtistAlias.artist_id).where(
                ArtistAlias.alias.in_(alias_names)
            )
            conditions.append(Artist.id.in_(alias_artist_ids))
        if normalized_values:
            conditions.append(Artist.normalized_name.in_(normalized_values))
            normalized_alias_artist_ids = select(ArtistAlias.artist_id).where(
                ArtistAlias.normalized_alias.in_(normalized_values)
            )
            conditions.append(Artist.id.in_(normalized_alias_artist_ids))
        if not conditions:
            return []
        async with self.database.session() as session:
            result = await session.execute(
                select(Artist).where(or_(*conditions)).order_by(Artist.id)
            )
            return list(result.scalars().all())

    async def list_artist_alias_owners(
        self,
        normalized_aliases: tuple[str, ...],
    ) -> dict[str, tuple[int, ...]]:
        if not normalized_aliases:
            return {}
        async with self.database.session() as session:
            result = await session.execute(
                select(ArtistAlias.normalized_alias, ArtistAlias.artist_id).where(
                    ArtistAlias.normalized_alias.in_(normalized_aliases)
                )
            )
            owners: dict[str, list[int]] = {}
            for alias, artist_id in result.all():
                owners.setdefault(alias, []).append(artist_id)
            return {
                alias: tuple(dict.fromkeys(artist_ids))
                for alias, artist_ids in owners.items()
            }

    async def get_artist(self, artist_id: int) -> Artist | None:
        async with self.database.session() as session:
            return await session.get(Artist, artist_id)

    async def create_artist(
        self,
        *,
        name: str,
        normalized_name: str,
        external_ids: dict[str, str],
    ) -> Artist:
        async with self.database.session() as session:
            artist = Artist(
                name=name,
                normalized_name=normalized_name,
                external_ids=external_ids,
            )
            session.add(artist)
            await session.commit()
            await session.refresh(artist)
            return artist

    async def list_artists_by_musicbrainz_id(self, mbid: str) -> list[Artist]:
        async with self.database.session() as session:
            result = await session.scalars(
                select(Artist).where(Artist.external_ids["musicbrainz"].as_string() == mbid)
            )
            return list(result.all())

    async def bind_musicbrainz_artist(
        self,
        artist_id: int,
        *,
        musicbrainz_id: str,
        name: str,
        normalized_name: str,
    ) -> None:
        async with self.database.session() as session:
            artist = await session.get(Artist, artist_id)
            if artist is None or (artist.external_ids or {}).get("musicbrainz"):
                return
            previous = artist.name
            result = await session.execute(
                select(ArtistAlias).where(
                    ArtistAlias.artist_id == artist_id,
                    ArtistAlias.alias.in_((previous, name)),
                )
            )
            aliases = {alias.alias: alias for alias in result.scalars()}
            previous_alias = aliases.get(previous)
            if previous != name and (
                previous_alias is None or previous_alias.source != "user_primary"
            ):
                if previous_alias is None:
                    session.add(
                        ArtistAlias(
                            artist_id=artist_id, alias=previous, source="previous_name",
                        )
                    )
                elif previous_alias.source == "primary":
                    previous_alias.source = "previous_name"

                primary_alias = aliases.get(name)
                if primary_alias is None:
                    session.add(
                        ArtistAlias(
                            artist_id=artist_id, alias=name, source="primary",
                        )
                    )
                else:
                    primary_alias.source = "primary"
                artist.name = name
                artist.normalized_name = normalized_name
            artist.external_ids = {**(artist.external_ids or {}), "musicbrainz": musicbrainz_id}
            await session.commit()

    async def list_artist_names_and_aliases(self) -> list[tuple[int, str, str | None]]:
        async with self.database.session() as session:
            result = await session.execute(
                select(Artist.id, Artist.name, ArtistAlias.alias)
                .outerjoin(ArtistAlias, ArtistAlias.artist_id == Artist.id)
            )
            return list(result.tuples().all())

    async def remap_artist_directory_paths(
        self,
        root: Path,
        directories: dict[Path, Path],
        directory_keys: dict[str, str],
        *,
        include_source_paths: bool,
    ) -> None:
        async with self.database.session() as session:
            media_files = await session.execute(select(MediaFile))
            for media in media_files.scalars():
                library_path = remap_library_path(media.library_path, root, directories)
                if include_source_paths:
                    source_path = remap_library_path(media.source_path, root, directories)
                    if source_path is not None:
                        media.source_path = source_path
                media.library_path = library_path

            result = await session.execute(select(AlbumIdentityLocation))
            locations = {
                (row.media_server_id, row.library_directory_key): row
                for row in result.scalars()
            }
            for (server_id, key), location in tuple(locations.items()):
                directory, separator, album = key.rpartition("|album:")
                if not separator:
                    continue
                for previous, current in directory_keys.items():
                    if directory != previous and not directory.startswith(previous + "/"):
                        continue
                    replacement = f"{current}{directory[len(previous):]}|album:{album}"
                    existing = locations.get((server_id, replacement))
                    if existing is None:
                        location.library_directory_key = replacement
                        locations[server_id, replacement] = location
                    elif existing.anchor_id == location.anchor_id:
                        await session.delete(location)
                    else:
                        raise ValueError(f"Conflicting album directory references: {replacement}")
                    break
            await session.commit()

    async def update_artist_profile(
        self,
        artist_id: int,
        *,
        name: str,
        normalized_name: str,
        aliases: tuple[tuple[str, str], ...],
    ) -> Artist | None:
        async with self.database.session() as session:
            artist = await session.get(Artist, artist_id)
            if artist is None:
                return None
            primary_source = "user_primary" if artist.name != name else "primary"
            if primary_source == "primary":
                current_primary = await session.execute(
                    select(ArtistAlias.id).where(
                        ArtistAlias.artist_id == artist_id,
                        ArtistAlias.alias == name,
                        ArtistAlias.source == "user_primary",
                    ).limit(1)
                )
                if current_primary.scalar_one_or_none() is not None:
                    primary_source = "user_primary"
            artist.name = name
            artist.normalized_name = normalized_name
            await session.execute(delete(ArtistAlias).where(ArtistAlias.artist_id == artist_id))
            seen: set[str] = set()
            for alias, source in aliases:
                alias_name = alias.strip()
                if not alias_name or alias_name in seen:
                    continue
                session.add(
                    ArtistAlias(
                        artist_id=artist_id, alias=alias_name,
                        source=primary_source if alias_name == name else source,
                    )
                )
                seen.add(alias_name)
            await session.commit()
            await session.refresh(artist)
            return artist

    async def merge_artist_records(
        self,
        target_id: int,
        source_ids: tuple[int, ...],
        *,
        musicbrainz_id: str | None = None,
        canonical_name: str | None = None,
    ) -> None:
        if not source_ids or target_id in source_ids:
            raise ValueError("Select another artist to merge")
        artist_ids = {target_id, *source_ids}
        async with self.database.session() as session:
            result = await session.scalars(
                select(Artist).where(Artist.id.in_(artist_ids)).order_by(Artist.id).with_for_update()
            )
            artists = {artist.id: artist for artist in result}
            if artists.keys() != artist_ids:
                raise ValueError("Artist not found")
            target = artists[target_id]
            sources = [artist for artist_id, artist in artists.items() if artist_id != target_id]
            if musicbrainz_id and any(
                (artist.external_ids or {}).get("musicbrainz") not in (None, "", musicbrainz_id)
                for artist in artists.values()
            ):
                raise ValueError("Artists have conflicting MusicBrainz IDs")

            alias_rows = await session.scalars(
                select(ArtistAlias)
                .where(ArtistAlias.artist_id.in_(artist_ids))
                .order_by((ArtistAlias.artist_id == target_id).desc(), ArtistAlias.id)
            )
            aliases: dict[str, ArtistAlias] = {}
            for alias in alias_rows:
                if alias.alias in aliases:
                    await session.delete(alias)
                else:
                    alias.artist_id = target_id
                    aliases[alias.alias] = alias
            for artist in artists.values():
                if artist.name not in aliases:
                    alias = ArtistAlias(
                        artist_id=target_id, alias=artist.name, source="previous_name",
                    )
                    session.add(alias)
                    aliases[artist.name] = alias

            if canonical_name:
                target.name = canonical_name
                target.normalized_name = normalize_artist_name(canonical_name)
                primary = aliases.get(canonical_name)
                if primary is None:
                    session.add(
                        ArtistAlias(artist_id=target_id, alias=canonical_name, source="primary")
                    )
                elif primary.source != "user_primary":
                    primary.source = "primary"

            external_ids = {}
            for source in sources:
                external_ids.update(source.external_ids or {})
                await session.delete(source)
            external_ids.update(target.external_ids or {})
            if musicbrainz_id:
                external_ids["musicbrainz"] = musicbrainz_id
            target.external_ids = external_ids
            await session.commit()

    async def add_alias(self, artist_id: int, alias: str, source: str = "manual") -> None:
        async with self.database.session() as session:
            # Check for duplicate
            result = await session.execute(
                select(ArtistAlias).where(
                    ArtistAlias.artist_id == artist_id, ArtistAlias.alias == alias
                ).limit(1)
            )
            existing = result.scalars().first()
            if existing is not None:
                return
            row = ArtistAlias(artist_id=artist_id, alias=alias, source=source)
            session.add(row)
            await session.commit()

    async def add_aliases(self, artist_id: int, aliases: tuple[tuple[str, str], ...]) -> None:
        if not aliases:
            return
        names = tuple(dict.fromkeys(alias for alias, _source in aliases if alias))
        if not names:
            return
        async with self.database.session() as session:
            result = await session.execute(
                select(ArtistAlias.alias).where(
                    ArtistAlias.artist_id == artist_id,
                    ArtistAlias.alias.in_(names),
                )
            )
            existing = set(result.scalars().all())
            for alias, source in aliases:
                if not alias or alias in existing:
                    continue
                session.add(ArtistAlias(artist_id=artist_id, alias=alias, source=source))
                existing.add(alias)
            await session.commit()

    async def list_artist_aliases(self, artist_id: int) -> list[str]:
        async with self.database.session() as session:
            result = await session.execute(
                select(ArtistAlias).where(ArtistAlias.artist_id == artist_id)
            )
            rows = result.scalars().all()
            artist = await session.get(Artist, artist_id)
            aliases = [artist.name] if artist else []
            artist_name = artist.name if artist else None
            aliases.extend(row.alias for row in rows if row.alias != artist_name)
            # Deduplicate while preserving order
            seen: set[str] = set()
            unique: list[str] = []
            for a in aliases:
                if a not in seen:
                    seen.add(a)
                    unique.append(a)
            return unique

    async def search_artist_options(
        self, *, query: str | None, exclude_id: int | None, limit: int,
    ) -> list[tuple[int, str, list[str]]]:
        statement = select(Artist.id, Artist.name)
        if query:
            statement = statement.where(_artist_search_condition(query))
        if exclude_id is not None:
            statement = statement.where(Artist.id != exclude_id)
        page = statement.order_by(func.lower(Artist.name), Artist.id).limit(limit).subquery()
        async with self.database.session() as session:
            result = await session.execute(
                select(page.c.id, page.c.name, ArtistAlias.alias)
                .outerjoin(ArtistAlias, ArtistAlias.artist_id == page.c.id)
                .order_by(func.lower(page.c.name), page.c.id, ArtistAlias.id)
            )
            options: dict[int, tuple[str, dict[str, None]]] = {}
            for artist_id, name, alias in result:
                _, aliases = options.setdefault(artist_id, (name, {}))
                if alias and alias != name:
                    aliases[alias] = None
            return [
                (artist_id, name, list(aliases)) for artist_id, (name, aliases) in options.items()
            ]

    async def list_all_artists(self) -> list[Artist]:
        async with self.database.session() as session:
            result = await session.execute(select(Artist).order_by(Artist.name))
            return list(result.scalars().all())

    async def list_artists_page(
        self,
        *,
        offset: int,
        limit: int,
        query: str | None = None,
    ) -> tuple[list[tuple[Artist, list[str], int]], int]:
        conditions = [_artist_search_condition(query)] if query else []
        async with self.database.session() as session:
            name_rows = await session.execute(
                select(Artist, ArtistAlias.alias, ArtistAlias.normalized_alias)
                .outerjoin(ArtistAlias, ArtistAlias.artist_id == Artist.id)
                .where(*conditions)
                .order_by(ArtistAlias.id)
            )
            artists: dict[int, Artist] = {}
            aliases_by_artist: dict[int, dict[str, None]] = defaultdict(dict)
            artist_ids_by_name: dict[str, set[int]] = defaultdict(set)
            for artist, alias, normalized_alias in name_rows:
                artists[artist.id] = artist
                if artist.normalized_name:
                    artist_ids_by_name[artist.normalized_name].add(artist.id)
                if alias and alias != artist.name:
                    aliases_by_artist[artist.id][alias] = None
                if normalized_alias:
                    artist_ids_by_name[normalized_alias].add(artist.id)

            counts: Counter[int] = Counter()
            if artist_ids_by_name:
                credits = await session.execute(
                    select(MusicLibraryTrack.artist, func.count())
                    .where(MusicLibraryTrack.artist.is_not(None))
                    .group_by(MusicLibraryTrack.artist)
                )
                for credit, count in credits:
                    if not credit:
                        continue
                    matched_ids = {
                        artist_id
                        for key in _artist_credit_keys(credit)
                        for artist_id in artist_ids_by_name.get(key, ())
                    }
                    for artist_id in matched_ids:
                        counts[artist_id] += count

            ordered = sorted(
                artists.values(), key=lambda row: (-counts[row.id], row.name.casefold(), row.id)
            )
            rows = [
                (artist, list(aliases_by_artist[artist.id]), counts[artist.id])
                for artist in ordered[offset : offset + limit]
            ]
            return rows, len(artists)

    async def clear_all_artists(self) -> tuple[int, int]:
        """Delete all artists and aliases. Returns (deleted_aliases, deleted_artists)."""
        async with self.database.session() as session:
            alias_result = await session.execute(select(ArtistAlias))
            aliases = alias_result.scalars().all()
            for row in aliases:
                await session.delete(row)
            artist_result = await session.execute(select(Artist))
            artists = artist_result.scalars().all()
            for row in artists:
                await session.delete(row)
            await session.commit()
            return len(aliases), len(artists)

    async def list_distinct_artists(self) -> list[str]:
        """Return unique artist names from media files, library tracks, and playlists."""
        async with self.database.session() as session:
            media_result = await session.execute(
                select(MediaFile.artist).where(
                    MediaFile.artist.isnot(None),
                    MediaFile.artist != "",
                ).distinct()
            )
            library_result = await session.execute(
                select(MusicLibraryTrack.artist).where(
                    MusicLibraryTrack.artist.isnot(None),
                    MusicLibraryTrack.artist != "",
                ).distinct()
            )
            playlist_result = await session.execute(
                select(PlaylistTrack.artist).where(
                    PlaylistTrack.artist.isnot(None),
                    PlaylistTrack.artist != "",
                ).distinct()
            )
            album_artist_fields = (
                MediaFile.metadata_payload["album_artist"].as_string(),
                MusicLibraryTrack.raw_payload["albumArtist"].as_string(),
                MusicLibraryTrack.raw_payload["displayAlbumArtist"].as_string(),
            )
            names = [
                name
                for result in (media_result, library_result, playlist_result)
                for name in result.scalars()
                if name
            ]
            for field in album_artist_fields:
                album_artists = await session.execute(
                    select(field).where(field.isnot(None), field != "").distinct()
                )
                names.extend(name for name in album_artists.scalars() if name)
            return list(dict.fromkeys(names))


def _assign_config_fields(row: object, payload: dict[str, Any], fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in payload:
            setattr(row, field, payload[field])


def _merge_system_settings_defaults(value: object) -> dict[str, Any]:
    settings = dict(value) if isinstance(value, dict) else {}
    return _merge_dict_defaults(settings, DEFAULT_SYSTEM_SETTINGS)


def _merge_dict_defaults(value: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    merged = dict(value)
    for key, default_value in defaults.items():
        current = merged.get(key)
        if isinstance(default_value, dict):
            merged[key] = _merge_dict_defaults(
                current if isinstance(current, dict) else {},
                default_value,
            )
        elif key not in merged:
            merged[key] = default_value
    return merged


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _unique_strings(values: object) -> list[str]:
    if not isinstance(values, list | tuple | set):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _pooled_resource_slots(resource_key: str) -> tuple[str, ...]:
    parts = resource_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "pool":
        return ()
    limit = _optional_int(parts[1]) or 1
    limit = min(max(limit, 1), 20)
    base_key = parts[2].strip()
    if not base_key:
        return ()
    return tuple(f"{base_key}:slot:{index}" for index in range(limit))


def _playlist_tracks_with_source_keys(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counters: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    for item in tracks:
        original_title = str(item.get("original_title") or item.get("title") or "").strip()
        normalized = _normalize_playlist_source_title(original_title)
        occurrence_index = counters.get(normalized, 0) + 1
        counters[normalized] = occurrence_index
        result.append(
            {
                **item,
                "original_title": original_title,
                "source_key": _playlist_track_source_key(original_title, occurrence_index),
            }
        )
    return result


def _playlist_track_source_key(original_title: str, occurrence_index: int) -> str:
    normalized = _normalize_playlist_source_title(original_title)
    return f"title:{normalized}:{occurrence_index}"


def _normalize_playlist_source_title(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"\s+", " ", text).strip()
    return text or "untitled"


async def _get_active_resource_lease(
    session: object,
    resource_key: str,
    now: datetime,
) -> SystemTaskResourceLease | None:
    lease = await session.get(SystemTaskResourceLease, resource_key)
    if lease is not None and _as_utc(lease.lease_until) <= now:
        await session.delete(lease)
        await session.flush()
        return None
    return lease


async def _claim_task_resource_lease(
    session: object,
    *,
    resource_key: str,
    task_id: int,
    holder_id: str,
    chain_id: str,
    lease_until: datetime,
    now: datetime,
) -> str | None:
    candidate_keys = _pooled_resource_slots(resource_key) or (resource_key,)
    for candidate_key in candidate_keys:
        lease = await _get_active_resource_lease(session, candidate_key, now)
        if lease is not None:
            continue
        try:
            async with session.begin_nested():
                session.add(
                    SystemTaskResourceLease(
                        resource_key=candidate_key,
                        holder_kind="task",
                        holder_id=holder_id,
                        task_id=task_id,
                        chain_id=chain_id,
                        lease_until=lease_until,
                    )
                )
                await session.flush()
        except IntegrityError:
            continue
        return candidate_key
    return None


def _task_lease_holder_id(task_id: int, attempt: int) -> str:
    return f"task:{task_id}:attempt:{attempt}"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


async def _system_task_chain_has_active_tasks(
    session: object,
    chain_id: str,
    excluding_task_id: int,
) -> bool:
    result = await session.execute(
        select(func.count())
        .select_from(SystemTask)
        .where(
            SystemTask.chain_id == chain_id,
            SystemTask.id != excluding_task_id,
            SystemTask.status.in_(("WAIT", "RUNNING")),
        )
    )
    return int(result.scalar_one()) > 0


async def _clear_other_defaults(session: object, model: type[object], active_id: str) -> None:
    result = await session.execute(select(model).where(model.id != active_id))
    for row in result.scalars().all():
        row.is_default = False
