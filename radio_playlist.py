#!/usr/bin/env python3
"""Collect and buffer radio playlists through station-specific adapters."""
from __future__ import annotations
import argparse, json, re, sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from app_config import load_config

TZ = ZoneInfo("Europe/Berlin")
USER_AGENT = "Mozilla/5.0 (compatible; RadioPlaylistCollector/0.4)"

@dataclass(frozen=True)
class Track:
    sender: str
    timestamp: datetime
    title: str
    artist: str
    duration: int | None = None
    @property
    def key(self) -> tuple[str, datetime, str, str]:
        return (self.sender.casefold(), self.timestamp, normalize(self.artist), normalize(self.title))

def normalize(value: str) -> str:
    return " ".join(value.casefold().split())

class PlaylistTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True); self._depth=0; self._target_depth=None; self.text=[]
    def handle_starttag(self, tag, attrs):
        self._depth += 1
        classes = dict(attrs).get("class") or ""
        if self._target_depth is None and "plContainer" in classes.split(): self._target_depth=self._depth
    def handle_endtag(self, tag):
        if self._target_depth == self._depth: self._target_depth=None
        self._depth -= 1
    def handle_data(self, data):
        if self._target_depth is not None:
            value=" ".join(data.split())
            if value: self.text.append(value)

def parse_playlist_html(html: str, sender: str, hour: datetime) -> list[Track]:
    parser=PlaylistTextParser(); parser.feed(html); return parse_playlist_text(parser.text,sender,hour)

def parse_playlist_text(values: Iterable[str], sender: str, hour: datetime) -> list[Track]:
    lines=[v.strip() for v in values if v.strip()]; tracks=[]; time_re=re.compile(r"^(\d{1,2}):(\d{2})$"); i=0
    while i < len(lines):
        m=time_re.fullmatch(lines[i])
        if not m: i+=1; continue
        hh,mm=int(m.group(1)),int(m.group(2))
        if hh>23 or mm>59: i+=1; continue
        if i+2>=len(lines): break
        title,artist=lines[i+1],lines[i+2]
        if title.lower()!="noch keine daten":
            ts=hour.replace(hour=hh,minute=mm,second=0,microsecond=0); tracks.append(Track(sender,ts,title,artist))
        i+=3
    return _infer_durations(_unique_sorted(tracks))

def _unique_sorted(tracks: Iterable[Track]) -> list[Track]:
    unique={}
    for track in tracks: unique.setdefault(track.key, track)
    return sorted(unique.values(), key=lambda t:t.timestamp)

def _infer_durations(ordered: list[Track]) -> list[Track]:
    cfg=load_config(); estimated=[]
    for idx, track in enumerate(ordered):
        duration=track.duration
        if duration is None and idx+1 < len(ordered):
            gap=int((ordered[idx+1].timestamp-track.timestamp).total_seconds())
            if cfg.inferred_duration_min_seconds <= gap <= cfg.inferred_duration_max_seconds:
                duration=gap
        estimated.append(Track(track.sender,track.timestamp,track.title,track.artist,duration))
    return estimated

def _duration_seconds(value) -> int | None:
    if value is None: return None
    if isinstance(value, (int,float)): return max(0,int(value))
    parts=str(value).strip().split(":")
    try:
        nums=[int(p) for p in parts]
    except ValueError:
        return None
    if len(nums)==2: return nums[0]*60+nums[1]
    if len(nums)==3: return nums[0]*3600+nums[1]*60+nums[2]
    return None

def parse_energy_playlist_json(payload: str | bytes | dict, sender: str, requested_hour: datetime | None = None) -> list[Track]:
    """Convert ENERGY playlist API JSON to the common Track model."""
    if isinstance(payload, bytes): payload=payload.decode("utf-8",errors="replace")
    data=json.loads(payload) if isinstance(payload,str) else payload
    songs=((data or {}).get("playlist") or {}).get("songs") or []
    tracks=[]
    for song in songs:
        artist=str(song.get("artist") or "").strip(); title=str(song.get("title") or "").strip(); start=song.get("start")
        if not artist or not title or not start: continue
        try: ts=datetime.fromisoformat(str(start)).astimezone(TZ)
        except (ValueError,TypeError): continue
        # ENERGY responses are roughly one-hour windows and can overlap adjacent
        # hours. The collector asks for clock hours, so keep only that hour.
        if requested_hour is not None:
            req=requested_hour.astimezone(TZ) if requested_hour.tzinfo else requested_hour.replace(tzinfo=TZ)
            if ts.date()!=req.date() or ts.hour!=req.hour: continue
        tracks.append(Track(sender,ts,title,artist,_duration_seconds(song.get("duration"))))
    return _unique_sorted(tracks)


class PhonostarTextParser(HTMLParser):
    """Extract individual list-item text from phonostar playlist pages."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True); self._li_depth=0; self._parts=[]; self.items=[]
    def handle_starttag(self, tag, attrs):
        if tag.casefold()=="li":
            if self._li_depth==0: self._parts=[]
            self._li_depth+=1
    def handle_endtag(self, tag):
        if tag.casefold()=="li" and self._li_depth:
            self._li_depth-=1
            if self._li_depth==0:
                value=" ".join(" ".join(self._parts).split())
                if value: self.items.append(value)
    def handle_data(self, data):
        if self._li_depth: self._parts.append(data)

def parse_phonostar_playlist_html(html: str) -> list[tuple[int, int, str, str]]:
    """Return newest-to-oldest (hour, minute, artist, title) rows from one page."""
    parser=PhonostarTextParser(); parser.feed(html)
    row_re=re.compile(r"^(\d{1,2}):(\d{2})\s*Uhr\s*-\s*(.*?)\s+-\s+(.+)$",re.I)
    rows=[]
    for item in parser.items:
        m=row_re.match(item)
        if not m: continue
        hh,mm=int(m.group(1)),int(m.group(2)); artist=m.group(3).strip(); title=m.group(4).strip()
        if hh<=23 and mm<=59 and artist and title: rows.append((hh,mm,artist,title))
    return rows

class RadioAdapter:
    def __init__(self, sender: str, base_url: str): self.sender=sender; self.base_url=base_url.rstrip("/")
    def fetch_hour(self, when: datetime, timeout: float) -> list[Track]: raise NotImplementedError

class BRPlaylistAdapter(RadioAdapter):
    def url(self, when: datetime) -> str: return f"{self.base_url}/{when:%Y-%m-%d}/{when:%H}"
    def fetch_hour(self, when: datetime, timeout: float) -> list[Track]:
        req=Request(self.url(when),headers={"User-Agent":USER_AGENT,"Accept":"text/html,application/xhtml+xml"})
        with urlopen(req,timeout=timeout) as response:
            charset=response.headers.get_content_charset() or "utf-8"; html=response.read().decode(charset,errors="replace")
        return parse_playlist_html(html,self.sender,when)

class EnergyPlaylistAdapter(RadioAdapter):
    """Adapter for api.nrjnet.de/webradio/playlist/... endpoints."""
    def url(self, when: datetime, now: datetime | None = None) -> str:
        when_local=when.astimezone(TZ) if when.tzinfo else when.replace(tzinfo=TZ)
        now_local=now or datetime.now(TZ)
        day_offset=(now_local.date()-when_local.date()).days
        if day_offset < 0: raise ValueError("ENERGY kann keine zukünftige Playlist abrufen")
        return f"{self.base_url}?{urlencode({'day':day_offset,'hour':when_local.hour})}"
    def fetch_hour(self, when: datetime, timeout: float) -> list[Track]:
        req=Request(self.url(when),headers={"User-Agent":USER_AGENT,"Accept":"application/json"})
        with urlopen(req,timeout=timeout) as response: payload=response.read()
        return parse_energy_playlist_json(payload,self.sender,when)

class PhonostarPlaylistAdapter(RadioAdapter):
    """Adapter for phonostar 'zuletzt gespielte Titel' pages.

    phonostar exposes a newest-to-oldest paginated history without explicit dates.
    Dates are reconstructed by detecting midnight rollovers while walking pages.
    """
    def __init__(self, sender: str, base_url: str):
        super().__init__(sender,base_url); self._hour_cache={}; self._loaded=False
    def url(self, page: int = 1) -> str:
        return self.base_url if page<=1 else f"{self.base_url}?{urlencode({'page':page})}"
    def _load_history(self, timeout: float, now: datetime, max_pages: int = 40) -> None:
        if self._loaded: return
        current_date=now.astimezone(TZ).date() if now.tzinfo else now.replace(tzinfo=TZ).date()
        previous_minutes=None
        seen=set()
        for page in range(1,max_pages+1):
            req=Request(self.url(page),headers={"User-Agent":USER_AGENT,"Accept":"text/html,application/xhtml+xml"})
            with urlopen(req,timeout=timeout) as response:
                charset=response.headers.get_content_charset() or "utf-8"; html=response.read().decode(charset,errors="replace")
            rows=parse_phonostar_playlist_html(html)
            if not rows: break
            new_rows=0
            for hh,mm,artist,title in rows:
                minutes=hh*60+mm
                # Traversal is newest -> oldest. A jump from e.g. 06:10 to 20:15
                # therefore crosses midnight into the previous calendar day.
                if previous_minutes is not None and minutes > previous_minutes:
                    current_date-=timedelta(days=1)
                previous_minutes=minutes
                ts=datetime(current_date.year,current_date.month,current_date.day,hh,mm,tzinfo=TZ)
                key=(ts,normalize(artist),normalize(title))
                if key in seen: continue
                seen.add(key); new_rows+=1
                hour_key=ts.replace(minute=0,second=0,microsecond=0)
                self._hour_cache.setdefault(hour_key,[]).append(Track(self.sender,ts,title,artist))
            if new_rows==0: break
        for key,tracks in list(self._hour_cache.items()): self._hour_cache[key]=_infer_durations(_unique_sorted(tracks))
        self._loaded=True
    def fetch_hour(self, when: datetime, timeout: float) -> list[Track]:
        when_local=when.astimezone(TZ) if when.tzinfo else when.replace(tzinfo=TZ)
        self._load_history(timeout,datetime.now(TZ))
        return self._hour_cache.get(when_local.replace(minute=0,second=0,microsecond=0),[])

ADAPTERS = {
    "br_playlist": BRPlaylistAdapter,
    "energy_playlist": EnergyPlaylistAdapter,
    "phonostar_playlist": PhonostarPlaylistAdapter,
}

class Sender:
    """Compatibility facade used by the collector; fetching belongs to adapters."""
    def __init__(self, name, base_url, adapter_type="br_playlist", priority=100):
        self.name=name; self.base_url=base_url.rstrip("/"); self.adapter_type=adapter_type.casefold(); self.priority=priority
        try: adapter_cls=ADAPTERS[self.adapter_type]
        except KeyError as exc: raise ValueError(f"Unbekannter Adapter-Typ: {adapter_type}") from exc
        self.adapter=adapter_cls(name,self.base_url)
    def url(self,when):
        if not hasattr(self.adapter,"url"): raise AttributeError(f"Adapter {self.adapter_type} stellt keine URL-Vorschau bereit")
        return self.adapter.url(when)
    def fetch_hour(self,when,timeout=None):
        if timeout is None: timeout=load_config().radio_http_timeout_seconds
        return self.adapter.fetch_hour(when,timeout)

def configured_senders(config=None) -> list[Sender]:
    """Build enabled senders in the priority order resolved by AppConfig."""
    cfg = config or load_config()
    return [Sender(station.name, station.url, station.adapter_type, station.priority)
            for station in cfg.stations if station.enabled]

def dedupe_tracks(tracks: Iterable[Track]) -> list[Track]:
    return _infer_durations(_unique_sorted(tracks))

def collect_target_buffer(target_tracks: int, max_hours: int|None=None, senders=None, now: datetime|None=None) -> list[Track]:
    """Fill from priority pools; equal priority means one shared chronological pool."""
    if target_tracks < 1:
        raise ValueError("target_tracks must be >= 1")
    if max_hours is None:
        max_hours = load_config().max_history_hours
    if senders is None:
        senders = configured_senders()
    if not senders:
        raise ValueError("Keine aktivierte Radiostation konfiguriert")
    if max_hours < 1:
        raise ValueError("max_hours must be >= 1")

    now = now or datetime.now(TZ)
    current = now.replace(minute=0, second=0, microsecond=0)
    result: list[Track] = []
    seen: set[tuple] = set()

    priorities = sorted({getattr(sender, "priority", 100) for sender in senders})
    for priority in priorities:
        pool: list[Track] = []
        pool_seen: set[tuple] = set()
        group = [s for s in senders if getattr(s, "priority", 100) == priority]

        for sender in group:
            for offset in range(max_hours):
                hour = current - timedelta(hours=offset)
                try:
                    fetched = sender.fetch_hour(hour)
                except Exception as exc:
                    print(f"WARN: {sender.name} {hour:%Y-%m-%d %H}: {exc}", file=sys.stderr)
                    continue
                for track in fetched:
                    if track.timestamp > now or track.key in seen or track.key in pool_seen:
                        continue
                    pool_seen.add(track.key)
                    pool.append(track)

        missing = target_tracks - len(result)
        if missing <= 0:
            break

        # Fair shared-pool selection: a source with slightly older timestamps
        # (for example an indirect playlist provider) must not be starved by a
        # source whose feed updates faster. Give every station an equal base
        # share when it has enough candidates, then fill unused/remainder slots
        # with the newest still-available tracks from the whole priority pool.
        by_sender: dict[str, list[Track]] = {sender.name: [] for sender in group}
        for track in pool:
            by_sender.setdefault(track.sender, []).append(track)
        for tracks in by_sender.values():
            tracks.sort(key=lambda t: t.timestamp)

        base_share = missing // len(group)
        chosen: list[Track] = []
        chosen_keys: set[tuple] = set()
        if base_share:
            for sender in group:
                sender_tracks = by_sender.get(sender.name, [])
                for track in sender_tracks[-base_share:]:
                    if track.key not in chosen_keys:
                        chosen.append(track)
                        chosen_keys.add(track.key)

        slots_left = missing - len(chosen)
        if slots_left > 0:
            remaining = [track for track in pool if track.key not in chosen_keys]
            chosen.extend(sorted(remaining, key=lambda t: t.timestamp)[-slots_left:])

        result.extend(chosen)
        seen.update(t.key for t in chosen)
        if len(result) >= target_tracks:
            break

    return sorted(result, key=lambda t: t.timestamp)

def save_buffer(tracks: list[Track], path: str|Path) -> None:
    payload=[{**asdict(t),"timestamp":t.timestamp.isoformat()} for t in tracks]
    Path(path).write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")

def main() -> int:
    cfg=load_config(); p=argparse.ArgumentParser(description="Build a buffered radio playlist")
    p.add_argument("--target",type=int,default=cfg.queue_target); p.add_argument("--max-hours",type=int,default=cfg.max_history_hours); p.add_argument("--json")
    args=p.parse_args(); tracks=collect_target_buffer(args.target,args.max_hours)
    for t in tracks: print(f"{t.timestamp:%Y-%m-%d %H:%M} | {t.sender:<16} | {t.artist} | {t.title}")
    if args.json: save_buffer(tracks,args.json)
    print(f"\n{len(tracks)}/{args.target} Titel im Puffer.",file=sys.stderr)
    return 0 if len(tracks)>=args.target else 2
if __name__=="__main__": raise SystemExit(main())
