from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class ScrapeProgress:
    total_files: int
    stage: str = "正在排队"
    completed_files: int = 0
    current_file: str = ""
    ai_chunks: int = 0

    def set_stage(self, stage: str) -> None:
        self.stage = stage
        self.ai_chunks = 0


current_scrape_progress: ContextVar[ScrapeProgress | None] = ContextVar(
    "current_scrape_progress", default=None
)


def report_scrape_stage(stage: str) -> None:
    if progress := current_scrape_progress.get():
        progress.set_stage(stage)


@contextmanager
def track_manual_scrape(
    running: dict[int, ScrapeProgress], task_id: int, total: int,
) -> Iterator[ScrapeProgress]:
    progress = ScrapeProgress(total, stage="正在准备整理")
    running[task_id] = progress
    token = current_scrape_progress.set(progress)
    try:
        yield progress
    finally:
        current_scrape_progress.reset(token)
        if running.get(task_id) is progress:
            del running[task_id]
