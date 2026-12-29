"""Lectura local del volumen y la tendencia dentro del universo más volátil."""
from math import isfinite


def number(value):
    try:
        result = float(value)
    except (ValueError, TypeError):
        return None
    return result if isfinite(result) else None


def interpret(row):
    quote = row.get("Quote") or {}
    volume, price, average, momentum = (number(row.get(key)) for key in
        ("Vol_Ratio", "Price", "MA100", "MACD_Hist"))
    if quote.get("is_stale") is not False or not quote.get("market_timestamp"):
        return "Cotización sin vigencia confirmada"
    if None in (volume, price, average, momentum):
        return "Indicadores incompletos"
    if price < average and momentum < 0:
        return "Presión bajista · precio bajo MA100 y MACD negativo"
    if price > average and momentum > 0:
        if volume >= 1.5:
            return "Impulso alcista con volumen ≥ 1.5× el promedio"
        return "Impulso alcista sin expansión de volumen"
    return "Tendencia mixta · precio y MACD sin confirmación"


def volatility_leaders(rows):
    eligible = [row for row in rows if number(row.get("Realized_Volatility_20d_Pct")) is not None
                and number(row["Realized_Volatility_20d_Pct"]) > 0]
    eligible.sort(key=lambda row: (-float(row["Realized_Volatility_20d_Pct"]), str(row.get("Ticker"))))
    return [{**row, "Volatility_Context": interpret(row)} for row in eligible[:10]]
