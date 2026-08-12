from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit


class TorrentValidationError(ValueError):
    pass


@dataclass(frozen=True)
class MagnetMetadata:
    info_hash: str
    display_name: str


@dataclass(frozen=True)
class TorrentMetadata:
    info_hash: str
    display_name: str


HEX_40 = re.compile(r"^[0-9a-fA-F]{40}$")
BASE32_32 = re.compile(r"^[A-Z2-7]{32}$", re.IGNORECASE)


def parse_magnet(uri: str) -> MagnetMetadata:
    value = uri.strip()
    if not value or len(value) > 16_384:
        raise TorrentValidationError("Magnet URI is empty or too long.")
    parsed = urlsplit(value)
    if parsed.scheme.lower() != "magnet":
        raise TorrentValidationError("Only magnet URIs are accepted.")

    query = parse_qs(parsed.query, keep_blank_values=False)
    info_hash = None
    for exact_topic in query.get("xt", []):
        if not exact_topic.lower().startswith("urn:btih:"):
            continue
        candidate = exact_topic[9:]
        if HEX_40.fullmatch(candidate):
            info_hash = candidate.lower()
            break
        if BASE32_32.fullmatch(candidate):
            try:
                info_hash = base64.b32decode(candidate.upper()).hex()
            except binascii.Error as exc:
                raise TorrentValidationError("Magnet URI contains an invalid info hash.") from exc
            break
    if not info_hash:
        raise TorrentValidationError("Magnet URI must contain a BitTorrent v1 info hash (xt=urn:btih).")

    display_name = unquote(query.get("dn", [""])[0]).strip()
    if not display_name:
        display_name = f"Torrent {info_hash[:12]}"
    return MagnetMetadata(info_hash=info_hash, display_name=_clean_display_name(display_name))


class _BencodeParser:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.length = len(payload)

    def parse(self) -> tuple[object, tuple[int, int] | None]:
        value, position, info_span = self._parse_value(0, depth=0, root=True)
        if position != self.length:
            raise TorrentValidationError("Torrent metadata has trailing data.")
        return value, info_span

    def _parse_value(self, position: int, *, depth: int, root: bool = False):
        if depth > 100 or position >= self.length:
            raise TorrentValidationError("Torrent metadata is malformed.")
        marker = self.payload[position : position + 1]
        if marker == b"i":
            value, end = self._parse_integer(position)
            return value, end, None
        if marker == b"l":
            value, end = self._parse_list(position, depth)
            return value, end, None
        if marker == b"d":
            return self._parse_dictionary(position, depth, root=root)
        if b"0" <= marker <= b"9":
            value, end = self._parse_bytes(position)
            return value, end, None
        raise TorrentValidationError("Torrent metadata contains an invalid bencode marker.")

    def _parse_integer(self, position: int):
        end = self.payload.find(b"e", position + 1)
        if end == -1:
            raise TorrentValidationError("Torrent metadata contains an unterminated integer.")
        raw = self.payload[position + 1 : end]
        if not raw or raw == b"-0" or (raw.startswith(b"0") and raw != b"0"):
            raise TorrentValidationError("Torrent metadata contains an invalid integer.")
        try:
            value = int(raw)
        except ValueError as exc:
            raise TorrentValidationError("Torrent metadata contains an invalid integer.") from exc
        return value, end + 1

    def _parse_bytes(self, position: int):
        colon = self.payload.find(b":", position)
        if colon == -1:
            raise TorrentValidationError("Torrent metadata contains an invalid byte string.")
        raw_length = self.payload[position:colon]
        if not raw_length or (raw_length.startswith(b"0") and raw_length != b"0"):
            raise TorrentValidationError("Torrent metadata contains an invalid byte-string length.")
        try:
            byte_length = int(raw_length)
        except ValueError as exc:
            raise TorrentValidationError("Torrent metadata contains an invalid byte-string length.") from exc
        if byte_length < 0:
            raise TorrentValidationError("Torrent metadata contains a negative byte-string length.")
        start = colon + 1
        end = start + byte_length
        if end > self.length:
            raise TorrentValidationError("Torrent metadata contains a truncated byte string.")
        return self.payload[start:end], end

    def _parse_list(self, position: int, depth: int):
        values = []
        position += 1
        while position < self.length and self.payload[position : position + 1] != b"e":
            value, position, _ = self._parse_value(position, depth=depth + 1)
            values.append(value)
        if position >= self.length:
            raise TorrentValidationError("Torrent metadata contains an unterminated list.")
        return values, position + 1

    def _parse_dictionary(self, position: int, depth: int, *, root: bool):
        values: dict[bytes, object] = {}
        info_span = None
        position += 1
        previous_key: bytes | None = None
        while position < self.length and self.payload[position : position + 1] != b"e":
            key, position = self._parse_bytes(position)
            if previous_key is not None and key < previous_key:
                raise TorrentValidationError("Torrent dictionary keys are not in canonical order.")
            if key in values:
                raise TorrentValidationError("Torrent metadata contains a duplicate dictionary key.")
            previous_key = key
            value_start = position
            value, position, nested_span = self._parse_value(position, depth=depth + 1)
            values[key] = value
            if root and key == b"info":
                info_span = (value_start, position)
            elif info_span is None and nested_span is not None:
                info_span = nested_span
        if position >= self.length:
            raise TorrentValidationError("Torrent metadata contains an unterminated dictionary.")
        return values, position + 1, info_span


def parse_torrent_file(payload: bytes) -> TorrentMetadata:
    if not payload:
        raise TorrentValidationError("Torrent file is empty.")
    root, info_span = _BencodeParser(payload).parse()
    if not isinstance(root, dict) or not info_span or b"info" not in root:
        raise TorrentValidationError("Torrent file does not contain an info dictionary.")
    info = root[b"info"]
    if not isinstance(info, dict):
        raise TorrentValidationError("Torrent info value must be a dictionary.")

    start, end = info_span
    info_hash = hashlib.sha1(payload[start:end], usedforsecurity=False).hexdigest()
    raw_name = info.get(b"name.utf-8") or info.get(b"name")
    if isinstance(raw_name, bytes):
        display_name = raw_name.decode("utf-8", errors="replace").strip()
    else:
        display_name = ""
    if not display_name:
        display_name = f"Torrent {info_hash[:12]}"
    return TorrentMetadata(info_hash=info_hash, display_name=_clean_display_name(display_name))


def _clean_display_name(value: str) -> str:
    cleaned = "".join(character for character in value if character >= " " and character != "\x7f")
    return cleaned.strip()[:240] or "Unnamed torrent"
