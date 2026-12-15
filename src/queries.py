UPSERT_TICKET_SQL = """
INSERT INTO tickets (ticket_id, customer_id, created_at, updated_at, updated_at_order,
 status, channel, text_redacted, text_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(ticket_id) DO UPDATE SET customer_id=excluded.customer_id,
 created_at=excluded.created_at, updated_at=excluded.updated_at,
 updated_at_order=excluded.updated_at_order, status=excluded.status,
 channel=excluded.channel, text_redacted=excluded.text_redacted,
 text_hash=excluded.text_hash
WHERE excluded.updated_at_order IS NOT NULL AND (
 tickets.updated_at_order IS NULL
 OR excluded.updated_at_order > tickets.updated_at_order
)
"""
INSERT_REJECTION_SQL = """
INSERT INTO rejected (source_key, source_file, line_no, reason, raw)
VALUES (?, ?, ?, ?, ?) ON CONFLICT(source_key, line_no) DO UPDATE SET
 source_file=excluded.source_file, reason=excluded.reason, raw=excluded.raw
"""
SELECT_MISSING_CLASSIFICATIONS_SQL = """
SELECT DISTINCT t.text_hash, t.text_redacted FROM tickets t
LEFT JOIN classifications c ON c.text_hash=t.text_hash
WHERE c.text_hash IS NULL AND t.text_hash > ? ORDER BY t.text_hash LIMIT ?
"""
COUNT_MISSING_CLASSIFICATIONS_SQL = (
    "SELECT COUNT(DISTINCT t.text_hash) FROM tickets t "
    "LEFT JOIN classifications c ON c.text_hash=t.text_hash WHERE c.text_hash IS NULL"
)
INSERT_CLASSIFICATION_SQL = """
INSERT INTO classifications (text_hash, category, priority, sentiment, confidence, needs_human)
VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(text_hash) DO NOTHING
"""
SELECT_CURRENT_TICKETS_SQL = """
SELECT t.ticket_id, t.customer_id, t.created_at, t.updated_at, t.status, t.channel,
 c.category, c.priority, c.sentiment, c.confidence, t.text_redacted
FROM tickets t JOIN classifications c ON c.text_hash=t.text_hash ORDER BY t.ticket_id
"""
SELECT_DAILY_SUMMARY_SQL = """
SELECT substr(t.created_at, 1, 10) AS date, c.category, COUNT(*) AS tickets,
 SUM(CASE WHEN c.priority='urgent' THEN 1 ELSE 0 END) AS urgent_tickets
FROM tickets t JOIN classifications c ON c.text_hash=t.text_hash
GROUP BY date, c.category ORDER BY date, c.category
"""
SELECT_AGENT_CANDIDATES_SQL = """
SELECT t.ticket_id, t.customer_id, t.text_redacted, t.text_hash
FROM tickets t JOIN classifications c ON c.text_hash=t.text_hash
WHERE t.status='open' AND c.needs_human=1 ORDER BY t.ticket_id
"""
SELECT_AGENT_DECISION_SQL = "SELECT input_hash, action, refund_amount, kb_article, reason FROM agent_decisions WHERE ticket_id=?"
UPSERT_AGENT_DECISION_SQL = """
INSERT INTO agent_decisions (ticket_id, input_hash, action, refund_amount, kb_article, reason)
VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(ticket_id) DO UPDATE SET
 input_hash=excluded.input_hash, action=excluded.action,
 refund_amount=excluded.refund_amount, kb_article=excluded.kb_article,
 reason=excluded.reason
"""
SELECT_ESCALATION_CANDIDATES_SQL = """
SELECT t.ticket_id, t.customer_id, t.text_hash, d.input_hash, d.action,
 d.refund_amount, d.kb_article, d.reason
FROM tickets t JOIN classifications c ON c.text_hash=t.text_hash
JOIN agent_decisions d ON d.ticket_id=t.ticket_id
WHERE t.status='open' AND c.needs_human=1 ORDER BY t.ticket_id
"""
SELECT_REJECTIONS_SQL = "SELECT source_file, line_no, reason, raw FROM rejected ORDER BY source_file, line_no"
