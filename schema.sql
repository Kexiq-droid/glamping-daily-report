-- События могут приходить разными файлами в любом порядке.
-- Связи разрешаются при чтении, когда обе записи доступны.
CREATE TABLE IF NOT EXISTS leads (
    source TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    visit_id TEXT,
    at TEXT NOT NULL,
    PRIMARY KEY (source, lead_id)
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id TEXT PRIMARY KEY NOT NULL,
    at TEXT NOT NULL
);

CREATE VIEW IF NOT EXISTS leads_with_visits AS
SELECT l.*, v.at AS visit_at
FROM leads AS l
LEFT JOIN visits AS v ON v.visit_id = l.visit_id;

CREATE TABLE IF NOT EXISTS bookings (
    booking_id TEXT PRIMARY KEY NOT NULL,
    source TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    nights INTEGER NOT NULL CHECK (nights > 0),
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY NOT NULL,
    booking_id TEXT NOT NULL,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cancellations (
    booking_id TEXT PRIMARY KEY NOT NULL,
    at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS payments_by_booking_time ON payments (booking_id, at, payment_id);

CREATE INDEX IF NOT EXISTS leads_by_time ON leads(at);
CREATE INDEX IF NOT EXISTS payments_by_time ON payments(at);
CREATE INDEX IF NOT EXISTS bookings_by_lead ON bookings(source, lead_id);

CREATE TABLE IF NOT EXISTS last_import (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    received INTEGER NOT NULL,
    added INTEGER NOT NULL
);

-- При одинаковом времени выбираем один платёж по ID.
CREATE VIEW IF NOT EXISTS ranked_payments AS
SELECT p.*, b.nights, c.at AS cancelled_at,
       p.payment_id = (
           SELECT q.payment_id FROM payments q
           WHERE q.booking_id = p.booking_id
           ORDER BY q.at, q.payment_id LIMIT 1
       ) AS is_first
FROM payments p
LEFT JOIN bookings b USING (booking_id)
LEFT JOIN cancellations c USING (booking_id);

CREATE VIEW IF NOT EXISTS payment_details AS
SELECT *, (is_first AND nights IS NOT NULL AND (cancelled_at IS NULL OR cancelled_at > at)) AS counted
FROM ranked_payments;

CREATE VIEW IF NOT EXISTS unmatched AS
SELECT
    (SELECT COUNT(*) FROM leads_with_visits WHERE visit_id IS NOT NULL AND visit_at IS NULL) AS visits,
    (SELECT COUNT(*) FROM bookings b LEFT JOIN leads l USING(source, lead_id) WHERE l.lead_id IS NULL) AS leads,
    (SELECT COUNT(*) FROM payments p LEFT JOIN bookings b USING(booking_id) WHERE b.booking_id IS NULL) AS payments,
    (SELECT COUNT(*) FROM cancellations c LEFT JOIN bookings b USING(booking_id) WHERE b.booking_id IS NULL) AS cancellations;
