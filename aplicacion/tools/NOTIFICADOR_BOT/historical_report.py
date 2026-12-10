"""Versioned historical research; never changes production rules or live counters."""
import json
import math
import threading
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import asdict
import pandas as pd
from technical_engine import evaluate_heuristic, HEURISTIC_VERSION
from backtesting import CostModel

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / 'database' / 'historical_research.json'
LOCK = threading.Lock()
VERSION = 'heuristic-paper-v1'


def evaluate_history(frame, ticker, leveraged=False, initial_cash=10000):
    frame = frame.sort_index().copy()
    frame = frame[~frame.index.duplicated(keep='last')]
    columns = ['Open','High','Low','Close','Volume']
    frame = frame.dropna(subset=columns)
    if len(frame) < 260 or not all(math.isfinite(float(v)) and float(v) > 0
                                    for v in frame[columns].to_numpy().ravel()):
        raise ValueError('Histórico insuficiente o barras inválidas (mínimo 260).')
    cash, shares, basis, stop, held = initial_cash, 0, 0., 0., 0
    costs = CostModel()
    pending = None
    trades, curve, fills = [], [], []
    total_cost = 0.
    benchmark_shares, benchmark_cash = 0, initial_cash
    peak = initial_cash
    drawdown = 0.
    for i in range(200, len(frame)):
        bar = frame.iloc[i]
        # Signals from previous close fill only at this open.
        if pending:
            side, amount, distance = pending
            if amount > 0:
                try:
                    fill = costs.execution(side, float(bar.Open), amount, float(bar.Volume))
                    if side == 'BUY' and fill['notional'] + fill['commission'] <= cash:
                        basis = fill['notional'] + fill['commission']
                        cash -= basis
                        shares = amount
                        stop = fill['price'] - distance
                        held = 0
                    elif side == 'SELL' and shares:
                        proceeds = fill['notional'] - fill['commission']
                        cash += proceeds
                        trades.append({'exit_date':str(frame.index[i]), 'pnl':proceeds-basis})
                        shares = 0
                    else:
                        fill = None
                    if fill:
                        total_cost += fill['commission'] + fill['spread'] + fill['slippage']
                        fills.append({'date':str(frame.index[i]),'side':side,'shares':amount,'price':fill['price']})
                except ValueError:
                    pass
            pending = None
        if i == 200:
            benchmark_shares = initial_cash / (float(bar.Open) * 1.01)
            if benchmark_shares:
                try:
                    fill = costs.execution('BUY',float(bar.Open),benchmark_shares,float(bar.Volume))
                    benchmark_cash -= fill['notional'] + fill['commission']
                except ValueError:
                    benchmark_shares = 0
        equity = cash + shares * float(bar.Close)
        peak = max(peak,equity)
        drawdown = min(drawdown,equity/peak-1)
        curve.append({'date':str(frame.index[i]),'equity':equity,
                      'benchmark_equity':benchmark_cash+benchmark_shares*float(bar.Close)})
        history = frame.iloc[:i+1]
        result = evaluate_heuristic(history, quote={'quality_score':1.,'is_stale':False}, is_leveraged=leveraged)
        state = result['state']
        atr = float(result['indicators'].get('atr') or 0)
        if shares:
            held += 1
            if state in {'SALIR','REDUCIR'} or float(bar.Close) <= stop or held >= 10:
                pending = ('SELL',shares,0)
        elif state == 'COMPRAR' and atr > 0 and not leveraged:
            amount = max(0,min(int(cash*.10/(float(bar.Close)*1.01)),int(initial_cash*.01/(2*atr))))
            pending = ('BUY',amount,2*atr)
    return {'ticker':ticker, 'sessions':len(curve),'start':curve[0]['date'],'end':curve[-1]['date'],
        'initial_cash':initial_cash,'net_return':curve[-1]['equity']/initial_cash-1,
        'maximum_drawdown':drawdown,'closed_trades':len(trades),'fills':fills,
        'win_rate':sum(t['pnl']>0 for t in trades)/len(trades) if trades else None,
        'mean_closed_trade_pnl':sum(t['pnl'] for t in trades)/len(trades) if trades else None,
        'costs':total_cost,'benchmark_return':curve[-1]['benchmark_equity']/initial_cash-1,
        'open_shares':shares,'equity_curve':curve,'trades':trades}


def refresh_report(tickers=('SPY','AAPL','SOXS')):
    if not LOCK.acquire(blocking=False):
        return {'status':'already_running'}
    try:
        from stock_scanner import _fetch_history_raw, LEVERAGED_ETFS
        report = {'strategy_version':VERSION,'heuristic_version':HEURISTIC_VERSION,
            'generated_at_utc':datetime.now(timezone.utc).isoformat(),'mode':'HISTORICAL_RESEARCH',
            'production_approved':False,'automatic_parameter_updates':False,
            'rules':{'entry':'heuristic COMPRAR, next open','allocation_cap':.10,'risk_budget':.01,
                     'exit':'negative signal, close below 2 ATR stop, or 10 sessions; fill next open',
                     'cost_model':asdict(CostModel())},
            'limitations':['Single selected symbols, not a historical index universe.',
                'Adjusted historical bars may be revised; no point-in-time data guarantee.',
                'Fixed rules, no fitted model or out-of-sample profitability certification.',
                'Benchmark uses fractional shares of same symbol, different exposure, and no exit liquidation; open positions marked at close.',
                'Historical results never count toward 60 prospective sessions.'], 'results':[], 'errors':[]}
        for ticker in tickers:
            try:
                frame = _fetch_history_raw(ticker,period='5y')
                if frame is None:
                    raise ValueError('No se pudo descargar histórico.')
                # Discard the current UTC day, which may still be forming.
                frame = frame[frame.index.date < datetime.now(timezone.utc).date()]
                report['results'].append(evaluate_history(frame,ticker,ticker in LEVERAGED_ETFS))
            except Exception as exc:
                report['errors'].append({'ticker':ticker,'error':type(exc).__name__})
        REPORT.parent.mkdir(exist_ok=True)
        temp = REPORT.with_suffix('.tmp')
        temp.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        temp.replace(REPORT)
        return report
    finally:
        LOCK.release()
