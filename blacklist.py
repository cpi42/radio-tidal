#!/usr/bin/env python3
"""Human-editable artist/track blacklist for the radio queue controller."""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
from pathlib import Path

from radio_playlist import Track
from tidal_matcher import canon


@dataclass(frozen=True)
class Blacklist:
    artists: frozenset[str]
    tracks: frozenset[tuple[str, str]]

    patterns: tuple[tuple[str, str], ...] = ()

    @classmethod
    def load(cls, path: str | Path) -> "Blacklist":
        path = Path(path)
        if not path.exists():
            return cls(frozenset(), frozenset())

        artists: set[str] = set()
        tracks: set[tuple[str, str]] = set()
        patterns = []
        for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "|" in line:
                artist, title = (part.strip() for part in line.split("|", 1))
                if not artist or not title:
                    raise ValueError(f"Ungültiger Blacklist-Eintrag in {path}:{lineno}: {raw!r}")
                if "*" in artist or "*" in title:
                    def pattern(value):
                        return "*".join(canon(part) for part in value.split("*"))
                    patterns.append((pattern(artist), pattern(title)))
                    continue
                tracks.add((canon(artist), canon(title)))
            else:
                artists.add(canon(line))
        return cls(frozenset(artists), frozenset(tracks), tuple(patterns))

    def blocks(self, track: Track) -> bool:
        artist = canon(track.artist)
        title = canon(track.title)
        return (artist in self.artists or (artist, title) in self.tracks
                or any(fnmatch.fnmatchcase(artist, a) and fnmatch.fnmatchcase(title, t)
                       for a, t in self.patterns))
