from __future__ import annotations

import json
from typing import Any, Literal

import httpx

from musicpilot.adapters.music_platforms.qq_music import QQMusicDiscoveryAdapter, qq_album_artwork
from musicpilot.core.artist import normalize_artist_name, split_artist_credit
from musicpilot.core.metadata import normalize_title
from musicpilot.ports.metadata import TrackMetadata

AlbumSource = Literal["qmusic", "kuwo", "migu"]


def _credits(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("singerList") or value.get("list") or [value]
    if isinstance(value, list):
        names = [r.get("name") or r.get("singerName") for r in value if isinstance(r, dict)]
        return ", ".join(n for n in names if isinstance(n, str) and n) or None
    return ", ".join(split_artist_credit(value)) if isinstance(value, str) and value else None


def _number(value: Any) -> int | None:
    return int(value) if str(value).isdecimal() and int(value) > 0 else None


async def _get(http: httpx.AsyncClient, url: str, **params: Any) -> dict[str, Any]:
    response = await http.get(url, params=params)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("专辑接口未返回对象")
    if data.get("code") not in (None, 0, "0", "000000"):
        raise ValueError(f"专辑接口查询失败（{data.get('code')}）")
    return data


async def lookup_album_tracks(
    client: httpx.AsyncClient,
    source: AlbumSource,
    album: str,
    artist: str,
) -> tuple[TrackMetadata, ...]:
    query = " ".join(part for part in (artist, album) if part)
    if source == "qmusic":
        data = await _get(
            client,
            "https://c.y.qq.com/soso/fcgi-bin/client_search_cp",
            w=query,
            t=8,
            n=50,
            p=1,
            format="json",
        )
        albums = data["data"]["album"]["list"]
        keys = ("albumMID", "albumName", "singerName")
    elif source == "kuwo":
        data = await _get(
            client,
            "https://www.kuwo.cn/search/searchMusicBykeyWord",
            all=query,
            ft="album",
            client="kt",
            pn=0,
            rn=30,
            encoding="utf8",
            rformat="json",
            mobi=1,
            vipver=1,
            cluster=0,
            strategy=2012,
        )
        albums = data.get("albumlist") or []
        keys = ("albumid", "name", "artist")
    else:
        data = await _get(
            client,
            "https://c.musicapp.migu.cn/v1.0/content/search_all.do",
            text=query,
            pageNo=1,
            pageSize=30,
            isCopyright=1,
            sort=1,
            searchSwitch=json.dumps({"song": 0, "album": 1, "singer": 0}),
        )
        albums = data["albumResultData"].get("result") or []
        keys = ("id", "name", "singer")
    id_key, name_key, artist_key = keys
    album_key = normalize_title(album)
    matches = [
        row
        for row in albums
        if row.get(id_key)
        and normalize_title(row.get(name_key)) == album_key
    ]
    if artist:
        credited = [
            row
            for row in matches
            if normalize_artist_name(row.get(artist_key)) == normalize_artist_name(artist)
        ]
        matches = credited or matches
    ids = list(dict.fromkeys(str(row[id_key]) for row in matches))
    tracks: list[TrackMetadata] = []
    for rid in ids[:3]:
        cover: str | None
        if source == "qmusic":
            details, songs = await QQMusicDiscoveryAdapter(client).album_data(rid)
            basic = details["basicInfo"]
            if basic.get("albumMid") != rid:
                continue
            name, credit = basic.get("albumName"), _credits(details.get("singer"))
            date, cover = basic.get("publishDate"), qq_album_artwork(rid)
            rows = [r["songInfo"] for r in songs["songList"] if r.get("songInfo")]
        elif source == "kuwo":
            info = await _get(
                client,
                "https://search.kuwo.cn/r.s",
                stype="albuminfo",
                albumid=rid,
                pn=0,
                rn=100,
                encoding="utf8",
                rformat="json",
                mobi=1,
            )
            if str(info.get("albumid")) != rid:
                continue
            name, credit = info.get("name"), _credits(info.get("artist"))
            date, cover = info.get("pub"), info.get("hts_img") or info.get("img")
            rows = list(info.get("musiclist") or [])
            total = _number(info.get("songnum")) or len(rows)
            page = 1
            while rows and len(rows) < total:
                info = await _get(
                    client,
                    "https://search.kuwo.cn/r.s",
                    stype="albuminfo",
                    albumid=rid,
                    pn=page,
                    rn=100,
                    encoding="utf8",
                    rformat="json",
                    mobi=1,
                )
                more = info.get("musiclist") or []
                if not more or more[0] in rows:
                    break
                rows.extend(more)
                page += 1
        else:
            base = "https://app.c.nf.migu.cn/MIGUM3.0/resource/album"
            info = (await _get(client, f"{base}/v2.0", albumId=rid))["data"]
            if str(info.get("albumId")) != rid:
                continue
            name, credit = info.get("title"), _credits(info.get("singer"))
            date = info.get("publishDate") or info.get("publishTime")
            cover = next((x.get("img") for x in info.get("imgItems", []) if x.get("img")), None)
            rows = []
            page = 1
            while True:
                listing = (
                    await _get(client, f"{base}/song/v2.0", albumId=rid, pageNo=page, pageSize=50)
                )["data"]
                more = listing.get("songList") or []
                if not more or more[0] in rows:
                    break
                rows.extend(more)
                if not listing.get("hasNext"):
                    break
                page += 1
        if normalize_title(name) != album_key:
            continue
        for row in rows:
            title = (
                row.get("title") or row.get("songName") or row.get("songname") or row.get("name")
            )
            if not title:
                continue
            extra = {
                "source": source,
                "release_id": rid,
                "source_id": str(row.get("id") or row.get("songId") or ""),
            }
            if source == "qmusic" and str(row.get("index_cd")).isdecimal():
                extra["disc_number"] = str(int(row["index_cd"]) + 1)
            tracks.append(
                TrackMetadata(
                    title=title,
                    artist=_credits(
                        row.get("singerList") or row.get("singer") or row.get("artist")
                    ),
                    album=name,
                    album_artist=credit,
                    track_number=_number(row.get("index_album") or row.get("track")),
                    year=_number(str(date or "")[:4]),
                    cover_url=cover,
                    extra=extra,
                )
            )
    return tuple(tracks)
