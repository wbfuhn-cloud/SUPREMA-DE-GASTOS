import os
import time
import json
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import threading
import logging
import sqlite3
from src.settings import load_settings


class DatabaseUnavailable(RuntimeError):
    """Un fallo de configuración o conexión no equivale a una base vacía."""

try:
    import httpx
except ImportError:
    httpx = None


class BaseDatabaseManager:
    """Clase base para asegurar la compatibilidad de métodos."""
    storage_mode = "unknown"
    def add_expense(self, data: Dict) -> Tuple[bool, str]: pass
    def update_expense(self, expense_id: int, data: Dict) -> Tuple[bool, str]: pass
    def delete_expense(self, expense_id: int) -> Tuple[bool, str]: pass
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]: pass
    def set_setting(self, key: str, value: str) -> Tuple[bool, str]: pass
    def get_setting_status(self, key: str) -> Tuple[bool, Optional[str]]:
        try:
            return True, self.get_setting(key)
        except Exception:
            return False, None
    def ensure_deposits_table(self): pass
    def add_deposit(self, data: Dict) -> Tuple[bool, str]: pass
    def get_deposits(self, limit: int = 200) -> List[Dict]: pass
    def get_deposit(self, deposit_id: int) -> Optional[Dict]: pass
    def update_deposit(self, deposit_id: int, data: Dict) -> Tuple[bool, str]: pass
    def delete_deposit(self, deposit_id: int) -> Tuple[bool, str]: pass
    def get_expenses_in_range(self, start_date: str, end_date: str, payment_method: Optional[str] = None, include_debt_loan: bool = False) -> List[Dict]: pass

SPANISH_MONTHS = [
    'ENERO', 'FEBRERO', 'MARZO', 'ABRIL', 'MAYO', 'JUNIO',
    'JULIO', 'AGOSTO', 'SEPTIEMBRE', 'OCTUBRE', 'NOVIEMBRE', 'DICIEMBRE'
]

def _normalize_expense_data(data: Dict) -> Dict:
    norm = dict(data)
    date_str = norm.get('date')
    if date_str:
        try:
            dt = datetime.strptime(str(date_str)[:10], '%Y-%m-%d')
            if not norm.get('day') or not str(norm.get('day')).isdigit():
                norm['day'] = dt.day
            if not norm.get('month') or str(norm.get('month')).upper() in ('', 'GENERIC', 'UNKNOWN'):
                norm['month'] = SPANISH_MONTHS[dt.month - 1]
            if not norm.get('week') or not str(norm.get('week')).isdigit() or int(norm.get('week')) == 0:
                norm['week'] = dt.isocalendar()[1]
        except Exception:
            pass
    return norm
    def get_dashboard_summary(self) -> dict: pass
    def get_available_years(self) -> List[int]: pass
    def get_expenses_by_year(self, year: int, include_paid: bool = True) -> List[Dict]: pass
    def get_all_expenses(self, include_paid: bool = True) -> List[Dict]: pass
    def get_expenses(self, limit: int = 200, offset: int = 0, include_paid: bool = True) -> List[Dict]: pass
    def search_expenses(
        self,
        query: str = '',
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        category: Optional[str] = None,
        expense_type: Optional[str] = None,
        payment_method: Optional[str] = None,
        include_paid: bool = True,
    ) -> List[Dict]: pass
    def get_categories(self) -> List[str]: pass
    def get_budgets(self) -> List[Dict]: pass
    def get_monthly_spending_by_category(self, month: str, year: int) -> Dict[str, float]: pass
    def get_pending_debts(self) -> List[Dict]: pass
    def get_weekly_expenses(self, start_date: str, end_date: str) -> List[Dict]: pass
    def get_category_stats(self, category: str) -> Dict: pass
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]: pass
    def set_setting(self, key: str, value: str) -> Tuple[bool, str]: pass
    def get_most_frequent_category(self, merchant: str) -> Tuple[Optional[str], Optional[str]]: pass
    def add_budget(self, category: str, limit: float) -> Tuple[bool, str]: pass
    def get_all_settings(self) -> Dict[str, str]: pass
    def ensure_email_log_table(self): pass
    def is_email_processed(self, message_id: str) -> bool: pass
    def log_email(self, message_id: str, subject: str, received_at: str, expense_id, amount, merchant, status): pass

class LocalDatabaseManager(BaseDatabaseManager):
    """Implementación original con SQLite local."""
    storage_mode = "local"
    _PROTECTED_CATEGORIES = frozenset({"GENERAL", "ADMIN", "MANTENIMIENTO"})

    def __init__(self, db_path: Optional[str] = None):
        self._logger = logging.getLogger(self.__class__.__name__)
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        db_dir = os.path.join(project_root, 'database')
        os.makedirs(db_dir, exist_ok=True)
        self.db_path = db_path or os.path.join(db_dir, 'expenses.db')

        self._cache_data: List[Dict] = []
        self._cache_key = None
        self._cache_last_check: float = 0.0
        self._cache_ttl: float = 8.0
        self._write_lock = threading.RLock()
        self._cache_lock = threading.RLock()
        self._local = threading.local()

        self._initialize_database()

    def _get_connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, 'conn', None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA journal_mode=WAL')
            self._local.conn = conn
        return conn

    def _initialize_database(self):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema_path = os.path.join(base_dir, 'database', 'schema.sql')
        conn = self._get_connection()
        try:
            if os.path.exists(schema_path):
                with open(schema_path, encoding='utf-8') as f:
                    conn.executescript(f.read())
                conn.commit()
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(expenses)")
            columns = [row['name'] for row in cursor.fetchall()]
            if 'subcategory' not in columns:
                cursor.execute("ALTER TABLE expenses ADD COLUMN subcategory TEXT")
                conn.commit()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='app_settings'")
            if not cursor.fetchone():
                cursor.execute('''CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
                conn.commit()
            self.ensure_deposits_table()
        except sqlite3.Error as e:
            self._logger.error(f"Error inicializando DB: {e}")

    # (Aquí se copian todos los métodos de SQLite que estaban originalmente, por brevedad los resumiré. 
    # Mantenemos las implementaciones principales intactas).
    def add_expense(self, data: Dict) -> Tuple[bool, str]:
        data = _normalize_expense_data(data)
        with self._write_lock:
            conn = self._get_connection()
            try:
                conn.execute('''
                    INSERT INTO expenses (day, month, week, date, payment_method, category, merchant, subcategory, details, total, type, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    int(data.get('day', 1)) if str(data.get('day', '')).isdigit() else 1,
                    str(data.get('month', '')).upper(),
                    int(data.get('week', 0)) if str(data.get('week', '')).isdigit() else 0,
                    data.get('date'), str(data.get('payment_method', 'TARJETA')).upper(),
                    str(data.get('category', 'OTRO')).upper(), str(data.get('merchant', '')).upper(),
                    str(data.get('subcategory', '')).upper(), str(data.get('details', '')).upper(),
                    float(data.get('total', 0)), data.get('type', 'Normal'), data.get('status', 'pending')
                ))
                conn.commit()
                self._cache_last_check = 0.0
                last_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
                return True, f"Gasto guardado (ID: {last_id})"
            except sqlite3.Error as e:
                return False, f"Error al guardar: {e}"

    def update_expense(self, expense_id: int, data: Dict) -> Tuple[bool, str]:
        with self._write_lock:
            conn = self._get_connection()
            try:
                fields = {k: v for k, v in data.items() if k != 'id'}
                if not fields: return False, "No hay campos para actualizar"
                set_clause = ', '.join(f"{k} = ?" for k in fields)
                values = list(fields.values()) + [expense_id]
                conn.execute(f"UPDATE expenses SET {set_clause} WHERE id = ?", values)
                conn.commit()
                self._cache_last_check = 0.0
                return True, f"Gasto {expense_id} actualizado"
            except sqlite3.Error as e:
                return False, f"Error al actualizar: {e}"

    def delete_expense(self, expense_id: int) -> Tuple[bool, str]:
        with self._write_lock:
            conn = self._get_connection()
            try:
                conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
                conn.commit()
                self._cache_last_check = 0.0
                return True, f"Gasto {expense_id} eliminado"
            except sqlite3.Error as e:
                return False, f"Error al eliminar: {e}"

    def get_dashboard_summary(self) -> dict:
        conn = self._get_connection()
        try:
            now = datetime.now()
            current_month_str = now.strftime('%Y-%m')
            row = conn.execute('''
                SELECT COUNT(*) as count, COALESCE(SUM(total), 0) as total,
                COALESCE(SUM(CASE WHEN type='Deuda' AND status='pending' THEN total ELSE 0 END), 0) as debt,
                COALESCE(SUM(CASE WHEN type='Prestamo' AND status='pending' THEN total ELSE 0 END), 0) as loan,
                COALESCE(SUM(CASE WHEN date LIKE ? AND type NOT IN ('Prestamo', 'Deuda') THEN total ELSE 0 END), 0) as month_total
                FROM expenses
            ''', (f'{current_month_str}%',)).fetchone()
            return dict(row) if row else {'count':0, 'total':0, 'debt':0, 'loan':0, 'month_total':0}
        except sqlite3.Error as e:
            return {'count':0, 'total':0, 'debt':0, 'loan':0, 'month_total':0}

    def get_available_years(self) -> List[int]:
        try:
            conn = self._get_connection()
            rows = conn.execute("SELECT DISTINCT CAST(strftime('%Y', date) AS INTEGER) as year FROM expenses ORDER BY year DESC").fetchall()
            return [row['year'] for row in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting years: {e}")
            return []

    def get_expenses_by_year(self, year: int, include_paid: bool = True) -> List[Dict]:
        try:
            conn = self._get_connection()
            query = 'SELECT * FROM expenses WHERE date LIKE ? ' + ('' if include_paid else "AND status = 'pending' ") + 'ORDER BY date DESC, id DESC'
            rows = conn.execute(query, (f'{year}-%',)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting expenses by year: {e}")
            return []

    def get_all_expenses(self, include_paid: bool = True) -> List[Dict]:
        return self.get_expenses(limit=-1, include_paid=include_paid)

    def search_expenses(
        self,
        query: str = '',
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        category: Optional[str] = None,
        expense_type: Optional[str] = None,
        payment_method: Optional[str] = None,
        include_paid: bool = True,
    ) -> List[Dict]:
        sql, params = _build_expense_search_query(
            query=query,
            date_from=date_from,
            date_to=date_to,
            category=category,
            expense_type=expense_type,
            payment_method=payment_method,
            include_paid=include_paid,
        )
        try:
            conn = self._get_connection()
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error searching expenses: {e}")
            return []

    def get_expenses(self, limit: int = 200, offset: int = 0, include_paid: bool = True) -> List[Dict]:
        cache_key = (limit, offset, include_paid)
        if (time.time() - self._cache_last_check) < self._cache_ttl and self._cache_data and self._cache_key == cache_key:
            return self._cache_data
        try:
            conn = self._get_connection()
            query = 'SELECT * FROM expenses ' + ('' if include_paid else "WHERE status = 'pending' ") + 'ORDER BY date DESC, id DESC'
            if limit > 0: query += f' LIMIT {limit} OFFSET {offset}'
            rows = conn.execute(query).fetchall()
            expenses = [dict(r) for r in rows]
            with self._cache_lock:
                self._cache_data = expenses
                self._cache_key = cache_key
                self._cache_last_check = time.time()
            return expenses
        except sqlite3.Error as e:
            self._logger.error(f"Error getting expenses: {e}")
            return []

    def get_categories(self) -> List[str]:
        try:
            conn = self._get_connection()
            rows = conn.execute("SELECT DISTINCT category FROM expenses WHERE category IS NOT NULL AND TRIM(category) != '' ORDER BY category").fetchall()
            return sorted(list(set(str(row['category']).strip().upper() for row in rows if row['category'] and str(row['category']).strip())))
        except sqlite3.Error as e:
            self._logger.error(f"Error getting categories: {e}")
            return []

    def get_budgets(self) -> List[Dict]:
        try:
            conn = self._get_connection()
            rows = conn.execute('SELECT category, monthly_limit FROM budgets').fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting budgets: {e}")
            return []

    def get_monthly_spending_by_category(self, month: str, year: int) -> Dict[str, float]:
        try:
            conn = self._get_connection()
            rows = conn.execute('''SELECT category, SUM(total) AS total FROM expenses WHERE month = ? AND strftime('%Y', date) = ? AND status = 'pending' GROUP BY category''', (month.upper(), str(year))).fetchall()
            return {r['category']: float(r['total']) for r in rows}
        except sqlite3.Error as e:
            self._logger.error(f"Error getting monthly spending: {e}")
            return {}

    def get_pending_debts(self) -> List[Dict]:
        try:
            conn = self._get_connection()
            rows = conn.execute("SELECT * FROM expenses WHERE type IN ('Deuda', 'Prestamo') AND status = 'pending' ORDER BY date ASC").fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting debts: {e}")
            return []

    def get_weekly_expenses(self, start_date: str, end_date: str) -> List[Dict]:
        try:
            conn = self._get_connection()
            rows = conn.execute("SELECT * FROM expenses WHERE date BETWEEN ? AND ? AND status = 'pending' ORDER BY date DESC", (start_date, end_date)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting weekly expenses: {e}")
            return []

    def get_category_stats(self, category: str) -> Dict:
        try:
            conn = self._get_connection()
            row = conn.execute("SELECT AVG(total) AS avg, MAX(total) AS max, COUNT(*) AS count FROM expenses WHERE category = ? AND status = 'pending'", (category.upper().strip(),)).fetchone()
            return {'avg': round(row['avg'] or 0, 2), 'max': round(row['max'] or 0, 2), 'count': row['count'] or 0}
        except sqlite3.Error as e:
            self._logger.error(f"Error getting category stats: {e}")
            return {'avg': 0, 'max': 0, 'count': 0}

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        try:
            conn = self._get_connection()
            row = conn.execute('SELECT value FROM app_settings WHERE key = ?', (key,)).fetchone()
            return row['value'] if row else default
        except sqlite3.Error as e:
            self._logger.error(f"Error getting setting {key}: {e}")
            return default

    def get_setting_status(self, key: str) -> Tuple[bool, Optional[str]]:
        try:
            conn = self._get_connection()
            row = conn.execute('SELECT value FROM app_settings WHERE key = ?', (key,)).fetchone()
            return True, row['value'] if row else None
        except sqlite3.Error as exc:
            self._logger.error("Error getting setting %s: %s", key, exc)
            return False, None

    def set_setting(self, key: str, value: str) -> Tuple[bool, str]:
        with self._write_lock:
            conn = self._get_connection()
            conn.execute('INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP', (key, value))
            conn.commit()
            return True, f"Ajuste guardado."

    def get_most_frequent_category(self, merchant: str) -> Tuple[Optional[str], Optional[str]]:
        try:
            conn = self._get_connection()
            row = conn.execute('SELECT category, subcategory, COUNT(*) as count FROM expenses WHERE merchant = ? GROUP BY category, subcategory ORDER BY count DESC LIMIT 1', (merchant.upper().strip(),)).fetchone()
            return (row['category'], row['subcategory']) if row else (None, None)
        except sqlite3.Error as e:
            self._logger.error(f"Error getting frequent category: {e}")
            return (None, None)

    def add_budget(self, category: str, limit: float) -> Tuple[bool, str]:
        with self._write_lock:
            conn = self._get_connection()
            conn.execute('INSERT INTO budgets (category, monthly_limit) VALUES (?, ?) ON CONFLICT(category) DO UPDATE SET monthly_limit = excluded.monthly_limit', (category.upper(), limit))
            conn.commit()
            return True, f"Presupuesto guardado."

    def get_all_settings(self) -> Dict[str, str]:
        try:
            conn = self._get_connection()
            rows = conn.execute('SELECT key, value FROM app_settings').fetchall()
            return {r['key']: r['value'] for r in rows}
        except sqlite3.Error as e:
            self._logger.error(f"Error getting settings: {e}")
            return {}

    def ensure_email_log_table(self):
        with self._write_lock:
            try:
                conn = self._get_connection()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS email_log (
                        message_id   TEXT PRIMARY KEY,
                        subject      TEXT,
                        received_at  TEXT,
                        processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        expense_id   INTEGER,
                        amount       REAL,
                        merchant     TEXT,
                        status       TEXT
                    )
                """)
                conn.commit()
            except sqlite3.Error as e:
                self._logger.error(f"Error creating email log table: {e}")

    def is_email_processed(self, message_id: str) -> bool:
        try:
            conn = self._get_connection()
            row = conn.execute("SELECT 1 FROM email_log WHERE message_id = ?", (message_id,)).fetchone()
            return row is not None
        except sqlite3.Error as e:
            self._logger.error(f"Error checking email process status: {e}")
            return False

    def log_email(self, message_id: str, subject: str, received_at: str, expense_id, amount, merchant, status):
        with self._write_lock:
            try:
                conn = self._get_connection()
                conn.execute("""
                    INSERT OR REPLACE INTO email_log
                    (message_id, subject, received_at, expense_id, amount, merchant, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (message_id, subject, received_at, expense_id, amount, merchant, status))
                conn.commit()
            except sqlite3.Error as e:
                self._logger.error(f"Error logging email: {e}")

    def ensure_deposits_table(self):
        with self._write_lock:
            try:
                conn = self._get_connection()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS deposits (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        date TEXT NOT NULL,
                        amount REAL NOT NULL,
                        concept TEXT NOT NULL,
                        payment_method TEXT NOT NULL DEFAULT 'TRANSFERENCIA',
                        notes TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_deposits_date ON deposits(date DESC)")
                conn.commit()
            except sqlite3.Error as e:
                self._logger.error(f"Error creating deposits table: {e}")

    def add_deposit(self, data: Dict) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        with self._write_lock:
            conn = self._get_connection()
            try:
                date_val = str(data.get('date') or datetime.now().strftime('%Y-%m-%d'))[:10]
                amount_val = float(data.get('amount', 0) or 0)
                concept_val = str(data.get('concept') or 'DEPÓSITO').strip().upper()
                method_val = str(data.get('payment_method') or 'TRANSFERENCIA').strip().upper()
                notes_val = str(data.get('notes') or '').strip()
                if amount_val <= 0:
                    return False, "El monto del depósito debe ser mayor a 0"
                conn.execute("""
                    INSERT INTO deposits (date, amount, concept, payment_method, notes)
                    VALUES (?, ?, ?, ?, ?)
                """, (date_val, amount_val, concept_val, method_val, notes_val))
                conn.commit()
                last_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
                return True, f"Depósito guardado (ID: {last_id})"
            except (sqlite3.Error, ValueError, TypeError) as e:
                return False, f"Error al guardar depósito: {e}"

    def get_deposits(self, limit: int = 200) -> List[Dict]:
        self.ensure_deposits_table()
        try:
            conn = self._get_connection()
            query = 'SELECT * FROM deposits ORDER BY date DESC, id DESC'
            if limit > 0:
                query += f' LIMIT {int(limit)}'
            rows = conn.execute(query).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting deposits: {e}")
            return []

    def get_deposit(self, deposit_id: int) -> Optional[Dict]:
        self.ensure_deposits_table()
        try:
            conn = self._get_connection()
            row = conn.execute('SELECT * FROM deposits WHERE id = ?', (int(deposit_id),)).fetchone()
            return dict(row) if row else None
        except sqlite3.Error as e:
            self._logger.error(f"Error getting deposit {deposit_id}: {e}")
            return None

    def update_deposit(self, deposit_id: int, data: Dict) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        allowed = {'date', 'amount', 'concept', 'payment_method', 'notes'}
        fields = {}
        for k, v in data.items():
            if k not in allowed:
                continue
            if k == 'amount':
                val = float(v)
                if val <= 0:
                    return False, "El monto del depósito debe ser mayor a 0"
                fields[k] = val
            elif k in ('concept', 'payment_method'):
                fields[k] = str(v or '').strip().upper()
            elif k == 'date':
                fields[k] = str(v or '')[:10]
            else:
                fields[k] = str(v or '').strip()
        if not fields:
            return False, "No hay campos válidos para actualizar"
        with self._write_lock:
            conn = self._get_connection()
            try:
                set_clause = ', '.join(f"{k} = ?" for k in fields)
                values = list(fields.values()) + [int(deposit_id)]
                conn.execute(f"UPDATE deposits SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", values)
                conn.commit()
                return True, f"Depósito {deposit_id} actualizado"
            except sqlite3.Error as e:
                return False, f"Error al actualizar depósito: {e}"

    def delete_deposit(self, deposit_id: int) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        with self._write_lock:
            conn = self._get_connection()
            try:
                conn.execute("DELETE FROM deposits WHERE id = ?", (int(deposit_id),))
                conn.commit()
                return True, f"Depósito {deposit_id} eliminado"
            except sqlite3.Error as e:
                return False, f"Error al eliminar depósito: {e}"

    def get_expenses_in_range(self, start_date: str, end_date: str, payment_method: Optional[str] = None, include_debt_loan: bool = False) -> List[Dict]:
        try:
            conn = self._get_connection()
            sql = "SELECT * FROM expenses WHERE date >= ? AND date <= ? AND (status IS NULL OR status != 'unconfirmed')"
            params: list = [str(start_date)[:10], str(end_date)[:10]]
            if not include_debt_loan:
                sql += " AND (type IS NULL OR type NOT IN ('Prestamo', 'Deuda'))"
            if payment_method and str(payment_method).strip().upper() not in ('', 'TODOS', 'ALL'):
                sql += " AND UPPER(TRIM(COALESCE(payment_method, ''))) = ?"
                params.append(str(payment_method).strip().upper())
            sql += " ORDER BY date ASC, id ASC"
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error as e:
            self._logger.error(f"Error getting expenses in range: {e}")
            return []


class CloudflareDatabaseManager(BaseDatabaseManager):
    """Implementación conectada a Cloudflare D1 vía HTTP REST API."""
    storage_mode = "cloud"

    def __init__(self, account_id: str, db_id: str, api_token: str, email: str = None):
        self._logger = logging.getLogger(self.__class__.__name__)
        self.account_id = account_id
        self.db_id = db_id
        self.api_token = api_token
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{db_id}/query"
        self.headers = {
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json"
        }
        if api_token.startswith('cfk_'):
            if not email:
                raise DatabaseUnavailable('La clave global requiere CLOUDFLARE_EMAIL en .env.')
            self.headers = {'X-Auth-Key': api_token, 'X-Auth-Email': email,
                            'Content-Type': 'application/json'}
        self._unavailable_until = 0.0
        self._unavailable_reason = ''
        
        self._cache_data: List[Dict] = []
        self._cache_key = None
        self._cache_last_check: float = 0.0
        self._cache_ttl: float = 15.0
        self._cache_lock = threading.RLock()
        self._deposits_table_ensured = False

        if not httpx:
            self._logger.error("La librería 'httpx' no está instalada. Ejecuta 'pip install httpx'")
        
        self._logger.info("CloudflareDatabaseManager inicializado.")

    def _query(self, sql: str, params: list = None) -> List[Dict]:
        """Ejecuta una consulta SQL en Cloudflare D1 y devuelve los resultados."""
        if not httpx:
            raise DatabaseUnavailable('Falta httpx. Ejecuta iniciar.bat --setup.')
        if time.monotonic() < self._unavailable_until:
            raise DatabaseUnavailable(self._unavailable_reason)
        
        payload = {"sql": sql}
        if params:
            payload["params"] = params

        try:
            resp = httpx.post(self.url, headers=self.headers, json=payload, timeout=10.0)
            if resp.status_code != 200:
                if resp.status_code in (401, 403):
                    self._unavailable_until = time.monotonic() + 60
                    self._unavailable_reason = f'Cloudflare D1 respondió HTTP {resp.status_code}. Revisa sus credenciales y permisos en .env.'
                raise DatabaseUnavailable(f'Cloudflare D1 respondió HTTP {resp.status_code}. Revisa sus credenciales y permisos en .env.')
            
            data = resp.json()
            results = data.get('result')
            if (not data.get('success') or not isinstance(results, list) or not results
                    or not isinstance(results[0], dict) or results[0].get('success') is False
                    or not isinstance(results[0].get('results'), list)):
                raise DatabaseUnavailable('Cloudflare D1 no pudo completar la consulta. Revisa la configuración y el esquema de gastos.')
            return results[0]['results']
        except DatabaseUnavailable:
            raise
        except Exception:
            # No exponer URLs, cabeceras ni respuestas que puedan contener credenciales.
            self._unavailable_until = time.monotonic() + 15
            self._unavailable_reason = 'No se pudo leer Cloudflare D1. Revisa la conexión y la configuración de la base de datos.'
            raise DatabaseUnavailable(self._unavailable_reason) from None

    def _execute(self, sql: str, params: list = None) -> bool:
        """Ejecuta una inserción/actualización/borrado en Cloudflare D1."""
        if not httpx:
            return False

        payload = {"sql": sql}
        if params:
            payload["params"] = params

        try:
            resp = httpx.post(self.url, headers=self.headers, json=payload, timeout=10.0)
            if resp.status_code != 200:
                self._logger.error(f"Error D1 HTTP {resp.status_code}: {resp.text}")
                return False
            data = resp.json()
            return data.get("success", False)
        except Exception as e:
            self._logger.error(f"Excepción D1 Execute: {e}")
            return False

    def add_expense(self, data: Dict) -> Tuple[bool, str]:
        data = _normalize_expense_data(data)
        sql = '''
            INSERT INTO expenses (day, month, week, date, payment_method, category, merchant, subcategory, details, total, type, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        '''
        params = [
            int(data.get('day', 1)) if str(data.get('day', '')).isdigit() else 1,
            str(data.get('month', '')).upper(),
            int(data.get('week', 0)) if str(data.get('week', '')).isdigit() else 0,
            data.get('date'), str(data.get('payment_method', 'TARJETA')).upper(),
            str(data.get('category', 'OTRO')).upper(), str(data.get('merchant', '')).upper(),
            str(data.get('subcategory', '')).upper(), str(data.get('details', '')).upper(),
            float(data.get('total', 0)), data.get('type', 'Normal'), data.get('status', 'pending')
        ]
        success = self._execute(sql, params)
        if success:
            self._cache_last_check = 0.0
            return True, "Gasto guardado en la nube"
        return False, "Error al guardar en la nube"

    def update_expense(self, expense_id: int, data: Dict) -> Tuple[bool, str]:
        fields = {k: v for k, v in data.items() if k != 'id'}
        if not fields: return False, "No hay campos para actualizar"
        set_clause = ', '.join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [expense_id]
        success = self._execute(f"UPDATE expenses SET {set_clause} WHERE id = ?", values)
        if success:
            self._cache_last_check = 0.0
            return True, f"Gasto {expense_id} actualizado en la nube"
        return False, "Error al actualizar en la nube"

    def delete_expense(self, expense_id: int) -> Tuple[bool, str]:
        success = self._execute("DELETE FROM expenses WHERE id = ?", [expense_id])
        if success:
            self._cache_last_check = 0.0
            return True, f"Gasto {expense_id} eliminado de la nube"
        return False, "Error al eliminar de la nube"

    def get_dashboard_summary(self) -> dict:
        now = datetime.now()
        current_month_str = now.strftime('%Y-%m')
        sql = '''
            SELECT COUNT(*) as count, COALESCE(SUM(total), 0) as total,
            COALESCE(SUM(CASE WHEN type='Deuda' AND status='pending' THEN total ELSE 0 END), 0) as debt,
            COALESCE(SUM(CASE WHEN type='Prestamo' AND status='pending' THEN total ELSE 0 END), 0) as loan,
            COALESCE(SUM(CASE WHEN date LIKE ? AND type NOT IN ('Prestamo', 'Deuda') THEN total ELSE 0 END), 0) as month_total
            FROM expenses
        '''
        res = self._query(sql, [f'{current_month_str}%'])
        return res[0] if res else {'count':0, 'total':0, 'debt':0, 'loan':0, 'month_total':0}

    def get_available_years(self) -> List[int]:
        res = self._query("SELECT DISTINCT CAST(strftime('%Y', date) AS INTEGER) as year FROM expenses ORDER BY year DESC")
        return [r['year'] for r in res]

    def get_expenses_by_year(self, year: int, include_paid: bool = True) -> List[Dict]:
        query = 'SELECT * FROM expenses WHERE date LIKE ? ' + ('' if include_paid else "AND status = 'pending' ") + 'ORDER BY date DESC, id DESC'
        return self._query(query, [f'{year}-%'])

    def get_all_expenses(self, include_paid: bool = True) -> List[Dict]:
        return self.get_expenses(limit=-1, include_paid=include_paid)

    def search_expenses(
        self,
        query: str = '',
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        category: Optional[str] = None,
        expense_type: Optional[str] = None,
        payment_method: Optional[str] = None,
        include_paid: bool = True,
    ) -> List[Dict]:
        sql, params = _build_expense_search_query(
            query=query,
            date_from=date_from,
            date_to=date_to,
            category=category,
            expense_type=expense_type,
            payment_method=payment_method,
            include_paid=include_paid,
        )
        return self._query(sql, params)

    def get_expenses(self, limit: int = 200, offset: int = 0, include_paid: bool = True) -> List[Dict]:
        cache_key = (limit, offset, include_paid)
        if (time.time() - self._cache_last_check) < self._cache_ttl and self._cache_data and self._cache_key == cache_key:
            return self._cache_data
            
        query = 'SELECT * FROM expenses ' + ('' if include_paid else "WHERE status = 'pending' ") + 'ORDER BY date DESC, id DESC'
        if limit > 0: query += f' LIMIT {limit} OFFSET {offset}'
        
        expenses = self._query(query)
        with self._cache_lock:
            self._cache_data = expenses
            self._cache_key = cache_key
            self._cache_last_check = time.time()
        return expenses

    def get_categories(self) -> List[str]:
        res = self._query("SELECT DISTINCT category FROM expenses WHERE category IS NOT NULL AND TRIM(category) != '' ORDER BY category")
        return sorted(list(set(str(r['category']).strip().upper() for r in res if r['category'] and str(r['category']).strip())))

    def get_budgets(self) -> List[Dict]:
        return self._query('SELECT category, monthly_limit FROM budgets')

    def get_monthly_spending_by_category(self, month: str, year: int) -> Dict[str, float]:
        res = self._query("SELECT category, SUM(total) AS total FROM expenses WHERE month = ? AND strftime('%Y', date) = ? AND status = 'pending' GROUP BY category", [month.upper(), str(year)])
        return {r['category']: float(r['total']) for r in res}

    def get_pending_debts(self) -> List[Dict]:
        return self._query("SELECT * FROM expenses WHERE type IN ('Deuda', 'Prestamo') AND status = 'pending' ORDER BY date ASC")

    def get_weekly_expenses(self, start_date: str, end_date: str) -> List[Dict]:
        return self._query("SELECT * FROM expenses WHERE date BETWEEN ? AND ? AND status = 'pending' ORDER BY date DESC", [start_date, end_date])

    def get_category_stats(self, category: str) -> Dict:
        res = self._query("SELECT AVG(total) AS avg, MAX(total) AS max, COUNT(*) AS count FROM expenses WHERE category = ? AND status = 'pending'", [category.upper().strip()])
        row = res[0] if res else {}
        return {'avg': round(row.get('avg') or 0, 2), 'max': round(row.get('max') or 0, 2), 'count': row.get('count') or 0}

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        res = self._query('SELECT value FROM app_settings WHERE key = ?', [key])
        return res[0]['value'] if res else default

    def get_setting_status(self, key: str) -> Tuple[bool, Optional[str]]:
        """Distingue una clave inexistente de una falla de conexión con D1."""
        if not httpx:
            return False, None
        try:
            response = httpx.post(
                self.url,
                headers=self.headers,
                json={"sql": "SELECT value FROM app_settings WHERE key = ?", "params": [key]},
                timeout=10.0,
            )
            if response.status_code != 200:
                self._logger.error("Error D1 HTTP %s leyendo ajuste %s", response.status_code, key)
                return False, None
            data = response.json()
            if not data.get("success") or not data.get("result"):
                return False, None
            rows = data["result"][0].get("results", [])
            return True, rows[0].get("value") if rows else None
        except Exception as exc:
            self._logger.error("Excepción D1 leyendo ajuste %s: %s", key, exc)
            return False, None

    def set_setting(self, key: str, value: str) -> Tuple[bool, str]:
        success = self._execute('INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP', [key, value])
        return success, "Ajuste guardado en la nube" if success else "Error al guardar ajuste"

    def get_most_frequent_category(self, merchant: str) -> Tuple[Optional[str], Optional[str]]:
        res = self._query('SELECT category, subcategory, COUNT(*) as count FROM expenses WHERE merchant = ? GROUP BY category, subcategory ORDER BY count DESC LIMIT 1', [merchant.upper().strip()])
        return (res[0]['category'], res[0]['subcategory']) if res else (None, None)

    def add_budget(self, category: str, limit: float) -> Tuple[bool, str]:
        success = self._execute('INSERT INTO budgets (category, monthly_limit) VALUES (?, ?) ON CONFLICT(category) DO UPDATE SET monthly_limit = excluded.monthly_limit', [category.upper(), limit])
        return success, "Presupuesto guardado en la nube" if success else "Error guardando presupuesto"

    def get_all_settings(self) -> Dict[str, str]:
        res = self._query('SELECT key, value FROM app_settings')
        return {r['key']: r['value'] for r in res}

    def ensure_email_log_table(self):
        sql = """
            CREATE TABLE IF NOT EXISTS email_log (
                message_id   TEXT PRIMARY KEY,
                subject      TEXT,
                received_at  TEXT,
                processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expense_id   INTEGER,
                amount       REAL,
                merchant     TEXT,
                status       TEXT
            )
        """
        self._execute(sql)

    def is_email_processed(self, message_id: str) -> bool:
        res = self._query("SELECT 1 FROM email_log WHERE message_id = ?", [message_id])
        return len(res) > 0

    def log_email(self, message_id: str, subject: str, received_at: str, expense_id, amount, merchant, status):
        sql = """
            INSERT OR REPLACE INTO email_log
            (message_id, subject, received_at, expense_id, amount, merchant, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        self._execute(sql, [message_id, subject, received_at, expense_id, amount, merchant, status])

    def ensure_deposits_table(self):
        if self._deposits_table_ensured:
            return
        sql = """
            CREATE TABLE IF NOT EXISTS deposits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                amount REAL NOT NULL,
                concept TEXT NOT NULL,
                payment_method TEXT NOT NULL DEFAULT 'TRANSFERENCIA',
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """
        if self._execute(sql):
            self._execute("CREATE INDEX IF NOT EXISTS idx_deposits_date ON deposits(date DESC)")
            self._deposits_table_ensured = True

    def add_deposit(self, data: Dict) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        try:
            date_val = str(data.get('date') or datetime.now().strftime('%Y-%m-%d'))[:10]
            amount_val = float(data.get('amount', 0) or 0)
            concept_val = str(data.get('concept') or 'DEPÓSITO').strip().upper()
            method_val = str(data.get('payment_method') or 'TRANSFERENCIA').strip().upper()
            notes_val = str(data.get('notes') or '').strip()
            if amount_val <= 0:
                return False, "El monto del depósito debe ser mayor a 0"
        except (ValueError, TypeError) as e:
            return False, f"Datos inválidos: {e}"
        sql = """
            INSERT INTO deposits (date, amount, concept, payment_method, notes)
            VALUES (?, ?, ?, ?, ?)
        """
        success = self._execute(sql, [date_val, amount_val, concept_val, method_val, notes_val])
        return (True, "Depósito guardado en la nube") if success else (False, "Error al guardar depósito en la nube")

    def get_deposits(self, limit: int = 200) -> List[Dict]:
        self.ensure_deposits_table()
        query = 'SELECT * FROM deposits ORDER BY date DESC, id DESC'
        if limit > 0:
            query += f' LIMIT {int(limit)}'
        return self._query(query)

    def get_deposit(self, deposit_id: int) -> Optional[Dict]:
        self.ensure_deposits_table()
        res = self._query('SELECT * FROM deposits WHERE id = ?', [int(deposit_id)])
        return res[0] if res else None

    def update_deposit(self, deposit_id: int, data: Dict) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        allowed = {'date', 'amount', 'concept', 'payment_method', 'notes'}
        fields = {}
        try:
            for k, v in data.items():
                if k not in allowed:
                    continue
                if k == 'amount':
                    val = float(v)
                    if val <= 0:
                        return False, "El monto del depósito debe ser mayor a 0"
                    fields[k] = val
                elif k in ('concept', 'payment_method'):
                    fields[k] = str(v or '').strip().upper()
                elif k == 'date':
                    fields[k] = str(v or '')[:10]
                else:
                    fields[k] = str(v or '').strip()
        except (ValueError, TypeError) as e:
            return False, f"Datos inválidos: {e}"
        if not fields:
            return False, "No hay campos válidos para actualizar"
        set_clause = ', '.join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [int(deposit_id)]
        success = self._execute(f"UPDATE deposits SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", values)
        return (True, f"Depósito {deposit_id} actualizado en la nube") if success else (False, "Error al actualizar depósito")

    def delete_deposit(self, deposit_id: int) -> Tuple[bool, str]:
        self.ensure_deposits_table()
        success = self._execute("DELETE FROM deposits WHERE id = ?", [int(deposit_id)])
        return (True, f"Depósito {deposit_id} eliminado de la nube") if success else (False, "Error al eliminar depósito")

    def get_expenses_in_range(self, start_date: str, end_date: str, payment_method: Optional[str] = None, include_debt_loan: bool = False) -> List[Dict]:
        sql = "SELECT * FROM expenses WHERE date >= ? AND date <= ? AND (status IS NULL OR status != 'unconfirmed')"
        params: list = [str(start_date)[:10], str(end_date)[:10]]
        if not include_debt_loan:
            sql += " AND (type IS NULL OR type NOT IN ('Prestamo', 'Deuda'))"
        if payment_method and str(payment_method).strip().upper() not in ('', 'TODOS', 'ALL'):
            sql += " AND UPPER(TRIM(COALESCE(payment_method, ''))) = ?"
            params.append(str(payment_method).strip().upper())
        sql += " ORDER BY date ASC, id ASC"
        return self._query(sql, params)

# ---
# Factoría inteligente que determina qué BD usar basándose en el .env
# ---
def _normalize_search_text(value: str) -> str:
    txt = (value or '').strip().lower()
    for src, dst in (
        ('á', 'a'), ('é', 'e'), ('í', 'i'), ('ó', 'o'), ('ú', 'u'), ('ü', 'u'),
    ):
        txt = txt.replace(src, dst)
    return txt


def _sql_norm_expr(col_expr: str) -> str:
    expr = f"LOWER({col_expr})"
    for src, dst in (
        ('Á', 'a'), ('á', 'a'),
        ('É', 'e'), ('é', 'e'),
        ('Í', 'i'), ('í', 'i'),
        ('Ó', 'o'), ('ó', 'o'),
        ('Ú', 'u'), ('ú', 'u'),
        ('Ü', 'u'), ('ü', 'u'),
        ('Ñ', 'ñ'),
    ):
        expr = f"REPLACE({expr}, '{src}', '{dst}')"
    return expr


def _build_expense_search_query(
    query: str = '',
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    category: Optional[str] = None,
    expense_type: Optional[str] = None,
    payment_method: Optional[str] = None,
    include_paid: bool = True,
) -> Tuple[str, List]:
    """Construye una consulta SQL parametrizada sobre todos los años de expenses (insensible a mayúsculas, acentos y Ñ)."""
    clauses = []
    params: List = []

    if not include_paid:
        clauses.append("status = 'pending'")

    q = (query or '').strip()
    if q:
        q_norm = _normalize_search_text(q)
        q_id = q_norm.lstrip('#').strip()
        like_text = f'%{q_norm}%'
        id_clause = 'CAST(id AS TEXT) LIKE ?'
        m_expr = _sql_norm_expr("COALESCE(merchant, '')")
        d_expr = _sql_norm_expr("COALESCE(details, '')")
        c_expr = _sql_norm_expr("COALESCE(category, '')")
        search_parts = [
            f"{m_expr} LIKE ?",
            f"{d_expr} LIKE ?",
            f"{c_expr} LIKE ?",
            id_clause,
        ]
        params.extend([like_text, like_text, like_text, f'%{q_id or q_norm}%'])
        clauses.append('(' + ' OR '.join(search_parts) + ')')

    if date_from:
        clauses.append('date >= ?')
        params.append(str(date_from).strip())

    if date_to:
        clauses.append('date <= ?')
        params.append(str(date_to).strip())

    if category:
        clauses.append("UPPER(COALESCE(category, '')) LIKE ?")
        params.append(f'%{str(category).strip().upper()}%')

    if expense_type:
        clauses.append('type = ?')
        params.append(str(expense_type).strip())

    if payment_method:
        pm = str(payment_method).strip().upper()
        if pm == 'EFECTIVO':
            clauses.append("UPPER(COALESCE(payment_method, 'TARJETA')) = 'EFECTIVO'")
        elif pm == 'TARJETA':
            clauses.append("UPPER(COALESCE(payment_method, 'TARJETA')) != 'EFECTIVO'")

    sql = 'SELECT * FROM expenses'
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY date DESC, id DESC'
    return sql, params


def get_database_manager(db_path: Optional[str] = None) -> BaseDatabaseManager:
    import os
    load_settings()

    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    db_id = os.getenv("CLOUDFLARE_D1_DATABASE_ID")
    api_token = os.getenv("CLOUDFLARE_API_TOKEN")

    if any((account_id, db_id, api_token)) and not all((account_id, db_id, api_token)):
        raise DatabaseUnavailable('Configuración D1 incompleta: revisa CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_D1_DATABASE_ID y CLOUDFLARE_API_TOKEN en .env.')

    if account_id and db_id and api_token:
        print("[DB] Configuración de Cloudflare D1 detectada. Usando base de datos en la NUBE.")
        return CloudflareDatabaseManager(account_id, db_id, api_token, os.getenv("CLOUDFLARE_EMAIL"))
    else:
        print("[DB] Usando base de datos SQLite LOCAL.")
        return LocalDatabaseManager(db_path)

# Compatibilidad hacia atrás para módulos que importan "DatabaseManager"
DatabaseManager = get_database_manager
