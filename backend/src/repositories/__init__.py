"""Data access. The only layer that knows SQL — see `base.py`."""

from src.repositories.base import Repository, SQLAlchemyRepository

__all__ = ["Repository", "SQLAlchemyRepository"]
