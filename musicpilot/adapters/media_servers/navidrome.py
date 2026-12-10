from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator
from typing import Any
from uuid import uuid4

import httpx

from musicpilot.ports.media_server import (
    MEDIA_SERVER_TRACK_PAGE_SIZE,
    MediaServerAlbum,
    MediaServerPlaybackStats,
    MediaServerPlaylist,
    MediaServerPlaylistSyncResult,
    MediaServerTrack,
    MediaServerTrackPage,
)

logger = logging.getLogger(__name__)


class NavidromeAuthorizationError(RuntimeError):
    pass


class NavidromeMediaServerClient:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str = "",
        username: str = "",
        password: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.username = username
        self.password = password

    @property
    def name(self) -> str:
        return "navidrome"

    async def ping(self) -> None:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=20) as client:
            response = await client.get("/rest/ping.view", params=self._params())
            _validate_navidrome_json_response(response)

    async def iter_track_pages(self) -> AsyncGenerator[MediaServerTrackPage, None]:
        offset = 0
        async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
            while True:
                params = {
                    **self._params(),
                    "query": "",
                    "artistCount": "0",
                    "albumCount": "0",
                    "songCount": str(MEDIA_SERVER_TRACK_PAGE_SIZE),
                    "songOffset": str(offset),
                }
                response = await client.get("/rest/search3.view", params=params)
                payload = _validate_navidrome_json_response(response)
                if "searchResult3" not in payload:
                    raise RuntimeError("Navidrome response is missing searchResult3.")
                search_result = payload["searchResult3"]
                if not isinstance(search_result, dict):
                    raise RuntimeError("Navidrome returned an invalid searchResult3 response.")
                if "song" not in search_result:
                    return
                songs = search_result["song"]
                if not isinstance(songs, list):
                    raise RuntimeError("Navidrome returned an invalid searchResult3.song response.")
                if not songs:
                    return
                if len(songs) > MEDIA_SERVER_TRACK_PAGE_SIZE:
                    raise RuntimeError(
                        "Navidrome returned more tracks than the requested page size."
                    )

                tracks: list[MediaServerTrack] = []
                invalid_items = 0
                for item in songs:
                    if not isinstance(item, dict):
                        invalid_items += 1
                        continue
                    track = _track_from_payload(item)
                    if not track.id:
                        invalid_items += 1
                        continue
                    tracks.append(track)
                if invalid_items:
                    logger.warning(
                        "Navidrome track page contained invalid items: offset=%s invalid=%s raw=%s",
                        offset,
                        invalid_items,
                        len(songs),
                    )
                if not tracks:
                    raise RuntimeError(
                        "Navidrome returned a non-empty track page without valid IDs."
                    )

                raw_count = len(songs)
                yield MediaServerTrackPage(tracks=tuple(tracks), raw_count=raw_count)
                del response, payload, search_result, songs, tracks
                if raw_count < MEDIA_SERVER_TRACK_PAGE_SIZE:
                    return
                offset += MEDIA_SERVER_TRACK_PAGE_SIZE

    async def get_playback_stats(self) -> MediaServerPlaybackStats:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
            response = await client.get(
                "/rest/getStarred2.view",
                params=self._params(),
            )
            body = _validate_navidrome_json_response(response)
        starred = body.get("starred2")
        if not isinstance(starred, dict):
            return MediaServerPlaybackStats()

        starred_song_ids: list[str] = []
        play_count_by_song_id: dict[str, int] = {}
        for item in _payload_list(starred.get("song")):
            song_id = _optional_string(item.get("id"))
            if not song_id:
                continue
            starred_song_ids.append(song_id)
            play_count = _optional_int(item.get("playCount"))
            if play_count is not None:
                play_count_by_song_id[song_id] = max(play_count, 0)

        artist_names = [
            name
            for item in _payload_list(starred.get("artist"))
            for name in [_optional_string(item.get("name") or item.get("artist"))]
            if name
        ]
        return MediaServerPlaybackStats(
            play_count_by_song_id=play_count_by_song_id,
            starred_song_ids=tuple(dict.fromkeys(starred_song_ids)),
            starred_artist_names=tuple(dict.fromkeys(artist_names)),
        )

    async def get_album(self, album_id: str) -> MediaServerAlbum | None:
        if not album_id.strip():
            return None
        async with httpx.AsyncClient(base_url=self.base_url, timeout=20) as client:
            response = await client.get(
                "/rest/getAlbum.view",
                params={**self._params(), "id": album_id},
            )
            body = _validate_navidrome_json_response(response)
        payload = body.get("album")
        if not isinstance(payload, dict):
            return None
        songs_payload = payload.get("song")
        if isinstance(songs_payload, dict):
            songs_payload = [songs_payload]
        songs = tuple(
            _track_from_payload(item)
            for item in songs_payload or []
            if isinstance(item, dict)
        )
        return MediaServerAlbum(
            id=str(payload.get("id") or album_id).strip(),
            name=str(payload.get("name") or payload.get("album") or "").strip(),
            album_artist=(
                _optional_string(payload.get("displayArtist"))
                or _optional_string(payload.get("displayAlbumArtist"))
                or _optional_string(payload.get("artist"))
            ),
            musicbrainz_album_id=(
                _optional_string(payload.get("musicBrainzId"))
                or _optional_string(payload.get("musicbrainzAlbumId"))
                or _optional_string(payload.get("mbzAlbumId"))
            ),
            album_version=(
                _optional_string(payload.get("albumVersion"))
                or _optional_string(payload.get("version"))
            ),
            release_date=_release_date_from_payload(payload),
            songs=songs,
            raw_payload=payload,
        )

    async def start_scan(self) -> None:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
            response = await client.get("/rest/startScan.view", params=self._params())
            _validate_navidrome_scan_response(response)

    async def wait_for_scan(self) -> None:
        async with asyncio.timeout(300):
            async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
                while True:
                    await asyncio.sleep(2)
                    response = await client.get("/rest/getScanStatus.view", params=self._params())
                    body = _validate_navidrome_json_response(response)
                    status = body.get("scanStatus")
                    if not isinstance(status, dict) or not isinstance(status.get("scanning"), bool):
                        raise RuntimeError("Navidrome response is missing scan status.")
                    if not status["scanning"]:
                        return

    async def get_playlist(self, *, name: str) -> MediaServerPlaylist | None:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
            playlist_id = await self._find_playlist_id(client, name)
            if playlist_id is None:
                return None
            response = await client.get(
                "/rest/getPlaylist.view",
                params={**self._params(), "id": playlist_id},
            )
            body = _validate_navidrome_json_response(response)
        playlist = body.get("playlist")
        if not isinstance(playlist, dict):
            raise RuntimeError("Navidrome response is missing playlist.")
        raw_entries = playlist.get("entry", [])
        if isinstance(raw_entries, dict):
            raw_entries = [raw_entries]
        if not isinstance(raw_entries, list):
            raise RuntimeError("Navidrome returned an invalid playlist.entry response.")
        tracks: list[MediaServerTrack] = []
        for item in raw_entries:
            if not isinstance(item, dict):
                raise RuntimeError("Navidrome playlist contains an invalid track entry.")
            track = _track_from_payload(item)
            if not track.id:
                raise RuntimeError("Navidrome playlist contains a track without an ID.")
            tracks.append(track)
        return MediaServerPlaylist(
            id=str(playlist.get("id") or playlist_id),
            name=str(playlist.get("name") or name),
            tracks=tuple(tracks),
        )

    async def sync_playlist(
        self,
        *,
        name: str,
        song_ids: list[str],
        public: bool = False,
    ) -> MediaServerPlaylistSyncResult:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=30) as client:
            existing_playlist_id = await self._find_playlist_id(client, name)
            mode = "updated" if existing_playlist_id else "created"
            try:
                playlist_id = await self._save_playlist(
                    client,
                    name=name,
                    song_ids=song_ids,
                    playlist_id=existing_playlist_id,
                )
            except NavidromeAuthorizationError:
                if not existing_playlist_id:
                    raise
                playlist_id = await self._save_playlist(
                    client,
                    name=name,
                    song_ids=song_ids,
                    playlist_id=None,
                )
                mode = "created"
            if playlist_id:
                await self._update_playlist_visibility(client, playlist_id, public=public)
        return MediaServerPlaylistSyncResult(
            playlist_id=playlist_id,
            synced_count=len(song_ids),
            mode=mode,
        )

    async def _save_playlist(
        self,
        client: httpx.AsyncClient,
        *,
        name: str,
        song_ids: list[str],
        playlist_id: str | None,
    ) -> str | None:
        params = list(self._params().items())
        if playlist_id:
            params.append(("playlistId", playlist_id))
        else:
            params.append(("name", name))
        params.extend(("songId", song_id) for song_id in song_ids)
        response = await client.get("/rest/createPlaylist.view", params=params)
        body = _validate_navidrome_json_response(response)
        return _playlist_id_from_body(body) or playlist_id

    async def _update_playlist_visibility(
        self,
        client: httpx.AsyncClient,
        playlist_id: str,
        *,
        public: bool,
    ) -> None:
        try:
            response = await client.get(
                "/rest/updatePlaylist.view",
                params={
                    **self._params(),
                    "playlistId": playlist_id,
                    "public": "true" if public else "false",
                },
            )
            _validate_navidrome_json_response(response)
        except NavidromeAuthorizationError as exc:
            raise NavidromeAuthorizationError(
                "当前 Navidrome 用户无权更新该歌单的公开状态，"
                "请确认同步账号拥有该歌单，或换一个歌单名称后重试。"
            ) from exc

    async def _find_playlist_id(
        self,
        client: httpx.AsyncClient,
        name: str,
    ) -> str | None:
        response = await client.get("/rest/getPlaylists.view", params=self._params())
        body = _validate_navidrome_json_response(response)
        playlists = body.get("playlists")
        if not isinstance(playlists, dict):
            return None
        items = playlists.get("playlist")
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("name") or "") == name:
                if not self._playlist_belongs_to_current_user(item):
                    continue
                playlist_id = _optional_string(item.get("id"))
                if playlist_id:
                    return playlist_id
        return None

    def _playlist_belongs_to_current_user(self, item: dict[str, Any]) -> bool:
        if not self.username:
            return True
        owner = (
            _optional_string(item.get("owner"))
            or _optional_string(item.get("username"))
            or _optional_string(item.get("userName"))
        )
        if owner is None:
            return True
        return owner.casefold() == self.username.casefold()

    def _params(self) -> dict[str, str]:
        params = {"v": "1.16.1", "c": "MusicPilot", "f": "json"}
        if self.username and self.password:
            salt = uuid4().hex
            auth_token = hashlib.md5(f"{self.password}{salt}".encode()).hexdigest()
            params.update({"u": self.username, "t": auth_token, "s": salt})
        elif self.api_key:
            params["token"] = self.api_key
        return params


def _track_from_payload(payload: dict[str, Any]) -> MediaServerTrack:
    return MediaServerTrack(
        id=str(payload.get("id") or "").strip(),
        title=str(payload.get("title") or payload.get("name") or "-"),
        artist=_optional_string(payload.get("artist")),
        album=_optional_string(payload.get("album")),
        duration=_optional_int(payload.get("duration")),
        size=_optional_int(payload.get("size")),
        year=_optional_int(payload.get("year")),
        suffix=_optional_string(payload.get("suffix")),
        path=_optional_string(payload.get("path")),
        content_type=_optional_string(payload.get("contentType")),
        raw_payload=payload,
    )


def _release_date_from_payload(payload: dict[str, Any]) -> str | None:
    value = payload.get("releaseDate") or payload.get("originalReleaseDate")
    if isinstance(value, str):
        return _optional_string(value)
    if not isinstance(value, dict):
        return None
    year = _optional_int(value.get("year"))
    month = _optional_int(value.get("month"))
    day = _optional_int(value.get("day"))
    if year is None:
        return None
    if month is None:
        return str(year)
    if day is None:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"


def _playlist_id_from_body(body: dict[str, object]) -> str | None:
    playlist = body.get("playlist")
    if not isinstance(playlist, dict):
        return None
    return _optional_string(playlist.get("id"))


def _validate_navidrome_scan_response(response: httpx.Response) -> None:
    body = _validate_navidrome_json_response(response)
    status = str(body.get("status") or "").casefold()
    if status == "ok":
        return
    raise RuntimeError(f"Navidrome scan failed: {_navidrome_error_message(body, status)}")


def _validate_navidrome_json_response(response: httpx.Response) -> dict[str, object]:
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("Navidrome returned a non-JSON response.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Navidrome returned an invalid response.")
    body = payload.get("subsonic-response")
    if not isinstance(body, dict):
        raise RuntimeError("Navidrome response is missing subsonic-response.")
    status = str(body.get("status") or "").casefold()
    if status == "ok":
        return body
    error_message = _navidrome_error_message(body, status)
    if _navidrome_error_code(body) == "50":
        raise NavidromeAuthorizationError(f"Navidrome request failed: {error_message}")
    raise RuntimeError(f"Navidrome request failed: {error_message}")


def _navidrome_error_code(body: dict[str, object]) -> str | None:
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    return str(code) if code is not None else None


def _navidrome_error_message(body: dict[str, object], status: str) -> str:
    error = body.get("error")
    message = ""
    if isinstance(error, dict):
        code = error.get("code")
        detail = error.get("message")
        if code and detail:
            message = f"{code}: {detail}"
        elif detail:
            message = str(detail)
    if not message:
        message = f"unexpected status {status or '<missing>'}"
    return message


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


def _payload_list(value: object) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []
