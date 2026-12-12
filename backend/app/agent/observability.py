"""Request-scoped tracing without putting user content in production logs."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Callable
from time import perf_counter
from typing import Iterator

from app.agent.utils.logger_handler import logger

trace_id: ContextVar[str] = ContextVar("agent_trace_id", default="-")
route_name: ContextVar[str] = ContextVar("agent_route", default="-")
progress_sink: ContextVar[Callable[[str], None] | None] = ContextVar("progress_sink", default=None)
recovery_sink: ContextVar[Callable[[str], None] | None] = ContextVar("recovery_sink", default=None)


def report_progress(name: str) -> None:
    if sink := progress_sink.get():
        sink(name)


def report_recovery(action: str) -> None:
    if sink := recovery_sink.get():
        sink(action)


@contextmanager
def stage(name: str, route: str | None = None) -> Iterator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        logger.info("[stage] trace=%s route=%s name=%s ms=%.1f", trace_id.get(), route or route_name.get(), name, (perf_counter() - started) * 1000)
