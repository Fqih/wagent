"""Admin API for the Files page."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app import auth, files

router = APIRouter(prefix="/api/files", dependencies=[Depends(auth.require_admin)])


@router.get("")
async def list_files(q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=200)):
    return {"files": await files.search(q, limit=limit)}


@router.get("/{file_id}/download")
async def download(file_id: int):
    row = await files.get(file_id)
    if not row:
        raise HTTPException(404, "file not found")
    return Response(files.read_bytes(row), media_type=row["mime"],
                    headers={"content-disposition": f"attachment; filename*=UTF-8''{quote(row['filename'])}"})


@router.delete("/{file_id}")
async def delete(file_id: int):
    if not await files.delete(file_id):
        raise HTTPException(404, "file not found")
    return {"deleted": file_id}
