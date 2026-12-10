"""Publicaciones oficiales para el panel de Bolsa."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
import re
import sqlite3
import time
from xml.etree import ElementTree

import requests

from auto_scan_schedule import _NyseCalendar

DATABASE = Path(__file__).resolve().parents[1] / "database" / "market_bulletin.db"
BANXICO = "https://www.banxico.org.mx/rsscb/rss?BMXC_idioma=es&BMXC_canal="
SOURCES = {"fix": BANXICO + "fix", "rate": BANXICO + "tasObj",
           "news": "https://www.federalreserve.gov/feeds/press_monetary.xml"}


def download(key):
    response = requests.get(SOURCES[key], timeout=6)
    response.raise_for_status()
    items = ElementTree.fromstring(response.content).findall(".//{*}item")
    if key == "news":
        return [{"title": i.findtext("{*}title"), "date": i.findtext("{*}pubDate"),
                 "link": i.findtext("{*}link")} for i in items[:3]]
    item = items[0]
    observation = date.fromisoformat(re.search(r"\b\d{4}-\d{2}-\d{2}\b", item.findtext("{*}title")).group())
    value = float(item.find(".//{*}value").text)
    if not 0 < value < 1000:
        raise ValueError("Valor fuera de rango")
    return observation.isoformat(), value


def read_source(key):
    try:
        data = download(key)
    except (requests.RequestException, ElementTree.ParseError, ValueError, AttributeError, IndexError, TypeError):
        data = None
    if key == "news":
        return data or []
    with sqlite3.connect(DATABASE) as db:
        db.execute("CREATE TABLE IF NOT EXISTS observations (series TEXT, day TEXT, value REAL, PRIMARY KEY(series, day))")
        if data:
            db.execute("INSERT OR REPLACE INTO observations VALUES (?, ?, ?)", (key, *data))
        rows = db.execute("SELECT day, value FROM observations WHERE series=? ORDER BY day DESC LIMIT 2", (key,)).fetchall()
    return {"observations": rows, "cached": data is None}


@lru_cache(maxsize=1)
def sources(bucket):
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(SOURCES, pool.map(read_source, SOURCES)))


def bulletin():
    calendar = _NyseCalendar()
    day = datetime.now(timezone.utc).astimezone(calendar.timezone).date()
    holiday = day in calendar.holidays(day.year)
    reason = "Acción de Gracias" if holiday and day.month == 11 else "día feriado"
    return {**sources(int(time.time() // 900)), "holiday": reason if holiday else None}
