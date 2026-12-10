"""Offline stock diagnostics. No scanner imports, network or database writes."""
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def age_seconds(value, now):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            return None
        return int((now - stamp).total_seconds())
    except (AttributeError, TypeError, ValueError):
        return None


def read_json(path):
    if not path.is_file():
        return None, 'missing'
    try:
        if path.stat().st_size > 50_000_000:
            return None, 'too_large'
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        return (value, None) if isinstance(value, dict) else (None, 'invalid_format')
    except (OSError, ValueError):
        return None, 'unreadable'


def ledger_summary(root, ticker=None):
    path = root / 'tools' / 'NOTIFICADOR_BOT' / 'learner.db'
    result = {'available': False, 'scope': ticker or 'all_symbols',
              'strategy_profitability_validated': False,
              'maximum_drawdown': None,
              'limitations': ['No equity curve: maximum drawdown cannot be computed.',
                             'Ledger returns may overlap; their sum is not portfolio profit.']}
    if not path.is_file():
        result['error'] = 'missing_ledger'
        return result
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            where = ' WHERE p.symbol=?' if ticker else ''
            params = (ticker,) if ticker else ()
            counts = db.execute("""SELECT r.status, COUNT(*) FROM predictions_v3 p
                JOIN prediction_results_v3 r USING(prediction_id)""" + where + ' GROUP BY r.status', params).fetchall()
            groups = db.execute("""SELECT p.horizon_sessions, p.signal, p.model_version,
                COUNT(*), AVG(r.net_return), MIN(r.net_return), MAX(r.net_return),
                SUM(CASE WHEN r.total_cost IS NOT NULL THEN 1 ELSE 0 END)
                FROM predictions_v3 p JOIN prediction_results_v3 r USING(prediction_id)"""
                + where + (' AND ' if ticker else ' WHERE ')
                + "r.status='VERIFIED' AND r.net_return IS NOT NULL GROUP BY p.horizon_sessions,p.signal,p.model_version", params).fetchall()
            result.update(available=True, status_counts=dict(counts), verified_groups=[dict(zip(
                ('horizon_sessions','signal','model_version','observations','mean_net_return',
                 'worst_net_return','best_net_return','with_cost_record'), row)) for row in groups])
    except sqlite3.Error:
        result['error'] = 'ledger_unreadable_or_incompatible'
    return result


def market_diagnostics(root=ROOT, ticker=None, now=None):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    ticker = ticker.upper() if ticker else None
    report = {'read_only': True, 'offline': True, 'requested_ticker': ticker,
              'findings': [], 'limitations': [
                  'Snapshot diagnostics, not live prices or a new scan.',
                  'Worker heartbeat does not prove that scan data is fresh.',
                  'Real holdings and broker losses are not verified by this report.']}
    worker, error = read_json(root / 'database' / 'bolsa_worker_status.json')
    if worker:
        age = age_seconds(worker.get('heartbeat_utc'), now)
        report['worker'] = {key: worker.get(key) for key in
                            ('status','pid','heartbeat_utc','scheduler','scan','compute')}
        report['worker'].update(heartbeat_age_seconds=age,
                               heartbeat_recent=age is not None and 0 <= age <= 120)
    else:
        report['worker'] = {'error': error}
    scan, error = read_json(root / 'database' / 'last_scan_results.json')
    if scan is None or not isinstance(scan.get('results'), list):
        report['scan'] = {'error': error or 'invalid_results'}
    else:
        rows = [r for r in scan['results'] if isinstance(r, dict)]
        if not rows:
            report['findings'].append('El último escaneo guardado no contiene símbolos. El tablero carece de resultados para mostrar.')
        age = age_seconds(scan.get('generated_at_utc'), now)
        report['scan'] = {'generated_at_utc': scan.get('generated_at_utc'),
            'age_seconds': age, 'older_than_24h': age is not None and age > 86400,
            'symbols': len(rows), 'signal_counts': dict(Counter(str(r.get('Signal_State')) for r in rows)),
            'model_source_counts': dict(Counter(str(r.get('ML_Source')) for r in rows)),
            'stale_quotes': sum((r.get('Quote') or {}).get('is_stale') is True for r in rows),
            'unknown_quote_freshness': sum((r.get('Quote') or {}).get('is_stale') is None for r in rows)}
        if age is None or age < 0 or age > 86400:
            report['findings'].append('Scan timestamp unknown, in future, or older than 24 hours.')
        fields = ('Ticker','Price','Score','Signal_State','Signal_Eligible','Is_Leveraged',
            'Data_Quality','Data_Quality_Issues','ML_Source','ML_Degraded_Reason','Model_Version',
            'Heuristic_Version','Fusion_Version','Fusion_Explanation','Fusion_Horizons',
            'Score_Contributions','Missing_Indicators','Signal_Restrictions','Risk_Plan')
        details = []
        for row in rows:
            if ticker and str(row.get('Ticker', '')).upper() != ticker:
                continue
            detail = {key: row.get(key) for key in fields}
            quote = row.get('Quote') or {}
            detail['quote'] = {key: quote.get(key) for key in
                              ('provider','market_timestamp','received_at','is_stale','quality_score')}
            detail['quote']['age_seconds'] = age_seconds(quote.get('market_timestamp'), now)
            detail['final_state'] = ((row.get('Fusion_Horizons') or {}).get('swing') or {}).get('state') or row.get('Signal_State')
            detail['historical_evidence'] = row.get('Historical_Evidence')
            detail['legacy_percentage_usable'] = False
            detail['forecast_probability_verified'] = False
            if not row.get('Historical_Evidence'):
                detail['evidence_warning'] = 'Legacy percentage excluded. New scan with scoped evidence required.'
            details.append(detail)
        report['instruments'] = details
        report['ticker_found'] = bool(details) if ticker else None
        if ticker and not details:
            report['findings'].append('Requested ticker is absent from the saved scan.')
    report['ledger'] = ledger_summary(root, ticker)
    # Counts only: simulated executions must not be mistaken for broker holdings.
    paper = root / 'database' / 'paper_trading.db'
    report['paper_trading'] = {'available': False, 'simulated': True}
    if paper.is_file():
        try:
            with closing(sqlite3.connect(paper.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                report['paper_trading'].update(available=True, scope='all_symbols', counts={
                    table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                    for table in ('paper_signals','paper_executions','paper_incidents')})
        except sqlite3.Error:
            report['paper_trading']['error'] = 'unreadable_or_incompatible'
    return report
