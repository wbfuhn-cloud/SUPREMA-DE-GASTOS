import unittest
import sys
from pathlib import Path
from unittest.mock import patch
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'/'NOTIFICADOR_BOT'))
from historical_report import evaluate_history

class HistoricalReportTests(unittest.TestCase):
    def frame(self):
        return pd.DataFrame({'Open':100.,'High':102.,'Low':98.,'Close':100.,'Volume':1000000.},index=pd.date_range('2020-01-01',periods=270,tz='UTC'))
    def test_next_bar_costs_and_no_future_data(self):
        frame=self.frame()
        seen=[]
        def rule(history,**kwargs):
            seen.append(history.index[-1])
            return {'state':'COMPRAR','indicators':{'atr':2.}}
        with patch('historical_report.evaluate_heuristic',side_effect=rule):
            result=evaluate_history(frame,'TEST')
        self.assertEqual(result['fills'][0]['date'],str(frame.index[201]))
        self.assertEqual(seen[0],frame.index[200])
        self.assertGreater(result['costs'],0)
        self.assertLess(result['net_return'],0)
        self.assertLess(result['maximum_drawdown'],0)
    def test_leveraged_does_not_generate_research_buys(self):
        with patch('historical_report.evaluate_heuristic',return_value={'state':'COMPRAR','indicators':{'atr':2.}}):
            result=evaluate_history(self.frame(),'SOXS',True)
        self.assertEqual(result['closed_trades'],0)
        self.assertEqual(result['fills'],[])
    def test_future_prices_do_not_change_earlier_decisions(self):
        a=self.frame();b=a.copy();b.iloc[-5:,b.columns.get_loc('Close')]=130
        with patch('historical_report.evaluate_heuristic',return_value={'state':'COMPRAR','indicators':{'atr':2.}}):
            ra=evaluate_history(a,'TEST');rb=evaluate_history(b,'TEST')
        self.assertEqual(ra['equity_curve'][:-5],rb['equity_curve'][:-5])

    def test_benchmark_handles_high_adjusted_prices_with_fractional_units(self):
        frame=self.frame()
        for column in ['Open','High','Low','Close']: frame[column] *= 1000
        frame.iloc[-1,frame.columns.get_loc('Close')]=120000
        with patch('historical_report.evaluate_heuristic',return_value={'state':'ESPERAR','indicators':{'atr':2000.}}):
            result=evaluate_history(frame,'TEST')
        self.assertGreater(result['benchmark_return'],.15)
