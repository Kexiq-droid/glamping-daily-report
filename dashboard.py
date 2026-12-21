import argparse
import sqlite3
from contextlib import closing
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
DB = ROOT / "glamping.db"
DETAILS = """
SELECT substr(l.at,12,5),
       CASE l.source WHEN 'vk:1' THEN 'ВК · Кабинет 1' WHEN 'vk:2' THEN 'ВК · Кабинет 2'
                     WHEN 'site' THEN 'Сайт' ELSE l.source END,
       l.lead_id, l.visit_id,
       CASE WHEN l.visit_at IS NOT NULL THEN 'Связан · ' || substr(l.visit_at,12,5)
            WHEN l.visit_id IS NOT NULL THEN 'Ожидается' END,
       b.booking_id,
       CASE WHEN c.at IS NOT NULL THEN 'Отменена'
            WHEN EXISTS (SELECT 1 FROM payments p WHERE p.booking_id=b.booking_id) THEN 'Есть оплата'
            WHEN b.booking_id IS NOT NULL THEN 'Ждёт оплаты'
            ELSE 'Без брони' END
FROM leads_with_visits l
LEFT JOIN bookings b USING (source, lead_id)
LEFT JOIN cancellations c USING (booking_id)
WHERE l.at >= :day AND l.at < date(:day, '+1 day')
ORDER BY l.at, b.booking_id
"""
PAYMENTS = """
SELECT substr(at,12,5), payment_id, booking_id,
       CASE WHEN is_first THEN 'Первая предоплата' ELSE 'Доплата' END,
       CASE WHEN counted THEN nights ELSE 0 END,
       CASE WHEN nights IS NULL THEN 'Нет брони'
            WHEN counted THEN 'Учтён'
            WHEN NOT is_first THEN 'Повторно не учитывается'
            ELSE 'Бронь отменена' END
FROM payment_details
WHERE at >= :day AND at < date(:day, '+1 day')
ORDER BY at, payment_id
"""


def table_rows(cursor, empty):
    rows = []
    for row in cursor:
        cells = "".join(f"<td>{escape(str(v)) if v is not None else '—'}</td>" for v in row[:-1])
        status = escape(row[-1])
        rows.append(f'<tr>{cells}<td><span class="badge" data-status="{status}">{status}</span></td></tr>')
    return "".join(rows) or f'<tr><td colspan="{len(cursor.description)}">{empty}</td></tr>'


def render(day, path=DB):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        params = {"day": day}
        sql = (ROOT / "daily.sql").read_text(encoding="utf-8")
        _, leads, payments, nights = db.execute(sql, params).fetchone()
        rows = table_rows(db.execute(DETAILS, params), "За этот день заявок нет")
        history = table_rows(db.execute(PAYMENTS, params), "Нет платежей за этот день")
        last = db.execute("SELECT received, added FROM last_import").fetchone()
        stats = (f"Получено {last[0]} · Добавлено {last[1]} · Дублей {last[0]-last[1]} · Ошибок 0"
                 if last else "Загрузок ещё не было")
        missing = db.execute("SELECT * FROM unmatched").fetchone()
    template = Template((ROOT / "dashboard.html").read_text(encoding="utf-8-sig"))
    return template.substitute(day=day, leads=leads, payments=payments, nights=nights,
                               rows=rows, history=history, stats=stats, total=sum(missing),
                               visits=missing[0], orphan_bookings=missing[1],
                               orphan_payments=missing[2], cancellations=missing[3])


class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != "/":
            return self.send_error(404)
        try:
            day = parse_qs(url.query).get("date", ["2026-06-15"])[0]
            body = render(date.fromisoformat(day).isoformat(), self.server.db_path).encode()
        except ValueError:
            return self.send_error(400)
        except sqlite3.Error:
            return self.send_error(503, "Check glamping.db or run python main.py first")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("Сначала выполните python main.py с тем же путём к базе")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        server.db_path = args.db
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
