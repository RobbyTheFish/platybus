"""DuckDB engine: one database instance, a pool of connections, limits and cancellation.

Every DuckDB access in Platybus goes through :class:`Engine`. Other modules either call
:meth:`Engine.execute` (interactive queries with limits) or borrow a raw connection with
:meth:`Engine.connection` (ETL statements, introspection).
"""

from __future__ import annotations

import contextlib
import hashlib
import queue
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Self

import duckdb
import pyarrow as pa

from platybus.catalog import Snapshot
from platybus.catalog.meta import DATA_SCHEMAS, ensure_meta, ensure_schemas
from platybus.config.loader import Project
from platybus.config.project import EngineConfig
from platybus.config.runtime import Mode, Runtime, resolve_runtime
from platybus.config.secrets import redact
from platybus.connectors.base import Connector
from platybus.engine.result import Column, QueryResult
from platybus.errors import (
    AlreadyExistsError,
    CatalogError,
    ConnectorError,
    InvalidRequestError,
    NotFoundError,
    PlatybusError,
    QueryCancelledError,
    QueryError,
    QueryTimeoutError,
)
from platybus.log import get_logger
from platybus.sqlutil import quote_ident
from platybus.stores.base import StoreBackend

log = get_logger(__name__)

Params = Sequence[Any] | Mapping[str, Any] | None
ConnectionHook = Callable[[duckdb.DuckDBPyConnection], None]

#: Statement types allowed in read-only mode (dashboards, MCP, read-only tokens).
#: EXPLAIN is excluded on purpose: ``EXPLAIN ANALYZE <dml>`` executes the statement.
READ_ONLY_TYPES = frozenset({"SELECT"})


def statement_types(sql: str) -> list[str]:
    """DuckDB statement types in ``sql`` (e.g. ``["SELECT", "INSERT"]``)."""
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise QueryError(str(exc)) from exc
    return [str(s.type).rsplit(".", 1)[-1] for s in statements]


class _Running:
    __slots__ = ("cancelled", "con", "timed_out")

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.con = con
        self.cancelled = False
        self.timed_out = False


#: Catalog alias of the private store for service tables (when the primary is not DuckLake).
SYSTEM_STORE = "platybus_system"


class Engine:
    """Pooled DuckDB access to the stores of a project.

    Every store is a catalog attached under its own name; connections ``USE`` the primary
    store, so ``schema.table`` refers to it and ``store.schema.table`` to any other.
    """

    def __init__(
        self,
        stores: Sequence[StoreBackend],
        *,
        primary: str | None = None,
        system: StoreBackend | None = None,
        runtime: Runtime | None = None,
        config: EngineConfig | None = None,
        secrets: Sequence[str] = (),
        project: Project | None = None,
    ) -> None:
        if not stores:
            raise CatalogError("a project needs at least one store")
        #: Project whose ``connections.yml`` is used for lazy attachment (optional).
        self.project = project
        self.runtime = runtime
        self.config = config or EngineConfig()  # type: ignore[call-arg]
        self.stores: dict[str, StoreBackend] = {}
        #: Stores that could not be attached: name -> error message (secrets masked).
        self.store_errors: dict[str, str] = {}
        self._secrets = list(secrets)
        db_config: dict[str, Any] = {}
        if self.config.threads:
            db_config["threads"] = self.config.threads
        if self.config.memory_limit:
            db_config["memory_limit"] = self.config.memory_limit
        self._db = duckdb.connect(":memory:", config=db_config)
        self._db.execute("SET TimeZone = 'UTC'")
        self._lock = threading.Lock()
        self._pool: queue.LifoQueue[duckdb.DuckDBPyConnection] = queue.LifoQueue()
        self._created = 0
        self._running: dict[str, _Running] = {}
        self._hooks_done: set[str] = set()
        #: Attached connections: name -> digest of the URL they are attached with.
        self._connectors: dict[str, str] = {}
        #: Connection names of ``connections.yml`` as last seen (detects removals).
        self._configured: set[str] = set(project.connections) if project else set()
        self._closed = False
        primary_name = primary or stores[0].name
        by_name = {store.name: store for store in stores}
        if primary_name not in by_name:
            self._db.close()
            raise CatalogError(f"primary store '{primary_name}' is not among the stores")
        self.primary: StoreBackend = by_name[primary_name]
        try:
            self._attach(self.primary)
            for store in stores:
                if store.name == primary_name:
                    continue
                try:
                    self._attach(store)
                except PlatybusError as exc:  # a broken secondary store must not block the rest
                    self.store_errors[store.name] = exc.message
                    log.warning("store not attached", store=store.name, error=exc.message)
            self._bootstrap(system)
        except BaseException:
            self._db.close()
            raise

    def _attach(self, store: StoreBackend) -> None:
        self._secrets.extend(store.secrets())
        try:
            store.attach(self._db)
        except (duckdb.Error, OSError) as exc:
            raise CatalogError(
                f"cannot attach store '{store.name}' ({store.type}): {self._error(exc)}"
            ) from None
        self.stores[store.name] = store

    def _bootstrap(self, system: StoreBackend | None) -> None:
        """Conventional schemas in the primary store; service tables where they belong."""
        try:
            ensure_schemas(self._db, self.primary.name, DATA_SCHEMAS)
        except (duckdb.Error, PlatybusError) as exc:
            log.warning("default schemas not created", store=self.primary.name, error=str(exc))
        if self.primary.type == "ducklake" or system is None:
            self.meta_catalog = self.primary.name
        else:
            # Service tables see many small updates: keep them out of Iceberg / a DWH.
            try:
                system.attach(self._db)
            except duckdb.Error as exc:
                raise CatalogError(f"cannot open the project state store: {exc}") from None
            self.meta_catalog = system.name
        ensure_meta(self._db, self.meta_catalog)
        self._use_sql = self._resolve_use()

    def _resolve_use(self) -> str:
        """The ``USE`` statement that makes the primary store the default catalog.

        ``USE <catalog>`` needs the catalog's default schema (``main``). Catalogs without
        one (Iceberg has only user namespaces) are entered through a data schema instead,
        so ``schema.table`` still resolves in the primary store; a bare ``table`` then
        means a table of that schema.
        """
        catalog = quote_ident(self.lake)
        probe = self._db.cursor()
        try:
            try:
                probe.execute(f"USE {catalog}")
                return f"USE {catalog}"
            except duckdb.Error as exc:
                rows = probe.execute(
                    "SELECT schema_name FROM duckdb_schemas() WHERE database_name = ? "
                    "AND NOT internal ORDER BY schema_name",
                    [self.lake],
                ).fetchall()
                existing = [str(row[0]) for row in rows]
                preferred = [s for s in DATA_SCHEMAS if s in existing] or existing
                if not preferred:
                    raise CatalogError(
                        f"store '{self.lake}' ({self.primary.type}) has no schemas and none "
                        f"could be created: {self._error(exc)}"
                    ) from None
                use = f"USE {catalog}.{quote_ident(preferred[0])}"
                probe.execute(use)
                return use
        except duckdb.Error as exc:
            raise CatalogError(
                f"cannot select store '{self.lake}' ({self.primary.type}): {self._error(exc)}"
            ) from None
        finally:
            probe.close()

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def open(cls, project: Project, mode: Mode | None = None) -> Engine:
        """Open the stores of ``project`` (lite defaults unless configured otherwise)."""
        from platybus.stores.builtin import system_store
        from platybus.stores.registry import create_store

        runtime = resolve_runtime(project, mode)
        primary = create_store(project, project.default_store)
        stores: list[StoreBackend] = [primary]
        errors: dict[str, str] = {}
        for name in project.stores:
            if name == project.default_store:
                continue
            try:
                stores.append(create_store(project, name))
            except PlatybusError as exc:
                errors[name] = exc.message
                log.warning("store misconfigured", store=name, error=exc.message)
        system = (
            None
            if primary.type == "ducklake"
            else system_store(project.state_dir, project.environ, SYSTEM_STORE)
        )
        engine = cls(
            stores,
            primary=primary.name,
            system=system,
            runtime=runtime,
            config=project.config.engine,
            secrets=project.secret_values(),
            project=project,
        )
        engine.store_errors.update(errors)
        return engine

    def attach_store(self, store: StoreBackend) -> None:
        """Attach one more store to a running engine (visible to all pooled connections)."""
        with self._lock:
            if store.name in self.stores:
                raise AlreadyExistsError(f"store '{store.name}' is already attached")
            self._attach(store)
            self.store_errors.pop(store.name, None)

    def detach_store(self, name: str) -> None:
        """Detach a secondary store."""
        with self._lock:
            if name == self.primary.name:
                raise InvalidRequestError("the primary store cannot be detached")
            if self.stores.pop(name, None) is None:
                self.store_errors.pop(name, None)
                return
            with contextlib.suppress(duckdb.Error):
                self._db.execute(f"DETACH {quote_ident(name)}")

    def store(self, name: str | None = None) -> StoreBackend:
        """An attached store by name (default: the primary one)."""
        if name is None or name == self.primary.name:
            return self.primary
        try:
            return self.stores[name]
        except KeyError:
            reason = self.store_errors.get(name)
            if reason:
                raise CatalogError(f"store '{name}' is not available: {reason}") from None
            raise NotFoundError(f"store '{name}' does not exist") from None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for running in self._running.values():
                running.cancelled = True
                running.con.interrupt()
        while True:
            try:
                self._pool.get_nowait().close()
            except queue.Empty:
                break
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def lake(self) -> str:
        """Catalog name of the primary store (the default target of ``schema.table``)."""
        return self.primary.name

    # ------------------------------------------------------------------ hooks
    def ensure_hook(self, key: str, hook: ConnectionHook) -> None:
        """Run ``hook`` once on the database (e.g. ATTACH an external source).

        Attachments made on the root connection are visible to every pooled connection.
        """
        with self._lock:
            if key in self._hooks_done:
                return
            hook(self._db)
            self._hooks_done.add(key)

    def forget_hook(self, key: str) -> None:
        with self._lock:
            self._hooks_done.discard(key)

    def attach_connector(self, connector: Connector) -> None:
        """Attach an external source (visible to all pooled connections).

        A connection is attached once per URL: when its URL changed since it was attached
        (edited in the UI, API or CLI), it is attached again, which replaces the previous
        attachment of that name.
        """
        digest = hashlib.sha256(connector.url.raw.encode()).hexdigest()
        with self._lock:
            if self._connectors.get(connector.name) == digest:
                return
            try:
                connector.attach(self._db)
            except duckdb.Error as exc:
                # The previous attachment may be gone: attach again on the next use.
                self._connectors.pop(connector.name, None)
                raise ConnectorError(
                    f"cannot attach connection '{connector.name}' ({connector.url.masked}): "
                    f"{redact(str(exc), [*self._secrets, *connector.url.secrets()])}"
                ) from None
            self._connectors[connector.name] = digest

    def detach_connector(self, name: str) -> None:
        """Detach a connection attached by :meth:`attach_connector` (no-op otherwise)."""
        with self._lock:
            if self._connectors.pop(name, None) is None:
                return
            with contextlib.suppress(duckdb.Error):
                self._db.execute(f"DETACH DATABASE IF EXISTS {quote_ident(name)}")

    def _forget_removed(self, current: set[str]) -> None:
        """Detach connections that were removed from ``connections.yml``."""
        removed = self._configured - current
        self._configured = set(current)
        for name in removed:
            self.detach_connector(name)

    def attach_referenced(self, sql: str) -> list[str]:
        """Attach the connections from ``connections.yml`` that ``sql`` refers to.

        ``select * from shop.public.orders`` attaches connection ``shop``;
        ``read_parquet('s3://partner/x.parquet')`` creates the secret of the connection
        for bucket ``partner``. Returns the attached names. Attach failures raise
        :class:`ConnectorError` when the reference is certain; when the SQL could not be
        parsed (heuristic detection) they are logged and the query proceeds.
        """
        if self.project is None:
            return []
        from platybus.connectors.manage import current_connections
        from platybus.connectors.refs import referenced_connections
        from platybus.connectors.registry import connector_for

        try:
            connections = current_connections(self.project)
        except PlatybusError as exc:
            log.warning("connections.yml unreadable; using the loaded copy", error=exc.message)
            connections = dict(self.project.connections)
        self._forget_removed(set(connections))
        names, exact = referenced_connections(
            connections,
            sql,
            exclude=frozenset({*self.stores, self.meta_catalog, "memory", "system", "temp"}),
        )
        attached: list[str] = []
        for name in names:
            try:
                connector = connector_for(
                    name, connections[name], self.project.environ, self.project.root
                )
                self.attach_connector(connector)
            except PlatybusError as exc:
                if not exact:
                    log.warning("lazy attach skipped", connection=name, error=exc.message)
                    continue
                if isinstance(exc, ConnectorError):
                    raise
                raise ConnectorError(f"connection '{name}': {exc.message}") from None
            attached.append(name)
        return attached

    # ------------------------------------------------------------------ pool
    def _new_connection(self) -> duckdb.DuckDBPyConnection:
        con = self._db.cursor()
        con.execute(self._use_sql)
        con.execute("SET TimeZone = 'UTC'")
        return con

    def _acquire(self) -> duckdb.DuckDBPyConnection:
        if self._closed:
            raise PlatybusError("engine is closed")
        try:
            return self._pool.get_nowait()
        except queue.Empty:
            pass
        with self._lock:
            if self._created < self.config.pool_size:
                self._created += 1
                return self._new_connection()
        try:
            return self._pool.get(timeout=self.config.query_timeout)
        except queue.Empty:
            raise QueryTimeoutError("all engine connections are busy; try again later") from None

    def _release(self, con: duckdb.DuckDBPyConnection) -> None:
        if self._closed:
            con.close()
            return
        with contextlib.suppress(duckdb.Error):  # no open transaction: the normal case
            con.execute("ROLLBACK")
        try:
            con.execute(self._use_sql)
        except duckdb.Error:
            con.close()
            with self._lock:
                self._created -= 1
            return
        self._pool.put(con)

    @contextmanager
    def connection(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Borrow a pooled connection (``USE lake`` already applied)."""
        con = self._acquire()
        try:
            yield con
        finally:
            self._release(con)

    # ------------------------------------------------------------------ queries
    def _error(self, exc: BaseException) -> str:
        return redact(str(exc), self._secrets)

    def execute(
        self,
        sql: str,
        params: Params = None,
        *,
        timeout: float | None = None,
        max_rows: int | None = None,
        read_only: bool = False,
        query_id: str | None = None,
    ) -> QueryResult:
        """Run ``sql`` with a timeout and row limit; returns an Arrow-backed result."""
        if not sql.strip():
            raise InvalidRequestError("empty SQL")
        types = statement_types(sql)
        if not types:
            raise InvalidRequestError("empty SQL")
        if read_only and any(t not in READ_ONLY_TYPES for t in types):
            raise InvalidRequestError(
                "only SELECT statements are allowed here "
                f"(got {', '.join(sorted(set(types) - READ_ONLY_TYPES))})"
            )
        self.attach_referenced(sql)
        limit = max_rows if max_rows is not None else self.config.max_rows
        budget = timeout if timeout is not None else self.config.query_timeout
        qid = query_id or uuid.uuid4().hex
        started = time.perf_counter()

        with self.connection() as con:
            running = _Running(con)
            with self._lock:
                if qid in self._running:
                    raise InvalidRequestError(f"query id {qid!r} is already running")
                self._running[qid] = running

            def _on_timeout() -> None:
                running.timed_out = True
                con.interrupt()

            timer = threading.Timer(budget, _on_timeout)
            timer.daemon = True
            timer.start()
            try:
                if running.cancelled:
                    raise QueryCancelledError("query was cancelled")
                if params is None:
                    con.execute(sql)
                else:
                    con.execute(sql, params)
                description = con.description
                table, truncated = self._fetch(con, limit)
            except duckdb.Error as exc:
                if running.timed_out:
                    raise QueryTimeoutError(f"query exceeded the {budget:g}s timeout") from None
                if running.cancelled:
                    raise QueryCancelledError("query was cancelled") from None
                raise QueryError(self._error(exc)) from None
            finally:
                timer.cancel()
                with self._lock:
                    self._running.pop(qid, None)

        elapsed = (time.perf_counter() - started) * 1000
        columns = [Column(str(d[0]), str(d[1])) for d in description or []]
        log.debug("query", query_id=qid, rows=table.num_rows, ms=round(elapsed, 1))
        return QueryResult(
            query_id=qid,
            columns=columns,
            table=table,
            truncated=truncated,
            elapsed_ms=round(elapsed, 3),
            statement_type=types[-1],
        )

    @staticmethod
    def _fetch(con: duckdb.DuckDBPyConnection, limit: int) -> tuple[pa.Table, bool]:
        if con.description is None:
            return pa.table({}), False
        reader = con.to_arrow_reader(batch_size=min(max(limit + 1, 1), 100_000))
        batches: list[pa.RecordBatch] = []
        total = 0
        truncated = False
        for batch in reader:
            if total + batch.num_rows > limit:
                batches.append(batch.slice(0, limit - total))
                truncated = True
                break
            batches.append(batch)
            total += batch.num_rows
        if not batches:
            return reader.schema.empty_table(), False
        return pa.Table.from_batches(batches, schema=reader.schema), truncated

    def run(self, sql: str, params: Params = None) -> None:
        """Execute statements without fetching results or limits (ETL, DDL)."""
        self.attach_referenced(sql)
        with self.connection() as con:
            try:
                if params is None:
                    con.execute(sql)
                else:
                    con.execute(sql, params)
            except duckdb.Error as exc:
                raise QueryError(self._error(exc)) from None

    def cancel(self, query_id: str) -> bool:
        """Interrupt a running query. Returns ``False`` if it is not running."""
        with self._lock:
            running = self._running.get(query_id)
            if running is None:
                return False
            running.cancelled = True
            running.con.interrupt()
        # An interrupt that arrives just before DuckDB starts executing is lost:
        # repeat it briefly while the query is still registered.
        threading.Thread(
            target=self._keep_interrupting, args=(query_id, running), daemon=True
        ).start()
        return True

    def _keep_interrupting(self, query_id: str, running: _Running) -> None:
        for _ in range(40):
            time.sleep(0.05)
            with self._lock:
                if self._running.get(query_id) is not running:
                    return
                running.con.interrupt()

    def running_queries(self) -> list[str]:
        with self._lock:
            return list(self._running)

    # ------------------------------------------------------------------ catalog
    def snapshots(self, table: str | None = None, store: str | None = None) -> list[Snapshot]:
        """Snapshots of a store (default: primary); empty for stores without them."""
        backend = self.store(store)
        with self.connection() as con:
            try:
                return backend.snapshots(con, table)
            except duckdb.Error as exc:
                raise QueryError(self._error(exc)) from None
