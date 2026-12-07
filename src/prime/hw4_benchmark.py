import sys
import time
import json
from statistics import median
from datetime import datetime, timezone
from dotenv import dotenv_values

def peak_mib():  # определяю пик памяти процесса по функции преподавателя
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset / 2**20

    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == "darwin" else 2**10)

def measure(run_query, repeats):  # прогреваю соединение и измеряю время получения результата
    run_query()
    times = []

    for _ in range(repeats):
        t0 = time.perf_counter()
        rows = run_query()
        times.append((time.perf_counter() - t0) * 1000)

    return {"times_ms": times, "median_ms": median(times), "peak_mib": peak_mib(), "rows": [[str(row[0]), *map(int, row[1:])] for row in rows]}

def benchmark(storage, query, start, end, repeats):  # подключаюсь к выбранной базе и выполняю замеры
    config = dotenv_values(".env")
    params = {"start": start, "end": end}

    if storage == "postgresql":
        from sqlalchemy import create_engine, text
        engine = create_engine(config["PRIME_DSN"])
        try:
            with engine.connect() as conn:
                return measure(lambda: conn.execute(text(query), params).fetchall(), repeats)
        finally:
            engine.dispose()

    if storage == "clickhouse":
        import clickhouse_connect
        client = clickhouse_connect.get_client(host=config["CH_HOST"], port=int(config["CH_PORT"]), database=config["CH_DATABASE"], username=config["CH_USER"], password=config["CH_PASSWORD"], secure=True)
        try:
            return measure(lambda: client.query(query, parameters=params).result_rows, repeats)
        finally:
            client.close()

    raise ValueError("неизвестное хранилище")

if __name__ == "__main__":  # запускаю измерения в отдельном процессе
    storage, query, start, end, repeats = sys.argv[1:]
    try:
        result = benchmark(storage, query, datetime.fromisoformat(start), datetime.fromisoformat(end), int(repeats))
        print(json.dumps(result))
    except Exception as error:
        print(datetime.now(timezone.utc).isoformat(), type(error).__name__)
        sys.exit(1)
