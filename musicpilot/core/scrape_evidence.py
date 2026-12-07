from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from musicpilot.core.artist import normalize_artist_name, split_artist_credit
from musicpilot.core.metadata import normalize_title
from musicpilot.ports.metadata import TrackMetadata


@dataclass(frozen=True)
class LocalTagValue:
    value: str
    quote: str


@dataclass(frozen=True)
class TrackEvidence:
    fields: dict[str, LocalTagValue]
    track_number: int | None
    disc_number: int | None


PerformerResolver = Callable[[str, tuple[str, ...]], Awaitable[str | None]]


async def read_track_evidence(
    path: str, tags: TrackMetadata, album: str,
    resolve_artist: PerformerResolver | None,
) -> TrackEvidence:
    file = PurePosixPath(path.replace("\\", "/"))
    stem = file.stem.strip()
    title = stem
    number = tags.track_number
    prefix = re.match(r"^(\d{1,3})(\s*[-._、]\s*|\s+)(?=\S)", title)
    if prefix and (
        prefix[2].strip() or prefix[1].startswith("0") or int(prefix[1]) == number
        or " - " in title[prefix.end():]
    ):
        number = number or int(prefix[1]) or None
        title = title[prefix.end():]
    disc = re.fullmatch(r"(\d+)(?:/\d+)?", tags.extra.get("disc_number", ""))
    if not disc:
        disc = next((m for folder in file.parents if (
            m := re.match(r"(?:cd|disc|disk)\s*(\d+)(?:\D|$)", folder.name, re.I)
        )), None)

    fields: dict[str, LocalTagValue] = {}
    lineup = split_artist_credit(tags.artist) + split_artist_credit(tags.album_artist)
    roster_pattern = r"[\u3400-\u9fff·]+(?:\s*[xX×+＋、&＆]\s*[\u3400-\u9fff·]+)+"
    for text in (tags.artist or "", tags.album_artist or "", *(p.name for p in file.parents)):
        for group in re.findall(roster_pattern, text):
            lineup.extend(re.split(r"\s*[xX×+＋、&＆]\s*", group))
    performers = tuple(dict.fromkeys(lineup))
    known_names = {normalize_artist_name(n): n for n in performers}
    artist, sep, song = title.partition(" - ")
    credits: list[str] = []
    if sep and artist and song:
        credits = split_artist_credit(artist)
        clean_title = song
    else:
        # An artist annotation belongs to its own section of a medley.
        parts = re.split(r"([&＆])(?=[^()（）]*(?:[(（]|$))", title)
        credited_parts = 0
        for pos in range(0, len(parts), 2):
            match = re.fullmatch(r"(.+?)\s*[(（]([^()（）]+)[)）]\s*", parts[pos])
            if not match or re.search(
                r"\blive\b|现场|現場|版本|版$|remix|version|medley|伴奏|^国$|^國$", match[2], re.I,
            ):
                continue
            names = split_artist_credit(match[2])
            resolved = []
            for name in names:
                identity = known_names.get(normalize_artist_name(name))
                if not identity and resolve_artist:
                    identity = await resolve_artist(name, performers)
                if not identity:
                    break
                resolved.append(identity)
            if resolved and len(resolved) == len(names):
                credits.extend(resolved)
                parts[pos] = match[1].rstrip()
                credited_parts += 1
        clean_title = "".join(parts).strip()
        if credited_parts != (len(parts) + 1) // 2:
            credits = []
            clean_title = title

    possible_titles = {normalize_title(x) for x in (stem, title, clean_title)}
    if clean_title and (not tags.title or normalize_title(tags.title) in possible_titles):
        fields["title"] = LocalTagValue(clean_title, file.name)
        if credits:
            fields["artist"] = LocalTagValue(", ".join(dict.fromkeys(credits)), file.name)
        for folder in file.parents:
            album_part = folder.name.split(" - ", 1)[-1].strip()
            if album and normalize_title(album_part) == normalize_title(album):
                fields["album"] = LocalTagValue(album_part, folder.name)
                break
    return TrackEvidence(fields, number, int(disc[1]) if disc else None)
