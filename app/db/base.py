"""Declarative base. Every VaultCore table lives in the `vc` schema, never `public` — spec §2."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """All vc.* models import this. Set __table_args__ = {"schema": "vc"} on every model."""
