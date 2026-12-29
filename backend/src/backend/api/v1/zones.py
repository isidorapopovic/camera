from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import Camera, Product, Store, User, Zone, ZoneProduct
from backend.db.session import get_db
from backend.schemas.setup import (
    LinkedProductOut,
    ZoneCreate,
    ZoneOut,
    ZoneProductLinkItem,
    ZoneUpdate,
)

router = APIRouter(prefix="/zones", tags=["zones"])


def _load_zone_out(db: Session, zone: Zone) -> ZoneOut:
    rows = db.execute(
        select(Product.id, Product.sku, Product.name, Product.category, ZoneProduct.is_primary)
        .join(ZoneProduct, ZoneProduct.product_id == Product.id)
        .where(ZoneProduct.zone_id == zone.id, Product.store_id == zone.store_id)
        .order_by(ZoneProduct.is_primary.desc(), Product.name)
    ).all()
    return ZoneOut(
        id=zone.id,
        store_id=zone.store_id,
        camera_id=zone.camera_id,
        name=zone.name,
        zone_type=zone.zone_type,
        polygon_norm=zone.polygon_norm,
        inward_vector=zone.inward_vector,
        is_active=zone.is_active,
        is_demo=zone.is_demo,
        products=[
            LinkedProductOut(
                product_id=r.id, sku=r.sku, name=r.name, category=r.category, is_primary=r.is_primary
            )
            for r in rows
        ],
    )


def _get_store_zone(db: Session, store_id: UUID, zone_id: UUID) -> Zone:
    zone = db.execute(
        select(Zone).where(Zone.id == zone_id, Zone.store_id == store_id)
    ).scalar_one_or_none()
    if zone is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zone not found")
    return zone


@router.get("", response_model=list[ZoneOut])
def list_zones(
    camera_id: UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ZoneOut]:
    stmt = select(Zone).where(Zone.store_id == user.store_id)
    if camera_id is not None:
        stmt = stmt.where(Zone.camera_id == camera_id)
    zones = db.execute(stmt.order_by(Zone.created_at_utc)).scalars().all()
    return [_load_zone_out(db, z) for z in zones]


@router.post("", response_model=ZoneOut, status_code=status.HTTP_201_CREATED)
def create_zone(
    payload: ZoneCreate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> ZoneOut:
    cam = db.execute(
        select(Camera).where(Camera.id == payload.camera_id, Camera.store_id == user.store_id)
    ).scalar_one_or_none()
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")
    store = db.get(Store, user.store_id)
    zone = Zone(
        store_id=user.store_id,
        camera_id=cam.id,
        name=payload.name.strip(),
        zone_type=payload.zone_type,
        polygon_norm=payload.polygon_norm,
        inward_vector=payload.inward_vector,
        is_active=payload.is_active,
        is_demo=bool(store.is_demo) if store else False,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return _load_zone_out(db, zone)


@router.patch("/{zone_id}", response_model=ZoneOut)
def update_zone(
    zone_id: UUID,
    payload: ZoneUpdate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> ZoneOut:
    zone = _get_store_zone(db, user.store_id, zone_id)
    data = payload.model_dump(exclude_unset=True)
    if "polygon_norm" in data and data["polygon_norm"] is not None:
        pts = data["polygon_norm"]
        if zone.zone_type == "entrance_line" and len(pts) != 2:
            raise HTTPException(status_code=422, detail="entrance_line requires exactly 2 vertices")
        if zone.zone_type != "entrance_line" and len(pts) < 3:
            raise HTTPException(status_code=422, detail=f"{zone.zone_type} requires at least 3 vertices")
        zone.polygon_norm = pts
    if "inward_vector" in data:
        if zone.zone_type == "entrance_line" and data["inward_vector"] is None:
            raise HTTPException(status_code=422, detail="entrance_line requires inward_vector")
        if zone.zone_type != "entrance_line" and data["inward_vector"] is not None:
            raise HTTPException(status_code=422, detail=f"{zone.zone_type} must not define inward_vector")
        zone.inward_vector = data["inward_vector"]
    if "name" in data and data["name"] is not None:
        zone.name = data["name"].strip()
    if "is_active" in data and data["is_active"] is not None:
        zone.is_active = data["is_active"]
    zone.updated_at_utc = datetime.now(tz=timezone.utc)
    db.commit()
    db.refresh(zone)
    return _load_zone_out(db, zone)


@router.delete("/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_zone(
    zone_id: UUID,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> None:
    zone = _get_store_zone(db, user.store_id, zone_id)
    db.delete(zone)
    db.commit()


@router.put("/{zone_id}/products", response_model=ZoneOut)
def replace_zone_products(
    zone_id: UUID,
    links: list[ZoneProductLinkItem],
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> ZoneOut:
    zone = _get_store_zone(db, user.store_id, zone_id)
    prod_ids = [item.product_id for item in links]
    if prod_ids:
        valid_prods = set(
            db.execute(
                select(Product.id).where(Product.store_id == user.store_id, Product.id.in_(prod_ids))
            ).scalars()
        )
        if len(valid_prods) != len(set(prod_ids)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more products not found")

    db.execute(delete(ZoneProduct).where(ZoneProduct.zone_id == zone.id))
    seen: set[UUID] = set()
    for item in links:
        if item.product_id in seen:
            continue
        seen.add(item.product_id)
        db.add(ZoneProduct(zone_id=zone.id, product_id=item.product_id, is_primary=item.is_primary))
    db.commit()
    return _load_zone_out(db, zone)
