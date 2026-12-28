from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional


def _parse_iso_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        return datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    except ValueError:
        return None


def format_date_es(date_str: str) -> str:
    dt = _parse_iso_date(date_str)
    if not dt:
        return str(date_str or "—")
    months = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
    return f"{dt.day:02d} {months[dt.month - 1]} {dt.year}"


def build_deposit_report(
    deposit: Dict,
    expenses: List[Dict],
    cutoff_date: Optional[str] = None,
    payment_method: Optional[str] = None,
    include_debt_loan: bool = False,
) -> Dict:
    """
    Construye un informe cronológico de rendición de cuentas para un depósito,
    calculando gastos desde la fecha del depósito hasta la fecha de corte.
    """
    start_date = str(deposit.get("date") or datetime.now().strftime("%Y-%m-%d"))[:10]
    end_date = str(cutoff_date or datetime.now().strftime("%Y-%m-%d"))[:10]
    deposit_amount = round(float(deposit.get("amount") or 0.0), 2)

    method_filter = str(payment_method or "").strip().upper()
    if method_filter in ("", "TODOS", "ALL"):
        method_filter = ""

    filtered: List[Dict] = []
    for e in expenses or []:
        if e.get("status") == "unconfirmed":
            continue
        edate = str(e.get("date") or "")[:10]
        if not edate or edate < start_date or edate > end_date:
            continue
        etype = str(e.get("type") or "Normal")
        if not include_debt_loan and etype in ("Prestamo", "Deuda"):
            continue
        emethod = str(e.get("payment_method") or "").strip().upper()
        if method_filter and emethod != method_filter:
            continue
        filtered.append(e)

    # Orden cronológico ascendente (fecha, luego id) para calcular saldo corrido
    filtered.sort(key=lambda x: (str(x.get("date") or "")[:10], int(x.get("id") or 0)))

    running_spent = 0.0
    ledger_rows: List[Dict] = []
    cat_agg: Dict[str, Dict] = defaultdict(lambda: {"total": 0.0, "count": 0})
    merchant_agg: Dict[str, Dict] = defaultdict(lambda: {"total": 0.0, "count": 0})

    for e in filtered:
        amount = round(float(e.get("total") or 0.0), 2)
        running_spent = round(running_spent + amount, 2)
        running_balance = round(deposit_amount - running_spent, 2)

        cat = str(e.get("category") or "OTRO").strip().upper() or "OTRO"
        merchant = str(e.get("merchant") or "SIN COMERCIO").strip().upper() or "SIN COMERCIO"

        cat_agg[cat]["total"] = round(cat_agg[cat]["total"] + amount, 2)
        cat_agg[cat]["count"] += 1
        merchant_agg[merchant]["total"] = round(merchant_agg[merchant]["total"] + amount, 2)
        merchant_agg[merchant]["count"] += 1

        ledger_rows.append({
            "id": e.get("id"),
            "date": str(e.get("date") or "")[:10],
            "date_label": format_date_es(str(e.get("date") or "")),
            "merchant": merchant,
            "category": cat,
            "payment_method": str(e.get("payment_method") or "TARJETA").strip().upper(),
            "type": str(e.get("type") or "Normal"),
            "details": str(e.get("details") or "").strip(),
            "total": amount,
            "running_spent": running_spent,
            "running_balance": running_balance,
        })

    total_spent = round(running_spent, 2)
    remaining_balance = round(deposit_amount - total_spent, 2)
    consumed_pct = round((total_spent / deposit_amount) * 100.0, 1) if deposit_amount > 0 else 0.0

    start_dt = _parse_iso_date(start_date)
    end_dt = _parse_iso_date(end_date)
    if start_dt and end_dt and end_dt >= start_dt:
        days_elapsed = (end_dt - start_dt).days + 1
    else:
        days_elapsed = 0
    daily_burn_rate = round(total_spent / days_elapsed, 2) if days_elapsed > 0 else 0.0

    by_category = []
    for cat, stats in sorted(cat_agg.items(), key=lambda kv: kv[1]["total"], reverse=True):
        by_category.append({
            "category": cat,
            "total": stats["total"],
            "count": stats["count"],
            "pct_of_spent": round((stats["total"] / total_spent) * 100.0, 1) if total_spent > 0 else 0.0,
            "pct_of_deposit": round((stats["total"] / deposit_amount) * 100.0, 1) if deposit_amount > 0 else 0.0,
        })

    top_merchants = [
        {"merchant": m, "total": s["total"], "count": s["count"]}
        for m, s in sorted(merchant_agg.items(), key=lambda kv: kv[1]["total"], reverse=True)[:5]
    ]

    return {
        "deposit": {
            "id": deposit.get("id"),
            "date": start_date,
            "date_label": format_date_es(start_date),
            "amount": deposit_amount,
            "concept": str(deposit.get("concept") or "DEPÓSITO").strip().upper(),
            "payment_method": str(deposit.get("payment_method") or "TRANSFERENCIA").strip().upper(),
            "notes": str(deposit.get("notes") or "").strip(),
        },
        "filters": {
            "start_date": start_date,
            "cutoff_date": end_date,
            "cutoff_label": format_date_es(end_date),
            "payment_method": method_filter or "TODOS",
            "include_debt_loan": bool(include_debt_loan),
        },
        "summary": {
            "deposit_amount": deposit_amount,
            "total_spent": total_spent,
            "remaining_balance": remaining_balance,
            "consumed_pct": consumed_pct,
            "is_overdraft": remaining_balance < 0,
            "expense_count": len(ledger_rows),
            "days_elapsed": days_elapsed,
            "daily_burn_rate": daily_burn_rate,
            "invalid_range": bool(end_date < start_date),
        },
        "by_category": by_category,
        "top_merchants": top_merchants,
        "expenses": ledger_rows,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def summarize_deposits(deposits: List[Dict], expenses: List[Dict], today_str: Optional[str] = None) -> List[Dict]:
    """Agrega un resumen rápido (gastado hasta hoy y saldo) a cada depósito para la lista."""
    cutoff = str(today_str or datetime.now().strftime("%Y-%m-%d"))[:10]
    enriched = []
    for d in deposits or []:
        rep = build_deposit_report(d, expenses, cutoff_date=cutoff, payment_method=None, include_debt_loan=False)
        enriched.append({
            **rep["deposit"],
            "spent_to_date": rep["summary"]["total_spent"],
            "remaining_to_date": rep["summary"]["remaining_balance"],
            "consumed_pct": rep["summary"]["consumed_pct"],
            "is_overdraft": rep["summary"]["is_overdraft"],
            "expense_count": rep["summary"]["expense_count"],
        })
    return enriched
