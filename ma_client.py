#!/usr/bin/env python3
"""Minimal Music Assistant HTTP client for TIDAL track search."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from tidal_matcher import Candidate
from app_config import load_config


class MAClientError(RuntimeError):
    """Raised when Music Assistant cannot satisfy a request."""


@dataclass(frozen=True)
class MAClient:
    base_url: str
    token: str
    provider: str = "tidal"
    timeout: float = field(default_factory=lambda: load_config().ma_http_timeout_seconds)

    @classmethod
    def from_env(cls) -> "MAClient":
        base_url = os.environ.get("MA_URL", "http://127.0.0.1:8095")
        token = os.environ.get("MA_TOKEN", "")
        if not token:
            raise MAClientError("MA_TOKEN ist nicht gesetzt")
        config = load_config()
        return cls(base_url=base_url, token=token,
                   provider=os.environ.get("MA_PROVIDER", "tidal"),
                   timeout=config.ma_http_timeout_seconds)

    @property
    def api_url(self) -> str:
        return self.base_url.rstrip("/") + "/api"

    def _command(self, command: str, args: dict[str, Any] | None = None) -> Any:
        payload: dict[str, Any] = {"command": command}
        if args:
            payload["args"] = args
        body = json.dumps(payload).encode("utf-8")
        req = Request(
            self.api_url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urlopen(req, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise MAClientError(f"Music Assistant HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise MAClientError(f"Music Assistant nicht erreichbar: {exc.reason}") from exc
        except TimeoutError as exc:
            raise MAClientError("Music Assistant Anfrage hat das Zeitlimit überschritten") from exc
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise MAClientError("Music Assistant lieferte kein gültiges JSON") from exc

    def search_tracks(self, artist: str, title: str, limit: int | None = None) -> list[Candidate]:
        if limit is None:
            limit = load_config().tidal_search_limit
        if limit < 1:
            raise ValueError("limit muss mindestens 1 sein")
        result = self._command(
            "music/search",
            {
                "search_query": f"{artist} {title}",
                "media_types": ["track"],
                "limit": limit,
                "providers": [self.provider],
            },
        )
        if not isinstance(result, dict):
            raise MAClientError("Unerwartetes Music-Assistant-Antwortformat")
        tracks = result.get("tracks", [])
        if not isinstance(tracks, list):
            raise MAClientError("Music-Assistant-Antwort enthält keine gültige Trackliste")
        return [candidate_from_ma_track(track) for track in tracks if isinstance(track, dict)]

    def library_playlists(self, search: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        """Return Music Assistant library playlists, optionally filtered by search text."""
        args: dict[str, Any] = {"limit": limit, "offset": 0}
        if search:
            args["search"] = search
        result = self._command("music/playlists/library_items", args)
        if not isinstance(result, list):
            raise MAClientError("Unerwartetes Playlist-Antwortformat")
        return [item for item in result if isinstance(item, dict)]

    def create_playlist(self, name: str, provider_instance_or_domain: str) -> dict[str, Any]:
        """Create a playlist on the selected MA music provider (e.g. TIDAL)."""
        if not name.strip():
            raise ValueError("Playlist-Name darf nicht leer sein")
        result = self._command(
            "music/playlists/create_playlist",
            {"name": name, "provider_instance_or_domain": provider_instance_or_domain},
        )
        if not isinstance(result, dict):
            raise MAClientError("Unerwartete Antwort beim Erstellen der Playlist")
        return result

    def playlist_tracks(self, item_id: str, provider_instance_id_or_domain: str = "library") -> list[dict[str, Any]]:
        """Return all tracks currently represented by an MA playlist."""
        result = self._command(
            "music/playlists/playlist_tracks",
            {"item_id": item_id, "provider_instance_id_or_domain": provider_instance_id_or_domain},
        )
        if not isinstance(result, list):
            raise MAClientError("Unerwartetes Playlist-Track-Antwortformat")
        return [item for item in result if isinstance(item, dict)]

    def add_playlist_tracks(self, db_playlist_id: str | int, uris: list[str]) -> Any:
        """Add provider track URIs to a Music Assistant library playlist."""
        clean = [uri for uri in uris if isinstance(uri, str) and uri]
        if not clean:
            return None
        return self._command(
            "music/playlists/add_playlist_tracks",
            {"db_playlist_id": db_playlist_id, "uris": clean},
        )

    def players(self) -> list[dict[str, Any]]:
        result = self._command("players/all")
        if not isinstance(result, list):
            raise MAClientError("Unerwartetes Player-Antwortformat")
        return [p for p in result if isinstance(p, dict)]

    def queue(self, queue_id: str) -> dict[str, Any]:
        """Return queue state, including current_index/current_item."""
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        result = self._command("player_queues/get", {"queue_id": queue_id})
        if not isinstance(result, dict):
            raise MAClientError("Unerwartetes Queue-State-Antwortformat")
        return result

    def queue_items(self, queue_id: str, limit: int | None = None,
                    offset: int | None = None) -> list[dict[str, Any]]:
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        args: dict[str, Any] = {"queue_id": queue_id}
        if limit is not None:
            if limit < 1:
                raise ValueError("limit muss mindestens 1 sein")
            args["limit"] = limit
        if offset is not None:
            if offset < 0:
                raise ValueError("offset darf nicht negativ sein")
            args["offset"] = offset
        result = self._command("player_queues/items", args)
        if not isinstance(result, list):
            raise MAClientError("Unerwartetes Queue-Antwortformat")
        return [item for item in result if isinstance(item, dict)]

    def add_to_queue(self, queue_id: str, media: str | list[str]) -> Any:
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        if isinstance(media, str):
            uris = [media] if media else []
        else:
            uris = [uri for uri in media if isinstance(uri, str) and uri]
        if not uris:
            raise ValueError("media muss mindestens eine URI enthalten")
        # Preserve the caller's scalar/list form: MA accepts both.
        media_arg: str | list[str] = uris[0] if isinstance(media, str) else uris
        return self._command(
            "player_queues/play_media",
            {"queue_id": queue_id, "media": media_arg, "option": "add"},
        )

    def replace_queue_and_play(self, queue_id: str, media: str | list[str]) -> Any:
        """Replace a MA queue with media and start playback at the first item."""
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        if isinstance(media, str):
            uris = [media] if media else []
        else:
            uris = [uri for uri in media if isinstance(uri, str) and uri]
        if not uris:
            raise ValueError("media muss mindestens eine URI enthalten")
        media_arg: str | list[str] = uris[0] if isinstance(media, str) else uris
        return self._command(
            "player_queues/play_media",
            {"queue_id": queue_id, "media": media_arg, "option": "replace"},
        )

    def play_queue(self, queue_id: str) -> Any:
        """Resume/start playback of the current MA queue."""
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        return self._command("player_queues/play", {"queue_id": queue_id})

    def stop_queue(self, queue_id: str) -> Any:
        """Stop playback of a MA queue without deleting its items."""
        if not queue_id:
            raise ValueError("queue_id darf nicht leer sein")
        return self._command("player_queues/stop", {"queue_id": queue_id})



def candidate_from_ma_track(track: dict[str, Any]) -> Candidate:
    artists = track.get("artists") or []
    artist_names = [a.get("name", "") for a in artists if isinstance(a, dict) and a.get("name")]
    title = str(track.get("name") or "")
    version = str(track.get("version") or "").strip()
    album = track.get("album") or {}
    return Candidate(
        uri=str(track.get("uri") or ""),
        title=title,
        artist=" & ".join(artist_names),
        duration=track.get("duration") if isinstance(track.get("duration"), int) else None,
        album=str(album.get("name")) if isinstance(album, dict) and album.get("name") else None,
        version=version,
    )
