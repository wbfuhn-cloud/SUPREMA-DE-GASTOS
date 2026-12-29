import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from src.database import CloudflareDatabaseManager, DatabaseUnavailable, LocalDatabaseManager


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    month TEXT,
    week INTEGER,
    merchant TEXT,
    category TEXT,
    type TEXT DEFAULT 'Normal',
    details TEXT,
    total REAL DEFAULT 0,
    status TEXT DEFAULT 'pending',
    payment_method TEXT DEFAULT 'TARJETA'
);
"""


class TransactionsGlobalSearchTests(unittest.TestCase):
    def _create_temp_db(self, db_path: Path):
        with closing(sqlite3.connect(str(db_path))) as conn:
            conn.executescript(SCHEMA_SQL)
            # Crear 180 registros recientes en 2026 para simular que los antiguos quedan fuera de LIMIT 150
            for i in range(180):
                conn.execute(
                    """
                    INSERT INTO expenses (date, merchant, category, type, details, total, status, payment_method)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        '2026-12-01',
                        f'COMERCIO {i}',
                        'VARIOS',
                        'Normal',
                        f'Detalle {i}',
                        10.0,
                        'pending',
                        'TARJETA',
                    ),
                )
            # Dos coincidencias históricas fuera de los 150 más recientes (años 2024 y 2025)
            conn.execute(
                """
                INSERT INTO expenses (date, merchant, category, type, details, total, status, payment_method)
                VALUES ('2025-03-11', 'JUDIOS', 'INVERSION', 'Normal', 'PAGO TRAMITE DEPA', 35000.0, 'pending', 'TARJETA')
                """
            )
            conn.execute(
                """
                INSERT INTO expenses (date, merchant, category, type, details, total, status, payment_method)
                VALUES ('2024-01-15', 'OTRO LUGAR', 'CASA', 'Deuda', 'pago judios efectivo', 600.0, 'pending', 'EFECTIVO')
                """
            )
            conn.commit()
        return LocalDatabaseManager(str(db_path))

    def _close_db(self, db: LocalDatabaseManager):
        conn = getattr(db._local, 'conn', None)
        if conn is not None:
            conn.close()
            db._local.conn = None

    def test_search_expenses_finds_records_across_all_years_beyond_limit_150(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._create_temp_db(Path(tmp) / 'expenses.db')
            try:
                recent = db.get_expenses(limit=150)
                self.assertEqual(len(recent), 150)
                self.assertFalse(any('JUDIOS' in (r.get('merchant') or '').upper() for r in recent))

                results = db.search_expenses('judios')
                self.assertEqual(len(results), 2)
                years = sorted({r['date'][:4] for r in results}, reverse=True)
                self.assertEqual(years, ['2025', '2024'])

                cash_only = db.search_expenses('judios', payment_method='EFECTIVO')
                self.assertEqual(len(cash_only), 1)
                self.assertEqual(cash_only[0]['total'], 600.0)

                card_only = db.search_expenses('judios', payment_method='TARJETA')
                self.assertEqual(len(card_only), 1)
                self.assertEqual(card_only[0]['total'], 35000.0)

                by_id = db.search_expenses(f"#{results[0]['id']}")
                self.assertEqual(len(by_id), 1)
                self.assertEqual(by_id[0]['id'], results[0]['id'])
            finally:
                self._close_db(db)

    def test_cloudflare_search_expenses_uses_parameterized_sql(self):
        manager = CloudflareDatabaseManager('account', 'database', 'token')
        with patch.object(manager, '_query', return_value=[{'id': 42, 'merchant': 'JUDIOS'}]) as mock_query:
            results = manager.search_expenses('JUDIOS', payment_method='TARJETA')
        self.assertEqual(len(results), 1)
        sql, params = mock_query.call_args[0]
        self.assertIn("COALESCE(merchant, '')", sql)
        self.assertIn('ORDER BY date DESC, id DESC', sql)
        self.assertEqual(params, ['%judios%', '%judios%', '%judios%', '%judios%'])

    def test_api_transactions_search_endpoint(self):
        from src import server

        with tempfile.TemporaryDirectory() as tmp:
            db = self._create_temp_db(Path(tmp) / 'expenses.db')
            try:
                with patch.object(server, 'db_manager', db):
                    client = server.app.test_client()
                    res = client.get('/api/transactions/search?q=JUDIOS')
                    self.assertEqual(res.status_code, 200)
                    data = res.get_json()
                    self.assertTrue(data['success'])
                    self.assertEqual(data['count'], 2)
                    self.assertEqual(data['total'], 35600.0)
                    self.assertEqual(data['efectivo'], 600.0)
                    self.assertEqual(data['tarjeta'], 35000.0)
                    self.assertEqual(data['years_found'], [2025, 2024])
                    self.assertIn('AÑO 2025', data['rows_html'])
                    self.assertIn('AÑO 2024', data['rows_html'])
            finally:
                self._close_db(db)

    def test_api_transactions_search_falls_back_to_local_backup(self):
        from src import server

        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / 'database'
            db_dir.mkdir()
            db = self._create_temp_db(db_dir / 'expenses.db')
            self._close_db(db)
            with (
                patch.object(server, 'root_dir', tmp),
                patch.object(server.db_manager, 'search_expenses', side_effect=DatabaseUnavailable('offline')),
            ):
                client = server.app.test_client()
                res = client.get('/api/transactions/search?q=JUDIOS')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertTrue(data['success'])
                self.assertEqual(data['source'], 'local_backup')
                self.assertEqual(data['count'], 2)


if __name__ == '__main__':
    unittest.main()
