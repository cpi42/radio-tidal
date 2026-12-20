import tempfile, unittest
from datetime import datetime
from pathlib import Path
from radio_playlist import Track
from tidal_matcher import Candidate,MatchCache,choose_match,score_candidate

def src(title="It's My Life",artist='Dr. Alban'): return Track('Bayern 1',datetime(2026,9,25,10,5),title,artist)
class MatcherTests(unittest.TestCase):
 def test_exact_match(self):
  m=choose_match(src(),[Candidate('tidal://track/1',"It's My Life",'Dr. Alban')]); self.assertEqual(m.reason,'matched'); self.assertEqual(m.candidate.uri,'tidal://track/1'); self.assertEqual(m.score,1)
 def test_case_and_punctuation_normalized(self):
  m=choose_match(src(),[Candidate('u','ITS MY LIFE','Dr Alban')]); self.assertEqual(m.reason,'matched')
 def test_wrong_artist_rejected(self):
  m=choose_match(src(),[Candidate('u',"It's My Life",'Bon Jovi')]); self.assertEqual(m.reason,'below_threshold')
 def test_alternate_version_penalized(self):
  exact=Candidate('e',"It's My Life",'Dr. Alban'); live=Candidate('l',"It's My Life - Live",'Dr. Alban'); self.assertGreater(score_candidate(src(),exact),score_candidate(src(),live))
 def test_ambiguous_results_are_not_guessed(self):
  m=choose_match(src(),[Candidate('a',"It's My Life",'Dr. Alban'),Candidate('b',"It's My Life",'Dr Alban')]); self.assertEqual(m.reason,'ambiguous'); self.assertIsNone(m.candidate)
 def test_cache_roundtrip(self):
  with tempfile.TemporaryDirectory() as d:
   c=MatchCache(Path(d)/'m.db'); t=src(); m=choose_match(t,[Candidate('tidal://track/1',t.title,t.artist)]); c.put(t,m); row=c.get(t); c.close(); self.assertEqual(row[0],'tidal://track/1'); self.assertEqual(row[2],'matched')
if __name__=='__main__': unittest.main(verbosity=2)
