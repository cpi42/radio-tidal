#!/usr/bin/env python3
"""Persistent playout state and JSON audit log for the radio queue controller."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from radio_playlist import Track
from tidal_matcher import canon


@dataclass(frozen=True)
class PlayEvent:
    queued_at: str
    queue_id: str
    sender: str
    radio_timestamp: str
    artist: str
    title: str
    radio_duration: int | None
    tidal_uri: str
    matched_artist: str
    matched_title: str
    match_score: float
    matched_album: str | None = None
    matched_version: str = ""
    matched_duration: int | None = None


class StateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS play_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                queued_at TEXT NOT NULL,
                queue_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                radio_timestamp TEXT NOT NULL,
                artist TEXT NOT NULL,
                title TEXT NOT NULL,
                artist_key TEXT NOT NULL,
                title_key TEXT NOT NULL,
                radio_duration INTEGER,
                tidal_uri TEXT NOT NULL,
                matched_artist TEXT NOT NULL,
                matched_title TEXT NOT NULL,
                match_score REAL NOT NULL
            )
        """)
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_play_history_track_time ON play_history(artist_key,title_key,queued_at)")
        self.db.commit()

    def in_cooldown(self, track: Track, cooldown_hours: float,
                    now: datetime | None = None) -> bool:
        if cooldown_hours <= 0:
            return False
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now muss timezone-aware sein")
        cutoff = now.astimezone(timezone.utc) - timedelta(hours=cooldown_hours)
        row = self.db.execute(
            """SELECT 1 FROM play_history
               WHERE artist_key=? AND title_key=? AND queued_at>=?
               LIMIT 1""",
            (canon(track.artist), canon(track.title), cutoff.isoformat()),
        ).fetchone()
        return row is not None

    def record(self, event: PlayEvent) -> None:
        self.db.execute(
            """INSERT INTO play_history
               (queued_at,queue_id,sender,radio_timestamp,artist,title,artist_key,title_key,
                radio_duration,tidal_uri,matched_artist,matched_title,match_score)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (event.queued_at, event.queue_id, event.sender, event.radio_timestamp,
             event.artist, event.title, canon(event.artist), canon(event.title),
             event.radio_duration, event.tidal_uri, event.matched_artist,
             event.matched_title, event.match_score),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def append_json_log(path: str | Path, events: list[PlayEvent]) -> None:
    """Atomically append events to a human-readable JSON array."""
    if not events:
        return
    path = Path(path)
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise ValueError(f"JSON-Playlog ist kein Array: {path}")
    else:
        data = []
    data.extend(asdict(e) for e in events)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise
