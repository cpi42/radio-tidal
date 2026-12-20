import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from blacklist import Blacklist
from radio_playlist import Track
from tidal_matcher import Candidate, choose_match, score_candidate
from queue_controller import PlannedItem, make_play_events
from state_store import append_json_log, StateStore


class ReleaseTests(unittest.TestCase):
    song = Track("80s80s", datetime.fromisoformat("2026-12-20T10:34:00+01:00"),
                 "Beds Are Burning", "Midnight Oil", 360)
    studio = Candidate("studio", song.title, song.artist, 256, "Diesel and Dust")
    sampler = Candidate("sampler", song.title, song.artist, 360, "80s Remixes")

    def test_midnight_oil_synthetic_candidates(self):
        for station in ["80s80s", "bigFM", "Bayern 1"]:
            source = replace(self.song, sender=station)
            self.assertEqual(choose_match(source, [self.sampler, self.studio]).candidate, self.studio)

    def test_remix_alone(self):
        self.assertEqual(choose_match(self.song, [self.sampler]).reason, "alternate_only")

    def test_labels(self):
        for label in ["Sash! RMX", "Extended Mix", "Live", "Club Mix Radio Edit", "Karaoke"]:
            self.assertIsNone(choose_match(self.song, [replace(self.studio, version=label)]).candidate)

    def test_standard(self):
        for label in ["Remastered 2007", "Radio Edit", "Single Version"]:
            c = replace(self.studio, version=label)
            self.assertEqual(score_candidate(self.song, c), score_candidate(self.song, self.studio))
            self.assertEqual(choose_match(self.song, [replace(c, title=c.title+" ("+label+")")]).reason, "matched")

    def test_title_word(self):
        t = replace(self.song, title="Live and Let Die")
        self.assertEqual(choose_match(t, [replace(self.studio, title=t.title)]).reason,"matched")

    def test_explicit_mix(self):
        t = replace(self.song, title=self.song.title+" (Remix)")
        self.assertEqual(choose_match(t, [replace(self.sampler, title=t.title)]).reason,"matched")

    def test_blacklist(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"blacklist.txt"
            p.write_text("# test\nABBA\n* | *christmas*\nMidnight Oil | Beds*\nQueen | One\n", encoding="utf-8-sig")
            b = Blacklist.load(p)
            for a,t,want in [("Abba","Song",True),("Wham!","Last Christmas",True),
                             ("Midnight Oil",self.song.title,True),("Other",self.song.title,False),
                             ("Queen","One",True),("Queen","One more",False)]:
                self.assertEqual(b.blocks(replace(self.song,artist=a,title=t)),want)

    def test_audit(self):
        with tempfile.TemporaryDirectory() as d:
            c = self.studio
            items = [PlannedItem(self.song,c.uri,c.artist,c.title,.95,c.album,c.version,c.duration)]
            events = make_play_events("q",items)
            db = StateStore(Path(d)/"db")
            db.record(events[0])
            db.close()
            p = Path(d)/"playlog.json"
            p.write_text('[{"old":true}]')
            append_json_log(p,events)
            old,new = json.loads(p.read_text())
            self.assertTrue(old["old"])
            self.assertEqual(new["matched_duration"],256)
            self.assertEqual(new["matched_album"],c.album)
            self.assertEqual(new["matched_version"],"")
