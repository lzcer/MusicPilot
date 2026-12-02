from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from musicpilot.core.artist import normalize_artist_name, split_artist_credit
from musicpilot.core.scraping import AUDIO_EXTENSIONS, _safe_path_part


def plan_artist_directory_moves(
    root: Path,
    tracks: Iterable[tuple[str, str | None, str | None]],
    names: list[tuple[int, str, str | None]],
    *,
    classify_by_album: bool,
    artist_ids: set[int] | None,
) -> tuple[dict[Path, Path], list[tuple[Path, str]]]:
    artist_names: dict[int, str] = {}
    artist_ids_by_name: dict[str, set[int]] = defaultdict(set)
    directory_ids: dict[str, set[int]] = defaultdict(set)
    for current_id, name, alias in names:
        artist_names[current_id] = name
        for value in (name, alias):
            if value:
                artist_ids_by_name[normalize_artist_name(value)].add(current_id)
                directory_ids[_safe_path_part(value).casefold()].add(current_id)

    credits: dict[Path, set[str]] = defaultdict(set)
    album_credits: dict[Path, set[str]] = defaultdict(set)
    for value, artist, album_artist in tracks:
        path = local_library_file(root, value)
        if path is None or len(path.relative_to(root).parts) < (3 if classify_by_album else 2):
            continue
        credits[path].update(split_artist_credit(artist)[:1])
        if classify_by_album:
            album_credits[path].update(split_artist_credit(album_artist)[:1])

    owners: dict[Path, int] = {}
    candidates: dict[Path, tuple[Path, int]] = {}
    for path, track_credits in credits.items():
        matches = [
            artist_ids_by_name.get(normalize_artist_name(name), set())
            for name in album_credits.get(path) or track_credits
        ]
        if not matches or any(len(ids) != 1 for ids in matches):
            continue
        matching_ids = set().union(*matches)
        if len(matching_ids) != 1:
            continue
        owner = matching_ids.pop()
        owners[path] = owner
        if artist_ids is not None and owner not in artist_ids:
            continue
        source = root / path.relative_to(root).parts[0]
        target = root / _safe_path_part(artist_names[owner])
        if source != target and directory_ids.get(source.name.casefold()) == {owner}:
            candidates[source] = (target, owner)

    moves: dict[Path, Path] = {}
    skipped: list[tuple[Path, str]] = []
    for source, (target, owner) in sorted(candidates.items()):
        try:
            for directory in (source, target):
                if directory == target and not os.path.lexists(target):
                    continue
                if directory_ids.get(directory.name.casefold()) != {owner} or any(
                    owners.get(path) != owner for path in directory_audio_files(directory)
                ):
                    raise OSError(f"Unmatched tracks in {directory}")
            moves[source] = target
        except OSError as exc:
            skipped.append((source, str(exc)))
    return moves, skipped


def local_library_file(root: Path, value: str) -> Path | None:
    relative = Path(value)
    path = relative if relative.is_absolute() else root / relative
    if not path.is_relative_to(root) or ".." in path.parts:
        return None
    try:
        if path.resolve() == path and path.is_file():
            return path
    except OSError:
        pass
    return None


def remap_library_path(
    value: str | None, root: Path, directories: dict[Path, Path],
) -> str | None:
    if not value:
        return value
    path = Path(value)
    relative = not path.is_absolute()
    absolute = root / path if relative else path
    if not absolute.is_relative_to(root) or ".." in absolute.parts:
        return value
    parts = absolute.relative_to(root).parts
    if not parts or (destination := directories.get(root / parts[0])) is None:
        return value
    moved = destination.joinpath(*parts[1:])
    return str(moved.relative_to(root) if relative else moved)


def _raise_walk_error(error: OSError) -> None:
    raise error


def directory_audio_files(directory: Path) -> Iterator[Path]:
    if directory.is_symlink() or directory.resolve() != directory or not directory.is_dir():
        raise OSError(f"Invalid artist directory: {directory}")
    for parent, directories, files in os.walk(directory, onerror=_raise_walk_error):
        base = Path(parent)
        for name in (*directories, *files):
            child = base / name
            if child.is_symlink() or child.resolve() != child:
                raise OSError(f"Linked path in artist directory: {child}")
        for name in files:
            path = base / name
            if path.suffix.casefold() in AUDIO_EXTENSIONS:
                yield path


@dataclass(frozen=True, slots=True)
class ArtistDirectoryMove:
    paths: tuple[tuple[Path, Path], ...]
    removed_directories: tuple[Path, ...] = ()

    def rollback(self) -> None:
        for directory in reversed(self.removed_directories):
            directory.mkdir(exist_ok=True)
        for source, target in reversed(self.paths):
            if os.path.lexists(source):
                raise FileExistsError(f"Cannot restore existing path: {source}")
            target.rename(source)


def move_artist_directory(source: Path, target: Path) -> ArtistDirectoryMove:
    if not os.path.lexists(target):
        source.rename(target)
        return ArtistDirectoryMove(((source, target),))

    moves: list[tuple[Path, Path]] = []
    merged_directories: list[Path] = []

    def plan_merge(directory: Path, destination: Path) -> None:
        if destination.is_symlink() or destination.resolve() != destination:
            raise OSError(f"Invalid artist directory: {destination}")
        for child in directory.iterdir():
            next_path = destination / child.name
            if not os.path.lexists(next_path):
                moves.append((child, next_path))
            elif child.is_dir() and not child.is_symlink() and next_path.is_dir():
                plan_merge(child, next_path)
            else:
                raise FileExistsError(f"Destination already exists: {next_path}")
        merged_directories.append(directory)

    if not target.is_dir():
        raise OSError(f"Invalid artist directory: {target}")
    plan_merge(source, target)

    completed: list[tuple[Path, Path]] = []
    removed: list[Path] = []
    try:
        for child, destination in moves:
            if os.path.lexists(destination):
                raise FileExistsError(f"Destination already exists: {destination}")
            child.rename(destination)
            completed.append((child, destination))
        for directory in merged_directories:
            directory.rmdir()
            removed.append(directory)
    except OSError:
        try:
            ArtistDirectoryMove(tuple(completed), tuple(removed)).rollback()
        except OSError as exc:
            raise RuntimeError(f"Failed to restore artist directory: {source}") from exc
        raise
    return ArtistDirectoryMove(tuple(completed), tuple(removed))
