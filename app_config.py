"""Central non-secret runtime configuration for radio-tidal."""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PlayerConfig:
    key: str
    name: str
    queue_id: str
    enabled: bool


@dataclass(frozen=True)
class StationConfig:
    key: str
    name: str
    url: str
    adapter_type: str
    enabled: bool
    priority: int


@dataclass(frozen=True)
class AppConfig:
    queue_min: int = 5
    queue_target: int = 10
    queue_check_interval_seconds: float = 60.0
    cooldown_hours: float = 168.0
    max_history_hours: int = 24
    tidal_search_limit: int = 15
    source_target_multiplier: int = 3
    missing_target_multiplier: int = 4
    source_expansion_factor: int = 2
    match_threshold: float = 0.88
    ambiguity_gap: float = 0.04
    title_weight: float = 0.62
    artist_weight: float = 0.38
    semantic_weight: float = 0.88
    duration_weight: float = 0.12
    alternate_version_penalty: float = 0.12
    duration_full_score_seconds: int = 45
    duration_zero_score_seconds: int = 180
    inferred_duration_min_seconds: int = 90
    inferred_duration_max_seconds: int = 480
    radio_http_timeout_seconds: float = 15.0
    ma_http_timeout_seconds: float = 10.0
    players: tuple[PlayerConfig, ...] = ()
    stations: tuple[StationConfig, ...] = ()


def _get(parser, section, option, cast, default):
    if not parser.has_option(section, option):
        return default
    try:
        return cast(parser.get(section, option))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Ungültiger Konfigurationswert [{section}] {option}") from exc


def _get_bool(parser, section, option, default):
    if not parser.has_option(section, option):
        return default
    try:
        return parser.getboolean(section, option)
    except ValueError as exc:
        raise ValueError(f"Ungültiger Konfigurationswert [{section}] {option}") from exc



def _load_players(parser: configparser.ConfigParser) -> tuple[PlayerConfig, ...]:
    players = []
    for section in parser.sections():
        if not section.casefold().startswith("player:"):
            continue
        key = section.split(":", 1)[1].strip()
        name = parser.get(section, "name", fallback=key).strip()
        queue_id = parser.get(section, "queue_id", fallback="").strip()
        enabled = _get_bool(parser, section, "enabled", False)
        if not key or not name or not queue_id:
            raise ValueError(f"[{section}] key/name/queue_id dürfen nicht leer sein")
        players.append(PlayerConfig(key, name, queue_id, enabled))
    enabled_players = [player for player in players if player.enabled]
    if players and len(enabled_players) != 1:
        raise ValueError("Genau ein [player:*] muss enabled = true sein")
    return tuple(players)

def _load_stations(parser: configparser.ConfigParser) -> tuple[StationConfig, ...]:
    stations = []
    for section in parser.sections():
        if not section.casefold().startswith("station:"):
            continue
        key = section.split(":", 1)[1].strip()
        name = parser.get(section, "name", fallback=key).strip()
        url = parser.get(section, "url", fallback="").strip().rstrip("/")
        # "parser" is accepted temporarily for backward compatibility; new configs use "adapter".
        adapter_type = parser.get(section, "adapter", fallback=parser.get(section, "parser", fallback="br_playlist")).strip().casefold()
        enabled = _get_bool(parser, section, "enabled", True)
        priority = _get(parser, section, "priority", int, 100)
        if not key or not name or not url:
            raise ValueError(f"[{section}] key/name/url dürfen nicht leer sein")
        if priority < 1:
            raise ValueError(f"[{section}] priority muss >= 1 sein")
        stations.append(StationConfig(key, name, url, adapter_type, enabled, priority))
    return tuple(sorted(stations, key=lambda station: (station.priority, station.name.casefold())))


def load_config(path: str | Path | None = None) -> AppConfig:
    path = Path(path or os.environ.get("CONFIG_FILE", "config.ini"))
    parser = configparser.ConfigParser()
    if path.exists():
        parser.read(path, encoding="utf-8")

    d = AppConfig()
    cfg = AppConfig(
        queue_min=_get(parser,"queue","minimum",int,d.queue_min),
        queue_target=_get(parser,"queue","target",int,d.queue_target),
        queue_check_interval_seconds=_get(parser,"queue","check_interval_seconds",float,d.queue_check_interval_seconds),
        cooldown_hours=_get(parser,"queue","cooldown_hours",float,d.cooldown_hours),
        max_history_hours=_get(parser,"radio","max_history_hours",int,d.max_history_hours),
        tidal_search_limit=_get(parser,"matching","tidal_search_limit",int,d.tidal_search_limit),
        source_target_multiplier=_get(parser,"refill","source_target_multiplier",int,d.source_target_multiplier),
        missing_target_multiplier=_get(parser,"refill","missing_target_multiplier",int,d.missing_target_multiplier),
        source_expansion_factor=_get(parser,"refill","source_expansion_factor",int,d.source_expansion_factor),
        match_threshold=_get(parser,"matching","threshold",float,d.match_threshold),
        ambiguity_gap=_get(parser,"matching","ambiguity_gap",float,d.ambiguity_gap),
        title_weight=_get(parser,"matching","title_weight",float,d.title_weight),
        artist_weight=_get(parser,"matching","artist_weight",float,d.artist_weight),
        semantic_weight=_get(parser,"matching","semantic_weight",float,d.semantic_weight),
        duration_weight=_get(parser,"matching","duration_weight",float,d.duration_weight),
        alternate_version_penalty=_get(parser,"matching","alternate_version_penalty",float,d.alternate_version_penalty),
        duration_full_score_seconds=_get(parser,"matching","duration_full_score_seconds",int,d.duration_full_score_seconds),
        duration_zero_score_seconds=_get(parser,"matching","duration_zero_score_seconds",int,d.duration_zero_score_seconds),
        inferred_duration_min_seconds=_get(parser,"radio","inferred_duration_min_seconds",int,d.inferred_duration_min_seconds),
        inferred_duration_max_seconds=_get(parser,"radio","inferred_duration_max_seconds",int,d.inferred_duration_max_seconds),
        radio_http_timeout_seconds=_get(parser,"radio","http_timeout_seconds",float,d.radio_http_timeout_seconds),
        ma_http_timeout_seconds=_get(parser,"music_assistant","http_timeout_seconds",float,d.ma_http_timeout_seconds),
        players=_load_players(parser),
        stations=_load_stations(parser),
    )
    if cfg.queue_min < 0 or cfg.queue_target < 1 or cfg.queue_min > cfg.queue_target:
        raise ValueError("[queue] minimum/target sind inkonsistent")
    if cfg.queue_check_interval_seconds <= 0:
        raise ValueError("[queue] check_interval_seconds muss größer als 0 sein")
    if cfg.cooldown_hours < 0 or cfg.max_history_hours < 1 or cfg.tidal_search_limit < 1:
        raise ValueError("Cooldown/History/Search-Limit außerhalb des gültigen Bereichs")
    if cfg.source_target_multiplier < 1 or cfg.missing_target_multiplier < 1 or cfg.source_expansion_factor < 2:
        raise ValueError("[refill] Multiplikatoren sind ungültig")
    if not 0 <= cfg.match_threshold <= 1 or not 0 <= cfg.ambiguity_gap <= 1:
        raise ValueError("Matching threshold/ambiguity_gap müssen zwischen 0 und 1 liegen")
    if abs((cfg.title_weight + cfg.artist_weight) - 1.0) > 1e-9:
        raise ValueError("title_weight + artist_weight muss 1.0 ergeben")
    if abs((cfg.semantic_weight + cfg.duration_weight) - 1.0) > 1e-9:
        raise ValueError("semantic_weight + duration_weight muss 1.0 ergeben")
    if cfg.duration_full_score_seconds < 0 or cfg.duration_zero_score_seconds <= cfg.duration_full_score_seconds:
        raise ValueError("Duration-Grenzen sind inkonsistent")
    if cfg.inferred_duration_min_seconds < 0 or cfg.inferred_duration_max_seconds <= cfg.inferred_duration_min_seconds:
        raise ValueError("Radio-Duration-Grenzen sind inkonsistent")
    if cfg.radio_http_timeout_seconds <= 0 or cfg.ma_http_timeout_seconds <= 0:
        raise ValueError("HTTP-Timeouts müssen größer als 0 sein")
    return cfg
