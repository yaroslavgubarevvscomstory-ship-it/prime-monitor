import argparse
import logging
import subprocess
import sys
import json
import pandas as pd
from pathlib import Path
from datetime import date
from dotenv import dotenv_values
import hw4_payments as payments
import hw4_rates as rates

repo_path = Path(__file__).resolve().parents[2]  # задаю пути к файлам проекта
benchmark_path = repo_path / "src/prime/hw4_benchmark.py"
default_db = repo_path / "data/hw4_rates.sqlite"

def build_report(config, variant, storage, db_path):  # формирую недельный финансовый отчет
    start, end, days, currency = payments.get_variant(variant)

    if storage == "postgresql":
        data = payments.read_pg(config, start, end)
    else:
        data = payments.read_ch(config, start, end)

    daily = payments.prepare_daily(data, days)
    rates.init_db(db_path)
    rates_week, errors = rates.load_missing_rates(db_path, days, currency)
    return rates.make_report(daily, rates_week, currency, errors)

def run_benchmark(storage, query, start, end, repeats):  # запускаю замеры в отдельном процессе
    command = [sys.executable, str(benchmark_path), storage, query, start.isoformat(), end.isoformat(), str(repeats)]
    result = subprocess.run(command, cwd=repo_path, capture_output=True, text=True)
    if result.returncode != 0:
        logging.error("сбой замеров %s, код завершения %s", storage, result.returncode)
        raise RuntimeError("ошибка выполнения замеров")
    return json.loads(result.stdout)

def compare_storages(variant, repeats):  # сравниваю производительность двух баз
    start, end, days, currency = payments.get_variant(variant)
    pg = run_benchmark("postgresql", payments.query_pg, start, end, repeats)
    ch = run_benchmark("clickhouse", payments.query_ch, start, end, repeats)

    columns = ["day", "attempts", "successful", "revenue_kopecks"]
    pg_daily = payments.prepare_daily(pd.DataFrame(pg["rows"], columns=columns), days)
    ch_daily = payments.prepare_daily(pd.DataFrame(ch["rows"], columns=columns), days)
    payments.compare_daily(pg_daily, ch_daily)

    times = pd.DataFrame({"PostgreSQL": pg["times_ms"], "ClickHouse": ch["times_ms"]})  # вывожу отдельные замеры времени
    print("\nвремя каждого повтора, мс:")
    print(times.round(2).to_string(index=False))

    result = pd.DataFrame([  # вывожу медиану времени и пик памяти
        {"storage": "PostgreSQL", "median_ms": pg["median_ms"], "peak_mib": pg["peak_mib"]},
        {"storage": "ClickHouse", "median_ms": ch["median_ms"], "peak_mib": ch["peak_mib"]}
    ])
    print("\nпериод:", days[0].date(), "-", days[-1].date())
    print(result.round(2).to_string(index=False))

def main():  # создаю команды для запуска программы
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="утренняя выручка ПРАЙМ")
    commands = parser.add_subparsers(dest="command", required=True)

    report_cmd = commands.add_parser("report", help="недельный финансовый отчет")  # настраиваю команду отчета
    report_cmd.add_argument("--variant", type=int, required=True)
    report_cmd.add_argument("--storage", choices=["postgresql", "clickhouse"], default="postgresql")
    report_cmd.add_argument("--db", type=Path, default=default_db)

    compare_cmd = commands.add_parser("compare", help="сравнение производительности баз")  # настраиваю команду сравнения баз
    compare_cmd.add_argument("--variant", type=int, required=True)
    compare_cmd.add_argument("--repeats", type=int, default=5)

    refresh_cmd = commands.add_parser("refresh", help="принудительное обновление курса")  # настраиваю команду обновления курса
    refresh_cmd.add_argument("--variant", type=int, required=True)
    refresh_cmd.add_argument("--day", type=date.fromisoformat, required=True)
    refresh_cmd.add_argument("--db", type=Path, default=default_db)

    args = parser.parse_args()

    if args.variant < 1:  # проверяю параметры запуска
        parser.error("номер варианта должен быть положительным")

    try:
        if args.command == "report":
            config = dotenv_values(repo_path / ".env")
            report = build_report(config, args.variant, args.storage, args.db)
            print(report.to_string(index=False, na_rep=""))

        elif args.command == "compare":
            if args.repeats < 3:
                parser.error("необходимо минимум три повтора")
            compare_storages(args.variant, args.repeats)

        elif args.command == "refresh":
            start, end, days, currency = payments.get_variant(args.variant)
            if args.day not in days.date:
                parser.error("дата находится вне отчетной недели")
            rates.init_db(args.db)
            row = rates.refresh_rate(args.db, args.day, currency)
            print(pd.DataFrame([row]).to_string(index=False))

    except Exception as error:
        logging.error("ошибка выполнения %s: %s", args.command, type(error).__name__)
        sys.exit(1)

if __name__ == "__main__":
    main()
