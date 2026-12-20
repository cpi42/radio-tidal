#!/usr/bin/env python3
"""Maintain a buffered Music Assistant queue from BR radio playlists.

Dry-run is the default. Use --apply to append tracks and persist playout state.
"""
from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ma_client import MAClient, MAClientError
from blacklist import Blacklist
from radio_playlist import Track, collect_target_buffer, configured_senders, normalize
from radio_tidal_match import match_track
from state_store import PlayEvent, StateStore, append_json_log
from tidal_matcher import MatchCache
from app_config import AppConfig, load_config


@dataclass(frozen=True)
class PlannedItem:
    source: Track
    uri: str
    matched_artist: str
    matched_title: str
    score: float
    matched_album: str | None = None
    matched_version: str = ""
    matched_duration: int | None = None


def queue_uri(item: dict[str, Any]) -> str | None:
    media = item.get("media_item")
    if isinstance(media, dict):
        uri = media.get("uri")
        if isinstance(uri, str) and uri:
            return uri
    return None


def queue_track_key(item: dict[str, Any]) -> tuple[str, str] | None:
    media = item.get("media_item")
    if not isinstance(media, dict):
        return None
    title = media.get("name")
    artists = media.get("artists") or []
    if not isinstance(title, str) or not title:
        return None
    names = [a.get("name") for a in artists if isinstance(a, dict) and isinstance(a.get("name"), str)]
    if not names:
        return None
    return normalize(names[0]), normalize(title)


def source_track_key(track: Track) -> tuple[str, str]:
    return normalize(track.artist.removeprefix("The ")), normalize(track.title)


def active_queue_id(config: AppConfig) -> str:
    enabled = [player for player in config.players if player.enabled]
    if len(enabled) != 1:
        raise ValueError("Genau ein [player:*] muss enabled = true sein")
    return enabled[0].queue_id


def sync_queue_target(client: MAClient, queue_id: str, state_path: Path) -> int:
    """Transfer current+upcoming playback to a newly configured target.

    On the first invocation the configured target is only remembered.  On a
    later target change, the old queue is inspected from its current item
    onward.  The new target queue is replaced with exactly those URIs and MA
    starts playback at the first transferred item.  Only after that succeeds
    is the old target stopped and the new target persisted.

    The current track therefore restarts from its beginning on the new player;
    we deliberately do not attempt a cross-player seek.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            previous = data.get("queue_id") if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            previous = None

    if not previous:
        state_path.write_text(json.dumps({"queue_id": queue_id}, indent=2) + "\n", encoding="utf-8")
        print(f"Ziel-Player initialisiert: {queue_id}")
        return 0
    if previous == queue_id:
        return 0

    # If the newly configured target is already playing, the user has manually
    # moved playback there. Adopt that live queue as authoritative and do not
    # replace/restart it or stop the previously configured player.
    target_state = client.queue(queue_id)
    if str(target_state.get("state") or "").casefold() == "playing":
        state_path.write_text(json.dumps({"queue_id": queue_id}, indent=2) + "\n", encoding="utf-8")
        print(
            f"Ziel-Player übernommen: {previous} -> {queue_id} | "
            "Ziel spielt bereits, laufende Wiedergabe/Queue unverändert"
        )
        return 0

    old_items = client.queue_items(previous)
    old_state = client.queue(previous)
    idx = old_state.get("current_index")
    if not isinstance(idx, int) or isinstance(idx, bool):
        raise MAClientError("Alte Music-Assistant-Queue enthält keinen gültigen current_index")
    start = max(0, idx)
    remaining_uris = [uri for item in old_items[start:] if (uri := queue_uri(item))]
    if not remaining_uris:
        raise MAClientError("Alte Music-Assistant-Queue enthält keine übertragbaren aktuellen/kommenden Titel")

    # REPLACE is intentional: it makes the target queue an exact continuation
    # of the old queue and starts playback at the first transferred item.
    client.replace_queue_and_play(queue_id, remaining_uris)

    # Stop the old player only after the new queue/play command was accepted.
    # If stopping the old player fails, do not lose the successful target switch.
    try:
        client.stop_queue(previous)
    except MAClientError as exc:
        print(f"WARN: Neuer Ziel-Player läuft, alter Player konnte nicht gestoppt werden: {exc}")

    state_path.write_text(json.dumps({"queue_id": queue_id}, indent=2) + "\n", encoding="utf-8")
    print(
        f"Ziel-Player gewechselt: {previous} -> {queue_id} | "
        f"{len(remaining_uris)} Queue-Titel übertragen | Wiedergabe gestartet"
    )
    return len(remaining_uris)


def remaining_queue_items(items: list[dict[str, Any]], queue: dict[str, Any]) -> int:
    """Count current + upcoming items, excluding already played queue entries."""
    if not items:
        return 0
    current_index = queue.get("current_index")
    if not isinstance(current_index, int) or isinstance(current_index, bool):
        raise MAClientError("Music Assistant Queue-State enthält keinen gültigen current_index")
    if current_index < 0:
        return len(items)
    if current_index >= len(items):
        return 0
    return len(items) - current_index


def plan_refill(client: MAClient, queue_id: str, min_size: int, target_size: int,
                max_hours: int, search_limit: int, cooldown_hours: float,
                state: StateStore | None = None,
                cache: MatchCache | None = None,
                blacklist: Blacklist | None = None,
                now: datetime | None = None,
                config: AppConfig | None = None) -> tuple[list[dict[str, Any]], list[PlannedItem]]:
    config = config or load_config()
    if min_size < 0:
        raise ValueError("min_size darf nicht negativ sein")
    if target_size < 1:
        raise ValueError("target_size muss mindestens 1 sein")
    if min_size > target_size:
        raise ValueError("min_size darf nicht größer als target_size sein")
    if cooldown_hours < 0:
        raise ValueError("cooldown_hours darf nicht negativ sein")

    existing = client.queue_items(queue_id)
    queue = client.queue(queue_id)
    current = remaining_queue_items(existing, queue)
    # Refill only after falling *below* the minimum. At exactly min_size we wait.
    if current >= min_size:
        return existing, []
    missing = target_size - current

    existing_uris = {uri for item in existing if (uri := queue_uri(item))}
    existing_keys = {key for item in existing if (key := queue_track_key(item))}

    # Start with a reasonably small recent window. If filtering (queue duplicates,
    # cooldown or failed/ambiguous TIDAL matches) leaves us short, progressively
    # enlarge the radio-history window instead of accepting an underfilled queue.
    source_target = max(target_size * config.source_target_multiplier,
                        missing * config.missing_target_multiplier)
    planned: list[PlannedItem] = []
    planned_uris: set[str] = set()
    planned_keys: set[tuple[str, str]] = set()
    evaluated_source_keys: set[tuple[str, str]] = set()
    source_counts: Counter[str] = Counter()
    rejected: Counter[str] = Counter()

    # Resolve station priority exactly once from the same AppConfig instance used
    # by this controller cycle. Passing the ordered list explicitly prevents the
    # collector from independently reloading/defaulting station configuration.
    senders = configured_senders(config)

    while len(planned) < missing:
        sources = collect_target_buffer(source_target, max_hours=max_hours, senders=senders)
        # collect_target_buffer returns the newest N tracks in chronological order.
        # A larger request therefore adds older candidates at the front. Process
        # only candidates not evaluated in an earlier round.
        new_sources = [t for t in sources if source_track_key(t) not in evaluated_source_keys]
        if not new_sources:
            break

        for track in new_sources:
            if len(planned) >= missing:
                break
            skey = source_track_key(track)
            evaluated_source_keys.add(skey)
            source_counts[track.sender] += 1
            if skey in existing_keys or skey in planned_keys:
                rejected["queue_duplicate"] += 1
                continue
            if blacklist is not None and blacklist.blocks(track):
                rejected["blacklist"] += 1
                continue
            if state is not None and state.in_cooldown(track, cooldown_hours, now=now):
                rejected["cooldown"] += 1
                continue
            result = match_track(client, track, cache, limit=search_limit, config=config)
            match = result.match
            if not match.candidate:
                rejected["no_match"] += 1
                continue
            uri = match.candidate.uri
            if not uri or uri in existing_uris or uri in planned_uris:
                rejected["tidal_duplicate"] += 1
                continue
            planned.append(PlannedItem(track, uri, match.candidate.artist,
                                       match.candidate.title, match.score, match.candidate.album,
                                       match.candidate.version, match.candidate.duration))
            planned_uris.add(uri)
            planned_keys.add(skey)

        if len(planned) >= missing:
            break
        # If fewer tracks than requested exist in the configured history window,
        # increasing the request cannot reveal anything else.
        if len(sources) < source_target:
            break
        source_target *= config.source_expansion_factor

    if source_counts:
        print("Radio-Kandidaten: " + ", ".join(f"{name}={count}" for name, count in sorted(source_counts.items())))
    if rejected:
        labels = {
            "queue_duplicate": "Queue-Duplikat",
            "blacklist": "Blacklist",
            "cooldown": "Cooldown",
            "no_match": "kein TIDAL-Match",
            "tidal_duplicate": "TIDAL-Duplikat",
        }
        print("Ausgefiltert: " + ", ".join(f"{labels[key]}={rejected[key]}" for key in labels if rejected[key]))

    # Progressive expansion discovers older candidates after newer ones. Restore
    # radio chronology before appending the batch to Music Assistant.
    planned.sort(key=lambda p: p.source.timestamp)
    return existing, planned


def make_play_events(queue_id: str, planned: list[PlannedItem],
                     queued_at: datetime | None = None) -> list[PlayEvent]:
    queued_at = queued_at or datetime.now(timezone.utc)
    if queued_at.tzinfo is None:
        raise ValueError("queued_at muss timezone-aware sein")
    stamp = queued_at.astimezone(timezone.utc).isoformat()
    return [PlayEvent(
        queued_at=stamp,
        queue_id=queue_id,
        sender=p.source.sender,
        radio_timestamp=p.source.timestamp.isoformat(),
        artist=p.source.artist,
        title=p.source.title,
        radio_duration=p.source.duration,
        tidal_uri=p.uri,
        matched_artist=p.matched_artist,
        matched_title=p.matched_title,
        match_score=p.score,
        matched_album=p.matched_album, matched_version=p.matched_version,
        matched_duration=p.matched_duration,
    ) for p in planned]


def main() -> int:
    config = load_config()
    p = argparse.ArgumentParser(description="Keep a Music Assistant queue filled from BR/TIDAL")
    data_dir = Path(os.environ.get("DATA_DIR", ".")).expanduser()
    p.add_argument("--min", dest="min_size", type=int, default=config.queue_min,
                   help="refill only below this queue size (default from config.ini)")
    p.add_argument("--target", type=int, default=config.queue_target, help="refill target (default from config.ini)")
    p.add_argument("--cooldown-hours", type=float, default=config.cooldown_hours,
                   help="temporary track repeat lockout (default from config.ini; 0 disables)")
    p.add_argument("--max-hours", type=int, default=config.max_history_hours, help="BR history searched per station")
    p.add_argument("--limit", type=int, default=config.tidal_search_limit, help="TIDAL candidates per BR track")
    p.add_argument("--cache", default=str(data_dir / "matches.sqlite3"),
                   help="SQLite match audit/cache (default: DATA_DIR/matches.sqlite3)")
    p.add_argument("--state", default=str(data_dir / "radio_state.sqlite3"),
                   help="persistent playout state (default: DATA_DIR/radio_state.sqlite3)")
    p.add_argument("--playlog", default=str(data_dir / "playlog.json"),
                   help="JSON playout history (default: DATA_DIR/playlog.json)")
    p.add_argument("--blacklist", default=str(data_dir / "blacklist.txt"),
                   help="artist/track blacklist (default: DATA_DIR/blacklist.txt)")
    p.add_argument("--apply", action="store_true", help="append tracks and persist playout state")
    args = p.parse_args()

    queue_id = active_queue_id(config)

    client = MAClient.from_env()
    sync_queue_target(client, queue_id, data_dir / "active_queue.json")
    cache = MatchCache(Path(args.cache))
    state = StateStore(Path(args.state))
    blacklist = Blacklist.load(args.blacklist)
    try:
        active = [station for station in config.stations if station.enabled]
        print(f"Config: {len(active)} Sender aktiv")
        for priority in sorted({station.priority for station in active}):
            names = ", ".join(station.name for station in active if station.priority == priority)
            print(f"Priority {priority}: {names}")

        existing, planned = plan_refill(
            client, queue_id, args.min_size, args.target, args.max_hours,
            args.limit, args.cooldown_hours, state, cache, blacklist,
            config=config,
        )
        queue = client.queue(queue_id)
        current = remaining_queue_items(existing, queue)
        total = len(existing)
        played = max(0, total - current)
        print(f"Queue: {queue_id}")
        print(f"Verbleibend: {current} Titel | Bereits gespielt: {played} | Queue gesamt: {total}")
        print(f"Minimum: {args.min_size} | Ziel: {args.target} | Geplant: {len(planned)}")
        if current >= args.min_size:
            print("Mindestpuffer noch erreicht; kein Nachfüllen erforderlich.")
            return 0

        for i, item in enumerate(planned, 1):
            dur = f"~{item.source.duration}s" if item.source.duration is not None else "?s"
            print(f"{i:2d}. {item.source.artist} | {item.source.title} | Radio {dur} | Match {item.score:.3f}")
            print(f"    -> {item.matched_artist} | {item.matched_title} | {item.uri}")

        if not planned:
            print("Keine geeigneten Titel zum Nachfüllen gefunden.")
            return 0
        if not args.apply:
            print("\nDRY RUN: Nichts an Music Assistant gesendet; State und Playlog bleiben unverändert.")
            return 0

        # Persist only after MA accepted the batch. A failed queue write therefore
        # never consumes cooldown entries.
        client.add_to_queue(queue_id, [item.uri for item in planned])
        events = make_play_events(queue_id, planned)
        for event in events:
            state.record(event)
        append_json_log(args.playlog, events)
        print(f"\nAPPLY: {len(planned)} Titel angehängt und in State + JSON-Playlog protokolliert.")
        return 0
    finally:
        state.close()
        cache.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (MAClientError, OSError, ValueError) as exc:
        raise SystemExit(f"Fehler: {exc}")
