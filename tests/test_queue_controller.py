import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch

from queue_controller import plan_refill, queue_track_key, queue_uri, sync_queue_target
from radio_playlist import Track
from tidal_matcher import Candidate, Match
from radio_tidal_match import TrackMatchResult

TZ=ZoneInfo('Europe/Berlin')

class FakeClient:
    def __init__(self, items): self.items=items
    def queue_items(self, queue_id): return self.items
    def queue(self, queue_id): return {"current_index": 0 if self.items else -1}

class QueueControllerTests(unittest.TestCase):
    def test_queue_helpers(self):
        item={'media_item': {'uri':'tidal://track/1','name':'Song','artists':[{'name':'The Band'}]}}
        self.assertEqual(queue_uri(item),'tidal://track/1')
        self.assertEqual(queue_track_key(item),('the band','song'))


    def test_sync_queue_target_transfers_remaining_starts_new_and_stops_old(self):
        class TransferClient:
            def __init__(self):
                self.replaced = None
                self.stopped = None
            def queue_items(self, queue_id):
                self.assert_queue = queue_id
                return [
                    {'media_item': {'uri': 'tidal://played'}},
                    {'media_item': {'uri': 'tidal://current'}},
                    {'media_item': {'uri': 'tidal://next'}},
                ]
            def queue(self, queue_id):
                return {'current_index': 1}
            def replace_queue_and_play(self, queue_id, media):
                self.replaced = (queue_id, media)
            def stop_queue(self, queue_id):
                self.stopped = queue_id

        client = TransferClient()
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'active_queue.json'
            state_path.write_text(json.dumps({'queue_id': 'old'}), encoding='utf-8')
            count = sync_queue_target(client, 'new', state_path)
            self.assertEqual(count, 2)
            self.assertEqual(client.replaced, ('new', ['tidal://current', 'tidal://next']))
            self.assertEqual(client.stopped, 'old')
            self.assertEqual(json.loads(state_path.read_text())['queue_id'], 'new')

    @patch('queue_controller.collect_target_buffer')
    @patch('queue_controller.match_track')
    def test_plans_only_missing_count(self, match_track, collect):
        existing=[{'media_item':{'uri':f'tidal://track/{i}','name':f'Old {i}','artists':[{'name':'X'}]}} for i in range(4)]
        tracks=[Track('Bayern 1',datetime(2026,9,25,10+i,tzinfo=TZ),f'Song {i}',f'Artist {i}') for i in range(6)]
        collect.return_value=tracks
        def mt(client,t,cache,limit=15,**kwargs):
            c=Candidate(f'tidal://new/{t.title}',t.title,t.artist,200)
            return TrackMatchResult(t,Match(c,1.0,'matched'))
        match_track.side_effect=mt
        _, planned=plan_refill(FakeClient(existing),'q',5,6,24,15,168)
        self.assertEqual(len(planned),2)

    @patch('queue_controller.collect_target_buffer')
    @patch('queue_controller.match_track')
    def test_skips_existing_uri_and_unmatched(self, match_track, collect):
        existing=[{'media_item':{'uri':'tidal://same','name':'Old','artists':[{'name':'X'}]}}]
        a=Track('Bayern 1',datetime(2026,9,25,10,tzinfo=TZ),'A','Artist A')
        b=Track('Bayern 1',datetime(2026,9,25,11,tzinfo=TZ),'B','Artist B')
        c=Track('Bayern 1',datetime(2026,9,25,12,tzinfo=TZ),'C','Artist C')
        collect.return_value=[a,b,c]
        match_track.side_effect=[
            TrackMatchResult(a,Match(Candidate('tidal://same','A','Artist A'),1,'matched')),
            TrackMatchResult(b,Match(None,.8,'ambiguous')),
            TrackMatchResult(c,Match(Candidate('tidal://new','C','Artist C'),.95,'matched')),
        ]
        _, planned=plan_refill(FakeClient(existing),'q',2,3,24,15,168)
        self.assertEqual([p.uri for p in planned],['tidal://new'])

    @patch('queue_controller.collect_target_buffer')
    def test_full_queue_does_not_fetch_radio(self, collect):
        existing=[{} for _ in range(5)]
        _, planned=plan_refill(FakeClient(existing),'q',5,10,24,15,168)
        self.assertEqual(planned,[])
        collect.assert_not_called()

if __name__=='__main__': unittest.main()
