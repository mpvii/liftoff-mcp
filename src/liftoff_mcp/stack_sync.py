"""One-way sync: the latest Stack session -> a completed Liftoff marker.

The Stack MCP is read-only. This command reads its ``last-session`` output and
writes one completed "Speed Training" entry to Liftoff, but only when the
latest session is from today and no marker already exists for that date.
Liftoff stamps the post itself, so a session from an earlier day is reported
as stale rather than written on the wrong date.

Dry-run by default. Schedule it late in the day::

    liftoff-sync-stack              # preview
    liftoff-sync-stack --confirm    # write
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .api import LiftoffAPI, LiftoffError
from .catalog import Catalog
from .completed import build_completed_post, create_completed, find_completed
from .workouts import local_zone, parse_started

EXERCISE = "Speed Training"


def default_stack_cli() -> Path | None:
    """Find ``stack-system-mcp`` without requiring it on PATH.

    ``STACK_SYSTEM_MCP`` wins; otherwise a sibling checkout's virtualenv is
    tried after PATH.
    """
    if configured := os.environ.get("STACK_SYSTEM_MCP"):
        return Path(configured).expanduser()
    if found := shutil.which("stack-system-mcp"):
        return Path(found)
    sibling = (
        Path(__file__).resolve().parents[3]
        / "stack-system-mcp"
        / ".venv"
        / "bin"
        / "stack-system-mcp"
    )
    return sibling if sibling.exists() else None


def read_last_session(cli: str | Path | None = None) -> dict[str, Any]:
    executable = Path(cli).expanduser() if cli else default_stack_cli()
    if executable is None:
        raise RuntimeError(
            "Cannot find stack-system-mcp. Put it on PATH or set STACK_SYSTEM_MCP."
        )
    try:
        result = subprocess.run(
            [str(executable), "last-session"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not run {executable}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or f"{executable} exited {result.returncode}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{executable} did not return JSON.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"{executable} returned an unexpected payload.")
    return payload


def sync(
    api: LiftoffAPI,
    session: dict[str, Any],
    *,
    exercise: str = EXERCISE,
    confirm: bool = False,
    today: date | None = None,
    time_zone: str | None = None,
) -> dict[str, Any]:
    raw_date = session.get("date")
    if not raw_date:
        return {
            "status": "no_session",
            "note": "Stack has no completed session yet; nothing to sync.",
        }
    if not isinstance(raw_date, str):
        return {
            "status": "error",
            "error": "Stack returned a session date in an unexpected shape.",
        }

    session_day = parse_started(str(raw_date)).astimezone(local_zone()).date()
    current_day = today or datetime.now(local_zone()).date()
    existing = find_completed(api.posts(), session_day, exercise)
    if existing is not None:
        return {
            "status": "already_synced",
            "session_date": session_day.isoformat(),
            "workout_id": existing.get("id"),
            "note": f'A "{exercise}" workout already exists on that date.',
        }
    if session_day != current_day:
        return {
            "status": "stale",
            "session_date": session_day.isoformat(),
            "today": current_day.isoformat(),
            "note": (
                "The latest Stack session is not from today. Liftoff timestamps "
                "a new post now, so it will not be logged on the session's date."
            ),
        }

    catalog = Catalog.from_api(api)
    found = catalog.resolve(exercise)
    payload = build_completed_post(found, time_zone=time_zone)
    preview = {
        "session_date": session_day.isoformat(),
        "set_count": session.get("set_count"),
        "payload": payload,
    }
    if not confirm:
        return {
            "status": "would_log",
            **preview,
            "note": "Nothing was written. Run again with --confirm to log it.",
        }
    created = create_completed(api, payload)
    return {"status": "logged", **preview, "workout": created}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="liftoff-sync-stack",
        description="Log the latest Stack speed session as a completed Liftoff marker.",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="write the marker (default is a preview)",
    )
    parser.add_argument(
        "--exercise",
        default=EXERCISE,
        help=f'the Liftoff exercise to log (default: "{EXERCISE}")',
    )
    parser.add_argument(
        "--stack-cli",
        help="path to stack-system-mcp (default: PATH, then a sibling checkout)",
    )
    parser.add_argument(
        "--time-zone",
        help="IANA time zone for the post (default: this machine's zone)",
    )
    args = parser.parse_args(argv)

    try:
        session = read_last_session(args.stack_cli)
        result = sync(
            LiftoffAPI(),
            session,
            exercise=args.exercise,
            confirm=args.confirm,
            time_zone=args.time_zone,
        )
    except (RuntimeError, LiftoffError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        raise SystemExit(1) from exc

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
