#!/usr/bin/env python3
"""End-to-end dry run: BR playlist -> Music Assistant/TIDAL -> deterministic matches."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from ma_client import MAClient, MAClientError
from radio_playlist import Track, collect_target_buffer
from tidal_matcher import Match, MatchCache, choose_match
from app_config import AppConfig, load_config


@dataclass(frozen=True)
class TrackMatchResult:
    source: Track
    match: Match
    from_cache: bool = False


def match_track(client: MAClient, track: Track, cache: MatchCache | None = None,
                limit: int | None = None, config: AppConfig | None = None) -> TrackMatchResult:
    # During matcher tuning we deliberately revalidate failures/ambiguities:
    # new duration/version evidence can turn an old ambiguous result into a match.
    # Successful cache entries also lack enough metadata to reconstruct Candidate,
    # so all searches are currently live; the cache remains an audit trail.

    config = config or load_config()
    limit = config.tidal_search_limit if limit is None else limit
    candidates = client.search_tracks(track.artist, track.title, limit=limit)
    match = choose_match(track, candidates, config=config)
    if cache:
        cache.put(track, match)
    return TrackMatchResult(track, match, False)


def match_tracks(client: MAClient, tracks: list[Track], cache: MatchCache | None = None,
                 limit: int | None = None, config: AppConfig | None = None) -> list[TrackMatchResult]:
    return [match_track(client, track, cache, limit, config) for track in tracks]


def main() -> int:
    config = load_config()
    p = argparse.ArgumentParser(description="Dry-run BR -> TIDAL matching via Music Assistant")
    p.add_argument("--target", type=int, default=config.queue_target, help="number of BR tracks to match")
    p.add_argument("--max-hours", type=int, default=config.max_history_hours, help="history searched per station")
    p.add_argument("--limit", type=int, default=config.tidal_search_limit, help="TIDAL candidates per track")
    p.add_argument("--cache", default="matches.sqlite3", help="SQLite match cache")
    args = p.parse_args()

    client = MAClient.from_env()
    tracks = collect_target_buffer(args.target, args.max_hours)
    if not tracks:
        print("Keine BR-Titel gefunden.")
        return 2

    cache = MatchCache(Path(args.cache))
    try:
        results = match_tracks(client, tracks, cache, args.limit, config)
    finally:
        cache.close()

    matched = 0
    for result in results:
        t, m = result.source, result.match
        prefix = "CACHE" if result.from_cache else "LIVE "
        if m.candidate:
            matched += 1
            src_dur = f"~{t.duration}s" if t.duration is not None else "?s"
            cand_dur = f"{m.candidate.duration}s" if m.candidate.duration is not None else "?s"
            version = f" [{m.candidate.version}]" if m.candidate.version else ""
            print(f"{prefix} MATCH {m.score:0.3f} | {t.artist} | {t.title} | Radio {src_dur}")
            print(f"             -> {m.candidate.artist} | {m.candidate.title}{version} | TIDAL {cand_dur} | {m.candidate.uri}")
        else:
            print(f"{prefix} {m.reason.upper():<9} {m.score:0.3f} | {t.artist} | {t.title}")

    print(f"\n{matched}/{len(results)} Titel eindeutig gematcht. Keine Wiedergabe ausgelöst.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except MAClientError as exc:
        raise SystemExit(f"Music Assistant Fehler: {exc}")
