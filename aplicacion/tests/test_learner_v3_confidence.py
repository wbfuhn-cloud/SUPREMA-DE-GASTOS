"""Regression tests for misleading confidence and repeated scans."""
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'NOTIFICADOR_BOT'))
from recommendation_learner import RecommendationDB

class LearnerV3ConfidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = RecommendationDB(str(Path(self.temp.name) / 'test.db'))
        self.serial = 0

    def tearDown(self):
        self.temp.cleanup()

    def add(self, day, net=.02, symbol='ABC', horizon=5, version='v1', signal='COMPRAR', span=4):
        self.serial += 1
        entry = date(2025, 1, 2) + timedelta(days=day)
        emitted = (entry - timedelta(days=1)).isoformat() + 'T20:00:00Z'
        with closing(sqlite3.connect(self.db.db_path)) as conn, conn:
            conn.execute("INSERT INTO predictions_v3 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(self.serial), symbol, 'XNYS', emitted, emitted, horizon,
                 entry.isoformat(), 'NEXT_SESSION_OPEN', 100, '{}', 'f1', signal,
                 None, 70, 'heuristic_fallback', version, 'hash', '{}', 'test', '{}', emitted))
            conn.execute("""INSERT INTO prediction_results_v3
                (prediction_id,horizon_sessions,due_session,status,entry_session,exit_session,
                 net_return,positive_threshold,negative_threshold) VALUES (?,?,?,?,?,?,?,?,?)""",
                (str(self.serial), horizon, (entry + timedelta(days=span)).isoformat(), 'VERIFIED',
                 entry.isoformat(), (entry + timedelta(days=span)).isoformat(), net, .01, -.01))

    def evidence(self, **kwargs):
        return self.db.get_confidence_for_ticker('ABC', signal='COMPRAR', horizon=5,
            model_version='v1', feature_version='f1', model_name='heuristic_fallback', **kwargs)

    def test_rate_uses_disjoint_periods_and_is_not_calibrated(self):
        for i in range(20):
            self.add(i * 7, net=.02 if i < 15 else -.03)
        result = self.evidence()
        self.assertTrue(result['available'])
        self.assertEqual(result['sample_size'], 20)
        self.assertEqual(result['confidence'], 75)
        self.assertFalse(result['calibrated'])

    def test_duplicate_scans_and_overlap_do_not_inflate_sample(self):
        for i in range(40):
            self.add(i % 3)
        result = self.evidence()
        self.assertEqual(result['sample_size'], 1)
        self.assertFalse(result['available'])
        self.assertIsNone(result['confidence'])

    def test_other_assets_horizons_versions_and_signals_are_excluded(self):
        for i in range(20):
            for scope in ({'symbol':'SOXS'}, {'horizon':1}, {'version':'old'}, {'signal':'MANTENER'}):
                self.add(i * 7, **scope)
        self.assertEqual(self.evidence()['sample_size'], 0)

    def test_zero_success_is_not_clamped_to_five_percent(self):
        for i in range(20):
            self.add(i * 7, net=-.03)
        self.assertEqual(self.evidence()['confidence'], 0)

    def test_missing_scope_and_ambiguous_state_are_unavailable(self):
        result = self.db.get_confidence_for_ticker('ABC', signal='MANTENER/ESPERAR')
        self.assertFalse(result['available'])

    def test_invalid_values_and_reversed_dates_are_excluded(self):
        self.add(0, net=float('inf'))
        self.add(7, span=-1)
        self.assertEqual(self.evidence()['sample_size'], 0)

if __name__ == '__main__':
    unittest.main()
