"""Smoke tests for dual-engine database initialization and cache schema."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from opendatum.cache.models import InferenceCacheEntry
from opendatum.db import Base, create_db_engine, is_sqlite_url, session_scope


def test_sqlite_foreign_keys_enabled() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
    assert fk_enabled == 1
    assert is_sqlite_url("sqlite:///./opendatum.db") is True
    assert is_sqlite_url("postgresql+psycopg://user:pass@localhost/opendatum") is False


def test_inference_cache_unique_composite_key() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with session_scope(factory) as session:
        session.add(
            InferenceCacheEntry(
                content_hash="a" * 64,
                prompt_version="v1",
                model_id="gemini-2.5-pro",
                params_hash="b" * 64,
                response_payload='{"verdict": "PASS"}',
                input_tokens=120,
                output_tokens=45,
            )
        )

    with pytest.raises(IntegrityError), session_scope(factory) as session:
        session.add(
            InferenceCacheEntry(
                content_hash="a" * 64,
                prompt_version="v1",
                model_id="gemini-2.5-pro",
                params_hash="b" * 64,
                response_payload='{"verdict": "REJECT"}',
            )
        )