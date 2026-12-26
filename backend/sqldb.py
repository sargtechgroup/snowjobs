"""Azure SQL (SQL Server) storage adapter for the app.

Mirrors pgdb.py's Mongo-like collection interface so server.py works unchanged against Azure SQL
Database. Each collection maps to table `dbo.yh_<name>` with a `pk BIGINT IDENTITY` and
`doc NVARCHAR(MAX)` JSON column. Uses pure-Python `python-tds` (`pytds`) with TLS so no native
ODBC drivers are required on Linux or Windows.
"""
import asyncio
import json
import os
import queue
import re
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Optional

import certifi
import pytds

_MISSING = object()


# ------------------------------------------------------------------ (de)serialisation
def _enc(v):
    if isinstance(v, datetime):
        return {"$dt": v.isoformat()}
    if isinstance(v, dict):
        return {k: _enc(x) for k, x in v.items() if k != "_id"}
    if isinstance(v, (list, tuple)):
        return [_enc(x) for x in v]
    return v


def _dec(v):
    if isinstance(v, dict):
        if len(v) == 1 and "$dt" in v:
            return datetime.fromisoformat(v["$dt"])
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


# ------------------------------------------------------------------ matching
def _get(doc, path: str):
    cur = doc
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _eq(have, want) -> bool:
    if want is None:
        return have is _MISSING or have is None
    if isinstance(have, list) and not isinstance(want, list):
        return want in have
    return have is not _MISSING and have == want


def _cmp(have, want, op) -> bool:
    if have is _MISSING or have is None:
        return False
    try:
        return op(have, want)
    except TypeError:
        return False


def _cond(have, cond) -> bool:
    if not (isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond)):
        return _eq(have, cond)
    for op, want in cond.items():
        if op == "$ne":
            ok = not _eq(have, want)
        elif op == "$in":
            ok = any(_eq(have, w) for w in want)
        elif op == "$nin":
            ok = not any(_eq(have, w) for w in want)
        elif op == "$exists":
            ok = (have is not _MISSING) == bool(want)
        elif op == "$gt":
            ok = _cmp(have, want, lambda a, b: a > b)
        elif op == "$gte":
            ok = _cmp(have, want, lambda a, b: a >= b)
        elif op == "$lt":
            ok = _cmp(have, want, lambda a, b: a < b)
        elif op == "$lte":
            ok = _cmp(have, want, lambda a, b: a <= b)
        elif op == "$regex":
            ok = isinstance(have, str) and re.search(want, have) is not None
        else:
            raise ValueError(f"Unsupported filter operator {op}")
        if not ok:
            return False
    return True


def matches(doc: dict, flt: dict) -> bool:
    for key, cond in (flt or {}).items():
        if key == "$or":
            if not any(matches(doc, f) for f in cond):
                return False
        elif key == "$and":
            if not all(matches(doc, f) for f in cond):
                return False
        elif not _cond(_get(doc, key), cond):
            return False
    return True


# ------------------------------------------------------------------ updating
def _parent(doc: dict, path: str):
    parts = path.split(".")
    for p in parts[:-1]:
        doc = doc.setdefault(p, {})
    return doc, parts[-1]


def apply_update(doc: dict, update: dict, inserting: bool = False) -> dict:
    for op, fields in update.items():
        if op == "$setOnInsert" and not inserting:
            continue
        for path, val in fields.items():
            parent, key = _parent(doc, path)
            if op in ("$set", "$setOnInsert"):
                parent[key] = val
            elif op == "$unset":
                parent.pop(key, None)
            elif op == "$inc":
                parent[key] = (parent.get(key) or 0) + val
            elif op == "$push":
                parent[key] = [*(parent.get(key) or []), val]
            elif op == "$addToSet":
                if val not in (parent.get(key) or []):
                    parent[key] = [*(parent.get(key) or []), val]
            elif op == "$pull":
                parent[key] = [x for x in (parent.get(key) or []) if x != val]
            else:
                raise ValueError(f"Unsupported update operator {op}")
    return doc


def _project(doc: dict, proj: Optional[dict]) -> dict:
    if not proj:
        return doc
    keep = {k.split(".")[0] for k, v in proj.items() if v and k != "_id"}
    if keep:
        return {k: v for k, v in doc.items() if k in keep}
    return {k: v for k, v in doc.items() if proj.get(k, 1) != 0}


class Result:
    def __init__(self, matched=0, modified=0, upserted_id=None, deleted=0):
        self.matched_count, self.modified_count, self.upserted_id, self.deleted_count = matched, modified, upserted_id, deleted


class Cursor:
    def __init__(self, coll: "Collection", flt: dict, proj: Optional[dict]):
        self._coll, self._flt, self._proj, self._sort = coll, flt, proj, []

    def sort(self, key, direction: int = 1):
        self._sort = key if isinstance(key, list) else [(key, direction)]
        return self

    async def to_list(self, length: Optional[int] = None) -> list[dict]:
        docs = [d for _, d in await self._coll._rows(self._flt)]
        for key, direction in reversed(self._sort):
            docs.sort(key=lambda d: ((v := _get(d, key)) not in (_MISSING, None), v if v not in (_MISSING, None) else 0),
                      reverse=direction < 0)
        return [_project(d, self._proj) for d in docs[:length]]

    def __aiter__(self):
        async def gen():
            for d in await self.to_list():
                yield d
        return gen()


class Collection:
    def __init__(self, database: "Database", name: str):
        self._db, self.name, self.table = database, name, f"yh_{name}"

    def _rows_sync(self, conn, flt: dict, lock: bool = False) -> list[tuple[int, dict]]:
        self._db._ensure_table_sync(conn, self.name)
        hint = " WITH (UPDLOCK, ROWLOCK)" if lock else ""
        with conn.cursor() as cur:
            cur.execute(f"SELECT pk, doc FROM dbo.{self.table}{hint} ORDER BY pk")
            rows = cur.fetchall()
        out = [(r[0], _dec(json.loads(r[1]))) for r in rows]
        return [(pk, d) for pk, d in out if matches(d, flt)]

    async def _rows(self, flt: dict) -> list[tuple[int, dict]]:
        def work(conn):
            return self._rows_sync(conn, flt, lock=False)
        return await self._db._run(work)

    def find(self, flt: Optional[dict] = None, projection: Optional[dict] = None) -> Cursor:
        return Cursor(self, flt or {}, projection)

    async def find_one(self, flt: Optional[dict] = None, projection: Optional[dict] = None, sort=None) -> Optional[dict]:
        cur = self.find(flt, projection)
        if sort:
            cur.sort(sort)
        docs = await cur.to_list(1)
        return docs[0] if docs else None

    async def count_documents(self, flt: Optional[dict] = None) -> int:
        return len(await self._rows(flt or {}))

    async def insert_one(self, doc: dict) -> Result:
        payload = json.dumps(_enc(doc))

        def work(conn):
            self._db._ensure_table_sync(conn, self.name)
            with conn.cursor() as cur:
                cur.execute(f"INSERT INTO dbo.{self.table} (doc) OUTPUT INSERTED.pk VALUES (%s)", (payload,))
                pk = cur.fetchone()[0]
            conn.commit()
            return Result(upserted_id=pk)

        return await self._db._run(work)

    async def _update(self, flt: dict, update: dict, upsert: bool, many: bool) -> Result:
        def work(conn):
            rows = self._rows_sync(conn, flt, lock=True)
            if not rows and upsert:
                base = {k: v for k, v in flt.items()
                        if not k.startswith("$") and not (isinstance(v, dict) and any(x.startswith("$") for x in v))}
                doc: dict = {}
                for k, v in base.items():
                    p, key = _parent(doc, k)
                    p[key] = v
                payload = json.dumps(_enc(apply_update(doc, update, inserting=True)))
                with conn.cursor() as cur:
                    cur.execute(f"INSERT INTO dbo.{self.table} (doc) OUTPUT INSERTED.pk VALUES (%s)", (payload,))
                    pk = cur.fetchone()[0]
                conn.commit()
                return Result(upserted_id=pk)
            modified = 0
            with conn.cursor() as cur:
                for pk, doc in rows if many else rows[:1]:
                    before = json.dumps(_enc(doc), sort_keys=True)
                    after = json.dumps(_enc(apply_update(doc, update)), sort_keys=True)
                    if after != before:
                        cur.execute(f"UPDATE dbo.{self.table} SET doc = %s WHERE pk = %s", (after, pk))
                        modified += 1
            conn.commit()
            return Result(matched=len(rows) if many else min(len(rows), 1), modified=modified)

        return await self._db._run(work)

    async def update_one(self, flt: dict, update: dict, upsert: bool = False) -> Result:
        return await self._update(flt, update, upsert, many=False)

    async def update_many(self, flt: dict, update: dict, upsert: bool = False) -> Result:
        return await self._update(flt, update, upsert, many=True)

    async def delete_one(self, flt: dict) -> Result:
        def work(conn):
            rows = self._rows_sync(conn, flt, lock=True)
            if rows:
                with conn.cursor() as cur:
                    cur.execute(f"DELETE FROM dbo.{self.table} WHERE pk = %s", (rows[0][0],))
            conn.commit()
            return Result(deleted=min(len(rows), 1))

        return await self._db._run(work)

    async def create_indexes(self, models: list) -> None:
        def work(conn):
            self._db._ensure_table_sync(conn, self.name)
            conn.commit()
        await self._db._run(work)


class Database:
    def __init__(self):
        self._pool: queue.LifoQueue = queue.LifoQueue(maxsize=6)
        self._tables: set[str] = set()
        self._colls: dict[str, Collection] = {}

    def _new_conn(self):
        return pytds.connect(
            dsn=os.environ["AZURE_SQL_HOST"],
            port=int(os.environ.get("AZURE_SQL_PORT") or 1433),
            database=os.environ["AZURE_SQL_DB"],
            user=os.environ["AZURE_SQL_USER"],
            password=os.environ["AZURE_SQL_PASSWORD"],
            cafile=certifi.where(),
            validate_host=False,
            autocommit=False,
            timeout=30,
        )

    @contextmanager
    def _acquire(self):
        conn = None
        try:
            conn = self._pool.get_nowait()
        except queue.Empty:
            conn = self._new_conn()
        broken = False
        try:
            yield conn
        except Exception:
            broken = True
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            if broken:
                try:
                    conn.close()
                except Exception:
                    pass
            else:
                try:
                    self._pool.put_nowait(conn)
                except queue.Full:
                    try:
                        conn.close()
                    except Exception:
                        pass

    def _run_sync(self, fn):
        try:
            with self._acquire() as conn:
                return fn(conn)
        except (pytds.OperationalError, pytds.InterfaceError, OSError):
            # Retry once with a fresh connection in case Azure SQL closed an idle socket.
            conn = self._new_conn()
            try:
                res = fn(conn)
                try:
                    self._pool.put_nowait(conn)
                except queue.Full:
                    conn.close()
                return res
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                raise

    async def _run(self, fn):
        return await asyncio.to_thread(self._run_sync, fn)

    def _ensure_table_sync(self, conn, name: str) -> None:
        if name in self._tables:
            return
        if not re.fullmatch(r"[a-z_]+", name):
            raise ValueError("bad collection name")
        with conn.cursor() as cur:
            cur.execute(
                f"IF OBJECT_ID('dbo.yh_{name}', 'U') IS NULL "
                f"CREATE TABLE dbo.yh_{name} (pk BIGINT IDENTITY(1,1) PRIMARY KEY, doc NVARCHAR(MAX) NOT NULL)"
            )
        conn.commit()
        self._tables.add(name)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name]

    def __getitem__(self, name: str) -> Collection:
        if name not in self._colls:
            self._colls[name] = Collection(self, name)
        return self._colls[name]

    async def close(self) -> None:
        while True:
            try:
                conn = self._pool.get_nowait()
                conn.close()
            except queue.Empty:
                break
            except Exception:
                pass
