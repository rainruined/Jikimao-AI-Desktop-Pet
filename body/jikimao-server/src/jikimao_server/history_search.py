"""Optional per-role FTS5 candidate index, with exact substring verification.

Use Unicode character pairs so two-character Chinese or Japanese anchors work.
Hex encoding keeps punctuation inside a pair literal and outside the MATCH syntax.
The index contains no independent transcript and is updated in the message transaction.
"""
from contextlib import closing
from itertools import combinations
import sqlite3


_DDL = """CREATE VIRTUAL TABLE history_terms USING fts5(
    pairs, content='', columnsize=0, detail=none, tokenize='ascii'
)"""
_ADD = "INSERT INTO history_terms(rowid,pairs) VALUES (?,?)"
_REMOVE = "INSERT INTO history_terms(history_terms,rowid,pairs) VALUES ('delete',?,?)"


def _supports_index():
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(_DDL)
        return True
    except sqlite3.OperationalError:
        return False


AVAILABLE = _supports_index()


def initialize(db):
    if AVAILABLE:
        db.execute(_DDL)
        db.execute("PRAGMA user_version=2")
    else:
        db.execute("PRAGMA user_version=1")


def indexed(db):
    return AVAILABLE and db.execute("PRAGMA user_version").fetchone()[0] == 2


def _pairs(text):
    return {text[i:i+2].encode("utf-8").hex() for i in range(len(text) - 1)}


def _tokens(body, folded):
    value = folded or body
    if len(value) > 8192:
        # A pasted document must not create an unbounded intermediate index.
        # Always include it in the subsequent exact check.
        return "oversize"
    return " ".join(sorted(_pairs(value)))


def insert(db, mid, body, folded):
    if folded is not None and indexed(db):
        db.execute(_ADD, (mid, _tokens(body, folded)))


def remove(db, row):
    if row["folded"] is not None and indexed(db):
        db.execute(_REMOVE, (row["mid"], _tokens(row["body"], row["folded"])))


def update_session(db, sid, *, delete=False):
    if not indexed(db):
        return
    rows = db.execute("SELECT mid,body,folded FROM messages WHERE sid=? AND folded IS NOT NULL", (sid,))
    db.executemany(_REMOVE if delete else _ADD, (
        (row["mid"], _tokens(row["body"], row["folded"])) for row in rows
    ))


def matching_rows(db, sid, keys, offset, limit, *, before_id=None, oldest=False, human_only=False,
                  min_hits=1, owner_quotes=False):
    # A null session id is allowed only for explicit owner recall within
    # this role's database. It never widens normal history browsing.
    if sid is None and (not owner_quotes or offset):
        raise ValueError("Role search requires owner quotes and no recent offset")
    if indexed(db):
        # At most eight clues and 70 conjunctions. For a saturated search, prune
        # partial matches inside FTS instead of scoring every chat row in Python.
        terms = ["(" + " AND ".join(sorted(_pairs(term[:9]))) + ")" for term in keys]
        clauses = ("(" + " AND ".join(group) + ")" for group in combinations(terms, min_hits))
        args = ["oversize OR " + " OR ".join(clauses)]
        sql = """SELECT m.* FROM history_terms CROSS JOIN messages AS m ON m.mid=history_terms.rowid
                 WHERE history_terms MATCH ? AND m.folded IS NOT NULL"""
        order = "history_terms.rowid"
    else:
        args = []
        sql = "SELECT * FROM messages WHERE folded IS NOT NULL"
        order = "mid"
    if sid is not None:
        sql += " AND sid=?"
        args.append(sid)
    else:
        # Legacy sessions can overlap or have been imported out of order.
        order = "stamp " + ("ASC" if oldest else "DESC") + ", mid"
    if offset:
        # Find the oldest of the recent turns within this request's snapshot.
        # Newer turns inserted by another window must never shift the cutoff.
        sql += " AND mid < (SELECT mid FROM messages WHERE sid=? AND folded IS NOT NULL"
        args.append(sid)
        if before_id is not None:
            sql += " AND mid<?"
            args.append(before_id)
        sql += " ORDER BY mid DESC LIMIT 1 OFFSET ?)"
        args.append(offset - 1)
    elif before_id is not None:
        sql += " AND mid<?"
        args.append(before_id)
    # Pair matches alone can be scattered, overlapping, or in the wrong order.
    match = "instr(coalesce(nullif(folded,''),body),?)"
    if human_only or owner_quotes:
        sql += " AND role='human'"
    if owner_quotes:
        # attrs is compact JSON from _json(). Recheck the speaker on decoded rows.
        sql += """ AND length(trim(body)) BETWEEN 2 AND 360 AND body NOT LIKE '（別人の声）%'
                  AND instr(coalesce(attrs,''),'"name":"别人"')=0"""
    direction = "ASC" if oldest else "DESC"
    if min_hits > 1:
        strength = " + ".join(f"({match}>0)" for _ in keys)
        sql += f" AND ({strength}) >= ?"
        args.extend((*keys, min_hits))
        if min_hits < len(keys):
            order = f"({strength}) DESC, {order}"
            args.extend(keys)
    else:
        condition = " OR ".join(match for _ in keys)
        sql += f" AND ({condition})"
        args.extend(keys)
    return db.execute(f"{sql} ORDER BY {order} {direction} LIMIT ?", (*args, limit))


def dated_batches(db, sid, first, stop, keys, *, before_id, oldest):
    """One index seek per ISO date. The caller checks offsets, speakers and archives.

    Pre-rank exact topic hits within each date so repeated partial mentions
    cannot bury one precise match. Only the matching branch needs a sort.
    """
    from datetime import timedelta

    sql = ("SELECT stamp,role,body,attrs FROM messages INDEXED BY by_time "
           "WHERE stamp>=? AND stamp<? AND role='human' AND folded IS NOT NULL "
           "AND length(body) BETWEEN 2 AND 360")
    args = []
    if sid is not None:
        sql += " AND sid=?"
        args.append(sid)
    if before_id is not None:
        sql += " AND mid<?"
        args.append(before_id)
    check = "instr(coalesce(nullif(folded,''),body),?)>0"
    if keys:
        sql += " AND (" + " OR ".join(check for _ in keys) + ")"
        args.extend(keys)
    sql += " AND in_calendar(stamp) ORDER BY "
    if len(keys) > 1:
        sql += " + ".join(f"({check})" for _ in keys) + " DESC,"
        args.extend(keys)
    direction = "ASC" if oldest else "DESC"
    sql += f" stamp {direction},mid {direction}"
    indices = range((stop - first).days)
    for index in indices if oldest else reversed(indices):
        start = first + timedelta(days=index)
        end = start + timedelta(days=1)
        yield db.execute(sql, (start.isoformat(), end.isoformat(), *args))
