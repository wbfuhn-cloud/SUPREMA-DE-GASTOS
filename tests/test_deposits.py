import json
import os
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from src.database import LocalDatabaseManager
from src.deposits_view import build_deposit_report, build_reconciliation_summary, summarize_deposits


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

        # Filtro por método de pago TARJETA al 2026-12-15: agrupa SUPER (TARJETA 1200) + CFE (TRANSFERENCIA 600) = 1800
        expenses_card = self.db.get_expenses_in_range("2026-12-05", "2026-12-15", include_debt_loan=False)
        report_card = build_deposit_report(dep, expenses_card, cutoff_date="2026-12-15", payment_method="TARJETA")
        self.assertEqual(report_card["summary"]["total_spent"], 1800.0)
        self.assertEqual(report_card["summary"]["remaining_balance"], 700.0)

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
            self.assertIn(b"reconciliation-panel", r_page.data)

            # Vista HTML /transactions con selector y filtro de método
            r_tx = client.get("/transactions")
            self.assertEqual(r_tx.status_code, 200)
            self.assertIn(b"filter-method", r_tx.data)
            self.assertIn(b"handleMethodChange", r_tx.data)
        finally:
            server_mod.db_manager = original_db

    def test_reconciliation_and_move_expense_method(self):
        import src.server as server_mod
        original_db = server_mod.db_manager
        server_mod.db_manager = self.db
        try:
            # Depósitos: 2000 en EFECTIVO y 3000 en TRANSFERENCIA (total 5000)
            self.db.add_deposit({"date": "2026-12-05", "amount": 2000.0, "concept": "Caja Efectivo", "payment_method": "EFECTIVO"})
            self.db.add_deposit({"date": "2026-12-05", "amount": 3000.0, "concept": "Banco Transf", "payment_method": "TRANSFERENCIA"})

            # Gastos desde 2026-12-05 al 2026-12-15 (sin préstamos ni unconfirmed):
            # SUPER 1200 (TARJETA -> DIGITAL), GASOLINERA 800 (EFECTIVO), CFE 600 (TRANSFERENCIA -> DIGITAL)
            rec = build_reconciliation_summary(
                self.db.get_deposits(), self.db.get_all_expenses(), cutoff_date="2026-12-15", include_debt_loan=False
            )
            self.assertEqual(rec["efectivo"]["deposited"], 2000.0)
            self.assertEqual(rec["efectivo"]["spent"], 800.0)
            self.assertEqual(rec["efectivo"]["remaining"], 1200.0)
            self.assertEqual(rec["digital"]["deposited"], 3000.0)
            self.assertEqual(rec["digital"]["spent"], 1800.0)
            self.assertEqual(rec["digital"]["remaining"], 1200.0)
            self.assertEqual(rec["total"]["remaining"], 2400.0)

            # Mover SUPER (1200) de TARJETA -> EFECTIVO vía API /api/update-expense
            super_exp = [e for e in self.db.get_all_expenses() if e["merchant"] == "SUPER"][0]
            client = server_mod.app.test_client()
            r_upd = client.post("/api/update-expense", json={"id": super_exp["id"], "payment_method": "efectivo"})
            self.assertEqual(r_upd.status_code, 200)
            self.assertTrue(json.loads(r_upd.data)["success"])

            # Verificar cuadre actualizado vía /api/deposits
            r_list = client.get("/api/deposits?cutoff=2026-12-15")
            self.assertEqual(r_list.status_code, 200)
            rec2 = json.loads(r_list.data)["reconciliation"]
            self.assertEqual(rec2["efectivo"]["spent"], 2000.0)
            self.assertEqual(rec2["efectivo"]["remaining"], 0.0)
            self.assertEqual(rec2["digital"]["spent"], 600.0)
            self.assertEqual(rec2["digital"]["remaining"], 2400.0)

            # Filtro DIGITAL en informe de depósito
            dep_id = json.loads(r_list.data)["deposits"][0]["id"]
            r_dig = client.get(f"/api/deposits/{dep_id}/report?cutoff=2026-12-15&payment_method=DIGITAL")
            self.assertEqual(r_dig.status_code, 200)
            rep_dig = json.loads(r_dig.data)["report"]
            self.assertEqual(rep_dig["summary"]["total_spent"], 600.0)
        finally:
            server_mod.db_manager = original_db


if __name__ == "__main__":
    unittest.main()
