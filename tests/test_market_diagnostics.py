import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from src.market_diagnostics import market_diagnostics

class MarketDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'database').mkdir()
    def tearDown(self):
        self.tmp.cleanup()
    def test_missing_sources_are_explicit_and_no_db_is_created(self):
        before = sorted(str(p) for p in self.root.rglob('*'))
        report = market_diagnostics(self.root, 'SOXS')
        self.assertEqual(report['scan']['error'], 'missing')
        self.assertFalse(report['ledger']['available'])
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob('*')))
    def test_filters_ticker_flags_age_and_excludes_legacy_percentage(self):
        path = self.root / 'database' / 'last_scan_results.json'
        path.write_text(json.dumps({'generated_at_utc':'2026-01-01T00:00:00Z', 'results':[
            {'Ticker':'SOXS','AI_Confidence':99,'Signal_State':'MANTENER/ESPERAR',
             'Fusion_Horizons':{'swing':{'state':'ESPERAR'}}, 'Quote':{'is_stale':True}},
            {'Ticker':'ABC','Signal_State':'COMPRAR'}]}))
        before = path.read_bytes()
        report = market_diagnostics(self.root, 'soxs', datetime(2026,1,3,tzinfo=timezone.utc))
        self.assertTrue(report['scan']['older_than_24h'])
        self.assertEqual(report['scan']['stale_quotes'], 1)
        self.assertEqual(len(report['instruments']), 1)
        row = report['instruments'][0]
        self.assertEqual(row['final_state'], 'ESPERAR')
        self.assertFalse(row['legacy_percentage_usable'])
        self.assertNotIn('AI_Confidence', row)
        self.assertEqual(before, path.read_bytes())
    def test_corrupt_sources_do_not_crash(self):
        (self.root / 'database' / 'last_scan_results.json').write_text('{broken')
        report = market_diagnostics(self.root)
        self.assertEqual(report['scan']['error'], 'unreadable')
    def test_symbol_absent_is_explicit(self):
        (self.root / 'database' / 'last_scan_results.json').write_text('{"results":[]}')
        self.assertFalse(market_diagnostics(self.root, 'SOXS')['ticker_found'])
