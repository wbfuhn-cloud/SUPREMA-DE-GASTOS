"""
Módulo: homologar_2025.py
Descripción: Homologa los gastos del año 2025 desde DATA 2025/2025.xlsx hacia Cloudflare D1 y SQLite local.
Autor: Antigravity
Última modificación: 2026-12-29
Versión: 1.0
"""
import argparse
import logging
import os
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

import openpyxl

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.database import CloudflareDatabaseManager, get_database_manager

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

EXCEL_DEFAULT_PATH = ROOT_DIR / 'DATA 2025' / '2025.xlsx'
SQLITE_DEFAULT_PATH = ROOT_DIR / 'database' / 'expenses.db'
STAGING_PROJECT = 'HOMOLOGACION_2025_STAGING'
FINAL_PROJECT = 'GASTO CORRIENTE'

MONTH_MAP: Dict[str, Tuple[int, str]] = {
    'ENERO': (1, 'ENERO'),
    'FEBRERO': (2, 'FEBRERO'),
    'MARZO': (3, 'MARZO'),
    'MARXO': (3, 'MARZO'),
    'ABRIL': (4, 'ABRIL'),
    'MAYO': (5, 'MAYO'),
    'JUNIO': (6, 'JUNIO'),
    'JUINIO': (6, 'JUNIO'),
    'JULIO': (7, 'JULIO'),
    'AGOSTO': (8, 'AGOSTO'),
    'SEPTIEMBRE': (9, 'SEPTIEMBRE'),
    'OCTUBRE': (10, 'OCTUBRE'),
    'OCTIBRE': (10, 'OCTUBRE'),
    'NOVIEMBRE': (11, 'NOVIEMBRE'),
    'NOVIMEBRE': (11, 'NOVIEMBRE'),
    'DICIEMBRE': (12, 'DICIEMBRE'),
    'DCIEMBRE': (12, 'DICIEMBRE'),
    'DICIMEBRE': (12, 'DICIEMBRE'),
    'DICMEBRE': (12, 'DICIEMBRE'),
    'DICIEMRBE': (12, 'DICIEMBRE'),
}


def parse_excel_2025(excel_path: Path) -> Tuple[List[Dict], Dict]:
    if not excel_path.is_file():
        raise FileNotFoundError(f'No se encontró el archivo Excel: {excel_path}')

    wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
    try:
        if 'GASTO CORRIENTE' not in wb.sheetnames:
            raise ValueError(f"Hoja 'GASTO CORRIENTE' no encontrada en {wb.sheetnames}")
        ws = wb['GASTO CORRIENTE']
        raw_rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    records: List[Dict] = []
    skipped_zero: List[Dict] = []
    typo_fixes = Counter()
    empty_methods_fixed = 0
    extra_notes_merged = 0

    for row_idx, r in enumerate(raw_rows[2:], start=3):
        vals = r[1:9]
        if all(v is None or str(v).strip() == '' for v in vals):
            continue

        dia_raw, mes_raw, sem_raw, metodo_raw, concepto_raw, lugar_raw, desc_raw, costo_raw = vals

        try:
            total = round(float(costo_raw), 2) if costo_raw is not None else 0.0
        except (TypeError, ValueError) as exc:
            raise ValueError(f'Fila {row_idx}: costo inválido {costo_raw!r}') from exc

        # Regla aprobada #2: excluir filas con costo <= 0 o vacío (no suman)
        if total <= 0:
            skipped_zero.append({
                'excel_row': row_idx,
                'dia': dia_raw,
                'mes': mes_raw,
                'lugar': lugar_raw,
                'desc': desc_raw,
                'costo': costo_raw,
            })
            continue

        mes_key = str(mes_raw or '').strip().upper()
        if mes_key not in MONTH_MAP:
            raise ValueError(f'Fila {row_idx}: mes no reconocido {mes_raw!r}')
        month_num, canonical_month = MONTH_MAP[mes_key]
        if mes_key != canonical_month:
            typo_fixes[f'{mes_key}->{canonical_month}'] += 1

        day_num = int(dia_raw)
        dt = datetime(2025, month_num, day_num)
        date_str = dt.strftime('%Y-%m-%d')

        try:
            week_num = int(sem_raw)
            if not (1 <= week_num <= 53):
                week_num = dt.isocalendar()[1]
        except (TypeError, ValueError):
            week_num = dt.isocalendar()[1]

        # Regla aprobada #1: método vacío -> TARJETA; EFEC -> EFECTIVO; TARJ -> TARJETA
        metodo_clean = str(metodo_raw or '').strip().upper()
        if not metodo_clean:
            payment_method = 'TARJETA'
            empty_methods_fixed += 1
        elif metodo_clean in ('EFEC', 'EFECTIVO'):
            payment_method = 'EFECTIVO'
        elif metodo_clean in ('TARJ', 'TARJETA'):
            payment_method = 'TARJETA'
        else:
            raise ValueError(f'Fila {row_idx}: método no reconocido {metodo_raw!r}')

        category = str(concepto_raw or '').strip().upper() or 'OTRO'
        merchant = str(lugar_raw or '').strip().upper() or 'SIN ESPECIFICAR'

        # Descripción íntegra desde DES. GENERAL
        base_desc = str(desc_raw).strip() if desc_raw is not None else ''
        extras = []
        for extra_val in r[9:]:
            if extra_val is None:
                continue
            extra_txt = str(extra_val).strip()
            if extra_txt and extra_txt != '0':
                extras.append(extra_txt.upper())

        details = base_desc
        if extras:
            extra_joined = ' / '.join(extras)
            details = f'{base_desc} | NOTA: {extra_joined}' if base_desc else f'NOTA: {extra_joined}'
            extra_notes_merged += 1

        # Tipo de gasto
        extra_upper = ' '.join(extras)
        if 'PRESTAMO' in category or 'PRÉSTAMO' in category:
            expense_type = 'Prestamo'
        elif 'DEUDA' in category or 'DEUDA' in extra_upper or 'DUEDA' in extra_upper:
            expense_type = 'Deuda'
        else:
            expense_type = 'Normal'

        records.append({
            'excel_row': row_idx,
            'day': day_num,
            'month': canonical_month,
            'week': week_num,
            'date': date_str,
            'payment_method': payment_method,
            'category': category,
            'merchant': merchant,
            'subcategory': '',
            'details': details,
            'raw_desc': base_desc,
            'total': total,
            'type': expense_type,
            'status': 'paid',
            'project': FINAL_PROJECT,
        })

    stats = {
        'valid_count': len(records),
        'skipped_zero_count': len(skipped_zero),
        'skipped_zero_rows': skipped_zero,
        'total_sum': round(sum(x['total'] for x in records), 2),
        'with_description': sum(1 for x in records if x['details'] != ''),
        'empty_description': sum(1 for x in records if x['details'] == ''),
        'raw_desc_preserved_100pct': all(x['raw_desc'] in x['details'] for x in records),
        'methods': dict(Counter(x['payment_method'] for x in records)),
        'types': dict(Counter(x['type'] for x in records)),
        'typo_fixes': dict(typo_fixes),
        'empty_methods_fixed': empty_methods_fixed,
        'extra_notes_merged': extra_notes_merged,
        'by_month': {},
    }

    by_month = defaultdict(lambda: [0, 0.0])
    for x in records:
        ym = x['date'][:7]
        by_month[ym][0] += 1
        by_month[ym][1] = round(by_month[ym][1] + x['total'], 2)
    stats['by_month'] = {k: {'count': v[0], 'total': round(v[1], 2)} for k, v in sorted(by_month.items())}

    return records, stats


def sync_d1_2025(mgr: CloudflareDatabaseManager, records: List[Dict], expected_total: float) -> None:
    log.info('Iniciando sincronización segura por staging en Cloudflare D1...')
    before_2026 = mgr._query("SELECT COUNT(*) as cnt, ROUND(SUM(total), 2) as tot FROM expenses WHERE date LIKE '2026-%'")[0]
    log.info('Referencia D1 2026 antes: %s', before_2026)

    # Limpiar cualquier staging previo
    if not mgr._execute('DELETE FROM expenses WHERE project = ?', [STAGING_PROJECT]):
        raise RuntimeError('No se pudo limpiar el staging previo en Cloudflare D1.')

    # 7 filas * 13 columnas = 91 parámetros (<= 100 límite de Cloudflare D1 REST API)
    batch_size = 7
    cols = '(day, month, week, date, payment_method, category, merchant, subcategory, details, total, type, status, project)'
    row_placeholder = '(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'

    total_batches = (len(records) + batch_size - 1) // batch_size
    for b_idx in range(0, len(records), batch_size):
        chunk = records[b_idx:b_idx + batch_size]
        sql = f"INSERT INTO expenses {cols} VALUES " + ', '.join([row_placeholder] * len(chunk))
        params: List = []
        for rec in chunk:
            params.extend([
                rec['day'],
                rec['month'],
                rec['week'],
                rec['date'],
                rec['payment_method'],
                rec['category'],
                rec['merchant'],
                rec['subcategory'],
                rec['details'],
                rec['total'],
                rec['type'],
                rec['status'],
                STAGING_PROJECT,
            ])

        ok = False
        for attempt in range(1, 4):
            if mgr._execute(sql, params):
                ok = True
                break
            log.warning('Reintento %d/3 en lote %d/%d...', attempt, (b_idx // batch_size) + 1, total_batches)
            time.sleep(1.0 * attempt)

        if not ok:
            log.error('Fallo insertando lote en D1. Limpiando staging sin afectar datos originales...')
            mgr._execute('DELETE FROM expenses WHERE project = ?', [STAGING_PROJECT])
            raise RuntimeError(f'Aborte seguro en lote {(b_idx // batch_size) + 1}; 2025 original intacto.')

        if ((b_idx // batch_size) + 1) % 25 == 0 or (b_idx + batch_size) >= len(records):
            log.info('  D1 staging progreso: %d/%d filas', min(b_idx + batch_size, len(records)), len(records))

    # Verificar staging antes de borrar 2025 antiguo
    st_check = mgr._query(
        'SELECT COUNT(*) as cnt, ROUND(SUM(total), 2) as tot FROM expenses WHERE project = ?',
        [STAGING_PROJECT],
    )[0]
    log.info('Verificación staging D1: %s', st_check)
    if int(st_check['cnt']) != len(records) or abs(float(st_check['tot']) - expected_total) > 0.005:
        mgr._execute('DELETE FROM expenses WHERE project = ?', [STAGING_PROJECT])
        raise RuntimeError(
            f"Staging D1 no cuadró (esperado {len(records)} / {expected_total}, obtenido {st_check}). Se revirtió staging."
        )

    # Borrar registros viejos de 2025 y promover staging
    if not mgr._execute(
        "DELETE FROM expenses WHERE date LIKE '2025-%' AND COALESCE(project, '') != ?",
        [STAGING_PROJECT],
    ):
        raise RuntimeError('Error eliminando registros antiguos de 2025 en D1.')

    if not mgr._execute(
        'UPDATE expenses SET project = ? WHERE project = ?',
        [FINAL_PROJECT, STAGING_PROJECT],
    ):
        raise RuntimeError('Error promoviendo registros de staging en D1.')

    mgr._cache_last_check = 0.0
    after_2025 = mgr._query("SELECT COUNT(*) as cnt, ROUND(SUM(total), 2) as tot FROM expenses WHERE date LIKE '2025-%'")[0]
    after_2026 = mgr._query("SELECT COUNT(*) as cnt, ROUND(SUM(total), 2) as tot FROM expenses WHERE date LIKE '2026-%'")[0]
    log.info('D1 2025 final: %s', after_2025)
    log.info('D1 2026 después (debe ser idéntico): %s', after_2026)
    if after_2026 != before_2026:
        raise RuntimeError(f'¡Alerta! 2026 cambió en D1: antes={before_2026}, después={after_2026}')


def sync_sqlite_2025(sqlite_path: Path, records: List[Dict], expected_total: float) -> None:
    if not sqlite_path.is_file():
        log.warning('No existe SQLite local en %s, omitiendo copia local.', sqlite_path)
        return

    log.info('Sincronizando copia local SQLite (%s)...', sqlite_path)
    conn = sqlite3.connect(str(sqlite_path))
    try:
        before_2026 = conn.execute(
            "SELECT COUNT(*), ROUND(COALESCE(SUM(total), 0), 2) FROM expenses WHERE date LIKE '2026-%'"
        ).fetchone()

        conn.execute('BEGIN IMMEDIATE')
        conn.execute("DELETE FROM expenses WHERE date LIKE '2025-%'")
        conn.executemany(
            """
            INSERT INTO expenses
            (day, month, week, date, payment_method, category, merchant, subcategory, details, total, type, status, project)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r['day'], r['month'], r['week'], r['date'], r['payment_method'],
                    r['category'], r['merchant'], r['subcategory'], r['details'],
                    r['total'], r['type'], r['status'], r['project'],
                )
                for r in records
            ],
        )
        cnt_2025, sum_2025 = conn.execute(
            "SELECT COUNT(*), ROUND(COALESCE(SUM(total), 0), 2) FROM expenses WHERE date LIKE '2025-%'"
        ).fetchone()
        after_2026 = conn.execute(
            "SELECT COUNT(*), ROUND(COALESCE(SUM(total), 0), 2) FROM expenses WHERE date LIKE '2026-%'"
        ).fetchone()

        if cnt_2025 != len(records) or abs(sum_2025 - expected_total) > 0.005 or after_2026 != before_2026:
            conn.rollback()
            raise RuntimeError(
                f'Validación SQLite falló: 2025=({cnt_2025}, {sum_2025}), 2026 antes={before_2026} después={after_2026}'
            )
        conn.commit()
        log.info('SQLite local sincronizado OK: 2025=(%d, $%.2f), 2026=%s', cnt_2025, sum_2025, after_2026)
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description='Homologar año 2025 desde Excel oficial.')
    parser.add_argument('--apply', action='store_true', help='Aplicar cambios en Cloudflare D1 y SQLite local.')
    parser.add_argument('--excel', type=str, default=str(EXCEL_DEFAULT_PATH), help='Ruta al archivo 2025.xlsx')
    args = parser.parse_args()

    records, stats = parse_excel_2025(Path(args.excel))

    print('============================================================')
    print(' REPORTE DE HOMOLOGACIÓN 2025 (' + ('APPLY' if args.apply else 'DRY-RUN') + ')')
    print('============================================================')
    print(f"Registros válidos (> $0):      {stats['valid_count']}")
    print(f"Filas excluidas (<= $0/vacío): {stats['skipped_zero_count']}")
    print(f"Suma total exacta:             ${stats['total_sum']:,.2f}")
    print(f"Con descripción completa:      {stats['with_description']} / {stats['valid_count']}")
    print(f"Sin descripción en Excel:      {stats['empty_description']}")
    print(f"Descripciones 100% íntegras:   {stats['raw_desc_preserved_100pct']}")
    print(f"Métodos de pago:               {stats['methods']} (vacíos->TARJETA: {stats['empty_methods_fixed']})")
    print(f"Tipos de gasto:                {stats['types']}")
    print(f"Typos de mes corregidos:       {stats['typo_fixes']}")
    print(f"Notas extra anexadas:          {stats['extra_notes_merged']}")
    print('\nDesglose mensual normalizado:')
    for ym, mdata in stats['by_month'].items():
        print(f"  {ym}: {mdata['count']:3d} registros | ${mdata['total']:10,.2f}")

    if not args.apply:
        print('\n[DRY-RUN] No se modificó ninguna base de datos.')
        return 0

    mgr = get_database_manager()
    if not isinstance(mgr, CloudflareDatabaseManager):
        raise RuntimeError(f'Se esperaba CloudflareDatabaseManager activo, pero se obtuvo {type(mgr).__name__}')

    sync_d1_2025(mgr, records, stats['total_sum'])
    sync_sqlite_2025(SQLITE_DEFAULT_PATH, records, stats['total_sum'])
    print('\n[OK] Homologación 2025 completada en Cloudflare D1 y SQLite local.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
