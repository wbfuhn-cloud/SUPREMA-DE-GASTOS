"""Descriptive, scoped observations; never a calibrated forecast."""
import math
from datetime import date

MIN_OBSERVATIONS = 20  # Display floor, not proof of statistical validity.
EVIDENCE_VERSION = 'scoped_history_v1'


def historical_evidence(connection, ticker, signal, horizon=5, model_version=None,
                        feature_version=None, model_name=None):
    result = dict(available=False, confidence=None, level='no_disponible',
                  sample_size=0, direct_history=0, source='prediction_ledger_v3',
                  evidence_version=EVIDENCE_VERSION, horizon_sessions=horizon,
                  calibrated=False, notes=[])
    if signal not in {'COMPRAR', 'MANTENER', 'ESPERAR', 'SALIR', 'REDUCIR'} or not all(
            (model_version, feature_version, model_name)):
        result['notes'] = ['Sin contexto comparable de señal, plazo y versión del algoritmo.']
        return result
    rows = connection.execute('''
        SELECT p.emitted_at, p.expected_entry_session, r.entry_session, r.exit_session,
               r.net_return, r.positive_threshold, r.negative_threshold
        FROM predictions_v3 p JOIN prediction_results_v3 r USING(prediction_id)
        WHERE p.symbol=? AND p.signal=? AND p.horizon_sessions=?
          AND r.horizon_sessions=p.horizon_sessions AND r.status='VERIFIED'
          AND p.model_version=? AND p.feature_version=? AND p.model_name=?
        ORDER BY r.entry_session, p.emitted_at, p.prediction_id
    ''', (ticker.upper(), signal, horizon, model_version, feature_version, model_name)).fetchall()
    last_exit = None
    outcomes = []
    for row in rows:
        try:
            entry = date.fromisoformat(row['entry_session'])
            end = date.fromisoformat(row['exit_session'])
            emitted = date.fromisoformat(row['emitted_at'][:10])
            net, upper, lower = (float(row[key]) for key in
                                 ('net_return', 'positive_threshold', 'negative_threshold'))
            if (end < entry or emitted >= entry or
                    row['expected_entry_session'] != entry.isoformat() or
                    not all(map(math.isfinite, (net, upper, lower))) or not lower < 0 < upper):
                continue
        except (TypeError, ValueError):
            continue
        # Repeated scans and overlapping holding periods are not extra observations.
        if last_exit is not None and entry <= last_exit:
            continue
        last_exit = end
        outcomes.append(net > upper if signal in {'COMPRAR', 'MANTENER'} else
                        net < lower if signal in {'SALIR', 'REDUCIR'} else lower <= net <= upper)
    count = len(outcomes)
    result.update(sample_size=count, direct_history=count)
    result['notes'] = [
        f'{ticker.upper()} · {signal} · {horizon} sesiones · {count} periodos sin solapamiento.',
        'Frecuencia histórica descriptiva; no es probabilidad de ganancia ni de recuperación.',
        'No demuestra validación fuera de muestra ni independencia entre periodos.',
    ]
    if count >= MIN_OBSERVATIONS:
        result.update(available=True, confidence=round(100 * sum(outcomes) / count, 1),
                      level='descriptivo')
    else:
        result['notes'].append(f'Muestra insuficiente: mínimo de visualización {MIN_OBSERVATIONS}.')
    return result
