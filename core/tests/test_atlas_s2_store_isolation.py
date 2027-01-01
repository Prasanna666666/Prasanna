"""Supplemental Stage 2 direct database opening and data-folder ownership checks."""

from __future__ import annotations

import ast
import hashlib
import hmac
import sqlite3
from pathlib import Path

import pytest
from conftest import KEY
from kit.db import EncryptionError
from kit.db import connect as open_store
from test_app import World

from atlas_core import designation, documents, learning, mail, memory, recordstore, tasks
from atlas_core.app import Core, CoreConfig
from atlas_core.records import InMemoryRecords

SRC = Path(__file__).resolve().parents[1] / "src" / "atlas_core"
CONNECTORS = {"kit.db.connect", "sqlite3.connect", "sqlite3.dbapi2.connect", "sqlcipher3.connect", "sqlcipher3.dbapi2.connect"}
DB_MODULES = {p.rsplit(".", 1)[0] for p in CONNECTORS}


def _qualified(expr: ast.expr, aliases: dict[str, str]) -> str:
    if isinstance(expr, ast.Name):
        return aliases.get(expr.id, "")
    if isinstance(expr, ast.Attribute):
        base = _qualified(expr.value, aliases)
        if base:
            return f"{base}.{expr.attr}"
    return ""


def _static_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                first = name.name.split(".")[0]
                aliases[name.asname or first] = name.name if name.asname else first
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for name in node.names:
                if node.module in DB_MODULES:
                    assert name.name != "*", f"database connector imported via wildcard: {node.module}"
                aliases[name.asname or name.name] = f"{node.module}.{name.name}"
        elif isinstance(node, ast.Assign):
            assignments.extend((target.id, node.value) for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            assignments.append((node.target.id, node.value))
    for _ in assignments:
        for target, value in assignments:
            if (
                target not in aliases
                and (resolved := _qualified(value, aliases))
                and any(name == resolved or name.startswith(resolved + ".") for name in CONNECTORS)
            ):
                aliases[target] = resolved
    return aliases


def _db_calls(source: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """Inventory static imported connectors, including simple assignment aliases."""
    tree = ast.parse(source)
    aliases = _static_aliases(tree)

    class Inventory(ast.NodeVisitor):
        def __init__(self) -> None:
            self.scope: list[str] = []
            self.calls: list[tuple[str, str, tuple[str, ...]]] = []

        def _with_scope(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            self.scope.append(node.name)
            self.generic_visit(node)
            self.scope.pop()

        visit_ClassDef = _with_scope
        visit_FunctionDef = _with_scope
        visit_AsyncFunctionDef = _with_scope

        def visit_Call(self, node: ast.Call) -> None:
            qualified = _qualified(node.func, aliases)
            if qualified in CONNECTORS:
                args = tuple(ast.unparse(arg) for arg in node.args)
                kwargs = tuple(f"{kw.arg}={ast.unparse(kw.value)}" for kw in node.keywords)
                self.calls.append((".".join(self.scope), qualified, args + kwargs))
            self.generic_visit(node)

    inventory = Inventory()
    inventory.visit(tree)
    return inventory.calls


@pytest.mark.parametrize(
    ("source", "connector"),
    [
        ("import kit.db\nkit.db.connect(p, k)", "kit.db.connect"),
        ("import kit.db as d\nd.connect(p, k)", "kit.db.connect"),
        ("from kit import db as d\ncall = d.connect\ncall(p, k)", "kit.db.connect"),
        ("from kit.db import connect as open_db\ncall = open_db\ncall(p, k)", "kit.db.connect"),
        ("from sqlite3 import connect as open_db\nopen_db(p, k)", "sqlite3.connect"),
        ("import sqlite3 as db\ndb.connect(p, k)", "sqlite3.connect"),
        ("from sqlcipher3 import dbapi2 as db\ncall = db.connect\ncall(p, k)", "sqlcipher3.dbapi2.connect"),
        ("from sqlcipher3.dbapi2 import connect as open_db\nopen_db(p, k)", "sqlcipher3.dbapi2.connect"),
    ],
)
def test_database_connector_inventory_resolves_qualified_and_aliased_calls(source, connector):
    assert _db_calls(source) == [("", connector, ("p", "k"))]


def test_database_connector_inventory_does_not_confuse_transport_connection():
    assert not _db_calls("from socket import socket\nsocket().connect(p)\ntransport.connect(p)")


@pytest.mark.criterion(11)
def test_foundation_database_open_calls_pin_connector_scope_path_and_key():
    own = "kit.db.connect"
    found = {str(path.relative_to(SRC)): sorted(calls) for path in SRC.rglob("*.py") if (calls := _db_calls(path.read_text(encoding="utf-8")))}
    expected = {
        name: [(cls + ".__init__", own, ("path", "key"))]
        for name, cls in (
            ("designation.py", "DesignationStore"),
            ("documents.py", "DocumentIndex"),
            ("mail.py", "MailIndex"),
            ("photo_index.py", "PhotoIndex"),
            ("memory.py", "MemoryStore"),
            ("learning.py", "LearningStore"),
            ("ledger.py", "Ledger"),
            ("recordstore.py", "RecordStore"),
            ("tasks.py", "TaskStore"),
        )
    }
    expected["mail_mirror.py"] = [("MailMirror._open", own, ("self._path", "self._key"))]  # the encrypted copy of Gmail, its own file
    # Reviewed exceptions are specific to private scratch copies / managed backups.
    expected["backup.py"] = sorted(
        [
            ("_snapshot", own, ("src", "key")),
            ("_snapshot", own, ("dst", "key")),
            ("_inspect", own, ("copy", "key")),
        ]
    )
    # UC-L18: the pre-migration snapshot beside the record store is reopened with the store's own key to verify its record count.
    expected["recordstore.py"] = sorted(
        [
            ("RecordStore.__init__", own, ("path", "key")),
            ("RecordStore.snapshot_before_migration", own, ("target", "self._key")),
        ]
    )
    # UC-L18 (reviewer P1): the pre-migration snapshot is copied with SQLite's online backup API; keyed opens use the store key, the unkeyed one is plain SQLite only.
    expected["maintenance.py"] = sorted(
        [
            ("_open_finance_copy", own, ("path", "key")),
            ("_open_finance_copy", "sqlite3.connect", ("str(path)",)),
        ]
    )
    expected["migration.py"] = sorted(
        [
            ("_scratch_copy", own, ("copy", "key")),
            ("_scratch_copy", "sqlite3.connect", ("str(copy)",)),
        ]
    )
    # PHO-04: the owner's earlier photo index is a plain SQLite file in the photo folder; it is only read, and not one byte of it is changed.
    expected["photo_earlier.py"] = [
        ("EarlierPhotos.__init__", "sqlite3.connect", ("database.resolve().as_uri() + '?mode=ro&immutable=1'", "uri=True", "check_same_thread=False"))
    ]
    assert found == expected


@pytest.mark.criterion(11)
def test_core_wires_only_its_own_synthetic_stores_to_their_dedicated_keys(tmp_path, monkeypatch):
    legacy = tuple(tmp_path / name for name in ("finance.db", "library.db", "aperture.db"))
    for path in legacy:
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE unrelated (note TEXT)")
            conn.execute("INSERT INTO unrelated VALUES ('outside-owned-folder')")
            conn.commit()
        finally:
            conn.close()
    before = {path: path.read_bytes() for path in legacy}

    w = World(tmp_path, mail=True)
    data = tmp_path / "core"
    expected = {data / f"{name}.db": KEY + "-" + name for name in ("tasks", "designation", "documents", "mail", "finance", "health", "memory", "edits")}
    expected[data / "learning.db"] = hmac.new(expected[data / "memory.db"].encode("utf-8"), b"atlas-learning-store-v1", hashlib.sha256).hexdigest()
    opens: list[tuple[Path, str]] = []

    def guarded_open(path, key):
        p = Path(path)
        assert p in expected and p.parent == data
        assert key == expected[p]
        opens.append((p, key))
        return open_store(path, key)

    for module in (designation, documents, learning, mail, memory, recordstore, tasks):
        monkeypatch.setattr(module, "connect", guarded_open)
    core = Core(
        CoreConfig(
            data_dir=data,
            socket_path=w.sock,
            task_key=expected[data / "tasks.db"],
            designation_key=expected[data / "designation.db"],
            documents_key=expected[data / "documents.db"],
            mail_key=expected[data / "mail.db"],
            anchor=w.anchor,
            os_permissions=w.os,
            manifest=w.manifest,
            model_record_key=b"k" * 32,
            runtime=w.runtime,
            open_bootstrap=True,
            clients=w.clients,
            documents=("documents", w.docs),
            mailbox=("mail", w.mailbox),
            records={name: (InMemoryRecords(name, []), expected[data / f"{name}.db"]) for name in ("finance", "health")},
            clock=w.clock,
            memory_key=expected[data / "memory.db"],
            edits_key=expected[data / "edits.db"],
        )
    )
    assert core.close()
    assert dict(opens) == expected and len(opens) == len(expected)
    assert set(data.glob("*.db")) == set(expected)
    assert {path: path.read_bytes() for path in legacy} == before
    for path, key in expected.items():
        conn = open_store(path, key)
        try:
            assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    with pytest.raises(EncryptionError):
        open_store(data / "health.db", expected[data / "finance.db"])
