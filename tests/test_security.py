from __future__ import annotations

import pytest

from app.security import hash_password, validate_password, verify_password


def test_password_hash_roundtrip() -> None:
    stored = hash_password("correct horse battery staple")
    assert stored.startswith("$argon2")
    assert verify_password("correct horse battery staple", stored)
    assert not verify_password("incorrect password", stored)


def test_short_password_rejected() -> None:
    with pytest.raises(ValueError):
        validate_password("too-short")

