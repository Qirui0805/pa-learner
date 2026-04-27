import json
from fastapi import APIRouter, Depends, HTTPException
import aiosqlite

from ..database import get_db
from ..models import AnnotationIn, AnnotationOut

router = APIRouter(prefix="/annotations", tags=["annotations"])


def _row_to_out(row) -> dict:
    d = dict(row)
    d["payload"] = json.loads(d["payload"])
    return d


@router.get("/{symbol_id}", response_model=list[AnnotationOut])
async def get_annotations(symbol_id: int, db: aiosqlite.Connection = Depends(get_db)):
    # Get symbol info first
    async with db.execute("SELECT symbol, exchange FROM symbols WHERE id=?", (symbol_id,)) as cur:
        sym_row = await cur.fetchone()
    if not sym_row:
        raise HTTPException(404, "Symbol not found")
    async with db.execute(
        "SELECT * FROM annotations WHERE symbol=? AND exchange=? ORDER BY created_at",
        (sym_row["symbol"], sym_row["exchange"])
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_out(r) for r in rows]


@router.post("/{symbol_id}", response_model=AnnotationOut)
async def create_annotation(
    symbol_id: int,
    body: AnnotationIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    async with db.execute("SELECT symbol, exchange FROM symbols WHERE id=?", (symbol_id,)) as cur:
        sym_row = await cur.fetchone()
    if not sym_row:
        raise HTTPException(404, "Symbol not found")
    cur = await db.execute(
        "INSERT INTO annotations (symbol, exchange, type, payload) VALUES (?, ?, ?, ?)",
        (sym_row["symbol"], sym_row["exchange"], body.type, json.dumps(body.payload))
    )
    await db.commit()
    ann_id = cur.lastrowid
    async with db.execute("SELECT * FROM annotations WHERE id=?", (ann_id,)) as cur2:
        row = await cur2.fetchone()
    return _row_to_out(row)


@router.put("/{annotation_id}", response_model=AnnotationOut)
async def update_annotation(
    annotation_id: int,
    body: AnnotationIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    await db.execute(
        "UPDATE annotations SET payload=?, type=?, updated_at=datetime('now') WHERE id=?",
        (json.dumps(body.payload), body.type, annotation_id)
    )
    await db.commit()
    async with db.execute("SELECT * FROM annotations WHERE id=?", (annotation_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Annotation not found")
    return _row_to_out(row)


@router.delete("/{annotation_id}")
async def delete_annotation(annotation_id: int, db: aiosqlite.Connection = Depends(get_db)):
    async with db.execute("SELECT id FROM annotations WHERE id=?", (annotation_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Annotation not found")
    await db.execute("DELETE FROM annotations WHERE id=?", (annotation_id,))
    await db.commit()
    return {"ok": True}
