"""Unit tests for stellar_common."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stellar_common import (  # noqa: E402
    THEME,
    JobLogHandler,
    JobRunner,
    check_tool_runnable,
    format_time,
    load_logo_svg,
    parse_time,
    repo_root,
    sanitize_filename,
    theme_css_vars,
    user_log_dir,
    vinyl_sleeve_light_texture_path,
    vinyl_sleeve_texture_path,
)


def test_format_and_parse_time():
    assert format_time(0) == "00:00:00.000"
    assert format_time(59.9996) == "00:01:00.000"
    assert format_time(3661.25) == "01:01:01.250"
    assert parse_time("30") == 30.0
    assert parse_time("02:15.5") == 135.5
    assert parse_time("1:02:03") == 3723.0
    for bad in ("", "1:-30", "nan", "inf", "-5", "1:2:3:4"):
        with pytest.raises(ValueError):
            parse_time(bad)


def test_paths_and_sanitize():
    assert (repo_root() / "stellar_common").is_dir()
    log_dir = user_log_dir("StellarTheoryTestLogs")
    assert log_dir.is_dir()
    assert sanitize_filename("../bad/name:here?.mp4") == "bad_name_here_.mp4"
    assert sanitize_filename("   ", fallback="clip") == "clip"


def test_brand_tokens_and_logo():
    assert THEME["bg_dark"] == "#1E2025"
    assert THEME["rail_bg"] == "#E8E3DA"
    assert THEME["indigo"] == "#323E78"
    css = theme_css_vars()
    assert "--st-bg-dark: #1E2025;" in css
    svg = load_logo_svg("currentColor")
    assert "<svg" in svg
    assert 'fill="currentColor"' in svg
    assert vinyl_sleeve_texture_path().is_file()
    assert vinyl_sleeve_light_texture_path().is_file()


def test_job_runner_lifecycle_and_log_handler():
    pushed = []
    runner = JobRunner(on_event=lambda ev: pushed.append(ev))

    def work(ctx):
        logger = logging.getLogger("test_stellar_common_job")
        logger.setLevel(logging.INFO)
        handler = JobLogHandler(ctx)
        logger.addHandler(handler)
        try:
            ctx.status("Working...")
            ctx.progress(0.5, "Halfway")
            logger.info("hello from logger")
            return {"count": 3}
        finally:
            logger.removeHandler(handler)

    job_id = runner.start("demo", work)
    state = runner.wait(job_id, timeout=5.0)
    assert state is not None
    assert state.ok is True
    assert state.result == {"count": 3}

    events = runner.get_events(0)
    kinds = [e["kind"] for e in events]
    assert "status" in kinds
    assert "progress" in kinds
    assert "log" in kinds
    assert kinds[-1] == "done"
    assert any("hello from logger" in e["message"] for e in events)
    assert len(pushed) == len(events)


def test_job_runner_prevents_concurrent_same_tool():
    import threading

    gate = threading.Event()
    runner = JobRunner()
    jid = runner.start("demo", lambda ctx: gate.wait(timeout=2.0))
    try:
        with pytest.raises(RuntimeError):
            runner.start("demo", lambda ctx: None)
    finally:
        gate.set()
        runner.wait(jid, timeout=5.0)


def test_check_tool_runnable_handles_missing_binary():
    ok, detail = check_tool_runnable("/nonexistent/binary/stellar_missing_tool")
    assert ok is False
    assert "Not found" in detail
