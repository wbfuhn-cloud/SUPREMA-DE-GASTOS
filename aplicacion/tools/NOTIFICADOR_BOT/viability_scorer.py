"""
viability_scorer.py — Motor de cálculo probabilístico riguroso de viabilidad de compra.

Fundamentación matemática cuantitativa:
1. Modelo de Difusión y Deriva Estocástica (Z-Score de Deriva):
   R_H ~ N(mu_H, sigma_H^2)
   - Consenso direccional multi-horizonte S = 0.25*S_short + 0.50*S_swing + 0.25*S_trend en [-1, 1]
   - Desviación esperada del horizonte: sigma_H = max(1e-4, (ATR / Price) * sqrt(H))
   - Deriva esperada neta de costes de fricción h (spread + slippage ~ 30 bps):
       Z_drift = S - (h / sigma_H)
   - Probabilidad acumulada normal de retorno neto positivo (CDF estándar via math.erf):
       Phi(Z) = 0.5 * [1 + erf(Z / sqrt(2))]

2. Edge Estadístico de Signal Fusion:
   Si el trade posee un buy_edge verificado superior al minimum_edge:
       Delta_edge = (buy_edge - minimum_edge) / minimum_edge
       Delta_L_edge = tanh(1.5 * Delta_edge) * 0.40 (ajuste en log-odds)

3. Actualización Bayesiana (Log-Odds):
   Logit(P) = ln(P / (1 - P))
   Logit(P_final) = Logit(P_drift) + Delta_L_edge
   Si existe probabilidad ML calibrada validada:
       Logit(P_final) = 0.50 * Logit(P_drift) + 0.50 * Logit(P_ML) + Delta_L_edge
   P_final = 1 / (1 + exp(-Logit(P_final)))

4. Decaimiento de Volatilidad en Activos Apalancados (Volatility Drag):
   Para ETFs apalancados (|beta| >= 2), el decaimiento por volatilidad diaria continua:
       Drag = (1/2) * (beta^2 - |beta|) * sigma^2 * (H / 252)
   El arrastre cuadrático y la prohibición de compra estructural restringen P_final <= 35%.

5. Atenuación por Incertidumbre Epistémica (Calidad de Datos Q):
   P_calibrada = 0.50 + Q * (P_final - 0.50)
"""

from __future__ import annotations

import math
from typing import Any, Mapping


def _norm_cdf(z: float) -> float:
    """Función de distribución acumulada normal estándar Phi(z) usando math.erf."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _logit(p: float) -> float:
    """Función logit (log-odds), acotada para estabilidad numérica."""
    p_clamped = max(1e-4, min(1.0 - 1e-4, p))
    return math.log(p_clamped / (1.0 - p_clamped))


def _inv_logit(l: float) -> float:
    """Función logística inversa (sigmoide), acotada contra overflow."""
    l_clamped = max(-20.0, min(20.0, l))
    return 1.0 / (1.0 + math.exp(-l_clamped))


class ViabilityScorer:
    """
    Calcula una probabilidad matemática real de viabilidad de compra
    basada en la teoría analítica de deriva estocástica, Z-scores sobre volatilidad,
    edge de fusión y calibración bayesiana.
    """

    HURDLE_FRICTION: float = 0.0030   # 30 bps (fricción estimada de spread + slippage + costes)
    DEFAULT_HORIZON_DAYS: int = 5      # Plazo swing estándar (sesiones)

    @classmethod
    def calculate(cls, data: Mapping[str, Any]) -> dict[str, Any]:
        """
        Calcula el porcentaje de viabilidad probabilística exacta.
        """
        # 1. Recuperar o reconstruir el consenso direccional multi-horizonte S in [-1, 1]
        s_swing = data.get('directional_score')
        if s_swing is None:
            raw_score = float(data.get('Score') or 50.0)
            s_swing = (raw_score - 50.0) / 50.0
        else:
            s_swing = float(s_swing)
        s_swing = max(-1.0, min(1.0, s_swing))

        s_short = data.get('short_directional_score')
        s_short = s_swing if s_short is None else max(-1.0, min(1.0, float(s_short)))

        s_trend = data.get('trend_directional_score')
        s_trend = s_swing if s_trend is None else max(-1.0, min(1.0, float(s_trend)))

        # Consenso ponderado multi-horizonte: corto (25%), swing (50%), macro (25%)
        s_comp = max(-1.0, min(1.0, 0.25 * s_short + 0.50 * s_swing + 0.25 * s_trend))

        # 2. Estimación de volatilidad del horizonte sigma_H = (ATR / Price) * sqrt(H)
        price = float(data.get('Price') or 1.0)
        atr = float(data.get('ATR') or 0.0)
        vol_raw = float(data.get('Volatility_Percent') or 0.0)
        vol_fraction = (vol_raw / 100.0) if vol_raw > 1.0 else vol_raw

        if price > 0 and atr > 0:
            atr_fraction = atr / price
        elif vol_fraction > 0:
            atr_fraction = vol_fraction
        else:
            atr_fraction = 0.02  # 2% default mínimo razonable

        horizon_days = cls.DEFAULT_HORIZON_DAYS
        sigma_h = max(1e-4, atr_fraction * math.sqrt(horizon_days))

        # 3. Z-score de Deriva Direccional sobre Volatilidad neta de costes
        z_drift = s_comp - (cls.HURDLE_FRICTION / sigma_h)
        p_drift = _norm_cdf(z_drift)

        # 4. Ajuste por Edge Neto de Fusión (Signal Fusion)
        buy_edge = data.get('buy_edge')
        min_edge = data.get('minimum_edge')
        delta_l_edge = 0.0
        if buy_edge is not None and min_edge is not None:
            try:
                min_edge_f = float(min_edge)
                buy_edge_f = float(buy_edge)
                if min_edge_f > 0:
                    rel_edge = (buy_edge_f - min_edge_f) / min_edge_f
                    delta_l_edge = math.tanh(1.5 * rel_edge) * 0.40
            except (ValueError, TypeError):
                delta_l_edge = 0.0

        # 5. Integración Bayesiana de Probabilidad ML si está calibrada
        calibrated_prob = data.get('Calibrated_Probability')
        if calibrated_prob is not None and isinstance(calibrated_prob, (int, float)):
            cal_prob_f = float(calibrated_prob)
            if 0.01 <= cal_prob_f <= 0.99:
                l_prior = 0.50 * _logit(p_drift) + 0.50 * _logit(cal_prob_f)
            else:
                l_prior = _logit(p_drift)
        else:
            l_prior = _logit(p_drift)

        l_final = l_prior + delta_l_edge
        p_final = _inv_logit(l_final)

        # 6. Atenuación por Calidad de Datos (Incertidumbre Epistémica)
        data_quality = float(data.get('Data_Quality', 1.0) or 1.0)
        q = max(0.0, min(1.0, data_quality))
        p_calibrated = 0.50 + q * (p_final - 0.50)

        # 7. Decaimiento de Volatilidad para ETFs Apalancados y Restricciones Estructurales
        is_leveraged = bool(data.get('Is_Leveraged', False))
        if is_leveraged:
            # En ETFs apalancados (SOXS, SOXL, etc.) la compra estructural está bloqueada
            # por volatilidad cuadrática de decaimiento diario
            realized_vol = float(data.get('Realized_Volatility_Pct') or 60.0) / 100.0
            drag = 0.5 * (9.0 - 3.0) * (realized_vol ** 2) * (21.0 / 252.0)
            drag_factor = math.exp(-drag)
            p_calibrated = min(p_calibrated * drag_factor, 0.35)

        # 8. Coherencia Matemática con Estados de Señal del Sistema
        signal_state = str(data.get('Signal_State') or '').upper()
        if signal_state == 'SALIR':
            p_calibrated = min(p_calibrated, 0.28)
        elif signal_state == 'REDUCIR':
            p_calibrated = min(p_calibrated, 0.38)
        elif signal_state == 'SIN SEÑAL':
            p_calibrated = 0.50

        # Porcentaje final normalizado [0, 100]
        viability_pct = round(max(0.0, min(100.0, p_calibrated * 100.0)), 1)

        components = {
            'directional_consensus': round(s_comp, 4),
            'drift_z_score': round(z_drift, 4),
            'drift_probability_pct': round(p_drift * 100.0, 1),
            'edge_log_odds_delta': round(delta_l_edge, 4),
            'data_quality_shrinkage': round(q, 2),
            'sigma_horizon_pct': round(sigma_h * 100.0, 2),
            'drag_penalty_factor': round(drag_factor, 4) if is_leveraged else 1.0,
        }

        return {
            'viability_pct': viability_pct,
            'confidence_band': cls._band(viability_pct),
            'band': cls._band(viability_pct),
            'recommendation': cls._recommend(viability_pct, is_leveraged=is_leveraged),
            'components': components,
        }

    @staticmethod
    def _band(pct: float) -> str:
        if pct >= 70.0:
            return '🟢 MUY ALTA'
        if pct >= 60.0:
            return '🟡 ALTA'
        if pct >= 45.0:
            return '🟠 MODERADA'
        if pct >= 30.0:
            return '🔴 BAJA'
        return '⛔ MUY BAJA'

    @staticmethod
    def _recommend(pct: float, is_leveraged: bool = False) -> str:
        if is_leveraged or pct <= 35.0:
            return 'EVITAR'
        if pct >= 65.0:
            return 'COMPRA VIABLE'
        if pct >= 50.0:
            return 'OBSERVAR'
        return 'PRECAUCIÓN'
