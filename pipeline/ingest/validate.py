"""Checks a fetched body must pass before it is landed in bronze.

A body that fails is never written or added to the manifest, so the next run asks for it
again. Every error names what was fetched (period or release) and the check that failed.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path


class InvalidBody(ValueError):
    """A fetched body failed a check and was not landed."""


def comtrade_body(body: bytes, *, what: str, classification: str | None = None,
                  require_rows: bool = False) -> dict:
    """The JSON parses, has a `data` list and an empty error field; with `require_rows` the list
    is not empty; every row's classificationCode (when present) equals `classification`."""
    if not body:
        raise InvalidBody(f"{what}: empty response body")
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidBody(f"{what}: response is not valid JSON ({exc})") from exc
    if not isinstance(parsed, dict):
        raise InvalidBody(f"{what}: response is not a JSON object")
    error = parsed.get("error")
    if error:
        raise InvalidBody(f"{what}: Comtrade returned an error: {error}")
    rows = parsed.get("data")
    if not isinstance(rows, list):
        raise InvalidBody(f"{what}: response has no data list")
    if require_rows and not rows:
        raise InvalidBody(f"{what}: data list is empty although the month is released")
    if classification:
        returned = sorted({str(r["classificationCode"]) for r in rows
                           if isinstance(r, dict) and r.get("classificationCode") is not None})
        wrong = [c for c in returned if c != classification]
        if wrong:
            raise InvalidBody(f"{what}: requested HS classification {classification} "
                              f"but the response reports {', '.join(wrong)}")
    return parsed


def feature_collection(body: bytes, *, what: str) -> dict:
    """The JSON parses and is a GeoJSON FeatureCollection with a `features` list (GDACS, USGS).

    An empty `features` list is valid: it is a quiet window, not a failure."""
    if not body:
        raise InvalidBody(f"{what}: empty response body")
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidBody(f"{what}: response is not valid JSON ({exc})") from exc
    if not isinstance(parsed, dict) or parsed.get("type") != "FeatureCollection":
        raise InvalidBody(f"{what}: response is not a GeoJSON FeatureCollection")
    if not isinstance(parsed.get("features"), list):
        raise InvalidBody(f"{what}: FeatureCollection has no features list")
    return parsed


def gdelt_body(body: bytes, *, what: str) -> dict:
    """The JSON parses to an object whose `articles`, when present, is a list of objects.

    `{}` is GDELT's answer for no results and is valid. GDELT reports errors as plain text,
    which fails the JSON check."""
    if not body:
        raise InvalidBody(f"{what}: empty response body")
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        text = body[:120].decode("utf-8", "replace").strip()
        raise InvalidBody(f"{what}: response is not valid JSON ({text!r})") from exc
    if not isinstance(parsed, dict):
        raise InvalidBody(f"{what}: response is not a JSON object")
    articles = parsed.get("articles", [])
    if not isinstance(articles, list) or not all(isinstance(a, dict) for a in articles):
        raise InvalidBody(f"{what}: articles is not a list of objects")
    return parsed


def zip_file(path: Path, *, what: str) -> None:
    """Non-zero size and every member passes its CRC check."""
    if path.stat().st_size == 0:
        raise InvalidBody(f"{what}: downloaded file is empty")
    try:
        with zipfile.ZipFile(path) as archive:
            bad = archive.testzip()
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InvalidBody(f"{what}: not a valid ZIP archive ({exc})") from exc
    if bad is not None:
        raise InvalidBody(f"{what}: ZIP member {bad} failed its integrity check")
