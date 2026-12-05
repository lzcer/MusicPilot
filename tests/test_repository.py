from pathlib import Path

from musicpilot.infra.db import Database, SqlAlchemyMediaRepository
from musicpilot.infra.db.models import TorrentRecord, TorrentRecordItem


async def test_default_media_server_falls_back_to_enabled_server(tmp_path: Path) -> None:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'musicpilot.db'}")
    await database.create_all()
    repository = SqlAlchemyMediaRepository(database)
    try:
        server = await repository.upsert_media_server(
            payload={
                "name": "Navidrome",
                "type": "navidrome",
                "base_url": "https://music.local",
                "is_default": False,
                "enabled": True,
            }
        )

        default = await repository.default_media_server()

        assert default is not None
        assert default.id == server.id
    finally:
        await database.dispose()


async def test_library_refresh_retry_uses_terminal_download_items(tmp_path: Path) -> None:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'musicpilot.db'}")
    await database.create_all()
    repository = SqlAlchemyMediaRepository(database)
    try:
        async with database.session() as session:
            eligible = TorrentRecord(
                name="eligible",
                download_url="",
                status="failed",
                payload={"scraping_completed": True},
            )
            blocked = TorrentRecord(
                name="blocked",
                download_url="",
                status="failed",
                payload={"scraping_completed": True},
            )
            missing_directory = TorrentRecord(
                name="missing-directory",
                download_url="",
                status="source_directory_not_found",
                payload={"scraping_completed": True},
            )
            missing_directory_without_items = TorrentRecord(
                name="missing-directory-without-items",
                download_url="",
                status="source_directory_not_found",
                payload={"scraping_completed": True},
            )
            session.add_all([
                eligible,
                blocked,
                missing_directory,
                missing_directory_without_items,
            ])
            await session.flush()
            session.add_all([
                TorrentRecordItem(
                    torrent_record_id=eligible.id,
                    file_name="eligible.flac",
                    file_path="eligible.flac",
                    status="organized",
                ),
                TorrentRecordItem(
                    torrent_record_id=blocked.id,
                    file_name="blocked.flac",
                    file_path="blocked.flac",
                    status="organize_failed",
                ),
                TorrentRecordItem(
                    torrent_record_id=missing_directory.id,
                    file_name="missing-directory.flac",
                    file_path="missing-directory.flac",
                    status="organized",
                ),
            ])
            await session.commit()

        assert await repository.library_refresh_retryable_torrent_ids() == {
            eligible.id,
            missing_directory.id,
            missing_directory_without_items.id,
        }

        retried = await repository.retry_library_refresh(eligible.id)

        assert retried is not None
        assert retried.status == "refreshing_library"
        assert retried.payload["library_refresh_retry"] == 1
        assert await repository.library_refresh_retryable_torrent_ids() == {
            missing_directory.id,
            missing_directory_without_items.id,
        }

        retried_missing_directory = await repository.retry_library_refresh(missing_directory.id)

        assert retried_missing_directory is not None
        assert retried_missing_directory.status == "refreshing_library"
        assert retried_missing_directory.payload["library_refresh_retry"] == 1

        retried_without_items = await repository.retry_library_refresh(
            missing_directory_without_items.id,
        )

        assert retried_without_items is not None
        assert retried_without_items.status == "refreshing_library"
        assert retried_without_items.payload["library_refresh_retry"] == 1
        assert await repository.library_refresh_retryable_torrent_ids() == set()
    finally:
        await database.dispose()
