"""SQLite connection and row decoding helpers; existing storage format is unchanged."""
from .inline_binary import clean
import json
import os
import sqlite3
from contextlib import closing

def db():
    c = sqlite3.connect(os.environ.get("DATABASE_PATH", "/data/agentbridge.db"), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=10000")
    return c


def decode(row):
    if row is None:
        return None
    result = dict(row)
    for key in ("refs", "response_refs"):
        if result.get(key) is not None:
            result[key] = json.loads(result[key])
    if "instructions" in result and "assignee" in result:
        for key in ("title","instructions","response","refs","response_refs"):
            if key in result: result[key]=clean(result[key])
    if "expects_response" in result:
        result["expects_response"] = bool(result["expects_response"])
    return result


def run(sql, args=(), one=False):
    with closing(db()) as c, c:
        cur = c.execute(sql, args)
        rows = cur.fetchall()
        return decode(rows[0]) if one and rows else None if one else [decode(row) for row in rows]
