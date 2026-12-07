from typing import List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.db.models.niche import Niche
from app.schemas.niche import NicheCreate, NicheUpdate, NicheResponse

router = APIRouter(prefix="/niches", tags=["Niches"])

@router.get("", response_model=List[NicheResponse])
async def list_niches(db: AsyncSession = Depends(get_db)):
    stmt = select(Niche).order_by(Niche.id.desc())
    result = await db.execute(stmt)
    return result.scalars().all()

@router.post("", response_model=NicheResponse)
async def create_niche(payload: NicheCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(Niche).where(Niche.name == payload.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Tên ngách đã tồn tại")

    niche = Niche(**payload.model_dump())
    db.add(niche)
    await db.commit()
    await db.refresh(niche)
    return niche

@router.get("/{niche_id}", response_model=NicheResponse)
async def get_niche(niche_id: int, db: AsyncSession = Depends(get_db)):
    niche = await db.get(Niche, niche_id)
    if not niche:
        raise HTTPException(status_code=404, detail="Ngách không tồn tại")
    return niche

@router.put("/{niche_id}", response_model=NicheResponse)
async def update_niche(
    niche_id: int,
    payload: NicheUpdate,
    db: AsyncSession = Depends(get_db)
):
    niche = await db.get(Niche, niche_id)
    if not niche:
        raise HTTPException(status_code=404, detail="Ngách không tồn tại")

    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(niche, k, v)

    await db.commit()
    await db.refresh(niche)
    return niche

@router.delete("/{niche_id}")
async def delete_niche(niche_id: int, db: AsyncSession = Depends(get_db)):
    niche = await db.get(Niche, niche_id)
    if not niche:
        raise HTTPException(status_code=404, detail="Ngách không tồn tại")
    await db.delete(niche)
    await db.commit()
    return {"success": True, "message": f"Niche {niche_id} deleted"}
