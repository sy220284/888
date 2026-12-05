"""Transactional size accounting for both reconstructible theory caches.

All writers use UPSERT (not REPLACE), so replacement, deletion and rollback
update the same persistent counters. Initial migration scans each table once.
"""
_TABLES = frozenset(("checkpoints", "structures"))


def ensure_cache_budget(conn, table):
    if table not in _TABLES or not conn.in_transaction:
        raise ValueError("invalid theory cache write context")
    if conn.execute("SELECT 1 FROM theory_cache_budget WHERE name=?", (table,)).fetchone():
        return
    conn.execute(
        f"INSERT INTO theory_cache_budget SELECT ?,count(*),coalesce(sum(size),0) FROM {table}",
        (table,),
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_lru ON {table}(touched,key)")
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_budget_insert
        AFTER INSERT ON {table} BEGIN
        UPDATE theory_cache_budget SET entries=entries+1, bytes=bytes+NEW.size
        WHERE name='{table}'; END""")
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_budget_update
        AFTER UPDATE OF size ON {table} BEGIN
        UPDATE theory_cache_budget SET bytes=bytes+NEW.size-OLD.size
        WHERE name='{table}'; END""")
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_budget_delete
        AFTER DELETE ON {table} BEGIN
        UPDATE theory_cache_budget SET entries=entries-1, bytes=bytes-OLD.size
        WHERE name='{table}'; END""")
    if table == "structures":
        conn.execute("DROP INDEX IF EXISTS structures_touched")


def trim_cache(conn, table, max_entries, max_bytes):
    """Remove oldest rows only; count/size reads are constant cost."""
    if table not in _TABLES or not conn.in_transaction:
        raise ValueError("invalid cache eviction context")
    count, size = conn.execute(
        "SELECT entries,bytes FROM theory_cache_budget WHERE name=?", (table,),
    ).fetchone()
    while count > max_entries or size > max_bytes:
        old = conn.execute(f"SELECT key,size FROM {table} ORDER BY touched,key LIMIT 128").fetchall()
        if not old:
            raise ValueError("theory cache accounting mismatch")
        remove = []
        for key, length in old:
            if count <= max_entries and size <= max_bytes:
                break
            remove.append((key,))
            count -= 1
            size -= length
        conn.executemany(f"DELETE FROM {table} WHERE key=?", remove)
