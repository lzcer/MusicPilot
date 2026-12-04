from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from musicpilot.infra.auth import require_session
from musicpilot.ports.metadata import TrackMetadata


class Candidates(BaseModel):
    candidates: list[TrackMetadata]


class MetadataMcp:
    def __init__(self, search: Callable[..., Awaitable[tuple[TrackMetadata, ...]]]) -> None:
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
            if album.strip():
                matches = tuple(
                    sorted(
                        matches,
                        key=lambda m: (m.album or "").casefold() != album.strip().casefold(),
                    )
                )
            return Candidates(candidates=list(matches[:25]))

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
