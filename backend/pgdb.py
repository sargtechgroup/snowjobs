"""PostgreSQL storage for the app.

Every "collection" is one table `yh_<name>` with a JSONB `doc` column. The small query layer below
understands the filter / update vocabulary the rest of the backend uses ($set, $in, $exists, …), so
server.py talks to Postgres through the same calls it always used.

Conditional updates run inside a transaction with the matched rows locked (SELECT … FOR UPDATE), so
"update only if still open" style checks stay safe when two requests race.
"""
import asyncio
import json
import os
import re
from datetime import datetime
from typing import Any, Optional

import asyncpg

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


def _narrow(flt: dict) -> dict:
    """Top-level plain equalities, which Postgres can answer from the JSONB index."""
    return {k: v for k, v in (flt or {}).items()
            if not k.startswith("$") and "." not in k and isinstance(v, (str, int, float, bool)) and v is not None}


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

    async def _rows(self, flt: dict, conn=None, lock: bool = False) -> list[tuple[int, dict]]:
        await self._db.ensure_table(self.name)
        sql = f"SELECT pk, doc FROM {self.table} WHERE doc @> $1::jsonb ORDER BY pk" + (" FOR UPDATE" if lock else "")
        rows = await (conn or await self._db.pool()).fetch(sql, json.dumps(_enc(_narrow(flt))))
        out = [(r["pk"], _dec(json.loads(r["doc"]))) for r in rows]
        return [(pk, d) for pk, d in out if matches(d, flt)]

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
        await self._db.ensure_table(self.name)
        pk = await (await self._db.pool()).fetchval(
            f"INSERT INTO {self.table} (doc) VALUES ($1::jsonb) RETURNING pk", json.dumps(_enc(doc)))
        return Result(upserted_id=pk)

    async def _update(self, flt: dict, update: dict, upsert: bool, many: bool) -> Result:
        await self._db.ensure_table(self.name)
        async with (await self._db.pool()).acquire() as conn, conn.transaction():
            rows = await self._rows(flt, conn, lock=True)
            if not rows and upsert:
                base = {k: v for k, v in flt.items() if not k.startswith("$") and not (isinstance(v, dict) and any(x.startswith("$") for x in v))}
                doc: dict = {}
                for k, v in base.items():
                    p, key = _parent(doc, k)
                    p[key] = v
                pk = await conn.fetchval(f"INSERT INTO {self.table} (doc) VALUES ($1::jsonb) RETURNING pk",
                                         json.dumps(_enc(apply_update(doc, update, inserting=True))))
                return Result(upserted_id=pk)
            modified = 0
            for pk, doc in rows if many else rows[:1]:
                before = json.dumps(_enc(doc), sort_keys=True)
                after = json.dumps(_enc(apply_update(doc, update)), sort_keys=True)
                if after != before:
                    await conn.execute(f"UPDATE {self.table} SET doc = $1::jsonb WHERE pk = $2", after, pk)
                    modified += 1
            return Result(matched=len(rows) if many else min(len(rows), 1), modified=modified)

    async def update_one(self, flt: dict, update: dict, upsert: bool = False) -> Result:
        return await self._update(flt, update, upsert, many=False)

    async def update_many(self, flt: dict, update: dict, upsert: bool = False) -> Result:
        return await self._update(flt, update, upsert, many=True)

    async def delete_one(self, flt: dict) -> Result:
        """Only used to end a sign-in session."""
        async with (await self._db.pool()).acquire() as conn, conn.transaction():
            rows = await self._rows(flt, conn, lock=True)
            if rows:
                await conn.execute(f"DELETE FROM {self.table} WHERE pk = $1", rows[0][0])
            return Result(deleted=min(len(rows), 1))

    async def create_indexes(self, models: list) -> None:
        """Unique single-field indexes become unique Postgres indexes; the JSONB index covers the rest."""
        await self._db.ensure_table(self.name)
        for m in models:
            d = m.document
            keys = list(d["key"].keys())
            if d.get("unique") and len(keys) == 1 and re.fullmatch(r"\w+", keys[0]):
                await (await self._db.pool()).execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {self.table}_{keys[0]}_uq ON {self.table} ((doc->>'{keys[0]}')) "
                    f"WHERE doc->>'{keys[0]}' IS NOT NULL")


def _parse_pg_conn() -> dict[str, Any]:
    """Read PostgreSQL connection settings from Azure App Service connection string or POSTGRES_* env vars."""
    raw = (
        os.environ.get("CUSTOMCONNSTR_AZURE_POSTGRESQL_CONNECTIONSTRING")
        or os.environ.get("POSTGRESQLCONNSTR_AZURE_POSTGRESQL_CONNECTIONSTRING")
        or os.environ.get("AZURE_POSTGRESQL_CONNECTIONSTRING")
        or ""
    ).strip()
    if raw:
        if raw.startswith(("postgres://", "postgresql://")):
            return {"dsn": raw}
        kv: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k.strip().lower()] = v.strip()
        host = kv.get("server") or kv.get("host") or os.environ.get("POSTGRES_HOST", "")
        port = int(kv.get("port") or os.environ.get("POSTGRES_PORT") or 5432)
        database = kv.get("database") or kv.get("dbname") or os.environ.get("POSTGRES_DB", "")
        user = kv.get("user id") or kv.get("userid") or kv.get("user") or kv.get("uid") or os.environ.get("POSTGRES_USER", "")
        password = kv.get("password") or kv.get("pwd") or os.environ.get("POSTGRES_PASSWORD", "")
        return {"host": host, "port": port, "database": database, "user": user, "password": password}
    return {
        "host": os.environ["POSTGRES_HOST"],
        "port": int(os.environ.get("POSTGRES_PORT") or 5432),
        "database": os.environ["POSTGRES_DB"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
    }


class Database:
    def __init__(self):
        self._pool: Optional[asyncpg.Pool] = None
        self._lock = asyncio.Lock()
        self._tables: set[str] = set()
        self._colls: dict[str, Collection] = {}

    async def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            async with self._lock:
                if self._pool is None:
                    conn_cfg = _parse_pg_conn()
                    host = str(conn_cfg.get("host") or conn_cfg.get("dsn") or "")
                    ssl_mode = (os.environ.get("POSTGRES_SSL") or "").strip().lower()
                    if not ssl_mode and (".postgres.database.azure.com" in host or ".neon.tech" in host or ".supabase.co" in host):
                        ssl_mode = "require"
                    kwargs: dict[str, Any] = {
                        **conn_cfg,
                        "min_size": 1,
                        "max_size": 8,
                        "command_timeout": 30,
                    }
                    if ssl_mode and ssl_mode != "disable":
                        kwargs["ssl"] = ssl_mode
                    self._pool = await asyncpg.create_pool(**kwargs)
        return self._pool

    async def ensure_table(self, name: str) -> None:
        if name in self._tables:
            return
        if not re.fullmatch(r"[a-z_]+", name):
            raise ValueError("bad collection name")
        p = await self.pool()
        await p.execute(f"CREATE TABLE IF NOT EXISTS yh_{name} (pk BIGSERIAL PRIMARY KEY, doc JSONB NOT NULL)")
        await p.execute(f"CREATE INDEX IF NOT EXISTS yh_{name}_doc_gin ON yh_{name} USING GIN (doc jsonb_path_ops)")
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
        if self._pool:
            await self._pool.close()
