#!/usr/bin/env python3
"""Create/update a provider playlist in Music Assistant from a radio-tidal playlog."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ma_client import MAClient, MAClientError


def load_playlog(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Playlog muss eine JSON-Liste enthalten")
    return [item for item in data if isinstance(item, dict)]


def unique_tidal_uris(entries: list[dict[str, Any]]) -> list[str]:
    """Return playlog TIDAL URIs once each, preserving first-played order."""
    result: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        uri = entry.get("tidal_uri")
        if not isinstance(uri, str) or not uri or uri in seen:
            continue
        seen.add(uri)
        result.append(uri)
    return result


def provider_instance_from_uris(uris: list[str]) -> str:
    """Infer the MA TIDAL provider instance from e.g. tidal--abc://track/123."""
    instances = {uri.split("://", 1)[0] for uri in uris if "://" in uri}
    tidal_instances = {instance for instance in instances if instance == "tidal" or instance.startswith("tidal--")}
    if not tidal_instances:
        raise ValueError("Playlog enthält keine TIDAL-URI mit Provider-Instanz")
    if len(tidal_instances) != 1:
        raise ValueError(f"Mehrere TIDAL-Provider-Instanzen im Playlog: {sorted(tidal_instances)}")
    return next(iter(tidal_instances))


def playlist_provider_mapping(playlist: dict[str, Any], provider_instance: str) -> dict[str, Any] | None:
    for mapping in playlist.get("provider_mappings") or []:
        if not isinstance(mapping, dict):
            continue
        if mapping.get("provider_instance") == provider_instance:
            return mapping
    return None


def find_provider_playlist(playlists: list[dict[str, Any]], name: str,
                           provider_instance: str) -> dict[str, Any] | None:
    matches = [
        p for p in playlists
        if isinstance(p, dict)
        and str(p.get("name") or "").casefold() == name.casefold()
        and playlist_provider_mapping(p, provider_instance) is not None
    ]
    if len(matches) > 1:
        raise MAClientError(f"Mehrere TIDAL-Playlists mit dem Namen {name!r} gefunden")
    return matches[0] if matches else None


def track_provider_uris(track: dict[str, Any], provider_instance: str) -> set[str]:
    """Collect canonical provider URIs represented by an MA playlist track."""
    result: set[str] = set()
    uri = track.get("uri")
    if isinstance(uri, str) and uri:
        result.add(uri)
    for mapping in track.get("provider_mappings") or []:
        if not isinstance(mapping, dict) or mapping.get("provider_instance") != provider_instance:
            continue
        item_id = mapping.get("item_id")
        if item_id is not None:
            result.add(f"{provider_instance}://track/{item_id}")
    return result


def sync_playlist(client: MAClient, playlist_name: str, playlog_file: str | Path,
                  dry_run: bool = False) -> dict[str, int | str | bool]:
    entries = load_playlog(playlog_file)
    uris = unique_tidal_uris(entries)
    if not uris:
        raise ValueError("Keine verwendbaren tidal_uri-Einträge im Playlog gefunden")
    provider_instance = provider_instance_from_uris(uris)

    playlists = client.library_playlists(search=playlist_name)
    playlist = find_provider_playlist(playlists, playlist_name, provider_instance)
    created = False

    if playlist is None:
        existing: set[str] = set()
        db_playlist_id: str | int | None = None
        if not dry_run:
            playlist = client.create_playlist(playlist_name, provider_instance)
            created = True
            db_playlist_id = playlist.get("item_id")
            if db_playlist_id is None:
                raise MAClientError("Neu erstellte Playlist enthält keine Library-ID")
    else:
        db_playlist_id = playlist.get("item_id")
        if db_playlist_id is None:
            raise MAClientError("Playlist enthält keine Library-ID")
        tracks = client.playlist_tracks(str(db_playlist_id), "library")
        existing = set()
        for track in tracks:
            existing.update(track_provider_uris(track, provider_instance))

    to_add = [uri for uri in uris if uri not in existing]
    if not dry_run and to_add:
        assert db_playlist_id is not None
        client.add_playlist_tracks(db_playlist_id, to_add)

    return {
        "playlog_entries": len(entries),
        "unique_uris": len(uris),
        "already_present": len(uris) - len(to_add),
        "added": len(to_add),
        "created": created,
        "provider_instance": provider_instance,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Erstellt/aktualisiert eine TIDAL-Playlist aus einem radio-tidal playlog.json."
    )
    parser.add_argument("playlist_name", help="Name der TIDAL-Wiedergabeliste")
    parser.add_argument("json_file", help="Pfad zur playlog.json")
    parser.add_argument("--dry-run", action="store_true", help="Nur prüfen, nichts bei TIDAL ändern")
    args = parser.parse_args()

    try:
        result = sync_playlist(MAClient.from_env(), args.playlist_name, args.json_file, args.dry_run)
    except (OSError, json.JSONDecodeError, ValueError, MAClientError) as exc:
        parser.error(str(exc))

    mode = "DRY RUN" if args.dry_run else "APPLY"
    print(f"Playlist: {args.playlist_name} | {mode}")
    print(f"Playlog: {result['playlog_entries']} Einträge | {result['unique_uris']} eindeutige TIDAL-Titel")
    print(f"Bereits vorhanden: {result['already_present']} | Hinzugefügt: {result['added']}")
    print(f"TIDAL Provider: {result['provider_instance']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
