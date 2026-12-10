"""
failure_learner.py — Motor de aprendizaje por fracaso.

Cuando una predicción de COMPRA resulta en pérdida al día siguiente,
este módulo:
  1. Clasifica la severidad del fracaso
  2. Extrae las condiciones exactas del momento de la recomendación
  3. Genera un hash del patrón para agrupar fracasos similares
  4. Registra el fracaso en failure_log
  5. Si el mismo patrón falla >= FAILURE_THRESHOLD veces -> crea exclusion_rule
  6. Ajusta los pesos adaptativos proporcionalmente a la severidad
"""

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

FAILURE_THRESHOLD = 3            # Fracasos antes de crear regla de exclusión
LOOKBACK_DAYS = 30               # Ventana para buscar patrones
RULE_EXPIRY_DAYS = 30            # Días de vigencia de una regla
CATASTROPHIC_COOLDOWN_DAYS = 14  # Bloqueo temporal tras fracaso catastrófico

PENALTY_FACTORS = {
    'MILD':         0.93,   # Reduce peso 7%
    'SEVERE':       0.82,   # Reduce peso 18%
    'CATASTROPHIC': 0.70,   # Reduce peso 30%
}

THRESHOLDS = {
    'MILD':         (-5.0,  -2.0),
    'SEVERE':       (-15.0, -5.0),
    'CATASTROPHIC': (None,  -15.0),
}


@dataclass
class FailureReport:
    """Resultado del análisis de un fracaso individual."""
    prediction_id: str
    ticker: str
    sector: str
    signal: str
    entry_price: float
    exit_price: float
    change_pct: float
    severity: str
    penalty_factor: float
    conditions: dict
    pattern_hash: str
    active_indicators: list
    indicators_penalized: int = 0
    exclusion_rule_created: bool = False
    exclusion_rule_id: Optional[int] = None
    similar_failures_count: int = 0


@dataclass
class ExclusionCheck:
    """Resultado de verificar si un ticker/patrón está bloqueado."""
    blocked: bool
    rules_matched: list = field(default_factory=list)
    degraded_signal: str = ''
    reasons: list = field(default_factory=list)


class FailureLearner:
    """
    Motor de aprendizaje por fracaso.
    """

    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        self._shared_conn = None
        if self.db_path == ":memory:":
            self._shared_conn = sqlite3.connect(":memory:", timeout=15)
            self._shared_conn.row_factory = sqlite3.Row
        self._ensure_tables()

    def _get_conn(self) -> sqlite3.Connection:
        if self._shared_conn:
            return self._shared_conn
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _ensure_tables(self):
        """Crea las tablas si no existen (idempotente)."""
        conn = self._get_conn()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS failure_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    prediction_id TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    sector TEXT,
                    signal TEXT NOT NULL,
                    scan_date TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    change_pct REAL NOT NULL,
                    severity TEXT NOT NULL
                        CHECK(severity IN ('MILD','SEVERE','CATASTROPHIC')),
                    rsi_at_rec REAL,
                    rsi_zone TEXT,
                    macd_hist_at_rec REAL,
                    macd_direction TEXT,
                    vol_ratio_at_rec REAL,
                    volume_anomaly INTEGER DEFAULT 0,
                    bb_position TEXT,
                    volatility_pct REAL,
                    volatility_high INTEGER DEFAULT 0,
                    score_at_rec REAL,
                    regime_at_rec TEXT,
                    pattern_hash TEXT NOT NULL,
                    active_indicators_json TEXT,
                    penalty_applied REAL DEFAULT 0,
                    indicators_penalized INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(prediction_id, ticker)
                );
                CREATE INDEX IF NOT EXISTS idx_failure_ticker
                    ON failure_log(ticker);
                CREATE INDEX IF NOT EXISTS idx_failure_pattern
                    ON failure_log(pattern_hash);
                CREATE INDEX IF NOT EXISTS idx_failure_severity
                    ON failure_log(severity);
                CREATE INDEX IF NOT EXISTS idx_failure_date
                    ON failure_log(scan_date);

                CREATE TABLE IF NOT EXISTS exclusion_rules (
                    rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pattern_hash TEXT UNIQUE NOT NULL,
                    ticker TEXT,
                    sector TEXT,
                    signal_blocked TEXT NOT NULL DEFAULT 'COMPRAR',
                    condition_json TEXT NOT NULL,
                    description TEXT NOT NULL,
                    failure_count INTEGER DEFAULT 0,
                    total_loss_pct REAL DEFAULT 0,
                    avg_loss_pct REAL DEFAULT 0,
                    active INTEGER DEFAULT 1,
                    confidence REAL DEFAULT 0.5,
                    times_triggered INTEGER DEFAULT 0,
                    times_saved INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_triggered TIMESTAMP,
                    expires_at TIMESTAMP,
                    created_by TEXT DEFAULT 'failure_learner',
                    deactivation_reason TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_exclusion_active
                    ON exclusion_rules(active, signal_blocked);
                CREATE INDEX IF NOT EXISTS idx_exclusion_ticker
                    ON exclusion_rules(ticker);
                CREATE INDEX IF NOT EXISTS idx_exclusion_expires
                    ON exclusion_rules(expires_at);
            """)
            conn.commit()
        finally:
            if not self._shared_conn:
                conn.close()

    def analyze_failure(
        self,
        prediction_id: str,
        ticker: str,
        sector: str,
        signal: str,
        scan_date: str,
        entry_price: float,
        exit_price: float,
        features: dict[str, Any],
        active_indicators: list[str],
        regime: str = 'DESCONOCIDO',
    ) -> Optional[FailureReport]:
        """Analiza una predicción fallida. Retorna None si no es fracaso."""
        if entry_price <= 0 or exit_price <= 0:
            return None

        change_pct = (exit_price / entry_price - 1.0) * 100.0

        if change_pct > -2.0:
            return None

        severity = self._classify_severity(change_pct)
        penalty_factor = PENALTY_FACTORS[severity]

        conditions = self._extract_conditions(features, regime)
        pattern_hash = self._hash_pattern(ticker, conditions)

        self._record_failure(
            prediction_id, ticker, sector, signal, scan_date,
            entry_price, exit_price, change_pct, severity,
            features, conditions, pattern_hash, active_indicators,
            penalty_factor,
        )

        similar_count = self._count_similar_failures(pattern_hash)

        exclusion_rule_id = None
        exclusion_created = False
        if similar_count >= FAILURE_THRESHOLD:
            exclusion_rule_id = self._create_or_update_exclusion(
                pattern_hash, ticker, sector, signal,
                conditions, similar_count, change_pct,
            )
            exclusion_created = exclusion_rule_id is not None

        report = FailureReport(
            prediction_id=prediction_id,
            ticker=ticker,
            sector=sector,
            signal=signal,
            entry_price=entry_price,
            exit_price=exit_price,
            change_pct=round(change_pct, 2),
            severity=severity,
            penalty_factor=penalty_factor,
            conditions=conditions,
            pattern_hash=pattern_hash,
            active_indicators=active_indicators,
            similar_failures_count=similar_count,
            exclusion_rule_created=exclusion_created,
            exclusion_rule_id=exclusion_rule_id,
        )

        emoji = {'MILD': '🟠', 'SEVERE': '🔴', 'CATASTROPHIC': '💀'}
        logger.warning(
            "%s FRACASO %s: %s cayó %.1f%% (entrada=%.2f, salida=%.2f). "
            "Patrón visto %d veces. %s",
            emoji.get(severity, '❓'), severity, ticker, change_pct,
            entry_price, exit_price, similar_count,
            "-> REGLA DE EXCLUSIÓN CREADA" if exclusion_created else "",
        )

        return report

    def _classify_severity(self, change_pct: float) -> str:
        if change_pct <= -15.0:
            return 'CATASTROPHIC'
        elif change_pct <= -5.0:
            return 'SEVERE'
        else:
            return 'MILD'

    def _extract_conditions(self, features: dict, regime: str) -> dict:
        rsi = float(features.get('rsi', 50) or 50)
        macd_hist = float(features.get('macd_histogram', 0)
                          or features.get('macd_hist', 0) or 0)
        vol_ratio = float(features.get('volume_ratio', 1)
                          or features.get('vol_ratio', 1) or 1)
        volatility = float(features.get('volatility_pct', 0) or 0)

        bb_upper = float(features.get('bb_upper', 0) or 0)
        bb_lower = float(features.get('bb_lower', 0) or 0)
        price = float(features.get('price', 0)
                      or features.get('price_at_rec', 0) or 1)

        bb_range = bb_upper - bb_lower
        if bb_range > 0 and price > 0:
            bb_pct = (price - bb_lower) / bb_range
        else:
            bb_pct = 0.5

        return {
            'rsi_zone': (
                'overbought' if rsi > 70
                else 'oversold' if rsi < 30
                else 'high_neutral' if rsi > 60
                else 'low_neutral' if rsi < 40
                else 'neutral'
            ),
            'rsi_value': round(rsi, 1),
            'macd_direction': 'bearish' if macd_hist < 0 else 'bullish',
            'macd_hist_value': round(macd_hist, 4),
            'volume_anomaly': vol_ratio > 2.0,
            'volume_low': vol_ratio < 0.5,
            'vol_ratio_value': round(vol_ratio, 2),
            'bb_position': (
                'above_upper' if bb_pct > 0.95
                else 'near_upper' if bb_pct > 0.80
                else 'below_lower' if bb_pct < 0.05
                else 'near_lower' if bb_pct < 0.20
                else 'middle'
            ),
            'bb_pct': round(bb_pct, 3),
            'volatility_high': volatility > 5.0,
            'volatility_extreme': volatility > 10.0,
            'volatility_value': round(volatility, 2),
            'regime': regime or 'DESCONOCIDO',
        }

    def _hash_pattern(self, ticker: str, conditions: dict) -> str:
        pattern_key = {
            'ticker': ticker.upper(),
            'rsi_zone': conditions['rsi_zone'],
            'macd_direction': conditions['macd_direction'],
            'bb_position': conditions['bb_position'],
            'volume_anomaly': conditions['volume_anomaly'],
            'volatility_high': conditions['volatility_high'],
            'regime': conditions['regime'],
        }
        raw = json.dumps(pattern_key, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def _record_failure(
        self, prediction_id, ticker, sector, signal, scan_date,
        entry_price, exit_price, change_pct, severity,
        features, conditions, pattern_hash, active_indicators,
        penalty_factor,
    ):
        conn = self._get_conn()
        try:
            conn.execute("""
                INSERT OR REPLACE INTO failure_log (
                    prediction_id, ticker, sector, signal, scan_date,
                    entry_price, exit_price, change_pct, severity,
                    rsi_at_rec, rsi_zone, macd_hist_at_rec, macd_direction,
                    vol_ratio_at_rec, volume_anomaly, bb_position,
                    volatility_pct, volatility_high, score_at_rec,
                    regime_at_rec, pattern_hash, active_indicators_json,
                    penalty_applied, indicators_penalized
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?
                )
            """, (
                prediction_id, ticker, sector, signal, scan_date,
                entry_price, exit_price, round(change_pct, 4), severity,
                conditions.get('rsi_value'),
                conditions.get('rsi_zone'),
                conditions.get('macd_hist_value'),
                conditions.get('macd_direction'),
                conditions.get('vol_ratio_value'),
                int(conditions.get('volume_anomaly', False)),
                conditions.get('bb_position'),
                conditions.get('volatility_value'),
                int(conditions.get('volatility_high', False)),
                float(features.get('score', 0) or 0),
                conditions.get('regime'),
                pattern_hash,
                json.dumps(active_indicators),
                penalty_factor,
                len(active_indicators),
            ))
            conn.commit()
        except Exception as e:
            logger.error("Error registrando fracaso para %s: %s", ticker, e)
        finally:
            if not self._shared_conn:
                conn.close()

    def _count_similar_failures(self, pattern_hash: str) -> int:
        conn = self._get_conn()
        try:
            cutoff = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime('%Y-%m-%d')
            row = conn.execute("""
                SELECT COUNT(*) AS cnt FROM failure_log
                WHERE pattern_hash = ? AND scan_date >= ?
            """, (pattern_hash, cutoff)).fetchone()
            return row['cnt'] if row else 0
        finally:
            if not self._shared_conn:
                conn.close()

    def _create_or_update_exclusion(
        self, pattern_hash, ticker, sector, signal,
        conditions, failure_count, latest_change_pct,
    ) -> Optional[int]:
        conn = self._get_conn()
        try:
            existing = conn.execute(
                "SELECT rule_id, failure_count, total_loss_pct FROM exclusion_rules WHERE pattern_hash = ?",
                (pattern_hash,)
            ).fetchone()

            expires = (datetime.now() + timedelta(days=RULE_EXPIRY_DAYS)).isoformat()

            desc_parts = [f"Bloquear {signal} para {ticker}"]
            if conditions.get('rsi_zone') in ('overbought',):
                desc_parts.append("RSI en sobrecompra (>70)")
            if conditions.get('macd_direction') == 'bearish':
                desc_parts.append("MACD bajista")
            if conditions.get('bb_position') in ('above_upper', 'near_upper'):
                desc_parts.append("precio cerca/arriba de BB superior")
            if conditions.get('volatility_high'):
                desc_parts.append("volatilidad alta (>5%)")
            if conditions.get('regime') == 'BAJISTA':
                desc_parts.append("mercado bajista")
            description = " cuando: " + ", ".join(desc_parts[1:]) if len(desc_parts) > 1 else desc_parts[0]
            description = desc_parts[0] + description

            condition_zones = {
                k: v for k, v in conditions.items()
                if not k.endswith('_value')
            }

            if existing:
                new_count = existing['failure_count'] + 1
                new_loss = existing['total_loss_pct'] + latest_change_pct
                conn.execute("""
                    UPDATE exclusion_rules SET
                        failure_count = ?,
                        total_loss_pct = ?,
                        avg_loss_pct = ?,
                        confidence = MIN(0.95, confidence + 0.05),
                        active = 1,
                        expires_at = ?,
                        deactivation_reason = NULL
                    WHERE rule_id = ?
                """, (
                    new_count,
                    round(new_loss, 2),
                    round(new_loss / new_count, 2),
                    expires,
                    existing['rule_id'],
                ))
                conn.commit()
                logger.info(
                    "Regla de exclusión #%d actualizada: %s (%d fracasos)",
                    existing['rule_id'], description, new_count,
                )
                return existing['rule_id']
            else:
                cursor = conn.execute("""
                    INSERT INTO exclusion_rules (
                        pattern_hash, ticker, sector, signal_blocked,
                        condition_json, description, failure_count,
                        total_loss_pct, avg_loss_pct, confidence,
                        expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    pattern_hash, ticker, sector, signal,
                    json.dumps(condition_zones, sort_keys=True),
                    description,
                    failure_count,
                    round(latest_change_pct * failure_count, 2),
                    round(latest_change_pct, 2),
                    min(0.95, 0.50 + failure_count * 0.05),
                    expires,
                ))
                conn.commit()
                rule_id = cursor.lastrowid
                logger.warning(
                    "NUEVA regla de exclusión #%d creada: %s",
                    rule_id, description,
                )
                return rule_id
        except Exception as e:
            logger.error("Error creando regla de exclusión: %s", e)
            return None
        finally:
            if not self._shared_conn:
                conn.close()

    def check_exclusions(
        self, ticker: str, signal: str, features: dict,
        regime: str = 'DESCONOCIDO',
    ) -> ExclusionCheck:
        """Verifica si existe una regla de exclusión activa."""
        conditions = self._extract_conditions(features, regime)
        pattern_hash = self._hash_pattern(ticker, conditions)

        conn = self._get_conn()
        try:
            now = datetime.now().isoformat()

            rows = conn.execute("""
                SELECT * FROM exclusion_rules
                WHERE active = 1
                  AND signal_blocked = ?
                  AND (expires_at IS NULL OR expires_at > ?)
                  AND (
                      pattern_hash = ?
                      OR (ticker = ? AND pattern_hash IS NOT NULL)
                  )
                ORDER BY confidence DESC
            """, (signal, now, pattern_hash, ticker.upper())).fetchall()

            if not rows:
                return ExclusionCheck(blocked=False)

            rules = [dict(r) for r in rows]
            reasons = [r['description'] for r in rules]

            for r in rules:
                conn.execute("""
                    UPDATE exclusion_rules
                    SET times_triggered = times_triggered + 1,
                        last_triggered = ?
                    WHERE rule_id = ?
                """, (now, r['rule_id']))
            conn.commit()

            max_confidence = max(r['confidence'] for r in rules)
            if max_confidence >= 0.80:
                degraded = 'SIN SEÑAL'
            elif max_confidence >= 0.60:
                degraded = 'ESPERAR'
            else:
                degraded = signal

            return ExclusionCheck(
                blocked=max_confidence >= 0.60,
                rules_matched=rules,
                degraded_signal=degraded,
                reasons=reasons,
            )
        finally:
            if not self._shared_conn:
                conn.close()

    def confirm_rule_saved(self, rule_id: int, actual_change_pct: float):
        if actual_change_pct < 0:
            conn = self._get_conn()
            try:
                conn.execute("""
                    UPDATE exclusion_rules
                    SET times_saved = times_saved + 1,
                        confidence = MIN(0.99, confidence + 0.02)
                    WHERE rule_id = ?
                """, (rule_id,))
                conn.commit()
            finally:
                conn.close()

    def expire_rules(self) -> int:
        conn = self._get_conn()
        try:
            now = datetime.now().isoformat()
            cursor = conn.execute("""
                UPDATE exclusion_rules
                SET active = 0, deactivation_reason = 'EXPIRED'
                WHERE active = 1 AND expires_at IS NOT NULL AND expires_at <= ?
            """, (now,))
            expired = cursor.rowcount
            conn.commit()
            if expired:
                logger.info("%d regla(s) de exclusión expiradas y desactivadas.", expired)
            return expired
        finally:
            if not self._shared_conn:
                conn.close()

    def get_active_rules(self) -> list[dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute("""
                SELECT * FROM exclusion_rules
                WHERE active = 1
                ORDER BY confidence DESC, failure_count DESC
            """).fetchall()
            return [dict(r) for r in rows]
        finally:
            if not self._shared_conn:
                conn.close()

    def get_failure_stats(self) -> dict:
        conn = self._get_conn()
        try:
            total = conn.execute("SELECT COUNT(*) FROM failure_log").fetchone()[0]
            by_severity = {}
            for row in conn.execute(
                "SELECT severity, COUNT(*) AS cnt, AVG(change_pct) AS avg_loss "
                "FROM failure_log GROUP BY severity"
            ).fetchall():
                by_severity[row['severity']] = {
                    'count': row['cnt'],
                    'avg_loss_pct': round(row['avg_loss'], 2),
                }
            active_rules = conn.execute(
                "SELECT COUNT(*) FROM exclusion_rules WHERE active=1"
            ).fetchone()[0]
            total_saved = conn.execute(
                "SELECT SUM(times_saved) FROM exclusion_rules WHERE active=1"
            ).fetchone()[0] or 0

            return {
                'total_failures': total,
                'by_severity': by_severity,
                'active_exclusion_rules': active_rules,
                'total_times_saved': total_saved,
            }
        finally:
            if not self._shared_conn:
                conn.close()

    def get_recent_failures(self, limit: int = 20) -> list[dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute("""
                SELECT ticker, scan_date, change_pct, severity,
                       rsi_zone, macd_direction, bb_position,
                       regime_at_rec, pattern_hash
                FROM failure_log
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            if not self._shared_conn:
                conn.close()
