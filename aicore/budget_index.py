"""Derived SQLite state for the virtual journal. All callers hold a transaction."""
from itertools import groupby

from .errors import InvalidRequest

# Triggers also run for v1.12 writers, including processes open during migration.
TRIGGERS = {
    "virtual_append_only_v1": """BEFORE INSERT ON virtual_events BEGIN
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM virtual_events WHERE project=NEW.project AND attempt=NEW.attempt AND op=NEW.op
        ) THEN RAISE(ABORT,'invalid virtual append') END;
    END""",
    "virtual_append_v1": """AFTER INSERT ON virtual_events BEGIN
        SELECT CASE WHEN NOT EXISTS (
            SELECT 1 FROM virtual_totals WHERE project=NEW.project
            AND stamp=held+3*used+tail
            AND NEW.seq=(SELECT max(seq) FROM virtual_events WHERE project=NEW.project)
            AND tail=coalesce((SELECT max(seq) FROM virtual_events
                WHERE project=NEW.project AND seq<NEW.seq),0)
        ) THEN RAISE(ABORT,'invalid virtual totals') END;
        UPDATE virtual_totals SET held=held+NEW.held, used=used+NEW.used,
            stamp=stamp+NEW.held+3*NEW.used+NEW.seq-tail, tail=NEW.seq
            WHERE project=NEW.project;
        INSERT INTO virtual_open SELECT NEW.project,NEW.attempt,NEW.held,NULL
            WHERE NEW.op='reserve';
        UPDATE virtual_open SET units=NEW.reported,reported=NEW.reported
            WHERE NEW.op='overrun' AND project=NEW.project AND attempt=NEW.attempt;
        DELETE FROM virtual_open WHERE NEW.op IN ('settle','release')
            AND project=NEW.project AND attempt=NEW.attempt;
    END""",
    "virtual_new_v1": """AFTER INSERT ON virtual_projects BEGIN
        INSERT INTO virtual_totals VALUES(NEW.project,0,0,0,0);
    END""",
    **{f"virtual_no_{op}_v1": f"""BEFORE {op} ON virtual_events BEGIN
        SELECT RAISE(ABORT,'immutable virtual journal');
    END""" for op in ("DELETE", "UPDATE")},
}
DDL = {name: f"CREATE TRIGGER {name} {body}" for name, body in TRIGGERS.items()}


def check(ok):
    if not ok:
        raise InvalidRequest("virtual journal mismatch, stop workers and audit the database")


def guard(db):
    definitions = dict(db.execute("""SELECT name,sql FROM sqlite_master
        WHERE type='trigger' AND name IN (?,?,?,?,?)""", tuple(DDL)))
    check(definitions == DDL)


def install(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'virtual_%'")}
    if "virtual_totals" in tables:
        check("virtual_open" in tables)
        guard(db)
        return
    check("virtual_open" not in tables and not tables.intersection(DDL))
    check(not db.execute("""SELECT 1 FROM virtual_events WHERE project NOT IN
        (SELECT project FROM virtual_projects) LIMIT 1""").fetchone())
    db.execute("CREATE INDEX virtual_tail ON virtual_events(project,seq)")
    db.execute("CREATE INDEX virtual_attempt ON virtual_events(project,attempt,seq)")
    db.execute("CREATE INDEX virtual_overruns ON virtual_events(project,attempt) WHERE op='overrun'")
    db.execute("""CREATE TABLE virtual_totals(project TEXT PRIMARY KEY, held INTEGER NOT NULL,
        used INTEGER NOT NULL, tail INTEGER NOT NULL, stamp INTEGER NOT NULL,
        CHECK(held>=0 AND used>=0 AND stamp=held+3*used+tail))""")
    db.execute("""CREATE TABLE virtual_open(project TEXT NOT NULL, attempt TEXT NOT NULL,
        units INTEGER NOT NULL, reported INTEGER, PRIMARY KEY(project,attempt))""")
    for row in db.execute("SELECT * FROM virtual_projects"):
        audit(db, row, rebuild=True)
    for statement in DDL.values():
        db.execute(statement)


def totals(db, project):
    guard(db)
    row = db.execute("""SELECT held,used FROM virtual_totals WHERE project=?
        AND stamp=held+3*used+tail
        AND held=coalesce((SELECT sum(units) FROM virtual_open WHERE project=?),0)
        AND tail=coalesce(
            (SELECT max(seq) FROM virtual_events WHERE project=?),0)""", (project, project, project)).fetchone()
    check(row is not None)
    return tuple(row)


def pending(db, project):
    return {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT attempt,units,reported FROM virtual_open WHERE project=?", (project,))}


def audit(db, policy, *, rebuild=False):
    """Replay one attempt at a time. Invalid journal transitions cannot be repaired here."""
    project = policy["project"]
    check(policy["unit"] == "local-chat-v1" and type(policy["max_output"]) is int
          and 1 <= policy["max_output"] <= 8192 and type(policy["ceiling"]) is int
          and 1 <= policy["ceiling"] <= 10**9)
    rows = db.execute("""SELECT attempt,seq,op,held,used,reported FROM virtual_events
        WHERE project=? ORDER BY attempt,seq""", (project,))
    held = used = tail = count = 0
    opened = {}
    for attempt, events in groupby(rows, key=lambda r: r[0]):
        last = reported = None
        units = 0
        for _, seq, op, dh, du, value in events:
            count += 1
            tail = max(tail, seq)
            check(type(dh) is int and type(du) is int and seq > 0)
            if op in ("overrun", "settle"):
                check(type(value) is int and 1 <= value <= 1000000)
            else:
                check(value is None)
            if last is None and op == "reserve":
                check(2 <= dh <= policy["max_output"]+1 and du == 0)
            elif last == "reserve" and op == "dispatch":
                check(dh == du == 0)
            elif last in ("reserve", "dispatch") and op == "release":
                check(dh == -units and du == 0)
            elif last == "dispatch" and op == "overrun":
                check(value > units and dh == value-units and du == 0)
            elif last in ("dispatch", "overrun") and op == "settle":
                check(dh == -units and du == value <= units and (last != "overrun" or value == reported))
            elif last == "settle" and op == "reverse":
                check(dh == 0 and du == -reported)
            else:
                check(False)
            units += dh
            used += du
            last, reported = op, value
        if units:
            opened[attempt] = (units, reported)
            held += units
    check(0 <= used <= policy["ceiling"] <= 10**9)
    if rebuild:
        previous = db.execute("SELECT tail FROM virtual_totals WHERE project=?", (project,)).fetchone()
        # A truncated source journal is never a basis for a smaller balance.
        check(previous is None or previous[0] <= tail)
        db.execute("DELETE FROM virtual_open WHERE project=?", (project,))
        db.executemany("INSERT INTO virtual_open VALUES(?,?,?,?)",
                       ((project, a, *v) for a, v in opened.items()))
        db.execute("INSERT OR REPLACE INTO virtual_totals VALUES(?,?,?,?,?)",
                   (project, held, used, tail, held+3*used+tail))
    else:
        check(totals(db, project) == (held, used) and pending(db, project) == opened)
    return {"project": project, "events": count, "held": held, "used": used, "rebuilt": rebuild}
