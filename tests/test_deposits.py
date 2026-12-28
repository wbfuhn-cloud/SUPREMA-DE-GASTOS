import json
import os
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from src.database import LocalDatabaseManager
from src.deposits_view import build_deposit_report, summarize_deposits


class TestDepositsFeature(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_deposits.db")
        self.db = LocalDatabaseManager(db_path=self.db_path)

        # Gastos de prueba en distintas fechas, métodos y tipos
        sample_expenses = [
            {"date": "2026-12-01", "payment_method": "TARJETA", "category": "COMIDA", "merchant": "ANTES", "details": "Previo al depósito", "total": 500.0, "type": "Normal", "status": "pending"},
            {"date": "2026-12-05", "payment_method": "TARJETA", "category": "COMIDA", "merchant": "SUPER", "details": "Despensa", "total": 1200.0, "type": "Normal", "status": "pending"},
            {"date": "2026-12-08", "payment_method": "EFECTIVO", "category": "TRANSPORTE", "merchant": "GASOLINERA", "details": "Gasolina", "total": 800.0, "type": "Normal", "status": "pending"},
            {"date": "2026-12-10", "payment_method": "TARJETA", "category": "OTRO", "merchant": "AMIGO", "details": "Préstamo", "total": 1000.0, "type": "Prestamo", "status": "pending"},
            {"date": "2026-12-11", "payment_method": "TARJETA", "category": "SALUD", "merchant": "FARMACIA", "details": "Sin confirmar", "total": 300.0, "type": "Normal", "status": "unconfirmed"},
            {"date": "2026-12-14", "payment_method": "TRANSFERENCIA", "category": "SERVICIOS", "merchant": "CFE", "details": "Luz", "total": 600.0, "type": "Normal", "status": "pending"},
        ]
        for exp in sample_expenses:
            ok, msg = self.db.add_expense(exp)
            self.assertTrue(ok, msg)

    def tearDown(self):
        conn = getattr(self.db._local, "conn", None)
        if conn is not None:
            conn.close()
            self.db._local.conn = None
        self.tmpdir.cleanup()

    def test_deposit_crud_and_report_math(self):
        ok, msg = self.db.add_deposit({
            "date": "2026-12-05",
            "amount": 2500.0,
            "concept": "Quincena Dic",
            "payment_method": "TRANSFERENCIA",
            "notes": "Nómina",
        })
        self.assertTrue(ok, msg)

        deposits = self.db.get_deposits()
        self.assertEqual(len(deposits), 1)
        dep = deposits[0]
        self.assertEqual(dep["concept"], "QUINCENA DIC")
        self.assertEqual(dep["amount"], 2500.0)

        # Corte al 2026-12-10 (sin deudas/préstamos): incluye SUPER (1200) + GASOLINERA (800) = 2000; saldo = 500
        expenses = self.db.get_expenses_in_range("2026-12-05", "2026-12-10", include_debt_loan=False)
        report = build_deposit_report(dep, expenses, cutoff_date="2026-12-10", include_debt_loan=False)
        self.assertEqual(report["summary"]["total_spent"], 2000.0)
        self.assertEqual(report["summary"]["remaining_balance"], 500.0)
        self.assertFalse(report["summary"]["is_overdraft"])
        self.assertEqual(report["summary"]["consumed_pct"], 80.0)
        self.assertEqual(len(report["expenses"]), 2)
        self.assertEqual(report["expenses"][0]["running_balance"], 1300.0)
        self.assertEqual(report["expenses"][1]["running_balance"], 500.0)

        # Corte al 2026-12-15: incluye CFE (600) -> gastado 2600 -> sobregiro -100
        expenses_full = self.db.get_expenses_in_range("2026-12-05", "2026-12-15", include_debt_loan=False)
        report_full = build_deposit_report(dep, expenses_full, cutoff_date="2026-12-15")
        self.assertEqual(report_full["summary"]["total_spent"], 2600.0)
        self.assertEqual(report_full["summary"]["remaining_balance"], -100.0)
        self.assertTrue(report_full["summary"]["is_overdraft"])

        # Filtro por método de pago TARJETA al 2026-12-15: solo SUPER (1200)
        expenses_card = self.db.get_expenses_in_range("2026-12-05", "2026-12-15", payment_method="TARJETA", include_debt_loan=False)
        report_card = build_deposit_report(dep, expenses_card, cutoff_date="2026-12-15", payment_method="TARJETA")
        self.assertEqual(report_card["summary"]["total_spent"], 1200.0)
        self.assertEqual(report_card["summary"]["remaining_balance"], 1300.0)

        # Incluir préstamos al 2026-12-10: 1200 + 800 + 1000 = 3000
        expenses_debt = self.db.get_expenses_in_range("2026-12-05", "2026-12-10", include_debt_loan=True)
        report_debt = build_deposit_report(dep, expenses_debt, cutoff_date="2026-12-10", include_debt_loan=True)
        self.assertEqual(report_debt["summary"]["total_spent"], 3000.0)
        self.assertEqual(report_debt["summary"]["remaining_balance"], -500.0)

        # Update & Delete
        ok, _ = self.db.update_deposit(dep["id"], {"amount": 3000.0, "concept": "Quincena Ajustada"})
        self.assertTrue(ok)
        updated = self.db.get_deposit(dep["id"])
        self.assertEqual(updated["amount"], 3000.0)
        self.assertEqual(updated["concept"], "QUINCENA AJUSTADA")

        ok, _ = self.db.delete_deposit(dep["id"])
        self.assertTrue(ok)
        self.assertIsNone(self.db.get_deposit(dep["id"]))

    def test_summarize_deposits(self):
        self.db.add_deposit({"date": "2026-12-05", "amount": 5000.0, "concept": "Fondo", "payment_method": "TARJETA"})
        summary = summarize_deposits(self.db.get_deposits(), self.db.get_all_expenses(), today_str="2026-12-15")
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["spent_to_date"], 2600.0)
        self.assertEqual(summary[0]["remaining_to_date"], 2400.0)

    def test_flask_endpoints(self):
        import src.server as server_mod
        original_db = server_mod.db_manager
        server_mod.db_manager = self.db
        try:
            client = server_mod.app.test_client()

            # Crear depósito vía API
            r_post = client.post("/api/deposits", json={
                "date": "2026-12-05",
                "amount": 4000.0,
                "concept": "Anticipo Proyecto",
                "payment_method": "TRANSFERENCIA",
                "notes": "Folio 123",
            })
            self.assertEqual(r_post.status_code, 201)
            self.assertTrue(json.loads(r_post.data)["success"])

            # Listar vía API
            r_list = client.get("/api/deposits?cutoff=2026-12-15")
            self.assertEqual(r_list.status_code, 200)
            list_data = json.loads(r_list.data)
            self.assertEqual(list_data["count"], 1)
            dep_id = list_data["deposits"][0]["id"]

            # Generar informe a fecha específica
            r_rep = client.get(f"/api/deposits/{dep_id}/report?cutoff=2026-12-10")
            self.assertEqual(r_rep.status_code, 200)
            rep = json.loads(r_rep.data)["report"]
            self.assertEqual(rep["summary"]["total_spent"], 2000.0)
            self.assertEqual(rep["summary"]["remaining_balance"], 2000.0)

            # Vista HTML /deposits
            r_page = client.get("/deposits")
            self.assertEqual(r_page.status_code, 200)
            self.assertIn(b"ANTICIPO PROYECTO", r_page.data)
        finally:
            server_mod.db_manager = original_db


if __name__ == "__main__":
    unittest.main()
