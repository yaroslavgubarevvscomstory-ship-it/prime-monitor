import pandas as pd
from sqlalchemy import create_engine, text
import clickhouse_connect

def get_variant(variant):  # определяю параметры по номеру варианта
    if variant < 1:
        raise ValueError("некорректный номер варианта")

    first_day = pd.Timestamp("2025-04-07") + pd.Timedelta(days=variant - 1)
    days = pd.date_range(first_day, periods=7, freq="D")
    start = first_day.tz_localize("UTC")
    end = start + pd.Timedelta(days=7)
    currency = ["USD", "CNY", "JPY"][(variant - 1) % 3]
    return start, end, days, currency

# задаю запрос для postgresql
query_pg = """
SELECT (paid_at AT TIME ZONE 'UTC')::date AS day,
       COUNT(*) AS attempts,
       COUNT(*) FILTER (WHERE status = 'success') AS successful,
       CAST(COALESCE(SUM(amount) FILTER (WHERE status = 'success'), 0) * 100 AS bigint) AS revenue_kopecks
FROM prime.payments
WHERE paid_at >= :start AND paid_at < :end
GROUP BY day
ORDER BY day
"""

# задаю запрос для clickhouse
query_ch = """
SELECT toDate(paid_at, 'UTC') AS day,
       count() AS attempts,
       countIf(status = 'success') AS successful,
       toInt64(sumIf(amount, status = 'success') * 100) AS revenue_kopecks
FROM prime.payments
WHERE paid_at >= {start:DateTime('UTC')} AND paid_at < {end:DateTime('UTC')}
GROUP BY day
ORDER BY day
"""

def read_pg(config, start, end):  # получаю дневные показатели из postgresql
    engine = create_engine(config["PRIME_DSN"], pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            return pd.read_sql(text(query_pg), conn, params={"start": start, "end": end}, coerce_float=False)
    finally:
        engine.dispose()

def read_ch(config, start, end):  # получаю дневные показатели из clickhouse
    client = clickhouse_connect.get_client(host=config["CH_HOST"], port=int(config["CH_PORT"]), database=config["CH_DATABASE"], username=config["CH_USER"], password=config["CH_PASSWORD"], secure=True)
    try:
        result = client.query(query_ch, parameters={"start": start.to_pydatetime(), "end": end.to_pydatetime()})
        return pd.DataFrame(result.result_rows, columns=result.column_names)
    finally:
        client.close()

def prepare_daily(df, days):  # привожу результаты к единому формату
    df = df.copy()
    df["day"] = pd.to_datetime(df["day"])
    if df["day"].duplicated().any():
        raise ValueError("обнаружены дубли дат")
    if not df["day"].isin(days).all():
        raise ValueError("обнаружены даты вне отчетного периода")
    df = df.set_index("day").reindex(days, fill_value=0).rename_axis("day")
    if df.isna().any().any():
        raise ValueError("обнаружены пропущенные значения")
    return df.astype("int64")

def compare_daily(pg, ch):  # сверяю результаты двух баз
    mismatch = pg.ne(ch).any(axis=1)
    if mismatch.any():
        print(pd.concat({"PostgreSQL": pg.loc[mismatch], "ClickHouse": ch.loc[mismatch]}, axis=1))
        raise ValueError("обнаружены расхождения между базами")
    print("все показатели PostgreSQL и ClickHouse совпадают")
