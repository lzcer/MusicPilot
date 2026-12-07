from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from secrets import token_urlsafe
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from musicpilot.core.events import SearchResult
from musicpilot.core.metadata import normalize_title
from musicpilot.infra.api.schemas import TorrentFileResponse
from musicpilot.infra.auth import require_session
from musicpilot.ports.metadata import TrackMetadata


class Candidates(BaseModel):
    candidates: list[TrackMetadata]


class TorrentFilePage(BaseModel):
    available: bool
    files: list[TorrentFileResponse] = Field(default_factory=list)
    next_offset: int | None = None
    reason: str = ""


@dataclass
class _Candidate:
    result: SearchResult
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    files: list[TorrentFileResponse] | None = None
    error: str = ""


class MetadataMcp:
    def __init__(
        self,
        search: Callable[..., Awaitable[tuple[TrackMetadata, ...]]],
        preview: Callable[[SearchResult], Awaitable[list[TorrentFileResponse]]],
    ) -> None:
        self._candidates: dict[str, _Candidate] = {}
        self.server = FastMCP("MusicPilot", stateless_http=True, json_response=True)

        @self.server.tool()
        async def search_metadata(
            title: Annotated[str, Field(min_length=1, max_length=512)],
            artist: Annotated[str, Field(max_length=512)] = "",
            album: Annotated[str, Field(max_length=512)] = "",
        ) -> Candidates:
            """按歌名、歌手查找元数据，优先返回给定专辑的候选。"""
            query = TrackMetadata(title=title.strip(), artist=artist.strip() or None)
            if not query.title:
                raise ValueError("歌名不能为空")
            matches = await search(query, query)
            album_key = normalize_title(album)
            if album_key:
                matches = tuple(
                    sorted(
                        matches,
                        key=lambda m: normalize_title(m.album) != album_key,
                    )
                )
            return Candidates(candidates=list(matches[:25]))

        @self.server.tool()
        async def get_torrent_files(
            candidate_id: str, offset: Annotated[int, Field(ge=0)] = 0,
        ) -> TorrentFilePage:
            """读取本次搜索候选的文件路径和大小。返回 next_offset 时可以继续读取。"""
            candidate = self._candidates.get(candidate_id)
            if candidate is None:
                return TorrentFilePage(available=False, reason="候选不存在或搜索已结束")
            if candidate.result.download_url.casefold().startswith("magnet:"):
                return TorrentFilePage(available=False, reason="磁力链接不支持预览清单")
            async with candidate.lock:
                if candidate.files is None and not candidate.error:
                    try:
                        candidate.files = await preview(candidate.result)
                    except Exception:
                        candidate.error = "站点访问或种子解析失败，无法读取清单"
            if candidate.error:
                return TorrentFilePage(available=False, reason=candidate.error)
            files = candidate.files or []
            end = offset + 80
            return TorrentFilePage(
                available=True, files=files[offset:end],
                next_offset=end if end < len(files) else None,
            )

        self.server.streamable_http_app()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        require_session(Request(scope))
        await self.server.session_manager.handle_request(scope, receive, send)

    async def lookup(self, title: str, artist: str, album: str) -> list[TrackMetadata]:
        async with create_connected_server_and_client_session(self.server) as session:
            result = await session.call_tool(
                "search_metadata", {"title": title, "artist": artist, "album": album}
            )
        if result.isError or result.structuredContent is None:
            raise ValueError("刮削 MCP 工具未能返回候选")
        return Candidates.model_validate(result.structuredContent).candidates

    @contextmanager
    def torrent_candidates(self, results: list[SearchResult]) -> Iterator[dict[str, SearchResult]]:
        candidates = {token_urlsafe(12): item for item in results}
        self._candidates.update({key: _Candidate(item) for key, item in candidates.items()})
        try:
            yield candidates
        finally:
            for key in candidates:
                self._candidates.pop(key, None)

    async def torrent_files(self, candidate_id: str, offset: int = 0) -> TorrentFilePage:
        async with create_connected_server_and_client_session(self.server) as session:
            result = await session.call_tool(
                "get_torrent_files", {"candidate_id": candidate_id, "offset": offset}
            )
        if result.isError or result.structuredContent is None:
            return TorrentFilePage(available=False, reason="种子清单读取失败")
        return TorrentFilePage.model_validate(result.structuredContent)
