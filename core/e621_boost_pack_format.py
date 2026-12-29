"""Shared v2 wire format. Runtime dependencies are deliberately limited to numpy."""
from __future__ import annotations

from collections.abc import Iterable

import numpy as np

SCHEMA = "naia.e621-boost.v2"
# Applied once per ordinary clothing contribution in the v2 builder, or
# before the legacy service ranks its rows. Never scales the prompt wrapper.
ATTIRE_SCORE_FACTOR = 0.70
MISSING_ID = 0xFFFFFFFF
CONTEXTS = ("solo", "duo_mf", "duo_ff", "duo_mm", "group",
            "solo_futa", "duo_mf_futa", "duo_ff_futa", "duo_mm_futa", "group_futa")
MEMBERS = (
    "meta.json", "dan_tags.json", "dan_posts.u32", "dan_shares.u16", "dan_flags.u8", "dan_key.u32",
    "e_tags.json", "e_shares.u16", "e_flags.u8",
    "a_offsets.u32", "a_ids.u32", "a_scores.f32", "b_offsets.u32", "b_ids.u32", "b_scores.f32",
    "dan_anc.idx", "dan_anc.bin", "e_anc.idx", "e_anc.bin",
    "dan_popveto.u16", "e_popveto.u8", "b_dup.idx", "b_dup.bin",
    "dan_popveto_futa.u16", "e_popveto_futa.u8", "dan_gender_futa.u16", "e_gender_futa.u16",
) + tuple(f"{tier}_opp.{context}.{kind}" for context in CONTEXTS for tier in ("a", "b") for kind in ("idx", "bin"))
DTYPES = {"u32": "<u4", "u16": "<u2", "u8": "u1", "f32": "<f4"}


def e_form(name: str) -> str:
    return name.lower().replace(" ", "_")


def read_array(blob: bytes, kind: str, shape: tuple[int, ...] | None = None) -> np.ndarray:
    """Read a little-endian member without copying its immutable backing bytes."""
    array = np.frombuffer(blob, dtype=DTYPES[kind])
    return array if shape is None else array.reshape(shape)


def read_u32(blob: bytes, shape: tuple[int, ...] | None = None) -> np.ndarray:
    return read_array(blob, "u32", shape)


def read_u16(blob: bytes, shape: tuple[int, ...] | None = None) -> np.ndarray:
    return read_array(blob, "u16", shape)


def read_u8(blob: bytes, shape: tuple[int, ...] | None = None) -> np.ndarray:
    return read_array(blob, "u8", shape)


def read_f32(blob: bytes, shape: tuple[int, ...] | None = None) -> np.ndarray:
    return read_array(blob, "f32", shape)


def encode_id_lists(rows: Iterable[Iterable[int]]) -> tuple[np.ndarray, bytes]:
    """Return byte offsets (row count + 1) and delta-LEB128 payload."""
    offsets, payload = [0], bytearray()
    for row in rows:
        previous = 0
        for index, raw in enumerate(row):
            value = int(raw)
            if value < 0 or value > MISSING_ID or (index and value <= previous):
                raise ValueError("IDs must be strictly increasing uint32 values")
            delta, previous = value - previous, value
            while delta >= 128:
                payload.append((delta & 127) | 128)
                delta >>= 7
            payload.append(delta)
        if len(payload) > MISSING_ID:
            raise ValueError("id-list payload exceeds uint32 offsets")
        offsets.append(len(payload))
    return np.asarray(offsets, dtype="<u4"), bytes(payload)


def decode_id_list(payload: bytes, offsets: np.ndarray, row: int) -> list[int]:
    if row < 0 or row + 1 >= len(offsets):
        raise IndexError("id-list row outside offsets")
    start, end = int(offsets[row]), int(offsets[row + 1])
    if not 0 <= start <= end <= len(payload):
        raise ValueError("id-list offsets outside payload")
    result, previous, delta, shift = [], 0, 0, 0
    for byte in payload[start:end]:
        delta |= (byte & 127) << shift
        if shift > 28 or (shift == 28 and byte > 15):
            raise ValueError("uint32 varint overflow")
        if byte & 128:
            shift += 7
            continue
        value = previous + delta
        if value > MISSING_ID or (result and value <= previous):
            raise ValueError("invalid delta id")
        result.append(value)
        previous, delta, shift = value, 0, 0
    if shift:
        raise ValueError("truncated varint")
    return result


def decode_id_lists(payload: bytes, offsets: np.ndarray) -> list[list[int]]:
    return [decode_id_list(payload, offsets, row) for row in range(len(offsets) - 1)]
