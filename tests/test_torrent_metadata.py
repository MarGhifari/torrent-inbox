from __future__ import annotations

import base64

import pytest

from app.torrent_metadata import TorrentValidationError, parse_magnet, parse_torrent_file
from tests.helpers import sample_info_hash, sample_torrent


def test_parse_hex_magnet() -> None:
    info_hash = "0123456789abcdef0123456789abcdef01234567"
    result = parse_magnet(f"magnet:?xt=urn:btih:{info_hash.upper()}&dn=Public+Domain+Movie")
    assert result.info_hash == info_hash
    assert result.display_name == "Public Domain Movie"


def test_parse_base32_magnet() -> None:
    raw_hash = bytes.fromhex("0123456789abcdef0123456789abcdef01234567")
    encoded = base64.b32encode(raw_hash).decode("ascii")
    result = parse_magnet(f"magnet:?xt=urn:btih:{encoded}")
    assert result.info_hash == raw_hash.hex()


@pytest.mark.parametrize(
    "value",
    [
        "https://example.test/file.torrent",
        "magnet:?dn=NoHash",
        "magnet:?xt=urn:btih:not-a-hash",
        "",
    ],
)
def test_reject_invalid_magnet(value: str) -> None:
    with pytest.raises(TorrentValidationError):
        parse_magnet(value)


def test_parse_torrent_file_uses_exact_info_bytes() -> None:
    result = parse_torrent_file(sample_torrent())
    assert result.info_hash == sample_info_hash()
    assert result.display_name == "Movie.mkv"


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not-bencoded",
        b"d3:fooi1ee",
        b"d4:infod4:name10:truncatedee",
        b"d4:infod4:name1:xeejunk",
        b"d4:infod4:name1:x4:name1:yee",
    ],
)
def test_reject_invalid_torrent(payload: bytes) -> None:
    with pytest.raises(TorrentValidationError):
        parse_torrent_file(payload)
