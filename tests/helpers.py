from __future__ import annotations

import hashlib
import re


def sample_torrent(name: bytes = b"Movie.mkv") -> bytes:
    info = b"d6:lengthi123e4:name" + str(len(name)).encode("ascii") + b":" + name + b"e"
    return b"d4:info" + info + b"e"


def sample_info_hash(name: bytes = b"Movie.mkv") -> str:
    info = b"d6:lengthi123e4:name" + str(len(name)).encode("ascii") + b":" + name + b"e"
    return hashlib.sha1(info, usedforsecurity=False).hexdigest()


def csrf_from_html(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "CSRF input not found"
    return match.group(1)

