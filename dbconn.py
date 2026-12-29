"""Database connection factory: local SQLite file or remote Turso (libSQL).

``db.py`` was written against ``sqlite3`` (``sqlite3.Row``, named parameters,
``sqlite3.IntegrityError``).  The ``libsql`` client lacks those, so every
connection goes through this thin adapter and ``db.py`` sees one behaviour:

* rows support ``row["name"]``, ``row[0]``, ``row.keys()`` and ``dict(row)``;
* ``:name`` parameters work with a dict;
* constraint violations raise ``sqlite3.IntegrityError``;
* ``with conn:`` commits on success and rolls back on error.

Set ``TURSO_DATABASE_URL`` (and ``TURSO_AUTH_TOKEN``) to use Turso; otherwise
the SQLite file at ``path`` is used.
"""
import os
import re
import sqlite3
import threading

# Turso keeps a write transaction open across several network round trips, and a
# second concurrent writer then waits ~10 s and fails.  Writers therefore take
# turns inside this process (run the app as ONE process; use threads).
_WRITE_LOCK = threading.RLock()
_READ_ONLY = ("SELECT", "PRAGMA")

_NAMED = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")


class Row(dict):
    """dict that also allows positional access, like ``sqlite3.Row``."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _positional(sql, params):
    """Turn ``:name`` placeholders plus a dict into ``?`` plus a tuple."""
    names = _NAMED.findall(sql)
    return _NAMED.sub("?", sql), tuple(params[n] for n in names)


class Cursor:
    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def _wrap(self, values):
        names = [d[0] for d in (self._cursor.description or ())]
        return Row(zip(names, values))

    def fetchone(self):
        values = self._cursor.fetchone()
        return None if values is None else self._wrap(values)

    def fetchall(self):
        return [self._wrap(values) for values in self._cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class Connection:
    def __init__(self, raw, remote):
        self._raw = raw
        self.remote = remote
        self._holds_lock = False

    def _acquire_for_write(self, sql):
        if self.remote and not self._holds_lock:
            words = sql.lstrip().split(None, 1)
            if not words or words[0].upper() not in _READ_ONLY:
                _WRITE_LOCK.acquire()
                self._holds_lock = True

    def _release(self):
        if self._holds_lock:
            self._holds_lock = False
            _WRITE_LOCK.release()

    def execute(self, sql, params=()):
        if isinstance(params, dict):
            sql, params = _positional(sql, params)
        self._acquire_for_write(sql)
        try:
            return Cursor(self._raw.execute(sql, tuple(params)))
        except ValueError as error:  # libsql reports constraint errors this way
            if "constraint failed" in str(error).lower():
                raise sqlite3.IntegrityError(str(error)) from error
            raise

    def commit(self):
        try:
            self._raw.commit()
        finally:
            self._release()

    def rollback(self):
        try:
            self._raw.rollback()
        finally:
            self._release()

    def close(self):
        try:
            self._raw.close()
        except Exception:
            pass
        self._release()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        # `with _connect() as conn` is the only way db.py uses a connection and
        # every fetch happens inside the block, so close it (no leaked sockets
        # against remote Turso).
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def connect(path):
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    if url:
        import libsql  # imported lazily so local dev needs no libsql
        raw = libsql.connect(database=url, auth_token=os.environ.get("TURSO_AUTH_TOKEN", ""))
        return Connection(raw, remote=True)
    raw = sqlite3.connect(path, timeout=10)
    raw.execute("PRAGMA busy_timeout = 10000")
    return Connection(raw, remote=False)
