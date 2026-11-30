"""Seed the canonical TESTING entries from the installed skill ledger."""

import re

from .collectors.common import utc_now


def testing_entries(ledger):
    section_level = None
    entries = {}
    for line in ledger.read_text(encoding="utf-8-sig").splitlines():
        heading = re.match(r"^(#+)\s+(.+)$", line)
        if heading:
            level = len(heading[1])
            if section_level is None and re.match(r"^TESTING\b", heading[2], re.IGNORECASE):
                section_level = level
                continue
            if section_level is not None and level <= section_level:
                break
        if section_level is None:
            continue
        fields = [field.strip() for field in line.strip().strip("|").split("|")]
        if len(fields) >= 3 and re.fullmatch(r"H-\d+", fields[0]):
            if fields[0] in entries or not fields[1] or not fields[2]:
                raise ValueError(f"Invalid or duplicate TESTING entry {fields[0]}.")
            entries[fields[0]] = fields[1], fields[2]
    if not entries:
        raise ValueError("No hypothesis entries were found in the ledger's TESTING section.")
    return entries


def seed(db, ledger):
    entries = testing_entries(ledger)
    db.execute("""
        CREATE TABLE IF NOT EXISTS hypotheses (
            hypothesis_id VARCHAR PRIMARY KEY, statement VARCHAR NOT NULL,
            change_spec VARCHAR NOT NULL, seed_source VARCHAR NOT NULL, status VARCHAR NOT NULL,
            evidence VARCHAR, created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL
        )
    """)
    now = utc_now()
    for hypothesis, (statement, method) in entries.items():
        db.execute("""
            INSERT INTO hypotheses VALUES (?, ?, ?, 'skill TESTING', 'testing', NULL, ?, ?)
            ON CONFLICT (hypothesis_id) DO UPDATE SET
                statement=excluded.statement, change_spec=excluded.change_spec,
                seed_source=excluded.seed_source,
                status='testing', evidence=NULL, updated_at=excluded.updated_at
            WHERE hypotheses.seed_source='working descriptions'
                OR hypotheses.statement IS DISTINCT FROM excluded.statement
                OR hypotheses.change_spec IS DISTINCT FROM excluded.change_spec
        """, [hypothesis, statement, method, now, now])
    return tuple(entries)
