"""Импорт событий из JSON и дневной отчёт по московскому времени."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MSK = timezone(timedelta(hours=3))

# Таблица и разрешённые поля. Имена в SQL берём только отсюда.
TABLES = {
    "lead": ("leads", ("source", "lead_id", "visit_id", "at")),
    "visit": ("visits", ("visit_id", "at")),
    "booking": ("bookings", ("booking_id", "source", "lead_id", "nights", "at")),
    "payment": ("payments", ("payment_id", "booking_id", "at")),
    "cancellation": ("cancellations", ("booking_id", "at")),
}


def moscow_time(value: str) -> str:
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("Для at укажите часовой пояс, например +03:00")
    return instant.astimezone(MSK).isoformat(timespec="microseconds")


def field_value(event: dict, field: str) -> str | int | None:
    value = event.get(field)
    if field == "visit_id" and event["type"] == "lead" and value is None:
        return None
    if field == "nights":
        if type(value) is not int or value <= 0:
            raise ValueError("nights должно быть положительным целым числом")
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Для {field} нужна непустая строка")
    return moscow_time(value) if field == "at" else value


def save_event(db: sqlite3.Connection, event: dict) -> int:
    if not isinstance(event, dict):
        raise ValueError("Ожидается объект JSON")
    kind = event.get("type")
    if not isinstance(kind, str) or kind not in TABLES:
        raise ValueError(f"Неизвестный тип события {kind!r}")

    table, fields = TABLES[kind]
    values = [field_value(event, field) for field in fields]
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    cursor = db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) ON CONFLICT DO NOTHING",
        values,
    )
    if cursor.rowcount == 0:
        # IS сравнивает и два NULL в необязательном visit_id.
        match = " AND ".join(f"{field} IS ?" for field in fields)
        if not db.execute(f"SELECT 1 FROM {table} WHERE {match}", values).fetchone():
            raise ValueError(f"Событие {kind} с этим ключом уже имеет другие данные")
    return cursor.rowcount


def import_events(db: sqlite3.Connection, events: list) -> dict:
    if not isinstance(events, list):
        raise ValueError("Ожидается массив событий JSON")
    added = 0
    with db:
        for number, event in enumerate(events, 1):
            try:
                added += save_event(db, event)
            except (ValueError, OverflowError, sqlite3.IntegrityError) as error:
                raise ValueError(f"Событие #{number}: {error}") from error
        if events:
            db.execute("INSERT OR REPLACE INTO last_import VALUES (1, ?, ?)", (len(events), added))
    return dict(received=len(events), added=added, duplicates=len(events) - added, errors=0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "events.json", help="Файл JSON")
    parser.add_argument("--db", type=Path, default=ROOT / "glamping.db", help="Файл базы SQLite")
    parser.add_argument("--date", type=date.fromisoformat, default="2026-06-15", help="ГГГГ-ММ-ДД")
    args = parser.parse_args()

    try:
        events = json.loads(args.input.read_text(encoding="utf-8-sig"))
        schema = (ROOT / "schema.sql").read_text(encoding="utf-8")
        report = (ROOT / "daily.sql").read_text(encoding="utf-8")
        with closing(sqlite3.connect(args.db)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(schema)
            stats = import_events(db, events)
            unmatched = dict(db.execute("SELECT * FROM unmatched").fetchone())
            if events:
                print(json.dumps({"import": stats, "unmatched": unmatched}), file=sys.stderr)
            row = db.execute(report, {"day": args.date.isoformat()}).fetchone()
            print(json.dumps(dict(row)))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
