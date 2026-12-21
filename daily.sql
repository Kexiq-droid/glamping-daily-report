-- Время нормализовано в UTC+03:00. Правая граница дня исключена.
SELECT :day AS date,
       (SELECT COUNT(*) FROM leads
        WHERE at >= :day AND at < date(:day, '+1 day')) AS unique_leads,
       COUNT(*) AS first_prepayments,
       COALESCE(SUM(nights), 0) AS sold_nights
FROM payment_details
WHERE at >= :day AND at < date(:day, '+1 day') AND counted = 1;
