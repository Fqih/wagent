"""Admin API for the System page: backups."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import auth, backup, db

router = APIRouter(prefix="/api/backups", dependencies=[Depends(auth.require_admin)])


class BackupSettings(BaseModel):
    enabled: bool
    hour: int = Field(ge=0, le=23)
    keep: int = Field(ge=1, le=60)


@router.get("")
async def list_backups():
    return {"backups": backup.listing(), "settings": await backup.settings()}


@router.post("")
async def create_backup():
    try:
        return await backup.create()
    except backup.BackupError as err:
        raise HTTPException(500, str(err)) from err


@router.put("/settings")
async def put_settings(body: BackupSettings):
    await db.set_setting("backup", body.model_dump())
    await backup.prune(body.keep)
    return await list_backups()


@router.get("/{name}")
async def download(name: str):
    try:
        return FileResponse(backup.path_of(name), media_type="application/gzip", filename=name)
    except backup.BackupError as err:
        raise HTTPException(404, str(err)) from err


@router.delete("/{name}")
async def delete(name: str):
    try:
        backup.delete(name)
    except backup.BackupError as err:
        raise HTTPException(404, str(err)) from err
    return {"deleted": name}
