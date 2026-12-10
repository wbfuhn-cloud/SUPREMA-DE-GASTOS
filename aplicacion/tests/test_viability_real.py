import os
import sys
import unittest
import json

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
sys.path.append(os.path.join(ROOT_DIR, 'tools', 'NOTIFICADOR_BOT'))

from viability_scorer import ViabilityScorer
from src.server import app, SCAN_STATE, _current_scan_view, _load_scan_persistence


class TestViabilityRealScoring(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_viability_scorer_calculations_diverse_and_grounded(self):
        """Verifica que el cálculo matemático produzca valores diferenciados y respete límites."""
        # 1. Leveraged ETF
        lev_res = ViabilityScorer.calculate({
            'Ticker': 'SOXS',
            'Is_Leveraged': True,
            'Price': 25.0,
            'RSI': 45.0,
            'Score': 65.0,
            'Volatility_Percent': 0.08
        })
        self.assertLessEqual(lev_res['viability_pct'], 35.0, "Los ETFs apalancados deben estar capeados a <= 35%")
        self.assertEqual(lev_res['recommendation'], 'EVITAR')
        self.assertIn('drag_penalty_factor', lev_res['components'])

        # 2. Bullish Stock con fuerte momento
        bull_res = ViabilityScorer.calculate({
            'Ticker': 'NVDA',
            'Is_Leveraged': False,
            'Price': 120.0,
            'RSI': 58.0,
            'Score': 85.0,
            'Volatility_Percent': 0.03,
            'Signal_State': 'COMPRAR',
            'Data_Quality': 0.95
        })
        self.assertGreater(bull_res['viability_pct'], 50.0, "Acción con momentum y señal de compra debe superar el 50%")
        self.assertIn(bull_res['band'], ['🟡 ALTA', '🟢 MUY ALTA', '🟠 MODERADA'])

        # 3. Bearish Stock
        bear_res = ViabilityScorer.calculate({
            'Ticker': 'WEAK',
            'Is_Leveraged': False,
            'Price': 10.0,
            'RSI': 82.0,
            'Score': 25.0,
            'Volatility_Percent': 0.09,
            'Signal_State': 'VENTA',
            'Data_Quality': 0.90
        })
        self.assertLess(bear_res['viability_pct'], 45.0, "Acción sobrecomprada con score bajo debe tener viabilidad baja")

    def test_api_scan_results_has_real_viabilities(self):
        """Verifica que el endpoint /api/scan/results retorne Viability_Pct no uniforme (sin 50% genérico)."""
        response = self.client.get('/api/scan/results')
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data.get('status'), 'ok')

        top10 = data.get('top_10_high_volatility', [])
        self.assertGreater(len(top10), 0)

        viability_values = []
        for item in top10:
            pct = item.get('Viability_Pct')
            self.assertIsNotNone(pct, f"Viability_Pct no debe ser None para {item.get('Ticker')}")
            self.assertIn('Viability_Band', item)
            self.assertIn('Viability_Recommendation', item)
            viability_values.append(pct)

        # Confirmar que NO todas son iguales (específicamente no un muro de 50.0%)
        unique_values = set(viability_values)
        self.assertGreater(len(unique_values), 1, f"Las viabilidades no deben ser todas idénticas: {viability_values}")
        self.assertFalse(all(v == 50.0 for v in viability_values), "Las viabilidades no deben estar todas en 50.0%")

    def test_current_scan_view_auto_enrichment(self):
        """Verifica que si una fila no tiene Viability_Pct, se enriquezca automáticamente."""
        # Inyectar temporalmente una fila sin viabilidad
        original = list(SCAN_STATE['results'])
        try:
            SCAN_STATE['results'] = [{
                'Ticker': 'TEST',
                'Price': 50.0,
                'RSI': 48.0,
                'Score': 60.0,
                'Volatility_Percent': 0.04,
                'Signal_Eligible': True
            }]
            view = _current_scan_view()
            self.assertEqual(len(view), 1)
            row = view[0]
            self.assertIsNotNone(row.get('Viability_Pct'))
            self.assertIsNotNone(row.get('Viability_Band'))
            self.assertIsNotNone(row.get('Viability_Recommendation'))
            self.assertIsNotNone(row.get('Viability_Components'))
        finally:
            SCAN_STATE['results'] = original


if __name__ == '__main__':
    unittest.main()
