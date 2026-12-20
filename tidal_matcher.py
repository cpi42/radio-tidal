#!/usr/bin/env python3
"""Deterministic TIDAL/MA track matching primitives with persistent SQLite cache."""
from __future__ import annotations
import re, sqlite3, unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable
from radio_playlist import Track
from app_config import AppConfig, load_config

# Match labels, not arbitrary words in titles like "Live and Let Die".
MIX = re.compile(r"\b(?:re[ -]?mix(?:es|ed)?|rmx|extended|club mix|dance mix|dub mix|dj mix|mashup|redux|12[ -]?inch)\b|\b12[\"″”]", re.I)
OTHER = re.compile(r"\b(?:live|acoustic|instrumental|karaoke|sped up|slowed)\b", re.I)
ALBUM_ALT = re.compile(r"\b(?:live at|live in|live from|in concert|karaoke|instrumentals?)\b|^live$|\(live\)", re.I)
STANDARD = re.compile(r"(?:radio edit|single (?:version|edit)|original (?:mix|version)|album version|(?:\d{4} )?remaster(?:ed)?(?: \d{4})?)", re.I)
SUFFIX = re.compile(r"\s*(?:\(|\[|\s[-–—]\s)([^()\[\]]+?)[])]?\s*$")

def split_label(title):
    m = SUFFIX.search(title)
    if m and (MIX.search(m[1]) or OTHER.search(m[1]) or STANDARD.fullmatch(canon(m[1]))):
        return title[:m.start()].strip(), m[1]
    return title, ""

FEAT_RE=re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$",re.I)
NON_ALNUM=re.compile(r"[^a-z0-9]+")

def canon(s:str)->str:
 s=unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().casefold(); s=FEAT_RE.sub('',s); return ' '.join(NON_ALNUM.sub(' ',s).split())

def ratio(a:str,b:str)->float: return SequenceMatcher(None,canon(a),canon(b)).ratio()

@dataclass(frozen=True)
class Candidate:
 uri:str; title:str; artist:str; duration:int|None=None; album:str|None=None; version:str=''
@dataclass(frozen=True)
class Match:
 candidate:Candidate|None; score:float; reason:str

def duration_score(source_seconds:int|None,candidate_seconds:int|None, config:AppConfig|None=None)->float|None:
    """Broad secondary evidence from the radio *airplay slot*, not track duration.

    The BR value is inferred from consecutive start times and may therefore be
    shortened by fades or enlarged by jingles/moderation.  Keep a generous
    plateau and only use large deviations as weak negative evidence.
    """
    if source_seconds is None or candidate_seconds is None: return None
    config=config or load_config()
    diff=abs(source_seconds-candidate_seconds)
    lo=config.duration_full_score_seconds; hi=config.duration_zero_score_seconds
    if diff <= lo: return 1.0
    if diff >= hi: return 0.0
    return 1.0-(diff-lo)/(hi-lo)

def version_risk(source: Track, c: Candidate) -> str:
    _, requested = split_label(source.title)
    _, suffix = split_label(c.title)
    labels = f"{c.version or ''} {suffix}".strip()
    if requested and MIX.search(requested) and not MIX.search(labels):
        return "missing_requested_mix"
    if MIX.search(labels) and not MIX.search(requested):
        return "alternate_mix"
    for marker in OTHER.findall(labels):
        if marker.casefold() not in requested.casefold():
            return "alternate_recording"
    album = c.album or ""
    if MIX.search(album) and not MIX.search(requested):
        return "mix_album"
    if ALBUM_ALT.search(album) and not OTHER.search(requested):
        return "alternate_album"
    if c.version and not STANDARD.fullmatch(canon(c.version)) and not requested:
        return "unknown_version"
    return ""

def score_candidate(source:Track,c:Candidate,config:AppConfig|None=None)->float:
    config=config or load_config()
    base, label = split_label(c.title)
    title=ratio(source.title,base if STANDARD.fullmatch(canon(label)) and not split_label(source.title)[1] else c.title); artist=ratio(source.artist,c.artist)
    semantic=config.title_weight*title+config.artist_weight*artist
    ds=duration_score(source.duration,c.duration,config)
    if ds is None:
        score=semantic
    else:
        # Airplay length is deliberately weak evidence. Artist/title/version
        # dominate; slot length only separates otherwise similar candidates.
        score=config.semantic_weight*semantic+config.duration_weight*ds
    if version_risk(source, c):
        score -= config.alternate_version_penalty
    return max(0.0,min(1.0,score))

def choose_match(source:Track,candidates:Iterable[Candidate],threshold:float|None=None,ambiguity_gap:float|None=None,config:AppConfig|None=None)->Match:
 config=config or load_config()
 threshold=config.match_threshold if threshold is None else threshold
 ambiguity_gap=config.ambiguity_gap if ambiguity_gap is None else ambiguity_gap
 # Explicit alternate recordings cannot win on slot duration alone.
 candidates = list(candidates)
 eligible = [c for c in candidates if version_risk(source,c) in ("", "unknown_version")]
 if candidates and not eligible: return Match(None,0.0,"alternate_only")
 ranked=sorted(((score_candidate(source,c,config),c) for c in eligible),key=lambda x:x[0],reverse=True)
 if not ranked: return Match(None,0.0,'no_candidates')
 best_score,best=ranked[0]
 if best_score<threshold: return Match(None,best_score,'below_threshold')
 if len(ranked)>1 and best_score-ranked[1][0]<ambiguity_gap: return Match(None,best_score,'ambiguous')
 return Match(best,best_score,'matched')

class MatchCache:
 def __init__(self,path:str|Path):
  path=Path(path); path.parent.mkdir(parents=True,exist_ok=True); self.db=sqlite3.connect(path); self.db.execute('CREATE TABLE IF NOT EXISTS matches (artist TEXT NOT NULL,title TEXT NOT NULL,uri TEXT,score REAL NOT NULL,status TEXT NOT NULL,PRIMARY KEY(artist,title))'); self.db.commit()
 def get(self,track:Track):
  row=self.db.execute('SELECT uri,score,status FROM matches WHERE artist=? AND title=?',(canon(track.artist),canon(track.title))).fetchone(); return row
 def put(self,track:Track,match:Match):
  uri=match.candidate.uri if match.candidate else None
  self.db.execute('INSERT OR REPLACE INTO matches VALUES (?,?,?,?,?)',(canon(track.artist),canon(track.title),uri,match.score,match.reason)); self.db.commit()
 def close(self): self.db.close()
