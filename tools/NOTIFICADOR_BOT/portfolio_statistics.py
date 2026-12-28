"""Auditable historical scenarios and causal Fourier research for the portfolio."""

import math

import numpy as np
import pandas as pd

from spectral_features import SpectralConfig


COST_RATE = 0.0025
HORIZONS = (5, 20)
MIN_SCENARIOS = 60
CONFIG = SpectralConfig()


def _mxn_bars(frame, fx):
    bars = frame[["Open", "Close"]].copy()
    bars.index = pd.to_datetime(bars.index, utc=True).normalize()
    bars = bars[~bars.index.duplicated(keep="last")]
    if frame.attrs.get("currency") == "USD":
        if fx.empty or not isinstance(fx.index, pd.DatetimeIndex):
            return bars.iloc[0:0]
        # The same day's FX close is unknown at the simulated equity open.
        previous_dates = bars.index - pd.Timedelta(days=1)
        opening_fx = fx.reindex(previous_dates, method="ffill", tolerance=pd.Timedelta(days=3))
        bars["Open"] *= opening_fx.to_numpy()
        bars["Close"] *= fx.reindex(bars.index)
    return bars.where(np.isfinite(bars) & (bars > 0)).sort_index()


def _tail_loss(values):
    count = max(1, math.ceil(len(values) * 0.05))
    return -float(np.sort(values)[:count].mean())


def _mean_interval(values, block_size):
    """Percentile interval for the mean using contiguous blocks of dates."""
    starts = np.random.default_rng(2401).integers(
        0, len(values) - block_size + 1, size=(500, math.ceil(len(values) / block_size))
    )
    indices = (starts[..., None] + np.arange(block_size)).reshape(500, -1)
    means = values[indices[:, :len(values)]].mean(axis=1)
    return [float(x) for x in np.quantile(means, [0.025, 0.975])]


def _forecast(log_returns, horizon):
    window = log_returns[-CONFIG.window:]
    baseline = float(window.mean()) * horizon
    centered = window - window.mean()
    power = np.abs(np.fft.rfft(centered * np.hanning(len(window)))) ** 2
    # Require three observed cycles and extrapolate at most one cycle.
    bins = np.arange(3, min(len(power) - 1, CONFIG.window // horizon) + 1)
    active = bins[power[bins] > 1e-12]
    peaks = sorted(active, key=lambda k: power[k], reverse=True)[:CONFIG.max_components]
    if not peaks:
        return baseline, baseline, None
    periods = CONFIG.window / np.asarray(peaks)
    angles = 2 * np.pi * np.arange(CONFIG.window + horizon)[:, None] / periods
    design = np.column_stack((np.cos(angles), np.sin(angles)))
    coefficients = np.linalg.lstsq(design[:CONFIG.window], centered, rcond=None)[0]
    forecast = baseline + float((design[CONFIG.window:] @ coefficients).sum())
    phase = float(np.arctan2(-coefficients[len(peaks)], coefficients[0]))
    return baseline, forecast, (float(periods[0]), phase)


def _fourier_study(closes, hold, sell, horizon):
    start = max(CONFIG.window, len(closes) - max(120, len(closes) // 4))
    logs = np.diff(np.log(closes))
    baseline, candidate, patterns, edge = [], [], [], []
    for origin in range(start, len(sell)):
        base, spectral, pattern = _forecast(logs[:origin], horizon)
        volatility = float(logs[origin - CONFIG.window:origin].std()) * math.sqrt(horizon)
        baseline_delta = sell[origin] if base < -volatility - COST_RATE else 0.0
        candidate_delta = sell[origin] if spectral < -volatility - COST_RATE else 0.0
        baseline.append(baseline_delta)
        candidate.append(candidate_delta)
        edge.append(candidate_delta - baseline_delta)
        if pattern:
            patterns.append((origin, *pattern))
    result = {"status": "En evaluación", "observations": len(edge), "activation": False}
    if patterns:
        origin, period, phase = patterns[-1]
        previous = [p for p in patterns[:-1] if origin - CONFIG.window <= p[0] < origin]
        # Adjust the earlier phase for the change in window origin.
        stable = [abs(period / p - 1) <= CONFIG.stability_tolerance
                  and math.cos(phase - angle - 2 * math.pi * (origin - t) / p) >= math.sqrt(0.5)
                  for t, p, angle in previous]
        result.update(period_sessions=period, observed_cycles=CONFIG.window / period,
                      period_phase_stability=float(np.mean(stable)) if stable else None)
    if len(edge) >= MIN_SCENARIOS:
        result.update(
            net_vs_base_ci95_mxn=_mean_interval(np.asarray(edge), horizon),
            net_vs_hold_ci95_mxn=_mean_interval(np.asarray(candidate), horizon),
            baseline_mean_mxn=float(np.mean(baseline)),
            candidate_mean_mxn=float(np.mean(candidate)),
            hold_tail_loss_mxn=_tail_loss(hold[start:]),
        )
        if min(result["net_vs_base_ci95_mxn"][0], result["net_vs_hold_ci95_mxn"][0]) <= 0:
            result["status"] = "Ventaja histórica inconclusa"
        elif (result.get("period_phase_stability") or 0) < 0.5:
            result["status"] = "Patrón inestable"
        else:
            result["status"] = "Ventaja positiva en la muestra histórica"
    return result


def build_portfolio_statistics(rows, histories, fx_history):
    fx = pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="UTC"), name="fx")
    fx_date = None
    if fx_history is not None and not fx_history.empty:
        fx = fx_history["Close"].rename("fx").copy()
        fx.index = pd.to_datetime(fx.index, utc=True).normalize()
        fx = fx[~fx.index.duplicated(keep="last")].sort_index()
        fx = fx.where(np.isfinite(fx) & (fx > 0)).dropna()
        if not fx.empty:
            fx_date = fx.index[-1].date().isoformat()
    active = [row for row in rows if row.get("qty", 0) > 0]
    report = {
        "version": "1.0.0", "currency": "MXN", "fx_date": fx_date,
        "assumed_sale_cost_bps": COST_RATE * 10_000, "cash_included": False,
        "reconciliation": "Cantidades y costo promedio registrados. Para conciliar faltan operaciones, efectivo, dividendos y costos del estado de cuenta.",
        "status": "Sin posiciones", "positions": {},
    }
    bars, valuation = {}, {}
    for row in active:
        symbol = row["ticker"]
        frame = histories.get(symbol)
        detail = report["positions"][symbol] = {"status": "Datos insuficientes"}
        if frame is None or frame.attrs.get("currency") not in {"USD", "MXN"}:
            continue
        currency = frame.attrs["currency"]
        quote = row.get("quote") or {}
        quote_date = pd.to_datetime(quote.get("market_timestamp"), utc=True, errors="coerce")
        rate_date = None
        rate = 1.0
        if currency == "USD":
            eligible_fx = fx.loc[:quote_date.normalize()] if pd.notna(quote_date) else fx.iloc[0:0]
            rate = None
            if not eligible_fx.empty and (quote_date.normalize() - eligible_fx.index[-1]).days <= 4:
                rate = float(eligible_fx.iloc[-1])
                rate_date = str(eligible_fx.index[-1].date())
        if rate is not None:
            price = row.get("price")
            if price is not None and math.isfinite(price) and price > 0:
                valuation[symbol] = row["qty"] * price * rate
                entry = row.get("entry_price")
                detail.update(value_mxn=valuation[symbol], quantity=row["qty"], currency=currency,
                              registered_unit_cost=entry if entry and math.isfinite(entry) and entry > 0 else None,
                              quote_date=quote.get("market_timestamp"), valuation_fx_date=rate_date,
                              valuation_fx_rate=rate if currency == "USD" else None,
                              leveraged=bool(row.get("is_leveraged")), quote_stale=quote.get("is_stale", True))
        if frame.attrs.get("adjusted") is True:
            bars[symbol] = _mxn_bars(frame, fx)
    if not active:
        return report
    report["status"] = "Faltan cotizaciones, moneda o tipo de cambio"
    if len(valuation) != len(active):
        return report
    total = sum(valuation.values())
    report.update(value_mxn=total, status="Falta histórico ajustado de alguna posición")
    for symbol, value in valuation.items():
        report["positions"][symbol]["weight_pct"] = 100 * value / total
    if len(bars) != len(active):
        return report
    prices = pd.concat(bars, axis=1, join="inner").dropna().sort_index()
    if len(prices) < CONFIG.window + MIN_SCENARIOS + max(HORIZONS):
        report["status"] = "Muestra común insuficiente"
        return report
    close = prices.xs("Close", level=1, axis=1)
    opens = prices.xs("Open", level=1, axis=1)
    values = np.asarray([valuation[symbol] for symbol in close.columns])
    returns = close.pct_change(fill_method=None).dropna()
    daily = returns.to_numpy() @ (values / total)
    wealth = np.r_[1.0, np.cumprod(1 + daily)]
    report.update(
        status="Análisis histórico experimental", start_date=str(close.index[0].date()),
        end_date=str(close.index[-1].date()), observations=len(daily),
        annual_volatility_pct=float(daily.std(ddof=1) * math.sqrt(252) * 100),
        max_drawdown_pct=float((1 - wealth / np.maximum.accumulate(wealth)).max() * 100),
        tail_loss_1d_mxn=_tail_loss(daily * total),
        largest_weight_pct=float(values.max() / total * 100),
        correlations={k: {j: float(v) if np.isfinite(v) else None for j, v in row.items()}
                      for k, row in returns.corr().to_dict().items()},
    )
    for horizon in HORIZONS:
        reference = close.to_numpy()[:-horizon]
        end = close.to_numpy()[horizon:]
        next_open = opens.to_numpy()[1:len(reference) + 1]
        hold = ((end / reference - 1) * values).sum(axis=1)
        hold_loss = _tail_loss(hold)
        for i, symbol in enumerate(close.columns):
            delta = (next_open[:, i] * (1 - COST_RATE) - end[:, i]) / reference[:, i] * values[i]
            alternatives = []
            for label, fraction in (("Mantener", 0.0), ("Reducir 50 %", 0.5), ("Cerrar", 1.0)):
                impact = delta * fraction
                tail_loss = _tail_loss(hold + impact)
                alternatives.append({
                    "action": label, "mean_delta_mxn": float(impact.mean()),
                    "mean_ci95_mxn": _mean_interval(impact, horizon),
                    "tail_loss_mxn": tail_loss,
                    "tail_loss_delta_mxn": tail_loss - hold_loss,
                })
            detail = report["positions"][symbol]
            ranked = sorted(alternatives, key=lambda a: a["mean_delta_mxn"], reverse=True)
            best, second = ranked[:2]
            lowest_loss = min(a["tail_loss_mxn"] for a in alternatives)
            risk_winners = [a["action"] for a in alternatives if a["tail_loss_mxn"] - lowest_loss < 0.01]
            advantage = best["mean_delta_mxn"] - second["mean_delta_mxn"]
            detail["status"] = "Comparación histórica después de costos"
            detail.setdefault("horizons", {})[str(horizon)] = {
                "mean_winner": best["action"] if advantage >= 0.01 else "Empate al centavo",
                "runner_up": second["action"], "advantage_mxn": advantage,
                "risk_winner": " / ".join(risk_winners),
                "observations": len(delta), "alternatives": alternatives,
                "fourier": _fourier_study(close[symbol].to_numpy(), hold, delta, horizon),
            }
    return report
