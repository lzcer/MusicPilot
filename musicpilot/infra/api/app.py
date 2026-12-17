from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import dataclasses
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time
import tomllib
import unicodedata
from collections import Counter, OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import lru_cache, partial
from html import escape
from pathlib import Path, PureWindowsPath
from secrets import compare_digest, token_urlsafe
from typing import Any, Literal
from urllib.parse import quote, unquote, urlparse
from weakref import WeakValueDictionary

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from opencc import OpenCC
from pydantic import TypeAdapter
from sqlalchemy.exc import IntegrityError
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Route

from musicpilot.adapters.ai_model import AiRequestQueue, check_ai_connection, validate_ai_proxy
from musicpilot.adapters.bots import (
    TelegramBotAdapter,
    TelegramDashboard,
    TelegramDownloadTask,
    TelegramHttpNotifier,
    TelegramLibraryStatistics,
    TelegramMusicServiceUser,
    TelegramPlayFrequencyArtist,
    TelegramPlayFrequencySong,
    TelegramPlaylist,
    TelegramPlaylistSyncSummary,
)
from musicpilot.adapters.downloaders import QBittorrentClient, TransmissionClient
from musicpilot.adapters.indexers import (
    ParserCatalogEntry,
    build_indexers,
    load_merged_parser_catalog,
    normalize_site_base_url,
)
from musicpilot.adapters.indexers.mteam import MTeamCrawler
from musicpilot.adapters.indexers.nexusphp import NexusPHPParserConfig
from musicpilot.adapters.media_servers import build_media_server_client
from musicpilot.adapters.metadata import (
    MultiSourceMusicProvider,
    MusicBrainzProvider,
    MutagenTagWriter,
    NetEaseMusicProvider,
)
from musicpilot.adapters.music_platforms.apple_music import (
    AppleMusicDiscoveryAdapter,
    AppleMusicDiscoveryError,
    AppleMusicResourceNotFound,
    AppleMusicWebTokenProvider,
)
from musicpilot.adapters.music_platforms.lastfm import (
    LastFmDiscoveryAdapter,
    LastFmDiscoveryError,
    LastFmNotConfigured,
    LastFmResourceNotFound,
)
from musicpilot.adapters.music_platforms.netease_music import (
    NeteaseMusicDiscoveryAdapter,
    NeteaseMusicDiscoveryError,
    NeteaseMusicResourceNotFound,
)
from musicpilot.adapters.music_platforms.public_playlist import (
    PublicPlaylist,
    PublicPlaylistImporter,
    PublicPlaylistParseError,
    UnsupportedPublicPlaylistURL,
)
from musicpilot.adapters.music_platforms.qq_music import (
    QQMusicDiscoveryAdapter,
    QQMusicDiscoveryError,
    QQMusicResourceNotFound,
)
from musicpilot.adapters.music_platforms.spotify import (
    SPOTIFY_PLAYLIST_SCOPES,
    SpotifyAPIError,
    SpotifyClient,
    refresh_token_expiry,
    token_expiry,
)
from musicpilot.adapters.scrape_agent import ScrapeAgent
from musicpilot.adapters.search_agent import SearchAgent
from musicpilot.core.artist import (
    ArtistService,
    artist_identity_candidates,
    normalize_artist_name,
    split_artist_credit,
)
from musicpilot.core.artist_directory import (
    ArtistDirectoryMove,
    move_artist_directory,
    plan_artist_directory_moves,
    remap_library_path,
)
from musicpilot.core.directory_monitor import (
    DirectoryMonitorProbeError,
    DirectoryMonitorService,
    probe_native_directory,
)
from musicpilot.core.discovery import DiscoveryService
from musicpilot.core.event_bus import EventBus
from musicpilot.core.events import NotifyEvent, SearchEvent, SearchResult
from musicpilot.core.metadata import MetadataCascade
from musicpilot.core.network import proxy_url as _proxy_url
from musicpilot.core.pipeline import MusicPipeline
from musicpilot.core.processor import MediaProcessor
from musicpilot.core.scrape_progress import ScrapeProgress, report_scrape_stage, track_manual_scrape
from musicpilot.core.scrape_review import (
    AiRuntimeSettings,
    AiSettings,
    ScrapeReview,
    TorrentAiReviewError,
)
from musicpilot.core.scraping import (
    AUDIO_EXTENSIONS,
    AlbumIdentityLease,
    ArtistDirectoryResolutionError,
    ContextualMetadata,
    LibraryTrackSnapshot,
    LocalMusicScraper,
    ScrapingConfig,
    ScrapingFileOutcome,
    ScrapingFileResult,
    ScrapingSummary,
    infer_album_context_metadata,
    infer_metadata_from_paths,
    normalize_metadata_match_text,
    read_track_metadata,
    scraping_config_from_payload,
)
from musicpilot.core.storage import calculate_library_storage_usage, normalize_storage_path
from musicpilot.core.task_queue import (
    TaskCreate,
    TaskExecutionResult,
    TaskExecutorRegistry,
    TaskManager,
    current_task_execution_context,
)
from musicpilot.core.track_variants import (
    TrackVariantSignature,
    build_track_variant_signature,
    strong_variants_match,
)
from musicpilot.infra.api.schemas import (
    AboutResponse,
    AddArtistAliasRequest,
    AiFeatureSettings,
    ArtistAliasResponse,
    ArtistBuildStatusResponse,
    ArtistListItemResponse,
    ArtistOptionResponse,
    ArtistPageResponse,
    ArtistResponse,
    BuildArtistLibraryResponse,
    ClearArtistLibraryResponse,
    DashboardDownloadItemResponse,
    DashboardDownloadSummaryResponse,
    DashboardLibrarySummaryResponse,
    DashboardMediaItemResponse,
    DashboardMediaSummaryResponse,
    DashboardPlaylistSummaryResponse,
    DashboardResponse,
    DashboardStorageSummaryResponse,
    DashboardTaskSummaryResponse,
    DebugLoggingStateResponse,
    DebugLoggingUpdateRequest,
    DirectoryBreadcrumbResponse,
    DirectoryEntryResponse,
    DirectoryListResponse,
    DirectoryMonitorStatusResponse,
    DiscoveryChartItemResponse,
    DiscoveryChartResponse,
    DiscoveryItemDetailResponse,
    DiscoveryProviderStatusResponse,
    DiscoveryTrackResponse,
    DownloadDeleteMode,
    DownloaderCreateRequest,
    DownloaderResponse,
    DownloadRequest,
    DownloadResponse,
    DownloadTaskItemResponse,
    DownloadTaskResponse,
    FileAudioCoverResponse,
    FileAudioDetailResponse,
    FileBulkDeleteFailure,
    FileBulkDeleteRequest,
    FileBulkDeleteResponse,
    FileDirectoryManualOrganizeRequest,
    FileEntryResponse,
    FileListResponse,
    FileManualOrganizeRequest,
    FileOrganizeEnqueueResponse,
    FileOrganizeRequest,
    FileOrganizeResponse,
    HealthResponse,
    IndexerResponse,
    LogEntryResponse,
    LoginRequest,
    LoginResponse,
    ManualOrganizeAccepted,
    MediaBulkDeleteFailure,
    MediaBulkDeleteRequest,
    MediaBulkDeleteResponse,
    MediaCandidateResponse,
    MediaClearMode,
    MediaDeleteMode,
    MediaFilePageResponse,
    MediaFileResponse,
    MediaManualOrganizeRequest,
    MediaMetadataSearchResponse,
    MediaRetryRequest,
    MediaRetryResponse,
    MediaServerCreateRequest,
    MediaServerResponse,
    MergeArtistsRequest,
    MetadataSearchResponse,
    MetadataSiteSearchRequest,
    MetadataSiteSearchResponse,
    MusicLibraryPlayFrequencyArtistPageResponse,
    MusicLibraryPlayFrequencySongPageResponse,
    MusicLibraryStatisticsResponse,
    MusicLibraryStatsResponse,
    MusicLibraryTrackPageResponse,
    MusicLibraryTrackResponse,
    MusicPlatformConnectRequest,
    MusicPlatformConnectResponse,
    MusicPlatformResponse,
    NexusPHPParserRequest,
    NotifierCreateRequest,
    NotifierResponse,
    ParserFieldRequest,
    PlaylistAvailableResponse,
    PlaylistDownloadResponse,
    PlaylistImportRequest,
    PlaylistImportResponse,
    PlaylistImportUrlPreviewRequest,
    PlaylistImportUrlPreviewResponse,
    PlaylistImportUrlRequest,
    PlaylistLibrarySyncBindingResponse,
    PlaylistLibrarySyncRequest,
    PlaylistLibrarySyncResponse,
    PlaylistLibraryTrackAddRequest,
    PlaylistNetworkTrackAddRequest,
    PlaylistPageDownloadRequest,
    PlaylistResponse,
    PlaylistTrackAddResponse,
    PlaylistTrackDownloadResponse,
    PlaylistTrackPageResponse,
    PlaylistTrackResponse,
    PlaylistTrackUpdateRequest,
    QBittorrentWebhookRequest,
    SearchRequest,
    SearchResponse,
    SearchResultResponse,
    SiteCreateRequest,
    SitePriorityUpdateRequest,
    SiteResponse,
    SubscriptionCreateRequest,
    SubscriptionResponse,
    SystemSettingsRequest,
    SystemSettingsResponse,
    SystemTaskClearFailedResponse,
    SystemTaskInterruptRequest,
    SystemTaskInterruptResponse,
    SystemTaskResponse,
    TestResponse,
    TorrentFileListRequest,
    TorrentFileResponse,
    TrackMetadataResponse,
    UpdateArtistRequest,
)
from musicpilot.infra.api.static import FrontendFiles
from musicpilot.infra.auth import issue_session, require_session
from musicpilot.infra.config import Settings
from musicpilot.infra.db import Database, SqlAlchemyMediaRepository
from musicpilot.infra.db.migration import DatabaseMigrationError, DatabaseMigrationService
from musicpilot.infra.db.models import (
    AlbumIdentityAnchor,
    DownloaderConfig,
    IndexerSite,
    MediaFile,
    MediaServerConfig,
    MusicLibraryTrack,
    MusicPlatformConnection,
    NotifierChannel,
    Playlist,
    PlaylistTrack,
    SystemTask,
    TorrentRecord,
    TorrentRecordItem,
)
from musicpilot.infra.db.repositories import (
    PLAYLIST_TRACK_ACTIVE_STATUSES,
    PLAYLIST_TRACK_RETRYABLE_STATUSES,
)
from musicpilot.infra.metadata_mcp import MetadataMcp
from musicpilot.infra.scheduler import SubscriptionScheduler
from musicpilot.ports.discovery import (
    DiscoveryChartPage,
    DiscoveryItemDetail,
    DiscoveryResourceType,
)
from musicpilot.ports.downloader import Downloader, DownloadState, DownloadStatus, TorrentFile
from musicpilot.ports.media_server import (
    MEDIA_SERVER_TRACK_PAGE_SIZE,
    MediaServerClient,
    MediaServerTrack,
)
from musicpilot.ports.metadata import AlbumIdentity, MediaCandidate, TrackMetadata

_OPENCC_T2S = OpenCC("t2s")
_AUDIO_DETAIL_MAX_COVER_BYTES = 10 * 1024 * 1024
_AUDIO_DETAIL_CACHE_MAX_ENTRIES = 64
_AUDIO_DETAIL_CACHE_MAX_BYTES = 64 * 1024 * 1024
DOWNLOAD_POLL_INTERVAL_SECONDS = 5
TAGGED_DOWNLOAD_MONITOR_INTERVAL_SECONDS = 30
MUSIC_LIBRARY_SYNC_INTERVAL_SECONDS = 3600
LIBRARY_STORAGE_REFRESH_INTERVAL_SECONDS = 30 * 60
MUSIC_LIBRARY_SYNC_AFTER_REFRESH_DELAY_SECONDS = 5
MUSIC_LIBRARY_SYNC_MAX_PAGES = 10_000
DIRECTORY_LIBRARY_NOTIFICATION_MAX_CHARS = 3500
DOWNLOAD_LIBRARY_NOTIFICATION_TRACK_LIMIT = 10
SLOW_API_OPERATION_SECONDS = float(os.getenv("MP_SLOW_API_OPERATION_SECONDS", "0.5"))
SYSTEM_SECRET_MASK = "••••••••"
DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES = {"pending", "metadata_searching"}
DOWNLOAD_ITEM_SCRAPE_DONE_STATUSES = {"metadata_found", "metadata_not_found", "failed"}
DOWNLOAD_ITEM_ORGANIZE_ACTIVE_STATUSES = {"organizing"}
DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES = {
    "organized",
    "organize_failed",
    "organize_skipped",
    "ai_review_failed",
}
TORRENT_SCRAPE = "DOWNLOAD_TORRENT_SCRAPE"
TORRENT_ORGANIZE = "DOWNLOAD_TORRENT_ORGANIZE"
_STORED_SCRAPE_REVIEW = TypeAdapter(ScrapeReview)
DOWNLOAD_ITEM_TASK_PRIORITY = 50
DIRECTORY_CAPTURE_TASK_PRIORITY = 50
DOWNLOAD_REFRESH_TASK_PRIORITY = 40
PLAYLIST_CANDIDATE_CLEANUP_INTERVAL_SECONDS = 300
PLAYLIST_CANDIDATE_STALE_SECONDS = 1800
PLAYLIST_CANDIDATE_CLEANUP_RETRY_DELAYS = (0.0, 0.25, 1.0)
logger = logging.getLogger(__name__)


AudioDetailCacheKey = tuple[str, str, int, int]


class AudioDetailCache:
    def __init__(self, *, max_entries: int, max_bytes: int) -> None:
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._entries: OrderedDict[
            AudioDetailCacheKey,
            tuple[FileAudioDetailResponse, int],
        ] = OrderedDict()
        self._size_bytes = 0

    def get(self, key: AudioDetailCacheKey) -> FileAudioDetailResponse | None:
        cached = self._entries.get(key)
        if cached is None:
            return None
        self._entries.move_to_end(key)
        return cached[0]

    def put(self, key: AudioDetailCacheKey, detail: FileAudioDetailResponse) -> None:
        weight = _audio_detail_cache_weight(detail)
        if weight > self.max_bytes:
            return
        path_key = key[:2]
        stale_keys = [item for item in self._entries if item[:2] == path_key]
        for stale_key in stale_keys:
            _, stale_weight = self._entries.pop(stale_key)
            self._size_bytes -= stale_weight
        self._entries[key] = (detail, weight)
        self._size_bytes += weight
        while len(self._entries) > self.max_entries or self._size_bytes > self.max_bytes:
            _, (_, removed_weight) = self._entries.popitem(last=False)
            self._size_bytes -= removed_weight


def _audio_detail_cache_weight(detail: FileAudioDetailResponse) -> int:
    cover_size = len(detail.cover.data) if detail.cover is not None else 0
    lyrics_size = len(detail.lyrics.encode("utf-8")) if detail.lyrics else 0
    return 2048 + cover_size + lyrics_size


def _elapsed_ms(started_at: float) -> float:
    return (time.perf_counter() - started_at) * 1000


@dataclasses.dataclass(frozen=True)
class SubmittedTorrent:
    torrent_hash: str
    torrent_data: bytes | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class DirectoryLibraryNotificationItem:
    key: str
    title: str
    artist: str
    album: str
    refreshed_at: datetime


@dataclasses.dataclass(frozen=True, slots=True)
class DownloadLibraryNotificationSummary:
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    tracks: tuple[tuple[str, str | None, str | None], ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class PlaylistDownloadNotificationSummary:
    torrent_count: int = 0
    size_bytes: int | None = None
    song_count: int = 0
    playlist_added_count: int = 0


@dataclasses.dataclass(frozen=True, slots=True)
class PlaylistLibraryReconcileResult:
    playlist_id: str | None
    song_ids: tuple[str, ...]
    mode: str
    added_to_musicpilot: int = 0
    removed_from_musicpilot: int = 0


class DirectoryLibraryNotificationAggregator:
    def __init__(
        self,
        *,
        send: Callable[
            [tuple[DirectoryLibraryNotificationItem, ...]],
            Awaitable[None],
        ],
        delay_seconds: int = 10,
    ) -> None:
        self._send = send
        self._delay_seconds = max(1, int(delay_seconds))
        self._items: OrderedDict[str, DirectoryLibraryNotificationItem] = OrderedDict()
        self._lock = asyncio.Lock()
        self._event = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._last_added_at: float | None = None
        self._deadline: float | None = None
        self._stopping = False

    async def add(self, item: DirectoryLibraryNotificationItem) -> None:
        async with self._lock:
            if self._stopping:
                return
            self._items[item.key] = item
            self._items.move_to_end(item.key)
            now = asyncio.get_running_loop().time()
            self._last_added_at = now
            self._deadline = now + self._delay_seconds
            if self._worker is None or self._worker.done():
                self._worker = asyncio.create_task(
                    self._run(),
                    name="musicpilot-directory-library-notification",
                )
            self._event.set()

    async def set_delay(self, delay_seconds: int) -> None:
        async with self._lock:
            self._delay_seconds = max(1, int(delay_seconds))
            if self._items and self._last_added_at is not None:
                self._deadline = self._last_added_at + self._delay_seconds
                self._event.set()

    async def flush_and_stop(self) -> None:
        async with self._lock:
            self._stopping = True
            worker = self._worker
            if worker is None and self._items:
                worker = asyncio.create_task(
                    self._run(),
                    name="musicpilot-directory-library-notification",
                )
                self._worker = worker
            self._event.set()
        if worker is not None:
            await worker

    async def _run(self) -> None:
        while True:
            batch: tuple[DirectoryLibraryNotificationItem, ...] | None = None
            async with self._lock:
                if not self._items:
                    self._worker = None
                    return
                if self._stopping:
                    batch = self._take_items_locked()
                else:
                    deadline = self._deadline or asyncio.get_running_loop().time()
                    self._event.clear()
            if batch is not None:
                await self._deliver(batch)
                continue
            timeout = max(0.0, deadline - asyncio.get_running_loop().time())
            try:
                await asyncio.wait_for(self._event.wait(), timeout=timeout)
                continue
            except TimeoutError:
                pass
            async with self._lock:
                if not self._items:
                    continue
                current_deadline = self._deadline
                if (
                    current_deadline is not None
                    and asyncio.get_running_loop().time() < current_deadline
                ):
                    continue
                batch = self._take_items_locked()
            await self._deliver(batch)

    def _take_items_locked(self) -> tuple[DirectoryLibraryNotificationItem, ...]:
        batch = tuple(self._items.values())
        self._items.clear()
        self._last_added_at = None
        self._deadline = None
        return batch

    async def _deliver(
        self,
        batch: tuple[DirectoryLibraryNotificationItem, ...],
    ) -> None:
        try:
            await self._send(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("Directory library notification batch failed: %s", exc)


class ScrapingSourceDirectoryNotFound(RuntimeError):
    pass


class DownloadLibraryRefreshError(RuntimeError):
    pass


class MetadataSiteSearchTask:
    def __init__(
        self,
        *,
        media: MediaCandidateResponse,
        keywords: list[str],
        total_sites: int,
    ) -> None:
        self.media = media
        self.keywords = keywords
        self.total_sites = total_sites
        self.stage = ""
        self.fallback_notice = ""
        self.on_stage: Callable[[str], Awaitable[None]] | None = None
        self.completed_sites = 0
        self.raw_count = 0
        self.filtered_count = 0
        self.done = False
        self.errors: list[dict[str, str]] = []
        self.raw_results: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self._site_states: dict[str, dict[str, Any]] = {}
        self._active_keywords: dict[str, int] = {}
        self._subscribers: set[asyncio.Queue[tuple[str, dict[str, Any]]]] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        async with self._lock:
            self._subscribers.discard(queue)

    def snapshot(self) -> dict[str, Any]:
        return {
            "media": self.media.model_dump(),
            "keywords": self.keywords,
            "total_sites": self.total_sites,
            "completed_sites": self.completed_sites,
            "stage": self.stage,
            "fallback_notice": self.fallback_notice,
            "active_keywords": sorted(self._active_keywords),
            "raw_count": self.raw_count,
            "filtered_count": self.filtered_count,
            "done": self.done,
            "errors": self.errors,
            "raw_results": self.raw_results,
            "results": self.results,
        }

    async def events(self) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        queue = await self.subscribe()
        try:
            snapshot = self.snapshot()
            yield "snapshot", snapshot
            if snapshot["done"]:
                yield "done", snapshot
                return
            while True:
                event, payload = await queue.get()
                yield event, payload
                if event == "done":
                    return
        finally:
            await self.unsubscribe(queue)

    async def set_stage(self, stage: str) -> None:
        self.stage = stage
        await self.publish("progress", self.snapshot())
        if self.on_stage:
            summary = f"{stage}（已找到 {self.raw_count} 个）" if self.raw_count else stage
            await self.on_stage(summary)

    async def keyword_started(self, keyword: str) -> None:
        async with self._lock:
            self._active_keywords[keyword] = self._active_keywords.get(keyword, 0) + 1
        await self.publish("progress", self.snapshot())

    async def keyword_finished(self, keyword: str) -> None:
        async with self._lock:
            count = self._active_keywords.get(keyword, 0)
            if count <= 1:
                self._active_keywords.pop(keyword, None)
            else:
                self._active_keywords[keyword] = count - 1
        await self.publish("progress", self.snapshot())

    async def site_progress(
        self,
        *,
        site: str,
        raw_count: int,
        filtered_count: int,
        results: list[SearchResultResponse],
        errors: list[str],
    ) -> None:
        async with self._lock:
            self._site_states[site] = {
                "site": site,
                "raw_count": raw_count,
                "filtered_count": filtered_count,
                "results": [item.model_dump() for item in results],
                "errors": errors,
            }
            self._rebuild_search_totals()
        await self.publish("progress", self.snapshot())

    async def site_done(
        self,
        *,
        site: str,
        raw_count: int,
        filtered_count: int,
        raw_results: list[SearchResultResponse],
        results: list[SearchResultResponse],
        errors: list[str],
    ) -> None:
        async with self._lock:
            self.completed_sites += 1
            site_payload = self._site_states.get(site) or {
                "site": site,
                "raw_count": raw_count,
                "filtered_count": filtered_count,
                "raw_results": [item.model_dump() for item in raw_results],
                "results": [item.model_dump() for item in results],
                "errors": errors,
            }
            site_payload.update(
                {
                    "raw_count": raw_count,
                    "filtered_count": filtered_count,
                    "raw_results": [item.model_dump() for item in raw_results],
                    "results": [item.model_dump() for item in results],
                    "errors": errors,
                }
            )
            self._site_states[site] = site_payload
            self._rebuild_search_totals()
        await self.publish("site_done", site_payload)
        await self.publish("progress", self.snapshot())

    async def site_error(self, *, site: str, message: str) -> None:
        async with self._lock:
            self.completed_sites += 1
            self.errors.append({"site": site, "message": message})
        await self.publish("site_error", {"site": site, "message": message})
        await self.publish("progress", self.snapshot())

    async def finish(self) -> None:
        async with self._lock:
            self.raw_count = len(self.raw_results)
            self.done = True
        await self.publish("done", self.snapshot())

    async def publish(self, event: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            subscribers = tuple(self._subscribers)
        for queue in subscribers:
            queue.put_nowait((event, payload))

    def _rebuild_search_totals(self) -> None:
        self.filtered_count = sum(
            int(state["filtered_count"]) for state in self._site_states.values()
        )
        raw_results = [
            _search_result_from_payload(result)
            for state in self._site_states.values()
            for result in state.get("raw_results", [])
            if isinstance(result, dict)
        ]
        deduped_raw_results = _dedupe_results(raw_results)
        self.raw_results = [
            _search_result_response(item).model_dump()
            for item in sorted(
                deduped_raw_results,
                key=lambda item: item.seeders,
                reverse=True,
            )
        ]
        self.raw_count = sum(
            int(state["raw_count"])
            for state in self._site_states.values()
            if "raw_results" not in state
        ) + len(self.raw_results)
        results = [
            result
            for state in self._site_states.values()
            for result in state["results"]
            if isinstance(result, dict)
        ]
        self.results = sorted(
            results,
            key=lambda item: int(item.get("seeders") or 0),
            reverse=True,
        )


class PlaylistTrackDownloadExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        playlist_id = _optional_int(payload.get("playlist_id"))
        track_id = _optional_int(payload.get("track_id"))
        if playlist_id is None or track_id is None:
            raise ValueError("Playlist track download task payload is incomplete.")
        try:
            status = await _check_and_download_playlist_track(self.state, track_id)
        except Exception as exc:
            await self.state.repository.update_playlist_track(
                track_id,
                download_status="failed",
                last_checked_at=datetime.now(UTC),
                last_error=str(exc),
            )
            await _update_playlist_download_completion(self.state, playlist_id)
            raise
        await _update_playlist_download_completion(self.state, playlist_id)
        return TaskExecutionResult(
            result={
                "playlist_id": playlist_id,
                "track_id": track_id,
                "status": status,
            }
        )


class SearchSiteExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        site_id = str(payload.get("site_id") or "")
        query = str(payload.get("query") or "")
        limit = _optional_int(payload.get("limit")) or 20
        indexer = _find_indexer(self.state, site_id)
        if indexer is None:
            raise RuntimeError(f"Indexer is unavailable: {site_id}")
        site_name = str(getattr(indexer, "name", site_id))
        results = await indexer.search(query, limit=limit)
        return TaskExecutionResult(
            result={
                "source": site_name,
                "results": [_search_result_payload(item) for item in results],
            }
        )


class SearchMediaExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        query = str(payload.get("query") or "")
        artist = _optional_string(payload.get("artist"))
        track_version_control = (
            bool(payload.get("track_version_control"))
            if "track_version_control" in payload
            else await _track_version_control_enabled(self.state)
        )
        limit = _optional_int(payload.get("limit")) or 10
        page_size = _optional_int(payload.get("page_size"))
        if page_size is not None:
            offset = max(_optional_int(payload.get("offset")) or 0, 0)
            candidates, next_offset, has_more = await _search_media_candidate_page_direct(
                self.state,
                query,
                artist=artist,
                page_size=page_size,
                offset=offset,
                track_version_control=track_version_control,
            )
            return TaskExecutionResult(
                result={
                    "candidates": [item.model_dump() for item in candidates],
                    "next_offset": next_offset,
                    "has_more": has_more,
                }
            )
        aggregated = await _search_media_candidates_direct(
            self.state,
            query,
            limit,
            artist=artist,
            track_version_control=track_version_control,
        )
        return TaskExecutionResult(
            result={"candidates": [item.model_dump() for item in aggregated]}
        )


class SearchSiteCandidatesExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        site_id = str(payload.get("site_id") or "")
        keywords = [
            str(item)
            for item in payload.get("keywords", [])
            if isinstance(item, str) and item.strip()
        ]
        limit = _optional_int(payload.get("limit")) or 50
        indexer = _find_indexer(self.state, site_id)
        if indexer is None:
            raise RuntimeError(f"Indexer is unavailable: {site_id}")
        site_name, results, errors = await _search_site_candidates_direct(
            indexer,
            keywords,
            limit,
        )
        return TaskExecutionResult(
            result={
                "source": site_name,
                "results": [_search_result_payload(item) for item in results],
                "errors": errors,
            }
        )


class DownloadItemScrapeExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        item_id = _optional_int(payload.get("item_id"))
        if item_id is None:
            raise ValueError("Download item scrape task payload is incomplete.")
        source_file = (
            _optional_string(payload.get("source_file")) if payload.get("organize_after_scrape")
            else None
        )
        record_id = _optional_int(payload.get("torrent_record_id"))
        record = await self.state.repository.get_download_task(record_id) if record_id else None
        if record and await _uses_torrent_ai(self.state, record):
            return TaskExecutionResult(result={"item_id": item_id, "status": "torrent_processing"})
        item = await _scrape_download_task_item(self.state, item_id)
        next_tasks: list[TaskCreate] = []
        if item is not None and source_file:
            record = await self.state.repository.get_download_task(item.torrent_record_id)
            if record is not None:
                organize_task = await _download_item_organize_task_if_needed(
                    self.state, record, item, Path(source_file),
                )
                if organize_task is not None:
                    next_tasks.append(organize_task)
        return TaskExecutionResult(
            result={
                "item_id": item_id,
                "status": item.status if item is not None else "missing",
            },
            next_tasks=next_tasks,
        )


class DirectoryCaptureExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        source_path = _optional_string(payload.get("source_file"))
        if source_path is None:
            raise ValueError("Directory capture task payload is incomplete.")
        source_file = await asyncio.to_thread(_directory_capture_source_file, source_path)
        file_generation = _optional_string(payload.get("file_generation"))
        if file_generation is None:
            file_generation = await asyncio.to_thread(
                _manual_file_generation_digest,
                source_file,
            )
        event_id = _optional_string(payload.get("event_id")) or file_generation
        next_task, result = await _directory_capture_next_task(
            self.state,
            source_file,
            file_generation=file_generation,
            event_id=event_id,
        )
        return TaskExecutionResult(
            result=result,
            next_tasks=[next_task] if next_task is not None else [],
        )


class ManualFileScrapeExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        source_path = _optional_string(payload.get("source_file"))
        if source_path is None:
            raise ValueError("Manual file scrape task payload is incomplete.")
        settings_payload = await self.state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise RuntimeError("Scraping is disabled.")
        source_file = await asyncio.to_thread(
            _manual_source_file_for_task,
            config,
            source_path,
        )
        inferred_metadata = _track_metadata_from_payload(payload.get("inferred_metadata"))
        candidates = await self.state.scraper.preload_selected_metadata_for_file(
            source_file,
            config,
            inferred_metadata=inferred_metadata,
        )
        task_name = str(payload.get("task_name") or source_file.name)
        batch_id = _optional_string(payload.get("batch_id"))
        trigger_source = _optional_string(payload.get("trigger_source"))
        candidate_payloads = [_track_metadata_payload(item) for item in candidates]
        self.state.add_log(
            "metadata",
            "Manual file metadata scraping completed: "
            f"file={source_file}, candidates={len(candidates)}, batch={batch_id or '-'}",
        )
        return TaskExecutionResult(
            result={
                "source_file": str(source_file),
                "candidate_count": len(candidates),
                "batch_id": batch_id,
                "trigger_source": trigger_source,
            },
            next_tasks=[
                TaskCreate(
                    task_type="FILE_ORGANIZE",
                    payload={
                        "mode": "manual_file",
                        "source_file": str(source_file),
                        "task_name": task_name,
                        "batch_id": batch_id,
                        "trigger_source": trigger_source,
                        "metadata_candidates": candidate_payloads,
                        "metadata_lookup_completed": True,
                        "inferred_metadata": (
                            _track_metadata_payload(inferred_metadata)
                            if inferred_metadata is not None
                            else None
                        ),
                    },
                    resource_keys=[_scraping_file_resource_key(source_file)],
                    max_attempts=3,
                    idempotency_key=_optional_string(payload.get("organize_idempotency_key")),
                )
            ],
        )


class FileOrganizeExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        source_file = _optional_string(payload.get("source_file"))
        if payload.get("mode") == "manual_file":
            if source_file is None or payload.get("metadata_lookup_completed") is not True:
                raise ValueError("Manual file organize task payload is incomplete.")
            self.state.file_organize_inflight += 1
            try:
                summary = await _organize_manual_source_file(
                    self.state,
                    Path(source_file),
                    str(payload.get("task_name") or Path(source_file).name),
                    _metadata_candidates_from_payload(payload.get("metadata_candidates")),
                    inferred_metadata=_track_metadata_from_payload(
                        payload.get("inferred_metadata")
                    ),
                    trigger_source=_optional_string(payload.get("trigger_source")),
                )
                _raise_artist_directory_resolution_failure(summary)
                _suppress_directory_monitor_results(self.state, summary)
                return TaskExecutionResult(result=_scraping_summary_result(summary))
            finally:
                self.state.file_organize_inflight = max(
                    0,
                    self.state.file_organize_inflight - 1,
                )
        task_id = _optional_int(payload.get("torrent_record_id"))
        item_id = _optional_int(payload.get("item_id"))
        task_name = str(payload.get("task_name") or "download")
        if task_id is None or item_id is None or not source_file:
            raise ValueError("File organize task payload is incomplete.")
        record = await self.state.repository.get_download_task(task_id)
        if payload.get("mode") == "reviewed_download":
            if record is None or _download_task_generation(record) != payload.get(
                "torrent_record_generation"
            ):
                return TaskExecutionResult(result={"item_id": item_id, "status": "stale"})
            item = await self.state.repository.get_download_task_item(item_id)
            if item is None or item.torrent_record_id != record.id:
                return TaskExecutionResult(result={"item_id": item_id, "status": "missing"})
            item = await _organize_reviewed_download_item(
                self.state, record, item, Path(source_file),
            )
            await _finalize_download_refresh_if_ready(self.state, task_id)
            if item is not None and item.status == "organize_failed":
                raise RuntimeError(item.last_error or "文件整理失败")
        elif record and await _uses_torrent_ai(self.state, record):
            return TaskExecutionResult(result={"item_id": item_id, "status": "torrent_processing"})
        else:
            item = await _organize_download_task_item(
                self.state, task_id, item_id, Path(source_file), task_name,
            )
            await _finalize_download_refresh_if_ready(self.state, task_id)
        return TaskExecutionResult(
            result={
                "torrent_record_id": task_id,
                "item_id": item_id,
                "status": item.status if item is not None else "missing",
            }
        )


def _torrent_processing_task(record: TorrentRecord, task_type: str) -> TaskCreate:
    generation = _download_task_generation(record)
    files = record.payload["ai_torrent_files"]
    resources = [f"download-item:{item_id}" for item_id in files]
    resources.extend(_scraping_file_resource_key(Path(path)) for path in files.values())
    return TaskCreate(
        task_type=task_type,
        payload={"torrent_record_id": record.id, "torrent_record_generation": generation},
        resource_keys=sorted(set(resources)),
        priority=DOWNLOAD_ITEM_TASK_PRIORITY,
        max_attempts=3,
        idempotency_key=f"{task_type}:{record.id}:{generation}",
    )


def _reviewed_file_organize_task(
    record: TorrentRecord, item_id: int, path: Path,
) -> TaskCreate:
    generation = _download_task_generation(record)
    return TaskCreate(
        task_type="FILE_ORGANIZE",
        payload={
            "mode": "reviewed_download", "torrent_record_id": record.id,
            "torrent_record_generation": generation, "task_name": record.name,
            "item_id": item_id, "source_file": str(path),
        },
        resource_keys=[f"download-item:{item_id}", _scraping_file_resource_key(path)],
        priority=DOWNLOAD_ITEM_TASK_PRIORITY, max_attempts=1,
        idempotency_key=f"reviewed-file-organize:{record.id}:{generation}:{item_id}",
    )


async def _schedule_ai_torrent(state: AppState, record: TorrentRecord) -> None:
    generation = _download_task_generation(record)
    stages = ("scrape", "organize", "finalize")
    first = record.payload.get("ai_torrent_retry_stage", "scrape")
    task_types = {"scrape": TORRENT_SCRAPE, "organize": TORRENT_ORGANIZE,
                  "finalize": "download-finalize-library"}
    for stage in stages[stages.index(first):]:
        task_type = task_types[stage]
        key = f"{task_type}:{record.id}:{generation}"
        existing = await state.repository.get_system_task_by_idempotency_key(key)
        if existing is None:
            if stage == "finalize":
                await state.repository.settle_failed_file_tasks(record, generation)
                await _finalize_download_refresh_if_ready(state, record.id)
                return
            if stage == first:
                await state.task_manager.enqueue(_torrent_processing_task(record, task_type))
                return
            continue
        if existing.status in {"FAILED", "INTERRUPTED"}:
            updated = await state.repository.fail_torrent_processing(
                record.id, record.created_at, int(record.payload.get("ai_torrent_retry", 0)),
                "interrupted" if existing.status == "INTERRUPTED" else "failed",
                existing.error_message,
            )
            if updated is not None:
                await _sync_playlist_tracks_for_download_task(state, updated)
            return
        if existing.status != "SUCCEEDED":
            return


class TorrentProcessingExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: SystemTask) -> TaskExecutionResult:
        task_id = int(task.payload["torrent_record_id"])
        record = await self.state.repository.get_download_task(task_id)
        if record is None or _download_task_generation(record) != task.payload.get(
            "torrent_record_generation"
        ):
            return TaskExecutionResult(result={"status": "stale"})
        paths = {int(key): Path(path) for key, path in record.payload["ai_torrent_files"].items()}
        items = [
            item for item in await self.state.repository.list_download_task_items(record.id)
            if item.id in paths
        ]
        if not items or len(items) != len(paths):
            raise ValueError("种子文件清单与下载明细不一致。")
        if task.task_type == TORRENT_SCRAPE:
            try:
                return await self._scrape(record, items, paths)
            except TorrentAiReviewError as exc:
                if task.attempts >= task.max_attempts:
                    failed = await self.state.repository.fail_torrent_processing(
                        record.id, record.created_at,
                        int(record.payload.get("ai_torrent_retry", 0)),
                        "failed", str(exc), ai_review_failed=True,
                    )
                    if failed:
                        await _sync_playlist_tracks_for_download_task(self.state, failed)
                        try:
                            await _send_event_notifications(
                                self.state,
                                "download_failure",
                                failed,
                                failure_detail=str(exc),
                                failure_file_count=len(items),
                            )
                        except Exception as notify_exc:  # noqa: BLE001
                            self.state.add_log(
                                "notify",
                                f"种子 AI 刮削失败通知发送异常：任务={failed.name}，"
                                f"异常={notify_exc}",
                                "WARNING",
                            )
                raise
        tasks = [_reviewed_file_organize_task(record, item.id, paths[item.id]) for item in items
                 if (item.raw_payload or {}).get("ai_review")
                 and item.status not in {"organized", "organize_skipped"}]
        if not tasks:
            await _finalize_download_refresh_if_ready(self.state, record.id)
        return TaskExecutionResult(next_tasks=tasks)

    async def _scrape(
        self, record: TorrentRecord, items: list[TorrentRecordItem], paths: dict[int, Path]
    ) -> TaskExecutionResult:
        pending = {
            item.id for item in items if item.status not in {
                "organized", "organize_skipped", "ai_review_failed"
            } and not (item.raw_payload or {}).get("ai_review")
        }
        ready = {item.id for item in items if (item.raw_payload or {}).get("ai_review")
                 and item.status not in {"organized", "organize_skipped"}}
        if pending:
            config = scraping_config_from_payload(await self.state.repository.get_system_settings())
            files = {item.id: (paths[item.id], item.file_path) for item in items}
            reviews = await self.state.scraper.review_torrent(files, config)
            if set(reviews) != set(files):
                raise ValueError("整批审核返回的文件标识与种子不一致。")
            changes: dict[int, dict[str, Any] | str] = {}
            for item_id in pending:
                review = reviews[item_id]
                if isinstance(review, str):
                    changes[item_id] = review
                else:
                    changes[item_id] = _STORED_SCRAPE_REVIEW.dump_python(review, mode="json")
                    ready.add(item_id)
            if not await self.state.repository.save_torrent_reviews(
                record, changes, operation_type=config.mode,
            ):
                return TaskExecutionResult(result={"status": "stale"})
        if not ready:
            await _finalize_download_refresh_if_ready(self.state, record.id)
        return TaskExecutionResult(
            result={"torrent_record_id": record.id, "files": len(items), "reviewed": len(pending)},
            next_tasks=[
                _reviewed_file_organize_task(record, item_id, paths[item_id])
                for item_id in sorted(ready)
            ],
        )


class DownloadRefreshLibraryExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        task_id = _optional_int(payload.get("torrent_record_id"))
        if task_id is None:
            raise ValueError("Download refresh task payload is incomplete.")
        task_generation = _optional_string(payload.get("torrent_record_generation"))
        record = await self.state.repository.get_download_task(task_id)
        if record is None:
            return TaskExecutionResult(
                result={
                    "torrent_record_id": task_id,
                    "status": "missing",
                }
            )
        if task_generation is None or _download_task_generation(record) != task_generation:
            return TaskExecutionResult(
                result={
                    "torrent_record_id": task_id,
                    "status": "stale",
                }
            )
        if (
            await _uses_torrent_ai(self.state, record)
            and payload.get("mode") != "library_refresh_retry"
        ):
            await _schedule_download_refresh_library(self.state, record)
            return TaskExecutionResult(result={"torrent_record_id": task_id})
        try:
            await _refresh_library_for_task(
                self.state,
                record,
                use_scrape_task_manager=False,
            )
        except DownloadLibraryRefreshError as exc:
            await _handle_download_library_refresh_error(self.state, task, task_id, exc)
            raise
        latest = await self.state.repository.get_download_task(task_id)
        latest_status = (
            "missing"
            if latest is None
            else (
                latest.status
                if _download_task_generation(latest) == task_generation
                else "stale"
            )
        )
        return TaskExecutionResult(
            result={
                "torrent_record_id": task_id,
                "status": latest_status,
            }
        )


class DownloadFinalizeLibraryExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: object) -> TaskExecutionResult:
        payload = getattr(task, "payload", {}) or {}
        task_id = _optional_int(payload.get("torrent_record_id"))
        if task_id is None:
            raise ValueError("Download finalize task payload is incomplete.")
        task_generation = _optional_string(payload.get("torrent_record_generation"))
        record = await self.state.repository.get_download_task(task_id)
        if (
            record is None
            or task_generation is None
            or _download_task_generation(record) != task_generation
        ):
            return TaskExecutionResult(
                result={
                    "torrent_record_id": task_id,
                    "status": "missing" if record is None else "stale",
                }
            )
        try:
            await _finalize_download_refresh_if_ready_direct(
                self.state,
                task_id,
                task_generation,
            )
        except DownloadLibraryRefreshError as exc:
            await _handle_download_library_refresh_error(self.state, task, task_id, exc)
            raise
        latest = await self.state.repository.get_download_task(task_id)
        latest_status = (
            "missing"
            if latest is None
            else (
                latest.status
                if _download_task_generation(latest) == task_generation
                else "stale"
            )
        )
        return TaskExecutionResult(
            result={
                "torrent_record_id": task_id,
                "status": latest_status,
            }
        )


class MediaRetryExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: SystemTask) -> TaskExecutionResult:
        payload = task.payload or {}
        config = scraping_config_from_payload(await self.state.repository.get_system_settings())
        if not config.enabled:
            raise ValueError("请先在刮削设置中开启刮削")
        with track_manual_scrape(
            self.state.manual_scrape_progress, task.id, len(payload["source_files"])
        ) as progress:
            records = []
            for media_id, path in payload["retry_records"].items():
                media = await self.state.repository.get_media_file(int(media_id))
                if media is None or media.source_path != path:
                    raise ValueError(f"整理记录已删除或源文件已变更：{path}")
                records.append(media)
            source_files = tuple(dict.fromkeys(Path(media.source_path) for media in records))
            await _check_media_retry_sources(source_files)

            summaries = []
            for group in payload["reviewed_groups"]:
                paths = {int(key): Path(path) for key, path in group["items"].items()}
                progress.current_file = ""
                progress.set_stage("等待重试已审核的文件")
                total = progress.total_files
                summary = await _retry_reviewed_media(
                    self.state, group["task_id"], group["torrent_hash"], paths, progress,
                )
                progress.total_files = total - len(paths) + summary.source_files
                summaries.append(summary)
            if source_files:
                exclude_paths: list[Path] = []
                for media in records:
                    progress.current_file = Path(media.source_path).name
                    progress.set_stage("正在准备重试")
                    exclude_paths.extend(
                        await _prepare_media_record_reorganize(self.state, media, config)
                    )
                progress.current_file = ""
                summaries.append(await _scrape_manual_source_files(
                    self.state, config, f"retry {len(source_files)} files", source_files,
                    exclude_library_paths=tuple(dict.fromkeys(exclude_paths)),
                ))
        return TaskExecutionResult(result=MediaRetryResponse(
            total=payload["record_count"],
            source_files=sum(item.source_files for item in summaries),
            failed_files=sum(item.failed_files for item in summaries),
        ).model_dump())


class ManualScrapeExecutor:
    def __init__(self, state: AppState) -> None:
        self.state = state

    async def execute(self, task: SystemTask) -> TaskExecutionResult:
        payload = task.payload or {}
        task_name = str(payload.get("task_name") or "manual")
        source_files = tuple(
            Path(item) for item in payload.get("source_files", []) if isinstance(item, str) and item
        )
        manual_metadata = _manual_metadata_by_source_file(payload.get("manual_metadata"))
        contextual_metadata = _contextual_metadata_by_source_file(
            payload.get("contextual_metadata")
        )
        if not source_files:
            raise ValueError("Manual scrape task payload is incomplete.")
        settings_payload = await self.state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise RuntimeError("Scraping is disabled.")
        with track_manual_scrape(
            self.state.manual_scrape_progress, task.id, len(source_files)
        ):
            missing = await asyncio.to_thread(
                lambda: next((path for path in source_files if not path.is_file()), None)
            )
            if missing is not None:
                raise ValueError(f"源文件不存在：{missing.name}")
            if "exclude_library_paths" in payload:
                exclude_paths = _paths_from_payload(payload["exclude_library_paths"])
            elif (media_id := payload.get("media_id")) is not None:
                media = await self.state.repository.get_media_file(media_id)
                if media is None:
                    raise ValueError("整理记录已不存在")
                if Path(media.source_path) != source_files[0]:
                    raise ValueError("整理记录的源文件已变更")
                exclude_paths = await _prepare_media_record_reorganize(self.state, media, config)
            else:
                paths: list[Path] = []
                for path in source_files:
                    paths.extend(await _prepare_source_file_reorganize(self.state, path, config))
                exclude_paths = tuple(paths)
            summary = await _scrape_manual_source_files(
                self.state, config, task_name, source_files,
                manual_metadata=manual_metadata,
                contextual_metadata=contextual_metadata,
                exclude_library_paths=exclude_paths,
                use_task_manager=False,
            )
        return TaskExecutionResult(result=_scraping_summary_result(summary))


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.logs: deque[dict[str, str]] = deque(maxlen=500)
        self.manual_scrape_progress: dict[int, ScrapeProgress] = {}
        self.debug_logging_enabled = False
        self.log_handler = AppLogHandler(self.logs)
        self.event_bus = EventBus()
        self.database = Database(settings.database_url)
        self.parser_catalog = load_merged_parser_catalog(
            settings.system_indexer_parser_config,
            settings.indexer_parser_config,
        )
        self.indexers = ()
        self.repository = SqlAlchemyMediaRepository(self.database)
        self.artist_service = ArtistService(
            repository=self.repository,
            musicbrainz_user_agent=settings.musicbrainz_user_agent,
        )
        self.task_executors = TaskExecutorRegistry()
        self.task_manager = TaskManager(
            repository=self.repository,
            executors=self.task_executors,
            log=self.add_log,
        )
        self.task_executors.register(
            "PLAYLIST_TRACK_DOWNLOAD",
            PlaylistTrackDownloadExecutor(self),
        )
        self.task_executors.register("SEARCH_SITE", SearchSiteExecutor(self))
        self.task_executors.register("SEARCH_MEDIA", SearchMediaExecutor(self))
        self.task_executors.register(
            "SEARCH_SITE_CANDIDATES",
            SearchSiteCandidatesExecutor(self),
        )
        self.task_executors.register(
            "DOWNLOAD_ITEM_SCRAPE",
            DownloadItemScrapeExecutor(self),
        )
        self.task_executors.register(
            "DIRECTORY_CAPTURE",
            DirectoryCaptureExecutor(self),
        )
        self.task_executors.register(
            "MANUAL_FILE_SCRAPE",
            ManualFileScrapeExecutor(self),
        )
        self.task_executors.register("FILE_ORGANIZE", FileOrganizeExecutor(self))
        self.task_executors.register(TORRENT_SCRAPE, TorrentProcessingExecutor(self))
        self.task_executors.register(TORRENT_ORGANIZE, TorrentProcessingExecutor(self))
        self.task_executors.register(
            "DOWNLOAD_REFRESH_LIBRARY",
            DownloadRefreshLibraryExecutor(self),
        )
        self.task_executors.register(
            "DOWNLOAD_FINALIZE_LIBRARY",
            DownloadFinalizeLibraryExecutor(self),
        )
        self.task_executors.register("MANUAL_SCRAPE", ManualScrapeExecutor(self))
        self.task_executors.register("MEDIA_RETRY", MediaRetryExecutor(self))
        self.scheduler = SubscriptionScheduler(
            repository=self.repository,
            interval_minutes=settings.subscription_check_interval_minutes,
            enabled=settings.subscriptions_enabled,
        )
        self.downloader: Downloader | None = None
        self.metadata = MetadataCascade(
            [
                MultiSourceMusicProvider(source_gate=self.run_metadata_source),
                NetEaseMusicProvider(),
                MusicBrainzProvider(user_agent=settings.musicbrainz_user_agent),
            ]
        )
        self.spotify = SpotifyClient()
        self.apple_music_client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            trust_env=False,
        )
        self.apple_music_token_provider = AppleMusicWebTokenProvider(self.apple_music_client)

        async def apple_music_proxy() -> str | None:
            return _proxy_url(await self.repository.get_system_settings())

        self.apple_music_discovery = AppleMusicDiscoveryAdapter(
            self.apple_music_client,
            self.apple_music_token_provider,
            apple_music_proxy,
        )
        self.apple_music_discovery_service = DiscoveryService(
            self.apple_music_discovery,
            cache_namespace="apple_music:cn",
        )
        self.qq_music_client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            trust_env=False,
        )

        async def qq_music_proxy() -> str | None:
            return _proxy_url(await self.repository.get_system_settings())

        self.qq_music_discovery = QQMusicDiscoveryAdapter(
            self.qq_music_client,
            qq_music_proxy,
        )
        self.qq_music_discovery_service = DiscoveryService(
            self.qq_music_discovery,
            cache_namespace="qq_music:cn",
        )
        self.netease_music_client = httpx.AsyncClient(
            base_url="https://music.163.com",
            timeout=30,
            follow_redirects=True,
            trust_env=False,
            headers={
                "Referer": "https://music.163.com/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0 Safari/537.36"
                ),
            },
        )

        async def netease_music_proxy() -> str | None:
            return _proxy_url(await self.repository.get_system_settings())

        self.netease_music_discovery = NeteaseMusicDiscoveryAdapter(
            self.netease_music_client,
            netease_music_proxy,
        )
        self.netease_music_discovery_service = DiscoveryService(
            self.netease_music_discovery,
            cache_namespace="netease_music:cn",
        )
        self.lastfm_client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            trust_env=False,
        )

        async def lastfm_api_key() -> str:
            system_settings = await self.repository.get_system_settings()
            discovery_settings = system_settings.get("discovery")
            if not isinstance(discovery_settings, dict):
                return ""
            return str(discovery_settings.get("lastfm_api_key") or "")

        async def lastfm_proxy() -> str | None:
            return _proxy_url(await self.repository.get_system_settings())

        self.lastfm_discovery = LastFmDiscoveryAdapter(
            lastfm_api_key,
            self.lastfm_client,
            lastfm_proxy,
        )
        self.lastfm_discovery_service = DiscoveryService(
            self.lastfm_discovery,
            cache_namespace="lastfm:china",
        )
        self.public_playlist_importer = PublicPlaylistImporter(
            apple_token_provider=self.apple_music_token_provider,
        )
        self.oauth_states: dict[str, str] = {}
        self._oauth_state_ttl: dict[str, float] = {}
        self.playlist_import_previews: dict[str, PublicPlaylist] = {}
        self._preview_ttl: dict[str, float] = {}
        self.artist_build_lock = asyncio.Lock()
        self.artist_build_started_at: datetime | None = None
        self.artist_build_finished_at: datetime | None = None
        self.artist_build_last_error: str | None = None
        self.music_library_sync_lock = asyncio.Lock()
        self.playlist_track_append_lock = asyncio.Lock()
        self.playlist_library_sync_locks: dict[tuple[int, str], asyncio.Lock] = {}
        self.pending_playlist_library_sync_bindings: set[tuple[int, str]] = set()
        self.library_storage_lock = asyncio.Lock()
        self.audio_detail_cache = AudioDetailCache(
            max_entries=_AUDIO_DETAIL_CACHE_MAX_ENTRIES,
            max_bytes=_AUDIO_DETAIL_CACHE_MAX_BYTES,
        )
        self.audio_detail_cache_lock = asyncio.Lock()
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._metadata_source_semaphores: dict[str, tuple[int, asyncio.Semaphore]] = {}
        self._metadata_source_semaphores_lock = asyncio.Lock()
        self._active_playlist_candidate_ids: set[int] = set()
        self._playlist_candidate_cleanup_tasks: dict[int, asyncio.Task[None]] = {}
        scraping_provider = MultiSourceMusicProvider(source_gate=self.run_metadata_source)
        self.scraping_metadata = MetadataCascade([scraping_provider])
        self.scraper = LocalMusicScraper(
            metadata=self.scraping_metadata,
            tag_writer=MutagenTagWriter(),
            artist_service=self.artist_service,
        )
        self.metadata_mcp = MetadataMcp(
            partial(self.scraper.search_metadata_candidates, preserve_sources=True),
            lambda result: _preview_torrent_files(
                self, TorrentFileListRequest(source=result.source, download_url=result.download_url)
            ),
        )
        self.ai_request_queue = AiRequestQueue(AiSettings().max_concurrency)

        async def lookup_source_release(directory: Path, album: str) -> tuple[TrackMetadata, ...]:
            siblings = await self.repository.scraped_album_tracks(directory, album)
            return await scraping_provider.release_tracks(album, siblings)

        @lru_cache(maxsize=1)
        def agent_for(ai: AiRuntimeSettings) -> ScrapeAgent:
            return ScrapeAgent(
                settings=ai,
                lookup=self.metadata_mcp.lookup, request_queue=self.ai_request_queue,
                lookup_release=scraping_provider.release_tracks,
                search_album=scraping_provider.search_album_tracks,
                lookup_source_release=lookup_source_release,
                resolve_artist=self.artist_service.resolve_performer_credit,
            )

        self.scraper.reviewer_for = lambda ai: agent_for(ai).review
        self.scraper.batch_reviewer_for = lambda ai: agent_for(ai).review_batch
        self.configured_notifiers: tuple[TelegramHttpNotifier, ...] = ()
        self.bots: tuple[TelegramBotAdapter, ...] = ()
        self._bots_started = False
        self.notification_sinks = (*self.configured_notifiers, *self.bots)
        self.media_processor = MediaProcessor(
            library_root=settings.music_library_path,
            metadata=self.metadata,
            downloader=self.downloader,
            repository=self.repository,
            tag_writer=MutagenTagWriter() if settings.write_audio_tags else None,
        )
        self.pipeline = MusicPipeline(
            event_bus=self.event_bus,
            indexers=self.indexers,
            downloader=self.downloader,
            media_processor=None,
            notifiers=self.notification_sinks,
            search_runner=self.search_indexer,
        )
        self.download_polling_task: asyncio.Task[None] | None = None
        self.tagged_download_monitor_task: asyncio.Task[None] | None = None
        self.directory_monitor: DirectoryMonitorService | None = None
        self.directory_monitor_status: dict[str, Any] = {
            "state": "disabled",
            "mode": "native",
            "source_directory": "",
            "poll_interval_seconds": 60,
            "failed_at": None,
            "message": "",
            "detail": "",
        }
        self.directory_monitor_failure_notified = False
        self.directory_library_notifications = DirectoryLibraryNotificationAggregator(
            send=lambda items: _send_directory_library_notification(self, items)
        )
        self.file_organize_inflight = 0
        self.music_library_sync_task: asyncio.Task[None] | None = None
        self.library_storage_task: asyncio.Task[None] | None = None
        self.metadata_site_search_task: MetadataSiteSearchTask | None = None
        self.metadata_site_search_worker: asyncio.Task[None] | None = None

    async def reload_indexers(self) -> None:
        self.reload_parser_catalog()
        sites = [_site_payload(site) for site in await self.repository.list_indexer_sites()]
        system_settings = await self.repository.get_system_settings()
        proxy_url = _proxy_url(system_settings)
        self.indexers = build_indexers(
            sites,
            self.parser_catalog,
            proxy_url=proxy_url,
        )
        self.pipeline.indexers = self.indexers

    async def migrate_legacy_runtime_config(self) -> None:
        if self.settings.ai_model or self.settings.ai_api_key:
            saved = await self.repository.get_system_settings()
            if "ai" not in saved:
                ai = AiSettings(
                    enabled=bool(
                        saved.get("scraping", {}).get("ai_enabled")
                        and self.settings.ai_model and self.settings.ai_api_key
                    ),
                    base_url=self.settings.ai_base_url,
                    model=self.settings.ai_model,
                    api_key=self.settings.ai_api_key,
                )
                await self.repository.save_ai_settings(ai.model_dump())
        path = self.settings.runtime_config
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            self.add_log("settings", f"Legacy runtime config migration skipped: {exc}", "WARNING")
            return
        if not isinstance(payload, dict):
            return

        if not await self.repository.list_downloaders():
            for item in payload.get("downloaders", []):
                if isinstance(item, dict):
                    await self.repository.upsert_downloader(
                        payload=_legacy_downloader_payload(item),
                    )

        if not await self.repository.list_notifiers():
            for item in payload.get("notifiers", []):
                if isinstance(item, dict):
                    await self.repository.upsert_notifier(payload=_legacy_notifier_payload(item))

    def reload_parser_catalog(self) -> None:
        self.parser_catalog = load_merged_parser_catalog(
            self.settings.system_indexer_parser_config,
            self.settings.indexer_parser_config,
        )

    async def search_indexer(
        self,
        indexer: object,
        query: str,
        limit: int,
    ) -> tuple[str, tuple[SearchResult, ...]]:
        return await _search_indexer(self, indexer, query, limit)

    async def search_telegram_media(
        self,
        title: str,
        artist: str | None,
    ) -> list[MediaCandidateResponse]:
        return await _search_media_candidates(
            self,
            title,
            50,
            artist=artist,
            log_category="telegram",
        )

    async def search_telegram_torrents(
        self,
        media: MediaCandidateResponse,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> list[SearchResult]:
        agent = await _search_agent_for(self, media)
        if agent:
            task = MetadataSiteSearchTask(
                media=media, keywords=_metadata_search_keywords(media),
                total_sites=len(self.indexers),
            )
            task.on_stage = progress
            await _run_metadata_site_search_stream(self, task, list(self.indexers), 200, agent)
            return [_search_result_from_payload(row) for row in task.results]

        keywords = _metadata_search_keywords(media)
        exclude = await _get_exclude_keywords(self)
        minimum_seeders = await _get_minimum_seeders(self)

        async def search_indexer(indexer: object) -> list[SearchResult]:
            site_name = str(getattr(indexer, "name", "unknown"))
            max_concurrency = max(1, int(getattr(indexer.config, "max_concurrency", 1)))
            semaphore = asyncio.Semaphore(max_concurrency)

            async def search_keyword(keyword: str) -> tuple[SearchResult, ...]:
                async with semaphore:
                    try:
                        _source, found = await _search_indexer(self, indexer, keyword, 200)
                    except Exception as exc:  # noqa: BLE001
                        self.add_log(
                            "search",
                            "Telegram torrent search failed: "
                            f"site={site_name}, keyword={keyword}, error={exc}",
                            "WARNING",
                        )
                        return ()
                    return found

            groups = await asyncio.gather(*(search_keyword(keyword) for keyword in keywords))
            return [result for group in groups for result in group]

        site_groups = await asyncio.gather(
            *(search_indexer(indexer) for indexer in self.indexers)
        )
        results = [result for group in site_groups for result in group]
        merged = _filter_by_minimum_seeders(
            _filter_by_exclude_keywords(_dedupe_results(results), exclude), minimum_seeders
        )
        filtered = await _filter_by_artist_with_aliases(self, merged, media.artist)
        ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)
        self.add_log(
            "search",
            f"Telegram torrent search completed: {media.title}, {len(ranked)} result(s)",
        )
        return ranked

    async def submit_telegram_download(
        self,
        result: SearchResult,
        media: MediaCandidateResponse,
    ) -> DownloadResponse:
        return await _submit_download_request(
            self,
            DownloadRequest(
                title=result.title,
                download_url=result.download_url,
                source=result.source,
                seeders=result.seeders,
                leechers=result.leechers,
                size_bytes=result.size_bytes,
                details_url=result.details_url,
                subtitle=result.subtitle,
                published_at=result.published_at,
                promotion=result.promotion,
                media_metadata=media,
                resource=_search_result_response(result),
            ),
        )

    async def telegram_active_downloads(self) -> list[TelegramDownloadTask]:
        active_statuses = {
            "queued",
            "submitted",
            "downloading",
            "completed",
            "refreshing_library",
        }
        tasks = await self.repository.list_unfinished_download_tasks()
        return [
            TelegramDownloadTask(
                name=task.name,
                submitted_at=task.submitted_at,
                progress=task.progress,
            )
            for task in tasks
            if task.status in active_statuses
        ]

    async def telegram_dashboard(self) -> TelegramDashboard:
        summary = await self.repository.dashboard_summary()
        library = summary["library"]
        downloads = summary["downloads"]
        playlists = summary["playlists"]
        tasks = summary["tasks"]
        return TelegramDashboard(
            app_version=_current_app_version(),
            library_songs=int(library["songs"]),
            library_albums=int(library["albums"]),
            library_artists=int(library["artists"]),
            library_recent_7d_songs=int(library["recent_7d_songs"]),
            downloads_active=int(downloads["active"]),
            downloads_completed_7d=int(downloads["completed_7d"]),
            downloads_failed=int(downloads["failed"]),
            playlists=int(playlists["playlists"]),
            playlist_pending_tracks=int(playlists["pending_tracks"]),
            tasks_waiting=int(tasks["waiting"]),
            tasks_running=int(tasks["running"]),
            tasks_failed=int(tasks["failed"]),
        )

    async def telegram_library_statistics(self) -> TelegramLibraryStatistics:
        statistics = await self.repository.get_music_library_statistics()
        return TelegramLibraryStatistics(
            songs=statistics["songs"],
            albums=statistics["albums"],
            artists=statistics["artists"],
            play_count=statistics["play_count"],
            play_duration_seconds=statistics["play_duration_seconds"],
            play_frequency_songs=tuple(
                TelegramPlayFrequencySong(
                    title=item["title"],
                    artist=item.get("artist"),
                    album=item.get("album"),
                    play_count=item["play_count"],
                )
                for item in statistics["play_frequency_songs"]
            ),
            play_frequency_artists=tuple(
                TelegramPlayFrequencyArtist(
                    name=item["name"],
                    play_count=item["play_count"],
                )
                for item in statistics["play_frequency_artists"]
            ),
        )

    async def telegram_playlists(self) -> list[TelegramPlaylist]:
        return [
            TelegramPlaylist(
                id=playlist.id,
                name=playlist.name,
                platform=playlist.platform,
                track_count=playlist.track_count,
                owner_name=playlist.owner_name,
                description=playlist.description,
            )
            for playlist in await self.repository.list_playlists()
        ]

    async def preview_telegram_playlist(self, url: str) -> TelegramPlaylist:
        system_settings = await self.repository.get_system_settings()
        parsed = await self.public_playlist_importer.parse(
            url,
            proxy_url=_proxy_url(system_settings),
        )
        import_token = token_urlsafe(24)
        self._prune_expired(self.playlist_import_previews, self._preview_ttl, 1800)
        self.playlist_import_previews[import_token] = parsed
        self._preview_ttl[import_token] = time.time()
        return TelegramPlaylist(
            id=None,
            name=parsed.name,
            platform=parsed.platform,
            track_count=len(parsed.tracks),
            owner_name=parsed.owner_name,
            description=parsed.description,
            import_token=import_token,
        )

    async def import_telegram_playlist(self, import_token: str) -> TelegramPlaylist:
        parsed = self.playlist_import_previews.pop(import_token, None)
        self._preview_ttl.pop(import_token, None)
        if parsed is None:
            raise ValueError("歌单预览已过期，请重新解析链接。")
        playlist = await _import_public_playlist(self, parsed)
        return TelegramPlaylist(
            id=playlist.id,
            name=playlist.name,
            platform=playlist.platform,
            track_count=playlist.track_count,
            owner_name=playlist.owner_name,
            description=playlist.description,
        )

    async def refresh_telegram_music_service(self) -> str:
        server = await self.repository.default_media_server()
        if server is None:
            raise ValueError("未配置已启用的默认音乐服务。")
        client = build_media_server_client(server)
        await client.start_scan()
        self.add_log("library", f"Media library refresh requested via Telegram: {server.name}")
        sync_task = asyncio.create_task(
            _sync_music_library_after_refresh(self),
            name="musicpilot-music-library-sync-after-telegram-refresh",
        )
        self._background_tasks.add(sync_task)
        sync_task.add_done_callback(self._background_tasks.discard)
        return server.name

    async def telegram_music_service_users(self) -> list[TelegramMusicServiceUser]:
        return [
            TelegramMusicServiceUser(
                id=server.id,
                name=server.name,
                username=server.username,
            )
            for server in await self.repository.list_media_servers()
            if server.enabled
        ]

    async def sync_telegram_playlists(
        self,
        playlist_id: int,
        media_server_id: str,
        public: bool,
    ) -> TelegramPlaylistSyncSummary:
        server = await self.repository.get_media_server(media_server_id)
        if server is None or not server.enabled:
            raise ValueError("音乐库用户不存在或已停用。")
        playlist = await self.repository.get_playlist(playlist_id)
        if playlist is None:
            raise ValueError("歌单不存在。")
        _library_playlist_id, synced_count, _mode = await _sync_playlist_to_media_server(
            self,
            playlist,
            media_server_id=server.id,
            public=public,
        )
        return TelegramPlaylistSyncSummary(
            service_name=server.name,
            username=server.username,
            public=public,
            playlists_synced=1,
            tracks_synced=synced_count,
            skipped_playlists=0,
            failed_playlists=0,
        )

    async def reload_downloader(self) -> None:
        if self.downloader is not None:
            await self.downloader.close()
        self.downloader = await self._build_downloader()
        self.pipeline.downloader = self.downloader
        self.media_processor.downloader = self.downloader

    async def reload_notifiers(self) -> None:
        self.configured_notifiers = await self._build_configured_notifiers()
        self.notification_sinks = (*self.configured_notifiers, *self.bots)
        self.pipeline.notifiers = self.notification_sinks

    async def reload_bots(self) -> None:
        system_settings = await self.repository.get_system_settings()
        proxy = _proxy_url(system_settings)
        previous_bots = self.bots
        if self._bots_started:
            for bot in previous_bots:
                await bot.stop()
        self.bots = await self._build_bots(proxy=proxy)
        self.notification_sinks = (*self.configured_notifiers, *self.bots)
        self.pipeline.notifiers = self.notification_sinks
        if self._bots_started:
            for bot in self.bots:
                await bot.start()

    async def start_bots(self) -> None:
        if self._bots_started:
            return
        for bot in self.bots:
            await bot.start()
        self._bots_started = True

    async def stop_bots(self) -> None:
        if not self._bots_started:
            return
        for bot in self.bots:
            await bot.stop()
        self._bots_started = False

    async def _build_downloader(self) -> Downloader | None:
        configured = await self.repository.default_downloader()
        if configured is not None:
            client_type = (
                TransmissionClient
                if configured.type == "transmission"
                else QBittorrentClient
            )
            return client_type(
                configured.base_url,
                username=configured.username,
                password=configured.password,
                download_path=configured.download_path,
            )
        if not (
            self.settings.qbittorrent_base_url
            and self.settings.qbittorrent_username
            and self.settings.qbittorrent_password
        ):
            return None
        return QBittorrentClient(
            self.settings.qbittorrent_base_url,
            username=self.settings.qbittorrent_username,
            password=self.settings.qbittorrent_password,
            download_path=str(self.settings.download_staging_path),
        )

    async def _build_bots(self, *, proxy: str | None) -> tuple[TelegramBotAdapter, ...]:
        chat_ids_by_token: dict[str, set[int]] = {}
        for item in await self.repository.list_notifiers():
            if not item.enabled or item.type != "telegram":
                continue
            token = item.bot_token.strip()
            if not token:
                continue
            chat_ids = chat_ids_by_token.setdefault(token, set())
            chat_ids.update(
                int(chat_id.strip())
                for chat_id in item.chat_ids.split(",")
                if chat_id.strip().isdigit()
            )
        return tuple(
            TelegramBotAdapter(
                token=token,
                chat_ids=tuple(sorted(chat_ids)),
                proxy=proxy,
                search_media=self.search_telegram_media,
                search_torrents=self.search_telegram_torrents,
                submit_download=self.submit_telegram_download,
                list_active_downloads=self.telegram_active_downloads,
                dashboard=self.telegram_dashboard,
                library_statistics=self.telegram_library_statistics,
                list_playlists=self.telegram_playlists,
                preview_playlist=self.preview_telegram_playlist,
                import_playlist=self.import_telegram_playlist,
                refresh_music_service=self.refresh_telegram_music_service,
                list_music_service_users=self.telegram_music_service_users,
                sync_playlists=self.sync_telegram_playlists,
            )
            for token, chat_ids in chat_ids_by_token.items()
        )

    async def _build_configured_notifiers(self) -> tuple[TelegramHttpNotifier, ...]:
        system_settings = await self.repository.get_system_settings()
        notifiers: list[TelegramHttpNotifier] = []
        for item in await self.repository.list_notifiers():
            if not item.enabled or item.type != "telegram":
                continue
            token = item.bot_token.strip()
            if not token:
                continue
            chat_ids = tuple(
                int(chat_id.strip())
                for chat_id in item.chat_ids.split(",")
                if chat_id.strip().isdigit()
            )
            notifiers.append(
                TelegramHttpNotifier(
                    token=token,
                    chat_ids=chat_ids,
                    proxy=_proxy_url(system_settings) if item.use_proxy else None,
                )
            )
        return tuple(notifiers)

    def start_download_polling(self) -> None:
        if self.download_polling_task is not None and not self.download_polling_task.done():
            return
        self.download_polling_task = asyncio.create_task(
            _poll_download_tasks(self),
            name="musicpilot-download-polling",
        )

    async def stop_download_polling(self) -> None:
        if self.download_polling_task is None:
            return
        self.download_polling_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.download_polling_task

    def start_tagged_download_monitor(self) -> None:
        if (
            self.tagged_download_monitor_task is not None
            and not self.tagged_download_monitor_task.done()
        ):
            return
        self.tagged_download_monitor_task = asyncio.create_task(
            _monitor_tagged_downloads(self),
            name="musicpilot-tagged-download-monitor",
        )

    async def stop_tagged_download_monitor(self) -> None:
        if self.tagged_download_monitor_task is None:
            return
        self.tagged_download_monitor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.tagged_download_monitor_task

    async def reload_directory_monitor(self, *, probe_native: bool = True) -> bool:
        settings_payload = await self.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        await self.directory_library_notifications.set_delay(
            config.directory_monitor_notification_delay_seconds
        )
        previous = self.directory_monitor
        recovery_snapshot = None
        if (
            previous is not None
            and config.source_directory is not None
            and normalize_storage_path(previous.root)
            == normalize_storage_path(config.source_directory)
        ):
            recovery_snapshot = previous.snapshot
        await self.stop_directory_monitor()
        if not config.enabled or config.auto_organize != "directory":
            self._set_directory_monitor_status(
                state="disabled",
                mode=config.directory_monitor_mode,
                source_directory=config.source_directory,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
            )
            self.directory_monitor_failure_notified = False
            return True
        if config.source_directory is None:
            await self._fail_directory_monitor(
                mode=config.directory_monitor_mode,
                source_directory=None,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                message="目录监听未启动：刮削源文件目录未配置。",
                detail="source_directory is empty",
            )
            return False
        if config.directory_monitor_mode == "native" and probe_native:
            self._set_directory_monitor_status(
                state="probing",
                mode="native",
                source_directory=config.source_directory,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                message="正在检测原生目录监听。",
            )
            try:
                await probe_native_directory(config.source_directory)
            except DirectoryMonitorProbeError as exc:
                await self._fail_directory_monitor(
                    mode="native",
                    source_directory=config.source_directory,
                    poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                    message="原生目录监听不可用。",
                    detail=str(exc),
                )
                return False
        monitor = DirectoryMonitorService(
            root=config.source_directory,
            mode=config.directory_monitor_mode,
            poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
            submit_file=lambda source_file, event_id: (
                _enqueue_directory_monitor_file(
                    self,
                    source_file,
                    event_id=event_id,
                )
            ),
            on_failed=lambda message, detail: self._handle_directory_monitor_failure(
                mode=config.directory_monitor_mode,
                source_directory=config.source_directory,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                message=message,
                detail=detail,
            ),
            log=lambda message, level: self.add_log("directory", message, level),
            recovery_snapshot=recovery_snapshot,
        )
        self.directory_monitor = monitor
        try:
            await monitor.start()
        except Exception as exc:  # noqa: BLE001
            self.directory_monitor = None
            await self._fail_directory_monitor(
                mode=config.directory_monitor_mode,
                source_directory=config.source_directory,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                message="目录监听启动失败。",
                detail=str(exc),
            )
            return False
        self._set_directory_monitor_status(
            state=(
                "running_native"
                if config.directory_monitor_mode == "native"
                else "running_polling"
            ),
            mode=config.directory_monitor_mode,
            source_directory=config.source_directory,
            poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
        )
        self.directory_monitor_failure_notified = False
        return True

    async def stop_directory_monitor(self) -> None:
        monitor = self.directory_monitor
        if monitor is None:
            return
        self.directory_monitor = None
        await monitor.stop()
        self.add_log("directory", "目录监听已停止。")

    def _set_directory_monitor_status(
        self,
        *,
        state: str,
        mode: str,
        source_directory: Path | None,
        poll_interval_seconds: int,
        message: str = "",
        detail: str = "",
        failed_at: str | None = None,
    ) -> None:
        self.directory_monitor_status = {
            "state": state,
            "mode": mode,
            "source_directory": str(source_directory) if source_directory else "",
            "poll_interval_seconds": max(30, poll_interval_seconds),
            "failed_at": failed_at,
            "message": message,
            "detail": detail,
        }

    async def _handle_directory_monitor_failure(
        self,
        *,
        mode: str,
        source_directory: Path,
        poll_interval_seconds: int,
        message: str,
        detail: str,
    ) -> None:
        await self._fail_directory_monitor(
            mode=mode,
            source_directory=source_directory,
            poll_interval_seconds=poll_interval_seconds,
            message=message,
            detail=detail,
        )

    async def _fail_directory_monitor(
        self,
        *,
        mode: str,
        source_directory: Path | None,
        poll_interval_seconds: int,
        message: str,
        detail: str,
        notify: bool = True,
    ) -> None:
        failed_at = datetime.now(UTC).isoformat()
        self._set_directory_monitor_status(
            state="failed",
            mode=mode,
            source_directory=source_directory,
            poll_interval_seconds=poll_interval_seconds,
            failed_at=failed_at,
            message=message,
            detail=detail,
        )
        self.add_log(
            "directory",
            f"{message} 目录={source_directory or '-'}，原因={detail}",
            "ERROR",
        )
        if notify and not self.directory_monitor_failure_notified:
            self.directory_monitor_failure_notified = True
            await _send_directory_monitor_failure_notification(
                self,
                source_directory=source_directory,
                failed_at=failed_at,
                message=message,
                detail=detail,
            )

    def start_music_library_sync(self) -> None:
        if self.music_library_sync_task is not None and not self.music_library_sync_task.done():
            return
        self.music_library_sync_task = asyncio.create_task(
            _sync_music_library_periodically(self),
            name="musicpilot-music-library-sync",
        )

    async def stop_music_library_sync(self) -> None:
        if self.music_library_sync_task is None:
            return
        self.music_library_sync_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.music_library_sync_task

    def start_library_storage_refresh(self) -> None:
        if self.library_storage_task is not None and not self.library_storage_task.done():
            return
        self.library_storage_task = asyncio.create_task(
            _refresh_library_storage_periodically(self),
            name="musicpilot-library-storage-refresh",
        )

    async def stop_library_storage_refresh(self) -> None:
        if self.library_storage_task is None:
            return
        self.library_storage_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.library_storage_task

    async def run_metadata_source(
        self,
        source: str,
        title: str,
        artist: str | None,
        runner: Callable[[], Awaitable[Any]],
    ) -> Any:
        concurrency = await _metadata_concurrency(self)
        source_key = _compact_search_text(normalize_search_text(source)) or "unknown"
        async with self._metadata_source_semaphores_lock:
            configured = self._metadata_source_semaphores.get(source_key)
            if configured is None or configured[0] != concurrency:
                configured = (concurrency, asyncio.Semaphore(concurrency))
                self._metadata_source_semaphores[source_key] = configured
            semaphore = configured[1]
        task_context = current_task_execution_context()
        task_id = task_context.task_id if task_context is not None else "-"
        task_type = task_context.task_type if task_context is not None else "direct"
        task_attempt = task_context.attempt if task_context is not None else "-"
        task_payload = task_context.payload if task_context is not None else {}
        source_file = str(
            task_payload.get("source_file")
            or task_payload.get("file_path")
            or task_payload.get("source_path")
            or "-"
        )
        query = f"{title} {artist or ''}".strip()
        log_context = (
            f"source={source}, task_id={task_id}, task_type={task_type}, "
            f"attempt={task_attempt}, file={source_file}, query={query!r}"
        )
        wait_started_at = time.perf_counter()
        if semaphore.locked():
            self.add_log(
                "task",
                f"Metadata source waiting for resources: {log_context}",
                "DEBUG",
            )
        try:
            await semaphore.acquire()
        except asyncio.CancelledError:
            wait_ms = (time.perf_counter() - wait_started_at) * 1000
            self.add_log(
                "task",
                f"Metadata source wait cancelled: {log_context}, wait_ms={wait_ms:.1f}",
                "DEBUG",
            )
            raise
        wait_ms = (time.perf_counter() - wait_started_at) * 1000
        held_started_at = time.perf_counter()
        self.add_log(
            "task",
            f"Metadata source acquired: {log_context}, wait_ms={wait_ms:.1f}",
            "DEBUG",
        )
        try:
            result = await runner()
        except asyncio.CancelledError:
            held_ms = (time.perf_counter() - held_started_at) * 1000
            self.add_log(
                "task",
                f"Metadata source completed: {log_context}, wait_ms={wait_ms:.1f}, "
                f"held_ms={held_ms:.1f}, result=cancelled",
                "DEBUG",
            )
            raise
        except Exception as exc:
            held_ms = (time.perf_counter() - held_started_at) * 1000
            self.add_log(
                "task",
                f"Metadata source completed: {log_context}, wait_ms={wait_ms:.1f}, "
                f"held_ms={held_ms:.1f}, result=error, error={type(exc).__name__}",
                "DEBUG",
            )
            raise
        else:
            held_ms = (time.perf_counter() - held_started_at) * 1000
            result_count = len(result) if isinstance(result, (list, tuple)) else None
            outcome = "empty" if result_count == 0 else "success"
            count_detail = f", result_count={result_count}" if result_count is not None else ""
            self.add_log(
                "task",
                f"Metadata source completed: {log_context}, wait_ms={wait_ms:.1f}, "
                f"held_ms={held_ms:.1f}, result={outcome}{count_detail}",
                "DEBUG",
            )
            return result
        finally:
            semaphore.release()

    def add_log(self, category: str, message: str, level: str = "INFO") -> None:
        if level.upper() == "DEBUG" and not self.debug_logging_enabled:
            return
        self.logs.appendleft(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "level": level,
                "message": message,
                "category": category,
            }
        )

    @staticmethod
    def _prune_expired(
        data: dict[str, object],
        ttl_map: dict[str, float],
        ttl_seconds: float,
    ) -> None:
        now = time.time()
        expired = [k for k, t in ttl_map.items() if now - t > ttl_seconds]
        for k in expired:
            data.pop(k, None)
            ttl_map.pop(k, None)


class AppLogHandler(logging.Handler):
    def __init__(self, entries: deque[dict[str, str]]) -> None:
        super().__init__(level=logging.INFO)
        self.entries = entries

    def emit(self, record: logging.LogRecord) -> None:
        if _skip_app_log_record(record):
            return
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            message = str(record.msg)
        self.entries.appendleft(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "message": message,
                "category": _category_from_logger(record.name),
            }
        )


def create_app() -> FastAPI:
    settings = Settings()
    state = AppState(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.musicpilot = state
        root_logger = logging.getLogger()
        if root_logger.level > logging.INFO:
            root_logger.setLevel(logging.INFO)
        root_logger.addHandler(state.log_handler)
        state.add_log("system", "MusicPilot started")
        await state.database.create_all()
        await state.database.migrate_phase_one_schema()
        await state.repository.migrate_torrent_failure_history()
        await state.migrate_legacy_runtime_config()
        saved = await state.repository.get_system_settings()
        ai = AiSettings.model_validate(saved.get("ai", {}))
        state.ai_request_queue.set_limit(ai.max_concurrency)
        migrated_playlist_track_keys = await state.repository.migrate_playlist_track_source_keys()
        if migrated_playlist_track_keys:
            state.add_log(
                "playlist",
                f"Migrated playlist track source keys: count={migrated_playlist_track_keys}",
            )
        migrated_waiting_tracks = await state.repository.reset_waiting_playlist_tracks()
        if migrated_waiting_tracks:
            state.add_log(
                "playlist",
                f"Reset legacy waiting playlist tracks to pending: count={migrated_waiting_tracks}",
            )
        # Auto-build artist library from existing media files if empty (background,
        # so startup does not block on MusicBrainz API calls)
        artists = await state.repository.list_all_artists()
        if not artists:
            state.add_log("artist", "歌手库为空，后台自动构建中…", "INFO")
            task = asyncio.create_task(
                _auto_build_artist_library(state),
                name="musicpilot-startup-artist-build",
            )
            state._background_tasks.add(task)
            task.add_done_callback(state._background_tasks.discard)
        await state.reload_indexers()
        await state.reload_downloader()
        await state.reload_bots()
        await state.reload_notifiers()
        await _restore_playlist_download_tasks(state)
        await _restore_pending_download_item_scrapes(state)
        await _cleanup_stale_playlist_candidates(state)
        candidate_cleanup_task = asyncio.create_task(
            _cleanup_playlist_candidates_periodically(state),
            name="musicpilot-playlist-candidate-cleanup",
        )
        state._background_tasks.add(candidate_cleanup_task)
        candidate_cleanup_task.add_done_callback(state._background_tasks.discard)
        state.pipeline.start()
        state.task_manager.start()
        state.start_download_polling()
        state.start_tagged_download_monitor()
        await state.reload_directory_monitor()
        state.start_music_library_sync()
        state.start_library_storage_refresh()
        state.scheduler.start()
        await state.start_bots()
        async with state.metadata_mcp.server.session_manager.run():
            yield
        state.add_log("system", "MusicPilot stopping")
        root_logger.removeHandler(state.log_handler)
        await state.stop_download_polling()
        await state.stop_tagged_download_monitor()
        await state.stop_directory_monitor()
        await state.stop_music_library_sync()
        await state.stop_library_storage_refresh()
        await state.task_manager.stop()
        await state.directory_library_notifications.flush_and_stop()
        if state.metadata_site_search_worker is not None:
            state.metadata_site_search_worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await state.metadata_site_search_worker
        background_tasks = tuple(state._background_tasks)
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await state.stop_bots()
        state.scheduler.stop()
        await state.pipeline.stop()
        if state.downloader is not None:
            await state.downloader.close()
        await state.spotify.close()
        await state.public_playlist_importer.close()
        await state.apple_music_discovery.close()
        await state.apple_music_client.aclose()
        await state.qq_music_discovery.close()
        await state.qq_music_client.aclose()
        await state.netease_music_discovery.close()
        await state.netease_music_client.aclose()
        await state.lastfm_discovery.close()
        await state.lastfm_client.aclose()
        for provider in (*state.metadata.providers, *state.scraping_metadata.providers):
            close = getattr(provider, "close", None)
            if close is not None:
                await close()
        await state.database.dispose()

    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        dependencies=[Depends(require_session)],
    )
    app.router.routes.append(
        Route("/api/mcp", state.metadata_mcp, methods=["POST", "GET", "DELETE"])
    )

    @app.middleware("http")
    async def private_api_cache(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/auth/session")
    async def auth_session() -> dict[str, bool]:
        return {"authenticated": True}

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(app=settings.app_name)

    @app.get("/api/about", response_model=AboutResponse)
    async def about() -> AboutResponse:
        system_settings = await state.repository.get_system_settings()
        latest_version = await _latest_github_tag(_proxy_url(system_settings))
        return AboutResponse(
            app=settings.app_name,
            version=_current_app_version(),
            latest_version=latest_version,
            latest_release_url=(
                f"https://github.com/lzcer/MusicPilot/releases/tag/{quote(latest_version, safe='')}"
                if latest_version
                else None
            ),
            repository_name="lzcer/MusicPilot",
            repository_url="https://github.com/lzcer/MusicPilot",
            description="用于自动化处理音乐文件的搜索、元数据刮削、整理等流程。灵感来自于MoviePilot。",
            license="GPL-3.0-only",
        )

    @app.get("/api/dashboard", response_model=DashboardResponse)
    async def dashboard() -> DashboardResponse:
        summary, settings_payload, storage_snapshot = await asyncio.gather(
            state.repository.dashboard_summary(),
            state.repository.get_system_settings(),
            state.repository.get_library_storage_snapshot(),
        )
        storage = _dashboard_storage_response(settings_payload, storage_snapshot)
        return _dashboard_response(summary, storage)

    @app.get(
        "/api/discovery/apple-music/charts/{resource_type}",
        response_model=DiscoveryChartResponse,
    )
    async def apple_music_discovery_chart(
        resource_type: Literal["songs", "albums", "playlists"],
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> DiscoveryChartResponse:
        try:
            page = await state.apple_music_discovery_service.chart(
                resource_type, offset=offset, limit=limit
            )
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="Apple Music 榜单请求超时，请重试。",
            ) from exc
        except (AppleMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                f"Apple Music chart failed: resource_type={resource_type}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="Apple Music 榜单暂时不可用，请重试。",
            ) from exc
        return _discovery_chart_response(resource_type, page)

    @app.get(
        "/api/discovery/apple-music/items/{resource_type}/{item_id}",
        response_model=DiscoveryItemDetailResponse,
    )
    async def apple_music_discovery_detail(
        resource_type: Literal["songs", "albums", "playlists"],
        item_id: str,
    ) -> DiscoveryItemDetailResponse:
        try:
            item = await state.apple_music_discovery_service.detail(resource_type, item_id)
        except AppleMusicResourceNotFound as exc:
            raise HTTPException(status_code=404, detail="Apple Music 资源不存在。") from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="Apple Music 详情请求超时，请重试。",
            ) from exc
        except (AppleMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                "Apple Music detail failed: "
                f"resource_type={resource_type}, item_id={item_id}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="Apple Music 详情暂时不可用，请重试。",
            ) from exc
        return DiscoveryItemDetailResponse(
            id=item.id,
            resource_type=item.resource_type,
            name=item.name,
            artist_name=item.artist_name,
            album_name=item.album_name,
            description=item.description,
            artwork_url=item.artwork_url,
            external_url=item.external_url,
            release_date=item.release_date,
            genres=list(item.genres),
            duration_seconds=item.duration_seconds,
            track_count=item.track_count,
            listeners=item.listeners,
            playcount=item.playcount,
            tracks=[
                DiscoveryTrackResponse(
                    id=track.id,
                    position=track.position,
                    name=track.name,
                    artist_name=track.artist_name,
                    album_name=track.album_name,
                    artwork_url=track.artwork_url,
                    duration_seconds=track.duration_seconds,
                )
                for track in item.tracks
            ],
        )

    @app.get(
        "/api/discovery/qq-music/charts/{resource_type}",
        response_model=DiscoveryChartResponse,
    )
    async def qq_music_discovery_chart(
        resource_type: Literal["songs", "albums", "playlists"],
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> DiscoveryChartResponse:
        try:
            page = await state.qq_music_discovery_service.chart(
                resource_type, offset=offset, limit=limit
            )
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="QQ 音乐榜单请求超时，请重试。",
            ) from exc
        except (QQMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                f"QQ Music chart failed: resource_type={resource_type}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="QQ 音乐榜单暂时不可用，请重试。",
            ) from exc
        return _discovery_chart_response(resource_type, page)

    @app.get(
        "/api/discovery/qq-music/items/{resource_type}/{item_id}",
        response_model=DiscoveryItemDetailResponse,
    )
    async def qq_music_discovery_detail(
        resource_type: Literal["songs", "albums", "playlists"],
        item_id: str,
    ) -> DiscoveryItemDetailResponse:
        try:
            item = await state.qq_music_discovery_service.detail(resource_type, item_id)
        except QQMusicResourceNotFound as exc:
            raise HTTPException(status_code=404, detail="QQ 音乐资源不存在。") from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="QQ 音乐详情请求超时，请重试。",
            ) from exc
        except (QQMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                "QQ Music detail failed: "
                f"resource_type={resource_type}, item_id={item_id}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="QQ 音乐详情暂时不可用，请重试。",
            ) from exc
        return _discovery_detail_response(item)

    @app.get(
        "/api/discovery/netease-music/charts/{resource_type}",
        response_model=DiscoveryChartResponse,
    )
    async def netease_music_discovery_chart(
        resource_type: Literal["songs", "albums", "playlists"],
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> DiscoveryChartResponse:
        try:
            page = await state.netease_music_discovery_service.chart(
                resource_type, offset=offset, limit=limit
            )
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="网易云音乐榜单请求超时，请重试。",
            ) from exc
        except (NeteaseMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                f"Netease Music chart failed: resource_type={resource_type}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="网易云音乐榜单暂时不可用，请重试。",
            ) from exc
        return _discovery_chart_response(resource_type, page)

    @app.get(
        "/api/discovery/netease-music/items/{resource_type}/{item_id}",
        response_model=DiscoveryItemDetailResponse,
    )
    async def netease_music_discovery_detail(
        resource_type: Literal["songs", "albums", "playlists"],
        item_id: str,
    ) -> DiscoveryItemDetailResponse:
        try:
            item = await state.netease_music_discovery_service.detail(
                resource_type,
                item_id,
            )
        except NeteaseMusicResourceNotFound as exc:
            raise HTTPException(status_code=404, detail="网易云音乐资源不存在。") from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="网易云音乐详情请求超时，请重试。",
            ) from exc
        except (NeteaseMusicDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                "Netease Music detail failed: "
                f"resource_type={resource_type}, item_id={item_id}, error={exc}",
                "ERROR",
            )
            raise HTTPException(
                status_code=502,
                detail="网易云音乐详情暂时不可用，请重试。",
            ) from exc
        return _discovery_detail_response(item)

    @app.get(
        "/api/discovery/lastfm/status",
        response_model=DiscoveryProviderStatusResponse,
    )
    async def lastfm_discovery_status() -> DiscoveryProviderStatusResponse:
        return DiscoveryProviderStatusResponse(
            configured=await state.lastfm_discovery.configured()
        )

    @app.get(
        "/api/discovery/lastfm/charts/{resource_type}",
        response_model=DiscoveryChartResponse,
    )
    async def lastfm_discovery_chart(
        resource_type: Literal["songs", "artists", "tags"],
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> DiscoveryChartResponse:
        try:
            page = await state.lastfm_discovery_service.chart(
                resource_type, offset=offset, limit=limit
            )
        except LastFmNotConfigured as exc:
            raise HTTPException(
                status_code=409,
                detail="请先在系统设置中配置 Last.fm API Key。",
            ) from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Last.fm 榜单请求超时，请重试。") from exc
        except (LastFmDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                f"Last.fm chart failed: resource_type={resource_type}, error={exc}",
                "ERROR",
            )
            raise HTTPException(status_code=502, detail="Last.fm 榜单暂时不可用，请重试。") from exc
        return _discovery_chart_response(resource_type, page)

    @app.get(
        "/api/discovery/lastfm/items/{resource_type}/{item_id}",
        response_model=DiscoveryItemDetailResponse,
    )
    async def lastfm_discovery_detail(
        resource_type: Literal["songs", "artists", "tags"],
        item_id: str,
    ) -> DiscoveryItemDetailResponse:
        try:
            item = await state.lastfm_discovery_service.detail(resource_type, item_id)
        except LastFmNotConfigured as exc:
            raise HTTPException(
                status_code=409,
                detail="请先在系统设置中配置 Last.fm API Key。",
            ) from exc
        except LastFmResourceNotFound as exc:
            raise HTTPException(status_code=404, detail="Last.fm 资源不存在。") from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Last.fm 详情请求超时，请重试。") from exc
        except (LastFmDiscoveryError, httpx.HTTPError) as exc:
            state.add_log(
                "discovery",
                "Last.fm detail failed: "
                f"resource_type={resource_type}, item_id={item_id}, error={exc}",
                "ERROR",
            )
            raise HTTPException(status_code=502, detail="Last.fm 详情暂时不可用，请重试。") from exc
        return _discovery_detail_response(item)

    @app.get("/api/system-tasks", response_model=list[SystemTaskResponse])
    async def system_tasks(
        status: str = Query(default="WAIT", pattern="^(WAIT|RUNNING|FAILED|SLOW)$"),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> list[SystemTaskResponse]:
        if status == "SLOW":
            tasks = await state.repository.list_slow_running_system_tasks(limit=limit)
        else:
            tasks = await state.repository.list_system_tasks(status=status, limit=limit)
        return [_system_task_response(item) for item in tasks]

    @app.post("/api/system-tasks/clear-failed", response_model=SystemTaskClearFailedResponse)
    async def clear_failed_system_tasks() -> SystemTaskClearFailedResponse:
        cleared_count = await state.repository.clear_failed_system_tasks()
        return SystemTaskClearFailedResponse(cleared_count=cleared_count)

    @app.post("/api/system-tasks/interrupt", response_model=SystemTaskInterruptResponse)
    async def interrupt_system_tasks(
        payload: SystemTaskInterruptRequest,
    ) -> SystemTaskInterruptResponse:
        ids = sorted(set(payload.ids))
        existing = await state.repository.list_system_tasks_by_ids(ids)
        existing_by_id = {int(task.id): task for task in existing}
        slow_tasks = await state.repository.list_slow_running_system_tasks(limit=500)
        slow_task_ids = {int(task.id) for task in slow_tasks}
        slow_running_ids = [
            task_id
            for task_id in ids
            if existing_by_id.get(task_id) is not None
            and existing_by_id[task_id].status == "RUNNING"
            and task_id in slow_task_ids
        ]
        waiting_ids = [
            task_id
            for task_id in ids
            if existing_by_id.get(task_id) is not None and existing_by_id[task_id].status == "WAIT"
        ]
        interrupted = await state.repository.interrupt_waiting_system_tasks(
            waiting_ids,
            error_message="Task interrupted by user.",
        )
        if slow_running_ids:
            await state.task_manager.force_interrupt_system_tasks(slow_running_ids)
            refreshed = await state.repository.list_system_tasks_by_ids(slow_running_ids)
            still_running_ids = [
                int(task.id) for task in refreshed if task.status == "RUNNING"
            ]
            if still_running_ids:
                await state.repository.interrupt_running_system_tasks(
                    still_running_ids,
                    error_message="Task force interrupted by user.",
                )
            refreshed = await state.repository.list_system_tasks_by_ids(slow_running_ids)
            force_interrupted = [
                task for task in refreshed if task.status == "INTERRUPTED"
            ]
        else:
            force_interrupted = []
        interrupted.extend(force_interrupted)
        for task in interrupted:
            await _sync_interrupted_system_task(state, task)
        if interrupted:
            await state.task_manager.wake()
            state.add_log(
                "task",
                f"System task interrupted: ids={','.join(str(task.id) for task in interrupted)}",
                "WARNING",
            )
        interrupted_ids = [int(task.id) for task in interrupted]
        return SystemTaskInterruptResponse(
            interrupted_ids=interrupted_ids,
            skipped_ids=[
                task_id
                for task_id in ids
                if task_id in existing_by_id and task_id not in interrupted_ids
            ],
            not_found_ids=[task_id for task_id in ids if task_id not in existing_by_id],
        )

    @app.post("/api/auth/login", response_model=LoginResponse)
    async def login(payload: LoginRequest, response: Response) -> LoginResponse:
        if not (
            compare_digest(payload.username, settings.admin_username)
            and compare_digest(payload.password, settings.admin_password)
        ):
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        issue_session(response, username=payload.username, secret=settings.session_secret)
        return LoginResponse(status="ok", username=payload.username)

    @app.post("/api/search", response_model=SearchResponse)
    async def search(payload: SearchRequest) -> SearchResponse:
        state.add_log("search", f"Search started: {payload.query}")
        results = await state.pipeline.search(SearchEvent(payload.query, limit=payload.limit))
        exclude = await _get_exclude_keywords(state)
        minimum_seeders = await _get_minimum_seeders(state)
        results = _filter_by_minimum_seeders(
            _filter_by_exclude_keywords(results, exclude), minimum_seeders
        )
        state.add_log("search", f"Search completed: {payload.query}, {len(results)} result(s)")
        return SearchResponse(
            query=payload.query,
            results=[
                SearchResultResponse(
                    title=result.title,
                    download_url=result.download_url,
                    source=result.source,
                    seeders=result.seeders,
                    leechers=result.leechers,
                    size_bytes=result.size_bytes,
                    details_url=result.details_url,
                    subtitle=result.subtitle,
                    published_at=result.published_at,
                    promotion=result.promotion,
                    metadata=result.metadata,
                )
                for result in results
            ],
        )

    @app.get("/api/metadata/search", response_model=MetadataSearchResponse)
    async def metadata_search(
        query: str = "",
        artist: str | None = None,
        offset: int = Query(default=0, ge=0),
    ) -> MetadataSearchResponse:
        query_text = query.strip()
        artist_text = artist.strip() if artist else None
        if not query_text and not artist_text:
            raise HTTPException(status_code=422, detail="歌名和歌手不能同时为空。")
        aggregated, next_offset, has_more = await _search_media_candidate_page(
            state,
            query_text,
            artist=artist_text,
            offset=offset,
            log_category="metadata",
        )
        log_query = f"{query_text} / {artist_text}" if artist_text else query_text
        state.add_log(
            "metadata",
            f"Metadata search completed: {log_query}, offset={offset}, "
            f"{len(aggregated)} candidate group(s)",
        )
        return MetadataSearchResponse(
            query=query_text,
            artist=artist_text,
            candidates=aggregated,
            next_offset=next_offset,
            has_more=has_more,
        )

    @app.post("/api/search/by-metadata", response_model=MetadataSiteSearchResponse)
    async def search_by_metadata(
        payload: MetadataSiteSearchRequest,
    ) -> MetadataSiteSearchResponse:
        selected_ids = set(payload.site_ids)
        indexers = [
            indexer
            for indexer in state.indexers
            if not selected_ids or str(getattr(indexer.config, "site_id", "")) in selected_ids
        ]
        keywords = _metadata_search_keywords(payload.media)
        agent = await _search_agent_for(state, payload.media)
        if agent:
            task = MetadataSiteSearchTask(
                media=payload.media, keywords=keywords, total_sites=len(indexers)
            )
            await _run_metadata_site_search_stream(state, task, indexers, payload.limit, agent)
            return MetadataSiteSearchResponse(
                raw_count=task.raw_count, filtered_count=task.filtered_count,
                results=[SearchResultResponse.model_validate(row) for row in task.results],
            )
        exclude = await _get_exclude_keywords(state)
        minimum_seeders = await _get_minimum_seeders(state)
        for indexer in indexers:
            raw_results: list[SearchResult] = []
            for keyword in keywords:
                try:
                    _source, results = await _search_indexer(state, indexer, keyword, payload.limit)
                except Exception as exc:  # noqa: BLE001
                    state.add_log("search", f"Metadata site search failed: {exc}", "ERROR")
                    continue
                raw_results.extend(results)
            merged = _filter_by_minimum_seeders(
                _filter_by_exclude_keywords(_dedupe_results(raw_results), exclude),
                minimum_seeders,
            )
            filtered = await _filter_by_artist_with_aliases(state, merged, payload.media.artist)
            if filtered:
                ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)[
                    : payload.limit
                ]
                state.add_log(
                    "search",
                    f"Metadata site search completed: raw={len(merged)}, filtered={len(filtered)}",
                )
                return MetadataSiteSearchResponse(
                    raw_count=len(merged),
                    filtered_count=len(filtered),
                    results=[_search_result_response(item) for item in ranked],
                )
        state.add_log(
            "search",
            "Metadata site search completed: raw=0, filtered=0",
        )
        return MetadataSiteSearchResponse(
            raw_count=0,
            filtered_count=0,
            results=[],
        )

    @app.post("/api/search/by-metadata/stream/start")
    async def start_metadata_site_search_stream(
        payload: MetadataSiteSearchRequest,
    ) -> dict[str, Any]:
        agent = await _search_agent_for(state, payload.media)
        current = state.metadata_site_search_task
        worker = state.metadata_site_search_worker
        if current is not None and not current.done and worker is not None and not worker.done():
            raise HTTPException(status_code=409, detail="已有种子搜索任务正在执行。")

        selected_ids = set(payload.site_ids)
        indexers = [
            indexer
            for indexer in state.indexers
            if not selected_ids or str(getattr(indexer.config, "site_id", "")) in selected_ids
        ]
        keywords = _metadata_search_keywords(payload.media)
        task = MetadataSiteSearchTask(
            media=payload.media,
            keywords=keywords,
            total_sites=len(indexers),
        )
        task.stage = "搜索种子" if agent else ""
        state.metadata_site_search_task = task
        state.metadata_site_search_worker = asyncio.create_task(
            _run_metadata_site_search_stream(state, task, indexers, payload.limit, agent),
            name="musicpilot-metadata-site-search",
        )
        state.add_log(
            "search",
            f"Streaming metadata site search started: sites={len(indexers)}, "
            f"keywords={len(keywords)}",
        )
        return task.snapshot()

    @app.get("/api/search/by-metadata/stream/current")
    async def current_metadata_site_search_stream() -> StreamingResponse:
        async def events() -> AsyncIterator[str]:
            task = state.metadata_site_search_task
            if task is None:
                yield _sse("snapshot", {"done": True, "results": []})
                yield _sse("done", {"done": True, "results": []})
                return

            async for event, payload in task.events():
                yield _sse(event, payload)

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/api/search/stream")
    async def search_stream(
        query: str, limit: int = 20, artist: str | None = None,
    ) -> StreamingResponse:
        async def events() -> AsyncIterator[str]:
            if not state.indexers:
                state.add_log(
                    "search",
                    f"Search skipped: no indexer configured for {query}",
                    "WARNING",
                )
                yield _sse("done", {"count": 0})
                return

            media = MediaCandidateResponse(
                title=query, artist=artist, source="manual", external_id=""
            )
            agent = await _search_agent_for(state, media)
            if agent:
                task = MetadataSiteSearchTask(
                    media=media, keywords=_metadata_search_keywords(media),
                    total_sites=len(state.indexers),
                )
                task.stage = "搜索种子"
                worker = asyncio.create_task(
                    _run_metadata_site_search_stream(
                        state, task, list(state.indexers), limit, agent
                    )
                )
                try:
                    async for event, payload in task.events():
                        if event in {"snapshot", "progress"}:
                            yield _sse("progress", payload)
                        elif event == "site_done":
                            for item in payload["results"]:
                                yield _sse("result", item)
                        elif event == "done":
                            yield _sse("done", {**payload, "count": len(payload["results"])})
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
                return

            state.add_log("search", f"Search started: {query}")
            count = 0
            raw_results: list[SearchResult] = []
            for indexer in state.indexers:
                try:
                    _source, results = await _search_indexer(state, indexer, query, limit)
                except Exception as exc:  # noqa: BLE001
                    state.add_log("search", f"Indexer failed: {exc}", "ERROR")
                    yield _sse("error", {"source": "unknown", "message": str(exc)})
                    continue
                raw_results.extend(results)
                for result in results:
                    count += 1
                    yield _sse(
                        "result",
                        {
                            "title": result.title,
                            "download_url": result.download_url,
                            "source": result.source,
                            "seeders": result.seeders,
                            "leechers": result.leechers,
                            "size_bytes": result.size_bytes,
                            "details_url": result.details_url,
                            "subtitle": result.subtitle,
                            "published_at": result.published_at,
                            "promotion": result.promotion,
                            "metadata": result.metadata,
                        },
                    )
            deduped_raw_results = _dedupe_results(raw_results)
            state.add_log("search", f"Search completed: {query}, {count} result(s)")
            yield _sse(
                "done",
                {
                    "count": count,
                    "raw_count": len(deduped_raw_results),
                    "raw_results": [
                        _search_result_response(item).model_dump()
                        for item in deduped_raw_results
                    ],
                },
            )

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/api/search/torrent-files", response_model=list[TorrentFileResponse])
    async def search_torrent_files(payload: TorrentFileListRequest) -> list[TorrentFileResponse]:
        files = await _preview_torrent_files(state, payload)
        if not files:
            raise HTTPException(status_code=422, detail="种子中没有可读取的文件条目。")
        return files

    @app.post("/api/downloads", response_model=DownloadResponse, status_code=202)
    async def add_download(payload: DownloadRequest) -> DownloadResponse:
        return await _submit_download_request(state, payload)

    @app.get("/api/downloads", response_model=list[DownloadTaskResponse])
    async def downloads() -> list[DownloadTaskResponse]:
        tasks = await state.repository.list_download_tasks()
        retryable = await state.repository.retryable_torrent_ids()
        library_refresh_retryable = await state.repository.library_refresh_retryable_torrent_ids()
        return [
            _download_task_response(
                item,
                can_retry=item.id in retryable or item.id in library_refresh_retryable,
                retry_mode=(
                    "library_refresh"
                    if item.id in library_refresh_retryable
                    else ("ai_processing" if item.id in retryable else None)
                ),
            )
            for item in tasks
        ]

    @app.post(
        "/api/downloads/{task_id}/retry-processing",
        status_code=202, response_model=DownloadTaskResponse,
    )
    async def retry_download_processing(task_id: int) -> DownloadTaskResponse:
        if await state.repository.get_download_task(task_id) is None:
            raise HTTPException(status_code=404, detail="下载任务不存在。")
        library_refresh_retryable = (
            await state.repository.library_refresh_retryable_torrent_ids()
        )
        if task_id in library_refresh_retryable:
            record = await state.repository.retry_library_refresh(task_id)
            if record is None:
                raise HTTPException(status_code=409, detail="该任务当前状态不允许重试。")
            await _sync_playlist_tracks_for_download_task(state, record)
            await _enqueue_download_refresh_retry(state, record)
            return _download_task_response(
                record,
                can_retry=False,
                retry_mode=None,
            )
        config = scraping_config_from_payload(await state.repository.get_system_settings())
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先开启刮削。")
        try:
            record = await state.repository.retry_torrent_processing(
                task_id, ai_enabled=config.ai_enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if record is None:
            raise HTTPException(status_code=409, detail="仅整批 AI 刮削调用失败时可重试种子。")
        await _sync_playlist_tracks_for_download_task(state, record)
        await _schedule_ai_torrent(state, record)
        return _download_task_response(record, can_retry=False, retry_mode=None)

    @app.get("/api/downloads/{task_id}/items", response_model=list[DownloadTaskItemResponse])
    async def download_items(task_id: int) -> list[DownloadTaskItemResponse]:
        task = await state.repository.get_download_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Download task not found.")
        items = await state.repository.list_download_task_items(task_id)
        return [_download_task_item_response(item) for item in items]

    @app.delete("/api/downloads/{task_id}", status_code=204)
    async def delete_download(task_id: int, mode: DownloadDeleteMode = "record_only") -> None:
        task = await state.repository.get_download_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Download task not found.")
        if mode == "all":
            try:
                await _delete_task_torrent(state, task, delete_files=True)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=502,
                    detail=f"Download task external delete failed: {exc}",
                ) from exc
        await _mark_playlist_tracks_for_deleted_download_task(state, task_id)
        deleted = await state.repository.delete_download_task(task_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Download task not found.")

    @app.get("/api/indexers", response_model=list[IndexerResponse])
    async def indexers() -> list[IndexerResponse]:
        return [IndexerResponse(name=indexer.name) for indexer in state.indexers]

    @app.get("/api/sites", response_model=list[SiteResponse])
    async def sites() -> list[SiteResponse]:
        return [
            _site_response(site, _supported_indexer_or_422(state, site.base_url))
            for site in await state.repository.list_indexer_sites()
        ]

    @app.post("/api/sites/test", response_model=TestResponse)
    async def test_site(payload: SiteCreateRequest) -> TestResponse:
        payload = _normalize_site_request_or_422(payload)
        entry = _supported_indexer_or_422(state, payload.base_url)
        _validate_site_credentials(payload, entry)
        proxy_url = None
        if payload.use_proxy:
            system_settings = await state.repository.get_system_settings()
            proxy_url = _proxy_url(system_settings)
        test_site_payload = payload.model_dump()
        test_site_payload["enabled"] = True
        crawlers = build_indexers(
            [test_site_payload],
            state.parser_catalog,
            proxy_url=proxy_url,
        )
        if not crawlers:
            raise HTTPException(status_code=422, detail="无法构建当前站点适配器。")
        crawler = crawlers[0]
        result = await crawler.test_auth()
        return TestResponse(ok=result.ok, message=result.message)

    @app.post("/api/sites", response_model=SiteResponse, status_code=201)
    async def create_site(payload: SiteCreateRequest) -> SiteResponse:
        payload = _normalize_site_request_or_422(payload)
        entry = _supported_indexer_or_422(state, payload.base_url)
        _validate_site_credentials(payload, entry)
        try:
            site = await state.repository.create_indexer_site(**payload.model_dump())
        except IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Site already exists.") from exc
        await state.reload_indexers()
        return _site_response(site, entry)

    @app.put("/api/sites/priorities", response_model=list[SiteResponse])
    async def reorder_sites(payload: SitePriorityUpdateRequest) -> list[SiteResponse]:
        try:
            sites = await state.repository.reorder_indexer_sites(payload.site_ids)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await state.reload_indexers()
        return [
            _site_response(site, _supported_indexer_or_422(state, site.base_url))
            for site in sites
        ]

    @app.put("/api/sites/{site_id}", response_model=SiteResponse)
    async def update_site(site_id: str, payload: SiteCreateRequest) -> SiteResponse:
        payload = _normalize_site_request_or_422(payload)
        entry = _supported_indexer_or_422(state, payload.base_url)
        _validate_site_credentials(payload, entry)
        try:
            site = await state.repository.update_indexer_site(site_id, **payload.model_dump())
        except IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Site already exists.") from exc
        if site is None:
            raise HTTPException(status_code=404, detail="Site not found.")
        await state.reload_indexers()
        return _site_response(site, entry)

    @app.delete("/api/sites/{site_id}", status_code=204)
    async def delete_site(site_id: str) -> None:
        deleted = await state.repository.delete_indexer_site(site_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Site not found.")
        await state.reload_indexers()

    @app.get("/api/settings/downloaders", response_model=list[DownloaderResponse])
    async def downloaders() -> list[DownloaderResponse]:
        return [_downloader_response(item) for item in await state.repository.list_downloaders()]

    @app.post("/api/settings/downloaders", response_model=DownloaderResponse, status_code=201)
    async def create_downloader(payload: DownloaderCreateRequest) -> DownloaderResponse:
        _validate_downloader_paths(payload)
        if payload.type == "qbittorrent" and not payload.password:
            raise HTTPException(status_code=422, detail="Password is required.")
        downloader = await state.repository.upsert_downloader(payload=_downloader_payload(payload))
        await state.reload_downloader()
        return _downloader_response(downloader)

    @app.put("/api/settings/downloaders/{downloader_id}", response_model=DownloaderResponse)
    async def update_downloader(
        downloader_id: str,
        payload: DownloaderCreateRequest,
    ) -> DownloaderResponse:
        if await state.repository.get_downloader(downloader_id) is None:
            raise HTTPException(status_code=404, detail="Downloader not found.")
        _validate_downloader_paths(payload)
        downloader = await state.repository.upsert_downloader(
            downloader_id=downloader_id,
            payload=_downloader_payload(payload),
        )
        await state.reload_downloader()
        return _downloader_response(downloader)

    @app.delete("/api/settings/downloaders/{downloader_id}", status_code=204)
    async def delete_downloader(downloader_id: str) -> None:
        deleted = await state.repository.delete_downloader(downloader_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Downloader not found.")
        await state.reload_downloader()

    @app.post("/api/settings/downloaders/test", response_model=TestResponse)
    async def test_downloader(payload: DownloaderCreateRequest) -> TestResponse:
        path_error = _downloader_path_error(payload)
        if path_error is not None:
            return TestResponse(ok=False, message=path_error)
        password = payload.password
        if not password and payload.id:
            existing = await state.repository.get_downloader(payload.id)
            password = existing.password if existing else ""
        if payload.type == "qbittorrent" and not password:
            return TestResponse(ok=False, message="下载器密码不能为空。")
        client_type = TransmissionClient if payload.type == "transmission" else QBittorrentClient
        client = client_type(
            payload.base_url,
            username=payload.username,
            password=password,
            download_path=payload.download_path.strip(),
        )
        try:
            await client.test_connection()
        except Exception as exc:  # noqa: BLE001
            return TestResponse(ok=False, message=f"下载器连接失败：{exc}")
        finally:
            await client.close()
        return TestResponse(ok=True, message=f"{payload.name} 连接成功")

    @app.get("/api/settings/system", response_model=SystemSettingsResponse)
    async def system_settings() -> SystemSettingsResponse:
        return _system_settings_response(await state.repository.get_system_settings())

    ai_settings_lock = asyncio.Lock()

    @app.get("/api/settings/ai", response_model=AiSettings)
    async def ai_settings() -> AiSettings:
        saved = await state.repository.get_system_settings()
        return _masked_ai_settings(AiSettings.model_validate(saved.get("ai", {})))

    async def resolve_ai_settings(payload: AiSettings, *, testing: bool) -> AiRuntimeSettings:
        saved = await state.repository.get_system_settings()
        previous = AiSettings.model_validate(saved.get("ai", {}))
        updates = {
            key: getattr(previous, key)
            for key in ("max_concurrency", "use_proxy")
            if key not in payload.model_fields_set
        }
        if payload.api_key == SYSTEM_SECRET_MASK:
            if previous.api_key and payload.base_url.rstrip("/") != previous.base_url.rstrip("/"):
                raise HTTPException(422, detail="更改 API 地址后，请重新输入 API Key。")
            updates["api_key"] = previous.api_key
        payload = payload.model_copy(update=updates)
        if payload.base_url:
            try:
                url = httpx.URL(payload.base_url)
            except httpx.InvalidURL:
                url = None
            if not url or url.scheme not in {"https", "http"} or not url.host or url.userinfo:
                raise HTTPException(422, detail="请填写有效的 HTTP 或 HTTPS API 地址。")
        if (testing or payload.enabled) and not (
            payload.base_url and payload.model and payload.api_key
        ):
            raise HTTPException(422, detail="请填写 API 地址、模型名称和 API Key。")
        runtime = AiRuntimeSettings.from_system(saved, payload)
        if testing or payload.enabled:
            try:
                validate_ai_proxy(runtime)
            except ValueError as exc:
                raise HTTPException(422, detail=str(exc)) from None
        return runtime

    @app.post("/api/settings/ai/test", response_model=TestResponse)
    async def test_ai_settings(payload: AiSettings) -> TestResponse:
        runtime = await resolve_ai_settings(payload, testing=True)
        try:
            await check_ai_connection(runtime, state.ai_request_queue)
        except ValueError as exc:
            return TestResponse(ok=False, message=str(exc))
        return TestResponse(ok=True, message="AI 连接成功，模型支持工具调用。")

    @app.put("/api/settings/ai", response_model=AiSettings)
    async def save_ai_settings(payload: AiSettings) -> AiSettings:
        async with ai_settings_lock:
            payload = await resolve_ai_settings(payload, testing=False)
            await state.repository.save_ai_settings(payload.model_dump())
            state.ai_request_queue.set_limit(payload.max_concurrency)
            return _masked_ai_settings(payload)

    @app.patch("/api/settings/ai/features", response_model=AiFeatureSettings)
    async def save_ai_features(payload: AiFeatureSettings) -> AiFeatureSettings:
        await state.repository.update_system_settings(
            {"scraping": {"ai_enabled": payload.scraping},
             "search": {"ai_enabled": payload.search}},
            merge_sections=True,
        )
        return payload

    @app.get(
        "/api/settings/directory-monitor/status",
        response_model=DirectoryMonitorStatusResponse,
    )
    async def directory_monitor_status() -> DirectoryMonitorStatusResponse:
        return DirectoryMonitorStatusResponse(**state.directory_monitor_status)

    @app.post(
        "/api/settings/directory-monitor/retry-native",
        response_model=DirectoryMonitorStatusResponse,
    )
    async def retry_native_directory_monitor() -> DirectoryMonitorStatusResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if (
            not config.enabled
            or config.auto_organize != "directory"
            or config.source_directory is None
        ):
            raise HTTPException(status_code=409, detail="目录监听尚未启用。")
        previous_status = dict(state.directory_monitor_status)
        if config.directory_monitor_mode == "native":
            state._set_directory_monitor_status(
                state="probing",
                mode="native",
                source_directory=config.source_directory,
                poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                message="正在重新检测原生目录监听。",
            )
        try:
            await probe_native_directory(config.source_directory)
        except DirectoryMonitorProbeError as exc:
            if config.directory_monitor_mode == "polling":
                state.directory_monitor_status = previous_status
            else:
                await state._fail_directory_monitor(
                    mode="native",
                    source_directory=config.source_directory,
                    poll_interval_seconds=config.directory_monitor_poll_interval_seconds,
                    message="原生目录监听仍不可用。",
                    detail=str(exc),
                    notify=False,
                )
            raise HTTPException(
                status_code=409 if exc.polling_available else 422,
                detail={
                    "code": "directory_monitor_native_unavailable",
                    "message": str(exc),
                    "polling_available": exc.polling_available,
                },
            ) from exc
        if config.directory_monitor_mode != "native":
            scraping_payload = dict(settings_payload.get("scraping") or {})
            scraping_payload["directory_monitor_mode"] = "native"
            settings_payload["scraping"] = scraping_payload
            await state.repository.update_system_settings(settings_payload)
        restored = await state.reload_directory_monitor(probe_native=False)
        if not restored:
            raise HTTPException(status_code=409, detail="原生目录监听恢复失败。")
        return DirectoryMonitorStatusResponse(**state.directory_monitor_status)

    @app.put("/api/settings/system", response_model=SystemSettingsResponse)
    async def update_system_settings(
        payload: SystemSettingsRequest,
    ) -> SystemSettingsResponse:
        return await _save_system_settings(payload)

    @app.post("/api/settings/system", response_model=SystemSettingsResponse)
    async def save_system_settings(
        payload: SystemSettingsRequest,
    ) -> SystemSettingsResponse:
        return await _save_system_settings(payload)

    async def _save_system_settings(
        payload: SystemSettingsRequest,
    ) -> SystemSettingsResponse:
        previous_settings = await state.repository.get_system_settings()
        previous_scraping_config = scraping_config_from_payload(previous_settings)
        requested_payload = payload.model_dump()
        if "ai_enabled" not in payload.search.model_fields_set:
            requested_payload["search"]["ai_enabled"] = bool(
                (previous_settings.get("search") or {}).get("ai_enabled")
            )
        previous_discovery = previous_settings.get("discovery")
        requested_discovery = requested_payload.get("discovery")
        previous_lastfm_api_key = (
            str(previous_discovery.get("lastfm_api_key") or "")
            if isinstance(previous_discovery, dict)
            else ""
        )
        if requested_discovery is None:
            requested_payload["discovery"] = (
                copy.deepcopy(previous_discovery)
                if isinstance(previous_discovery, dict)
                else {}
            )
        elif isinstance(requested_discovery, dict):
            requested_lastfm_api_key = str(requested_discovery.get("lastfm_api_key") or "")
            if requested_lastfm_api_key == SYSTEM_SECRET_MASK:
                requested_discovery["lastfm_api_key"] = previous_lastfm_api_key
            else:
                requested_discovery["lastfm_api_key"] = requested_lastfm_api_key.strip()
        requested_scraping_config = scraping_config_from_payload(requested_payload)
        previous_version_control = previous_scraping_config.track_version_control
        previous_monitor_config = (
            previous_scraping_config.enabled,
            previous_scraping_config.auto_organize,
            normalize_storage_path(previous_scraping_config.source_directory),
            previous_scraping_config.directory_monitor_mode,
            (
                previous_scraping_config.directory_monitor_poll_interval_seconds
                if previous_scraping_config.directory_monitor_mode == "polling"
                else None
            ),
        )
        requested_monitor_config = (
            requested_scraping_config.enabled,
            requested_scraping_config.auto_organize,
            normalize_storage_path(requested_scraping_config.source_directory),
            requested_scraping_config.directory_monitor_mode,
            (
                requested_scraping_config.directory_monitor_poll_interval_seconds
                if requested_scraping_config.directory_monitor_mode == "polling"
                else None
            ),
        )
        native_probe_completed = False
        if (
            requested_scraping_config.enabled
            and requested_scraping_config.auto_organize == "directory"
            and requested_scraping_config.directory_monitor_mode == "native"
            and requested_monitor_config != previous_monitor_config
        ):
            if requested_scraping_config.source_directory is None:
                raise HTTPException(status_code=422, detail="请先配置刮削源文件目录。")
            try:
                await probe_native_directory(requested_scraping_config.source_directory)
            except DirectoryMonitorProbeError as exc:
                raise HTTPException(
                    status_code=409 if exc.polling_available else 422,
                    detail={
                        "code": "directory_monitor_native_unavailable",
                        "message": str(exc),
                        "source_directory": str(requested_scraping_config.source_directory),
                        "polling_available": exc.polling_available,
                    },
                ) from exc
            native_probe_completed = True
        settings_payload = await state.repository.update_system_settings(requested_payload)
        current_discovery = settings_payload.get("discovery")
        current_lastfm_api_key = (
            str(current_discovery.get("lastfm_api_key") or "")
            if isinstance(current_discovery, dict)
            else ""
        )
        if previous_lastfm_api_key != current_lastfm_api_key:
            await state.lastfm_discovery_service.clear()
        await state.reload_bots()
        await state.reload_notifiers()
        current_scraping_config = scraping_config_from_payload(settings_payload)
        await state.directory_library_notifications.set_delay(
            current_scraping_config.directory_monitor_notification_delay_seconds
        )
        current_version_control = current_scraping_config.track_version_control
        current_monitor_config = (
            current_scraping_config.enabled,
            current_scraping_config.auto_organize,
            normalize_storage_path(current_scraping_config.source_directory),
            current_scraping_config.directory_monitor_mode,
            (
                current_scraping_config.directory_monitor_poll_interval_seconds
                if current_scraping_config.directory_monitor_mode == "polling"
                else None
            ),
        )
        monitor_should_reload = previous_monitor_config != current_monitor_config or (
            current_scraping_config.enabled
            and current_scraping_config.auto_organize == "directory"
            and state.directory_monitor_status.get("state") == "failed"
        )
        monitor_start_failure: dict[str, object] | None = None
        if monitor_should_reload:
            monitor_started = await state.reload_directory_monitor(
                probe_native=not native_probe_completed
            )
            if not monitor_started:
                monitor_status = state.directory_monitor_status
                monitor_start_failure = {
                    "code": "directory_monitor_start_failed",
                    "message": "系统设置已保存，但目录监听启动失败。",
                    "source_directory": str(current_scraping_config.source_directory or ""),
                    "mode": current_scraping_config.directory_monitor_mode,
                    "reason": " ".join(
                        str(monitor_status.get(key) or "")
                        for key in ("message", "detail")
                    ).strip(),
                }
        if previous_version_control != current_version_control:
            try:
                updated = await _refresh_playlist_library_matches(
                    state,
                    track_version_control=current_version_control,
                )
                state.add_log(
                    "playlist",
                    "Playlist library matches refreshed after track version control change: "
                    f"enabled={current_version_control}, updated={updated}",
                )
            except Exception as exc:  # noqa: BLE001
                state.add_log(
                    "playlist",
                    "Playlist library match refresh after track version control change failed: "
                    f"{exc}",
                    "WARNING",
                )
        state.add_log("settings", "System settings saved")
        if monitor_start_failure is not None:
            raise HTTPException(status_code=409, detail=monitor_start_failure)
        return _system_settings_response(settings_payload)

    @app.get("/api/settings/database/export")
    async def export_database() -> StreamingResponse:
        filename = f"musicpilot-database-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.zip"
        fd, path_name = tempfile.mkstemp(prefix="musicpilot-database-", suffix=".zip")
        os.close(fd)
        export_path = Path(path_name)
        try:
            await DatabaseMigrationService(state.database).export_zip_to_path(export_path)
        except Exception:
            with contextlib.suppress(FileNotFoundError):
                await asyncio.to_thread(export_path.unlink)
            raise
        return StreamingResponse(
            _stream_temporary_file(export_path),
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            },
        )

    @app.post("/api/settings/database/import")
    async def import_database(request: Request) -> dict[str, Any]:
        content = await request.body()
        if not content:
            raise HTTPException(status_code=422, detail="导入文件不能为空。")
        await state.task_manager.stop()
        try:
            counts = await DatabaseMigrationService(state.database).import_zip(content)
            await state.reload_indexers()
            await state.reload_downloader()
            await state.reload_bots()
            await state.reload_notifiers()
            state.add_log("settings", "Database imported")
        except DatabaseMigrationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            state.task_manager.start()
        return {"status": "ok", "tables": counts}

    @app.get("/api/settings/media-servers", response_model=list[MediaServerResponse])
    async def media_servers() -> list[MediaServerResponse]:
        return [
            _media_server_response(item) for item in await state.repository.list_media_servers()
        ]

    @app.post("/api/settings/media-servers", response_model=MediaServerResponse, status_code=201)
    async def create_media_server(payload: MediaServerCreateRequest) -> MediaServerResponse:
        _validate_media_server_address(payload)
        server = await state.repository.upsert_media_server(
            payload=_media_server_payload(payload)
        )
        return _media_server_response(server)

    @app.put("/api/settings/media-servers/{server_id}", response_model=MediaServerResponse)
    async def update_media_server(
        server_id: str,
        payload: MediaServerCreateRequest,
    ) -> MediaServerResponse:
        _validate_media_server_address(payload)
        server = await state.repository.upsert_media_server(
            server_id=server_id,
            payload=_media_server_payload(payload),
        )
        return _media_server_response(server)

    @app.delete("/api/settings/media-servers/{server_id}", status_code=204)
    async def delete_media_server(server_id: str) -> None:
        deleted = await state.repository.delete_media_server(server_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Media server not found.")

    @app.post("/api/settings/media-servers/test", response_model=TestResponse)
    async def test_media_server(payload: MediaServerCreateRequest) -> TestResponse:
        address_error = _media_server_address_error(payload)
        if address_error is not None:
            return TestResponse(ok=False, message=address_error)
        password = payload.password
        if not password and payload.id:
            existing = await state.repository.get_media_server(payload.id)
            password = existing.password if existing else ""
        try:
            client = build_media_server_client(
                payload.model_copy(
                    update={"base_url": payload.base_url.strip(), "password": password}
                )
            )
            await client.ping()
        except Exception as exc:  # noqa: BLE001
            return TestResponse(ok=False, message=f"媒体服务器连接失败：{exc}")
        return TestResponse(ok=True, message="媒体服务器连接成功")

    @app.get("/api/settings/notifiers", response_model=list[NotifierResponse])
    async def notifiers() -> list[NotifierResponse]:
        return [_notifier_response(item) for item in await state.repository.list_notifiers()]

    @app.post("/api/settings/notifiers", response_model=NotifierResponse, status_code=201)
    async def create_notifier(payload: NotifierCreateRequest) -> NotifierResponse:
        if not payload.bot_token:
            raise HTTPException(status_code=422, detail="Bot token is required.")
        notifier = await state.repository.upsert_notifier(payload=payload.model_dump())
        await state.reload_bots()
        await state.reload_notifiers()
        return _notifier_response(notifier)

    @app.put("/api/settings/notifiers/{notifier_id}", response_model=NotifierResponse)
    async def update_notifier(
        notifier_id: str,
        payload: NotifierCreateRequest,
    ) -> NotifierResponse:
        if await state.repository.get_notifier(notifier_id) is None:
            raise HTTPException(status_code=404, detail="Notifier not found.")
        notifier = await state.repository.upsert_notifier(
            notifier_id=notifier_id,
            payload=payload.model_dump(),
        )
        await state.reload_bots()
        await state.reload_notifiers()
        return _notifier_response(notifier)

    @app.delete("/api/settings/notifiers/{notifier_id}", status_code=204)
    async def delete_notifier(notifier_id: str) -> None:
        deleted = await state.repository.delete_notifier(notifier_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Notifier not found.")
        await state.reload_bots()
        await state.reload_notifiers()

    @app.post("/api/settings/notifiers/test", response_model=TestResponse)
    async def test_notifier(payload: NotifierCreateRequest) -> TestResponse:
        bot_token = payload.bot_token
        if not bot_token and payload.id:
            existing = await state.repository.get_notifier(payload.id)
            bot_token = existing.bot_token if existing else ""
        if not bot_token:
            return TestResponse(ok=False, message="Telegram Bot Token 不能为空。")
        proxy = (
            _proxy_url(await state.repository.get_system_settings()) if payload.use_proxy else None
        )
        if payload.use_proxy and proxy is None:
            return TestResponse(ok=False, message="已开启代理，但系统代理地址未配置。")
        state.add_log(
            "notify",
            f"Telegram notifier test started: {payload.name}, proxy={'on' if proxy else 'off'}",
        )
        try:
            async with httpx.AsyncClient(timeout=20, proxy=proxy) as client:
                response = await client.get(f"https://api.telegram.org/bot{bot_token}/getMe")
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            message = f"Telegram Bot 测试超时：{exc or '请求超过 20 秒未返回'}"
            state.add_log("notify", message, "ERROR")
            return TestResponse(ok=False, message=message)
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:300]
            message = f"Telegram Bot 测试失败：HTTP {exc.response.status_code} {body}"
            state.add_log("notify", message, "ERROR")
            return TestResponse(ok=False, message=message)
        except httpx.RequestError as exc:
            message = f"Telegram Bot 连接失败：{exc.__class__.__name__}: {exc}"
            state.add_log("notify", message, "ERROR")
            return TestResponse(ok=False, message=message)
        except Exception as exc:  # noqa: BLE001
            message = f"Telegram Bot 测试失败：{exc.__class__.__name__}: {exc}"
            state.add_log("notify", message, "ERROR")
            return TestResponse(ok=False, message=message)

        if not data.get("ok"):
            message = str(data.get("description", "Bot 不可用"))
            state.add_log("notify", f"Telegram notifier test failed: {message}", "ERROR")
            return TestResponse(ok=False, message=message)
        username = data.get("result", {}).get("username", "")
        state.add_log("notify", f"Telegram notifier test succeeded: {username}")
        return TestResponse(ok=True, message=f"Telegram Bot 可用：{username}")

    @app.get("/api/music-platforms", response_model=list[MusicPlatformResponse])
    async def music_platforms() -> list[MusicPlatformResponse]:
        rows = await state.repository.list_music_platform_connections()
        return [_music_platform_response(item) for item in rows if item.platform != "url_import"]

    @app.post(
        "/api/music-platforms/connect/start",
        response_model=MusicPlatformConnectResponse,
        status_code=201,
    )
    async def start_music_platform_connect(
        payload: MusicPlatformConnectRequest,
    ) -> MusicPlatformConnectResponse:
        connection = await state.repository.create_music_platform_connection(
            platform=payload.platform,
            client_id=payload.client_id.strip(),
            client_secret=payload.client_secret.strip(),
            redirect_uri=payload.redirect_uri.strip(),
            scopes=list(SPOTIFY_PLAYLIST_SCOPES),
        )
        oauth_state = token_urlsafe(24)
        AppState._prune_expired(state.oauth_states, state._oauth_state_ttl, 600)
        state.oauth_states[oauth_state] = connection.id
        state._oauth_state_ttl[oauth_state] = time.time()
        authorization_url = state.spotify.authorization_url(
            client_id=connection.client_id,
            redirect_uri=connection.redirect_uri,
            state=oauth_state,
            scopes=SPOTIFY_PLAYLIST_SCOPES,
        )
        return MusicPlatformConnectResponse(
            connection_id=connection.id,
            authorization_url=authorization_url,
        )

    @app.post(
        "/api/music-platforms/{connection_id}/reauthorize/start",
        response_model=MusicPlatformConnectResponse,
    )
    async def start_music_platform_reauthorize(
        connection_id: str,
    ) -> MusicPlatformConnectResponse:
        connection = await state.repository.get_music_platform_connection(connection_id)
        if connection is None:
            raise HTTPException(status_code=404, detail="Music platform connection not found.")
        if connection.platform != "spotify":
            raise HTTPException(status_code=422, detail="Unsupported music platform.")
        oauth_state = token_urlsafe(24)
        AppState._prune_expired(state.oauth_states, state._oauth_state_ttl, 600)
        state.oauth_states[oauth_state] = connection.id
        state._oauth_state_ttl[oauth_state] = time.time()
        authorization_url = state.spotify.authorization_url(
            client_id=connection.client_id,
            redirect_uri=connection.redirect_uri,
            state=oauth_state,
            scopes=_spotify_authorization_scopes(connection),
        )
        return MusicPlatformConnectResponse(
            connection_id=connection.id,
            authorization_url=authorization_url,
        )

    @app.get("/api/integrations/spotify/callback", response_class=HTMLResponse)
    async def spotify_callback(
        code: str | None = None,
        oauth_state: str | None = Query(default=None, alias="state"),
        error: str | None = None,
    ) -> HTMLResponse:
        if error:
            return _oauth_html("Spotify authorization failed", error, status_code=400)
        if not code or not oauth_state:
            return _oauth_html(
                "Spotify authorization failed",
                "Missing callback parameters.",
                status_code=400,
            )
        connection_id = state.oauth_states.pop(oauth_state, None)
        state._oauth_state_ttl.pop(oauth_state, None)
        if connection_id is None:
            return _oauth_html(
                "Spotify authorization failed",
                "Authorization state expired.",
                status_code=400,
            )
        connection = await state.repository.get_music_platform_connection(connection_id)
        if connection is None:
            return _oauth_html(
                "Spotify authorization failed",
                "Music platform connection not found.",
                status_code=404,
            )
        try:
            token_payload = await state.spotify.exchange_code(
                client_id=connection.client_id,
                client_secret=connection.client_secret,
                redirect_uri=connection.redirect_uri,
                code=code,
            )
            access_token = str(token_payload.get("access_token") or "")
            if not access_token:
                raise RuntimeError("Spotify did not return an access token.")
            refresh_token = str(
                token_payload.get("refresh_token") or connection.refresh_token or ""
            )
            profile: dict[str, Any] = {}
            profile_warning: str | None = None
            try:
                profile = await state.spotify.profile(access_token)
            except Exception as exc:  # noqa: BLE001
                profile_warning = str(exc)
                state.add_log(
                    "playlist",
                    f"Spotify profile lookup skipped for {connection.id}: {exc}",
                    "WARNING",
                )
            display_name = str(
                profile.get("display_name")
                or profile.get("id")
                or connection.display_name
                or "Spotify"
            )
            updated = await state.repository.update_music_platform_connection(
                connection.id,
                display_name=display_name,
                external_user_id=_optional_string(profile.get("id")),
                access_token=access_token,
                refresh_token=refresh_token or None,
                scopes=str(token_payload.get("scope") or " ".join(SPOTIFY_PLAYLIST_SCOPES)).split(),
                status="connected",
                access_token_expires_at=token_expiry(token_payload.get("expires_in")),
                refresh_token_expires_at=refresh_token_expiry(),
                last_error=profile_warning,
                payload={"profile": profile, "profile_warning": profile_warning},
            )
            if updated is None:
                raise RuntimeError("Music platform connection disappeared.")
        except Exception as exc:  # noqa: BLE001
            await state.repository.update_music_platform_connection(
                connection.id,
                status="failed",
                last_error=str(exc),
            )
            return _oauth_html("Spotify authorization failed", str(exc), status_code=502)
        return _oauth_html(
            "Spotify connected",
            "You can close this window and return to MusicPilot.",
        )

    @app.delete("/api/music-platforms/{connection_id}", status_code=204)
    async def delete_music_platform(connection_id: str) -> None:
        deleted = await state.repository.delete_music_platform_connection(connection_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Music platform connection not found.")

    @app.get("/api/playlists", response_model=list[PlaylistResponse])
    async def playlists() -> list[PlaylistResponse]:
        rows = await state.repository.list_playlists()
        return [await _playlist_response(state, item) for item in rows]

    @app.get("/api/playlists/available", response_model=list[PlaylistAvailableResponse])
    async def available_playlists(connection_id: str) -> list[PlaylistAvailableResponse]:
        connection = await _connected_music_platform_or_404(state, connection_id)
        access_token = await _spotify_access_token(state, connection)
        try:
            items = await state.spotify.playlists(access_token)
        except SpotifyAPIError as exc:
            await _mark_spotify_connection_error(state, connection.id, exc)
            raise _spotify_http_exception(exc) from exc
        await state.repository.update_music_platform_connection(
            connection.id,
            last_synced_at=datetime.now(UTC),
            last_error=None,
        )
        return [_spotify_playlist_response(item) for item in items]

    @app.post("/api/playlists/import", response_model=PlaylistImportResponse, status_code=201)
    async def import_playlists(payload: PlaylistImportRequest) -> PlaylistImportResponse:
        connection = await _connected_music_platform_or_404(state, payload.connection_id)
        access_token = await _spotify_access_token(state, connection)
        selected_ids = set(payload.external_ids)
        try:
            available = await state.spotify.playlists(access_token)
        except SpotifyAPIError as exc:
            await _mark_spotify_connection_error(state, connection.id, exc)
            raise _spotify_http_exception(exc) from exc
        by_id = {str(item.get("id") or ""): item for item in available if item.get("id")}
        imported: list[PlaylistResponse] = []
        for external_id in payload.external_ids:
            item = by_id.get(external_id)
            if item is None:
                continue
            playlist = await _import_spotify_playlist(state, connection, access_token, item)
            imported.append(await _playlist_response(state, playlist))
        if len(imported) != len(selected_ids):
            state.add_log(
                "playlist",
                "Some Spotify playlists were not found during import: "
                f"requested={len(selected_ids)}, imported={len(imported)}",
                "WARNING",
            )
        return PlaylistImportResponse(playlists=imported)

    @app.post(
        "/api/playlists/parse-url",
        response_model=list[PlaylistImportUrlPreviewResponse],
    )
    async def parse_playlist_url(
        payload: PlaylistImportUrlPreviewRequest,
    ) -> list[PlaylistImportUrlPreviewResponse]:
        settings_payload = await state.repository.get_system_settings()
        try:
            parsed = await state.public_playlist_importer.parse(
                payload.url,
                proxy_url=_proxy_url(settings_payload),
            )
        except UnsupportedPublicPlaylistURL as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except PublicPlaylistParseError as exc:
            raise HTTPException(status_code=502, detail=f"歌单解析失败：{exc}") from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"歌单页面请求失败：{exc}") from exc
        import_token = token_urlsafe(24)
        AppState._prune_expired(state.playlist_import_previews, state._preview_ttl, 1800)
        state.playlist_import_previews[import_token] = parsed
        state._preview_ttl[import_token] = time.time()
        return [_playlist_url_preview_response(import_token, parsed)]

    @app.post("/api/playlists/import-url", response_model=PlaylistImportResponse, status_code=201)
    async def import_playlist_url(payload: PlaylistImportUrlRequest) -> PlaylistImportResponse:
        import_token = payload.import_token.strip()
        parsed = state.playlist_import_previews.pop(import_token, None) if import_token else None
        if parsed is not None:
            state._preview_ttl.pop(import_token, None)
        if parsed is None:
            url = payload.url.strip()
            if not url:
                raise HTTPException(status_code=409, detail="请先解析歌单链接。")
            settings_payload = await state.repository.get_system_settings()
            try:
                parsed = await state.public_playlist_importer.parse(
                    url,
                    proxy_url=_proxy_url(settings_payload),
                )
            except UnsupportedPublicPlaylistURL as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except PublicPlaylistParseError as exc:
                raise HTTPException(status_code=502, detail=f"歌单解析失败：{exc}") from exc
            except httpx.HTTPError as exc:
                raise HTTPException(status_code=502, detail=f"歌单页面请求失败：{exc}") from exc
        playlist = await _import_public_playlist(state, parsed)
        return PlaylistImportResponse(playlists=[await _playlist_response(state, playlist)])

    @app.get("/api/playlists/{playlist_id}/tracks", response_model=PlaylistTrackPageResponse)
    async def playlist_tracks(
        playlist_id: int,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        title: str | None = Query(default=None),
        artist: str | None = Query(default=None),
        download_status: str | None = Query(default=None),
        exists_in_library: bool | None = Query(default=None),
        track_id: int | None = Query(default=None, ge=1),
    ) -> PlaylistTrackPageResponse:
        request_started_at = time.perf_counter()
        playlist_started_at = time.perf_counter()
        playlist = await state.repository.get_playlist(playlist_id)
        playlist_elapsed_ms = _elapsed_ms(playlist_started_at)
        if playlist is None:
            raise HTTPException(status_code=404, detail="Playlist not found.")
        tracks_started_at = time.perf_counter()
        tracks, total = await state.repository.list_playlist_tracks_page(
            playlist_id,
            offset=_page_offset(page, page_size),
            limit=page_size,
            title=_optional_string(title),
            artist=_optional_string(artist),
            download_status=_optional_string(download_status),
            exists_in_library=exists_in_library,
            track_id=track_id,
        )
        tracks_elapsed_ms = _elapsed_ms(tracks_started_at)
        elapsed_ms = _elapsed_ms(request_started_at)
        if elapsed_ms >= SLOW_API_OPERATION_SECONDS * 1000:
            logger.warning(
                "Slow playlist tracks request: playlist_id=%s page=%s page_size=%s "
                "total=%s rows=%s elapsed_ms=%.1f get_playlist_ms=%.1f "
                "list_tracks_ms=%.1f title_filter=%s artist_filter=%s "
                "download_status=%r exists_in_library=%r",
                playlist_id,
                page,
                page_size,
                total,
                len(tracks),
                elapsed_ms,
                playlist_elapsed_ms,
                tracks_elapsed_ms,
                bool(_optional_string(title)),
                bool(_optional_string(artist)),
                _optional_string(download_status),
                exists_in_library,
            )
        return PlaylistTrackPageResponse(
            items=[_playlist_track_response(item) for item in tracks],
            total=total,
            page=page,
            page_size=page_size,
        )

    @app.post("/api/playlists/{playlist_id}/tracks", response_model=PlaylistTrackAddResponse)
    async def add_playlist_track(
        playlist_id: int,
        payload: PlaylistLibraryTrackAddRequest | PlaylistNetworkTrackAddRequest,
    ) -> PlaylistTrackAddResponse:
        if isinstance(payload, PlaylistLibraryTrackAddRequest):
            external_id = payload.library_track_id
            async with state.playlist_track_append_lock:
                library_track = await state.repository.get_music_library_track(external_id)
                if library_track is None:
                    raise HTTPException(status_code=404, detail="音乐库歌曲不存在。")
                result = await state.repository.append_playlist_track(
                    PlaylistTrack(
                        playlist_id=playlist_id,
                        source_key=f"library:{external_id}",
                        external_id=external_id,
                        original_title=library_track.title,
                        title=library_track.title,
                        artist=library_track.artist,
                        album=library_track.album,
                        duration=library_track.duration,
                        exists_in_library=True,
                        matched_library_track_id=library_track.id,
                        download_status="existing",
                        last_checked_at=datetime.now(UTC),
                    )
                )
        else:
            title = payload.title.strip()
            provider = payload.provider.strip().casefold()
            external_id = payload.external_id.strip()
            if not title or not provider or not external_id:
                raise HTTPException(status_code=422, detail="网络歌曲缺少歌名或来源。")
            artist = _optional_string(payload.artist)
            album = _optional_string(payload.album)
            async with state.playlist_track_append_lock:
                match = await _find_playlist_track_library_match(state, title, artist, album)
                result = await state.repository.append_playlist_track(
                    PlaylistTrack(
                        playlist_id=playlist_id,
                        source_key=f"network:{provider}:{external_id}",
                        external_id=external_id,
                        original_title=title,
                        title=title,
                        artist=artist,
                        album=album,
                        cover_url=_optional_string(payload.cover_url),
                        exists_in_library=match is not None,
                        matched_library_track_id=match.id if match is not None else None,
                        download_status="existing" if match is not None else "pending",
                        last_checked_at=datetime.now(UTC),
                        raw_payload={"provider": provider},
                    ),
                    provider=provider,
                )
        if result is None:
            raise HTTPException(status_code=404, detail="歌单不存在。")
        track, added = result
        if added and track.exists_in_library:
            await _trigger_playlist_library_auto_sync(state, playlist_id)
        return PlaylistTrackAddResponse(track=_playlist_track_response(track), added=added)

    @app.patch(
        "/api/playlists/{playlist_id}/tracks/{track_id}",
        response_model=PlaylistTrackResponse,
    )
    async def update_playlist_track_metadata(
        playlist_id: int,
        track_id: int,
        payload: PlaylistTrackUpdateRequest,
    ) -> PlaylistTrackResponse:
        track = await state.repository.get_playlist_track(track_id)
        if track is None or track.playlist_id != playlist_id:
            raise HTTPException(status_code=404, detail="Playlist track not found.")
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="歌名不能为空。")
        artist = _optional_string(payload.artist)
        album = _optional_string(payload.album)
        try:
            match = await _find_playlist_track_library_match(state, title, artist, album)
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "playlist",
                f"Playlist track rematch failed after edit: track_id={track_id}, error={exc}",
                "WARNING",
            )
            match = None
        exists_in_library = match is not None
        download_status = (
            "existing"
            if exists_in_library
            else ("pending" if track.download_status == "existing" else track.download_status)
        )
        updated = await state.repository.update_playlist_track(
            track_id,
            title=title,
            artist=artist,
            album=album,
            exists_in_library=exists_in_library,
            matched_library_track_id=match.id if match is not None else None,
            download_status=download_status,
            last_checked_at=datetime.now(UTC),
            last_error=None,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Playlist track not found.")
        await _trigger_playlist_library_auto_sync(state, playlist_id)
        return _playlist_track_response(updated)

    @app.delete("/api/playlists/{playlist_id}", status_code=204)
    async def delete_playlist(playlist_id: int) -> None:
        deleted = await state.repository.delete_playlist(playlist_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Playlist not found.")

    @app.post("/api/playlists/{playlist_id}/sync", response_model=PlaylistResponse)
    async def sync_playlist(playlist_id: int) -> PlaylistResponse:
        playlist = await state.repository.get_playlist(playlist_id)
        if playlist is None:
            raise HTTPException(status_code=404, detail="Playlist not found.")
        if playlist.platform_connection_id == "url_import":
            source_url = _optional_string(playlist.raw_payload.get("source_url"))
            if not source_url:
                raise HTTPException(status_code=409, detail="该歌单缺少原始链接，请重新导入。")
            settings_payload = await state.repository.get_system_settings()
            try:
                parsed = await state.public_playlist_importer.parse(
                    source_url,
                    proxy_url=_proxy_url(settings_payload),
                )
            except UnsupportedPublicPlaylistURL as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except PublicPlaylistParseError as exc:
                raise HTTPException(status_code=502, detail=f"歌单解析失败：{exc}") from exc
            except httpx.HTTPError as exc:
                raise HTTPException(status_code=502, detail=f"歌单页面请求失败：{exc}") from exc
            synced = await _import_public_playlist(state, parsed)
            return await _playlist_response(state, synced)
        connection = await _connected_music_platform_or_404(state, playlist.platform_connection_id)
        access_token = await _spotify_access_token(state, connection)
        try:
            items = await state.spotify.playlists(access_token)
        except SpotifyAPIError as exc:
            await _mark_spotify_connection_error(state, connection.id, exc)
            raise _spotify_http_exception(exc) from exc
        source = next(
            (item for item in items if str(item.get("id") or "") == playlist.external_id),
            None,
        )
        if source is None:
            await state.repository.update_playlist(
                playlist.id,
                status="failed",
                last_error="Spotify playlist not found.",
            )
            raise HTTPException(status_code=404, detail="Spotify playlist not found.")
        synced = await _import_spotify_playlist(state, connection, access_token, source)
        return await _playlist_response(state, synced)

    @app.post(
        "/api/playlists/{playlist_id}/sync-to-library",
        response_model=PlaylistLibrarySyncResponse,
    )
    async def sync_playlist_to_library(
        playlist_id: int,
        payload: PlaylistLibrarySyncRequest | None = None,
    ) -> PlaylistLibrarySyncResponse:
        playlist = await state.repository.get_playlist(playlist_id)
        if playlist is None:
            raise HTTPException(status_code=404, detail="Playlist not found.")
        request = payload or PlaylistLibrarySyncRequest()
        try:
            server = await _playlist_sync_media_server(state, request.media_server_id)
            async with _playlist_library_sync_lock(state, playlist.id, server.id):
                current_binding = (
                    await state.repository.get_playlist_library_sync_binding(
                        playlist.id,
                        server.id,
                    )
                )
                pending_binding_key = (playlist.id, server.id)
                is_first_auto_sync = request.auto_sync and current_binding is None
                if is_first_auto_sync:
                    state.pending_playlist_library_sync_bindings.add(pending_binding_key)
                try:
                    if request.auto_sync or current_binding is not None:
                        reconcile_result = await _reconcile_playlist_with_media_server(
                            state,
                            playlist,
                            server=server,
                            public=request.public,
                            force_write=True,
                            baseline_song_ids=(
                                current_binding.last_synced_song_ids
                                if current_binding is not None
                                else []
                            ),
                        )
                        library_playlist_id = reconcile_result.playlist_id
                        synced_count = len(reconcile_result.song_ids)
                        mode = reconcile_result.mode
                    else:
                        library_playlist_id, synced_count, mode = (
                            await _sync_playlist_to_media_server(
                                state,
                                playlist,
                                media_server_id=server.id,
                                public=request.public,
                            )
                        )
                        reconcile_result = None
                    if request.auto_sync:
                        assert reconcile_result is not None
                        await state.repository.upsert_playlist_library_sync_binding(
                            playlist_id=playlist.id,
                            media_server_id=server.id,
                            public=request.public,
                            last_synced_existing_count=synced_count,
                            last_synced_song_ids=list(reconcile_result.song_ids),
                        )
                    else:
                        await state.repository.delete_playlist_library_sync_binding(
                            playlist.id,
                            server.id,
                        )
                finally:
                    if is_first_auto_sync:
                        state.pending_playlist_library_sync_bindings.discard(
                            pending_binding_key
                        )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"媒体服务器歌单同步失败：{exc}") from exc
        return PlaylistLibrarySyncResponse(
            status="synced",
            playlist_id=playlist.id,
            library_playlist_id=library_playlist_id,
            synced_count=synced_count,
            mode=mode,
        )

    @app.get(
        "/api/playlists/{playlist_id}/library-sync-bindings",
        response_model=list[PlaylistLibrarySyncBindingResponse],
    )
    async def playlist_library_sync_bindings(
        playlist_id: int,
    ) -> list[PlaylistLibrarySyncBindingResponse]:
        playlist = await state.repository.get_playlist(playlist_id)
        if playlist is None:
            raise HTTPException(status_code=404, detail="Playlist not found.")
        bindings = await state.repository.list_playlist_library_sync_bindings(playlist_id)
        return [
            PlaylistLibrarySyncBindingResponse(
                playlist_id=item.playlist_id,
                media_server_id=item.media_server_id,
                public=item.public,
                last_synced_existing_count=item.last_synced_existing_count,
            )
            for item in bindings
        ]

    playlist_download_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    @asynccontextmanager
    async def playlist_download_operation(playlist_id: int) -> AsyncIterator[None]:
        async with playlist_download_locks.setdefault(playlist_id, asyncio.Lock()):
            if await state.repository.get_playlist(playlist_id) is None:
                raise HTTPException(status_code=404, detail="Playlist not found.")
            yield

    @app.post("/api/playlists/{playlist_id}/download", response_model=PlaylistDownloadResponse)
    async def download_playlist(
        playlist_id: int, payload: PlaylistPageDownloadRequest | None = None
    ) -> PlaylistDownloadResponse:
        async with playlist_download_operation(playlist_id):
            if payload is None:
                if await state.repository.playlist_download_active(playlist_id):
                    return PlaylistDownloadResponse(status="running", playlist_id=playlist_id)
                await _refresh_playlist_library_matches(state, playlist_id)
            tracks = await state.repository.list_playlist_tracks(
                playlist_id, track_ids=payload.track_ids if payload else None
            )
            queued = await _queue_playlist_tracks(state, playlist_id, tracks, batch=True)
            return PlaylistDownloadResponse(
                status="started" if queued else "idle", playlist_id=playlist_id, queued_count=queued
            )

    @app.post("/api/playlists/{playlist_id}/download/stop")
    async def stop_playlist_download(playlist_id: int) -> dict[str, int]:
        async with playlist_download_operation(playlist_id):
            stopped = await state.repository.stop_playlist_batch(playlist_id)
            await _update_playlist_download_completion(state, playlist_id)
            state.add_log(
                "playlist", f"Stopped waiting playlist downloads: {playlist_id}, count={stopped}"
            )
            return {"stopped_count": stopped}

    @app.post("/api/playlists/{playlist_id}/download/reset", status_code=204)
    async def reset_playlist_download(playlist_id: int) -> Response:
        async with playlist_download_operation(playlist_id):
            busy = "歌单正在执行下载任务，不允许重置状态。"
            if await state.repository.playlist_download_active(playlist_id):
                raise HTTPException(status_code=409, detail=busy)
            await _refresh_playlist_library_matches(state, playlist_id, sync_to_library=False)
            if not await state.repository.reset_playlist_download_status(playlist_id):
                raise HTTPException(status_code=409, detail=busy)
            return Response(status_code=204)

    @app.post(
        "/api/playlists/{playlist_id}/tracks/{track_id}/download",
        response_model=PlaylistTrackDownloadResponse,
    )
    async def download_playlist_track(
        playlist_id: int, track_id: int
    ) -> PlaylistTrackDownloadResponse:
        async with playlist_download_operation(playlist_id):
            track = await state.repository.get_playlist_track(track_id)
            if track is None or track.playlist_id != playlist_id:
                raise HTTPException(status_code=404, detail="Playlist track not found.")
            status = "running"
            if track.download_status not in PLAYLIST_TRACK_ACTIVE_STATUSES:
                if not await _queue_playlist_tracks(state, playlist_id, [track], batch=False):
                    raise HTTPException(status_code=409, detail="该单曲当前状态不允许下载或重试。")
                status = "started"
            return PlaylistTrackDownloadResponse(
                status=status, playlist_id=playlist_id, track_id=track_id
            )

    @app.get("/api/logs", response_model=list[LogEntryResponse])
    async def logs(limit: int = 200) -> list[LogEntryResponse]:
        limited = max(1, min(limit, 500))
        return [LogEntryResponse(**entry) for entry in list(state.logs)[:limited]]

    @app.get("/api/logs/debug", response_model=DebugLoggingStateResponse)
    async def debug_logging_state() -> DebugLoggingStateResponse:
        return DebugLoggingStateResponse(enabled=state.debug_logging_enabled)

    @app.put("/api/logs/debug", response_model=DebugLoggingStateResponse)
    async def update_debug_logging(
        payload: DebugLoggingUpdateRequest,
    ) -> DebugLoggingStateResponse:
        state.debug_logging_enabled = payload.enabled
        return DebugLoggingStateResponse(enabled=state.debug_logging_enabled)

    @app.get("/api/directories", response_model=DirectoryListResponse)
    async def directories(path: str | None = None) -> DirectoryListResponse:
        return await asyncio.to_thread(_directory_list_response, path)

    @app.get("/api/files", response_model=FileListResponse)
    async def source_files(
        path: str = "",
        query: str = "",
        limit: int = 500,
        root_type: str = Query(default="source", pattern="^(source|mapped)$"),
    ) -> FileListResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        root = _scraping_file_root_or_409(config, root_type)
        target = _resolve_source_relative_path(root, path)
        if not target.exists():
            raise HTTPException(status_code=404, detail="文件或目录不存在。")
        if not target.is_dir():
            raise HTTPException(status_code=422, detail="只能浏览目录。")
        search_query = query.strip()
        limited = max(1, min(limit, 500))
        entries = await asyncio.to_thread(
            _source_search_entries if search_query else _source_directory_entries,
            root,
            target,
            search_query,
            limited,
        )
        return FileListResponse(
            root=str(root),
            path=_source_relative_path(root, target),
            parent=_source_parent_path(root, target),
            entries=entries,
        )

    @app.get("/api/files/detail", response_model=FileAudioDetailResponse)
    async def source_file_detail(
        path: str = Query(min_length=1),
        root_type: str = Query(default="source", pattern="^(source|mapped)$"),
    ) -> FileAudioDetailResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        root = _scraping_file_root_or_409(config, root_type)
        target = _resolve_source_relative_path(root, path)
        try:
            stat_result = await asyncio.to_thread(target.stat)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="音频文件不存在。") from exc
        except OSError as exc:
            raise HTTPException(status_code=422, detail=f"无法读取音频文件：{exc}") from exc
        is_audio_file = await asyncio.to_thread(target.is_file)
        if not is_audio_file or not _is_audio_file(target):
            raise HTTPException(status_code=422, detail="目标不是受支持的音频文件。")
        cache_key = (
            root_type,
            os.path.normcase(str(target)),
            stat_result.st_size,
            stat_result.st_mtime_ns,
        )
        async with state.audio_detail_cache_lock:
            cached = state.audio_detail_cache.get(cache_key)
        if cached is not None:
            return cached
        try:
            detail = await asyncio.to_thread(
                _source_audio_detail_response,
                root,
                target,
                stat_result,
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc).strip() or type(exc).__name__
            raise HTTPException(status_code=422, detail=f"音频详情读取失败：{message}") from exc
        async with state.audio_detail_cache_lock:
            state.audio_detail_cache.put(cache_key, detail)
        return detail

    @app.delete("/api/files", response_model=FileBulkDeleteResponse)
    async def delete_source_files(payload: FileBulkDeleteRequest) -> FileBulkDeleteResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        root = _scraping_file_root_or_409(config, payload.root_type)
        deleted_paths: list[str] = []
        not_found_paths: list[str] = []
        failures: list[FileBulkDeleteFailure] = []
        seen: set[str] = set()
        for item_path in payload.paths:
            if item_path in seen:
                continue
            seen.add(item_path)
            try:
                target = _resolve_source_delete_path(root, item_path)
                if not _path_lexists(target):
                    not_found_paths.append(item_path)
                    continue
                await asyncio.to_thread(_delete_source_path_sync, target)
            except Exception as exc:  # noqa: BLE001
                failures.append(FileBulkDeleteFailure(path=item_path, message=str(exc)))
                continue
            deleted_paths.append(item_path)
        if payload.root_type == "mapped" and deleted_paths:
            await _refresh_music_library_after_change(
                state,
                f"mapped file deletion, paths={len(deleted_paths)}",
            )
        return FileBulkDeleteResponse(
            deleted_paths=deleted_paths,
            not_found_paths=not_found_paths,
            failures=failures,
        )

    @app.post(
        "/api/files/organize",
        response_model=FileOrganizeEnqueueResponse,
        status_code=202,
    )
    async def organize_source_file(
        payload: FileOrganizeRequest,
    ) -> FileOrganizeEnqueueResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先在刮削设置中开启刮削。")
        root = _scraping_source_root_or_409(config)
        raw_paths = payload.paths or [payload.path]
        targets = [_resolve_source_relative_path(root, item) for item in raw_paths]
        missing = [raw_paths[index] for index, target in enumerate(targets) if not target.exists()]
        if missing:
            raise HTTPException(status_code=404, detail=f"文件或目录不存在：{missing[0] or root}")
        source_files = await asyncio.to_thread(_source_audio_files_for_targets, root, targets)
        if not source_files:
            raise HTTPException(status_code=422, detail="目标中没有可整理的音频文件。")
        inferred_metadata = await asyncio.to_thread(
            infer_metadata_from_paths,
            list(source_files),
        )
        batch_id = token_urlsafe(12)
        active_sources = await _active_manual_file_task_sources(state)
        created_tasks = 0
        existing_tasks = 0
        try:
            for source_file in source_files:
                task_id = await _enqueue_manual_file_scrape(
                    state,
                    source_file,
                    batch_id=batch_id,
                    inferred_metadata=inferred_metadata.get(source_file),
                    active_sources=active_sources,
                )
                if task_id is None:
                    existing_tasks += 1
                    continue
                created_tasks += 1
                active_sources.add(str(source_file))
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "metadata",
                f"Manual file scraping enqueue failed: batch={batch_id}, error={exc}",
                "ERROR",
            )
            raise HTTPException(status_code=502, detail=f"创建刮削任务失败：{exc}") from exc
        state.add_log(
            "metadata",
            "Manual file scraping tasks enqueued: "
            f"batch={batch_id}, files={len(source_files)}, created={created_tasks}, "
            f"existing={existing_tasks}",
        )
        return FileOrganizeEnqueueResponse(
            source_files=len(source_files),
            created_tasks=created_tasks,
            existing_tasks=existing_tasks,
        )

    @app.post(
        "/api/files/manual-organize", response_model=FileOrganizeResponse,
        responses={202: {"model": ManualOrganizeAccepted}},
    )
    async def manual_organize_source_file(
        payload: FileManualOrganizeRequest,
        background: bool = False,
    ) -> FileOrganizeResponse | JSONResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先在刮削设置中开启刮削。")
        root = _scraping_source_root_or_409(config)
        source_path = _resolve_source_relative_path(root, payload.path)
        source_is_audio = await asyncio.to_thread(
            lambda: source_path.exists() and source_path.is_file() and _is_audio_file(source_path)
        )
        if not source_is_audio:
            raise HTTPException(status_code=404, detail="源音频文件不存在，无法手动整理。")
        metadata = _track_metadata_from_manual_payload(payload)
        return await _submit_manual_organize(
            state, (source_path,), f"manual metadata {source_path.name}", background,
            {"manual_metadata": {str(source_path): [_track_metadata_payload(metadata)]}},
        )

    @app.post(
        "/api/files/manual-organize-directory", response_model=FileOrganizeResponse,
        responses={202: {"model": ManualOrganizeAccepted}},
    )
    async def manual_organize_source_directory(
        payload: FileDirectoryManualOrganizeRequest,
        background: bool = False,
    ) -> FileOrganizeResponse | JSONResponse:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先在刮削设置中开启刮削。")
        root = _scraping_source_root_or_409(config)
        source_dir = _resolve_source_relative_path(root, payload.path)
        source_is_dir = await asyncio.to_thread(lambda: source_dir.exists() and source_dir.is_dir())
        if not source_is_dir:
            raise HTTPException(status_code=404, detail="源目录不存在，无法手动整理。")
        source_files = await asyncio.to_thread(_source_audio_files, root, source_dir)
        if not source_files:
            raise HTTPException(status_code=422, detail="目录中没有可整理的音频文件。")
        contextual_metadata = await asyncio.to_thread(
            infer_album_context_metadata, list(source_files),
            artist=payload.artist.strip(), album=payload.album.strip(),
        )
        return await _submit_manual_organize(
            state, source_files, f"manual album {source_dir.name}", background,
            {"contextual_metadata": {
                str(path): _track_metadata_payload(item.metadata)
                for path, item in contextual_metadata.items()
            }},
        )

    @app.get("/api/files/manual-organize/{task_id}/progress", response_class=StreamingResponse)
    async def manual_organize_progress(task_id: int) -> StreamingResponse:
        task = await state.repository.get_system_task(task_id)
        if task is None or task.task_type not in {"MANUAL_SCRAPE", "MEDIA_RETRY"}:
            raise HTTPException(status_code=404, detail="整理任务不存在")

        async def events(task: SystemTask) -> AsyncIterator[str]:
            total = len((task.payload or {}).get("source_files", []))
            previous = None
            last_sent = time.monotonic()
            while True:
                if task.status == "SUCCEEDED":
                    if task.task_type == "MEDIA_RETRY":
                        result = MediaRetryResponse.model_validate(task.result).model_dump()
                    else:
                        result = _file_organize_response_from_task_result(
                            task.result or {}
                        ).model_dump()
                    yield _sse("done", result)
                    return
                if task.status in {"FAILED", "INTERRUPTED"}:
                    yield _sse("failed", {"message": task.error_message or "整理任务未完成"})
                    return
                progress = state.manual_scrape_progress.get(task_id)
                if progress is not None:
                    snapshot = dataclasses.asdict(progress)
                elif task.status == "WAIT" or previous is None:
                    stage = "正在排队" if task.status == "WAIT" else "正在处理"
                    snapshot = dataclasses.asdict(ScrapeProgress(total, stage=stage))
                else:
                    snapshot = previous
                if snapshot != previous:
                    previous = snapshot
                    yield _sse("progress", snapshot)
                    last_sent = time.monotonic()
                elif time.monotonic() - last_sent >= 15:
                    yield ": keep-alive\n\n"
                    last_sent = time.monotonic()

                await asyncio.sleep(0.25 if progress is not None else 1)
                if task_id not in state.manual_scrape_progress:
                    updated = await state.repository.get_system_task(task_id)
                    if updated is None:
                        yield _sse("failed", {"message": "整理任务已不存在"})
                        return
                    task = updated

        return StreamingResponse(
            events(task), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/media", response_model=MediaFilePageResponse)
    async def media_files(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        q: str | None = Query(default=None),
        status: str | None = Query(default=None),
        operation_type: Literal["source", "mapped", "copy"] | None = None,
    ) -> MediaFilePageResponse:
        rows, total = await state.repository.list_media_files_page(
            offset=_page_offset(page, page_size),
            limit=page_size,
            query=_optional_string(q),
            status=_optional_string(status),
            operation_type=operation_type,
        )
        return MediaFilePageResponse(
            items=[_media_file_response(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def delete_media_records(
        media_ids: Iterable[int],
        mode: MediaDeleteMode,
    ) -> MediaBulkDeleteResponse:
        deleted_ids: list[int] = []
        not_found_ids: list[int] = []
        failures: list[MediaBulkDeleteFailure] = []
        config: ScrapingConfig | None = None
        if mode in {"media_file", "all"}:
            settings_payload = await state.repository.get_system_settings()
            config = scraping_config_from_payload(settings_payload)
        music_library_change_count = 0
        seen: set[int] = set()
        for media_id in media_ids:
            if media_id in seen:
                continue
            seen.add(media_id)
            media = await state.repository.get_media_file(media_id)
            if media is None:
                not_found_ids.append(media_id)
                continue
            removes_library_result = _media_delete_removes_library_result(media, mode)
            try:
                deleted = await _delete_media_record(
                    state,
                    media,
                    mode,
                    config=config,
                )
            except Exception as exc:  # noqa: BLE001
                failures.append(MediaBulkDeleteFailure(id=media_id, message=str(exc)))
                continue
            if deleted:
                deleted_ids.append(media_id)
                if removes_library_result:
                    music_library_change_count += 1
            else:
                not_found_ids.append(media_id)
        if music_library_change_count:
            await _refresh_music_library_after_change(
                state,
                f"bulk media deletion, records={music_library_change_count}",
            )
        return MediaBulkDeleteResponse(
            deleted_ids=deleted_ids,
            not_found_ids=not_found_ids,
            failures=failures,
        )

    @app.delete("/api/media", response_model=MediaBulkDeleteResponse)
    async def delete_media_files(payload: MediaBulkDeleteRequest) -> MediaBulkDeleteResponse:
        return await delete_media_records(payload.ids, payload.mode)

    @app.delete("/api/media/clear", response_model=MediaBulkDeleteResponse)
    async def clear_media_files(
        mode: MediaClearMode = "record_only",
    ) -> MediaBulkDeleteResponse:
        media_ids = [media.id for media in await state.repository.list_media_files()]
        return await delete_media_records(media_ids, mode)

    @app.post(
        "/api/media/retry", response_model=MediaRetryResponse,
        responses={202: {"model": ManualOrganizeAccepted}},
    )
    async def retry_media(
        payload: MediaRetryRequest, background: bool = False,
    ) -> MediaRetryResponse | JSONResponse:
        media_records: list[MediaFile] = []
        seen_ids: set[int] = set()
        for mid in payload.ids:
            if mid in seen_ids:
                continue
            seen_ids.add(mid)
            rec = await state.repository.get_media_file(mid)
            if rec and rec.source_path:
                media_records.append(rec)
        if not media_records:
            raise HTTPException(status_code=404, detail="未找到可重试的记录")
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先在刮削设置中开启刮削")
        failed_hashes = {
            rec.torrent_hash for rec in media_records if rec.torrent_hash and rec.status == "failed"
        }
        stored_items = await state.repository.reviewed_download_sources(failed_hashes)
        reviewed: dict[tuple[int, str], dict[int, Path]] = {}
        retry_records = []
        for rec in media_records:
            source = Path(rec.source_path)
            item = stored_items.get((rec.torrent_hash or "", source))
            if rec.status == "failed" and item is not None and rec.torrent_hash:
                group = reviewed.setdefault((item.torrent_record_id, rec.torrent_hash), {})
                group[item.id] = source
            else:
                retry_records.append(rec)
        source_files = tuple(dict.fromkeys(Path(rec.source_path) for rec in retry_records))
        try:
            await _check_media_retry_sources(source_files)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            task_id = await state.task_manager.enqueue(TaskCreate(
                task_type="MEDIA_RETRY",
                payload={
                    "record_count": len(media_records),
                    "source_files": [str(path) for path in source_files] + [
                        str(path) for items in reviewed.values() for path in items.values()
                    ],
                    "retry_records": {str(rec.id): rec.source_path for rec in retry_records},
                    "reviewed_groups": [
                        {
                            "task_id": download_id, "torrent_hash": torrent_hash,
                            "items": {str(key): str(path) for key, path in items.items()},
                        }
                        for (download_id, torrent_hash), items in reviewed.items()
                    ],
                },
                resource_keys=[f"media-retry:{rec.id}" for rec in media_records],
            ))
            if background:
                return JSONResponse(status_code=202, content={"task_id": task_id})
            task = await state.task_manager.wait_for_task(task_id)
            if task.status != "SUCCEEDED":
                raise RuntimeError(task.error_message or "重试任务未完成")
            return MediaRetryResponse.model_validate(task.result)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"重试失败：{exc}") from exc

    @app.get("/api/media/metadata-search", response_model=MediaMetadataSearchResponse)
    async def search_media_metadata(
        q: str = Query(min_length=1),
        source: str = Query(default="qmusic"),
        limit: int = Query(default=8, ge=1, le=20),
    ) -> MediaMetadataSearchResponse:
        query = q.strip()
        source_name = source.strip() or "qmusic"
        try:
            results = await _search_manual_metadata_candidates(
                state,
                query=query,
                source=source_name,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"元数据搜索失败：{exc}") from exc
        return MediaMetadataSearchResponse(
            query=query,
            source=source_name,
            results=[_track_metadata_response(item) for item in results],
        )

    @app.post(
        "/api/media/{media_id}/manual-organize", response_model=FileOrganizeResponse,
        responses={202: {"model": ManualOrganizeAccepted}},
    )
    async def manual_organize_media(
        media_id: int,
        payload: MediaManualOrganizeRequest,
        background: bool = False,
    ) -> FileOrganizeResponse | JSONResponse:
        media = await state.repository.get_media_file(media_id)
        if media is None:
            raise HTTPException(status_code=404, detail="Media record not found.")
        source_path = Path(media.source_path)
        source_is_file = await asyncio.to_thread(
            lambda: source_path.exists() and source_path.is_file()
        )
        if not source_is_file:
            raise HTTPException(status_code=404, detail="源文件不存在，无法手动整理。")
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        if not config.enabled:
            raise HTTPException(status_code=409, detail="请先在刮削设置中开启刮削")
        metadata = _track_metadata_from_manual_payload(payload)
        return await _submit_manual_organize(
            state, (source_path,), f"manual metadata {source_path.name}", background,
            {
                "manual_metadata": {str(source_path): [_track_metadata_payload(metadata)]},
                "media_id": media_id,
            },
        )

    @app.delete("/api/media/{media_id}", status_code=204)
    async def delete_media_file(media_id: int, mode: MediaDeleteMode = "record_only") -> None:
        media = await state.repository.get_media_file(media_id)
        if media is None:
            raise HTTPException(status_code=404, detail="Media record not found.")
        config: ScrapingConfig | None = None
        if mode in {"media_file", "all"}:
            settings_payload = await state.repository.get_system_settings()
            config = scraping_config_from_payload(settings_payload)
        removes_library_result = _media_delete_removes_library_result(media, mode)
        try:
            deleted = await _delete_media_record(state, media, mode, config=config)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=502,
                detail=f"Media file delete failed: {exc}",
            ) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Media record not found.")
        if removes_library_result:
            await _refresh_music_library_after_change(
                state,
                f"media deletion, media_id={media_id}",
            )

    @app.get("/api/music-library", response_model=MusicLibraryTrackPageResponse)
    async def music_library(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        q: str | None = Query(default=None),
        artist_id: int | None = Query(default=None, ge=1),
    ) -> MusicLibraryTrackPageResponse:
        rows, total, albums, artists = await state.repository.list_music_library_tracks_page(
            offset=_page_offset(page, page_size),
            limit=page_size,
            query=_optional_string(q),
            artist_id=artist_id,
        )
        statistics = await state.repository.get_music_library_statistics()
        return MusicLibraryTrackPageResponse(
            items=[_music_library_track_response(item) for item in rows],
            total=total,
            page=page,
            page_size=page_size,
            stats=MusicLibraryStatsResponse(
                **{**statistics, "songs": total, "albums": albums, "artists": artists},
            ),
        )

    @app.get("/api/music-library/statistics", response_model=MusicLibraryStatisticsResponse)
    async def music_library_statistics() -> MusicLibraryStatisticsResponse:
        return MusicLibraryStatisticsResponse(
            **await state.repository.get_music_library_statistics()
        )

    @app.get(
        "/api/music-library/statistics/frequency/songs",
        response_model=MusicLibraryPlayFrequencySongPageResponse,
    )
    async def music_library_play_frequency_songs(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ) -> MusicLibraryPlayFrequencySongPageResponse:
        items, total = await state.repository.get_music_library_play_frequency(
            category="songs",
            offset=_page_offset(page, page_size),
            limit=page_size,
        )
        return MusicLibraryPlayFrequencySongPageResponse(
            items=items, total=total, page=page, page_size=page_size
        )

    @app.get(
        "/api/music-library/statistics/frequency/artists",
        response_model=MusicLibraryPlayFrequencyArtistPageResponse,
    )
    async def music_library_play_frequency_artists(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ) -> MusicLibraryPlayFrequencyArtistPageResponse:
        items, total = await state.repository.get_music_library_play_frequency(
            category="artists",
            offset=_page_offset(page, page_size),
            limit=page_size,
        )
        return MusicLibraryPlayFrequencyArtistPageResponse(
            items=items, total=total, page=page, page_size=page_size
        )

    @app.post("/api/music-library/sync", response_model=MusicLibraryTrackPageResponse)
    async def sync_music_library(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        q: str | None = Query(default=None),
    ) -> MusicLibraryTrackPageResponse:
        try:
            await _sync_music_library_from_media_server(state)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"媒体服务器音乐库同步失败：{exc}") from exc
        rows, total, albums, artists = await state.repository.list_music_library_tracks_page(
            offset=_page_offset(page, page_size),
            limit=page_size,
            query=_optional_string(q),
        )
        statistics = await state.repository.get_music_library_statistics()
        return MusicLibraryTrackPageResponse(
            items=[_music_library_track_response(item) for item in rows],
            total=total,
            page=page,
            page_size=page_size,
            stats=MusicLibraryStatsResponse(
                **{**statistics, "songs": total, "albums": albums, "artists": artists},
            ),
        )

    @app.delete("/api/music-library/{track_id}", status_code=204)
    async def delete_music_library_track(track_id: str) -> None:
        async with state.music_library_sync_lock, state.playlist_track_append_lock:
            track = await state.repository.get_music_library_track(track_id)
            if track is None:
                raise HTTPException(status_code=404, detail="音乐库歌曲不存在。")
            settings_payload = await state.repository.get_system_settings()
            config = scraping_config_from_payload(settings_payload)
            root_type = "mapped" if config.mode in {"mapped", "copy"} else "source"
            root = _scraping_file_root_or_409(config, root_type)
            try:
                await asyncio.to_thread(_delete_music_library_file, root, track.path)
            except OSError as exc:
                raise HTTPException(status_code=409, detail="无法删除音乐库歌曲文件。") from exc
            playlist_ids = await state.repository.list_playlist_ids_by_matched_library_tracks(
                (track.id,)
            )
            await state.repository.delete_music_library_tracks((track.id,))
        try:
            for playlist_id in playlist_ids:
                await _refresh_playlist_library_matches(state, playlist_id, sync_to_library=False)
        except Exception as exc:  # noqa: BLE001
            state.add_log("library", f"Playlist matching after deletion failed: {exc}", "ERROR")
        await _refresh_music_library_after_change(state, f"music library deletion: {track_id}")

    # ── Artist API ──────────────────────────────────────────────

    @app.get("/api/artists", response_model=ArtistPageResponse)
    async def list_artists(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        q: str | None = Query(default=None),
    ) -> ArtistPageResponse:
        artists, total = await state.repository.list_artists_page(
            offset=_page_offset(page, page_size),
            limit=page_size,
            query=_optional_string(q),
        )
        return ArtistPageResponse(
            items=[
                ArtistListItemResponse(
                    id=artist.id,
                    name=artist.name,
                    normalized_name=artist.normalized_name,
                    aliases=[
                        ArtistAliasResponse(alias=alias, source="merged") for alias in aliases
                    ],
                    song_count=song_count,
                )
                for artist, aliases, song_count in artists
            ],
            total=total,
            page=page,
            page_size=page_size,
        )

    @app.get("/api/artists/build-status", response_model=ArtistBuildStatusResponse)
    async def artist_build_status() -> ArtistBuildStatusResponse:
        return ArtistBuildStatusResponse(
            running=state.artist_build_lock.locked(),
            started_at=state.artist_build_started_at,
            finished_at=state.artist_build_finished_at,
            last_error=state.artist_build_last_error,
        )

    @app.get("/api/artists/options", response_model=list[ArtistOptionResponse])
    async def artist_options(
        q: str | None = Query(default=None),
        exclude_id: int | None = Query(default=None, ge=1),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> list[ArtistOptionResponse]:
        rows = await state.repository.search_artist_options(
            query=_optional_string(q), exclude_id=exclude_id, limit=limit,
        )
        return [
            ArtistOptionResponse(id=artist_id, name=name, aliases=aliases)
            for artist_id, name, aliases in rows
        ]

    @app.post("/api/artists/build-library", response_model=BuildArtistLibraryResponse)
    async def build_artist_library() -> BuildArtistLibraryResponse:
        if state.artist_build_lock.locked():
            raise HTTPException(status_code=409, detail="歌手库正在构建中，请稍后重试")
        # Run build in background so it doesn't block shutdown
        task = asyncio.create_task(
            _run_artist_build(state),
            name="musicpilot-artist-build",
        )
        state._background_tasks.add(task)
        task.add_done_callback(state._background_tasks.discard)
        return BuildArtistLibraryResponse(created=-1)

    @app.delete("/api/artists", response_model=ClearArtistLibraryResponse)
    async def clear_artist_library() -> ClearArtistLibraryResponse:
        async with state.artist_build_lock:
            deleted_aliases, deleted_artists = await state.artist_service.clear_library()
        state.add_log(
            "artist",
            f"已清空歌手库：删除 {deleted_aliases} 个别名，{deleted_artists} 个歌手。",
            "INFO",
        )
        return ClearArtistLibraryResponse(
            deleted_artists=deleted_artists,
            deleted_aliases=deleted_aliases,
        )

    @app.post("/api/artists/merge", response_model=ArtistResponse, status_code=200)
    async def merge_artists(payload: MergeArtistsRequest) -> ArtistResponse:
        try:
            async with state.artist_build_lock:
                artist_info = await state.artist_service.merge_artists(
                    target_id=payload.target_id,
                    source_id=payload.source_id,
                )
                await _refresh_playlist_matches_after_artist_changes(
                    state, (artist_info.name, *artist_info.aliases),
                )
            state.add_log(
                "artist",
                f"已合并歌手 {payload.source_id} → {payload.target_id} ({artist_info.name})",
                "INFO",
            )
            return ArtistResponse(
                id=artist_info.id,
                name=artist_info.name,
                normalized_name=artist_info.normalized_name,
                aliases=[ArtistAliasResponse(alias=a) for a in artist_info.aliases],
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/artists/{artist_id}", response_model=ArtistResponse)
    async def update_artist(artist_id: int, payload: UpdateArtistRequest) -> ArtistResponse:
        try:
            async with state.artist_build_lock:
                artist_info = await state.artist_service.update_artist(
                    artist_id,
                    name=payload.name,
                    aliases=tuple(payload.aliases),
                )
                await _migrate_artist_directories(state, artist_ids={artist_id})
            state.add_log(
                "artist",
                f"已更新歌手 {artist_id}: {artist_info.name}",
                "INFO",
            )
            return ArtistResponse(
                id=artist_info.id,
                name=artist_info.name,
                normalized_name=artist_info.normalized_name,
                aliases=[ArtistAliasResponse(alias=a) for a in artist_info.aliases],
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/artists/alias", status_code=201)
    async def add_artist_alias(payload: AddArtistAliasRequest) -> dict[str, str]:
        try:
            async with state.artist_build_lock:
                await state.artist_service.add_alias(
                    artist_id=payload.artist_id,
                    alias=payload.alias,
                    source=payload.source,
                )
            return {"status": "ok"}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/artists/check-aliases", response_model=list[str])
    async def check_artist_aliases(artist: str = "") -> list[str]:
        aliases = await state.artist_service.get_aliases(artist)
        if not aliases:
            return [artist] if artist else []
        return aliases

    @app.get("/api/subscriptions", response_model=list[SubscriptionResponse])
    async def subscriptions() -> list[SubscriptionResponse]:
        rows = await state.repository.list_subscriptions()
        return [
            SubscriptionResponse(
                id=row.id,
                kind=row.kind,
                name=row.name,
                external_id=row.external_id,
                enabled=row.enabled,
                last_checked_at=row.last_checked_at,
            )
            for row in rows
        ]

    @app.post("/api/subscriptions", response_model=SubscriptionResponse, status_code=201)
    async def create_subscription(payload: SubscriptionCreateRequest) -> SubscriptionResponse:
        row = await state.repository.create_subscription(
            kind=payload.kind,
            name=payload.name,
            external_id=payload.external_id,
            enabled=payload.enabled,
        )
        return SubscriptionResponse(
            id=row.id,
            kind=row.kind,
            name=row.name,
            external_id=row.external_id,
            enabled=row.enabled,
            last_checked_at=row.last_checked_at,
        )

    @app.post("/api/webhooks/qbittorrent/{torrent_hash}", status_code=202)
    async def qbittorrent_webhook(
        torrent_hash: str,
        payload: QBittorrentWebhookRequest | None = None,
    ) -> dict[str, str]:
        download_path = (
            None
            if payload is None or payload.download_path is None
            else Path(payload.download_path)
        )
        scraping_config = scraping_config_from_payload(
            await state.repository.get_system_settings()
        )
        task = await state.repository.mark_torrent_completed(
            torrent_hash=torrent_hash,
            save_path=download_path,
            auto_organize=scraping_config.auto_organize,
            ai_torrent=scraping_config.enabled and scraping_config.ai_enabled,
        )
        await _sync_playlist_tracks_for_download_task(state, task)
        if (
            task.status in {"completed", "refreshing_library"}
            and await _uses_torrent_ai(state, task)
        ):
            await _schedule_download_refresh_library(state, task)
        state.add_log("transfer", f"Download completed webhook accepted: {torrent_hash}")
        return {"status": "accepted", "torrent_hash": torrent_hash}

    if settings.static_dir.exists():
        app.mount(
            "/",
            GZipMiddleware(
                FrontendFiles(directory=settings.static_dir, html=True),
                minimum_size=1000,
                compresslevel=5,
            ),
            name="frontend",
        )

    return app


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _connected_music_platform_or_404(
    state: AppState,
    connection_id: str,
) -> MusicPlatformConnection:
    connection = await state.repository.get_music_platform_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Music platform connection not found.")
    if connection.platform != "spotify":
        raise HTTPException(status_code=422, detail="Unsupported music platform.")
    if connection.status != "connected":
        raise HTTPException(status_code=409, detail="Music platform requires reauthorization.")
    return connection


async def _spotify_access_token(state: AppState, connection: MusicPlatformConnection) -> str:
    if connection.access_token and _future_datetime(connection.access_token_expires_at):
        return connection.access_token
    if not connection.refresh_token:
        await state.repository.update_music_platform_connection(
            connection.id,
            status="reauthorization_required",
            last_error="Spotify refresh token is missing.",
        )
        raise HTTPException(status_code=409, detail="Spotify authorization expired.")
    try:
        token_payload = await state.spotify.refresh_token(
            client_id=connection.client_id,
            client_secret=connection.client_secret,
            refresh_token=connection.refresh_token,
        )
    except Exception as exc:  # noqa: BLE001
        await state.repository.update_music_platform_connection(
            connection.id,
            status="reauthorization_required",
            last_error=str(exc),
        )
        raise HTTPException(status_code=409, detail="Spotify authorization expired.") from exc
    access_token = str(token_payload.get("access_token") or "")
    if not access_token:
        await state.repository.update_music_platform_connection(
            connection.id,
            status="reauthorization_required",
            last_error="Spotify refresh did not return an access token.",
        )
        raise HTTPException(status_code=409, detail="Spotify authorization expired.")
    refresh_token = str(token_payload.get("refresh_token") or connection.refresh_token)
    await state.repository.update_music_platform_connection(
        connection.id,
        access_token=access_token,
        refresh_token=refresh_token,
        access_token_expires_at=token_expiry(token_payload.get("expires_in")),
        refresh_token_expires_at=(
            refresh_token_expiry()
            if refresh_token != connection.refresh_token
            else connection.refresh_token_expires_at
        ),
        status="connected",
        last_error=None,
    )
    return access_token


async def _mark_spotify_connection_error(
    state: AppState,
    connection_id: str,
    exc: SpotifyAPIError,
) -> None:
    changes: dict[str, object] = {"last_error": str(exc)}
    if exc.status_code == 401:
        changes["status"] = "reauthorization_required"
    await state.repository.update_music_platform_connection(connection_id, **changes)


def _spotify_http_exception(exc: SpotifyAPIError) -> HTTPException:
    status_code = 502
    if exc.status_code in {401, 403}:
        status_code = 409
    elif exc.status_code == 429:
        status_code = 429
    return HTTPException(status_code=status_code, detail=str(exc))


def _future_datetime(value: datetime | None) -> bool:
    if value is None:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value > datetime.now(UTC)


def _music_platform_response(item: MusicPlatformConnection) -> MusicPlatformResponse:
    return MusicPlatformResponse(
        id=item.id,
        platform=item.platform,
        display_name=item.display_name,
        external_user_id=item.external_user_id,
        status=item.status,
        redirect_uri=item.redirect_uri,
        scopes=list(item.scopes or []),
        access_token_expires_at=item.access_token_expires_at,
        refresh_token_expires_at=item.refresh_token_expires_at,
        last_synced_at=item.last_synced_at,
        last_error=item.last_error,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _spotify_authorization_scopes(connection: MusicPlatformConnection) -> tuple[str, ...]:
    scopes = list(connection.scopes or [])
    for scope in SPOTIFY_PLAYLIST_SCOPES:
        if scope not in scopes:
            scopes.append(scope)
    return tuple(scopes)


def _spotify_playlist_response(item: dict[str, Any]) -> PlaylistAvailableResponse:
    return PlaylistAvailableResponse(
        external_id=str(item.get("id") or ""),
        name=str(item.get("name") or "Spotify playlist"),
        owner_name=_spotify_owner_name(item),
        description=_optional_string(item.get("description")),
        cover_url=_spotify_first_image_url(item.get("images")),
        track_count=_spotify_playlist_track_count(item),
        raw_payload=item,
    )


def _playlist_url_preview_response(
    import_token: str,
    item: PublicPlaylist,
) -> PlaylistImportUrlPreviewResponse:
    return PlaylistImportUrlPreviewResponse(
        import_token=import_token,
        platform=item.platform,
        external_id=item.external_id,
        name=item.name,
        owner_name=item.owner_name,
        description=item.description,
        cover_url=item.cover_url,
        track_count=len(item.tracks),
    )


async def _playlist_response(state: AppState, item: Playlist) -> PlaylistResponse:
    counts = await state.repository.playlist_track_counts(item.id)
    status = item.status
    if counts["download_active"]:
        status = "downloading"
    elif status == "downloading":
        status = "synced"
    return PlaylistResponse(
        id=item.id,
        platform_connection_id=item.platform_connection_id,
        platform=item.platform,
        external_id=item.external_id,
        name=item.name,
        owner_name=item.owner_name,
        description=item.description,
        cover_url=item.cover_url,
        track_count=counts["track_count"],
        existing_count=counts["existing_count"],
        waiting_count=counts["waiting_count"],
        submitted_count=counts["submitted_count"],
        failed_count=counts["failed_count"],
        status=status,
        last_synced_at=item.last_synced_at,
        last_download_started_at=item.last_download_started_at,
        last_error=item.last_error,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _playlist_track_response(item: PlaylistTrack) -> PlaylistTrackResponse:
    return PlaylistTrackResponse(
        id=item.id,
        playlist_id=item.playlist_id,
        platform=item.platform,
        external_id=item.external_id,
        source_key=item.source_key,
        position=item.position,
        original_title=item.original_title,
        title=item.title,
        artist=item.artist,
        album=item.album,
        duration=item.duration,
        isrc=item.isrc,
        cover_url=item.cover_url,
        exists_in_library=item.exists_in_library,
        matched_library_track_id=item.matched_library_track_id,
        download_status=item.download_status,
        torrent_record_id=item.torrent_record_id,
        last_checked_at=item.last_checked_at,
        last_download_attempt_at=item.last_download_attempt_at,
        last_error=item.last_error,
    )


def _media_file_response(row: MediaFile) -> MediaFileResponse:
    return MediaFileResponse(
        id=row.id,
        torrent_hash=row.torrent_hash,
        source_path=row.source_path,
        library_path=row.library_path,
        operation_type=row.operation_type or "mapped",
        operation_reason=row.operation_reason,
        status=row.status,
        operation_time=row.updated_at,
        remark=row.error_message,
        error_message=row.error_message,
        title=row.title,
        artist=row.artist,
        album=row.album,
        year=row.year,
        track_number=row.track_number,
    )


def _page_offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


async def _import_spotify_playlist(
    state: AppState,
    connection: MusicPlatformConnection,
    access_token: str,
    item: dict[str, Any],
) -> Playlist:
    playlist_payload = _spotify_playlist_response(item)
    playlist = await state.repository.upsert_playlist(
        platform_connection_id=connection.id,
        platform=connection.platform,
        external_id=playlist_payload.external_id,
        name=playlist_payload.name,
        owner_name=playlist_payload.owner_name,
        description=playlist_payload.description,
        cover_url=playlist_payload.cover_url,
        track_count=playlist_payload.track_count,
        raw_payload=item,
    )
    try:
        raw_tracks = await state.spotify.playlist_tracks(access_token, playlist.external_id)
    except SpotifyAPIError as exc:
        await _mark_spotify_connection_error(state, connection.id, exc)
        raise _spotify_http_exception(exc) from exc
    tracks = [
        _spotify_track_payload(entry, index) for index, entry in enumerate(raw_tracks, start=1)
    ]
    await state.repository.upsert_playlist_tracks(
        playlist_id=playlist.id,
        platform=connection.platform,
        tracks=[track for track in tracks if track is not None],
    )
    await _refresh_playlist_library_matches(state, playlist.id)
    await state.repository.update_music_platform_connection(
        connection.id,
        last_synced_at=datetime.now(UTC),
        last_error=None,
    )
    state.add_log("playlist", f"Spotify playlist imported: {playlist.name}")
    return await state.repository.get_playlist(playlist.id) or playlist


async def _import_public_playlist(state: AppState, parsed: PublicPlaylist) -> Playlist:
    connection = await state.repository.get_or_create_url_import_connection()
    playlist = await state.repository.upsert_playlist(
        platform_connection_id=connection.id,
        platform=parsed.platform,
        external_id=parsed.external_id,
        name=parsed.name,
        owner_name=parsed.owner_name,
        description=parsed.description,
        cover_url=parsed.cover_url,
        track_count=len(parsed.tracks),
        raw_payload={"source_url": parsed.source_url, "payload": parsed.raw_payload},
    )
    await state.repository.upsert_playlist_tracks(
        playlist_id=playlist.id,
        platform=parsed.platform,
        tracks=[
            {
                "external_id": track.external_id,
                "position": track.position,
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
                "duration": track.duration,
                "cover_url": track.cover_url,
                "raw_payload": track.raw_payload,
            }
            for track in parsed.tracks
        ],
    )
    await _refresh_playlist_library_matches(state, playlist.id)
    state.add_log(
        "playlist",
        f"Public playlist imported: {parsed.platform}/{parsed.external_id}, "
        f"{len(parsed.tracks)} track(s)",
    )
    return await state.repository.get_playlist(playlist.id) or playlist


def _spotify_track_payload(entry: dict[str, Any], position: int) -> dict[str, Any] | None:
    track = entry.get("track")
    if not isinstance(track, dict):
        return None
    title = str(track.get("name") or "").strip()
    if not title:
        return None
    track_id = str(track.get("id") or "").strip()
    album = track.get("album") if isinstance(track.get("album"), dict) else {}
    external_ids = track.get("external_ids") if isinstance(track.get("external_ids"), dict) else {}
    return {
        "external_id": track_id or f"local:{position}:{title}",
        "position": position,
        "title": title,
        "artist": _spotify_artists(track.get("artists")),
        "album": _optional_string(album.get("name")),
        "duration": _optional_int(track.get("duration_ms")),
        "isrc": _optional_string(external_ids.get("isrc")),
        "cover_url": _spotify_first_image_url(album.get("images")),
        "raw_payload": entry,
    }


def _spotify_owner_name(item: dict[str, Any]) -> str | None:
    owner = item.get("owner")
    if not isinstance(owner, dict):
        return None
    return _optional_string(owner.get("display_name") or owner.get("id"))


def _spotify_playlist_track_count(item: dict[str, Any]) -> int:
    tracks = item.get("tracks")
    if not isinstance(tracks, dict):
        return 0
    return _optional_int(tracks.get("total")) or 0


def _spotify_first_image_url(images: object) -> str | None:
    if not isinstance(images, list):
        return None
    for image in images:
        if isinstance(image, dict):
            url = _optional_string(image.get("url"))
            if url:
                return url
    return None


def _spotify_artists(value: object) -> str | None:
    if not isinstance(value, list):
        return None
    names = [
        str(item.get("name") or "").strip()
        for item in value
        if isinstance(item, dict) and item.get("name")
    ]
    return ", ".join(names) or None


async def _refresh_playlist_library_matches(
    state: AppState,
    playlist_id: int | None = None,
    *,
    track_version_control: bool | None = None,
    sync_to_library: bool = True,
    artist_names: Iterable[str] | None = None,
) -> int:
    playlist_tracks = (
        await state.repository.list_playlist_tracks(playlist_id)
        if playlist_id is not None
        else await state.repository.list_all_playlist_tracks()
    )
    if artist_names is not None:
        names = {normalize_artist_name(name) for name in artist_names}
        playlist_tracks = [
            track for track in playlist_tracks if any(
                normalize_artist_name(name) in names
                for credit in split_artist_credit(track.artist)
                for name in artist_identity_candidates(credit)
            )
        ]
        if not playlist_tracks:
            return 0
    if track_version_control is None:
        track_version_control = await _track_version_control_enabled(state)
    library_tracks = await state.repository.list_music_library_tracks()
    library_tracks_by_title = _music_library_tracks_by_normalized_title(
        library_tracks,
        track_version_control=track_version_control,
    )
    artist_values_cache: dict[str, set[str]] = {}
    updated = 0
    for track in playlist_tracks:
        normalized_title = _library_match_title_key(
            track.title,
            track.artist,
            track.album,
            track_version_control=track_version_control,
        )
        refreshed = await _apply_playlist_track_library_match(
            state,
            track,
            library_tracks_by_title.get(normalized_title, ()),
            artist_values_cache=artist_values_cache,
            track_version_control=track_version_control,
        )
        updated += int(refreshed is not None)
    affected_playlist_ids = (
        {playlist_id}
        if playlist_id is not None
        else {track.playlist_id for track in playlist_tracks}
    )
    if sync_to_library:
        for affected_playlist_id in affected_playlist_ids:
            await _trigger_playlist_library_auto_sync(state, affected_playlist_id)
    return updated


async def _refresh_playlist_matches_after_artist_changes(
    state: AppState, artist_names: Iterable[str],
) -> None:
    if not artist_names:
        return
    try:
        async with state.music_library_sync_lock, state.playlist_track_append_lock:
            updated = await _refresh_playlist_library_matches(
                state, sync_to_library=False, artist_names=artist_names,
            )
        state.add_log("playlist", f"歌手库更新后重新匹配歌单：更新 {updated} 首。", "INFO")
    except Exception as exc:  # noqa: BLE001
        state.add_log("playlist", f"歌手库更新后重新匹配歌单失败：{exc}", "WARNING")


async def _refresh_playlist_matches_for_library_changes(
    state: AppState,
    *,
    changed_track_ids: Iterable[int],
    deleted_track_ids: Iterable[int],
    track_version_control: bool | None = None,
) -> int:
    if track_version_control is None:
        track_version_control = await _track_version_control_enabled(state)
    changed_ids = set(changed_track_ids)
    deleted_ids = set(deleted_track_ids)
    if not changed_ids and not deleted_ids:
        return 0
    library_tracks = await state.repository.list_music_library_tracks()
    library_tracks_by_title = _music_library_tracks_by_normalized_title(
        library_tracks,
        track_version_control=track_version_control,
    )
    changed_title_values = {
        _library_match_title_key(
            track.title,
            track.artist,
            track.album,
            track_version_control=track_version_control,
        )
        for track in library_tracks
        if track.id in changed_ids
    }
    playlist_tracks = await state.repository.list_all_playlist_tracks()
    affected_tracks = {
        track.id: track
        for track in playlist_tracks
        if track.matched_library_track_id in changed_ids | deleted_ids
        or _library_match_title_key(
            track.title,
            track.artist,
            track.album,
            track_version_control=track_version_control,
        )
        in changed_title_values
    }
    artist_values_cache: dict[str, set[str]] = {}
    updated = 0
    for track in affected_tracks.values():
        normalized_title = _library_match_title_key(
            track.title,
            track.artist,
            track.album,
            track_version_control=track_version_control,
        )
        refreshed = await _apply_playlist_track_library_match(
            state,
            track,
            library_tracks_by_title.get(normalized_title, ()),
            artist_values_cache=artist_values_cache,
            track_version_control=track_version_control,
        )
        updated += int(refreshed is not None)
    for playlist_id in {track.playlist_id for track in affected_tracks.values()}:
        await _trigger_playlist_library_auto_sync(state, playlist_id)
    return updated


async def _find_playlist_track_library_match(
    state: AppState, title: str, artist: str | None, album: str | None
) -> MusicLibraryTrack | None:
    track_version_control = await _track_version_control_enabled(state)
    return await _match_library_track(
        state,
        title,
        artist,
        await state.repository.list_music_library_tracks(),
        album=album,
        track_version_control=track_version_control,
    )


def _music_library_tracks_by_normalized_title(
    library_tracks: Iterable[MusicLibraryTrack],
    *,
    track_version_control: bool = False,
) -> dict[str, tuple[MusicLibraryTrack, ...]]:
    grouped: dict[str, list[MusicLibraryTrack]] = {}
    for track in library_tracks:
        normalized_title = _library_match_title_key(
            track.title,
            track.artist,
            track.album,
            track_version_control=track_version_control,
        )
        if normalized_title:
            grouped.setdefault(normalized_title, []).append(track)
    return {title: tuple(tracks) for title, tracks in grouped.items()}


async def _apply_playlist_track_library_match(
    state: AppState,
    track: PlaylistTrack,
    library_tracks: Iterable[MusicLibraryTrack],
    *,
    artist_values_cache: dict[str, set[str]] | None = None,
    track_version_control: bool = False,
) -> PlaylistTrack | None:
    candidates = list(library_tracks)
    match = None
    if track.platform == "manual" and track.source_key == f"library:{track.external_id}":
        metadata = (track.title, track.artist, track.album)
        match = next(
            (
                item
                for item in candidates
                if item.navidrome_id == track.external_id
                and (item.title, item.artist, item.album) == metadata
            ),
            None,
        )
    if match is None:
        match = await _match_library_track(
            state,
            track.title,
            track.artist,
            candidates,
            album=track.album,
            artist_values_cache=artist_values_cache,
            track_version_control=track_version_control,
        )
    exists = match is not None
    matched_library_track_id = match.id if match is not None else None
    status = (
        "existing"
        if exists
        else ("pending" if track.download_status == "existing" else track.download_status)
    )
    if (
        track.exists_in_library == exists
        and track.matched_library_track_id == matched_library_track_id
        and track.download_status == status
    ):
        return None
    return await state.repository.update_playlist_track(
        track.id,
        exists_in_library=exists,
        matched_library_track_id=matched_library_track_id,
        download_status=status,
        last_checked_at=datetime.now(UTC),
    )


async def _restore_playlist_download_tasks(state: AppState) -> None:
    active = 0
    for playlist in await state.repository.list_playlists():
        if playlist.status != "downloading":
            continue
        tracks = await state.repository.list_playlist_tracks(playlist.id)
        if any(track.download_status in PLAYLIST_TRACK_ACTIVE_STATUSES for track in tracks):
            active += 1
        await _update_playlist_download_completion(state, playlist.id)
    if active:
        state.add_log(
            "playlist",
            f"Restored playlist download state: active={active}",
        )


async def _match_library_track(
    state: AppState,
    title: str,
    artist: str | None,
    library_tracks: list[MusicLibraryTrack],
    *,
    album: str | None = None,
    artist_values_cache: dict[str, set[str]] | None = None,
    track_version_control: bool = False,
) -> MusicLibraryTrack | None:
    normalized_title = _library_match_title_key(
        title,
        artist,
        album,
        track_version_control=track_version_control,
    )
    target_signature = _library_match_signature(title, artist, album)
    target_artists = await _artist_credit_match_values_cached(state, artist, artist_values_cache)
    if not normalized_title:
        return None
    for item in library_tracks:
        if (
            _library_match_title_key(
                item.title,
                item.artist,
                item.album,
                track_version_control=track_version_control,
            )
            != normalized_title
        ):
            continue
        item_artists = await _artist_credit_match_values_cached(
            state,
            item.artist,
            artist_values_cache,
        )
        if target_artists and not _artist_value_sets_match(item_artists, target_artists):
            continue
        if track_version_control:
            item_signature = _library_match_signature(
                item.title,
                item.artist,
                item.album,
                path=item.path,
            )
            if not strong_variants_match(target_signature, item_signature):
                continue
            if not await _library_collaboration_signatures_match(
                state,
                target_signature,
                item_signature,
                artist_values_cache=artist_values_cache,
            ):
                continue
        return item
    return None


def _library_match_signature(
    title: str | None,
    artist: str | None,
    album: str | None,
    *,
    path: str | None = None,
) -> TrackVariantSignature:
    library_path = Path(path) if path else None
    return build_track_variant_signature(
        title=title,
        artist=artist,
        album=album,
        file_name=library_path.name if library_path is not None else None,
        directories=(library_path.parent,) if library_path is not None else (),
    )


def _library_match_title_key(
    title: str | None,
    artist: str | None,
    album: str | None,
    *,
    track_version_control: bool,
) -> str:
    if not track_version_control:
        return normalize_metadata_match_text(title)
    return _library_match_signature(title, artist, album).normalized_base_title


async def _library_collaboration_signatures_match(
    state: AppState,
    left: TrackVariantSignature,
    right: TrackVariantSignature,
    *,
    artist_values_cache: dict[str, set[str]] | None,
) -> bool:
    if left.collaboration != right.collaboration:
        return False
    if not left.collaboration:
        return True
    if (
        len(left.artist_credits) < 2
        or len(right.artist_credits) < 2
        or len(left.artist_credits) != len(right.artist_credits)
    ):
        return False
    unmatched = list(right.artist_credits)
    for left_artist in left.artist_credits:
        left_values = await _artist_credit_match_values_cached(
            state,
            left_artist,
            artist_values_cache,
        )
        match_index = None
        for index, right_artist in enumerate(unmatched):
            right_values = await _artist_credit_match_values_cached(
                state,
                right_artist,
                artist_values_cache,
            )
            if left_values & right_values:
                match_index = index
                break
        if match_index is None:
            return False
        unmatched.pop(match_index)
    return not unmatched


async def _track_version_control_enabled(state: AppState) -> bool:
    settings = await state.repository.get_system_settings()
    return scraping_config_from_payload(settings).track_version_control


async def _match_active_download_task_item(
    state: AppState,
    title: str,
    artist: str | None,
) -> TorrentRecordItem | None:
    normalized_title = normalize_metadata_match_text(title)
    if not normalized_title:
        return None
    compact_title = _compact_search_text(normalized_title)
    for item in await state.repository.list_active_download_task_items():
        if not await _artist_matches(state, item.metadata_artist or item.artist, artist):
            continue
        for candidate in _download_task_item_titles(item):
            candidate_title = normalize_metadata_match_text(candidate)
            if not candidate_title:
                continue
            if candidate_title == normalized_title:
                return item
            if _normalized_contains(candidate_title, normalized_title, compact_title):
                return item
            candidate_compact = _compact_search_text(candidate_title)
            if _normalized_contains(normalized_title, candidate_title, candidate_compact):
                return item
    return None


def _download_task_item_titles(item: TorrentRecordItem) -> list[str]:
    values = [
        item.metadata_title,
        item.parsed_title,
        Path(item.file_name).stem,
    ]
    return [value for value in values if value]


def _playlist_track_can_start_download(track: PlaylistTrack) -> bool:
    if track.exists_in_library:
        return False
    status = track.download_status
    return status == "pending" or status in PLAYLIST_TRACK_RETRYABLE_STATUSES


def _playlist_track_log_text(track: PlaylistTrack) -> str:
    return (
        "{"
        f"id={track.id}, title={track.title!r}, artist={track.artist!r}, "
        f"album={track.album!r}, status={track.download_status!r}, "
        f"torrent_record_id={track.torrent_record_id!r}"
        "}"
    )


def _media_candidate_log_text(media: MediaCandidateResponse) -> str:
    return (
        "{"
        f"title={media.title!r}, artist={media.artist!r}, "
        f"album={media.album!r}, source={media.source!r}"
        "}"
    )


def _search_result_log_text(result: SearchResult) -> str:
    return (
        "{"
        f"title={result.title!r}, source={result.source!r}, "
        f"seeders={result.seeders}, size_bytes={result.size_bytes}"
        "}"
    )


async def _queue_playlist_tracks(
    state: AppState, playlist_id: int, tracks: list[PlaylistTrack], *, batch: bool
) -> int:
    resource_keys = {
        track.id: await _playlist_track_download_resource_keys(state, track)
        for track in tracks
        if _playlist_track_can_start_download(track)
    }
    queued = await state.repository.queue_playlist_tracks(playlist_id, resource_keys, batch=batch)
    if queued:
        await state.task_manager.wake()
        state.add_log(
            "playlist", f"Playlist tracks queued: playlist_id={playlist_id}, count={queued}"
        )
    return queued


async def _playlist_track_artist_queue_keys(
    state: AppState,
    track: PlaylistTrack,
) -> tuple[str, ...]:
    artist_names = split_artist_credit(track.artist)
    if not artist_names:
        return (f"track:{track.id}",)
    keys: list[str] = []
    for artist in artist_names:
        canonical = await state.artist_service.get_canonical_name(artist)
        normalized = normalize_artist_name(canonical or artist)
        compact = _compact_search_text(normalized)
        if compact and compact not in keys:
            keys.append(compact)
    return tuple(keys) or (f"track:{track.id}",)


async def _playlist_track_download_resource_keys(
    state: AppState,
    track: PlaylistTrack,
) -> tuple[str, ...]:
    artist_keys = await _playlist_track_artist_queue_keys(state, track)
    if not artist_keys:
        return (f"playlist-track:{track.id}",)
    return tuple(f"artist:{key}" for key in artist_keys)


def _site_resource_key(indexer: object, site_id: str) -> str:
    max_concurrency = (
        _optional_int(getattr(getattr(indexer, "config", None), "max_concurrency", 1)) or 1
    )
    max_concurrency = max(1, max_concurrency)
    return f"pool:{max_concurrency}:site:{site_id}"


async def _media_search_resource_key(state: AppState) -> str:
    settings = await state.repository.get_system_settings()
    search_settings = settings.get("search") if isinstance(settings, dict) else {}
    concurrency = (
        _optional_int(
            search_settings.get("metadata_concurrency")
            if isinstance(search_settings, dict)
            else None
        )
        or 3
    )
    concurrency = min(max(concurrency, 1), 20)
    return f"pool:{concurrency}:media-search"


async def _metadata_concurrency(state: AppState) -> int:
    settings = await state.repository.get_system_settings()
    search_settings = settings.get("search") if isinstance(settings, dict) else {}
    concurrency = (
        _optional_int(
            search_settings.get("metadata_concurrency")
            if isinstance(search_settings, dict)
            else None
        )
        or 3
    )
    return min(max(concurrency, 1), 20)


async def _update_playlist_download_completion(state: AppState, playlist_id: int) -> None:
    playlist = await state.repository.get_playlist(playlist_id)
    if playlist is None or playlist.status != "downloading":
        return
    if not await state.repository.finish_playlist_download_if_idle(playlist_id):
        return
    notification_task = asyncio.create_task(
        _send_playlist_download_completion_notification(state, playlist, playlist_id),
        name="musicpilot-playlist-download-notification",
    )
    state._background_tasks.add(notification_task)
    notification_task.add_done_callback(state._background_tasks.discard)


async def _send_playlist_download_completion_notification(
    state: AppState,
    playlist: Playlist,
    playlist_id: int,
) -> None:
    await asyncio.sleep(0)
    library_sync_tasks = tuple(
        task
        for task in state._background_tasks
        if task is not asyncio.current_task()
        and not task.done()
        and task.get_name() == "musicpilot-music-library-sync-after-refresh"
    )
    if library_sync_tasks:
        await asyncio.gather(*library_sync_tasks, return_exceptions=True)
    try:
        summary = await _playlist_download_notification_summary(
            state,
            playlist_id,
            playlist.last_download_started_at,
        )
        await _send_event_notifications(
            state,
            "playlist",
            None,
            playlist_summary=summary,
            playlist_name=playlist.name,
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "notify",
            f"歌单下载完成汇总或通知发送异常：歌单={playlist.name}，异常={exc}",
            "WARNING",
        )
        return
    state.add_log(
        "playlist",
        "Playlist download finished: "
        f"playlist_id={playlist_id}, torrents={summary.torrent_count}, "
        f"size_bytes={summary.size_bytes or 0}, songs={summary.song_count}, "
        f"added={summary.playlist_added_count}",
    )


async def _check_and_download_playlist_track(
    state: AppState,
    track_id: int,
) -> str:
    track = await state.repository.get_playlist_track(track_id)
    if track is None:
        return "failed"
    state.add_log("playlist", f"Playlist track processing: {_playlist_track_log_text(track)}")

    library_tracks = await state.repository.list_music_library_tracks()
    track_version_control = await _track_version_control_enabled(state)
    match = await _match_library_track(
        state,
        track.title,
        track.artist,
        library_tracks,
        album=track.album,
        track_version_control=track_version_control,
    )
    if match is not None:
        await state.repository.update_playlist_track(
            track.id,
            exists_in_library=True,
            matched_library_track_id=match.id,
            download_status="existing",
            last_checked_at=datetime.now(UTC),
            last_error=None,
        )
        state.add_log(
            "playlist",
            "Playlist track exists in library: "
            f"track={_playlist_track_log_text(track)}, library_id={match.id}",
        )
        await _trigger_playlist_library_auto_sync(state, track.playlist_id)
        return "existing"

    active_item = await _match_active_download_task_item(state, track.title, track.artist)
    if active_item is not None:
        task = await state.repository.get_download_task(active_item.torrent_record_id)
        if task is not None:
            await _bind_playlist_track_to_task(
                state,
                track.id,
                task,
                last_error=f"已绑定到下载任务 #{task.id}。",
            )
            state.add_log(
                "playlist",
                "Playlist track bound to existing task: "
                f"track={_playlist_track_log_text(track)}, task_id={task.id}, "
                f"item_id={active_item.id}, task_status={task.status}",
            )
            return _playlist_download_status_for_task(task)

    return await _execute_playlist_download(state, track)


async def _execute_playlist_download(
    state: AppState,
    track: PlaylistTrack,
) -> str:
    try:
        await state.repository.update_playlist_track(
            track.id,
            download_status="searching",
            last_checked_at=datetime.now(UTC),
            last_download_attempt_at=datetime.now(UTC),
            last_error=None,
        )
        state.add_log(
            "playlist",
            f"Playlist track search started: {_playlist_track_log_text(track)}",
        )
        last_error: str | None = None
        candidate_count = 0
        seen: set[tuple[str, str]] = set()
        settings = await state.repository.get_system_settings()
        max_size_bytes = int(settings["search"]["auto_select_max_size_mb"]) * 1024**2
        scraping = scraping_config_from_payload(settings)
        include_target_paths = scraping.enabled and scraping.ai_enabled
        for media in await _playlist_media_candidates(state, track):
            async for site_name, results in _iter_metadata_download_results_by_site(
                state, media, track, max_size_bytes, include_target_paths=include_target_paths,
            ):
                candidates = [result for result in results if result.identity_key not in seen]
                seen.update(result.identity_key for result in candidates)
                candidate_count += len(candidates)
                state.add_log(
                    "playlist",
                    "Playlist site candidate results: "
                    f"track={_playlist_track_log_text(track)}, site={site_name}, "
                    f"media={_media_candidate_log_text(media)}, candidates={len(candidates)}",
                )
                for index, result in enumerate(candidates, start=1):
                    state.add_log(
                        "playlist",
                        "Playlist candidate trying: "
                        f"track={_playlist_track_log_text(track)}, "
                        f"site={site_name}, index={index}/{len(candidates)}, "
                        f"media={_media_candidate_log_text(media)}, "
                        f"result={_search_result_log_text(result)}",
                    )
                    try:
                        task = await _try_playlist_candidate_download(
                            state, track, result, media, max_size_bytes
                        )
                    except Exception as exc:  # noqa: BLE001
                        last_error = str(exc)
                        state.add_log(
                            "playlist",
                            f"Playlist candidate skipped for {track.title}: {exc}",
                            "WARNING",
                        )
                        continue
                    if task is not None:
                        return _playlist_download_status_for_task(task)
                state.add_log(
                    "playlist",
                    "Playlist site candidates did not match; trying next priority site: "
                    f"track={_playlist_track_log_text(track)}, site={site_name}",
                )
        await state.repository.update_playlist_track(
            track.id,
            download_status="not_found",
            last_error=last_error or "No candidate torrent contains the target track.",
        )
        state.add_log(
            "playlist",
            "Playlist track not found in candidate torrents: "
            f"track={_playlist_track_log_text(track)}, tried={candidate_count}, "
            f"last_error={last_error or ''}",
            "WARNING",
        )
        return "not_found"
    except Exception as exc:  # noqa: BLE001
        await state.repository.update_playlist_track(
            track.id,
            download_status="failed",
            last_error=str(exc),
        )
        state.add_log(
            "playlist",
            f"Playlist track download failed: track={_playlist_track_log_text(track)}, error={exc}",
            "ERROR",
        )
        return "failed"


async def _playlist_media_candidates(
    state: AppState,
    track: PlaylistTrack,
) -> list[MediaCandidateResponse]:
    query = str(track.title or "").strip()
    artist = _optional_string(track.artist)
    aggregated = await _search_media_candidates(
        state,
        query,
        10,
        artist=artist,
        log_category="playlist",
        use_task_manager=False,
    )
    matched = [
        candidate
        for candidate in aggregated
        if await _artist_matches(state, candidate.artist, track.artist)
    ]
    fallback = _playlist_media_candidate(track)
    state.add_log(
        "playlist",
        f"Playlist metadata candidates: track={_playlist_track_log_text(track)}, "
        f"aggregated={len(aggregated)}, artist_matched={len(matched)}",
    )
    if track.artist:
        return (matched or [fallback])[:10]
    return (aggregated or [fallback])[:10]


async def _iter_metadata_download_results_by_site(
    state: AppState,
    media: MediaCandidateResponse,
    track: PlaylistTrack,
    max_size_bytes: int,
    *,
    include_target_paths: bool = False,
) -> AsyncIterator[tuple[str, list[SearchResult]]]:
    keywords = _metadata_search_keywords(media)
    if not keywords:
        return
    agent = await _search_agent_for(state, media)
    if agent:
        agent.target["playlist_track"] = {
            "title": track.title, "artist": track.artist, "album": track.album,
        }
    exclude = await _get_exclude_keywords(state)
    minimum_seeders = await _get_minimum_seeders(state)
    for indexer in state.indexers:
        site_name = str(getattr(indexer, "name", "unknown"))
        try:
            _source, results = await _search_site_candidates(
                state, indexer, media, keywords, 50, use_task_manager=False
            )
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "playlist", f"Playlist track search failed: {site_name}: {exc}", "WARNING"
            )
            continue
        deduped = _filter_by_minimum_seeders(
            _filter_by_exclude_keywords(_dedupe_results(results), exclude), minimum_seeders
        )
        if max_size_bytes:
            deduped = [
                item for item in deduped
                if item.size_bytes is None or item.size_bytes <= max_size_bytes
            ]
        if agent:
            ranked = await agent.candidates(
                deduped, select=True, include_target_paths=include_target_paths,
            )
            state.add_log(
                "playlist", f"AI 选种：{site_name}，按顺序尝试 {len(ranked)} 个候选"
            )
        else:
            filtered = await _filter_by_artist_with_aliases(state, deduped, media.artist)
            ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)
        state.add_log(
            "search",
            "Playlist site search completed: "
            f"media={_media_candidate_log_text(media)}, site={site_name}, raw={len(results)}, "
            f"candidates={len(ranked)}",
        )
        if ranked:
            yield site_name, ranked


async def _try_playlist_candidate_download(
    state: AppState,
    track: PlaylistTrack,
    result: SearchResult,
    media: MediaCandidateResponse,
    max_size_bytes: int,
) -> TorrentRecord | None:
    resource = _search_result_response(result).model_dump()
    state.add_log(
        "playlist",
        "Playlist candidate task creating: "
        f"track={_playlist_track_log_text(track)}, result={_search_result_log_text(result)}",
    )
    task = await state.repository.create_download_task(
        resource=resource,
        media_metadata=media.model_dump(),
        selected_site_ids=[],
        category="MusicPilot",
        status="pre_scraping",
        payload={
            "purpose": "playlist_candidate",
            "playlist_track_id": track.id,
        },
    )
    state._active_playlist_candidate_ids.add(task.id)
    submitted = False
    try:
        torrent_data = await _download_playlist_candidate_torrent_file(state, resource)
        target_path = result.playlist_target_path
        files = _torrent_preview_files(torrent_data) if max_size_bytes or target_path else []
        if max_size_bytes:
            if not files or any(item.size_bytes is None or item.size_bytes < 0 for item in files):
                raise ValueError("无法核实种子大小，已跳过该候选。")
            if sum(item.size_bytes or 0 for item in files) > max_size_bytes:
                raise ValueError("种子文件总大小超过自动选种上限。")
        state.add_log(
            "playlist",
            "Playlist candidate torrent downloaded: "
            f"task={task.id}, bytes={len(torrent_data)}, title={task.name}",
        )
        item_ids = await _record_submitted_torrent_items(
            state,
            task.id,
            torrent_data,
            playlist_track_id=None,
        )
        state.add_log(
            "playlist",
            "Playlist candidate torrent parsed: "
            f"task={task.id}, audio_items={len(item_ids)}, "
            f"track={_playlist_track_log_text(track)}",
        )
        if not item_ids:
            state.add_log(
                "playlist",
                f"Playlist candidate has no audio items: task={task.id}, title={task.name}",
                "WARNING",
            )
            return None
        item_id = await _playlist_candidate_path_item_id(state, task.id, target_path, files)
        if item_id is None:
            item_id = await _scrape_playlist_candidate_items(state, task, track, item_ids)
        if item_id is None:
            state.add_log(
                "playlist",
                f"Playlist candidate rejected: task={task.id}, track={track.title}",
            )
            return None
        bound_item = await state.repository.update_download_task_item(
            item_id, playlist_track_id=track.id,
        )
        if bound_item is None:
            raise ValueError("歌单目标音频明细已不存在。")
        submitted_task = await _submit_playlist_candidate_to_downloader(
            state, task, resource, torrent_data,
        )
        submitted = True
        await _bind_playlist_track_to_task(state, track.id, submitted_task, last_error=None)
        state.add_log(
            "playlist",
            f"Playlist candidate accepted: task={submitted_task.id}, track={track.title}, "
            f"item={item_id}",
        )
        return submitted_task
    finally:
        state._active_playlist_candidate_ids.discard(task.id)
        if not submitted:
            cleanup_task = _schedule_playlist_candidate_cleanup(
                state,
                task.id,
                reason="Playlist candidate was not submitted.",
            )
            await asyncio.shield(cleanup_task)


def _schedule_playlist_candidate_cleanup(
    state: AppState,
    task_id: int,
    *,
    reason: str,
) -> asyncio.Task[None]:
    existing = state._playlist_candidate_cleanup_tasks.get(task_id)
    if existing is not None and not existing.done():
        return existing
    cleanup_task = asyncio.create_task(
        _cleanup_playlist_candidate(state, task_id, reason=reason),
        name=f"musicpilot-playlist-candidate-cleanup-{task_id}",
    )
    state._playlist_candidate_cleanup_tasks[task_id] = cleanup_task
    state._background_tasks.add(cleanup_task)

    def cleanup_done(completed: asyncio.Task[None]) -> None:
        state._background_tasks.discard(completed)
        if state._playlist_candidate_cleanup_tasks.get(task_id) is completed:
            state._playlist_candidate_cleanup_tasks.pop(task_id, None)

    cleanup_task.add_done_callback(cleanup_done)
    return cleanup_task


async def _cleanup_playlist_candidate(
    state: AppState,
    task_id: int,
    *,
    reason: str,
) -> None:
    last_error = ""
    for attempt, delay in enumerate(PLAYLIST_CANDIDATE_CLEANUP_RETRY_DELAYS, start=1):
        if delay:
            await asyncio.sleep(delay)
        try:
            task = await state.repository.get_download_task(task_id)
            if task is None:
                return
            if task.submitted_at is not None or not _is_pending_hash(task.torrent_hash):
                return
            await state.repository.update_download_task(
                task_id,
                status="candidate_cleaning",
                last_error=None,
            )
            await state.repository.delete_download_task(task_id)
            state.add_log(
                "playlist",
                f"Playlist candidate cleaned: task={task_id}, reason={reason}",
            )
            return
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc) or exc.__class__.__name__
            state.add_log(
                "playlist",
                "Playlist candidate cleanup failed: "
                f"task={task_id}, attempt={attempt}/"
                f"{len(PLAYLIST_CANDIDATE_CLEANUP_RETRY_DELAYS)}, error={last_error}",
                "WARNING",
            )
    try:
        await state.repository.update_download_task(
            task_id,
            status="candidate_cleanup_failed",
            last_error=last_error or reason,
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "playlist",
            f"Playlist candidate cleanup status update failed: task={task_id}, error={exc}",
            "ERROR",
        )


async def _cleanup_stale_playlist_candidates(state: AppState) -> None:
    cutoff = datetime.now(UTC) - timedelta(seconds=PLAYLIST_CANDIDATE_STALE_SECONDS)
    cleanup_tasks: list[asyncio.Task[None]] = []
    for task in await state.repository.list_download_tasks():
        if task.id in state._active_playlist_candidate_ids:
            continue
        active_cleanup = state._playlist_candidate_cleanup_tasks.get(task.id)
        if active_cleanup is not None and not active_cleanup.done():
            continue
        if task.submitted_at is not None or not _is_pending_hash(task.torrent_hash):
            continue
        payload = task.payload if isinstance(task.payload, dict) else {}
        is_candidate = payload.get("purpose") == "playlist_candidate"
        updated_at = task.updated_at
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        else:
            updated_at = updated_at.astimezone(UTC)
        stale = updated_at <= cutoff
        should_cleanup = is_candidate and (
            task.status == "candidate_cleanup_failed"
            or (stale and task.status in {"pre_scraping", "candidate_cleaning"})
        )
        if not should_cleanup and stale and task.status == "queued":
            items = await state.repository.list_download_task_items(task.id)
            should_cleanup = bool(items) and all(
                item.status in DOWNLOAD_ITEM_SCRAPE_DONE_STATUSES for item in items
            )
        if not should_cleanup:
            continue
        cleanup_tasks.append(
            _schedule_playlist_candidate_cleanup(
                state,
                task.id,
                reason="Stale playlist candidate reconciliation.",
            )
        )
    if cleanup_tasks:
        await asyncio.gather(*cleanup_tasks)


async def _cleanup_playlist_candidates_periodically(state: AppState) -> None:
    while True:
        await asyncio.sleep(PLAYLIST_CANDIDATE_CLEANUP_INTERVAL_SECONDS)
        try:
            await _cleanup_stale_playlist_candidates(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "playlist",
                f"Playlist candidate reconciliation failed: {exc}",
                "ERROR",
            )


async def _download_playlist_candidate_torrent_file(
    state: AppState,
    resource: dict[str, Any],
) -> bytes:
    download_url = str(resource.get("download_url") or "")
    site = await _match_torrent_site(state, resource, [])
    if site is None:
        raise RuntimeError("Playlist download requires a parsable torrent file.")
    state.add_log(
        "playlist",
        "Playlist candidate torrent downloading: "
        f"site={site.name}, title={resource.get('title') or ''}",
    )
    proxy_url = await _resolve_proxy_for_site(state, site)
    return await _download_torrent_for_site(
        state,
        download_url,
        site,
        proxy_url=proxy_url,
    )


async def _playlist_candidate_path_item_id(
    state: AppState, task_id: int, path: str | None, files: list[TorrentFileResponse],
) -> int | None:
    if not path or "\\" in path or re.match(r"^[A-Za-z]:", path):
        return None
    if any(part in {"", ".", ".."} for part in path.split("/")):
        return None
    if sum(file.path == path for file in files) != 1:
        return None
    items = await state.repository.list_download_task_items(task_id)
    matches = [item.id for item in items if item.file_path == path]
    if len(matches) != 1:
        return None
    state.add_log("playlist", f"AI 选种路径已核实：task={task_id}, item={matches[0]}, path={path}")
    return matches[0]


async def _scrape_playlist_candidate_items(
    state: AppState,
    task: TorrentRecord,
    track: PlaylistTrack,
    item_ids: list[int],
) -> int | None:
    state.add_log(
        "playlist",
        "Playlist candidate pre-scraping started: "
        f"task={task.id}, items={len(item_ids)}, track={_playlist_track_log_text(track)}",
    )

    for item_id in item_ids:
        try:
            item = await state.task_manager.run_exclusive(
                task_type="DOWNLOAD_ITEM_SCRAPE",
                resource_keys=[f"download-item:{item_id}"],
                payload={
                    "torrent_record_id": task.id,
                    "item_id": item_id,
                },
                runner=lambda item_id=item_id: _scrape_download_task_item(state, item_id),
                wait_log_message="Playlist candidate metadata scraping waiting for resources.",
            )
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "playlist",
                f"Playlist candidate item scrape failed: task={task.id}, error={exc}",
                "WARNING",
            )
            continue
        if item is None:
            continue
        if not await _download_task_item_matches_playlist_track(state, item, track):
            continue
        state.add_log(
            "playlist",
            "Playlist candidate target matched: "
            f"task={task.id}, item_id={item.id}, "
            f"track={_playlist_track_log_text(track)}, "
            f"item_title={item.metadata_title or item.parsed_title or item.file_name}",
        )
        return item.id
    state.add_log(
        "playlist",
        "Playlist candidate pre-scraping completed without target: "
        f"task={task.id}, track={_playlist_track_log_text(track)}",
    )
    return None


async def _submit_playlist_candidate_to_downloader(
    state: AppState,
    task: TorrentRecord,
    resource: dict[str, Any],
    torrent_data: bytes,
) -> TorrentRecord:
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        raise RuntimeError("No downloader is configured.")
    category = str((task.payload or {}).get("category") or "MusicPilot")
    matched = await state.repository.update_download_task(
        task.id,
        status="candidate_matched",
        last_error=None,
    )
    if matched is not None:
        task = matched
    state.add_log(
        "playlist",
        "Playlist candidate submitting to downloader: "
        f"task={task.id}, category={category}, title={task.name}",
    )
    torrent_hash = await state.downloader.add_torrent_file(
        torrent_data,
        filename=_torrent_filename(resource, str(resource.get("download_url") or "")),
        category=category,
    )
    default_downloader = await state.repository.default_downloader()
    updated = await state.repository.update_download_task(
        task.id,
        status="submitted",
        downloader_id=default_downloader.id if default_downloader else None,
        submitted_at=datetime.now(UTC),
        torrent_hash=torrent_hash,
    )
    await _send_event_notifications(state, "download", updated or task)
    state.add_log(
        "playlist",
        f"Playlist candidate submitted to downloader: task={task.id}, torrent_hash={torrent_hash}",
    )
    return updated or task


async def _download_task_item_matches_playlist_track(
    state: AppState,
    item: TorrentRecordItem,
    track: PlaylistTrack,
) -> bool:
    if not await _artist_matches(state, item.metadata_artist or item.artist, track.artist):
        return False
    normalized_title = normalize_metadata_match_text(track.title)
    if not normalized_title:
        return False
    compact_title = _compact_search_text(normalized_title)
    for candidate in _download_task_item_titles(item):
        candidate_title = normalize_metadata_match_text(candidate)
        if not candidate_title:
            continue
        if candidate_title == normalized_title:
            return True
        if _normalized_contains(candidate_title, normalized_title, compact_title):
            return True
    return False


async def _bind_playlist_track_to_task(
    state: AppState,
    track_id: int,
    task: TorrentRecord,
    *,
    last_error: str | None,
) -> None:
    track = await state.repository.get_playlist_track(track_id)
    if track is None:
        return
    await state.repository.update_playlist_track(
        track_id,
        exists_in_library=False,
        matched_library_track_id=None,
        download_status=_playlist_download_status_for_task(task),
        torrent_record_id=task.id,
        last_checked_at=datetime.now(UTC),
        last_download_attempt_at=datetime.now(UTC),
        last_error=last_error,
    )
    if track.exists_in_library:
        await _trigger_playlist_library_auto_sync(state, track.playlist_id)


async def _sync_interrupted_system_task(state: AppState, task: SystemTask) -> None:
    payload = task.payload or {}
    reason = "任务已中断。"
    if task.task_type == "PLAYLIST_TRACK_DOWNLOAD":
        playlist_id = _optional_int(payload.get("playlist_id"))
        track_id = _optional_int(payload.get("track_id"))
        if track_id is None:
            return
        track = await state.repository.get_playlist_track(track_id)
        if track is None:
            return
        await state.repository.update_playlist_track(
            track.id,
            download_status="interrupted",
            last_checked_at=datetime.now(UTC),
            last_error=reason,
        )
        await _update_playlist_download_completion(state, playlist_id or track.playlist_id)
        return
    if task.task_type in {"DOWNLOAD_ITEM_SCRAPE", "FILE_ORGANIZE"}:
        item_id = _optional_int(payload.get("item_id"))
        task_id = _optional_int(payload.get("torrent_record_id"))
        if payload.get("mode") == "reviewed_download" and task_id is not None:
            record = await state.repository.get_download_task(task_id)
            if record and _download_task_generation(record) == payload["torrent_record_generation"]:
                await state.repository.settle_failed_file_tasks(
                    record, _download_task_generation(record),
                )
                await _finalize_download_refresh_if_ready(state, task_id)
            return
        if item_id is not None:
            await state.repository.update_download_task_item(
                item_id,
                status="interrupted",
                last_error=reason,
            )
        if task_id is not None:
            record = await state.repository.update_download_task(
                task_id,
                status="interrupted",
                last_error=reason,
            )
            if record is not None:
                await _sync_playlist_tracks_for_download_task(state, record)
        return
    if task.task_type in {TORRENT_SCRAPE, TORRENT_ORGANIZE, "DOWNLOAD_FINALIZE_LIBRARY"}:
        task_id = _optional_int(payload.get("torrent_record_id"))
        record = await state.repository.get_download_task(task_id) if task_id else None
        if record and (record.payload or {}).get("ai_torrent_files"):
            if _download_task_generation(record) == payload.get("torrent_record_generation"):
                updated = await state.repository.fail_torrent_processing(
                    record.id, record.created_at, int(record.payload.get("ai_torrent_retry", 0)),
                    "interrupted", reason,
                )
                if updated:
                    await _sync_playlist_tracks_for_download_task(state, updated)
            return
    if task.task_type == "DOWNLOAD_REFRESH_LIBRARY":
        task_id = _optional_int(payload.get("torrent_record_id"))
        if task_id is None:
            return
        record = await state.repository.update_download_task(
            task_id,
            status="interrupted",
            last_error=reason,
        )
        if record is not None:
            await _sync_playlist_tracks_for_download_task(state, record)


def _playlist_download_status_for_task(task: TorrentRecord) -> str:
    if task.status in {
        "submitted",
        "downloading",
        "completed",
        "refreshing_library",
        "library_refreshed",
        "source_directory_not_found",
        "failed",
        "deleted",
        "interrupted",
    }:
        return task.status
    return "submitted" if task.status == "queued" else task.status


async def _sync_playlist_tracks_for_download_task(
    state: AppState,
    task: TorrentRecord,
) -> None:
    status = _playlist_download_status_for_task(task)
    last_error = (
        task.last_error
        if status in {"failed", "deleted", "interrupted", "source_directory_not_found"}
        else None
    )
    frozen = (task.payload or {}).get("ai_torrent_files")
    batch_item_ids = None
    if isinstance(frozen, dict) and status in {
        "library_refreshed", "library_refresh_skipped", "failed",
    }:
        batch_item_ids = {int(key) for key in frozen}
    playlist_ids = await state.repository.sync_playlist_download_status(
        task.id, status, last_error, batch_item_ids=batch_item_ids,
    )
    for playlist_id in playlist_ids:
        await _update_playlist_download_completion(state, playlist_id)


async def _mark_playlist_tracks_for_deleted_download_task(
    state: AppState,
    task_id: int,
) -> None:
    playlist_ids = await state.repository.sync_playlist_download_status(
        task_id, "deleted", "下载任务已删除。"
    )
    for playlist_id in playlist_ids:
        await _update_playlist_download_completion(state, playlist_id)


def _playlist_media_candidate(track: PlaylistTrack) -> MediaCandidateResponse:
    source = track.platform
    if source == "manual":
        source = _optional_string((track.raw_payload or {}).get("provider")) or source
    return MediaCandidateResponse(
        title=track.title,
        artist=track.artist,
        album=track.album,
        albums=[track.album] if track.album else [],
        source=source,
        external_id=track.external_id,
    )


def _oauth_html(title: str, message: str, *, status_code: int = 200) -> HTMLResponse:
    body = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title></head>"
        '<body style="font-family: sans-serif; padding: 32px;">'
        f"<h1>{escape(title)}</h1><p>{escape(message)}</p>"
        "</body></html>"
    )
    return HTMLResponse(body, status_code=status_code)


async def _search_indexer(
    state: AppState,
    indexer: object,
    query: str,
    limit: int,
) -> tuple[str, tuple[SearchResult, ...]]:
    site_id = str(getattr(getattr(indexer, "config", None), "site_id", "") or indexer.name)
    site_name = str(getattr(indexer, "name", site_id))
    task_id = await state.task_manager.enqueue(
        TaskCreate(
            task_type="SEARCH_SITE",
            resource_keys=[_site_resource_key(indexer, site_id)],
            payload={
                "site_id": site_id,
                "site_name": site_name,
                "query": query,
                "limit": limit,
            },
        )
    )
    task = await state.task_manager.wait_for_task(task_id)
    if task.status != "SUCCEEDED":
        raise RuntimeError(task.error_message or f"Site search failed: {site_name}")
    results = tuple(
        _search_result_from_payload(item)
        for item in (task.result or {}).get("results", [])
        if isinstance(item, dict)
    )
    return str((task.result or {}).get("source") or site_name), results


async def _search_site_candidates(
    state: AppState,
    indexer: object,
    media: MediaCandidateResponse,
    keywords: list[str],
    limit: int,
    *,
    use_task_manager: bool = True,
) -> tuple[str, tuple[SearchResult, ...]]:
    site_id = str(getattr(getattr(indexer, "config", None), "site_id", "") or indexer.name)
    site_name = str(getattr(indexer, "name", site_id))
    resource_keys = [_site_resource_key(indexer, site_id)]
    if not use_task_manager:
        source, results_list, errors = await state.task_manager.run_exclusive(
            task_type="SEARCH_SITE_CANDIDATES",
            resource_keys=resource_keys,
            payload={
                "site_id": site_id,
                "site_name": site_name,
                "media": media.model_dump(),
                "keywords": keywords,
                "limit": limit,
            },
            runner=lambda: _search_site_candidates_direct(indexer, keywords, limit),
            wait_log_message="Playlist site candidate search waiting for resources.",
        )
        for error in errors:
            state.add_log(
                "playlist",
                f"Playlist site candidate search failed: site={site_name}, error={error}",
                "WARNING",
            )
        results = tuple(results_list)
        state.add_log(
            "search",
            "Playlist site candidate search completed: "
            f"site={site_name}, media={_media_candidate_log_text(media)}, raw={len(results)}",
        )
        return source, results
    task_id = await state.task_manager.enqueue(
        TaskCreate(
            task_type="SEARCH_SITE_CANDIDATES",
            resource_keys=resource_keys,
            payload={
                "site_id": site_id,
                "site_name": site_name,
                "media": media.model_dump(),
                "keywords": keywords,
                "limit": limit,
            },
        )
    )
    task = await state.task_manager.wait_for_task(task_id)
    if task.status != "SUCCEEDED":
        raise RuntimeError(task.error_message or f"Site candidate search failed: {site_name}")
    result_payload = task.result or {}
    for error in result_payload.get("errors", []):
        state.add_log(
            "playlist",
            f"Playlist site candidate search failed: site={site_name}, error={error}",
            "WARNING",
        )
    results = tuple(
        _search_result_from_payload(item)
        for item in result_payload.get("results", [])
        if isinstance(item, dict)
    )
    state.add_log(
        "search",
        "Playlist site candidate search completed: "
        f"site={site_name}, media={_media_candidate_log_text(media)}, raw={len(results)}",
    )
    return str(result_payload.get("source") or site_name), results


async def _search_site_candidates_direct(
    indexer: object,
    keywords: list[str],
    limit: int,
) -> tuple[str, list[SearchResult], list[str]]:
    site_name = str(getattr(indexer, "name", ""))
    results: list[SearchResult] = []
    errors: list[str] = []
    for keyword in keywords:
        try:
            keyword_results = await indexer.search(keyword, limit=limit)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{keyword}: {exc}")
            continue
        results.extend(keyword_results)
    return site_name, results, errors


async def _search_media_candidate_page(
    state: AppState,
    query: str,
    *,
    artist: str | None = None,
    offset: int = 0,
    log_category: str,
) -> tuple[list[MediaCandidateResponse], int | None, bool]:
    page_size = 100
    track_version_control = await _track_version_control_enabled(state)
    task_id = await state.task_manager.enqueue(
        TaskCreate(
            task_type="SEARCH_MEDIA",
            resource_keys=[await _media_search_resource_key(state)],
            payload={
                "query": query,
                "artist": artist,
                "page_size": page_size,
                "offset": offset,
                "log_category": log_category,
                "track_version_control": track_version_control,
            },
        )
    )
    task = await state.task_manager.wait_for_task(task_id)
    if task.status != "SUCCEEDED":
        raise RuntimeError(task.error_message or f"Media search failed: {query or artist}")
    result = task.result or {}
    candidates: list[MediaCandidateResponse] = []
    for item in result.get("candidates", []):
        if not isinstance(item, dict):
            continue
        candidates.append(MediaCandidateResponse(**item))
    candidates = await _add_media_candidate_library_status(
        state,
        candidates,
        track_version_control=track_version_control,
    )
    next_offset = _optional_int(result.get("next_offset"))
    has_more = bool(result.get("has_more")) and next_offset is not None
    return candidates, next_offset, has_more


async def _search_media_candidate_page_direct(
    state: AppState,
    query: str,
    *,
    artist: str | None = None,
    page_size: int = 100,
    offset: int = 0,
    track_version_control: bool = False,
) -> tuple[list[MediaCandidateResponse], int | None, bool]:
    for provider in state.metadata.providers:
        search_page = getattr(provider, "search_page", None)
        if search_page is None:
            continue
        try:
            page = await search_page(
                query,
                artist=artist,
                limit=min(max(page_size, 1), 100),
                offset=max(offset, 0),
            )
        except Exception as exc:  # noqa: BLE001
            state.add_log("metadata", f"Metadata provider failed: {exc}", "WARNING")
            continue
        aggregated = _aggregate_media_candidates(
            list(page.candidates),
            limit=None,
            track_version_control=track_version_control,
        )
        return aggregated, page.next_offset, page.has_more
    return [], None, False


async def _search_media_candidates(
    state: AppState,
    query: str,
    limit: int,
    *,
    artist: str | None = None,
    log_category: str,
    use_task_manager: bool = True,
) -> list[MediaCandidateResponse]:
    track_version_control = await _track_version_control_enabled(state)
    if not use_task_manager:
        candidates = await state.task_manager.run_exclusive(
            task_type="SEARCH_MEDIA",
            resource_keys=[await _media_search_resource_key(state)],
            payload={
                "query": query,
                "artist": artist,
                "limit": limit,
                "log_category": log_category,
            },
            runner=lambda: _search_media_candidates_direct(
                state,
                query,
                limit,
                artist=artist,
                track_version_control=track_version_control,
            ),
            wait_log_message="Playlist metadata search waiting for media-search resource.",
        )
        return await _add_media_candidate_library_status(
            state,
            candidates,
            track_version_control=track_version_control,
        )
    task_id = await state.task_manager.enqueue(
        TaskCreate(
            task_type="SEARCH_MEDIA",
            resource_keys=[await _media_search_resource_key(state)],
            payload={
                "query": query,
                "artist": artist,
                "limit": limit,
                "log_category": log_category,
                "track_version_control": track_version_control,
            },
        )
    )
    task = await state.task_manager.wait_for_task(task_id)
    if task.status != "SUCCEEDED":
        raise RuntimeError(task.error_message or f"Media search failed: {query}")
    candidates: list[MediaCandidateResponse] = []
    for item in (task.result or {}).get("candidates", []):
        if not isinstance(item, dict):
            continue
        candidates.append(MediaCandidateResponse(**item))
    return await _add_media_candidate_library_status(
        state,
        candidates,
        track_version_control=track_version_control,
    )


async def _search_media_candidates_direct(
    state: AppState,
    query: str,
    limit: int,
    *,
    artist: str | None = None,
    track_version_control: bool = False,
) -> list[MediaCandidateResponse]:
    candidates: list[MediaCandidate] = []
    for provider in state.metadata.providers:
        search = getattr(provider, "search", None)
        if search is None:
            continue
        try:
            search_limit = min(max(limit * 5, limit), 50)
            if artist:
                provider_candidates = await search(query, artist=artist, limit=search_limit)
            else:
                provider_candidates = await search(query, limit=search_limit)
        except Exception as exc:  # noqa: BLE001
            state.add_log("metadata", f"Metadata provider failed: {exc}", "WARNING")
            continue
        candidates.extend(provider_candidates)
        if len(candidates) >= limit:
            break
    return _aggregate_media_candidates(
        candidates,
        limit=limit,
        track_version_control=track_version_control,
    )


async def _add_media_candidate_library_status(
    state: AppState,
    candidates: list[MediaCandidateResponse],
    *,
    track_version_control: bool = False,
) -> list[MediaCandidateResponse]:
    if not candidates:
        return candidates
    try:
        library_tracks = await state.repository.list_music_library_tracks()
        tracks_by_title = _music_library_tracks_by_normalized_title(
            library_tracks,
            track_version_control=track_version_control,
        )
        artist_values_cache: dict[str, set[str]] = {}
        enriched: list[MediaCandidateResponse] = []
        for candidate in candidates:
            normalized_title = _library_match_title_key(
                candidate.title,
                candidate.artist,
                candidate.album,
                track_version_control=track_version_control,
            )
            match = await _match_library_track(
                state,
                candidate.title,
                candidate.artist,
                list(tracks_by_title.get(normalized_title, ())),
                album=candidate.album,
                artist_values_cache=artist_values_cache,
                track_version_control=track_version_control,
            )
            enriched.append(
                candidate.model_copy(update={"exists_in_library": match is not None})
            )
        return enriched
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "library",
            f"Media candidate library status failed: {exc}",
            "WARNING",
        )
        return candidates


async def _submit_download_request(state: AppState, payload: DownloadRequest) -> DownloadResponse:
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        state.add_log(
            "download",
            f"Download rejected: no downloader for {payload.title}",
            "ERROR",
        )
        raise HTTPException(status_code=503, detail="No downloader is configured.")
    resource = (payload.resource or SearchResultResponse(**payload.model_dump())).model_dump()
    media_metadata = payload.media_metadata.model_dump() if payload.media_metadata else {}
    task = await state.repository.create_download_task(
        resource=resource,
        media_metadata=media_metadata,
        selected_site_ids=payload.selected_site_ids,
        category=payload.category,
    )
    try:
        submitted = await _submit_torrent_to_downloader(
            state,
            resource,
            payload.selected_site_ids,
            payload.category,
        )
    except Exception as exc:  # noqa: BLE001
        await state.repository.update_download_task(
            task.id,
            status="failed",
            last_error=str(exc),
        )
        raise HTTPException(status_code=502, detail=f"Downloader submit failed: {exc}") from exc
    default_downloader = await state.repository.default_downloader()
    task_changes: dict[str, object] = {
        "status": "submitted",
        "downloader_id": default_downloader.id if default_downloader else None,
        "submitted_at": datetime.now(UTC),
    }
    if submitted.torrent_hash:
        task, claimed = await state.repository.claim_download_task_hash(
            task.id,
            torrent_hash=submitted.torrent_hash,
            **task_changes,
        )
    else:
        task = await state.repository.update_download_task(task.id, **task_changes)
        claimed = True
    if task is None:
        raise HTTPException(status_code=409, detail="Download task no longer exists.")
    if not claimed:
        state.add_log(
            "download",
            f"Download task already exists: task_id={task.id}, title={payload.title}",
        )
        return DownloadResponse(
            status="existing",
            task_id=task.id,
            torrent_hash=task.torrent_hash,
        )
    item_ids = await _record_submitted_torrent_items(
        state,
        task.id,
        submitted.torrent_data,
    )
    await _schedule_download_task_item_scraping(state, task.id, item_ids)
    await _send_event_notifications(state, "download", task)
    state.add_log("download", f"Download submitted: {payload.title}")
    return DownloadResponse(
        status="submitted",
        task_id=task.id,
        torrent_hash=submitted.torrent_hash or None,
    )


def _find_indexer(state: AppState, site_id: str) -> object | None:
    for indexer in state.indexers:
        config = getattr(indexer, "config", None)
        if str(getattr(config, "site_id", "")) == site_id:
            return indexer
        if str(getattr(indexer, "name", "")) == site_id:
            return indexer
    return None


def _search_result_payload(result: SearchResult) -> dict[str, object]:
    return {
        "title": result.title,
        "download_url": result.download_url,
        "source": result.source,
        "seeders": result.seeders,
        "leechers": result.leechers,
        "size_bytes": result.size_bytes,
        "details_url": result.details_url,
        "subtitle": result.subtitle,
        "published_at": result.published_at,
        "promotion": result.promotion,
        "metadata": result.metadata,
    }


def _search_result_from_payload(payload: dict[str, object]) -> SearchResult:
    metadata = payload.get("metadata")
    return SearchResult(
        title=str(payload.get("title") or ""),
        download_url=str(payload.get("download_url") or ""),
        source=str(payload.get("source") or ""),
        seeders=_optional_int(payload.get("seeders")) or 0,
        leechers=_optional_int(payload.get("leechers")) or 0,
        size_bytes=_optional_int(payload.get("size_bytes")),
        details_url=_optional_string(payload.get("details_url")),
        subtitle=_optional_string(payload.get("subtitle")),
        published_at=_optional_string(payload.get("published_at")),
        promotion=_optional_string(payload.get("promotion")),
        metadata=dict(metadata) if isinstance(metadata, dict) else {},
    )


async def _submit_torrent_to_downloader(
    state: AppState,
    resource: dict[str, Any],
    selected_site_ids: list[str],
    category: str,
) -> SubmittedTorrent:
    if state.downloader is None:
        raise RuntimeError("No downloader is configured.")
    download_url = str(resource.get("download_url") or "")
    site = await _match_torrent_site(state, resource, selected_site_ids)
    if site is None:
        torrent_hash = await state.downloader.add_torrent(download_url, category=category)
        return SubmittedTorrent(torrent_hash=torrent_hash)
    proxy_url = await _resolve_proxy_for_site(state, site)
    torrent_data = await _download_torrent_for_site(
        state,
        download_url,
        site,
        proxy_url=proxy_url,
    )
    torrent_hash = await state.downloader.add_torrent_file(
        torrent_data,
        filename=_torrent_filename(resource, download_url),
        category=category,
    )
    return SubmittedTorrent(torrent_hash=torrent_hash, torrent_data=torrent_data)


async def _download_torrent_for_site(
    state: AppState,
    download_url: str,
    site: IndexerSite,
    *,
    proxy_url: str | None,
    same_origin_only: bool = False,
) -> bytes:
    indexer = _find_indexer(state, site.id)
    download_torrent = getattr(indexer, "download_torrent", None)
    if callable(download_torrent):
        torrent_data = await download_torrent(download_url)
    else:
        torrent_data = await _download_torrent_file(
            download_url, site, proxy_url=proxy_url, same_origin_only=same_origin_only
        )
    if not _looks_like_torrent_file(torrent_data):
        credential = "API Key/UA" if site.auth_type == "api_key" else "Cookie/UA"
        raise RuntimeError(
            f"下载种子文件失败：{site.name} 返回的不是 torrent 文件，请检查 {credential}。"
        )
    return torrent_data


async def _match_torrent_site(
    state: AppState,
    resource: dict[str, Any],
    selected_site_ids: list[str],
) -> IndexerSite | None:
    sites = await state.repository.list_indexer_sites()
    enabled_sites = [site for site in sites if site.enabled]
    selected = [site for site in enabled_sites if site.id in selected_site_ids]
    if len(selected) == 1:
        return selected[0]

    source = str(resource.get("source") or "").strip().casefold()
    for site in enabled_sites:
        if site.name.strip().casefold() == source:
            return site

    download_host = urlparse(str(resource.get("download_url") or "")).netloc.casefold()
    if not download_host:
        return None
    for site in enabled_sites:
        site_host = urlparse(site.base_url).netloc.casefold()
        if site_host and site_host == download_host:
            return site
    return None


async def _download_torrent_file(
    download_url: str,
    site: IndexerSite,
    proxy_url: str | None = None,
    *,
    same_origin_only: bool = False,
) -> bytes:
    headers: dict[str, str] = {}
    cookie = (site.cookie or "").strip()
    if cookie:
        headers["Cookie"] = cookie
    if site.user_agent:
        headers["User-Agent"] = site.user_agent

    async def check_origin(request: httpx.Request) -> None:
        if not _matches_torrent_origin(request.url, site.base_url):
            raise RuntimeError("种子下载跳转到了其他站点，无法预览。")
        if cookie:
            request.headers.setdefault("Cookie", cookie)

    async with httpx.AsyncClient(
        timeout=30,
        follow_redirects=True,
        http2=True,
        proxy=proxy_url,
        event_hooks={"request": [check_origin]} if same_origin_only else None,
    ) as client:
        response = await client.get(download_url, headers=headers)
    response.raise_for_status()
    content = response.content
    if not _looks_like_torrent_file(content):
        if same_origin_only:
            raise RuntimeError(f"{site.name} 返回的不是种子文件，请检查站点 Cookie/UA。")
        preview = response.text[:120].replace("\r", " ").replace("\n", " ")
        raise RuntimeError(
            "下载种子文件失败：站点返回的不是 torrent 文件。"
            f"请检查 {site.name} 的 Cookie/UA。返回内容：{preview}"
        )
    return content


def _matches_torrent_origin(value: str | httpx.URL, base_url: str) -> bool:
    url = httpx.URL(value)
    base = httpx.URL(base_url)
    return (
        url.scheme in {"http", "https"}
        and bool(url.host)
        and not url.userinfo
        and (url.scheme, url.host, url.port) == (base.scheme, base.host, base.port)
    )


def _looks_like_torrent_file(content: bytes) -> bool:
    return content.startswith(b"d") and b"announce" in content[:4096]


def _torrent_filename(resource: dict[str, Any], download_url: str) -> str:
    path_name = unquote(Path(urlparse(download_url).path).name)
    if path_name.endswith(".torrent"):
        return path_name
    title = str(resource.get("title") or "musicpilot").strip()
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title).strip(" .")
    return f"{safe_title or 'musicpilot'}.torrent"


async def _record_submitted_torrent_items(
    state: AppState,
    task_id: int | None,
    torrent_data: bytes | None,
    *,
    playlist_track_id: int | None = None,
) -> list[int]:
    if task_id is None or not torrent_data:
        return []
    task = await state.repository.get_download_task(task_id)
    if task is None:
        return []
    try:
        parsed_items = _torrent_audio_items(torrent_data)
        if not parsed_items:
            return []
        media_metadata = task.media_metadata or {}
        artist = _optional_string(media_metadata.get("artist"))
        rows = await state.repository.replace_download_task_items(
            task_id,
            [
                {
                    "file_name": item["file_name"],
                    "file_path": item["file_path"],
                    "artist": artist,
                    "parsed_title": item["parsed_title"],
                    "playlist_track_id": playlist_track_id,
                    "status": "pending",
                    "raw_payload": {"size": item.get("size")},
                }
                for item in parsed_items
            ],
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log("download", f"Torrent item parse failed for task={task_id}: {exc}", "WARNING")
        return []
    return [row.id for row in rows]


async def _schedule_download_task_item_scraping(
    state: AppState,
    task_id: int | None,
    item_ids: list[int],
) -> None:
    if task_id is None or not item_ids:
        return
    if await _uses_torrent_ai(state, await state.repository.get_download_task(task_id)):
        return
    pending_ids = set(item_ids)
    items = await state.repository.list_download_task_items(task_id)
    eligible_ids = {
        item.id
        for item in items
        if item.id in pending_ids and item.status in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES
    }
    for item_id in item_ids:
        if item_id not in eligible_ids:
            continue
        await _enqueue_download_item_scrape(state, task_id, item_id)


async def _restore_pending_download_item_scrapes(state: AppState) -> None:
    restored = 0
    ai_enabled = await _uses_torrent_ai(state)
    for task in await state.repository.list_unfinished_download_tasks():
        if _record_uses_torrent_ai(task, ai_enabled):
            if task.status in {"completed", "refreshing_library"}:
                await _schedule_download_refresh_library(state, task)
            continue
        scheduled, _incomplete = await _schedule_pending_download_task_item_scrapes(
            state,
            task.id,
        )
        restored += scheduled
    if restored:
        state.add_log(
            "metadata",
            f"Restored pending download item metadata scrape tasks: count={restored}",
        )


def _record_uses_torrent_ai(task: TorrentRecord, enabled: bool) -> bool:
    payload = task.payload or {}
    if isinstance(payload.get("ai_torrent_files"), dict):
        return True
    decision = payload.get("ai_torrent_pending")
    if isinstance(decision, bool):
        return decision
    if task.status == "completed" and payload.get("auto_organize_mode") == "directory":
        return False
    return enabled


async def _uses_torrent_ai(state: AppState, task: TorrentRecord | None = None) -> bool:
    config = scraping_config_from_payload(await state.repository.get_system_settings())
    enabled = config.enabled and config.ai_enabled
    return _record_uses_torrent_ai(task, enabled) if task is not None else enabled


async def _schedule_pending_download_task_item_scrapes(
    state: AppState,
    task_id: int,
) -> tuple[int, int]:
    scheduled = 0
    incomplete = 0
    for item in await state.repository.list_download_task_items(task_id):
        if item.status in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES:
            incomplete += 1
        if item.status not in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES:
            continue
        scrape_task_id = await _enqueue_download_item_scrape(state, task_id, item.id)
        if scrape_task_id is not None:
            scheduled += 1
    return scheduled, incomplete


async def _schedule_download_item_processing_for_files(
    state: AppState,
    task: TorrentRecord,
    source_files: tuple[Path, ...],
) -> tuple[int, int, int]:
    items = await state.repository.list_download_task_items(task.id)
    matched = _download_items_by_source_file(source_files, items)
    matched_item_ids = sorted({item.id for item in matched.values()})
    payload = dict(task.payload or {})
    if payload.get("organize_item_ids") != matched_item_ids:
        payload["organize_item_ids"] = matched_item_ids
        await state.repository.update_download_task(task.id, payload=payload)
    scheduled = 0
    pending = 0
    terminal = 0
    for source_file in source_files:
        item = matched.get(source_file)
        if item is None:
            continue
        if item.status in DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES:
            terminal += 1
            continue
        if item.status in DOWNLOAD_ITEM_ORGANIZE_ACTIVE_STATUSES:
            organize_task_id = await _enqueue_download_item_organize(
                state,
                task,
                item,
                source_file,
            )
            if organize_task_id is not None:
                scheduled += 1
            pending += 1
            continue
        if item.status in DOWNLOAD_ITEM_SCRAPE_DONE_STATUSES:
            organize_task_id = await _enqueue_download_item_organize(
                state,
                task,
                item,
                source_file,
            )
            if organize_task_id is not None:
                scheduled += 1
            pending += 1
            continue
        scrape_task_id = await _enqueue_download_item_scrape(
            state,
            task.id,
            item.id,
            organize_after_scrape=True,
            source_file=source_file,
            task_name=task.name,
        )
        if scrape_task_id is not None:
            scheduled += 1
        pending += 1
    return scheduled, pending, terminal


async def _wait_for_download_item_scrapes(
    state: AppState,
    task_id: int,
    task_name: str,
) -> None:
    logged = False
    while True:
        scheduled, incomplete = await _schedule_pending_download_task_item_scrapes(
            state,
            task_id,
        )
        if incomplete <= 0:
            return
        if scheduled or not logged:
            state.add_log(
                "metadata",
                "Download refresh waiting for item metadata scraping: "
                f"task={task_id}, name={task_name}, incomplete={incomplete}, "
                f"scheduled={scheduled}",
            )
            logged = True
        await asyncio.sleep(2)


async def _enqueue_download_item_scrape(
    state: AppState,
    task_id: int,
    item_id: int,
    *,
    organize_after_scrape: bool = False,
    source_file: Path | None = None,
    task_name: str | None = None,
) -> int | None:
    item = await state.repository.get_download_task_item(item_id)
    if item is None or item.torrent_record_id != task_id:
        return None
    idempotency_key = _download_item_scrape_idempotency_key(item)
    payload = {
        "torrent_record_id": task_id,
        "item_id": item_id,
        "organize_after_scrape": organize_after_scrape,
        "source_file": str(source_file) if source_file is not None else None,
        "task_name": task_name,
    }
    existing = await state.repository.get_system_task_by_idempotency_key(idempotency_key)
    if existing is not None:
        if existing.status in {"WAIT", "RUNNING"}:
            await _upgrade_waiting_system_task(
                state,
                existing,
                payload=payload,
                priority=DOWNLOAD_ITEM_TASK_PRIORITY,
            )
            return None
        if item.status in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES:
            idempotency_key = f"{idempotency_key}:recover:{_download_item_generation(item)}"
            recovery = await state.repository.get_system_task_by_idempotency_key(idempotency_key)
            if recovery is not None and recovery.status in {"WAIT", "RUNNING"}:
                await _upgrade_waiting_system_task(
                    state,
                    recovery,
                    payload=payload,
                    priority=DOWNLOAD_ITEM_TASK_PRIORITY,
                )
                return None
        else:
            return None
    return await state.task_manager.enqueue(
        TaskCreate(
            task_type="DOWNLOAD_ITEM_SCRAPE",
            payload=payload,
            resource_keys=[f"download-item:{item_id}"],
            priority=DOWNLOAD_ITEM_TASK_PRIORITY,
            max_attempts=3,
            idempotency_key=idempotency_key,
        )
    )


async def _enqueue_download_item_organize(
    state: AppState,
    task: TorrentRecord,
    item: TorrentRecordItem,
    source_file: Path,
) -> int | None:
    task_create = await _download_item_organize_task_if_needed(
        state,
        task,
        item,
        source_file,
    )
    if task_create is None:
        return None
    return await state.task_manager.enqueue(task_create)


async def _download_item_organize_task_if_needed(
    state: AppState,
    task: TorrentRecord,
    item: TorrentRecordItem,
    source_file: Path,
) -> TaskCreate | None:
    idempotency_key = _download_item_organize_idempotency_key(item, source_file)
    task_create = _download_item_organize_task_create(
        torrent_record_id=task.id,
        item_id=item.id,
        source_file=source_file,
        task_name=task.name,
        idempotency_key=idempotency_key,
    )
    existing = await state.repository.get_system_task_by_idempotency_key(idempotency_key)
    if existing is not None:
        if existing.status in {"WAIT", "RUNNING"}:
            await _upgrade_waiting_system_task(
                state,
                existing,
                payload=task_create.payload,
                priority=DOWNLOAD_ITEM_TASK_PRIORITY,
            )
            return None
        if (
            existing.status == "SUCCEEDED"
            and item.status in DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES
        ):
            return None
        idempotency_key = (
            f"{idempotency_key}:recover:"
            f"{_download_item_generation(item)}:{_file_identity_digest(source_file)}"
        )
        recovery = await state.repository.get_system_task_by_idempotency_key(idempotency_key)
        if recovery is not None and recovery.status in {"WAIT", "RUNNING"}:
            await _upgrade_waiting_system_task(
                state,
                recovery,
                payload=task_create.payload,
                priority=DOWNLOAD_ITEM_TASK_PRIORITY,
            )
            return None
        task_create = _download_item_organize_task_create(
            torrent_record_id=task.id,
            item_id=item.id,
            source_file=source_file,
            task_name=task.name,
            idempotency_key=idempotency_key,
        )
    return task_create


def _download_item_organize_task_create(
    *,
    torrent_record_id: int,
    item_id: int,
    source_file: Path,
    task_name: str,
    idempotency_key: str | None = None,
) -> TaskCreate:
    return TaskCreate(
        task_type="FILE_ORGANIZE",
        payload={
            "torrent_record_id": torrent_record_id,
            "item_id": item_id,
            "source_file": str(source_file),
            "task_name": task_name,
        },
        resource_keys=[_scraping_file_resource_key(source_file)],
        priority=DOWNLOAD_ITEM_TASK_PRIORITY,
        max_attempts=3,
        idempotency_key=idempotency_key,
    )


async def _upgrade_waiting_system_task(
    state: AppState,
    task: object,
    *,
    payload: dict[str, Any],
    priority: int,
) -> None:
    task_id = _optional_int(getattr(task, "id", None))
    if task_id is None or getattr(task, "status", None) != "WAIT":
        return
    current_payload = getattr(task, "payload", None)
    merged_payload = dict(current_payload if isinstance(current_payload, dict) else {})
    merged_payload.update(payload)
    updated = await state.repository.update_waiting_system_task(
        task_id,
        payload=merged_payload,
        priority=priority,
        available_at=datetime.now(UTC),
    )
    if updated is not None:
        await state.task_manager.wake()


def _file_identity_digest(path: Path) -> str:
    try:
        identity = str(path.expanduser().resolve(strict=False))
    except OSError:
        identity = str(path.expanduser())
    return hashlib.sha1(identity.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _manual_file_generation_digest(path: Path) -> str:
    resolved = path.expanduser().resolve(strict=False)
    stat = resolved.stat()
    identity = "|".join((str(resolved), str(stat.st_size), str(stat.st_mtime_ns)))
    return hashlib.sha1(identity.encode("utf-8", errors="ignore")).hexdigest()[:20]


def _directory_capture_source_file(value: str) -> Path:
    source_file = Path(value).expanduser().resolve(strict=True)
    if not source_file.is_file() or not _is_audio_file(source_file):
        raise FileNotFoundError(f"Directory capture source file is unavailable: {source_file}")
    return source_file


async def _directory_capture_next_task(
    state: AppState,
    source_file: Path,
    *,
    file_generation: str,
    event_id: str,
) -> tuple[TaskCreate | None, dict[str, object]]:
    ai_enabled = await _uses_torrent_ai(state)
    downloader = await state.repository.default_downloader()
    pending_records = []
    if state.downloader is not None:
        unlisted = await state.repository.list_download_tasks_without_items(ai_enabled=ai_enabled)
        for record in unlisted:
            if _is_pending_hash(record.torrent_hash):
                continue
            save_path = Path(record.save_path) if record.save_path else None
            root = _torrent_local_save_root(save_path, downloader)
            try:
                inventory = await state.downloader.list_files(record.torrent_hash or "")
            except Exception as exc:  # noqa: BLE001
                state.add_log("directory", f"读取种子 {record.id} 的文件清单失败：{exc}", "WARNING")
                inventory = ()
            if not inventory and root is not None and record.name and (
                source_file == root / record.name or source_file.is_relative_to(root / record.name)
            ):
                pending_records.append(record.id)
            rows = []
            for file in inventory:
                path = _torrent_relative_audio_path(file.path)
                if path is not None:
                    rows.append({
                        "file_path": path.as_posix(), "file_name": path.name,
                        "parsed_title": _title_from_audio_filename(path.name),
                        "raw_payload": {"size": file.size},
                    })
            if rows:
                await state.repository.replace_download_task_items(
                    record.id, rows, preserve_existing=True,
                )
    candidates = await state.repository.list_directory_capture_download_task_items(
        include_ai=ai_enabled, file_name=source_file.name,
    )
    matches = []
    exact_matches = []
    for record, item in candidates:
        frozen = (record.payload or {}).get("ai_torrent_files")
        if isinstance(frozen, dict):
            path = frozen.get(str(item.id))
            if not path or Path(path) != source_file:
                continue
            if record.status not in {"completed", "refreshing_library"}:
                finished_at = record.library_refreshed_at or record.updated_at
                if finished_at.tzinfo is None:
                    finished_at = finished_at.replace(tzinfo=UTC)
                if (await asyncio.to_thread(source_file.stat)).st_mtime > finished_at.timestamp():
                    continue
            exact_matches.append((record, item))
        elif not _source_file_matches_torrent_item(source_file, item):
            continue
        elif _record_uses_torrent_ai(record, ai_enabled):
            relative = _torrent_relative_audio_path(Path(item.file_path))
            if relative is None:
                continue
            save_path = Path(record.save_path) if record.save_path else None
            if (
                save_path is None and state.downloader is not None
                and not _is_pending_hash(record.torrent_hash)
            ):
                try:
                    status = await state.downloader.get_status(record.torrent_hash or "")
                    save_path = status.save_path
                except Exception as exc:  # noqa: BLE001
                    state.add_log("directory", f"读取种子 {record.id} 的目录失败：{exc}", "WARNING")
            root = _torrent_local_save_root(save_path, downloader)
            expected = root / relative if root is not None else None
            if expected == source_file:
                exact_matches.append((record, item))
            else:
                if len(relative.parts) == 1 or (
                    expected is not None and await asyncio.to_thread(expected.is_file)
                ):
                    continue
                size = (item.raw_payload or {}).get("size")
                if size and (await asyncio.to_thread(source_file.stat)).st_size != size:
                    continue
        matches.append((record, item))
    if exact_matches:
        matches = exact_matches
    if len(matches) == 1:
        record, item = matches[0]
        next_task: TaskCreate | None = None
        route = "download_existing"
        if _record_uses_torrent_ai(record, ai_enabled):
            route = "download_torrent"
            if "ai_torrent_files" not in (record.payload or {}):
                await state.repository.record_torrent_file_capture(record.id, item.id, source_file)
        elif item.status in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES:
            next_task = TaskCreate(
                task_type="DOWNLOAD_ITEM_SCRAPE",
                payload={
                    "torrent_record_id": record.id,
                    "item_id": item.id,
                    "organize_after_scrape": True,
                    "source_file": str(source_file),
                    "task_name": record.name,
                },
                resource_keys=[f"download-item:{item.id}"],
                priority=DOWNLOAD_ITEM_TASK_PRIORITY,
                max_attempts=3,
                idempotency_key=(
                    "directory-capture-item-scrape:"
                    f"{record.id}:{item.id}:{file_generation}:{event_id}"
                ),
            )
            route = "download_item_scrape"
        elif item.status in DOWNLOAD_ITEM_SCRAPE_DONE_STATUSES:
            next_task = await _download_item_organize_task_if_needed(
                state,
                record,
                item,
                source_file,
            )
            route = "download_file_organize" if next_task is not None else route
        state.add_log(
            "directory",
            "目录捕获已关联下载明细："
            f"事件={event_id}，下载任务={record.id}，明细={item.id}，"
            f"状态={item.status}，后继={next_task.task_type if next_task else 'existing'}，"
            f"文件={source_file}",
        )
        return next_task, {
            "route": route,
            "source_file": str(source_file),
            "torrent_record_id": record.id,
            "item_id": item.id,
            "matched_count": 1,
        }

    if not matches and pending_records:
        return None, {
            "route": "download_torrent_waiting", "source_file": str(source_file),
            "torrent_record_ids": pending_records, "matched_count": 0,
        }
    next_task = await _directory_capture_manual_task_if_needed(
        state,
        source_file,
        file_generation=file_generation,
        event_id=event_id,
    )
    route = "manual_file_scrape" if next_task is not None else "manual_existing"
    state.add_log(
        "directory",
        "目录捕获转入手动刮削链："
        f"事件={event_id}，完整路径匹配数={len(matches)}，"
        f"后继={next_task.task_type if next_task else 'existing'}，文件={source_file}",
    )
    return next_task, {
        "route": route,
        "source_file": str(source_file),
        "matched_count": len(matches),
    }


async def _directory_capture_manual_task_if_needed(
    state: AppState,
    source_file: Path,
    *,
    file_generation: str,
    event_id: str,
) -> TaskCreate | None:
    event_key = f"{file_generation}:directory:{event_id}"
    scrape_key = f"manual-file-scrape:{event_key}"
    organize_key = f"manual-file-organize:{event_key}"
    existing_scrape = await state.repository.get_system_task_by_idempotency_key(scrape_key)
    existing_organize = await state.repository.get_system_task_by_idempotency_key(organize_key)
    if existing_scrape is not None or existing_organize is not None:
        return None
    inferred_metadata = await asyncio.to_thread(infer_metadata_from_paths, [source_file])
    inferred = inferred_metadata.get(source_file)
    return TaskCreate(
        task_type="MANUAL_FILE_SCRAPE",
        payload={
            "source_file": str(source_file),
            "task_name": source_file.name,
            "batch_id": f"directory-{event_id}",
            "trigger_source": "directory_monitor",
            "inferred_metadata": (
                _track_metadata_payload(inferred) if inferred is not None else None
            ),
            "organize_idempotency_key": organize_key,
        },
        resource_keys=[_scraping_file_resource_key(source_file)],
        max_attempts=3,
        idempotency_key=scrape_key,
    )


async def _active_manual_file_task_sources(state: AppState) -> set[str]:
    tasks = await state.repository.list_active_system_tasks_by_types(
        {
            "DIRECTORY_CAPTURE",
            "DOWNLOAD_ITEM_SCRAPE",
            "MANUAL_SCRAPE",
            "MEDIA_RETRY",
            "MANUAL_FILE_SCRAPE",
            "FILE_ORGANIZE",
        }
    )
    sources: set[str] = set()
    for task in tasks:
        payload = task.payload if isinstance(task.payload, dict) else {}
        if task.task_type in {"MANUAL_SCRAPE", "MEDIA_RETRY"}:
            source_files = payload.get("source_files")
            if not isinstance(source_files, list):
                continue
            for source_file in source_files:
                if not isinstance(source_file, str):
                    continue
                source_key = _path_match_key(source_file)
                if source_key is not None:
                    sources.add(source_key)
            continue
        source_file = _optional_string(payload.get("source_file"))
        if source_file is None:
            continue
        source_key = _path_match_key(source_file)
        if source_key is not None:
            sources.add(source_key)
    return sources


async def _enqueue_manual_file_scrape(
    state: AppState,
    source_file: Path,
    *,
    batch_id: str,
    inferred_metadata: TrackMetadata | None,
    active_sources: set[str],
) -> int | None:
    source_key = _path_match_key(source_file)
    if source_key is None or source_key in active_sources:
        return None
    generation = await asyncio.to_thread(_manual_file_generation_digest, source_file)
    scrape_base_key = f"manual-file-scrape:{generation}"
    organize_base_key = f"manual-file-organize:{generation}"
    existing_scrape = await state.repository.get_system_task_by_idempotency_key(scrape_base_key)
    existing_organize = await state.repository.get_system_task_by_idempotency_key(organize_base_key)
    retry_suffix = (
        f":retry:{batch_id}" if existing_scrape is not None or existing_organize is not None else ""
    )
    return await state.task_manager.enqueue(
        TaskCreate(
            task_type="MANUAL_FILE_SCRAPE",
            payload={
                "source_file": str(source_file),
                "task_name": source_file.name,
                "batch_id": batch_id,
                "inferred_metadata": (
                    _track_metadata_payload(inferred_metadata)
                    if inferred_metadata is not None
                    else None
                ),
                "organize_idempotency_key": f"{organize_base_key}{retry_suffix}",
            },
            resource_keys=[_scraping_file_resource_key(source_file)],
            max_attempts=3,
            idempotency_key=f"{scrape_base_key}{retry_suffix}",
        )
    )


async def _enqueue_directory_monitor_file(
    state: AppState,
    source_file: Path,
    *,
    event_id: str,
) -> bool:
    settings_payload = await state.repository.get_system_settings()
    config = scraping_config_from_payload(settings_payload)
    if not config.enabled or config.auto_organize != "directory":
        return False
    if config.mode == "source" and state.file_organize_inflight:
        return False
    source_file = await asyncio.to_thread(
        _manual_source_file_for_task,
        config,
        str(source_file),
    )
    active_sources = await _active_manual_file_task_sources(state)
    source_key = _path_match_key(source_file)
    if source_key is None:
        return False
    if source_key in active_sources:
        return True
    file_generation = await asyncio.to_thread(_manual_file_generation_digest, source_file)
    task_id = await state.task_manager.enqueue(
        TaskCreate(
            task_type="DIRECTORY_CAPTURE",
            payload={
                "source_file": str(source_file),
                "event_id": event_id,
                "file_generation": file_generation,
            },
            resource_keys=[_scraping_file_resource_key(source_file)],
            priority=DIRECTORY_CAPTURE_TASK_PRIORITY,
            max_attempts=3,
            idempotency_key=f"directory-capture:{file_generation}:{event_id}",
        )
    )
    state.add_log(
        "directory",
        "目录监听已创建捕获任务："
        f"事件={event_id}，任务={task_id}，文件={source_file}",
    )
    return True


def _download_item_scrape_idempotency_key(item: TorrentRecordItem) -> str:
    raw_payload = item.raw_payload if isinstance(item.raw_payload, dict) else {}
    identity = "|".join(
        (
            str(item.torrent_record_id),
            item.file_path,
            item.file_name,
            str(raw_payload.get("size") or ""),
        )
    )
    digest = hashlib.sha1(identity.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return (
        "download-item-scrape:"
        f"{item.torrent_record_id}:{item.id}:{_download_item_generation(item)}:{digest}"
    )


def _download_task_generation(task: TorrentRecord) -> str:
    created_at = task.created_at
    if not isinstance(created_at, datetime):
        return "unknown"
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    value = created_at.astimezone(UTC).strftime("%Y%m%d%H%M%S%f")
    retry = (task.payload or {}).get("ai_torrent_retry", 0)
    return f"{value}:retry:{retry}" if retry else value


def _download_item_generation(item: TorrentRecordItem) -> str:
    created_at = item.created_at
    if isinstance(created_at, datetime):
        return created_at.astimezone(UTC).strftime("%Y%m%d%H%M%S%f")
    return "unknown"


def _download_item_organize_idempotency_key(
    item: TorrentRecordItem,
    source_file: Path,
) -> str:
    identity = "|".join(
        (
            str(item.torrent_record_id),
            str(item.id),
            item.file_path,
            str(source_file),
            _download_item_generation(item),
        )
    )
    digest = hashlib.sha1(identity.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"download-item-organize:{item.torrent_record_id}:{item.id}:{digest}"


async def _scrape_download_task_item(state: AppState, item_id: int) -> TorrentRecordItem | None:
    item = await state.repository.get_download_task_item(item_id)
    if item is None:
        return None
    if item.status not in DOWNLOAD_ITEM_SCRAPE_INCOMPLETE_STATUSES:
        return item
    reference = _download_task_item_reference_metadata(item)
    title = reference.title.strip()
    if not title:
        await state.repository.update_download_task_item(
            item_id,
            status="metadata_not_found",
            last_error="No title parsed from torrent file.",
        )
        return await state.repository.get_download_task_item(item_id)
    await state.repository.update_download_task_item(
        item_id,
        status="metadata_searching",
        last_error=None,
    )
    try:
        scraping_config = scraping_config_from_payload(
            await state.repository.get_system_settings()
        )
        reference_file = Path(item.file_path) if item.file_path else None
        state.add_log(
            "metadata",
            f"Download item metadata scraping input: item_id={item_id}, "
            f"file={item.file_path}, reference={_track_metadata_log_text(reference)}",
        )
        candidates = await state.scraper.search_metadata_candidates(reference, reference)
        ranked_candidates = await state.scraper.rank_metadata_candidates(
            reference,
            candidates,
            track_version_control=scraping_config.track_version_control,
            reference_file=reference_file,
        )
        metadata = ranked_candidates[0] if ranked_candidates else None
        failure_message = await state.scraper.metadata_candidate_failure_message(
            reference,
            candidates,
            track_version_control=scraping_config.track_version_control,
            reference_file=reference_file,
        )
    except Exception as exc:  # noqa: BLE001
        error_message = f"{exc.__class__.__name__}: {exc}"
        await state.repository.update_download_task_item(
            item_id,
            status="failed",
            last_error=error_message,
        )
        state.add_log(
            "metadata",
            f"Download item metadata scraping failed: item_id={item_id}, "
            f"reference={_track_metadata_log_text(reference)}, error={error_message}",
            "WARNING",
        )
        return await state.repository.get_download_task_item(item_id)
    if metadata is None:
        await state.repository.update_download_task_item(
            item_id,
            status="metadata_not_found",
            last_error=failure_message,
        )
        state.add_log(
            "metadata",
            f"Download item metadata scraping result: item_id={item_id}, "
            f"status=metadata_not_found, reference={_track_metadata_log_text(reference)}, "
            f"candidates={len(candidates)}, error={failure_message}",
            "WARNING",
        )
        return await state.repository.get_download_task_item(item_id)
    await _ensure_artist_from_metadata(
        state,
        metadata,
        context=f"download item {item_id}",
    )
    await state.repository.update_download_task_item(
        item_id,
        status="metadata_found",
        metadata_title=metadata.title,
        metadata_artist=metadata.artist,
        metadata_album=metadata.album,
        metadata_payload=_download_item_metadata_payload(metadata, ranked_candidates),
        last_error=None,
    )
    state.add_log(
        "metadata",
        f"Download item metadata scraping result: item_id={item_id}, status=metadata_found, "
        f"reference={_track_metadata_log_text(reference)}, "
        f"metadata={_track_metadata_log_text(metadata)}, "
        f"candidates={len(candidates)}, "
        f"cached_candidates={min(len(ranked_candidates), _DOWNLOAD_ITEM_CANDIDATE_POOL_LIMIT)}",
    )
    return await state.repository.get_download_task_item(item_id)


def _track_metadata_payload(metadata: TrackMetadata) -> dict[str, object]:
    return dataclasses.asdict(metadata)


_DOWNLOAD_ITEM_CANDIDATE_POOL_KEY = "_candidate_pool"
_DOWNLOAD_ITEM_CANDIDATE_POOL_VERSION = 1
_DOWNLOAD_ITEM_CANDIDATE_POOL_LIMIT = 10


def _download_item_metadata_payload(
    selected: TrackMetadata,
    candidates: tuple[TrackMetadata, ...],
) -> dict[str, object]:
    payload = _track_metadata_payload(selected)
    payload[_DOWNLOAD_ITEM_CANDIDATE_POOL_KEY] = {
        "version": _DOWNLOAD_ITEM_CANDIDATE_POOL_VERSION,
        "items": [
            _track_metadata_payload(candidate)
            for candidate in candidates[:_DOWNLOAD_ITEM_CANDIDATE_POOL_LIMIT]
        ],
    }
    return payload


def _download_item_metadata_candidates(
    payload: dict[str, Any] | None,
) -> tuple[TrackMetadata, ...]:
    selected = _track_metadata_from_payload(payload)
    if isinstance(payload, dict):
        pool = payload.get(_DOWNLOAD_ITEM_CANDIDATE_POOL_KEY)
        if (
            isinstance(pool, dict)
            and pool.get("version") == _DOWNLOAD_ITEM_CANDIDATE_POOL_VERSION
        ):
            candidates = _metadata_candidates_from_payload(pool.get("items"))
            if candidates:
                return candidates[:_DOWNLOAD_ITEM_CANDIDATE_POOL_LIMIT]
    return (selected,) if selected is not None else ()


def _download_item_metadata_payload_preserving_candidates(
    metadata: TrackMetadata,
    original_payload: dict[str, Any] | None,
) -> dict[str, object]:
    candidates = _download_item_metadata_candidates(original_payload)
    if not candidates:
        return _track_metadata_payload(metadata)
    return _download_item_metadata_payload(metadata, candidates)


def _public_download_item_metadata_payload(
    payload: dict[str, Any] | None,
) -> dict[str, object]:
    metadata = _track_metadata_from_payload(payload)
    return _track_metadata_payload(metadata) if metadata is not None else {}


def _metadata_candidates_from_payload(payload: object) -> tuple[TrackMetadata, ...]:
    if not isinstance(payload, list):
        return ()
    candidates: list[TrackMetadata] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        metadata = _track_metadata_from_payload(item)
        if metadata is not None:
            candidates.append(metadata)
    return tuple(candidates)


def _track_metadata_response(metadata: TrackMetadata) -> TrackMetadataResponse:
    extra = dict(metadata.extra or {})
    return TrackMetadataResponse(
        title=metadata.title,
        artist=metadata.artist,
        album=metadata.album,
        album_artist=metadata.album_artist,
        year=metadata.year,
        track_number=metadata.track_number,
        lyrics=metadata.lyrics,
        cover_url=metadata.cover_url,
        source=extra.get("source"),
        source_id=extra.get("source_id"),
        extra=extra,
    )


def _track_metadata_from_manual_payload(
    payload: MediaManualOrganizeRequest | FileManualOrganizeRequest,
) -> TrackMetadata:
    return TrackMetadata(
        title=payload.title.strip(),
        artist=_optional_string(payload.artist),
        album=_optional_string(payload.album),
        album_artist=_optional_string(payload.album_artist),
        year=payload.year,
        track_number=payload.track_number,
        lyrics=_optional_string(payload.lyrics),
        cover_url=_optional_string(payload.cover_url),
        extra=dict(payload.extra or {}),
    )


async def _search_manual_metadata_candidates(
    state: AppState,
    *,
    query: str,
    source: str,
    limit: int,
) -> tuple[TrackMetadata, ...]:
    if source not in {"qmusic", "netease", "migu", "kuwo"}:
        raise ValueError("不支持的元数据源。")
    for provider in state.scraping_metadata.providers:
        search = getattr(provider, "search_metadata_from_source", None)
        if search is not None:
            return await search(source, title=query, artist=None, limit=limit)
    return await state.scraping_metadata.search_metadata(title=query, limit=limit)


def _manual_metadata_by_source_file(value: object) -> dict[Path, tuple[TrackMetadata, ...]]:
    if not isinstance(value, dict):
        return {}
    result: dict[Path, tuple[TrackMetadata, ...]] = {}
    for raw_path, raw_items in value.items():
        if not isinstance(raw_path, str):
            continue
        items = raw_items if isinstance(raw_items, list) else [raw_items]
        metadata_items = tuple(
            metadata
            for item in items
            if isinstance(item, dict)
            and (metadata := _track_metadata_from_payload(item)) is not None
        )
        if metadata_items:
            result[Path(raw_path)] = metadata_items
    return result


def _contextual_metadata_by_source_file(value: object) -> dict[Path, ContextualMetadata]:
    if not isinstance(value, dict):
        return {}
    result: dict[Path, ContextualMetadata] = {}
    for raw_path, raw_item in value.items():
        if not isinstance(raw_path, str) or not isinstance(raw_item, dict):
            continue
        metadata = _track_metadata_from_payload(raw_item)
        if metadata is None:
            continue
        result[Path(raw_path)] = ContextualMetadata(
            metadata=metadata,
            verify_identity=True,
            preserve_artist_album=True,
        )
    return result


def _paths_from_payload(value: object) -> tuple[Path, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(Path(item) for item in value if isinstance(item, str) and item)


async def _auto_build_artist_library(state: AppState) -> None:
    """Build artist library in background with a timeout."""
    if state.artist_build_lock.locked():
        state.add_log("artist", "自动构建歌手库跳过：已有构建任务进行中", "INFO")
        return
    async with state.artist_build_lock:
        _mark_artist_build_started(state)
        try:
            result = await asyncio.wait_for(
                state.artist_service.build_library_from_media_files(),
                timeout=300,
            )
            await _migrate_artist_directories(state)
            await _refresh_playlist_matches_after_artist_changes(state, result.affected_names)
            if result.created:
                state.add_log(
                    "artist",
                    f"启动时自动构建歌手库：已创建 {result.created} 个歌手组。",
                    "INFO",
                )
            _mark_artist_build_finished(state)
        except TimeoutError:
            _mark_artist_build_finished(state, "自动构建歌手库超时（可稍后手动构建）")
            state.add_log("artist", "自动构建歌手库超时（可稍后手动构建）", "WARNING")
        except Exception as exc:  # noqa: BLE001
            _mark_artist_build_finished(state, str(exc))
            state.add_log("artist", f"自动构建歌手库失败（可稍后手动构建）：{exc}", "WARNING")


async def _run_artist_build(state: AppState) -> None:
    """Run artist library build in background."""
    async with state.artist_build_lock:
        _mark_artist_build_started(state)
        try:
            result = await state.artist_service.build_library_from_media_files()
            await _migrate_artist_directories(state)
            await _refresh_playlist_matches_after_artist_changes(state, result.affected_names)
            message = (
                f"歌手库构建完成：共 {result.created} 个歌手组。"
                if result.created
                else "歌手库构建完成：没有新增歌手组。"
            )
            state.add_log(
                "artist",
                message,
                "INFO",
            )
            _mark_artist_build_finished(state)
        except asyncio.CancelledError:
            _mark_artist_build_finished(state, "歌手库构建已被取消")
            state.add_log("artist", "歌手库构建已被取消", "WARNING")
        except Exception as exc:  # noqa: BLE001
            _mark_artist_build_finished(state, str(exc))
            state.add_log("artist", f"歌手库构建失败：{exc}", "ERROR")


async def _migrate_artist_directories(
    state: AppState,
    *,
    artist_ids: set[int] | None = None,
    refresh: bool = True,
) -> dict[Path, Path]:
    try:
        async with state.music_library_sync_lock:
            settings = await state.repository.get_system_settings()
            config = scraping_config_from_payload(settings)
            if not config.auto_classify or config.classify_by == "album":
                return {}
            configured_root = (
                config.source_directory if config.mode == "source" else config.mapped_directory
            )
            if configured_root is None:
                return {}
            root = configured_root.expanduser().resolve()
            if not root.is_dir():
                return {}

            tracks = [
                (
                    track.path,
                    track.artist,
                    _optional_string((track.raw_payload or {}).get("albumArtist"))
                    or _optional_string((track.raw_payload or {}).get("displayAlbumArtist")),
                )
                for track in await state.repository.list_music_library_tracks()
                if track.path
            ]
            tracks.extend(
                (
                    media.library_path,
                    media.artist,
                    _optional_string((media.metadata_payload or {}).get("album_artist")),
                )
                for media in await state.repository.list_media_files()
                if media.status == "success" and media.library_path
            )
            moves, skipped = await asyncio.to_thread(
                plan_artist_directory_moves,
                root,
                tracks,
                await state.repository.list_artist_names_and_aliases(),
                classify_by_album=config.classify_by == "artist_album",
                artist_ids=artist_ids,
            )
            for directory, reason in skipped:
                state.add_log("artist", f"跳过歌手目录迁移 {directory}：{reason}", "WARNING")
            if not moves:
                return {}

            completed: list[ArtistDirectoryMove] = []
            migrated: dict[Path, Path] = {}
            cancellation: asyncio.CancelledError | None = None
            try:
                for previous, target in moves.items():
                    try:
                        completed.append(move_artist_directory(previous, target))
                    except OSError as exc:
                        state.add_log("artist", f"跳过歌手目录迁移 {previous}：{exc}", "WARNING")
                    else:
                        migrated[previous] = target
                if migrated:
                    directory_keys = {
                        _album_identity_location_key(previous, "").split("|album:", 1)[0]:
                        _album_identity_location_key(target, "").split("|album:", 1)[0]
                        for previous, target in migrated.items()
                    }
                    write_paths = asyncio.create_task(
                        state.repository.remap_artist_directory_paths(
                            root,
                            migrated,
                            directory_keys,
                            include_source_paths=config.mode == "source",
                        )
                    )
                    try:
                        await asyncio.shield(write_paths)
                    except asyncio.CancelledError as exc:
                        await write_paths
                        cancellation = exc
            except BaseException:
                for move in reversed(completed):
                    move.rollback()
                raise
            if cancellation is not None:
                raise cancellation

        if migrated:
            state.add_log("artist", f"已迁移 {len(migrated)} 个歌手目录。", "INFO")
            if refresh:
                await _refresh_music_library_after_change(
                    state, "歌手目录迁移", wait_for_scan=True,
                )
        return migrated
    except Exception as exc:  # noqa: BLE001
        state.add_log("artist", f"歌手目录迁移失败：{exc}", "ERROR")
        return {}


async def _migrate_scraped_artist_directories(
    state: AppState,
    summary: ScrapingSummary,
    artist_ids: set[int],
    *,
    refresh: bool,
) -> tuple[ScrapingSummary, bool]:
    if not artist_ids:
        return summary, False
    moves = await _migrate_artist_directories(state, artist_ids=artist_ids, refresh=refresh)
    if not moves:
        return summary, False
    root = next(iter(moves)).parent

    def remap_result(item: ScrapingFileResult) -> ScrapingFileResult:
        if item.library_path is None:
            return item
        path = remap_library_path(str(item.library_path), root, moves)
        return dataclasses.replace(item, library_path=Path(path)) if path else item

    return dataclasses.replace(
        summary,
        results=tuple(remap_result(item) for item in summary.results),
    ), True


def _mark_artist_build_started(state: AppState) -> None:
    state.artist_build_started_at = datetime.now(UTC)
    state.artist_build_finished_at = None
    state.artist_build_last_error = None


def _mark_artist_build_finished(state: AppState, error: str | None = None) -> None:
    state.artist_build_finished_at = datetime.now(UTC)
    state.artist_build_last_error = error


async def _ensure_artist_from_metadata(
    state: AppState,
    metadata: TrackMetadata,
    *,
    context: str,
    changed_artist_ids: set[int] | None = None,
) -> None:
    async def name_changed(artist_id: int) -> None:
        if changed_artist_ids is None:
            await _migrate_artist_directories(state, artist_ids={artist_id})
        else:
            changed_artist_ids.add(artist_id)

    artists: list[str] = []
    seen: set[str] = set()
    for credit in (metadata.artist, metadata.album_artist):
        for artist in split_artist_credit(credit):
            normalized = normalize_artist_name(artist)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            artists.append(artist)
    if not artists:
        return
    for artist in artists:
        try:
            await state.artist_service.ensure_artist(
                artist,
                source="scraping",
                on_name_changed=name_changed,
            )
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "artist",
                f"Artist library update skipped for {context}: artist={artist}, error={exc}",
                "WARNING",
            )


def _track_metadata_log_text(metadata: TrackMetadata | None) -> str:
    if metadata is None:
        return "None"
    return (
        "{"
        f"title={metadata.title!r}, artist={metadata.artist!r}, album={metadata.album!r}, "
        f"album_artist={metadata.album_artist!r}, "
        f"year={metadata.year!r}, track_number={metadata.track_number!r}, "
        f"lyrics={bool(metadata.lyrics)}, cover_url={metadata.cover_url!r}, "
        f"has_cover={metadata.has_cover}, "
        f"extra_keys={sorted(metadata.extra.keys()) if metadata.extra else []}"
        "}"
    )


def _download_task_item_reference_metadata(item: TorrentRecordItem) -> TrackMetadata:
    virtual_path = Path(item.file_path.replace("\\", "/"))
    inferred = infer_metadata_from_paths([virtual_path]).get(virtual_path)
    title = item.parsed_title or (inferred.title if inferred else None) or Path(item.file_name).stem
    artist = item.artist or (inferred.artist if inferred else None)
    return TrackMetadata(
        title=title,
        artist=artist,
        album=inferred.album if inferred else None,
        year=inferred.year if inferred else None,
    )


def _torrent_audio_items(torrent_data: bytes) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for file in _torrent_preview_files(torrent_data):
        _append_torrent_audio_item(items, file.path, file.size_bytes)
    return items


def _torrent_info(torrent_data: bytes) -> dict[bytes, Any] | None:
    payload = _bdecode(torrent_data)
    if not isinstance(payload, dict):
        return None
    info = payload.get(b"info")
    return info if isinstance(info, dict) else None


def _torrent_v1_files(info: dict[bytes, Any]) -> list[TorrentFileResponse]:
    root_name = _decode_torrent_text(info.get(b"name.utf-8") or info.get(b"name") or b"")
    items: list[TorrentFileResponse] = []
    files = info.get(b"files")
    if isinstance(files, list):
        for file_info in files:
            if not isinstance(file_info, dict):
                continue
            path_value = file_info.get(b"path.utf-8") or file_info.get(b"path")
            if not isinstance(path_value, list):
                continue
            parts = [_decode_torrent_text(part) for part in path_value]
            file_path = "/".join(part for part in [root_name, *parts] if part)
            if file_path:
                items.append(_torrent_file_response(file_path, file_info.get(b"length")))
        return items

    if root_name:
        items.append(_torrent_file_response(root_name, info.get(b"length")))
    return items


async def _preview_torrent_files(
    state: AppState, payload: TorrentFileListRequest,
) -> list[TorrentFileResponse]:
    download_url = payload.download_url.strip()
    if download_url.lower().startswith("magnet:"):
        raise HTTPException(status_code=422, detail="磁力链接暂不支持预览文件列表。")

    try:
        site = await _match_torrent_site(state, payload.model_dump(), [])
        if site is None:
            raise HTTPException(status_code=422, detail="找不到该种子对应的已启用站点。")
        indexer = _find_indexer(state, site.id)
        base_url = indexer.api_base_url if isinstance(indexer, MTeamCrawler) else site.base_url
        if not _matches_torrent_origin(download_url, base_url):
            raise HTTPException(status_code=422, detail="种子地址与站点配置不匹配。")
        torrent_data = await _download_torrent_for_site(
            state,
            download_url,
            site,
            proxy_url=await _resolve_proxy_for_site(state, site),
            same_origin_only=True,
        )
    except (ValueError, httpx.InvalidURL) as exc:
        raise HTTPException(status_code=422, detail="种子地址无效。") from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"站点未能返回种子文件（HTTP {exc.response.status_code}）。",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="连接站点失败或超时，请重试。") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        return _torrent_preview_files(torrent_data)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="无法解析种子中的文件列表。") from exc


def _torrent_preview_files(torrent_data: bytes) -> list[TorrentFileResponse]:
    info = _torrent_info(torrent_data)
    if info is None:
        return []
    tree = info.get(b"file tree")
    if not isinstance(tree, dict) or b"files" in info or b"length" in info:
        return _torrent_v1_files(info)

    items: list[TorrentFileResponse] = []
    root_name = _decode_torrent_text(info.get(b"name"))

    def walk(node: dict[bytes, Any], parts: tuple[str, ...]) -> None:
        for key, value in node.items():
            if not isinstance(value, dict):
                continue
            if key == b"":
                if parts:
                    items.append(_torrent_file_response("/".join(parts), value.get(b"length")))
            else:
                walk(value, (*parts, _decode_torrent_text(key)))

    single_file = len(tree) == 1 and any(
        isinstance(node, dict) and b"" in node for node in tree.values()
    )
    walk(tree, (root_name,) if root_name and not single_file else ())
    return items


def _torrent_file_response(path: str, size: object) -> TorrentFileResponse:
    return TorrentFileResponse(path=path, size_bytes=size if isinstance(size, int) else None)


def _append_torrent_audio_item(
    items: list[dict[str, object]],
    file_path: str,
    size: object,
) -> None:
    if not file_path:
        return
    file_name = Path(file_path).name
    if Path(file_name).suffix.lower() not in AUDIO_EXTENSIONS:
        return
    items.append(
        {
            "file_name": file_name,
            "file_path": file_path,
            "parsed_title": _title_from_audio_filename(file_name),
            "size": size if isinstance(size, int) else None,
        }
    )


def _title_from_audio_filename(file_name: str) -> str:
    title = Path(file_name).stem
    title = re.sub(r"^\s*(?:cd\s*\d+\s*[-_. ]*)?\d{1,3}\s*[-_. ]+", "", title, flags=re.I)
    title = re.sub(r"\s+", " ", title.replace("_", " ")).strip()
    return title or Path(file_name).stem


def _decode_torrent_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, bytes):
        return ""
    for encoding in ("utf-8", "gb18030", "big5"):
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            continue
    return value.decode("utf-8", errors="replace")


def _bdecode(data: bytes) -> object:
    value, offset = _bdecode_at(data, 0)
    if offset != len(data):
        raise ValueError("Invalid trailing data in torrent file.")
    return value


def _bdecode_at(data: bytes, offset: int) -> tuple[object, int]:
    if offset >= len(data):
        raise ValueError("Unexpected end of torrent file.")
    token = data[offset : offset + 1]
    if token == b"i":
        end = data.index(b"e", offset)
        return int(data[offset + 1 : end]), end + 1
    if token == b"l":
        values: list[object] = []
        offset += 1
        while data[offset : offset + 1] != b"e":
            value, offset = _bdecode_at(data, offset)
            values.append(value)
        return values, offset + 1
    if token == b"d":
        values: dict[bytes, object] = {}
        offset += 1
        while data[offset : offset + 1] != b"e":
            key, offset = _bdecode_at(data, offset)
            if not isinstance(key, bytes):
                raise ValueError("Invalid torrent dictionary key.")
            value, offset = _bdecode_at(data, offset)
            values[key] = value
        return values, offset + 1
    if token.isdigit():
        separator = data.index(b":", offset)
        length = int(data[offset:separator])
        start = separator + 1
        end = start + length
        return data[start:end], end
    raise ValueError("Invalid bencode token.")


async def _search_agent_for(state: AppState, media: MediaCandidateResponse) -> SearchAgent | None:
    saved = await state.repository.get_system_settings()
    preferences = saved.get("search") or {}
    if not (preferences.get("ai_enabled") and (saved.get("ai") or {}).get("enabled")):
        return None
    aliases = []
    for artist in split_artist_credit(media.artist or ""):
        aliases.extend(await state.artist_service.get_aliases(artist))
    target = {
        "title": media.title, "artist": media.artist, "artist_aliases": aliases,
        "albums": media.albums or ([media.album] if media.album else []),
        "release_date": media.release_date,
    }
    return SearchAgent(
        AiRuntimeSettings.from_system(saved), state.metadata_mcp, target,
        {"exclude_keywords": preferences.get("exclude_keywords"),
         "minimum_seeders": preferences.get("minimum_seeders"),
         "track_version_control": bool((saved.get("scraping") or {}).get("track_version_control"))},
        request_queue=state.ai_request_queue,
    )


async def _run_ai_site_search(
    state: AppState, task: MetadataSiteSearchTask, indexers: list[object], limit: int,
    agent: SearchAgent,
) -> None:
    await task.set_stage("搜索种子")

    sites = await asyncio.gather(*(
        _collect_search_site_results(state, task, indexer, limit) for indexer in indexers
    ))
    exclude = await _get_exclude_keywords(state)
    minimum = await _get_minimum_seeders(state)

    async def review_site(site: str, raw: list[SearchResult], errors: list[str]) -> None:
        eligible = _filter_by_minimum_seeders(_filter_by_exclude_keywords(raw, exclude), minimum)

        async def publish_batch(items: list[SearchResult]) -> None:
            await task.site_progress(
                site=site, raw_count=len(raw), filtered_count=len(items[:limit]),
                results=[_search_result_response(item) for item in items[:limit]], errors=errors,
            )

        if not eligible:
            filtered = []
        elif task.fallback_notice:
            filtered = await _filter_by_artist_with_aliases(state, eligible, task.media.artist)
        else:
            if task.stage != "AI 过滤":
                await task.set_stage("AI 过滤")
            try:
                filtered = await agent.candidates(eligible, on_batch=publish_batch)
            except Exception as exc:
                task.fallback_notice = "AI 过滤失败，已改用普通搜索规则"
                state.add_log(
                    "search", f"{task.fallback_notice}（{type(exc).__name__}）", "WARNING"
                )
                await task.set_stage(task.fallback_notice)
                filtered = await _filter_by_artist_with_aliases(state, eligible, task.media.artist)
        ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)[:limit]
        await task.site_done(
            site=site, raw_count=len(raw), filtered_count=len(ranked),
            raw_results=[_search_result_response(item) for item in raw],
            results=[_search_result_response(item) for item in ranked], errors=errors,
        )

    for site, raw, errors in sites:
        await review_site(site, raw, errors)


async def _run_metadata_site_search_stream(
    state: AppState,
    task: MetadataSiteSearchTask,
    indexers: list[object],
    limit: int,
    agent: SearchAgent | None = None,
) -> None:
    if not indexers:
        await task.finish()
        return
    try:
        if agent:
            await _run_ai_site_search(state, task, indexers, limit, agent)
            return
        await asyncio.gather(
            *(
                _run_metadata_site_search_for_indexer(state, task, indexer, limit)
                for indexer in indexers
            )
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log("search", f"Streaming metadata site search failed: {exc}", "ERROR")
    finally:
        await task.finish()
        state.add_log(
            "search",
            f"Streaming metadata site search completed: raw={task.raw_count}, "
            f"filtered={task.filtered_count}",
        )


async def _collect_search_site_results(
    state: AppState, task: MetadataSiteSearchTask, indexer: object, limit: int,
    on_results: Callable[[list[SearchResult], list[str]], Awaitable[None]] | None = None,
) -> tuple[str, list[SearchResult], list[str]]:
    site = str(getattr(indexer, "name", "unknown"))
    semaphore = asyncio.Semaphore(max(1, int(getattr(indexer.config, "max_concurrency", 1))))
    found: list[SearchResult] = []
    errors: list[str] = []

    async def search_term(term: str) -> None:
        async with semaphore:
            await task.keyword_started(term)
            try:
                _, items = await _search_indexer(state, indexer, term, limit)
                found.extend(items)
            except Exception as exc:
                errors.append(f"{term}: {exc}")
            finally:
                await task.keyword_finished(term)
            if on_results:
                await on_results(found, errors)
            else:
                await task.site_progress(
                    site=site, raw_count=len(found), filtered_count=0, results=[], errors=errors
                )

    await asyncio.gather(*(search_term(term) for term in task.keywords))
    return site, _dedupe_results(found), errors


async def _run_metadata_site_search_for_indexer(
    state: AppState,
    task: MetadataSiteSearchTask,
    indexer: object,
    limit: int,
) -> None:
    site_name = str(getattr(indexer, "name", "unknown"))
    try:
        exclude = await _get_exclude_keywords(state)
        minimum_seeders = await _get_minimum_seeders(state)
        async def publish_site_progress(raw_results: list[SearchResult], errors: list[str]) -> None:
            merged = _filter_by_minimum_seeders(
                _filter_by_exclude_keywords(_dedupe_results(raw_results), exclude),
                minimum_seeders,
            )
            filtered = await _filter_by_artist_with_aliases(state, merged, task.media.artist)
            ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)[:limit]
            await task.site_progress(
                site=site_name,
                raw_count=len(raw_results),
                filtered_count=len(filtered),
                results=[_search_result_response(item) for item in ranked],
                errors=errors,
            )

        _, raw_results, errors = await _collect_search_site_results(
            state, task, indexer, limit, publish_site_progress
        )
        merged = _filter_by_minimum_seeders(
            _filter_by_exclude_keywords(raw_results, exclude),
            minimum_seeders,
        )
        filtered = await _filter_by_artist_with_aliases(state, merged, task.media.artist)
        ranked = sorted(filtered, key=lambda item: item.seeders, reverse=True)[:limit]
        await task.site_done(
            site=site_name,
            raw_count=len(raw_results),
            filtered_count=len(filtered),
            raw_results=[_search_result_response(item) for item in raw_results],
            results=[_search_result_response(item) for item in ranked],
            errors=errors,
        )
    except Exception as exc:  # noqa: BLE001
        await task.site_error(site=site_name, message=str(exc))


def _search_result_response(result: SearchResult) -> SearchResultResponse:
    return SearchResultResponse(
        title=result.title,
        download_url=result.download_url,
        source=result.source,
        seeders=result.seeders,
        leechers=result.leechers,
        size_bytes=result.size_bytes,
        details_url=result.details_url,
        subtitle=result.subtitle,
        published_at=result.published_at,
        promotion=result.promotion,
        metadata=result.metadata,
    )


def _candidate_response(
    item: MediaCandidate,
    *,
    track_version_control: bool = False,
) -> MediaCandidateResponse:
    return MediaCandidateResponse(
        title=item.title,
        artist=item.artist,
        album=item.album,
        albums=[item.album] if item.album else [],
        release_date=item.release_date,
        cover_url=item.cover_url,
        source=item.source,
        external_id=item.external_id,
        group_key=_media_candidate_group_key(
            item.title,
            item.artist,
            item.album,
            track_version_control=track_version_control,
        ),
    )


def _scraping_summary_result(summary: ScrapingSummary) -> dict[str, int]:
    return {
        "source_files": summary.source_files,
        "mapped_files": summary.mapped_files,
        "updated_files": summary.updated_files,
        "moved_files": summary.moved_files,
        "failed_files": summary.failed_files,
        "skipped_files": sum(1 for item in summary.results if item.status == "skipped"),
    }


def _suppress_directory_monitor_results(state: AppState, summary: ScrapingSummary) -> None:
    monitor = state.directory_monitor
    if monitor is None:
        return
    monitor.suppress_paths(
        tuple(
            dict.fromkeys(
                path
                for result in summary.results
                for path in (result.source_path, result.library_path)
                if path is not None
            )
        )
    )


def _raise_artist_directory_resolution_failure(summary: ScrapingSummary) -> None:
    failure = next(
        (
            item
            for item in summary.results
            if item.stage == ArtistDirectoryResolutionError.__name__
        ),
        None,
    )
    if failure is None:
        return
    raise ArtistDirectoryResolutionError(
        failure.error_message or "歌手权威名查询或创建失败。"
    )


async def _submit_manual_organize(
    state: AppState, source_files: tuple[Path, ...], task_name: str,
    background: bool, metadata: dict[str, Any],
) -> FileOrganizeResponse | JSONResponse:
    try:
        task_id = await state.task_manager.enqueue(TaskCreate(
            task_type="MANUAL_SCRAPE",
            payload={
                "task_name": task_name,
                "source_files": [str(path) for path in source_files],
                **metadata,
            },
            resource_keys=[_scraping_batch_resource_key("manual-scrape", source_files)],
        ))
        if background:
            return JSONResponse(status_code=202, content={"task_id": task_id})
        task = await state.task_manager.wait_for_task(task_id)
        if task.status != "SUCCEEDED":
            raise RuntimeError(task.error_message or "整理任务未完成")
        return _file_organize_response_from_task_result(task.result or {})
    except Exception as exc:
        state.add_log("metadata", f"Manual scraping failed for {task_name}: {exc}", "ERROR")
        raise HTTPException(status_code=502, detail=f"手动整理失败：{exc}") from exc


def _file_organize_response_from_task_result(
    result: dict[str, Any],
) -> FileOrganizeResponse:
    return FileOrganizeResponse(
        source_files=_optional_int(result.get("source_files")) or 0,
        mapped_files=_optional_int(result.get("mapped_files")) or 0,
        updated_files=_optional_int(result.get("updated_files")) or 0,
        moved_files=_optional_int(result.get("moved_files")) or 0,
        failed_files=_optional_int(result.get("failed_files")) or 0,
        skipped_files=_optional_int(result.get("skipped_files")) or 0,
    )


def _aggregate_media_candidates(
    candidates: list[MediaCandidate],
    *,
    limit: int | None,
    track_version_control: bool = False,
) -> list[MediaCandidateResponse]:
    by_key: dict[tuple[object, ...], MediaCandidateResponse] = {}
    for candidate in candidates:
        if track_version_control:
            signature = build_track_variant_signature(
                title=candidate.title,
                artist=candidate.artist,
                album=candidate.album,
            )
            key = (
                signature.normalized_base_title,
                signature.artist_credit_keys,
                tuple(sorted(signature.strong_variants)),
                signature.collaboration,
            )
        else:
            key = (
                normalize_search_text(candidate.title),
                normalize_search_text(candidate.artist or ""),
            )
        current = by_key.get(key)
        if current is None:
            current = _candidate_response(
                candidate,
                track_version_control=track_version_control,
            )
            by_key[key] = current
        elif not current.cover_url and candidate.cover_url:
            current.cover_url = candidate.cover_url
        album = candidate.album
        if album and album not in current.albums:
            current.albums.append(album)
        if current.album is None and album:
            current.album = album
        if current.release_date is None and candidate.release_date:
            current.release_date = candidate.release_date
    aggregated = list(by_key.values())
    return aggregated if limit is None else aggregated[:limit]


def _media_candidate_group_key(
    title: str,
    artist: str | None,
    album: str | None = None,
    *,
    track_version_control: bool = False,
) -> str:
    if track_version_control:
        signature = build_track_variant_signature(
            title=title,
            artist=artist,
            album=album,
        )
        values = [
            signature.normalized_base_title,
            "+".join(signature.artist_credit_keys),
            "+".join(sorted(signature.strong_variants)),
            "collaboration" if signature.collaboration else "single",
        ]
    else:
        values = [
            normalize_search_text(title),
            normalize_search_text(artist or ""),
        ]
    normalized = "\n".join(values)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _downloader_response(item: DownloaderConfig) -> DownloaderResponse:
    return DownloaderResponse(
        id=item.id,
        name=item.name,
        type=item.type,
        base_url=item.base_url,
        username=item.username,
        password_configured=bool(item.password),
        download_path=item.download_path,
        local_path=item.local_path,
        listen_mode=item.listen_mode,
        monitor_tag=item.monitor_tag,
        is_default=item.is_default,
        enabled=item.enabled,
    )


def _validate_downloader_paths(payload: DownloaderCreateRequest) -> None:
    error = _downloader_path_error(payload)
    if error is not None:
        raise HTTPException(status_code=422, detail=error)


def _downloader_path_error(payload: DownloaderCreateRequest) -> str | None:
    if not payload.download_path.strip():
        return "下载器下载目录不能为空。"
    if not payload.local_path.strip():
        return "下载器本机对应目录不能为空。"
    return None


def _downloader_payload(payload: DownloaderCreateRequest) -> dict[str, object]:
    data = payload.model_dump()
    data["download_path"] = payload.download_path.strip()
    data["local_path"] = payload.local_path.strip()
    data["monitor_tag"] = payload.monitor_tag.strip()
    return data


def _media_server_response(item: MediaServerConfig) -> MediaServerResponse:
    return MediaServerResponse(
        id=item.id,
        name=item.name,
        type=item.type,
        base_url=item.base_url,
        api_key=item.api_key,
        username=item.username,
        password_configured=bool(item.password),
        is_default=item.is_default,
        enabled=item.enabled,
    )


def _validate_media_server_address(payload: MediaServerCreateRequest) -> None:
    error = _media_server_address_error(payload)
    if error is not None:
        raise HTTPException(status_code=422, detail=error)


def _media_server_address_error(payload: MediaServerCreateRequest) -> str | None:
    if payload.enabled and not payload.base_url.strip():
        return "音乐库地址不能为空。"
    return None


def _media_server_payload(payload: MediaServerCreateRequest) -> dict[str, object]:
    data = payload.model_dump()
    data["base_url"] = payload.base_url.strip()
    return data


def _notifier_response(item: NotifierChannel) -> NotifierResponse:
    return NotifierResponse(
        id=item.id,
        name=item.name,
        type=item.type,
        bot_token_configured=bool(item.bot_token),
        webhook_url=item.webhook_url,
        chat_ids=item.chat_ids,
        use_proxy=item.use_proxy,
        enable_download_notify=item.enable_download_notify,
        enable_library_notify=item.enable_library_notify,
        enabled=item.enabled,
    )


def _masked_ai_settings(ai: AiSettings) -> AiSettings:
    return ai.model_copy(update={"api_key": SYSTEM_SECRET_MASK if ai.api_key else ""})


def _system_settings_response(payload: dict[str, Any]) -> SystemSettingsResponse:
    response_payload = copy.deepcopy(payload)
    response_payload["ai_enabled"] = bool(response_payload.pop("ai", {}).get("enabled"))
    discovery = response_payload.get("discovery")
    if not isinstance(discovery, dict):
        discovery = {}
        response_payload["discovery"] = discovery
    discovery["lastfm_api_key"] = (
        SYSTEM_SECRET_MASK if str(discovery.get("lastfm_api_key") or "").strip() else ""
    )
    return SystemSettingsResponse(**response_payload)


def _discovery_chart_response(
    resource_type: DiscoveryResourceType,
    page: DiscoveryChartPage,
) -> DiscoveryChartResponse:
    return DiscoveryChartResponse(
        resource_type=resource_type,
        next_offset=page.next_offset,
        has_more=page.has_more,
        items=[
            DiscoveryChartItemResponse(
                id=item.id,
                resource_type=item.resource_type,
                rank=item.rank,
                name=item.name,
                artist_name=item.artist_name,
                artwork_url=item.artwork_url,
                release_date=item.release_date,
                genres=list(item.genres),
                listeners=item.listeners,
                playcount=item.playcount,
            )
            for item in page.items
        ],
    )


def _discovery_detail_response(item: DiscoveryItemDetail) -> DiscoveryItemDetailResponse:
    return DiscoveryItemDetailResponse(
        id=item.id,
        resource_type=item.resource_type,
        name=item.name,
        artist_name=item.artist_name,
        album_name=item.album_name,
        description=item.description,
        artwork_url=item.artwork_url,
        external_url=item.external_url,
        release_date=item.release_date,
        genres=list(item.genres),
        duration_seconds=item.duration_seconds,
        track_count=item.track_count,
        listeners=item.listeners,
        playcount=item.playcount,
        tracks=[
            DiscoveryTrackResponse(
                id=track.id,
                position=track.position,
                name=track.name,
                artist_name=track.artist_name,
                album_name=track.album_name,
                artwork_url=track.artwork_url,
                duration_seconds=track.duration_seconds,
            )
            for track in item.tracks
        ],
    )


def _dashboard_response(
    summary: dict[str, Any],
    storage: DashboardStorageSummaryResponse,
) -> DashboardResponse:
    library = summary["library"]
    playlists = summary["playlists"]
    downloads = summary["downloads"]
    media = summary["media"]
    tasks = summary["tasks"]
    return DashboardResponse(
        library=DashboardLibrarySummaryResponse(**library),
        playlists=DashboardPlaylistSummaryResponse(**playlists),
        downloads=DashboardDownloadSummaryResponse(
            total=downloads["total"],
            active=downloads["active"],
            completed_7d=downloads["completed_7d"],
            failed=downloads["failed"],
            status_counts=downloads["status_counts"],
            recent=[
                DashboardDownloadItemResponse(
                    id=item.id,
                    name=item.name,
                    state=item.status,
                    progress=item.progress,
                    updated_at=item.updated_at,
                )
                for item in downloads["recent"]
            ],
        ),
        media=DashboardMediaSummaryResponse(
            total=media["total"],
            success=media["success"],
            failed=media["failed"],
            recent_7d=media["recent_7d"],
            recent=[
                DashboardMediaItemResponse(
                    id=item.id,
                    title=item.title,
                    artist=item.artist,
                    source_path=item.source_path,
                    operation_type=item.operation_type,
                    status=item.status,
                    error_message=item.error_message,
                    updated_at=item.updated_at,
                )
                for item in media["recent"]
            ],
        ),
        tasks=DashboardTaskSummaryResponse(**tasks),
        storage=storage,
    )


def _dashboard_storage_response(
    settings_payload: dict[str, Any],
    snapshot: dict[str, Any] | None,
) -> DashboardStorageSummaryResponse:
    config = scraping_config_from_payload(settings_payload)
    mapped_directory = config.mapped_directory if config.mode in {"mapped", "copy"} else None
    source_path = normalize_storage_path(config.source_directory)
    mapped_path = normalize_storage_path(mapped_directory)
    if (
        snapshot is None
        or snapshot.get("source_path") != source_path
        or snapshot.get("mapped_path") != mapped_path
    ):
        return DashboardStorageSummaryResponse(status="waiting")

    status = snapshot.get("status")
    if status not in {"ready", "error"}:
        return DashboardStorageSummaryResponse(status="waiting")
    return DashboardStorageSummaryResponse(
        status=status,
        source_size_bytes=_optional_int(snapshot.get("source_size_bytes")),
        expansion_size_bytes=_optional_int(snapshot.get("expansion_size_bytes")),
        total_size_bytes=_optional_int(snapshot.get("total_size_bytes")),
        calculated_at=_optional_datetime(snapshot.get("calculated_at")),
        error=_optional_string(snapshot.get("error")),
    )


def _system_task_response(item: SystemTask) -> SystemTaskResponse:
    payload = dict(item.payload or {})
    metadata_candidates = payload.pop("metadata_candidates", None)
    if isinstance(metadata_candidates, list):
        payload["metadata_candidate_count"] = len(metadata_candidates)
    return SystemTaskResponse(
        id=item.id,
        task_type=item.task_type,
        status=item.status,
        chain_id=item.chain_id,
        parent_task_id=item.parent_task_id,
        priority=item.priority,
        payload=payload,
        error_message=item.error_message,
        attempts=item.attempts,
        max_attempts=item.max_attempts,
        available_at=item.available_at,
        started_at=item.started_at,
        finished_at=item.finished_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _download_task_response(
    item: TorrentRecord, *, can_retry: bool = False,
    retry_mode: Literal["ai_processing", "library_refresh"] | None = None,
) -> DownloadTaskResponse:
    torrent_hash = None if _is_pending_hash(item.torrent_hash) else item.torrent_hash
    raw_auto_organize_mode = (item.payload or {}).get("auto_organize_mode")
    auto_organize_mode = (
        raw_auto_organize_mode
        if raw_auto_organize_mode in {"downloader", "directory"}
        else None
    )
    return DownloadTaskResponse(
        id=item.id,
        can_retry_processing=can_retry,
        ai_torrent_pending=item.status == "completed" and _record_uses_torrent_ai(item, False),
        torrent_hash=torrent_hash,
        name=item.name,
        creation_type=item.creation_type,
        size_bytes=_optional_int((item.resource_payload or {}).get("size_bytes")),
        state=item.status,
        progress=item.progress,
        save_path=item.save_path,
        source=item.source,
        last_error=item.last_error,
        auto_organize_mode=auto_organize_mode,
        retry_mode=retry_mode,
    )


def _download_task_item_response(item: TorrentRecordItem) -> DownloadTaskItemResponse:
    raw_payload = item.raw_payload or {}
    metadata = item.metadata_payload
    review = raw_payload.get("ai_review")
    if isinstance(review, dict) and item.status not in {"organized", "organize_skipped"}:
        metadata = review.get("metadata") or metadata
    return DownloadTaskItemResponse(
        id=item.id,
        torrent_record_id=item.torrent_record_id,
        file_name=item.file_name,
        file_path=item.file_path,
        size_bytes=_optional_int(raw_payload.get("size")),
        artist=item.artist,
        parsed_title=item.parsed_title,
        metadata_title=item.metadata_title,
        metadata_artist=item.metadata_artist,
        metadata_album=item.metadata_album,
        playlist_track_id=item.playlist_track_id,
        status=item.status,
        last_error=item.last_error,
        metadata_payload=_public_download_item_metadata_payload(metadata),
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _music_library_track_response(item: MusicLibraryTrack) -> MusicLibraryTrackResponse:
    return MusicLibraryTrackResponse(
        id=item.navidrome_id,
        title=item.title,
        artist=item.artist,
        album=item.album,
        duration=item.duration,
        size=item.size,
        year=item.year,
    )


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


def _optional_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = _optional_string(value)
    if text is None:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _is_pending_hash(value: str | None) -> bool:
    return value is None or value.startswith("pending:")


def _site_payload(site: IndexerSite) -> dict[str, object]:
    return {
        "id": site.id,
        "name": site.name,
        "base_url": normalize_site_base_url(site.base_url),
        "cookie": site.cookie,
        "auth_type": site.auth_type,
        "api_key": site.api_key,
        "user_agent": site.user_agent,
        "priority": site.priority,
        "max_concurrency": site.max_concurrency,
        "use_proxy": site.use_proxy,
        "enabled": site.enabled,
    }


def _dedupe_results(results: list[SearchResult]) -> list[SearchResult]:
    by_key: dict[tuple[str, str], SearchResult] = {}
    for result in results:
        current = by_key.get(result.identity_key)
        if current is None or result.seeders > current.seeders:
            by_key[result.identity_key] = result
    return list(by_key.values())


def _filter_by_exclude_keywords(
    results: list[SearchResult],
    exclude_keywords: str,
) -> list[SearchResult]:
    if not exclude_keywords or not exclude_keywords.strip():
        return results
    keywords = [kw.strip().casefold() for kw in exclude_keywords.split("|") if kw.strip()]
    if not keywords:
        return results
    return [
        result
        for result in results
        if not any(kw in (result.title or "").casefold() for kw in keywords)
    ]


def _filter_by_minimum_seeders(
    results: list[SearchResult] | tuple[SearchResult, ...],
    minimum_seeders: int,
) -> list[SearchResult]:
    return [result for result in results if result.seeders >= minimum_seeders]


async def _get_exclude_keywords(state: AppState) -> str:
    settings = await state.repository.get_system_settings()
    search_settings = settings.get("search") or {}
    return str(search_settings.get("exclude_keywords") or "")


async def _get_minimum_seeders(state: AppState) -> int:
    settings = await state.repository.get_system_settings()
    search_settings = settings.get("search") or {}
    return max(0, _optional_int(search_settings.get("minimum_seeders")) or 0)


def _metadata_search_keywords(media: MediaCandidateResponse) -> list[str]:
    keywords: list[str] = []
    albums = media.albums or ([media.album] if media.album else [])
    for value in (media.title, *albums):
        for keyword in _site_keyword_variants(value):
            if keyword and keyword not in keywords:
                keywords.append(keyword)
    return keywords


def _site_keyword_variants(value: str | None) -> list[str]:
    if not value:
        return []
    normalized = value.replace("…", "...")
    if normalized == value:
        return [value]
    return [normalized, value]


def _filter_by_artist(results: list[SearchResult], artist: str | None) -> list[SearchResult]:
    if not artist:
        return results
    artist_values = _artist_credit_base_match_values(artist)
    if not artist_values:
        return results
    return [item for item in results if _resource_matches_artist_values(item, artist_values)]


async def _filter_by_artist_with_aliases(
    state: AppState,
    results: list[SearchResult],
    artist: str | None,
) -> list[SearchResult]:
    if not artist:
        return results
    artist_values = await _artist_credit_match_values(state, artist)
    if not artist_values:
        return results
    return [item for item in results if _resource_matches_artist_values(item, artist_values)]


async def _artist_matches(state: AppState, value: str | None, artist: str | None) -> bool:
    if not artist:
        return True
    if not value:
        return False
    left_values = await _artist_credit_match_values(state, value)
    right_values = await _artist_credit_match_values(state, artist)
    return _artist_value_sets_match(left_values, right_values)


async def _artist_credit_match_values_cached(
    state: AppState,
    artist_credit: str | None,
    cache: dict[str, set[str]] | None,
) -> set[str]:
    if cache is None:
        return await _artist_credit_match_values(state, artist_credit)
    key = artist_credit or ""
    if key not in cache:
        cache[key] = await _artist_credit_match_values(state, artist_credit)
    return cache[key]


async def _artist_credit_match_values(state: AppState, artist_credit: str | None) -> set[str]:
    values: set[str] = set()
    for artist in split_artist_credit(artist_credit):
        candidates = [artist]
        canonical = await state.artist_service.get_canonical_name(artist)
        if canonical:
            candidates.append(canonical)
        candidates.extend(await state.artist_service.get_aliases(artist))
        for candidate in candidates:
            normalized = normalize_search_text(candidate)
            compact = _compact_search_text(normalized)
            match_normalized = normalize_metadata_match_text(candidate)
            if normalized:
                values.add(normalized)
            if compact:
                values.add(compact)
            if match_normalized:
                values.add(match_normalized)
    return values


def _artist_credit_base_match_values(artist_credit: str | None) -> set[str]:
    values: set[str] = set()
    for artist in split_artist_credit(artist_credit):
        normalized = normalize_search_text(artist)
        compact = _compact_search_text(normalized)
        match_normalized = normalize_metadata_match_text(artist)
        if normalized:
            values.add(normalized)
        if compact:
            values.add(compact)
        if match_normalized:
            values.add(match_normalized)
    return values


def _artist_value_sets_match(left_values: set[str], right_values: set[str]) -> bool:
    if not left_values or not right_values:
        return False
    if left_values & right_values:
        return True
    return any(
        _normalized_contains(left, right, _compact_search_text(right))
        or _normalized_contains(right, left, _compact_search_text(left))
        for left in left_values
        for right in right_values
    )


def _resource_matches_artist_values(result: SearchResult, artist_values: set[str]) -> bool:
    text = _resource_text(result)
    return any(
        _normalized_contains(text, value, _compact_search_text(value))
        for value in artist_values
        if value
    )


def _resource_text(result: SearchResult) -> str:
    values = [
        result.title,
        result.subtitle or "",
        result.source,
        result.details_url or "",
        result.published_at or "",
        result.promotion or "",
        json.dumps(result.metadata, ensure_ascii=False),
    ]
    return " ".join(values)


def normalize_search_text(value: str) -> str:
    normalized = _OPENCC_T2S.convert(unicodedata.normalize("NFKC", value))
    normalized = normalized.replace("…", "...")
    normalized = re.sub(r"\s+", " ", normalized.casefold()).strip()
    return normalized


def _compact_search_text(value: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", value)


def _normalized_contains(text: str, needle: str, compact_needle: str) -> bool:
    haystack = normalize_search_text(text)
    if needle and needle in haystack:
        return True
    return bool(compact_needle and compact_needle in _compact_search_text(haystack))


async def _poll_download_tasks(state: AppState) -> None:
    while True:
        try:
            await _poll_download_tasks_once(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log("download", f"Download polling failed: {exc}", "ERROR")
        await asyncio.sleep(DOWNLOAD_POLL_INTERVAL_SECONDS)


async def _monitor_tagged_downloads(state: AppState) -> None:
    while True:
        try:
            await _monitor_tagged_downloads_once(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log("download", f"Tagged download monitoring failed: {exc}", "ERROR")
        await asyncio.sleep(TAGGED_DOWNLOAD_MONITOR_INTERVAL_SECONDS)


async def _monitor_tagged_downloads_once(state: AppState) -> None:
    default = await state.repository.default_downloader()
    if default is None or not default.enabled or default.type != "qbittorrent":
        return
    monitor_tag = default.monitor_tag.strip()
    if not monitor_tag:
        return
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        return
    statuses = await state.downloader.list_downloading_by_tag(monitor_tag)
    monitored_hashes = {
        status.torrent_hash.strip().casefold()
        for status in statuses
        if status.torrent_hash.strip()
    }
    existing_hashes = await state.repository.existing_download_task_hashes(monitored_hashes)
    for status in statuses:
        torrent_hash = status.torrent_hash.strip().casefold()
        if (
            not torrent_hash
            or torrent_hash in existing_hashes
            or status.state != DownloadState.DOWNLOADING
        ):
            continue
        try:
            _, created = await state.repository.create_monitored_download_task(
                torrent_hash=torrent_hash,
                name=status.name or "MusicPilot monitored download",
                progress=status.progress,
                save_path=str(status.save_path) if status.save_path is not None else None,
                size_bytes=(
                    status.size_bytes if status.size_bytes and status.size_bytes > 0 else None
                ),
                downloader_id=default.id,
            )
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "download",
                "Tagged download record creation failed: "
                f"name={status.name}, hash={torrent_hash[:8]}..., error={exc}",
                "ERROR",
            )
            continue
        existing_hashes.add(torrent_hash)
        if created:
            state.add_log(
                "download",
                f"Tagged download discovered: name={status.name}, hash={torrent_hash[:8]}...",
            )


async def _sync_music_library_periodically(state: AppState) -> None:
    refresh_all_playlist_matches = True
    while True:
        try:
            await _sync_music_library_from_media_server(
                state,
                refresh_all_playlist_matches=refresh_all_playlist_matches,
            )
            refresh_all_playlist_matches = False
        except Exception as exc:  # noqa: BLE001
            state.add_log("library", f"Music library sync failed: {exc}", "ERROR")
        await asyncio.sleep(MUSIC_LIBRARY_SYNC_INTERVAL_SECONDS)


async def _refresh_library_storage_periodically(state: AppState) -> None:
    while True:
        try:
            await _refresh_library_storage(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log("library", f"Library storage refresh failed: {exc}", "ERROR")
        await asyncio.sleep(LIBRARY_STORAGE_REFRESH_INTERVAL_SECONDS)


async def _refresh_library_storage(state: AppState) -> None:
    async with state.library_storage_lock:
        settings_payload = await state.repository.get_system_settings()
        config = scraping_config_from_payload(settings_payload)
        source_directory = config.source_directory
        mapped_directory = (
            config.mapped_directory if config.mode in {"mapped", "copy"} else None
        )
        source_path = normalize_storage_path(source_directory)
        mapped_path = normalize_storage_path(mapped_directory)
        previous = await state.repository.get_library_storage_snapshot()
        try:
            if source_directory is None:
                raise RuntimeError("Source directory is not configured.")
            usage = await asyncio.to_thread(
                calculate_library_storage_usage,
                source_directory,
                mapped_directory,
            )
        except Exception as exc:  # noqa: BLE001
            snapshot = _library_storage_error_snapshot(
                previous,
                source_path=source_path,
                mapped_path=mapped_path,
                error=str(exc),
            )
            await state.repository.update_library_storage_snapshot(snapshot)
            raise

        calculated_at = datetime.now(UTC).isoformat()
        await state.repository.update_library_storage_snapshot(
            {
                "status": "ready",
                "source_path": source_path,
                "mapped_path": mapped_path,
                "source_size_bytes": usage.source_size_bytes,
                "expansion_size_bytes": usage.expansion_size_bytes,
                "total_size_bytes": usage.total_size_bytes,
                "calculated_at": calculated_at,
                "error": None,
            }
        )
        state.add_log(
            "library",
            "Library storage refreshed: "
            f"source={usage.source_size_bytes}, expansion={usage.expansion_size_bytes}, "
            f"total={usage.total_size_bytes}",
        )


def _library_storage_error_snapshot(
    previous: dict[str, Any] | None,
    *,
    source_path: str,
    mapped_path: str,
    error: str,
) -> dict[str, Any]:
    same_paths = bool(
        previous
        and previous.get("source_path") == source_path
        and previous.get("mapped_path") == mapped_path
    )
    previous_result = (
        previous if same_paths and previous and previous.get("calculated_at") else None
    )
    return {
        "status": "error",
        "source_path": source_path,
        "mapped_path": mapped_path,
        "source_size_bytes": (
            previous_result.get("source_size_bytes") if previous_result is not None else None
        ),
        "expansion_size_bytes": (
            previous_result.get("expansion_size_bytes") if previous_result is not None else None
        ),
        "total_size_bytes": (
            previous_result.get("total_size_bytes") if previous_result is not None else None
        ),
        "calculated_at": (
            previous_result.get("calculated_at") if previous_result is not None else None
        ),
        "error": error,
    }


async def _sync_music_library_after_refresh(
    state: AppState, scan_client: MediaServerClient | None = None,
) -> None:
    try:
        if scan_client is None:
            await asyncio.sleep(MUSIC_LIBRARY_SYNC_AFTER_REFRESH_DELAY_SECONDS)
        else:
            await scan_client.wait_for_scan()
        await _sync_music_library_from_media_server(state)
    except Exception as exc:  # noqa: BLE001
        state.add_log("library", f"Music library sync after refresh failed: {exc}", "ERROR")


async def _refresh_music_library_after_change(
    state: AppState,
    reason: str,
    *,
    wait_for_scan: bool = False,
) -> bool:
    try:
        server = await state.repository.default_media_server()
        if server is None:
            state.add_log(
                "library",
                f"Music library refresh skipped: no media server, reason={reason}",
                "WARNING",
            )
            return False
        client = build_media_server_client(server)
        await client.start_scan()
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "library",
            f"Music library refresh failed: reason={reason}, error={exc}",
            "ERROR",
        )
        return False
    state.add_log(
        "library",
        f"Media library refresh requested: reason={reason}",
    )
    sync_task = asyncio.create_task(
        _sync_music_library_after_refresh(state, client if wait_for_scan else None),
        name="musicpilot-music-library-sync-after-refresh",
    )
    state._background_tasks.add(sync_task)
    sync_task.add_done_callback(state._background_tasks.discard)
    return True


async def _sync_music_library_from_media_server(
    state: AppState,
    *,
    refresh_all_playlist_matches: bool = False,
) -> int:
    async with state.music_library_sync_lock:
        sync_started_at = time.perf_counter()
        server = await state.repository.default_media_server()
        if server is None:
            state.add_log("library", "Music library sync skipped: no media server", "WARNING")
            return 0

        baseline_rss_kib = _current_process_rss_kib()
        state.add_log(
            "library",
            "Music library sync started: "
            f"rss_kib={_rss_log_value(baseline_rss_kib)}, "
            f"refresh_all_playlist_matches={refresh_all_playlist_matches}",
        )
        recover_full_playlist_matches = (
            await state.repository.get_music_library_sync_recovery()
        )
        await state.repository.set_music_library_sync_recovery(incomplete=True)

        client = build_media_server_client(server)
        playback_stats = None
        try:
            playback_stats = await client.get_playback_stats()
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "library",
                f"Music library playback stats unavailable: {exc}",
                "WARNING",
            )
        synced_at = datetime.now(UTC)
        seen_ids: set[str] = set()
        changed_track_ids: list[int] = []
        deleted_track_ids: list[int] = []
        page_count = 0
        written = 0
        unchanged = 0
        fetch_ms = 0.0
        database_ms = 0.0
        page_rss_peak_kib = baseline_rss_kib

        async with contextlib.aclosing(client.iter_track_pages()) as pages:
            while True:
                page_started_at = time.perf_counter()
                fetch_started_at = time.perf_counter()
                try:
                    page = await anext(pages)
                except StopAsyncIteration:
                    fetch_ms += _elapsed_ms(fetch_started_at)
                    break
                fetch_ms += _elapsed_ms(fetch_started_at)
                page_count += 1
                if page_count > MUSIC_LIBRARY_SYNC_MAX_PAGES:
                    raise RuntimeError(
                        "Music library sync exceeded the 10000-page safety limit."
                    )

                page_ids: set[str] = set()
                page_tracks: list[MediaServerTrack] = []
                duplicate_page_ids = 0
                duplicate_previous_ids = 0
                for track in page.tracks:
                    if track.id in page_ids:
                        duplicate_page_ids += 1
                        continue
                    page_ids.add(track.id)
                    if track.id in seen_ids:
                        duplicate_previous_ids += 1
                        continue
                    seen_ids.add(track.id)
                    page_tracks.append(track)
                if duplicate_page_ids:
                    state.add_log(
                        "library",
                        "Music library sync page contained duplicate IDs: "
                        f"page={page_count}, duplicates={duplicate_page_ids}",
                        "WARNING",
                    )
                if duplicate_previous_ids:
                    state.add_log(
                        "library",
                        "Music library sync page repeated IDs from previous pages: "
                        f"page={page_count}, duplicates={duplicate_previous_ids}",
                        "WARNING",
                    )
                if not page_tracks:
                    raise RuntimeError(
                        "Music library pagination did not advance: "
                        f"page {page_count} contained no new track IDs."
                    )

                payloads = [_media_server_track_payload(track) for track in page_tracks]
                database_started_at = time.perf_counter()
                page_result = await state.repository.sync_music_library_track_page(
                    payloads,
                    synced_at=synced_at,
                )
                page_database_ms = _elapsed_ms(database_started_at)
                database_ms += page_database_ms
                written += page_result.written
                unchanged += page_result.unchanged
                changed_track_ids.extend(page_result.changed_track_ids)

                page_rss_kib = _current_process_rss_kib()
                if page_rss_kib is not None:
                    page_rss_peak_kib = max(page_rss_peak_kib or 0, page_rss_kib)
                state.add_log(
                    "library",
                    "Music library sync page completed: "
                    f"page={page_count}, raw={page.raw_count}, "
                    f"tracks={page_result.total}, total={len(seen_ids)}, "
                    f"written={page_result.written}, unchanged={page_result.unchanged}, "
                    f"database_ms={page_database_ms:.1f}, "
                    f"page_ms={_elapsed_ms(page_started_at):.1f}, "
                    f"rss_kib={_rss_log_value(page_rss_kib)}, "
                    f"page_rss_peak_kib={_rss_log_value(page_rss_peak_kib)}",
                )
                del page_result, payloads, page_tracks, page_ids, page
        del pages

        total = len(seen_ids)
        enumeration_rss_kib = _current_process_rss_kib()
        state.add_log(
            "library",
            "Music library enumeration completed: "
            f"pages={page_count}, tracks={total}, written={written}, "
            f"unchanged={unchanged}, fetch_ms={fetch_ms:.1f}, "
            f"database_ms={database_ms:.1f}, "
            f"rss_kib={_rss_log_value(enumeration_rss_kib)}, "
            f"page_rss_peak_kib={_rss_log_value(page_rss_peak_kib)}",
        )

        deletion_started_at = time.perf_counter()
        deleted_track_ids.extend(
            await state.repository.delete_music_library_tracks_missing_from(
                seen_ids,
                page_size=MEDIA_SERVER_TRACK_PAGE_SIZE,
            )
        )
        deletion_ms = _elapsed_ms(deletion_started_at)
        seen_ids.clear()
        del seen_ids
        deletion_rss_kib = _current_process_rss_kib()
        state.add_log(
            "library",
            "Music library deletion completed: "
            f"deleted={len(deleted_track_ids)}, deletion_ms={deletion_ms:.1f}, "
            f"rss_kib={_rss_log_value(deletion_rss_kib)}",
        )

        if playback_stats is not None:
            await state.repository.update_music_library_playback_stats(playback_stats)

        matching_started_at = time.perf_counter()
        refresh_all = recover_full_playlist_matches or refresh_all_playlist_matches
        if refresh_all:
            matched = await _refresh_playlist_library_matches(state)
        else:
            matched = await _refresh_playlist_matches_for_library_changes(
                state,
                changed_track_ids=changed_track_ids,
                deleted_track_ids=deleted_track_ids,
            )
        matching_ms = _elapsed_ms(matching_started_at)
        matching_rss_kib = _current_process_rss_kib()
        state.add_log(
            "library",
            "Music library playlist matching completed: "
            f"mode={'full' if refresh_all else 'incremental'}, matched={matched}, "
            f"matching_ms={matching_ms:.1f}, "
            f"rss_kib={_rss_log_value(matching_rss_kib)}",
        )

        await _sync_all_playlist_library_bindings(state)

        await state.repository.set_music_library_sync_recovery(incomplete=False)
        final_rss_kib = _current_process_rss_kib()
        state.add_log(
            "library",
            f"Music library synced: {total} track(s), "
            f"pages={page_count}, written={written}, unchanged={unchanged}, "
            f"changed={len(changed_track_ids)}, deleted={len(deleted_track_ids)}, "
            f"playlist_matches={matched}, fetch_ms={fetch_ms:.1f}, "
            f"database_ms={database_ms:.1f}, deletion_ms={deletion_ms:.1f}, "
            f"matching_ms={matching_ms:.1f}, total_ms={_elapsed_ms(sync_started_at):.1f}, "
            f"baseline_rss_kib={_rss_log_value(baseline_rss_kib)}, "
            f"final_rss_kib={_rss_log_value(final_rss_kib)}, "
            f"page_rss_peak_kib={_rss_log_value(page_rss_peak_kib)}",
        )
        return total


def _current_process_rss_kib() -> int | None:
    status_path = Path("/proc/self/status")
    try:
        status = status_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in status.splitlines():
        if not line.startswith("VmRSS:"):
            continue
        parts = line.split()
        if len(parts) < 2:
            return None
        try:
            return int(parts[1])
        except ValueError:
            return None
    return None


def _rss_log_value(value: int | None) -> str:
    return str(value) if value is not None else "unavailable"


def _media_server_track_payload(track: MediaServerTrack) -> dict[str, Any]:
    return {
        "id": getattr(track, "id", ""),
        "title": getattr(track, "title", ""),
        "artist": getattr(track, "artist", None),
        "album": getattr(track, "album", None),
        "duration": getattr(track, "duration", None),
        "size": getattr(track, "size", None),
        "year": getattr(track, "year", None),
        "suffix": getattr(track, "suffix", None),
        "path": getattr(track, "path", None),
        "contentType": getattr(track, "content_type", None),
        "raw_payload": getattr(track, "raw_payload", {}),
    }


async def _playlist_sync_media_server(
    state: AppState,
    media_server_id: str | None,
) -> MediaServerConfig:
    server = (
        await state.repository.get_media_server(media_server_id)
        if media_server_id
        else await state.repository.default_media_server()
    )
    if server is None:
        if media_server_id:
            raise ValueError("选择的媒体服务器用户不存在。")
        raise ValueError("请先配置并启用默认媒体服务器。")
    if not server.enabled:
        raise ValueError("请选择已启用的媒体服务器用户。")
    return server


async def _sync_playlist_to_media_server(
    state: AppState,
    playlist: Playlist,
    *,
    media_server_id: str | None = None,
    public: bool = False,
) -> tuple[str | None, int, str]:
    server = await _playlist_sync_media_server(state, media_server_id)
    matched_tracks = await state.repository.list_matched_playlist_library_tracks(playlist.id)
    song_ids = [
        library_track.navidrome_id
        for _, library_track in matched_tracks
        if library_track.navidrome_id
    ]
    client = build_media_server_client(server)
    result = await client.sync_playlist(name=playlist.name, song_ids=song_ids, public=public)
    state.add_log(
        "playlist",
        "Playlist synced to music library: "
        f"playlist_id={playlist.id}, name={playlist.name}, "
        f"media_server={server.name}, username={server.username or '-'}, public={public}, "
        f"library_playlist_id={result.playlist_id or '-'}, "
        f"mode={result.mode}, tracks={result.synced_count}",
    )
    return result.playlist_id, result.synced_count, result.mode


def _merged_playlist_song_counts(
    baseline_song_ids: Iterable[str],
    local_song_ids: Iterable[str],
    remote_song_ids: Iterable[str],
) -> Counter[str]:
    baseline_counts = Counter(baseline_song_ids)
    local_counts = Counter(local_song_ids)
    remote_counts = Counter(remote_song_ids)
    target_counts: Counter[str] = Counter()
    for song_id in baseline_counts.keys() | local_counts.keys() | remote_counts.keys():
        baseline_count = baseline_counts[song_id]
        added_count = max(
            max(0, local_counts[song_id] - baseline_count),
            max(0, remote_counts[song_id] - baseline_count),
        )
        removed_count = max(
            max(0, baseline_count - local_counts[song_id]),
            max(0, baseline_count - remote_counts[song_id]),
        )
        target_count = max(0, baseline_count + added_count - removed_count)
        if target_count:
            target_counts[song_id] = target_count
    return target_counts


def _ordered_playlist_song_ids(
    target_counts: Counter[str],
    local_song_ids: Iterable[str],
    remote_song_ids: Iterable[str],
) -> list[str]:
    remaining = target_counts.copy()
    ordered: list[str] = []
    for song_ids in (local_song_ids, remote_song_ids):
        for song_id in song_ids:
            if remaining[song_id] <= 0:
                continue
            ordered.append(song_id)
            remaining[song_id] -= 1
    if any(remaining.values()):
        raise RuntimeError("Playlist merge could not resolve the target song order.")
    return ordered


async def _reconcile_playlist_with_media_server(
    state: AppState,
    playlist: Playlist,
    *,
    server: MediaServerConfig,
    public: bool,
    baseline_song_ids: Iterable[str],
    force_write: bool = False,
) -> PlaylistLibraryReconcileResult:
    client = build_media_server_client(server)
    remote_playlist = await client.get_playlist(name=playlist.name)
    matched_tracks = await state.repository.list_matched_playlist_library_tracks(playlist.id)
    local_song_ids = [
        library_track.navidrome_id
        for _, library_track in matched_tracks
        if library_track.navidrome_id
    ]
    normalized_baseline = [
        str(song_id).strip() for song_id in baseline_song_ids if str(song_id).strip()
    ]
    remote_song_ids = (
        [track.id for track in remote_playlist.tracks] if remote_playlist is not None else []
    )
    target_counts = (
        _merged_playlist_song_counts(
            normalized_baseline,
            local_song_ids,
            remote_song_ids,
        )
        if remote_playlist is not None
        else Counter(local_song_ids)
    )
    merged_song_ids = _ordered_playlist_song_ids(
        target_counts,
        local_song_ids,
        remote_song_ids,
    )

    if (
        not force_write
        and remote_playlist is not None
        and Counter(remote_song_ids) == target_counts
    ):
        library_playlist_id = remote_playlist.id
        sync_mode = "unchanged"
    else:
        sync_result = await client.sync_playlist(
            name=playlist.name,
            song_ids=merged_song_ids,
            public=public,
        )
        library_playlist_id = sync_result.playlist_id
        sync_mode = sync_result.mode

    remote_library_tracks = (
        [track for track in remote_playlist.tracks if target_counts[track.id]]
        if remote_playlist is not None
        else []
    )
    if remote_library_tracks:
        await state.repository.sync_music_library_track_page(
            [_media_server_track_payload(track) for track in remote_library_tracks],
            synced_at=datetime.now(UTC),
        )
    added, removed = await state.repository.reconcile_playlist_library_song_counts(
        playlist_id=playlist.id,
        media_server_id=server.id,
        target_counts=target_counts,
    )
    reconciled_tracks = await state.repository.list_matched_playlist_library_tracks(playlist.id)
    reconciled_song_ids = tuple(
        library_track.navidrome_id
        for _, library_track in reconciled_tracks
        if library_track.navidrome_id
    )
    if Counter(reconciled_song_ids) != target_counts:
        raise RuntimeError("MusicPilot playlist did not reach the merged sync state.")
    state.add_log(
        "playlist",
        "Playlist synchronized bidirectionally: "
        f"playlist_id={playlist.id}, name={playlist.name}, "
        f"media_server={server.name}, username={server.username or '-'}, public={public}, "
        f"library_playlist_id={library_playlist_id or '-'}, mode={sync_mode}, "
        f"tracks={len(reconciled_song_ids)}, added_to_musicpilot={added}, "
        f"removed_from_musicpilot={removed}",
    )
    return PlaylistLibraryReconcileResult(
        playlist_id=library_playlist_id,
        song_ids=reconciled_song_ids,
        mode=sync_mode,
        added_to_musicpilot=added,
        removed_from_musicpilot=removed,
    )


def _playlist_library_sync_lock(
    state: AppState,
    playlist_id: int,
    media_server_id: str,
) -> asyncio.Lock:
    key = (playlist_id, media_server_id)
    lock = state.playlist_library_sync_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        state.playlist_library_sync_locks[key] = lock
    return lock


async def _trigger_playlist_library_auto_sync(state: AppState, playlist_id: int) -> None:
    try:
        bindings = await state.repository.list_enabled_playlist_library_sync_bindings(
            playlist_id
        )
        media_server_ids = {binding.media_server_id for binding in bindings}
        media_server_ids.update(
            media_server_id
            for pending_playlist_id, media_server_id in (
                state.pending_playlist_library_sync_bindings
            )
            if pending_playlist_id == playlist_id
        )
        if not media_server_ids:
            return
        await asyncio.gather(
            *(
                _sync_playlist_library_binding(
                    state,
                    playlist_id=playlist_id,
                    media_server_id=media_server_id,
                )
                for media_server_id in media_server_ids
            )
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "playlist",
            "Automatic playlist library sync check failed: "
            f"playlist_id={playlist_id}, error={exc}",
            "ERROR",
        )


async def _sync_all_playlist_library_bindings(state: AppState) -> None:
    bindings = await state.repository.list_enabled_playlist_library_sync_bindings()
    await asyncio.gather(
        *(
            _sync_playlist_library_binding(
                state,
                playlist_id=binding.playlist_id,
                media_server_id=binding.media_server_id,
            )
            for binding in bindings
        )
    )


async def _sync_playlist_library_binding(
    state: AppState,
    *,
    playlist_id: int,
    media_server_id: str,
) -> None:
    try:
        async with _playlist_library_sync_lock(state, playlist_id, media_server_id):
            binding = await state.repository.get_playlist_library_sync_binding(
                playlist_id,
                media_server_id,
            )
            if binding is None:
                return
            server = await state.repository.get_media_server(media_server_id)
            if server is None or not server.enabled:
                return
            playlist = await state.repository.get_playlist(playlist_id)
            if playlist is None:
                return
            result = await _reconcile_playlist_with_media_server(
                state,
                playlist,
                server=server,
                public=binding.public,
                baseline_song_ids=binding.last_synced_song_ids,
            )
            await state.repository.update_playlist_library_sync_binding_state(
                binding.id,
                list(result.song_ids),
            )
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "playlist",
            "Automatic playlist library sync failed: "
            f"playlist_id={playlist_id}, media_server_id={media_server_id}, error={exc}",
            "ERROR",
        )


async def _delete_task_torrent(
    state: AppState,
    task: TorrentRecord,
    *,
    delete_files: bool,
) -> None:
    await _delete_torrent_hash(state, task.torrent_hash, delete_files=delete_files)


async def _delete_torrent_hash(
    state: AppState,
    torrent_hash: str | None,
    *,
    delete_files: bool,
) -> None:
    if _is_pending_hash(torrent_hash):
        return
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        raise RuntimeError("Downloader is unavailable.")
    await state.downloader.delete_torrent(torrent_hash or "", delete_files=delete_files)


async def _delete_media_source(state: AppState, media: MediaFile) -> None:
    if media.torrent_hash and not _is_pending_hash(media.torrent_hash):
        await _delete_torrent_hash(state, media.torrent_hash, delete_files=True)
        return
    await _delete_file_path(Path(media.source_path))


async def _delete_media_record(
    state: AppState,
    media: MediaFile,
    mode: MediaDeleteMode,
    *,
    config: ScrapingConfig | None = None,
) -> bool:
    if mode in {"media_file", "all"}:
        removes_library_result = _media_delete_removes_library_result(media, mode)
        library_path: str | None = None
        library_paths: tuple[Path, ...] = ()
        old_file_size: int | None = None
        if removes_library_result:
            if config is None:
                raise RuntimeError("Scraping configuration is required for media deletion.")
            library_path = media.library_path
            if not library_path:
                raise RuntimeError("Media library path is required for media deletion.")
            library_paths = _media_library_path_candidates(library_path, config)
            old_file_size = next(
                (
                    size
                    for library_path in library_paths
                    if (size := _file_size_or_none(str(library_path))) is not None
                ),
                None,
            )
        if mode == "all":
            await _delete_media_source(state, media)
        if removes_library_result:
            if config is None or library_path is None:
                raise RuntimeError("Media deletion preparation is incomplete.")
            await _delete_music_library_tracks_for_media(
                state,
                media,
                library_paths,
                old_file_size,
                config,
                context="media deletion",
            )
            await _delete_file_path(Path(library_path))
    return await state.repository.delete_media_file(media.id)


def _media_delete_removes_library_result(media: MediaFile, mode: MediaDeleteMode) -> bool:
    return mode in {"media_file", "all"} and media.status == "success" and bool(media.library_path)


async def _prepare_source_file_reorganize(
    state: AppState,
    source_path: Path,
    config: ScrapingConfig,
) -> tuple[Path, ...]:
    source_roots = tuple(path for path in (config.source_directory,) if path is not None)
    source_keys = _path_match_keys(source_path, source_roots)
    exclude_paths: list[Path] = []
    seen_ids: set[int] = set()
    for media in await state.repository.list_media_files():
        if media.id in seen_ids:
            continue
        if not _path_matches_any_key(media.source_path, source_keys, source_roots):
            continue
        seen_ids.add(media.id)
        exclude_paths.extend(await _prepare_media_record_reorganize(state, media, config))
    return tuple(exclude_paths)


async def _prepare_media_record_reorganize(
    state: AppState,
    media: MediaFile,
    config: ScrapingConfig,
) -> tuple[Path, ...]:
    exclude_paths: list[Path] = []
    old_file_size: int | None = None
    if media.library_path:
        library_paths = _media_library_path_candidates(media.library_path, config)
        exclude_paths.extend(library_paths)
        old_file_size = next(
            (
                size
                for library_path in library_paths
                if (size := _file_size_or_none(str(library_path))) is not None
            ),
            None,
        )
        await _delete_music_library_tracks_for_media(
            state,
            media,
            library_paths,
            old_file_size,
            config,
            context="reorganization",
        )
        for library_path in library_paths:
            if media.status != "success":
                continue
            if await asyncio.to_thread(
                _paths_are_same_file,
                library_path,
                Path(media.source_path),
            ):
                continue
            await _delete_file_path(library_path)
            break
    elif media.error_message:
        legacy_paths = _media_existing_path_candidates(media.error_message, config)
        exclude_paths.extend(legacy_paths)
        old_file_size = next(
            (
                size
                for legacy_path in legacy_paths
                if (size := _file_size_or_none(str(legacy_path))) is not None
            ),
            None,
        )
        await _delete_music_library_tracks_for_media(
            state,
            media,
            legacy_paths,
            old_file_size,
            config,
            context="reorganization",
        )
        for legacy_path in legacy_paths:
            await _delete_file_path(legacy_path)
            break
    await state.repository.delete_media_file(media.id)
    return tuple(exclude_paths)


async def _delete_music_library_tracks_for_media(
    state: AppState,
    media: MediaFile,
    library_paths: tuple[Path, ...],
    old_file_size: int | None,
    config: ScrapingConfig,
    *,
    context: str,
) -> None:
    tracks = await state.repository.list_music_library_tracks()
    library_roots = tuple(
        path for path in (config.mapped_directory, config.source_directory) if path is not None
    )
    path_keys = {
        key for path in library_paths for key in _path_match_keys(path, library_roots)
    }
    matched = [
        track
        for track in tracks
        if _path_matches_any_key(track.path, path_keys, library_roots)
    ]
    if not matched:
        identity = (
            normalize_metadata_match_text(media.title or ""),
            normalize_metadata_match_text(media.artist or ""),
            normalize_metadata_match_text(media.album or ""),
        )
        if all(identity) and old_file_size is not None:
            candidates = [
                track
                for track in tracks
                if (
                    normalize_metadata_match_text(track.title),
                    normalize_metadata_match_text(track.artist or ""),
                    normalize_metadata_match_text(track.album or ""),
                )
                == identity
                and track.size == old_file_size
            ]
            if len(candidates) == 1:
                matched = candidates
            elif len(candidates) > 1:
                state.add_log(
                    "library",
                    "Music library cleanup skipped ambiguous metadata match: "
                    f"context={context}, media_id={media.id}, candidates={len(candidates)}",
                    "WARNING",
                )
    if not matched:
        return
    matched_track_ids = tuple(track.id for track in matched)
    affected_playlist_ids = await state.repository.list_playlist_ids_by_matched_library_tracks(
        matched_track_ids
    )
    deleted = await state.repository.delete_music_library_tracks(matched_track_ids)
    for playlist_id in affected_playlist_ids:
        await _refresh_playlist_library_matches(state, playlist_id)
    state.add_log(
        "library",
        f"Removed music library track(s): "
        f"context={context}, media_id={media.id}, deleted={deleted}",
    )


def _media_existing_path_candidates(message: str, config: ScrapingConfig) -> tuple[Path, ...]:
    match = re.search(r"(?:已存在路径|原路径)=([^，]+)", message)
    if match is None:
        return ()
    return _media_library_path_candidates(match.group(1).strip(), config)


def _media_library_path_candidates(value: str, config: ScrapingConfig) -> tuple[Path, ...]:
    raw = Path(value)
    candidates: list[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        for root in (config.mapped_directory, config.source_directory):
            if root is not None:
                candidates.append(root / raw)
        candidates.append(raw)
    deduped: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = _normalized_path_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(candidate)
    return tuple(deduped)


def _paths_are_same_file(left: Path, right: Path) -> bool:
    try:
        if left.exists() and right.exists():
            return left.samefile(right)
    except OSError:
        return False
    return _path_match_key(left) == _path_match_key(right)


async def _delete_file_path(path: Path) -> None:
    await asyncio.to_thread(_delete_file_path_sync, path)


def _delete_file_path_sync(path: Path) -> None:
    if not path.exists():
        return
    if not path.is_file():
        raise RuntimeError(f"Refusing to delete non-file path: {path}")
    path.unlink()


def _file_size_or_none(path: str | None) -> int | None:
    if not path:
        return None
    try:
        target = Path(path)
        if target.is_file():
            return target.stat().st_size
    except OSError:
        return None
    return None


def _scraping_source_root_or_409(config: ScrapingConfig) -> Path:
    return _scraping_file_root_or_409(config, "source")


def _directory_list_response(raw_path: str | None) -> DirectoryListResponse:
    if not raw_path:
        if os.name == "nt":
            entries = [
                DirectoryEntryResponse(name=str(drive), path=str(drive))
                for drive in _windows_directory_roots()
            ]
            return DirectoryListResponse(
                breadcrumbs=[DirectoryBreadcrumbResponse(title="根目录", path="")],
                entries=entries,
            )
        directory = Path("/")
    else:
        directory = Path(raw_path).expanduser()
        if not directory.is_absolute():
            raise HTTPException(status_code=400, detail="只能选择绝对目录路径。")

    try:
        directory = directory.resolve(strict=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="目录不存在。") from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"无法读取目录：{exc}") from exc
    if not directory.is_dir():
        raise HTTPException(status_code=422, detail="只能选择目录。")

    try:
        entries = _directory_browser_entries(directory)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="没有权限读取该目录。") from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"无法读取目录：{exc}") from exc

    return DirectoryListResponse(
        path=str(directory),
        parent=_directory_browser_parent(directory),
        breadcrumbs=_directory_browser_breadcrumbs(directory),
        entries=entries,
    )


def _windows_directory_roots() -> tuple[Path, ...]:
    roots: list[Path] = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        try:
            if root.is_dir():
                roots.append(root)
        except OSError:
            continue
    return tuple(roots)


def _directory_browser_entries(directory: Path) -> list[DirectoryEntryResponse]:
    entries: list[DirectoryEntryResponse] = []
    for item in directory.iterdir():
        try:
            resolved = item.resolve(strict=True)
            if not resolved.is_dir():
                continue
        except OSError:
            continue
        entries.append(DirectoryEntryResponse(name=item.name, path=str(resolved)))
    entries.sort(key=lambda item: item.name.casefold())
    return entries


def _directory_browser_parent(directory: Path) -> str | None:
    if directory.parent != directory:
        return str(directory.parent)
    if os.name == "nt":
        return ""
    return None


def _directory_browser_breadcrumbs(directory: Path) -> list[DirectoryBreadcrumbResponse]:
    if os.name == "nt":
        breadcrumbs = [DirectoryBreadcrumbResponse(title="根目录", path="")]
        anchor = Path(directory.anchor)
        breadcrumbs.append(DirectoryBreadcrumbResponse(title=directory.anchor, path=str(anchor)))
        current = anchor
        for part in directory.relative_to(anchor).parts:
            current /= part
            breadcrumbs.append(DirectoryBreadcrumbResponse(title=part, path=str(current)))
        return breadcrumbs

    breadcrumbs = [DirectoryBreadcrumbResponse(title="/", path="/")]
    current = Path("/")
    for part in directory.relative_to(current).parts:
        current /= part
        breadcrumbs.append(DirectoryBreadcrumbResponse(title=part, path=str(current)))
    return breadcrumbs


def _manual_source_file_for_task(config: ScrapingConfig, source_path: str) -> Path:
    configured_root = config.source_directory
    if configured_root is None:
        raise RuntimeError("Scraping source directory is not configured.")
    root = configured_root.expanduser().resolve(strict=False)
    source_file = Path(source_path).expanduser().resolve(strict=False)
    if not source_file.is_relative_to(root):
        raise RuntimeError("Source file is outside the configured scraping directory.")
    if not source_file.is_file() or not _is_audio_file(source_file):
        raise RuntimeError("Source audio file is missing.")
    return source_file


def _scraping_file_root_or_409(config: ScrapingConfig, root_type: str) -> Path:
    if root_type == "mapped":
        configured = config.mapped_directory
        label = "映射目录"
    else:
        configured = config.source_directory
        label = "源文件目录"
    if configured is None:
        raise HTTPException(status_code=409, detail=f"请先配置刮削{label}。")
    root = configured.expanduser().resolve()
    if not root.exists():
        raise HTTPException(status_code=404, detail=f"刮削{label}不存在。")
    if not root.is_dir():
        raise HTTPException(status_code=422, detail=f"刮削{label}不是目录。")
    return root


def _resolve_source_relative_path(root: Path, relative_path: str) -> Path:
    relative = Path(relative_path or "")
    if relative.is_absolute():
        raise HTTPException(status_code=400, detail="只能访问当前文件目录下的相对路径。")
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=403, detail="不能访问当前文件目录之外的路径。")
    return target


def _resolve_source_delete_path(root: Path, relative_path: str) -> Path:
    relative = Path(relative_path or "")
    if relative.is_absolute():
        raise HTTPException(status_code=400, detail="只能访问当前文件目录下的相对路径。")
    if not relative.parts:
        raise HTTPException(status_code=400, detail="不能删除当前文件目录。")
    parent = (root / relative).parent.resolve()
    if not parent.is_relative_to(root):
        raise HTTPException(status_code=403, detail="不能访问当前文件目录之外的路径。")
    return parent / relative.name


def _delete_music_library_file(root: Path, stored_path: str | None) -> None:
    if not stored_path:
        raise HTTPException(status_code=409, detail="这首歌没有可用的音乐库文件路径。")
    path = Path(stored_path)
    if path.is_absolute():
        if not path.is_relative_to(root):
            raise HTTPException(status_code=403, detail="歌曲文件不在配置的音乐库目录内。")
        path = path.relative_to(root)
    if path.anchor or not path.parts or ".." in path.parts:
        raise HTTPException(status_code=403, detail="歌曲文件不在配置的音乐库目录内。")
    target = _resolve_source_delete_path(root, str(path))
    if not stat.S_ISREG(target.lstat().st_mode):
        raise HTTPException(status_code=409, detail="找不到可删除的歌曲文件。")
    target.unlink()


def _source_relative_path(root: Path, path: Path) -> str:
    if path == root:
        return ""
    return path.relative_to(root).as_posix()


def _source_parent_path(root: Path, path: Path) -> str | None:
    if path == root:
        return None
    return _source_relative_path(root, path.parent)


def _source_directory_entries(
    root: Path,
    directory: Path,
    query: str = "",
    limit: int = 500,
) -> list[FileEntryResponse]:
    entries: list[FileEntryResponse] = []
    for item in directory.iterdir():
        entry = _source_entry_response(root, item)
        if entry is None:
            continue
        entries.append(entry)
    entries.sort(key=lambda item: (item.type != "directory", item.name.casefold()))
    return entries


def _source_search_entries(
    root: Path,
    directory: Path,
    query: str,
    limit: int = 500,
) -> list[FileEntryResponse]:
    needle = query.casefold()
    entries: list[FileEntryResponse] = []
    pending = [directory]
    while pending and len(entries) < limit:
        current = pending.pop()
        try:
            items = list(current.iterdir())
        except OSError:
            continue
        subdirectories: list[Path] = []
        for item in items:
            entry = _source_entry_response(root, item)
            if entry is None:
                continue
            if entry.type == "directory" and entry.path == _source_relative_path(root, item):
                subdirectories.append(item)
            text = f"{entry.name} {entry.path}".casefold()
            if needle not in text:
                continue
            entries.append(entry)
            if len(entries) >= limit:
                break
        pending.extend(reversed(subdirectories))
    entries.sort(key=lambda item: (item.type != "directory", item.path.casefold()))
    return entries


def _source_entry_response(root: Path, path: Path) -> FileEntryResponse | None:
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            return None
        file_stat = resolved.stat()
    except OSError:
        return None
    if stat.S_ISDIR(file_stat.st_mode):
        if (
            path.name.startswith(".")
            or path.name.casefold() == "@eadir"
            or resolved.name.startswith(".")
            or resolved.name.casefold() == "@eadir"
            or getattr(file_stat, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
        ):
            return None
        entry_type = "directory"
        size = None
    elif stat.S_ISREG(file_stat.st_mode):
        entry_type = "file"
        size = file_stat.st_size
    else:
        return None
    return FileEntryResponse(
        name=path.name,
        path=_source_relative_path(root, resolved),
        type=entry_type,
        size=size,
        modified_at=datetime.fromtimestamp(file_stat.st_mtime, UTC),
    )


def _source_audio_detail_response(
    root: Path,
    path: Path,
    stat_result: os.stat_result,
) -> FileAudioDetailResponse:
    from mutagen import File as MutagenFile

    metadata = read_track_metadata(path)
    audio = MutagenFile(path)
    if audio is None:
        raise ValueError("无法识别音频格式。")
    try:
        info = getattr(audio, "info", None)
        duration = _positive_float_attribute(info, "length")
        bitrate = _positive_int_attribute(info, "bitrate")
        sample_rate = _positive_int_attribute(info, "sample_rate")
        channels = _positive_int_attribute(info, "channels")
        lyrics = _audio_embedded_lyrics(audio)
        return FileAudioDetailResponse(
            name=path.name,
            path=_source_relative_path(root, path),
            extension=path.suffix.casefold(),
            format=path.suffix.removeprefix(".").upper(),
            size=stat_result.st_size,
            modified_at=datetime.fromtimestamp(stat_result.st_mtime, UTC),
            title=metadata.title,
            artist=metadata.artist,
            album=metadata.album,
            album_artist=metadata.album_artist,
            year=metadata.year,
            track_number=metadata.track_number,
            lyrics=lyrics,
            duration=round(duration, 3) if duration is not None else None,
            bitrate=bitrate,
            sample_rate=sample_rate,
            channels=channels,
            cover=_audio_embedded_cover(audio),
        )
    finally:
        close = getattr(audio, "close", None)
        if callable(close):
            close()


def _positive_float_attribute(value: object, name: str) -> float | None:
    raw = getattr(value, name, None)
    if not isinstance(raw, int | float) or raw <= 0:
        return None
    return float(raw)


def _positive_int_attribute(value: object, name: str) -> int | None:
    raw = getattr(value, name, None)
    if not isinstance(raw, int | float) or raw <= 0:
        return None
    return int(raw)


def _audio_embedded_lyrics(audio: object) -> str | None:
    from mutagen.aiff import AIFF
    from mutagen.flac import FLAC
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis
    from mutagen.wave import WAVE

    if isinstance(audio, MP3 | AIFF | WAVE):
        return _id3_embedded_lyrics(audio)
    if isinstance(audio, FLAC):
        return _flac_embedded_lyrics(audio)
    if isinstance(audio, OggVorbis | OggOpus):
        return _ogg_embedded_lyrics(audio)
    if isinstance(audio, MP4):
        return _mp4_embedded_lyrics(audio)
    return None


def _id3_embedded_lyrics(audio: object) -> str | None:
    tags = getattr(audio, "tags", None)
    if tags is None:
        return None
    getall = getattr(tags, "getall", None)
    if not callable(getall):
        return None
    for frame in getall("USLT"):
        text = getattr(frame, "text", None)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


def _flac_embedded_lyrics(audio: object) -> str | None:
    tags = getattr(audio, "tags", None)
    return _audio_tag_text(tags.get("LYRICS")) if tags is not None else None


def _ogg_embedded_lyrics(audio: object) -> str | None:
    tags = getattr(audio, "tags", None)
    return _audio_tag_text(tags.get("LYRICS")) if tags is not None else None


def _mp4_embedded_lyrics(audio: object) -> str | None:
    tags = getattr(audio, "tags", None)
    return _audio_tag_text(tags.get("\xa9lyr")) if tags is not None else None


def _audio_tag_text(value: object) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list | tuple):
        for item in value:
            text = _audio_tag_text(item)
            if text:
                return text
    return None


def _audio_embedded_cover(audio: object) -> FileAudioCoverResponse | None:
    from mutagen.aiff import AIFF
    from mutagen.flac import FLAC
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis
    from mutagen.wave import WAVE

    if isinstance(audio, MP3 | AIFF | WAVE):
        return _id3_embedded_cover(audio)
    if isinstance(audio, FLAC):
        return _flac_embedded_cover(audio)
    if isinstance(audio, OggVorbis | OggOpus):
        return _ogg_embedded_cover(audio)
    if isinstance(audio, MP4):
        return _mp4_embedded_cover(audio)
    return None


def _id3_embedded_cover(audio: object) -> FileAudioCoverResponse | None:
    tags = getattr(audio, "tags", None)
    if tags is None:
        return None
    getall = getattr(tags, "getall", None)
    if not callable(getall):
        return None
    frames = getall("APIC")
    preferred = next((frame for frame in frames if getattr(frame, "type", None) == 3), None)
    frame = preferred or (frames[0] if frames else None)
    if frame is None:
        return None
    return _audio_cover_response(
        getattr(frame, "data", None),
        getattr(frame, "mime", None),
    )


def _flac_embedded_cover(audio: object) -> FileAudioCoverResponse | None:
    pictures = getattr(audio, "pictures", None)
    if not isinstance(pictures, list) or not pictures:
        return None
    preferred = next(
        (picture for picture in pictures if getattr(picture, "type", None) == 3),
        pictures[0],
    )
    return _audio_cover_response(
        getattr(preferred, "data", None),
        getattr(preferred, "mime", None),
    )


def _ogg_embedded_cover(audio: object) -> FileAudioCoverResponse | None:
    from mutagen.flac import Picture

    tags = getattr(audio, "tags", None)
    encoded_pictures = tags.get("METADATA_BLOCK_PICTURE") if tags is not None else None
    if not isinstance(encoded_pictures, list | tuple):
        return None
    for encoded_picture in encoded_pictures:
        if not isinstance(encoded_picture, str):
            continue
        try:
            picture = Picture(base64.b64decode(encoded_picture))
        except Exception:  # noqa: BLE001
            continue
        cover = _audio_cover_response(picture.data, picture.mime)
        if cover is not None:
            return cover
    return None


def _mp4_embedded_cover(audio: object) -> FileAudioCoverResponse | None:
    tags = getattr(audio, "tags", None)
    covers = tags.get("covr") if tags is not None else None
    if isinstance(covers, list) and covers:
        return _audio_cover_response(covers[0], None)
    return None


def _audio_cover_response(data: object, mime_type: object) -> FileAudioCoverResponse | None:
    if not isinstance(data, bytes | bytearray):
        return None
    cover_data = bytes(data)
    if not cover_data or len(cover_data) > _AUDIO_DETAIL_MAX_COVER_BYTES:
        return None
    detected_mime = _audio_cover_mime_type(cover_data, mime_type)
    if detected_mime is None:
        return None
    return FileAudioCoverResponse(
        mime_type=detected_mime,
        data=base64.b64encode(cover_data).decode("ascii"),
    )


def _audio_cover_mime_type(data: bytes, declared: object) -> str | None:
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if isinstance(declared, str) and declared.casefold() in {
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
    }:
        return declared.casefold()
    return None


def _path_lexists(path: Path) -> bool:
    return os.path.lexists(path)


def _delete_source_path_sync(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    if path.is_dir():
        shutil.rmtree(path)
        return
    if not _path_lexists(path):
        return
    raise RuntimeError(f"不支持删除该路径类型：{path}")


def _source_audio_files(root: Path, target: Path) -> tuple[Path, ...]:
    return _audio_files_for_target(target, root=root)


def _audio_files_for_target(target: Path, *, root: Path | None = None) -> tuple[Path, ...]:
    candidates = (target,) if target.is_file() else tuple(target.rglob("*"))
    files: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if (
            resolved in seen
            or (root is not None and not resolved.is_relative_to(root))
            or not resolved.is_file()
            or not _is_audio_file(resolved)
        ):
            continue
        seen.add(resolved)
        files.append(resolved)
    return tuple(sorted(files, key=lambda path: path.as_posix().casefold()))


def _source_audio_files_for_targets(root: Path, targets: list[Path]) -> tuple[Path, ...]:
    files: list[Path] = []
    seen: set[Path] = set()
    for target in targets:
        for source_file in _source_audio_files(root, target):
            if source_file in seen:
                continue
            seen.add(source_file)
            files.append(source_file)
    return tuple(sorted(files, key=lambda path: path.as_posix().casefold()))


def _path_match_key(path: str | Path | None) -> str | None:
    if path is None:
        return None
    try:
        return str(Path(path).expanduser().resolve(strict=False))
    except OSError:
        return str(Path(path).expanduser())


def _path_match_keys(path: str | Path | None, roots: tuple[Path, ...] = ()) -> set[str]:
    if path is None:
        return set()
    raw_path = Path(path).expanduser()
    keys = {_normalized_path_key(raw_path)}
    resolved = raw_path.resolve(strict=False)
    keys.add(_normalized_path_key(resolved))
    for root in roots:
        root_resolved = root.expanduser().resolve(strict=False)
        with contextlib.suppress(ValueError):
            keys.add(_normalized_path_key(resolved.relative_to(root_resolved)))
    return {key for key in keys if key}


def _normalized_path_key(path: Path) -> str:
    return path.as_posix().lstrip("./")


def _scraping_file_resource_key(path: Path) -> str:
    try:
        resolved = path.expanduser().resolve(strict=False)
    except OSError:
        resolved = path.expanduser().absolute()
    digest = hashlib.sha1(str(resolved).encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"scraping-file:{digest}"


def _scraping_batch_resource_key(prefix: str, source_files: Iterable[Path]) -> str:
    identity = "|".join(sorted(str(path.expanduser()) for path in source_files))
    digest = hashlib.sha1(identity.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"{prefix}:{digest}"


async def _album_identity_lease_acquirer(
    state: AppState,
    config: ScrapingConfig,
) -> Callable[[Path, TrackMetadata, Path], Awaitable[AlbumIdentityLease]] | None:
    server = await state.repository.default_media_server()
    if server is None:
        return None
    client = build_media_server_client(server)
    roots = tuple(
        path
        for path in (config.mapped_directory, config.source_directory)
        if path is not None
    )

    async def acquire(
        source_file: Path,
        metadata: TrackMetadata,
        planned_directory: Path,
    ) -> AlbumIdentityLease:
        normalized_album = _normalize_album_identity_text(metadata.album)
        lock_identity = normalized_album or _normalized_path_key(planned_directory)
        digest = hashlib.sha1(
            lock_identity.encode("utf-8", errors="ignore")
        ).hexdigest()[:16]
        resource_key = f"album:{server.id}:{digest}"
        ready: asyncio.Future[AlbumIdentity] = asyncio.get_running_loop().create_future()
        release_event = asyncio.Event()

        async def hold_lease() -> None:
            try:
                identity = await _resolve_album_identity(
                    state,
                    media_server_id=server.id,
                    media_server_client=client,
                    metadata=metadata,
                    planned_directory=planned_directory,
                    roots=roots,
                )
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)
                raise
            if not ready.done():
                ready.set_result(identity)
            await release_event.wait()

        lease_task = asyncio.create_task(
            state.task_manager.run_exclusive(
                task_type="ALBUM_ORGANIZE",
                resource_keys=[resource_key],
                payload={
                    "album": metadata.album or "",
                    "source_file": str(source_file),
                    "planned_directory": str(planned_directory),
                },
                wait_log_message=(
                    "File organization waiting for album resource: "
                    f"{metadata.album or planned_directory.name}"
                ),
                runner=hold_lease,
            ),
            name=f"musicpilot-album-identity-{digest}",
        )
        try:
            done, _pending = await asyncio.wait(
                (ready, lease_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if ready in done:
                identity = ready.result()
            else:
                await lease_task
                if not ready.done():
                    raise RuntimeError(
                        "Album identity lease ended before producing an identity."
                    )
                identity = ready.result()
        except BaseException:
            release_event.set()
            if not lease_task.done():
                lease_task.cancel()
            with contextlib.suppress(BaseException):
                await lease_task
            if not ready.done():
                ready.cancel()
            raise

        released = False

        async def release() -> None:
            nonlocal released
            if released:
                return
            released = True
            release_event.set()
            await lease_task

        return AlbumIdentityLease(identity=identity, release=release)

    return acquire


async def _resolve_album_identity(
    state: AppState,
    *,
    media_server_id: str,
    media_server_client: object,
    metadata: TrackMetadata,
    planned_directory: Path,
    roots: tuple[Path, ...],
) -> AlbumIdentity:
    album_name = (metadata.album or planned_directory.name or "未知专辑").strip()
    normalized_album_name = _normalize_album_identity_text(album_name)
    directory_key = _album_identity_location_key(
        planned_directory,
        normalized_album_name,
    )
    proposed = _album_identity_from_metadata(metadata)
    location_anchor = await state.repository.get_album_identity_anchor_by_location(
        media_server_id=media_server_id,
        library_directory_key=directory_key,
    )
    physical_identity = await asyncio.to_thread(
        _physical_album_identity_for_directory,
        planned_directory,
        normalized_album_name,
        proposed,
    )
    navidrome_identity = await _navidrome_album_identity_for_directory(
        state,
        media_server_client=media_server_client,
        album_name=album_name,
        normalized_album_name=normalized_album_name,
        planned_directory=planned_directory,
        roots=roots,
        fallback=(
            _album_identity_from_anchor(location_anchor)
            if location_anchor is not None
            else physical_identity
        ),
    )
    if navidrome_identity is not None:
        if location_anchor is not None:
            updated = await state.repository.update_album_identity_anchor(
                location_anchor.id,
                album_name=album_name,
                normalized_album_name=normalized_album_name,
                album_artist=(
                    navidrome_identity.album_artist or location_anchor.album_artist
                ),
                normalized_album_artist=normalize_artist_name(
                    navidrome_identity.album_artist or location_anchor.album_artist
                )
                or None,
                musicbrainz_album_id=navidrome_identity.musicbrainz_album_id,
                album_version=navidrome_identity.album_version,
                release_date=navidrome_identity.release_date,
                source="navidrome",
            )
            if updated is not None:
                return _album_identity_from_anchor(updated)
        anchor = await _find_safe_album_identity_anchor(
            state,
            media_server_id=media_server_id,
            normalized_album_name=normalized_album_name,
            identity=navidrome_identity,
        )
        if anchor is not None:
            bound = await state.repository.bind_album_identity_location(
                anchor_id=anchor.id,
                media_server_id=media_server_id,
                library_directory_key=directory_key,
            )
            return _album_identity_from_anchor(bound)
        created = await _create_album_identity_anchor(
            state,
            media_server_id=media_server_id,
            directory_key=directory_key,
            album_name=album_name,
            normalized_album_name=normalized_album_name,
            identity=navidrome_identity,
            source="navidrome",
        )
        return _album_identity_from_anchor(created)

    if location_anchor is not None:
        return _album_identity_from_anchor(location_anchor)
    anchor = await _find_safe_album_identity_anchor(
        state,
        media_server_id=media_server_id,
        normalized_album_name=normalized_album_name,
        identity=physical_identity,
    )
    if anchor is not None:
        bound = await state.repository.bind_album_identity_location(
            anchor_id=anchor.id,
            media_server_id=media_server_id,
            library_directory_key=directory_key,
        )
        return _album_identity_from_anchor(bound)
    created = await _create_album_identity_anchor(
        state,
        media_server_id=media_server_id,
        directory_key=directory_key,
        album_name=album_name,
        normalized_album_name=normalized_album_name,
        identity=physical_identity,
        source="scraping",
    )
    return _album_identity_from_anchor(created)


async def _navidrome_album_identity_for_directory(
    state: AppState,
    *,
    media_server_client: object,
    album_name: str,
    normalized_album_name: str,
    planned_directory: Path,
    roots: tuple[Path, ...],
    fallback: AlbumIdentity,
) -> AlbumIdentity | None:
    groups: dict[str, list[MusicLibraryTrack]] = {}
    for track in await state.repository.list_music_library_tracks():
        if _normalize_album_identity_text(track.album) != normalized_album_name:
            continue
        if not _library_track_matches_directory(
            track.path,
            planned_directory,
            roots,
        ):
            continue
        raw_payload = track.raw_payload if isinstance(track.raw_payload, dict) else {}
        album_id = _optional_string(raw_payload.get("albumId"))
        if album_id:
            groups.setdefault(album_id, []).append(track)
    if not groups:
        return None

    albums: list[tuple[str, list[MusicLibraryTrack], object | None]] = []
    get_album = getattr(media_server_client, "get_album", None)
    for album_id, tracks in groups.items():
        album = None
        if callable(get_album):
            try:
                album = await get_album(album_id)
            except Exception as exc:  # noqa: BLE001
                state.add_log(
                    "library",
                    "Existing album identity lookup failed: "
                    f"album={album_name}, error={exc}",
                    "WARNING",
                )
        albums.append((album_id, tracks, album))
    albums.sort(
        key=lambda item: (
            -len(getattr(item[2], "songs", ()) or item[1]),
            hashlib.sha1(item[0].encode("utf-8", errors="ignore")).hexdigest(),
        )
    )
    baseline_tracks = albums[0][1]
    baseline_album = albums[0][2]
    baseline_raw = (
        baseline_tracks[0].raw_payload
        if baseline_tracks and isinstance(baseline_tracks[0].raw_payload, dict)
        else {}
    )
    album_artist = (
        _optional_string(getattr(baseline_album, "album_artist", None))
        or _optional_string(baseline_raw.get("displayAlbumArtist"))
        or _optional_string(baseline_raw.get("albumArtist"))
        or fallback.album_artist
    )
    if len(albums) == 1:
        return AlbumIdentity(
            album_artist=album_artist,
            musicbrainz_album_id=(
                _optional_string(getattr(baseline_album, "musicbrainz_album_id", None))
                or fallback.musicbrainz_album_id
            ),
            album_version=(
                _optional_string(getattr(baseline_album, "album_version", None))
                or fallback.album_version
            ),
            release_date=(
                _optional_string(getattr(baseline_album, "release_date", None))
                or fallback.release_date
            ),
        )

    loaded_albums = [item[2] for item in albums]
    return AlbumIdentity(
        album_artist=album_artist,
        musicbrainz_album_id=(
            _common_album_identity_value(loaded_albums, "musicbrainz_album_id")
            or fallback.musicbrainz_album_id
        ),
        album_version=(
            _common_album_identity_value(loaded_albums, "album_version")
            or fallback.album_version
        ),
        release_date=(
            _common_album_identity_value(loaded_albums, "release_date")
            or fallback.release_date
        ),
    )


async def _find_safe_album_identity_anchor(
    state: AppState,
    *,
    media_server_id: str,
    normalized_album_name: str,
    identity: AlbumIdentity,
) -> AlbumIdentityAnchor | None:
    normalized_artist = normalize_artist_name(identity.album_artist)
    if not normalized_artist:
        return None
    anchors = await state.repository.list_album_identity_anchors(
        media_server_id=media_server_id,
        normalized_album_name=normalized_album_name,
    )
    compatible = [
        anchor
        for anchor in anchors
        if anchor.normalized_album_artist == normalized_artist
        and _album_identity_values_compatible(
            anchor.musicbrainz_album_id,
            identity.musicbrainz_album_id,
        )
        and _album_identity_values_compatible(
            anchor.album_version,
            identity.album_version,
        )
        and _album_identity_values_compatible(
            anchor.release_date,
            identity.release_date,
        )
    ]
    if identity.musicbrainz_album_id:
        exact = [
            anchor
            for anchor in compatible
            if anchor.musicbrainz_album_id == identity.musicbrainz_album_id
        ]
        if len(exact) == 1:
            return exact[0]
    return compatible[0] if len(compatible) == 1 else None


async def _create_album_identity_anchor(
    state: AppState,
    *,
    media_server_id: str,
    directory_key: str,
    album_name: str,
    normalized_album_name: str,
    identity: AlbumIdentity,
    source: str,
) -> AlbumIdentityAnchor:
    return await state.repository.create_album_identity_anchor(
        media_server_id=media_server_id,
        library_directory_key=directory_key,
        album_name=album_name,
        normalized_album_name=normalized_album_name,
        album_artist=identity.album_artist,
        normalized_album_artist=normalize_artist_name(identity.album_artist) or None,
        musicbrainz_album_id=identity.musicbrainz_album_id,
        album_version=identity.album_version,
        release_date=identity.release_date,
        source=source,
    )


def _album_identity_from_metadata(metadata: TrackMetadata) -> AlbumIdentity:
    album_artists = split_artist_credit(metadata.album_artist)
    primary_artists = split_artist_credit(metadata.artist)
    album_artist = (
        album_artists[0]
        if album_artists
        else primary_artists[0]
        if primary_artists
        else None
    )
    extra = metadata.extra if isinstance(metadata.extra, dict) else {}
    return AlbumIdentity(
        album_artist=album_artist,
        musicbrainz_album_id=(
            _optional_string(extra.get("musicbrainz_album_id"))
            or _optional_string(extra.get("musicbrainz_albumid"))
            or _optional_string(extra.get("musicbrainz_release_id"))
        ),
        album_version=(
            _optional_string(extra.get("album_version"))
            or _optional_string(extra.get("albumversion"))
        ),
        release_date=(
            _optional_string(extra.get("release_date"))
            or _optional_string(extra.get("releasedate"))
        ),
    )


def _physical_album_identity_for_directory(
    directory: Path,
    normalized_album_name: str,
    fallback: AlbumIdentity,
) -> AlbumIdentity:
    if not directory.is_dir():
        return fallback
    identities: list[AlbumIdentity] = []
    for path in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
        if not path.is_file() or path.suffix.casefold() not in AUDIO_EXTENSIONS:
            continue
        try:
            metadata = read_track_metadata(path)
        except Exception:  # noqa: BLE001
            continue
        if _normalize_album_identity_text(metadata.album) != normalized_album_name:
            continue
        identities.append(_album_identity_from_metadata(metadata))
    if not identities:
        return fallback
    artist_counts = Counter(
        identity.album_artist for identity in identities if identity.album_artist
    )
    album_artist = fallback.album_artist
    if artist_counts:
        album_artist = sorted(
            artist_counts,
            key=lambda value: (-artist_counts[value], normalize_artist_name(value), value),
        )[0]
    return AlbumIdentity(
        album_artist=album_artist,
        musicbrainz_album_id=_common_identity_value(
            identities,
            "musicbrainz_album_id",
        ),
        album_version=_common_identity_value(identities, "album_version"),
        release_date=_common_identity_value(identities, "release_date"),
    )


def _album_identity_from_anchor(anchor: AlbumIdentityAnchor) -> AlbumIdentity:
    return AlbumIdentity(
        album_artist=anchor.album_artist,
        musicbrainz_album_id=anchor.musicbrainz_album_id,
        album_version=anchor.album_version,
        release_date=anchor.release_date,
    )


def _normalize_album_identity_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = _OPENCC_T2S.convert(text).casefold()
    text = "".join(
        " " if unicodedata.category(character)[0] in {"P", "Z"} else character
        for character in text
    )
    return re.sub(r"\s+", " ", text).strip()


def _album_identity_location_key(directory: Path, normalized_album_name: str) -> str:
    try:
        resolved = directory.expanduser().resolve(strict=False)
    except OSError:
        resolved = directory.expanduser().absolute()
    path_key = unicodedata.normalize("NFKC", resolved.as_posix()).casefold().rstrip("/")
    return f"{path_key}|album:{normalized_album_name or '-'}"


def _library_track_matches_directory(
    track_path: str | None,
    planned_directory: Path,
    roots: tuple[Path, ...],
) -> bool:
    if not track_path:
        return False
    track_parent = Path(track_path).parent
    track_keys = _path_match_keys(track_parent, roots)
    planned_keys = _path_match_keys(planned_directory, roots)
    return any(
        _path_key_suffix_matches(left.casefold(), right.casefold())
        for left in track_keys
        for right in planned_keys
    )


def _album_identity_values_compatible(left: str | None, right: str | None) -> bool:
    return not left or not right or left.casefold() == right.casefold()


def _common_album_identity_value(albums: list[object | None], field: str) -> str | None:
    values = [_optional_string(getattr(album, field, None)) for album in albums]
    if not values or any(value is None for value in values):
        return None
    normalized = {value.casefold() for value in values if value is not None}
    return values[0] if len(normalized) == 1 else None


def _common_identity_value(
    identities: list[AlbumIdentity],
    field: str,
) -> str | None:
    return _common_album_identity_value(list(identities), field)


def _scraping_file_transfer_runner(
    state: AppState,
) -> Callable[[Path, Callable[[], Awaitable[ScrapingFileOutcome]]], Awaitable[ScrapingFileOutcome]]:
    async def run(
        source_file: Path,
        runner: Callable[[], Awaitable[ScrapingFileOutcome]],
    ) -> ScrapingFileOutcome:
        return await state.task_manager.run_exclusive(
            task_type="FILE_ORGANIZE",
            resource_keys=[_scraping_file_resource_key(source_file)],
            payload={"source_file": str(source_file)},
            wait_log_message=f"File organization waiting for file resource: {source_file.name}",
            runner=runner,
        )

    return run


def _path_matches_any_key(
    path: str | Path | None,
    excluded_keys: set[str],
    roots: tuple[Path, ...],
) -> bool:
    for key in _path_match_keys(path, roots):
        if key in excluded_keys:
            return True
        if any(_path_key_suffix_matches(key, excluded) for excluded in excluded_keys):
            return True
    return False


def _path_key_suffix_matches(left: str, right: str) -> bool:
    if left == right:
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    return "/" in shorter and longer.endswith(f"/{shorter}")


async def _scrape_manual_source_files(
    state: AppState,
    config: ScrapingConfig,
    task_name: str,
    source_files: tuple[Path, ...],
    *,
    manual_metadata: dict[Path, tuple[TrackMetadata, ...]] | None = None,
    cached_metadata: dict[Path, tuple[TrackMetadata, ...]] | None = None,
    contextual_metadata: dict[Path, ContextualMetadata] | None = None,
    exclude_library_paths: tuple[Path, ...] = (),
    use_task_manager: bool = True,
    source: str = "manual",
) -> ScrapingSummary:
    report_scrape_stage("正在读取曲库信息")
    if not exclude_library_paths:
        try:
            await _sync_music_library_from_media_server(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log(
                "library",
                f"Music library sync before {source} scraping failed: {exc}",
                "WARNING",
            )
    library_roots = tuple(
        path for path in (config.mapped_directory, config.source_directory) if path is not None
    )
    excluded_library_keys = {
        key for path in exclude_library_paths for key in _path_match_keys(path, library_roots)
    }
    library_tracks = tuple(
        LibraryTrackSnapshot(
            title=item.title,
            artist=item.artist,
            album=item.album,
            size=item.size,
            path=item.path,
        )
        for item in await state.repository.list_music_library_tracks()
        if not _path_matches_any_key(item.path, excluded_library_keys, library_roots)
    )
    media_history = tuple(
        LibraryTrackSnapshot(
            title=item.title or "",
            artist=item.artist,
            album=item.album,
            size=media_file_size,
            path=item.library_path,
        )
        for item in await state.repository.list_media_files()
        if item.title
        and item.status == "success"
        and item.library_path
        and not _path_matches_any_key(
            item.library_path,
            excluded_library_keys,
            library_roots,
        )
        and (media_file_size := _file_size_or_none(item.library_path)) is not None
    )

    changed_artist_ids: set[int] = set()

    async def record_file_result(item: ScrapingFileResult) -> None:
        await state.repository.record_scraping_result(
            torrent_hash=None,
            source_path=item.source_path,
            library_path=item.library_path,
            operation_type=item.operation_type,
            operation_reason=item.operation_reason,
            metadata=item.metadata,
            status=item.status,
            error_message=item.error_message,
        )
        if item.status in {"success", "skipped"}:
            await _ensure_artist_from_metadata(
                state,
                item.metadata,
                context=f"{source} scraping {item.source_path}",
                changed_artist_ids=changed_artist_ids,
            )
        state.add_log(
            "metadata",
            _scraping_file_log_message(task_name, item),
            "WARNING" if item.status == "failed" else "INFO",
        )

    album_identity_acquirer = await _album_identity_lease_acquirer(state, config)

    async def run_scrape() -> ScrapingSummary:
        forced_metadata = {
            source_file: candidates[0]
            for source_file, candidates in (manual_metadata or {}).items()
            if candidates
        }
        return await state.scraper.process_download(
            task_name=task_name,
            save_path=None,
            config=config,
            source_files=source_files,
            library_tracks=library_tracks,
            media_history=media_history,
            cached_metadata=cached_metadata,
            forced_metadata=forced_metadata,
            contextual_metadata=contextual_metadata,
            on_file_result=record_file_result,
            transfer_runner=_scraping_file_transfer_runner(state),
            album_identity_lease_acquirer=album_identity_acquirer,
        )

    if use_task_manager:
        summary = await state.task_manager.run_exclusive(
            task_type="SCRAPE",
            resource_keys=[_scraping_batch_resource_key(f"{source}-scrape", source_files)],
            payload={
                "mode": source,
                "task_name": task_name,
                "source_file_count": len(source_files),
            },
            wait_log_message=(
                f"{source.title()} scraping is waiting for scraper resource: {task_name}"
            ),
            runner=run_scrape,
        )
    else:
        summary = await run_scrape()
    summary, directories_migrated = await _migrate_scraped_artist_directories(
        state, summary, changed_artist_ids, refresh=False,
    )
    state.add_log(
        "metadata",
        f"{source.title()} scraping completed for "
        f"{task_name}: files={summary.source_files}, mapped={summary.mapped_files}, "
        f"updated={summary.updated_files}, moved={summary.moved_files}, "
        f"failed={summary.failed_files}, "
        f"skipped={sum(1 for item in summary.results if item.status == 'skipped')}",
    )
    if directories_migrated or any(item.status == "success" for item in summary.results):
        report_scrape_stage("正在刷新曲库")
        await _refresh_music_library_after_change(
            state,
            f"{source} organization, task={task_name}",
            wait_for_scan=directories_migrated,
        )
    return summary


async def _poll_download_tasks_once(state: AppState) -> None:
    settings_payload = await state.repository.get_system_settings()
    scraping_config = scraping_config_from_payload(settings_payload)
    tasks = await state.repository.list_unfinished_download_tasks()
    if not tasks:
        return

    active_tasks: list[TorrentRecord] = []
    for task in tasks:
        if task.status in {"completed", "refreshing_library"}:
            await _schedule_download_refresh_library(state, task)
            continue
        if task.status in {"queued", "submitted", "downloading"}:
            active_tasks.append(task)

    if not active_tasks:
        return

    default = await state.repository.default_downloader()
    if default is None or not default.enabled:
        return
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        return

    real_hashes = tuple(
        task.torrent_hash or ""
        for task in active_tasks
        if not _is_pending_hash(task.torrent_hash)
    )
    statuses = await state.downloader.list_statuses(real_hashes) if real_hashes else ()
    if any(_is_pending_hash(task.torrent_hash) for task in active_tasks):
        pending_candidates = await state.downloader.list_downloading_by_tag("MusicPilot")
        status_hashes = {item.torrent_hash for item in statuses}
        statuses = statuses + tuple(
            item for item in pending_candidates if item.torrent_hash not in status_hashes
        )
    by_hash = {item.torrent_hash: item for item in statuses if item.torrent_hash}
    for task in active_tasks:
        has_real_hash = not _is_pending_hash(task.torrent_hash)
        status = by_hash.get(task.torrent_hash or "") if has_real_hash else None
        if status is None and not has_real_hash:
            status = _match_status_by_name(statuses, task)
            if status is not None:
                resolved = await state.repository.update_download_task(
                    task.id,
                    torrent_hash=status.torrent_hash,
                )
                if resolved is not None:
                    await _sync_playlist_tracks_for_download_task(state, resolved)
        if status is None:
            if has_real_hash:
                deleted = await state.repository.update_download_task_if_status(
                    task.id,
                    ("queued", "submitted", "downloading"),
                    status="deleted",
                    last_error="qBittorrent 中未找到该任务，可能已被删除。",
                )
                if deleted is not None:
                    await _sync_playlist_tracks_for_download_task(state, deleted)
            continue
        changes: dict[str, object] = {
            "progress": status.progress,
            "save_path": str(status.save_path) if status.save_path is not None else None,
        }
        if status.state == DownloadState.COMPLETED:
            updated = await state.repository.mark_torrent_completed(
                torrent_hash=status.torrent_hash,
                save_path=status.save_path,
                auto_organize=scraping_config.auto_organize,
                ai_torrent=scraping_config.enabled and scraping_config.ai_enabled,
            )
            await _sync_playlist_tracks_for_download_task(state, updated)
            if (
                updated.status == "completed" and _record_uses_torrent_ai(
                    updated, scraping_config.enabled and scraping_config.ai_enabled,
                )
            ):
                await _schedule_download_refresh_library(state, updated)
            continue
        changes["status"] = "downloading"
        if task.download_started_at is None:
            changes["download_started_at"] = datetime.now(UTC)
        downloading = await state.repository.update_download_task_if_status(
            task.id, ("queued", "submitted", "downloading"), **changes,
        )
        if downloading is not None:
            await _sync_playlist_tracks_for_download_task(state, downloading)


async def _schedule_download_refresh_library(
    state: AppState,
    task: TorrentRecord,
) -> None:
    if await _uses_torrent_ai(state, task):
        try:
            frozen = await _freeze_completed_torrent_files(state, task)
        except ScrapingSourceDirectoryNotFound as exc:
            latest = await state.repository.get_download_task(task.id)
            if latest is not None and "ai_torrent_files" in (latest.payload or {}):
                return
            failed = await state.repository.update_download_task_if_status(
                task.id, (task.status,), status="source_directory_not_found",
                last_error=str(exc),
            )
            if failed is not None:
                await _sync_playlist_tracks_for_download_task(state, failed)
            return
        if frozen is not None and frozen.status in {"completed", "refreshing_library"}:
            if task.status != frozen.status:
                await _sync_playlist_tracks_for_download_task(state, frozen)
            await _schedule_ai_torrent(state, frozen)
        return
    refresh_task = task
    if task.status != "refreshing_library":
        updated = await state.repository.update_download_task(
            task.id,
            status="refreshing_library",
        )
        if updated is not None:
            refresh_task = updated
            await _sync_playlist_tracks_for_download_task(state, updated)
    try:
        source_files = await _scraping_source_files_for_task(state, refresh_task)
    except ScrapingSourceDirectoryNotFound as exc:
        failed = await state.repository.update_download_task(
            task.id,
            status="source_directory_not_found",
            last_error=str(exc),
        )
        if failed is not None:
            await _sync_playlist_tracks_for_download_task(state, failed)
        state.add_log(
            "metadata",
            f"Scraping source directory not found for {task.name}: {exc}",
            "WARNING",
        )
        return
    if source_files is None:
        return
    scheduled, pending, terminal = await _schedule_download_item_processing_for_files(
        state,
        refresh_task,
        source_files,
    )
    if scheduled or pending:
        state.add_log(
            "metadata",
            "Download file processing scheduled: "
            f"task={task.id}, name={task.name}, files={len(source_files)}, "
            f"pending={pending}, terminal={terminal}, scheduled={scheduled}",
        )
        return
    if terminal >= len(source_files):
        await _finalize_download_refresh_if_ready(state, task.id)
        return
    task_generation = _download_task_generation(refresh_task)
    idempotency_key = f"download-refresh-library:{task.id}:{task_generation}"
    existing = await state.repository.get_system_task_by_idempotency_key(idempotency_key)
    if existing is not None:
        if existing.status in {"WAIT", "RUNNING"}:
            return
        if existing.status == "FAILED":
            failed = await state.repository.update_download_task(
                task.id,
                status="failed",
                last_error=existing.error_message or "Download refresh task failed.",
            )
            if failed is not None:
                await _sync_playlist_tracks_for_download_task(state, failed)
            state.add_log(
                "library",
                f"Download refresh task failed for {task.name}: {existing.error_message}",
                "ERROR",
            )
        return
    await state.task_manager.enqueue(
        TaskCreate(
            task_type="DOWNLOAD_REFRESH_LIBRARY",
            payload={
                "torrent_record_id": task.id,
                "torrent_record_generation": task_generation,
                "task_name": refresh_task.name,
            },
            resource_keys=[f"download-refresh:{task.id}"],
            priority=DOWNLOAD_REFRESH_TASK_PRIORITY,
            max_attempts=3,
            idempotency_key=idempotency_key,
        )
    )


async def _enqueue_download_refresh_retry(
    state: AppState,
    task: TorrentRecord,
) -> None:
    generation = _download_task_generation(task)
    retry = int((task.payload or {}).get("library_refresh_retry", 0))
    await state.task_manager.enqueue(
        TaskCreate(
            task_type="DOWNLOAD_REFRESH_LIBRARY",
            payload={
                "torrent_record_id": task.id,
                "torrent_record_generation": generation,
                "task_name": task.name,
                "mode": "library_refresh_retry",
            },
            resource_keys=[f"download-refresh:{task.id}"],
            priority=DOWNLOAD_REFRESH_TASK_PRIORITY,
            max_attempts=3,
            idempotency_key=(
                f"download-refresh-library:{task.id}:{generation}:manual-retry:{retry}"
            ),
        )
    )


def _match_status_by_name(
    statuses: tuple[DownloadStatus, ...], task: TorrentRecord,
) -> DownloadStatus | None:
    name = _normalize_match_text(task.name)
    for status in statuses:
        status_name = _normalize_match_text(getattr(status, "name", ""))
        if not name or not status_name:
            continue
        if name in status_name or status_name in name:
            return status
    task_tokens = _match_tokens(task.name)
    best_status = None
    best_score = 0.0
    for status in statuses:
        status_tokens = _match_tokens(getattr(status, "name", ""))
        if not task_tokens or not status_tokens:
            continue
        score = len(task_tokens & status_tokens) / len(status_tokens)
        if score > best_score:
            best_score = score
            best_status = status
    if best_score >= 0.7:
        return best_status
    return None


def _normalize_match_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip()


def _match_tokens(value: str) -> set[str]:
    normalized = _normalize_match_text(value)
    return {
        token for token in re.split(r"[^0-9a-zA-Z\u4e00-\u9fff.]+", normalized) if len(token) >= 2
    }


async def _refresh_library_for_task(
    state: AppState,
    task: TorrentRecord,
    *,
    use_scrape_task_manager: bool = True,
) -> None:
    payload = task.payload if isinstance(task.payload, dict) else {}
    if not payload.get("scraping_completed"):
        await _finalize_download_refresh_if_ready_direct(
            state,
            task.id,
            _download_task_generation(task),
            force_scan=True,
        )
        latest = await state.repository.get_download_task(task.id)
        if latest is None or latest.status in {"library_refreshed", "library_refresh_skipped"}:
            return
    await _wait_for_download_item_scrapes(state, task.id, task.name)
    if task.status != "refreshing_library":
        refreshing = await state.repository.update_download_task(
            task.id,
            status="refreshing_library",
        )
        if refreshing is not None:
            await _sync_playlist_tracks_for_download_task(state, refreshing)
    try:
        summary = await _scrape_download_for_task(
            state,
            task,
            use_task_manager=use_scrape_task_manager,
        )
    except ScrapingSourceDirectoryNotFound as exc:
        failed = await state.repository.update_download_task(
            task.id,
            status="source_directory_not_found",
            last_error=str(exc),
        )
        if failed is not None:
            await _sync_playlist_tracks_for_download_task(state, failed)
        state.add_log(
            "metadata",
            f"Scraping source directory not found for {task.name}: {exc}",
            "WARNING",
        )
        return
    notification = (
        _download_library_notification_summary(
            (
                item.status,
                (item.metadata.title or "").strip() or item.source_path.name,
                item.metadata.artist,
                item.metadata.album,
            )
            for item in summary.results
        )
        if summary is not None
        else None
    )
    if (
        summary is not None
        and not summary.mapped_files
        and not summary.updated_files
        and not summary.moved_files
    ):
        state.add_log(
            "library",
            f"Library refresh skipped for {task.name}: no files transferred.",
        )
        refreshed = await state.repository.update_download_task(
            task.id,
            status="library_refreshed",
            library_refreshed_at=datetime.now(UTC),
        )
        if refreshed is not None:
            await _sync_playlist_tracks_for_download_task(state, refreshed)
        await _send_event_notifications(state, "library", refreshed or task, notification)
        return
    server = await state.repository.default_media_server()
    if server is None:
        if await _finish_download_with_skipped_library_refresh_if_disabled(
            state, task, notification
        ):
            return
        raise DownloadLibraryRefreshError("No enabled default media server is configured.")
    try:
        state.add_log("library", f"Refreshing media library via {server.name}: {task.name}")
        client = build_media_server_client(server)
        await client.start_scan()
    except Exception as exc:  # noqa: BLE001
        raise DownloadLibraryRefreshError(_download_library_refresh_error_message(exc)) from exc
    refreshed = await state.repository.update_download_task(
        task.id,
        status="library_refreshed",
        library_refreshed_at=datetime.now(UTC),
    )
    if refreshed is not None:
        await _sync_playlist_tracks_for_download_task(state, refreshed)
    state.add_log("library", f"Media library refresh requested: {task.name}")
    _fire_sync = asyncio.create_task(
        _sync_music_library_after_refresh(state),
        name="musicpilot-music-library-sync-after-refresh",
    )
    state._background_tasks.add(_fire_sync)
    _fire_sync.add_done_callback(state._background_tasks.discard)
    await _send_event_notifications(state, "library", refreshed or task, notification)


async def _scrape_download_for_task(
    state: AppState,
    task: TorrentRecord,
    *,
    use_task_manager: bool = True,
) -> ScrapingSummary | None:
    settings_payload = await state.repository.get_system_settings()
    config = scraping_config_from_payload(settings_payload)
    if not config.enabled:
        return
    if (task.payload or {}).get("scraping_completed"):
        return
    try:
        try:
            await _sync_music_library_from_media_server(state)
        except Exception as exc:  # noqa: BLE001
            state.add_log("library", f"Music library sync before scraping failed: {exc}", "WARNING")
        library_tracks = tuple(
            LibraryTrackSnapshot(
                title=item.title,
                artist=item.artist,
                album=item.album,
                size=item.size,
                path=item.path,
            )
            for item in await state.repository.list_music_library_tracks()
        )
        media_history = tuple(
            LibraryTrackSnapshot(
                title=item.title or "",
                artist=item.artist,
                album=item.album,
                size=media_file_size,
                path=item.library_path,
            )
            for item in await state.repository.list_media_files()
            if item.title
            and item.status == "success"
            and item.library_path
            and (media_file_size := _file_size_or_none(item.library_path)) is not None
        )
        source_files = await _scraping_source_files_for_task(state, task)
        if source_files is None:
            return
        cached_metadata = await _cached_metadata_for_task_source_files(
            state,
            task,
            source_files,
        )
        album_identity_acquirer = await _album_identity_lease_acquirer(state, config)

        async def run_scrape() -> ScrapingSummary:
            return await state.scraper.process_download(
                task_name=task.name,
                save_path=task.save_path,
                config=config,
                source_files=source_files,
                library_tracks=library_tracks,
                media_history=media_history,
                cached_metadata=cached_metadata,
                transfer_runner=_scraping_file_transfer_runner(state),
                album_identity_lease_acquirer=album_identity_acquirer,
            )

        if use_task_manager:
            summary = await state.task_manager.run_exclusive(
                task_type="SCRAPE",
                resource_keys=[_scraping_batch_resource_key("download-scrape", source_files)],
                payload={
                    "mode": "download",
                    "torrent_record_id": task.id,
                    "task_name": task.name,
                    "source_file_count": len(source_files),
                },
                priority=DOWNLOAD_REFRESH_TASK_PRIORITY,
                wait_log_message=f"Download scraping is waiting for scraper resource: {task.name}",
                runner=run_scrape,
            )
        else:
            summary = await run_scrape()
    except ScrapingSourceDirectoryNotFound:
        raise
    except Exception as exc:  # noqa: BLE001
        state.add_log("metadata", f"Scraping failed for {task.name}: {exc}", "WARNING")
        return
    payload = dict(task.payload or {})
    payload["scraping_completed"] = True
    await state.repository.update_download_task(task.id, payload=payload)
    changed_artist_ids: set[int] = set()

    for item in summary.results:
        await state.repository.record_scraping_result(
            torrent_hash=task.torrent_hash,
            source_path=item.source_path,
            library_path=item.library_path,
            operation_type=item.operation_type,
            operation_reason=item.operation_reason,
            metadata=item.metadata,
            status=item.status,
            error_message=item.error_message,
        )
        if item.status in {"success", "skipped"}:
            await _ensure_artist_from_metadata(
                state,
                item.metadata,
                context=f"download scraping {task.name}",
                changed_artist_ids=changed_artist_ids,
            )
        state.add_log(
            "metadata",
            _scraping_file_log_message(task.name, item),
            "WARNING" if item.status == "failed" else "INFO",
        )
    summary, _ = await _migrate_scraped_artist_directories(
        state, summary, changed_artist_ids, refresh=True,
    )
    state.add_log(
        "metadata",
        "Scraping completed for "
        f"{task.name}: files={summary.source_files}, mapped={summary.mapped_files}, "
        f"updated={summary.updated_files}, moved={summary.moved_files}, "
        f"failed={summary.failed_files}, "
        f"skipped={sum(1 for item in summary.results if item.status == 'skipped')}",
    )
    return summary


async def _organize_manual_source_file(
    state: AppState,
    source_path: Path,
    task_name: str,
    candidates: tuple[TrackMetadata, ...],
    *,
    inferred_metadata: TrackMetadata | None,
    trigger_source: str | None,
) -> ScrapingSummary:
    settings_payload = await state.repository.get_system_settings()
    config = scraping_config_from_payload(settings_payload)
    if not config.enabled:
        raise RuntimeError("Scraping is disabled.")
    source_file = await asyncio.to_thread(
        _manual_source_file_for_task,
        config,
        str(source_path),
    )
    library_tracks, media_history = await _scraping_library_snapshots(state)
    album_identity_acquirer = await _album_identity_lease_acquirer(state, config)

    changed_artist_ids: set[int] = set()

    async def record_file_result(result: ScrapingFileResult) -> None:
        await state.repository.record_scraping_result(
            torrent_hash=None,
            source_path=result.source_path,
            library_path=result.library_path,
            operation_type=result.operation_type,
            operation_reason=result.operation_reason,
            metadata=result.metadata,
            status=result.status,
            error_message=result.error_message,
        )
        if result.status in {"success", "skipped"}:
            await _ensure_artist_from_metadata(
                state,
                result.metadata,
                context=f"manual file organize {task_name}",
                changed_artist_ids=changed_artist_ids,
            )
        state.add_log(
            "metadata",
            _scraping_file_log_message(task_name, result),
            "WARNING" if result.status == "failed" else "INFO",
        )

    summary = await state.scraper.process_download(
        task_name=task_name,
        save_path=None,
        config=config,
        source_files=(source_file,),
        library_tracks=library_tracks,
        media_history=media_history,
        cached_metadata={source_file: candidates} if candidates else {},
        on_file_result=record_file_result,
        album_identity_lease_acquirer=album_identity_acquirer,
        preload_metadata=False,
        metadata_lookup_completed_files={source_file},
        inferred_metadata=(
            {source_file: inferred_metadata} if inferred_metadata is not None else None
        ),
    )
    summary, directories_migrated = await _migrate_scraped_artist_directories(
        state, summary, changed_artist_ids, refresh=False,
    )
    state.add_log(
        "metadata",
        "Manual file organization completed: "
        f"file={source_file}, candidates={len(candidates)}, "
        f"failed={summary.failed_files}",
    )
    if directories_migrated or any(item.status == "success" for item in summary.results):
        refresh_accepted = await _refresh_music_library_after_change(
            state,
            f"manual file organization, task={task_name}",
            wait_for_scan=directories_migrated,
        )
        if refresh_accepted and trigger_source == "directory_monitor":
            refreshed_at = datetime.now(UTC)
            for item in _directory_library_notification_items(summary, refreshed_at):
                await state.directory_library_notifications.add(item)
    return summary


def _download_organize_status(result: ScrapingFileResult) -> str:
    return {"success": "organized", "skipped": "organize_skipped"}.get(
        result.status, "organize_failed"
    )


async def _check_media_retry_sources(paths: tuple[Path, ...]) -> None:
    exists = await asyncio.gather(*(asyncio.to_thread(path.is_file) for path in paths))
    for path, is_file in zip(paths, exists, strict=True):
        if not is_file:
            raise FileNotFoundError(f"源文件不存在，无法重试：{path}")


async def _retry_reviewed_media(
    state: AppState, task_id: int, torrent_hash: str, paths: dict[int, Path],
    progress: ScrapeProgress,
) -> ScrapingSummary:
    record = await state.repository.get_download_task(task_id)
    if record is None or record.torrent_hash != torrent_hash:
        return ScrapingSummary()
    generation = _download_task_generation(record)

    async def organize() -> ScrapingSummary:
        task = await state.repository.get_download_task(task_id)
        if task is None or _download_task_generation(task) != generation:
            return ScrapingSummary()
        snapshot = (task.payload or {}).get("ai_torrent_files") or {}
        attempted = failed = succeeded = 0
        try:
            items = await state.repository.list_download_task_items(task_id)
            selected = {
                item.id: item for item in items if item.id in paths and str(item.id) in snapshot
                and Path(snapshot[str(item.id)]) == paths[item.id]
                and item.status not in {"organized", "organize_skipped"}
            }
            missing = {key for key, item in selected.items()
                       if not (item.raw_payload or {}).get("ai_review")}
            config = scraping_config_from_payload(await state.repository.get_system_settings())
            if missing and config.ai_enabled:
                progress.current_file = paths[next(iter(missing))].name if len(missing) == 1 else ""
                progress.set_stage(f"正在重新审核 {len(missing)} 个文件")
                files = {
                    item.id: (Path(snapshot[str(item.id)]), item.file_path)
                    for item in items if str(item.id) in snapshot
                }
                try:
                    reviews = await state.scraper.review_torrent(files, config, review_ids=missing)
                except TorrentAiReviewError as exc:
                    reviews = dict.fromkeys(missing, str(exc))
                changes = {
                    key: result if isinstance(result, str)
                    else _STORED_SCRAPE_REVIEW.dump_python(result, mode="json")
                    for key, result in reviews.items() if key in missing
                }
                if not await state.repository.save_torrent_reviews(
                    task, changes, operation_type=config.mode, media_retry=True,
                ):
                    return ScrapingSummary()
                for key in missing:
                    if isinstance(changes[key], str):
                        selected.pop(key)
                        attempted += 1
                        failed += 1
                        progress.completed_files += 1
                    else:
                        selected[key].raw_payload = {
                            **(selected[key].raw_payload or {}), "ai_review": changes[key]
                        }
            for item_id, item in selected.items():
                attempted += 1
                completed = progress.completed_files
                progress.current_file = paths[item_id].name
                progress.set_stage("正在重试文件整理")
                result = await _organize_reviewed_download_item(state, task, item, paths[item_id])
                progress.completed_files = completed + 1
                progress.current_file = ""
                if result is None or result.status == "organize_failed":
                    failed += 1
                elif result.status == "organized":
                    succeeded += 1
        finally:
            latest = await state.repository.get_download_task(task_id) if attempted else None
            if latest is not None and _download_task_generation(latest) == generation:
                if succeeded and latest.status not in {"completed", "refreshing_library"}:
                    await _refresh_music_library_after_change(state, f"种子整理重试：{latest.name}")
                await _sync_playlist_tracks_for_download_task(state, latest)
        return ScrapingSummary(source_files=attempted, failed_files=failed)

    resources = {f"download-item:{item_id}" for item_id in paths}
    resources.update(_scraping_file_resource_key(path) for path in paths.values())
    resources.add(f"download-finalize:{task_id}")
    return await state.task_manager.run_exclusive(
        task_type="FILE_ORGANIZE", resource_keys=sorted(resources), runner=organize,
        payload={"mode": "media_retry", "download_task_id": task_id, "files": len(paths)},
    )


async def _organize_reviewed_download_item(
    state: AppState, record: TorrentRecord, item: TorrentRecordItem, path: Path,
) -> TorrentRecordItem | None:
    generation = _download_task_generation(record)
    try:
        saved = (item.raw_payload or {}).get("ai_review")
        review = _STORED_SCRAPE_REVIEW.validate_python(saved) if saved is not None else None
        result = await _organize_download_task_item(
            state, record.id, item.id, path, record.name, review=review,
            expected_generation=generation,
        )
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        latest = await state.repository.get_download_task_item(item.id)
        task = await state.repository.get_download_task(record.id)
        if (
            task is None or _download_task_generation(task) != generation
            or latest is None or latest.torrent_record_id != record.id
        ):
            return None
        if latest.status in {"organized", "organize_skipped"}:
            state.add_log("metadata", f"{item.file_name} 已整理：{message}", "WARNING")
            return latest
        result = await state.repository.update_download_task_item(
            item.id, status="organize_failed", last_error=message,
        )
    if result is not None and result.status == "organize_failed":
        config = scraping_config_from_payload(await state.repository.get_system_settings())
        await state.repository.record_torrent_organization_failures(record, [result], config.mode)
    return result


async def _organize_download_task_item(
    state: AppState,
    task_id: int,
    item_id: int,
    source_file: Path,
    task_name: str,
    *,
    review: ScrapeReview | None = None,
    expected_generation: str | None = None,
) -> TorrentRecordItem | None:
    task = await state.repository.get_download_task(task_id)
    item = await state.repository.get_download_task_item(item_id)
    if task is None or item is None or item.torrent_record_id != task_id:
        return None
    if expected_generation is not None and _download_task_generation(task) != expected_generation:
        return None
    if review is not None and item.status in {"organized", "organize_skipped"}:
        return item
    await state.repository.update_download_task_item(
        item_id,
        status="organizing",
        last_error=None,
    )
    settings_payload = await state.repository.get_system_settings()
    config = scraping_config_from_payload(settings_payload)
    if not config.enabled:
        return await state.repository.update_download_task_item(
            item_id,
            status="organize_failed",
            last_error="Scraping is disabled.",
        )
    source_exists = await asyncio.to_thread(lambda: source_file.exists() and source_file.is_file())
    if not source_exists:
        return await state.repository.update_download_task_item(
            item_id,
            status="organize_failed",
            last_error="Source file is missing.",
        )
    library_tracks, media_history = await _scraping_library_snapshots(state)
    candidates = _download_item_metadata_candidates(item.metadata_payload)
    cached_metadata = {source_file: candidates} if candidates else {}
    album_identity_acquirer = await _album_identity_lease_acquirer(state, config)

    changed_artist_ids: set[int] = set()

    async def record_file_result(result: ScrapingFileResult) -> None:
        await state.repository.record_scraping_result(
            torrent_hash=task.torrent_hash,
            reviewed_item_id=item_id if expected_generation is not None else None,
            source_path=result.source_path,
            library_path=result.library_path,
            operation_type=result.operation_type,
            operation_reason=result.operation_reason,
            metadata=result.metadata,
            status=result.status,
            error_message=result.error_message,
        )
        if result.status in {"success", "skipped"}:
            await _ensure_artist_from_metadata(
                state,
                result.metadata,
                context=f"download file organize {task_name}",
                changed_artist_ids=changed_artist_ids,
            )
        state.add_log(
            "metadata",
            _scraping_file_log_message(task_name, result),
            "WARNING" if result.status == "failed" else "INFO",
        )

    try:
        summary = await state.scraper.process_download(
            task_name=task_name,
            save_path=task.save_path,
            config=config,
            source_files=(source_file,),
            library_tracks=library_tracks,
            media_history=media_history,
            cached_metadata=cached_metadata,
            reviewed_metadata={source_file: review} if review is not None else None,
            on_file_result=record_file_result,
            album_identity_lease_acquirer=album_identity_acquirer,
        )
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "metadata",
            "Download file organization failed: "
            f"item_id={item_id}, file={source_file}, error={exc}",
            "ERROR",
        )
        latest = await state.repository.get_download_task_item(item_id)
        if review is not None and latest and latest.status in {"organized", "organize_skipped"}:
            return latest
        return await state.repository.update_download_task_item(
            item_id,
            status="organize_failed",
            last_error=str(exc) or exc.__class__.__name__,
        )
    summary, _ = await _migrate_scraped_artist_directories(
        state, summary, changed_artist_ids, refresh=review is None,
    )
    if review is not None:
        _suppress_directory_monitor_results(state, summary)
    result = summary.results[0] if summary.results else None
    if result is None:
        return await state.repository.update_download_task_item(
            item_id,
            status="organize_failed",
            last_error="No scraping result was produced.",
        )
    status = _download_organize_status(result)
    metadata_payload = (
        _track_metadata_payload(result.metadata)
        if result.status in {"success", "skipped"}
        else _download_item_metadata_payload_preserving_candidates(
            result.metadata,
            item.metadata_payload,
        )
    )
    updated = await state.repository.update_download_task_item(
        item_id,
        status=status,
        metadata_title=result.metadata.title,
        metadata_artist=result.metadata.artist,
        metadata_album=result.metadata.album,
        metadata_payload=metadata_payload,
        last_error=result.error_message if result.status != "success" else None,
    )
    if result.stage == ArtistDirectoryResolutionError.__name__:
        raise ArtistDirectoryResolutionError(
            result.error_message or "歌手权威名查询或创建失败。"
        )
    return updated


async def _scraping_library_snapshots(
    state: AppState,
) -> tuple[tuple[LibraryTrackSnapshot, ...], tuple[LibraryTrackSnapshot, ...]]:
    library_tracks = tuple(
        LibraryTrackSnapshot(
            title=item.title,
            artist=item.artist,
            album=item.album,
            size=item.size,
            path=item.path,
        )
        for item in await state.repository.list_music_library_tracks()
    )
    media_history = tuple(
        LibraryTrackSnapshot(
            title=item.title or "",
            artist=item.artist,
            album=item.album,
            size=media_file_size,
            path=item.library_path,
        )
        for item in await state.repository.list_media_files()
        if item.title
        and item.status == "success"
        and item.library_path
        and (media_file_size := _file_size_or_none(item.library_path)) is not None
    )
    return library_tracks, media_history


async def _finish_download_with_skipped_library_refresh_if_disabled(
    state: AppState,
    task: TorrentRecord,
    notification: DownloadLibraryNotificationSummary | None,
) -> bool:
    servers = await state.repository.list_media_servers()
    if not servers or any(server.enabled for server in servers):
        return False
    skipped = await state.repository.update_download_task(
        task.id,
        status="library_refresh_skipped",
        library_refreshed_at=datetime.now(UTC),
        last_error=None,
    )
    state.add_log(
        "library",
        f"Library refresh skipped for {task.name}: media server is disabled.",
    )
    if skipped is not None and "ai_torrent_files" in (skipped.payload or {}):
        await _sync_playlist_tracks_for_download_task(state, skipped)
    await _send_event_notifications(state, "library", skipped or task, notification)
    return True


def _download_library_refresh_error_message(exc: BaseException) -> str:
    return str(exc).strip() or type(exc).__name__


async def _handle_download_library_refresh_error(
    state: AppState,
    system_task: object,
    task_id: int,
    exc: DownloadLibraryRefreshError,
) -> None:
    error_message = _download_library_refresh_error_message(exc)
    attempts = max(int(getattr(system_task, "attempts", 1) or 1), 1)
    max_attempts = max(int(getattr(system_task, "max_attempts", 1) or 1), 1)
    record = await state.repository.get_download_task(task_id)
    if record is None:
        return
    if attempts >= max_attempts:
        failed = await state.repository.update_download_task(
            task_id,
            status="failed",
            last_error=error_message,
        )
        if failed is not None:
            await _sync_playlist_tracks_for_download_task(state, failed)
        state.add_log(
            "library",
            f"Library refresh failed for {record.name}: {error_message}",
            "ERROR",
        )
        return
    state.add_log(
        "library",
        f"Library refresh retry scheduled for {record.name}: "
        f"attempt={attempts + 1}/{max_attempts}, error={error_message}",
        "WARNING",
    )


async def _finalize_download_refresh_if_ready(state: AppState, task_id: int) -> None:
    task = await state.repository.get_download_task(task_id)
    if task is None or task.status in {"library_refreshed", "library_refresh_skipped"}:
        return
    items = await state.repository.list_download_task_items(task_id)
    payload = task.payload if isinstance(task.payload, dict) else {}
    organize_item_ids = {
        int(item) for item in payload.get("organize_item_ids", []) if isinstance(item, int)
    }
    if organize_item_ids:
        items = [item for item in items if item.id in organize_item_ids]
    if not items or any(
        item.status not in DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES for item in items
    ):
        return
    task_generation = _download_task_generation(task)
    resources = [f"download-finalize:{task_id}"]
    if "ai_torrent_files" in payload:
        resources.extend(f"download-item:{item.id}" for item in items)
    await state.task_manager.enqueue(
        TaskCreate(
            task_type="DOWNLOAD_FINALIZE_LIBRARY",
            payload={
                "torrent_record_id": task_id,
                "torrent_record_generation": task_generation,
            },
            resource_keys=resources,
            priority=DOWNLOAD_REFRESH_TASK_PRIORITY,
            max_attempts=3,
            idempotency_key=f"download-finalize-library:{task_id}:{task_generation}",
        )
    )


async def _finalize_download_refresh_if_ready_direct(
    state: AppState,
    task_id: int,
    task_generation: str,
    *,
    force_scan: bool = False,
) -> None:
    task = await state.repository.get_download_task(task_id)
    if (
        task is None
        or _download_task_generation(task) != task_generation
        or task.status in {"library_refreshed", "library_refresh_skipped"}
    ):
        return
    items = await state.repository.list_download_task_items(task_id)
    payload = task.payload if isinstance(task.payload, dict) else {}
    organize_item_ids = {
        int(item) for item in payload.get("organize_item_ids", []) if isinstance(item, int)
    }
    if organize_item_ids:
        items = [item for item in items if item.id in organize_item_ids]
    if not items:
        return
    if any(item.status not in DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES for item in items):
        return
    if "ai_torrent_files" in payload:
        failures = [
            item for item in items if item.status in {"ai_review_failed", "organize_failed"}
        ]
        if failures:
            config = scraping_config_from_payload(await state.repository.get_system_settings())
            await state.repository.record_torrent_organization_failures(task, failures, config.mode)
    statuses = {
        "organized": "success", "organize_failed": "failed",
        "organize_skipped": "skipped", "ai_review_failed": "failed",
    }
    notification = _download_library_notification_summary(
        (
            statuses[item.status],
            (item.metadata_title or "").strip() or item.file_name,
            item.metadata_artist or item.artist,
            item.metadata_album,
        )
        for item in items
    )
    if not notification.succeeded and not force_scan:
        state.add_log(
            "library",
            f"Library refresh skipped for {task.name}: no files transferred.",
        )
        refreshed = await state.repository.update_download_task(
            task.id,
            status="library_refreshed",
            library_refreshed_at=datetime.now(UTC),
        )
        if refreshed is not None:
            await _sync_playlist_tracks_for_download_task(state, refreshed)
        await _send_event_notifications(state, "library", refreshed or task, notification)
        return
    server = await state.repository.default_media_server()
    if server is None:
        if await _finish_download_with_skipped_library_refresh_if_disabled(
            state, task, notification
        ):
            return
        raise DownloadLibraryRefreshError("No enabled default media server is configured.")
    try:
        state.add_log("library", f"Refreshing media library via {server.name}: {task.name}")
        client = build_media_server_client(server)
        await client.start_scan()
    except Exception as exc:  # noqa: BLE001
        raise DownloadLibraryRefreshError(_download_library_refresh_error_message(exc)) from exc
    refreshed = await state.repository.update_download_task(
        task.id,
        status="library_refreshed",
        library_refreshed_at=datetime.now(UTC),
    )
    if refreshed is not None:
        await _sync_playlist_tracks_for_download_task(state, refreshed)
    state.add_log("library", f"Media library refresh requested: {task.name}")
    _fire_sync = asyncio.create_task(
        _sync_music_library_after_refresh(state),
        name="musicpilot-music-library-sync-after-refresh",
    )
    state._background_tasks.add(_fire_sync)
    _fire_sync.add_done_callback(state._background_tasks.discard)
    await _send_event_notifications(state, "library", refreshed or task, notification)


def _torrent_relative_audio_path(path: Path) -> Path | None:
    relative = Path(str(path).replace("\\", "/"))
    if PureWindowsPath(relative.as_posix()).anchor or ".." in relative.parts:
        return None
    return relative if _is_audio_file(relative) else None


def _torrent_local_save_root(
    save_path: Path | None, downloader: DownloaderConfig | None,
) -> Path | None:
    if downloader is not None and downloader.local_path.strip():
        if save_path is not None:
            mapped = _map_downloader_path(
                save_path, downloader.download_path, downloader.local_path,
            )
            if mapped is not None:
                return mapped.expanduser().resolve()
        return Path(downloader.local_path).expanduser().resolve()
    return save_path.resolve() if save_path is not None and save_path.is_absolute() else None


def _torrent_manifest_matches(
    files: dict[str, TorrentFile], items: list[TorrentRecordItem],
) -> dict[str, TorrentRecordItem]:
    by_path = {item.file_path.replace("\\", "/"): item for item in items}
    by_subpath: dict[str, list[TorrentRecordItem]] = {}
    for path, item in by_path.items():
        if "/" in path:
            by_subpath.setdefault(path.split("/", 1)[1], []).append(item)
    matched = {path: by_path[path] for path in files if path in by_path}
    matched_ids = {item.id for item in matched.values()}
    alternatives = {}
    for path in files.keys() - matched.keys():
        subpath = path.partition("/")[2]
        candidates = list(by_subpath.get(path, ()))
        if subpath:
            candidates.extend(by_subpath.get(subpath, ()))
            if subpath in by_path:
                candidates.append(by_path[subpath])
        available = [item for item in candidates if item.id not in matched_ids]
        if len(available) == 1:
            alternatives[path] = available[0]
    counts = Counter(item.id for item in alternatives.values())
    matched.update((path, item) for path, item in alternatives.items() if counts[item.id] == 1)
    return matched


def _completed_torrent_file_rows(
    task: TorrentRecord, status: DownloadStatus, downloader: DownloaderConfig | None,
    downloaded: dict[str, TorrentFile], matched: dict[str, TorrentRecordItem],
    *, directory_mode: bool,
) -> list[dict[str, Any]] | None:
    save_path = status.save_path or (Path(task.save_path) if task.save_path else None)
    root = _torrent_local_save_root(save_path, downloader)
    rows: list[dict[str, Any]] = []
    has_source = False
    for path, file in downloaded.items():
        item = matched.get(path)
        source = None
        if root is not None:
            source = (root / path).resolve()
            if not source.is_relative_to(root):
                raise ScrapingSourceDirectoryNotFound(f"种子音轨位于映射目录之外：{path}")
        if item is not None:
            captured = (item.raw_payload or {}).get("captured_source_file")
            if captured and (source is None or not source.is_file()):
                source = Path(captured).resolve()
        if source is None:
            if directory_mode:
                return None
            raise ScrapingSourceDirectoryNotFound(
                _scraping_source_directory_not_found_message(task, status, downloader)
            )
        ready = source.is_file() or (
            item is not None and item.status in DOWNLOAD_ITEM_ORGANIZE_TERMINAL_STATUSES
        )
        if directory_mode and not ready:
            return None
        has_source |= ready
        rows.append({
            "item_id": item.id if item is not None else None,
            "file_path": path, "file_name": source.name,
            "parsed_title": _title_from_audio_filename(source.name),
            "size": file.size, "source_file": str(source),
        })
    if not rows:
        raise ScrapingSourceDirectoryNotFound("下载器的种子清单中没有已完整下载的音轨。")
    if not has_source:
        raise ScrapingSourceDirectoryNotFound(
            _scraping_source_directory_not_found_message(task, status, downloader)
        )
    return rows


async def _freeze_completed_torrent_files(
    state: AppState, task: TorrentRecord,
) -> TorrentRecord | None:
    if isinstance((task.payload or {}).get("ai_torrent_files"), dict):
        return task
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None or _is_pending_hash(task.torrent_hash):
        return None
    try:
        status = await state.downloader.get_status(task.torrent_hash or "")
        if status.state != DownloadState.COMPLETED:
            return None
        files = await state.downloader.list_files(task.torrent_hash or "")
    except Exception as exc:  # noqa: BLE001
        state.add_log("download", f"读取已完成种子的文件清单失败：{task.name}，{exc}", "WARNING")
        return None
    if not files:
        return None
    downloaded = {
        path.as_posix(): file for file in files
        if file.wanted and (path := _torrent_relative_audio_path(file.path)) is not None
    }
    items = await state.repository.list_download_task_items(task.id)
    matched = _torrent_manifest_matches(downloaded, items)
    downloader = await state.repository.default_downloader()
    mode = (task.payload or {}).get("auto_organize_mode")
    if mode is None:
        config = scraping_config_from_payload(await state.repository.get_system_settings())
        mode = config.auto_organize
    if mode == "directory" and len(matched) != len(downloaded):
        missing = [{
            "file_path": path, "file_name": file.path.name,
            "parsed_title": _title_from_audio_filename(file.path.name),
            "raw_payload": {"size": file.size},
        } for path, file in downloaded.items() if path not in matched]
        registered = await state.repository.replace_download_task_items(
            task.id, missing, preserve_existing=True,
        )
        matched.update(
            (item.file_path, item) for item in registered if item.file_path in downloaded
        )
    if any(file.progress < 1 and file.size != 0 for file in downloaded.values()):
        return None
    rows = await asyncio.to_thread(
        _completed_torrent_file_rows, task, status, downloader, downloaded, matched,
        directory_mode=mode == "directory",
    )
    if rows is None:
        return None
    return await state.repository.freeze_torrent_audio_files(task.id, rows)


async def _scraping_source_files_for_task(
    state: AppState,
    task: TorrentRecord,
) -> tuple[Path, ...] | None:
    stored_source_files = _stored_torrent_source_files(task)
    if stored_source_files:
        existing_source_files = tuple(
            path for path in stored_source_files if path.is_file()
        )
        if len(existing_source_files) == len(stored_source_files):
            state.add_log(
                "metadata",
                "Scraping source files resolved from stored torrent manifest for "
                f"{task.name}: files={len(existing_source_files)}",
            )
            return existing_source_files
        state.add_log(
            "metadata",
            "Stored torrent manifest contains missing source files for "
            f"{task.name}: found={len(existing_source_files)}, "
            f"expected={len(stored_source_files)}",
            "WARNING",
        )
    if state.downloader is None:
        await state.reload_downloader()
    if state.downloader is None:
        state.add_log(
            "metadata",
            f"Scraping skipped for {task.name}: downloader is unavailable.",
            "WARNING",
        )
        return None
    if _is_pending_hash(task.torrent_hash):
        state.add_log(
            "metadata",
            f"Scraping skipped for {task.name}: torrent hash is not resolved.",
            "WARNING",
        )
        return None
    try:
        status = await state.downloader.get_status(task.torrent_hash or "")
    except Exception as exc:  # noqa: BLE001
        state.add_log(
            "metadata",
            f"Scraping skipped for {task.name}: qBittorrent status failed: {exc}",
            "WARNING",
        )
        return None
    downloader_config = await state.repository.default_downloader()
    source_files = await asyncio.to_thread(
        _mapped_torrent_audio_files,
        task,
        status,
        downloader_config,
    )
    if source_files:
        state.add_log(
            "metadata",
            "Scraping source files resolved from mapped download path for "
            f"{task.name}: files={len(source_files)}",
        )
        return source_files
    state.add_log(
        "metadata",
        f"Scraping source files not found from mapped download path for {task.name}.",
        "WARNING",
    )
    raise ScrapingSourceDirectoryNotFound(
        _scraping_source_directory_not_found_message(task, status, downloader_config)
    )


def _stored_torrent_source_files(task: TorrentRecord) -> tuple[Path, ...]:
    payload = task.payload if isinstance(task.payload, dict) else {}
    raw_files = payload.get("ai_torrent_files")
    if not isinstance(raw_files, dict):
        return ()
    paths = [
        Path(str(path)).expanduser()
        for path in raw_files.values()
        if isinstance(path, str) and path.strip() and _is_audio_file(Path(path))
    ]
    return tuple(sorted(_dedupe_paths(paths), key=lambda path: path.as_posix().casefold()))


async def _cached_metadata_for_task_source_files(
    state: AppState,
    task: TorrentRecord,
    source_files: tuple[Path, ...],
) -> dict[Path, tuple[TrackMetadata, ...]]:
    items = await state.repository.list_download_task_items(task.id)
    candidates_by_item = [
        (item, candidates)
        for item in items
        if (candidates := _download_item_metadata_candidates(item.metadata_payload))
    ]
    if not candidates_by_item:
        return {}

    result: dict[Path, tuple[TrackMetadata, ...]] = {}
    used_item_ids: set[int] = set()
    for source_file in source_files:
        matched: list[TrackMetadata] = []
        for item, candidates in candidates_by_item:
            if item.id in used_item_ids:
                continue
            if _source_file_matches_torrent_item(source_file, item):
                matched.extend(candidates)
                used_item_ids.add(item.id)
        if matched:
            result[source_file] = tuple(matched)

    for source_file in source_files:
        if source_file in result:
            continue
        same_name = [
            (item, candidates)
            for item, candidates in candidates_by_item
            if item.id not in used_item_ids
            and item.file_name.casefold() == source_file.name.casefold()
        ]
        if len(same_name) == 1:
            item, candidates = same_name[0]
            used_item_ids.add(item.id)
            result[source_file] = candidates
    return result


def _download_items_by_source_file(
    source_files: tuple[Path, ...],
    items: list[TorrentRecordItem],
) -> dict[Path, TorrentRecordItem]:
    result: dict[Path, TorrentRecordItem] = {}
    used_item_ids: set[int] = set()
    for source_file in source_files:
        for item in items:
            if item.id in used_item_ids:
                continue
            if _source_file_matches_torrent_item(source_file, item):
                result[source_file] = item
                used_item_ids.add(item.id)
                break
    for source_file in source_files:
        if source_file in result:
            continue
        same_name = [
            item
            for item in items
            if item.id not in used_item_ids
            and item.file_name.casefold() == source_file.name.casefold()
        ]
        if len(same_name) == 1:
            item = same_name[0]
            result[source_file] = item
            used_item_ids.add(item.id)
    return result


def _scraping_source_directory_not_found_message(
    task: TorrentRecord,
    status: DownloadStatus,
    downloader: DownloaderConfig | None,
) -> str:
    remote_roots = _download_remote_roots(task, status, downloader)
    content_roots = _torrent_content_roots(task, status)
    local_root = (downloader.local_path if downloader is not None else "").strip()
    remote_paths = content_roots or tuple(Path(item) for item in remote_roots)
    remote_text = _join_log_values(str(item) for item in remote_paths)
    if local_root:
        return (
            "下载已完成，但映射后的本机目录中没有找到可刮削的音频文件。"
            f"请检查下载器下载目录和本机映射目录。qBittorrent路径={remote_text or '-'}，"
            f"本机映射目录={local_root}"
        )
    return (
        "下载已完成，但 MusicPilot 无法访问 qBittorrent 返回的下载目录，"
        "且下载器未配置本机映射目录。"
        f"请在下载器设置中配置映射目录。qBittorrent路径={remote_text or '-'}"
    )


def _join_log_values(values: Iterable[object]) -> str:
    items = [str(item) for item in values if str(item).strip()]
    if len(items) <= 3:
        return ", ".join(items)
    return ", ".join(items[:3]) + f", ...(+{len(items) - 3})"


def _track_metadata_from_payload(payload: dict[str, Any] | None) -> TrackMetadata | None:
    if not isinstance(payload, dict):
        return None
    title = _optional_string(payload.get("title"))
    if title is None:
        return None
    extra = payload.get("extra")
    return TrackMetadata(
        title=title,
        artist=_optional_string(payload.get("artist")),
        album=_optional_string(payload.get("album")),
        album_artist=_optional_string(payload.get("album_artist")),
        year=_optional_int(payload.get("year")),
        track_number=_optional_int(payload.get("track_number")),
        lyrics=_optional_string(payload.get("lyrics")),
        cover_url=_optional_string(payload.get("cover_url")),
        has_cover=bool(payload.get("has_cover")),
        extra=dict(extra) if isinstance(extra, dict) else {},
    )


def _source_file_matches_torrent_item(source_file: Path, item: TorrentRecordItem) -> bool:
    item_parts = _normalized_torrent_path_parts(item.file_path)
    if not item_parts:
        return False
    source_parts = tuple(part.casefold() for part in source_file.parts)
    return len(source_parts) >= len(item_parts) and source_parts[-len(item_parts) :] == item_parts


def _normalized_torrent_path_parts(value: str) -> tuple[str, ...]:
    return tuple(
        part.casefold()
        for part in Path(value.replace("\\", "/")).parts
        if part not in {"", ".", "/"}
    )


def _mapped_torrent_audio_files(
    task: TorrentRecord,
    status: DownloadStatus,
    downloader: DownloaderConfig | None,
) -> tuple[Path, ...]:
    targets = _mapped_torrent_targets(task, status, downloader)
    files: list[Path] = []
    seen: set[Path] = set()
    for target in targets:
        for source_file in _audio_files_for_target(target):
            if source_file in seen:
                continue
            seen.add(source_file)
            files.append(source_file)
    return tuple(sorted(files, key=lambda path: path.as_posix().casefold()))


def _mapped_torrent_targets(
    task: TorrentRecord,
    status: DownloadStatus,
    downloader: DownloaderConfig | None,
) -> tuple[Path, ...]:
    remote_roots = _download_remote_roots(task, status, downloader)
    local_root = (downloader.local_path if downloader is not None else "").strip()
    candidates = _torrent_content_roots(task, status)
    mapped: list[Path] = []
    for candidate in candidates:
        for remote_root in remote_roots:
            local = _map_downloader_path(candidate, remote_root, local_root)
            if local is not None:
                mapped.append(local)
    return tuple(_dedupe_paths(mapped))


def _download_remote_roots(
    task: TorrentRecord,
    status: DownloadStatus,
    downloader: DownloaderConfig | None,
) -> tuple[str, ...]:
    roots: list[str] = []
    if downloader is not None and downloader.download_path.strip():
        roots.append(downloader.download_path)
    if task.save_path:
        roots.append(task.save_path)
    if status.save_path is not None:
        roots.append(str(status.save_path))
    seen: set[str] = set()
    deduped: list[str] = []
    for root in roots:
        key = _normalized_path_text(root).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(root)
    return tuple(deduped)


def _torrent_content_roots(task: TorrentRecord, status: DownloadStatus) -> tuple[Path, ...]:
    candidates: list[Path] = []
    if status.content_path is not None:
        candidates.append(status.content_path)
    if status.save_path is not None and task.name:
        candidates.append(status.save_path / task.name)
    if task.save_path and task.name:
        candidates.append(Path(task.save_path) / task.name)
    return tuple(_dedupe_paths(candidates))


def _map_downloader_path(
    path: Path,
    remote_root: str,
    local_root: str,
) -> Path | None:
    if not remote_root.strip() or not local_root.strip():
        return None
    path_text = _normalized_path_text(str(path))
    root_text = _normalized_path_text(remote_root).rstrip("/")
    if not path_text or not root_text:
        return None
    path_key = path_text.casefold()
    root_key = root_text.casefold()
    if path_key == root_key:
        suffix = ""
    elif path_key.startswith(f"{root_key}/"):
        suffix = path_text[len(root_text) :].lstrip("/")
    else:
        return None
    local = Path(local_root).expanduser()
    if not suffix:
        return local
    return local.joinpath(*[part for part in suffix.split("/") if part])


def _normalized_path_text(value: str) -> str:
    return value.replace("\\", "/").rstrip("/")


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    deduped: list[Path] = []
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return deduped


def _is_audio_file(path: Path) -> bool:
    return path.suffix.casefold() in {
        ".aac",
        ".aiff",
        ".alac",
        ".ape",
        ".flac",
        ".m4a",
        ".mp3",
        ".ogg",
        ".opus",
        ".wav",
        ".wma",
    }


def _scraping_file_log_message(task_name: str, item: ScrapingFileResult) -> str:
    metadata = item.metadata
    parts = [
        f"Scraping file {item.status} for {task_name}",
        f"source={item.source_path}",
        f"title={metadata.title!r}",
        f"artist={metadata.artist!r}",
        f"album={metadata.album!r}",
        f"needs_update={item.needs_metadata_update}",
        f"candidates={item.candidate_count}",
        f"stage={item.stage}",
    ]
    if item.library_path is not None:
        parts.append(f"library={item.library_path}")
    if item.error_message:
        parts.append(f"reason={item.error_message}")
    return ", ".join(parts)


def _directory_library_notification_items(
    summary: ScrapingSummary,
    refreshed_at: datetime,
) -> tuple[DirectoryLibraryNotificationItem, ...]:
    items: list[DirectoryLibraryNotificationItem] = []
    for result in summary.results:
        if result.status != "success":
            continue
        final_path = result.library_path or result.source_path
        key = os.path.normcase(normalize_storage_path(final_path))
        title = str(result.metadata.title or "").strip() or final_path.name
        items.append(
            DirectoryLibraryNotificationItem(
                key=key,
                title=title,
                artist=str(result.metadata.artist or "").strip() or "-",
                album=str(result.metadata.album or "").strip() or "-",
                refreshed_at=refreshed_at,
            )
        )
    return tuple(items)


async def _send_directory_library_notification(
    state: AppState,
    items: tuple[DirectoryLibraryNotificationItem, ...],
) -> None:
    if not items:
        return
    channels = await state.repository.list_notifiers()
    enabled = [
        item
        for item in channels
        if item.enabled
        and item.enable_library_notify
        and item.type == "telegram"
        and item.bot_token.strip()
    ]
    if not enabled:
        return
    system_settings = await state.repository.get_system_settings()
    notifiers: list[tuple[str, bool, str, TelegramHttpNotifier]] = []
    for channel in enabled:
        chat_ids = tuple(
            int(chat_id.strip())
            for chat_id in channel.chat_ids.split(",")
            if chat_id.strip().isdigit()
        )
        if not chat_ids:
            continue
        notifiers.append(
            (
                channel.name,
                channel.use_proxy,
                channel.bot_token,
                TelegramHttpNotifier(
                    token=channel.bot_token,
                    chat_ids=chat_ids,
                    proxy=_proxy_url(system_settings) if channel.use_proxy else None,
                ),
            )
        )
    if not notifiers:
        return
    event = NotifyEvent(
        title="MusicPilot 目录监听已入库",
        text=_directory_library_notification_body(items),
    )
    send_started_at = time.perf_counter()
    results = await asyncio.gather(
        *(notifier.notify(event) for _, _, _, notifier in notifiers),
        return_exceptions=True,
    )
    elapsed_ms = (time.perf_counter() - send_started_at) * 1000
    for (channel_name, use_proxy, bot_token, _), result in zip(
        notifiers,
        results,
        strict=True,
    ):
        if isinstance(result, BaseException):
            state.add_log(
                "directory",
                "目录监听入库通知发送失败："
                f"渠道={channel_name}，入库数量={len(items)}，正文字符={len(event.text)}，"
                f"使用代理={'是' if use_proxy else '否'}，耗时={elapsed_ms:.0f}ms，"
                f"异常={_notification_send_error_text(result, secrets=(bot_token,))}",
                "WARNING",
            )
        else:
            state.add_log(
                "directory",
                "目录监听入库通知发送成功："
                f"渠道={channel_name}，入库数量={len(items)}，耗时={elapsed_ms:.0f}ms",
            )


def _directory_library_notification_body(
    items: tuple[DirectoryLibraryNotificationItem, ...],
) -> str:
    refreshed_at = max(item.refreshed_at for item in items)
    header = f"<b>入库数量：</b>{len(items)}"
    footer = f"<b>入库时间：</b>{escape(_format_datetime(refreshed_at))}"
    lines = [header]
    shown = 0
    for index, item in enumerate(items, start=1):
        line = (
            f"{index}. {_bounded_notification_value(item.title, 120)} - "
            f"{_bounded_notification_value(item.artist, 80)}"
            f"（{_bounded_notification_value(item.album, 80)}）"
        )
        remaining = len(items) - index
        tail = [f"另有 {remaining} 个文件"] if remaining else []
        candidate = "\n".join((*lines, line, *tail, footer))
        if len(candidate) > DIRECTORY_LIBRARY_NOTIFICATION_MAX_CHARS:
            break
        lines.append(line)
        shown += 1
    if shown < len(items):
        lines.append(f"另有 {len(items) - shown} 个文件")
    lines.append(footer)
    return "\n".join(lines)


def _bounded_notification_value(value: str, max_length: int) -> str:
    text = value.strip() or "-"
    if len(text) > max_length:
        text = f"{text[: max_length - 1]}…"
    return escape(text)


def _notification_send_error_text(
    error: BaseException,
    *,
    secrets: tuple[str, ...] = (),
) -> str:
    error_type = type(error).__name__
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        description = response.reason_phrase
        with contextlib.suppress(ValueError):
            payload = response.json()
            if isinstance(payload, dict):
                description = str(payload.get("description") or description)
        return (
            f"{error_type}(status={response.status_code}, "
            f"detail={_notification_log_detail(description, secrets=secrets)})"
        )
    if isinstance(error, httpx.TimeoutException):
        return f"{error_type}(Telegram 请求超时)"
    if isinstance(error, httpx.TransportError):
        return f"{error_type}(Telegram 或代理网络传输失败)"
    detail = _notification_log_detail(str(error), secrets=secrets)
    return f"{error_type}({detail})"


def _notification_log_detail(
    value: str,
    *,
    secrets: tuple[str, ...],
) -> str:
    detail = " ".join(value.split()).strip()
    for secret in secrets:
        if secret:
            detail = detail.replace(secret, "***")
    detail = re.sub(
        r"(?i)(api\.telegram\.org/bot)[^/\s'\"]+",
        r"\1***",
        detail,
    )
    if not detail:
        return "无附加信息"
    if len(detail) > 300:
        return f"{detail[:299]}…"
    return detail


async def _send_event_notifications(
    state: AppState,
    event_name: str,
    task: TorrentRecord | None,
    library_summary: DownloadLibraryNotificationSummary | None = None,
    *,
    failure_detail: str | None = None,
    failure_file_count: int | None = None,
    playlist_summary: PlaylistDownloadNotificationSummary | None = None,
    playlist_name: str | None = None,
) -> None:
    if task is None and event_name != "playlist":
        return
    await state.reload_notifiers()
    channels = await state.repository.list_notifiers()
    enabled = [
        item
        for item in channels
        if item.enabled
        and (
            (event_name in {"download", "download_failure", "playlist"}
             and item.enable_download_notify)
            or (event_name == "library" and item.enable_library_notify)
        )
    ]
    if not enabled:
        return
    title = {
        "download": "MusicPilot 已提交下载",
        "download_failure": "MusicPilot 种子 AI 刮削失败",
        "library": "MusicPilot 媒体库已刷新",
        "playlist": "MusicPilot 歌单下载完成",
    }[event_name]
    system_settings = await state.repository.get_system_settings()
    notifiers: list[tuple[str, bool, str, TelegramHttpNotifier]] = []
    for item in enabled:
        if item.type != "telegram" or not item.bot_token.strip():
            continue
        chat_ids = tuple(
            int(chat_id.strip())
            for chat_id in item.chat_ids.split(",")
            if chat_id.strip().isdigit()
        )
        if not chat_ids:
            continue
        notifiers.append(
            (
                item.name,
                item.use_proxy,
                item.bot_token,
                TelegramHttpNotifier(
                    token=item.bot_token,
                    chat_ids=chat_ids,
                    proxy=_proxy_url(system_settings) if item.use_proxy else None,
                ),
            )
        )
    if not notifiers:
        return
    if event_name == "download":
        assert task is not None
        text = _download_notification_body(task)
    elif event_name == "download_failure":
        assert task is not None
        text = _download_failure_notification_body(
            task,
            detail=failure_detail,
            file_count=failure_file_count,
        )
    elif event_name == "library":
        assert task is not None
        if library_summary is None:
            library_summary = await _saved_download_library_notification_summary(state, task)
        text = _library_notification_body(task, library_summary)
    else:
        if playlist_summary is None:
            return
        text = _playlist_download_notification_body(playlist_name, playlist_summary)
    event = NotifyEvent(title=title, text=text)
    send_started_at = time.perf_counter()
    results = await asyncio.gather(
        *(notifier.notify(event) for _, _, _, notifier in notifiers),
        return_exceptions=True,
    )
    elapsed_ms = (time.perf_counter() - send_started_at) * 1000
    event_label = {
        "download": "下载提交",
        "download_failure": "种子 AI 刮削失败",
        "library": "媒体库刷新",
        "playlist": "歌单下载完成",
    }[event_name]
    task_name = task.name if task is not None else (playlist_name or "-")
    for (channel_name, use_proxy, bot_token, _), result in zip(
        notifiers,
        results,
        strict=True,
    ):
        if isinstance(result, BaseException):
            state.add_log(
                "notify",
                f"Telegram {event_label}通知发送失败："
                f"渠道={channel_name}，任务={task_name}，正文字符={len(event.text)}，"
                f"使用代理={'是' if use_proxy else '否'}，耗时={elapsed_ms:.0f}ms，"
                f"异常={_notification_send_error_text(result, secrets=(bot_token,))}",
                "WARNING",
            )
        else:
            state.add_log(
                "notify",
                f"Telegram {event_label}通知发送成功："
                f"渠道={channel_name}，任务={task_name}，耗时={elapsed_ms:.0f}ms",
            )


async def _send_directory_monitor_failure_notification(
    state: AppState,
    *,
    source_directory: Path | None,
    failed_at: str,
    message: str,
    detail: str,
) -> None:
    notifiers = state.configured_notifiers
    if not notifiers:
        state.add_log("directory", "目录监听故障没有可用的通知渠道。", "WARNING")
        return
    text = "\n".join(
        (
            f"源目录：{source_directory or '-'}",
            f"失败时间：{failed_at}",
            f"原因：{message} {detail}".strip(),
            "请前往刮削设置处理目录监听故障。",
        )
    )
    results = await asyncio.gather(
        *(
            notifier.notify(
                NotifyEvent(
                    title="MusicPilot 目录监听已停止",
                    text=text,
                )
            )
            for notifier in notifiers
        ),
        return_exceptions=True,
    )
    failures = sum(isinstance(result, BaseException) for result in results)
    if failures:
        state.add_log(
            "directory",
            f"目录监听故障通知发送失败：失败渠道={failures}，总渠道={len(results)}",
            "WARNING",
        )


def _download_library_notification_summary(
    results: Iterable[tuple[str, str, str | None, str | None]],
) -> DownloadLibraryNotificationSummary:
    counts: Counter[str] = Counter()
    tracks: list[tuple[str, str | None, str | None]] = []
    for status, title, artist, album in results:
        counts[status] += 1
        if status == "success" and len(tracks) < DOWNLOAD_LIBRARY_NOTIFICATION_TRACK_LIMIT:
            tracks.append((title, artist, album))
    return DownloadLibraryNotificationSummary(
        succeeded=counts["success"],
        failed=counts["failed"],
        skipped=counts["skipped"],
        tracks=tuple(tracks),
    )


async def _playlist_download_notification_summary(
    state: AppState,
    playlist_id: int,
    started_at: datetime | None,
) -> PlaylistDownloadNotificationSummary:
    if started_at is None:
        return PlaylistDownloadNotificationSummary()
    tracks = await state.repository.list_playlist_tracks(playlist_id)
    attempted_tracks = [
        track
        for track in tracks
        if _datetime_on_or_after(track.last_download_attempt_at, started_at)
    ]
    task_ids = {
        track.torrent_record_id
        for track in attempted_tracks
        if track.torrent_record_id is not None
    }
    if not task_ids:
        return PlaylistDownloadNotificationSummary(
            playlist_added_count=sum(track.exists_in_library for track in attempted_tracks),
        )
    task_rows = [
        task
        for task in await state.repository.list_download_tasks()
        if task.id in task_ids and _datetime_on_or_after(task.created_at, started_at)
    ]
    item_groups = await asyncio.gather(
        *(state.repository.list_download_task_items(task.id) for task in task_rows)
    )
    size_values = [
        _notification_size_bytes((task.resource_payload or {}).get("size_bytes"))
        for task in task_rows
    ]
    known_sizes = [size for size in size_values if size is not None]
    return PlaylistDownloadNotificationSummary(
        torrent_count=len(task_rows),
        size_bytes=sum(known_sizes) if known_sizes else None,
        song_count=sum(len(items) for items in item_groups),
        playlist_added_count=sum(track.exists_in_library for track in attempted_tracks),
    )


async def _saved_download_library_notification_summary(
    state: AppState, task: TorrentRecord
) -> DownloadLibraryNotificationSummary:
    if not task.torrent_hash or not (task.payload or {}).get("scraping_completed"):
        return DownloadLibraryNotificationSummary()
    results = await state.repository.list_download_scraping_results(
        task.torrent_hash, task.created_at
    )
    return _download_library_notification_summary(
        (
            item.status,
            (item.title or "").strip() or Path(item.source_path).name,
            item.artist,
            item.album,
        )
        for item in results
    )


def _download_notification_body(task: TorrentRecord) -> str:
    resource = task.resource_payload or {}
    return "\n".join(
        [
            _notification_line("种子名称", task.name),
            _notification_line("大小", _format_size_bytes(resource.get("size_bytes"))),
            _notification_line("站点", task.source or resource.get("source")),
            _notification_line("促销信息", resource.get("promotion")),
            _notification_line("发布时间", resource.get("published_at")),
        ]
    )


def _download_failure_notification_body(
    task: TorrentRecord,
    *,
    detail: str | None,
    file_count: int | None,
) -> str:
    return "\n".join(
        [
            _notification_line("种子名称", task.name),
            _notification_line(
                "音轨数量",
                f"{file_count} 首" if file_count is not None else None,
            ),
            _notification_line("失败原因", detail),
            "请前往下载管理重试“种子 AI 刮削”。",
        ]
    )


def _library_notification_body(
    task: TorrentRecord, summary: DownloadLibraryNotificationSummary
) -> str:
    resource = task.resource_payload or {}
    lines = [
        _notification_line("种子名称", task.name),
        _notification_line("大小", _format_size_bytes(resource.get("size_bytes"))),
        _notification_line("入库时间", _format_datetime(task.library_refreshed_at)),
        _notification_line("入库歌曲数量", f"{summary.succeeded} 首"),
        _notification_line("失败", f"{summary.failed} 首"),
        _notification_line("跳过", f"{summary.skipped} 首"),
    ]
    if summary.tracks:
        lines.append("<b>歌曲列表：</b>")
        for index, (title, artist, album) in enumerate(summary.tracks, start=1):
            lines.append(
                f"{index}. {_download_notification_track_value(title, 72)} - "
                f"{_download_notification_track_value(artist, 32)}"
                f"（{_download_notification_track_value(album, 32)}）"
            )
        if summary.succeeded > len(summary.tracks):
            lines.append("...")
    return "\n".join(lines)


def _playlist_download_notification_body(
    playlist_name: str | None,
    summary: PlaylistDownloadNotificationSummary,
) -> str:
    return "\n".join(
        (
            _notification_line("歌单", playlist_name),
            _notification_line("下载种子数量", f"{summary.torrent_count} 个"),
            _notification_line("下载体积", _format_size_bytes(summary.size_bytes)),
            _notification_line("歌曲数量", f"{summary.song_count} 首"),
            _notification_line("歌单新增数量", f"{summary.playlist_added_count} 首"),
        )
    )


def _download_notification_track_value(value: str | None, max_length: int) -> str:
    return _bounded_notification_value(" ".join((value or "").split()), max_length)


def _notification_line(label: str, value: object) -> str:
    return f"<b>{escape(label)}：</b>{escape(_display_value(value))}"


def _display_value(value: object) -> str:
    if value is None:
        return "-"
    text = str(value).strip()
    return text or "-"


def _format_size_bytes(value: object) -> str:
    if value is None:
        return "-"
    try:
        size = float(value)
    except (TypeError, ValueError):
        return _display_value(value)
    if size <= 0:
        return "-"
    units = ("B", "KB", "MB", "GB", "TB")
    unit_index = 0
    while size >= 1024 and unit_index < len(units) - 1:
        size /= 1024
        unit_index += 1
    if unit_index == 0:
        return f"{int(size)} {units[unit_index]}"
    return f"{size:.2f} {units[unit_index]}"


def _notification_size_bytes(value: object) -> int | None:
    size = _optional_int(value)
    return size if size is not None and size >= 0 else None


def _datetime_on_or_after(value: datetime | None, threshold: datetime) -> bool:
    if value is None:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    if threshold.tzinfo is None:
        threshold = threshold.replace(tzinfo=UTC)
    return value >= threshold


def _format_datetime(value: datetime | None) -> str:
    if value is None:
        return "-"
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _site_response(site: IndexerSite, entry: ParserCatalogEntry) -> SiteResponse:
    parser = _parser_response(entry.parser) if entry.parser is not None else None
    return SiteResponse(**_site_payload(site), adapter=entry.adapter, parser=parser)


def _legacy_downloader_payload(item: dict[str, object]) -> dict[str, object]:
    return {
        "name": str(item.get("name") or "qBittorrent"),
        "type": str(item.get("type") or "qbittorrent"),
        "base_url": str(item.get("base_url") or ""),
        "username": str(item.get("username") or ""),
        "password": str(item.get("password") or ""),
        "download_path": str(item.get("download_path") or ""),
        "local_path": str(item.get("local_path") or ""),
        "listen_mode": str(item.get("listen_mode") or "polling"),
        "monitor_tag": str(item["monitor_tag"]) if "monitor_tag" in item else "MusicPilot",
        "is_default": bool(item.get("is_default", True)),
        "enabled": bool(item.get("enabled", True)),
    }


def _legacy_notifier_payload(item: dict[str, object]) -> dict[str, object]:
    return {
        "name": str(item.get("name") or "Telegram Bot"),
        "type": str(item.get("type") or "telegram"),
        "bot_token": str(item.get("bot_token") or ""),
        "webhook_url": str(item.get("webhook_url") or ""),
        "chat_ids": str(item.get("chat_ids") or ""),
        "use_proxy": bool(item.get("use_proxy", False)),
        "enable_download_notify": bool(item.get("enable_download_notify", True)),
        "enable_library_notify": bool(item.get("enable_library_notify", True)),
        "enabled": bool(item.get("enabled", True)),
    }


def _parser_response(parser: NexusPHPParserConfig) -> NexusPHPParserRequest:
    return NexusPHPParserRequest(
        list_selector=parser.list_selector,
        fields={
            name: ParserFieldRequest(
                selector=field.selector,
                attribute=field.attribute,
                regex=field.regex,
                index=field.index,
                remove=list(field.remove),
                filters=list(field.filters),
            )
            for name, field in parser.fields.items()
        },
        filter={
            name: {
                "include": list(rule.include),
                "exclude": list(rule.exclude),
            }
            for name, rule in parser.result_filter.items()
        },
        search_path=parser.search_path,
        search_query_param=parser.search_query_param,
        search_params=parser.search_params,
    )


def _supported_indexer_or_422(state: AppState, base_url: str) -> ParserCatalogEntry:
    state.reload_parser_catalog()
    entry = state.parser_catalog.match(base_url)
    if entry is None:
        raise HTTPException(
            status_code=422,
            detail="当前站点暂不支持，请先在 sites.parser.yaml 中配置适配器。",
        )
    return entry


def _normalize_site_request_or_422(payload: SiteCreateRequest) -> SiteCreateRequest:
    try:
        base_url = normalize_site_base_url(payload.base_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return payload.model_copy(update={"base_url": base_url})


def _supported_parser_or_422(state: AppState, base_url: str) -> NexusPHPParserConfig:
    entry = _supported_indexer_or_422(state, base_url)
    if entry.parser is None:
        raise HTTPException(status_code=422, detail="当前站点不使用 NexusPHP 解析器。")
    return entry.parser


def _validate_site_credentials(
    payload: SiteCreateRequest,
    entry: ParserCatalogEntry,
) -> None:
    if entry.adapter == "mteam":
        if payload.auth_type != "api_key":
            raise HTTPException(status_code=422, detail="M-Team 站点请选择 API Key 认证。")
        if not payload.api_key or not payload.api_key.strip():
            raise HTTPException(status_code=422, detail="M-Team API Key 不能为空。")
        return
    if payload.auth_type != "cookie":
        raise HTTPException(status_code=422, detail="当前站点仅支持 Cookie 认证。")
    if not payload.cookie or not payload.cookie.strip():
        raise HTTPException(status_code=422, detail="Cookie 不能为空。")


async def _stream_temporary_file(path: Path) -> AsyncIterator[bytes]:
    try:
        with path.open("rb") as file:
            while chunk := file.read(1024 * 1024):
                yield chunk
                await asyncio.sleep(0)
    finally:
        with contextlib.suppress(FileNotFoundError):
            await asyncio.to_thread(path.unlink)


def _current_app_version() -> str:
    pyproject_path = Path(__file__).resolve().parents[3] / "pyproject.toml"
    try:
        with pyproject_path.open("rb") as file:
            project = tomllib.load(file).get("project", {})
    except OSError:
        project = {}
    version = project.get("version")
    if version:
        return str(version)
    try:
        return importlib.metadata.version("musicpilot")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


async def _latest_github_tag(proxy_url: str | None = None) -> str | None:
    proxy_urls = (proxy_url, None) if proxy_url else (None,)
    for request_proxy_url in proxy_urls:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5.0, connect=3.0),
                proxy=request_proxy_url,
            ) as client:
                response = await client.get(
                    "https://api.github.com/repos/lzcer/MusicPilot/tags",
                    params={"per_page": 1},
                    headers={"Accept": "application/vnd.github+json"},
                )
                response.raise_for_status()
                tags = response.json()
        except (httpx.HTTPError, ValueError):
            continue

        if not isinstance(tags, list) or not tags or not isinstance(tags[0], dict):
            continue
        tag_name = tags[0].get("name")
        if tag_name:
            return str(tag_name)
    return None


async def _resolve_proxy_for_site(
    state: AppState,
    site: IndexerSite | None,
) -> str | None:
    if site is None or not site.use_proxy:
        return None
    system_settings = await state.repository.get_system_settings()
    return _proxy_url(system_settings)


def _category_from_logger(name: str) -> str:
    if name.startswith("musicpilot.metadata.scraping"):
        return "metadata"
    if "indexer" in name:
        return "search"
    if "download" in name:
        return "download"
    if "processor" in name or "library" in name or "metadata" in name:
        return "transfer"
    if name.startswith("aiogram.") or "notifier" in name or "bot" in name:
        return "notify"
    return "system"


def _skip_app_log_record(record: logging.LogRecord) -> bool:
    if record.name.startswith(("httpx", "httpcore")) and record.levelno < logging.WARNING:
        return True
    if record.name == "aiogram.event" and record.levelno < logging.WARNING:
        return True
    if record.name == "aiogram.dispatcher" and record.levelno == logging.WARNING:
        return True
    return False
