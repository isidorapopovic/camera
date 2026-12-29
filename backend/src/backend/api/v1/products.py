from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import Product, Store, User
from backend.db.session import get_db
from backend.schemas.setup import ProductCreate, ProductOut, ProductUpdate

router = APIRouter(prefix="/products", tags=["products"])


def _get_store_product(db: Session, store_id: UUID, product_id: UUID) -> Product:
    prod = db.execute(
        select(Product).where(Product.id == product_id, Product.store_id == store_id)
    ).scalar_one_or_none()
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    return prod


@router.get("", response_model=list[ProductOut])
def list_products(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Product]:
    return list(
        db.execute(
            select(Product).where(Product.store_id == user.store_id).order_by(Product.category, Product.name)
        ).scalars()
    )


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> Product:
    store = db.get(Store, user.store_id)
    prod = Product(
        store_id=user.store_id,
        sku=payload.sku.strip(),
        name=payload.name.strip(),
        category=payload.category.strip(),
        is_active=True,
        is_demo=bool(store.is_demo) if store else False,
    )
    db.add(prod)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="SKU already exists in this store") from exc
    db.refresh(prod)
    return prod


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(
    product_id: UUID,
    payload: ProductUpdate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> Product:
    prod = _get_store_product(db, user.store_id, product_id)
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(prod, k, v.strip() if isinstance(v, str) else v)
    db.commit()
    db.refresh(prod)
    return prod


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(
    product_id: UUID,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> None:
    prod = _get_store_product(db, user.store_id, product_id)
    db.delete(prod)
    db.commit()
