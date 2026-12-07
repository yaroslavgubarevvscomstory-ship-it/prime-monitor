import requests
import xml.etree.ElementTree as ET
import pandas as pd
import sqlite3
import time
import logging
from datetime import datetime
from pathlib import Path
from math import isfinite

cbr_url = "https://www.cbr.ru/scripts/XML_daily.asp"
log = logging.getLogger("cbr")

def fetch_cbr(day):  # получаю ответ api с учетом возможных сбоев
    for attempt in range(1, 4):
        try:
            response = requests.get(cbr_url, params={"date_req": day.strftime("%d/%m/%Y")}, timeout=30)
        except (requests.ConnectionError, requests.Timeout) as error:
            log.warning("%s: попытка %d, %s", day, attempt, type(error).__name__)
            if attempt == 3:
                raise
        else:
            if response.status_code == 200:
                return response.content
            log.warning("%s: попытка %d, HTTP %d", day, attempt, response.status_code)
            if (response.status_code != 429 and not 500 <= response.status_code <= 599) or attempt == 3:
                response.raise_for_status()
                raise ValueError(f"неожиданный HTTP-статус: {response.status_code}")
        time.sleep(2 ** (attempt - 1))

def parse_cbr(content, day, currency):  # разбираю xml и получаю курс нужной валюты
    root = ET.fromstring(content)
    rate_date = datetime.strptime(root.get("Date"), "%d.%m.%Y").date()

    for valute in root.iter("Valute"):
        if valute.findtext("CharCode") == currency:
            unit_rate = valute.findtext("VunitRate")
            nominal = int(valute.findtext("Nominal"))
            value = float(valute.findtext("Value").replace(",", "."))
            rate = float(unit_rate.replace(",", ".")) if unit_rate else value / nominal

            if not isfinite(rate) or rate <= 0 or rate_date > day:
                raise ValueError("некорректный курс или дата курса")

            return {"request_date": day, "rate_date": rate_date, "currency": currency, "rate": rate}

    raise ValueError(f"валюта {currency} не найдена")

def init_db(db_path):  # создаю локальную базу для хранения курсов
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS fx_rates (
            request_date TEXT NOT NULL,
            rate_date TEXT NOT NULL,
            currency TEXT NOT NULL,
            rate REAL NOT NULL CHECK (rate > 0),
            PRIMARY KEY (request_date, currency)
        )
    """)
    conn.commit()
    conn.close()

def save_rate(db_path, row):  # сохраняю курс без дублирования
    conn = sqlite3.connect(db_path)
    conn.execute("""
        INSERT INTO fx_rates (request_date, rate_date, currency, rate)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (request_date, currency) DO UPDATE SET
            rate_date = excluded.rate_date,
            rate = excluded.rate
    """, (row["request_date"].isoformat(), row["rate_date"].isoformat(), row["currency"], row["rate"]))
    conn.commit()
    conn.close()

def read_rates(db_path, days, currency):  # получаю сохраненные курсы за отчетный период
    conn = sqlite3.connect(db_path)
    query = "SELECT * FROM fx_rates WHERE currency = ? AND request_date BETWEEN ? AND ? ORDER BY request_date"
    df = pd.read_sql_query(query, conn, params=(currency, days[0].date().isoformat(), days[-1].date().isoformat()))
    conn.close()
    return df

def load_missing_rates(db_path, days, currency):  # загружаю только недостающие курсы
    saved = read_rates(db_path, days, currency)
    saved_days = set(saved["request_date"])
    missing_days = [day.date() for day in days if day.date().isoformat() not in saved_days]
    errors = {}

    print("сохранено курсов:", len(saved_days))
    print("не хватает курсов:", len(missing_days))

    for day in missing_days:
        try:
            content = fetch_cbr(day)
            row = parse_cbr(content, day, currency)
            save_rate(db_path, row)
            print(f"{day}: курс сохранен")
        except (requests.RequestException, ET.ParseError, ValueError, TypeError, AttributeError, ZeroDivisionError) as error:
            errors[day.isoformat()] = str(error)
            log.warning("%s: курс не получен: %s", day, error)

    return read_rates(db_path, days, currency), errors

def make_report(payments, rates, currency, errors):  # объединяю выручку с курсами валют
    report = payments.reset_index().copy()
    rates = rates[rates["currency"] == currency].copy()
    rates["day"] = pd.to_datetime(rates["request_date"])
    rates["rate"] = pd.to_numeric(rates["rate"])

    report = report.merge(rates[["day", "rate_date", "rate"]], on="day", how="left", validate="one_to_one")
    report["currency"] = currency
    report["revenue_rub"] = report["revenue_kopecks"] / 100
    report["revenue_fx"] = (report["revenue_rub"] / report["rate"]).round(2)

    report["error"] = report["day"].dt.strftime("%Y-%m-%d").map(errors).fillna("")
    report.loc[report["rate"].isna() & (report["error"] == ""), "error"] = "курс недоступен"

    return report

def refresh_rate(db_path, day, currency):  # принудительно обновляю курс за выбранный день
    content = fetch_cbr(day)
    row = parse_cbr(content, day, currency)
    save_rate(db_path, row)
    return row
