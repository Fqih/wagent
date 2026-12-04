"""Backups: archive contents, retention, API, and a real restore into a second database."""
import asyncio
import os
import tarfile

import asyncpg
import pytest

from app import backup, db, files, transport
from tests.test_stage2 import deliver, make_pdf

pytestmark = pytest.mark.anyio
RESTORE_DB = "wagent_restore_test"


@pytest.fixture
async def system(app_client, tmp_path, monkeypatch):
    http, gateway = app_client
    monkeypatch.setattr(files, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path / "backups")
    (tmp_path / "files").mkdir()
    token = (await http.post("/api/login", json={"password": "correct horse"})).json()["token"]
    http.headers["authorization"] = f"Bearer {token}"
    return http, tmp_path


@pytest.fixture
async def restore_url():
    """An empty second database on the test server."""
    url = os.environ["DATABASE_URL"]
    admin = await asyncpg.connect(url)
    await admin.execute(f"DROP DATABASE IF EXISTS {RESTORE_DB}")
    await admin.execute(f"CREATE DATABASE {RESTORE_DB}")
    yield url.rsplit("/", 1)[0] + f"/{RESTORE_DB}"
    await admin.execute(f"DROP DATABASE IF EXISTS {RESTORE_DB} WITH (FORCE)")
    await admin.close()


async def test_backup_restores_messages_and_files(system, restore_url):
    http, root = system
    await deliver(http, root / "files", "B1", "kontrak #sensitive", make_pdf("secret clause"), filename="kontrak.pdf")
    await deliver(http, root / "files", "B2", data=make_pdf("public memo"), filename="memo.pdf")
    created = (await http.post("/api/backups")).json()
    archive = root / "backups" / created["name"]
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "db.dump" in names and "manifest.json" in names
    assert sum(n.startswith("files/store/") for n in names) == 2
    assert not any(".env" in n for n in names)  # secrets never go into backups

    target = root / "restored"
    target.mkdir()
    info = await backup.restore_into(archive, restore_url, target)
    assert info["counts"] == {"messages": 4, "files": 2}
    conn = await asyncpg.connect(restore_url)
    rows = await conn.fetch("SELECT path, filename, sensitive FROM files ORDER BY id")
    migrations = await conn.fetchval("SELECT count(*) FROM schema_migrations")
    await conn.close()
    assert [(r["filename"], r["sensitive"]) for r in rows] == [("kontrak.pdf", True), ("memo.pdf", False)]
    assert migrations == len(list(db.MIGRATIONS.glob("*.sql")))
    for r in rows:  # same bytes, sensitive one still encrypted
        assert (target / r["path"]).read_bytes() == (root / "files" / r["path"]).read_bytes()


async def test_retention_settings_and_api(system):
    http, root = system
    for _ in range(3):
        await backup.create()
        await asyncio.sleep(1.05)  # names have one-second resolution
    res = await http.put("/api/backups/settings", json={"enabled": True, "hour": 4, "keep": 2})
    body = res.json()
    assert body["settings"] == {"enabled": True, "hour": 4, "keep": 2} and len(body["backups"]) == 2
    name = body["backups"][0]["name"]
    download = await http.get(f"/api/backups/{name}")
    assert download.status_code == 200 and download.content[:2] == b"\x1f\x8b"
    assert (await http.get("/api/backups/..%2F..%2Fetc%2Fpasswd")).status_code == 404
    assert (await http.delete(f"/api/backups/{name}")).status_code == 200
    assert len((await http.get("/api/backups")).json()["backups"]) == 1
    assert (await http.put("/api/backups/settings", json={"enabled": True, "hour": 25, "keep": 2})).status_code == 422


async def test_failed_dump_leaves_no_archive(system, monkeypatch):
    _, root = system
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:x@127.0.0.1:1/none")
    with pytest.raises(backup.BackupError, match="pg_dump failed"):
        await backup.create()
    assert backup.listing() == [] and not any((root / "backups").glob(".*partial"))
    await transport.drain()
