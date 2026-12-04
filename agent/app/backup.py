"""Backups: one .tar.gz with a pg_dump of the database and the stored files, in /data/backups.

Secrets are not included. Sensitive files and the LLM key stay encrypted with APP_SECRET, so keep a
copy of .env somewhere safe; restoring on a new server needs the same APP_SECRET.
Restore with scripts/restore.sh (it stops the stack, so it is not offered in the web UI).
"""
import asyncio
import json
import logging
import os
import re
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app import db, files

log = logging.getLogger(__name__)
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "/data/backups"))
NAME = re.compile(r"^wagent-\d{8}-\d{6}\.tar\.gz$")
DEFAULTS = {"enabled": True, "hour": 3, "keep": 7}


class BackupError(Exception):
    pass


async def settings() -> dict:
    return {**DEFAULTS, **await db.get_setting("backup", {})}


async def _run(*cmd: str) -> None:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise BackupError(f"{cmd[0]} failed: {err.decode(errors='replace')[:300]}")


async def create() -> dict:
    """Write a new backup and prune old ones. Returns its listing entry."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    name = f"wagent-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        dump = Path(tmp) / "db.dump"
        await _run("pg_dump", "--format=custom", "--no-owner", "--file", str(dump), os.environ["DATABASE_URL"])
        counts = {t: await db.pool().fetchval(f"SELECT count(*) FROM {t}") for t in ("messages", "files")}
        manifest = Path(tmp) / "manifest.json"
        manifest.write_text(json.dumps({"created": datetime.now(timezone.utc).isoformat(), "counts": counts}))
        partial = BACKUP_DIR / f".{name}.partial"

        def pack():
            with tarfile.open(partial, "w:gz") as tar:
                tar.add(manifest, "manifest.json")
                tar.add(dump, "db.dump")
                store = files.FILES_DIR / "store"
                if store.is_dir():
                    tar.add(store, "files/store")

        await asyncio.to_thread(pack)
        partial.rename(BACKUP_DIR / name)  # only complete archives get a real name
    await prune((await settings())["keep"])
    log.info("backup %s written", name)
    return entry(BACKUP_DIR / name)


def entry(path: Path) -> dict:
    stat = path.stat()
    return {"name": path.name, "size": stat.st_size,
            "created": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}


def listing() -> list[dict]:
    if not BACKUP_DIR.is_dir():
        return []
    return sorted((entry(p) for p in BACKUP_DIR.iterdir() if NAME.match(p.name)),
                  key=lambda e: e["name"], reverse=True)


def path_of(name: str) -> Path:
    if not NAME.match(name) or not (BACKUP_DIR / name).is_file():
        raise BackupError("backup not found")
    return BACKUP_DIR / name


async def prune(keep: int) -> None:
    for old in listing()[keep:]:
        (BACKUP_DIR / old["name"]).unlink(missing_ok=True)


def delete(name: str) -> None:
    path_of(name).unlink()


async def restore_into(archive: Path, database_url: str, files_dir: Path) -> dict:
    """Restore a backup into an empty database and files directory (used by restore.sh and tests)."""
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter="data")
        await _run("pg_restore", "--clean", "--if-exists", "--no-owner", "--dbname", database_url,
                   str(Path(tmp) / "db.dump"))
        store = Path(tmp) / "files" / "store"
        if store.is_dir():
            shutil.copytree(store, files_dir / "store", dirs_exist_ok=True)
        return json.loads((Path(tmp) / "manifest.json").read_text())


async def scheduler() -> None:
    """Daily backup at the configured local hour. Runs as a background task of the agent."""
    last_day = None
    while True:
        await asyncio.sleep(60)
        try:
            cfg = await settings()
            tz = ZoneInfo((await db.get_setting("persona", {})).get("timezone", "UTC"))
            now = datetime.now(tz)
            if cfg["enabled"] and now.hour == cfg["hour"] and last_day != now.date():
                last_day = now.date()
                await create()
        except Exception:
            log.exception("scheduled backup failed")


if __name__ == "__main__":  # python -m app.backup restore <archive>, used by scripts/restore.sh
    import sys

    if sys.argv[1:2] != ["restore"] or len(sys.argv) != 3:
        sys.exit("usage: python -m app.backup restore <archive>")
    info = asyncio.run(restore_into(Path(sys.argv[2]), os.environ["DATABASE_URL"], files.FILES_DIR))
    print(f"restored backup from {info['created']}: {info['counts']}")
