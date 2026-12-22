"""UN Comtrade monthly imports with India as reporter, for the watched codes.

The free key has a daily call quota. Every requested period makes one availability call
(for `lastReleased`, which becomes published_at). The data call is made only when the
manifest has no data file for that period with the same `lastReleased` and the same set of
requested HS codes, so a revised month or a changed watchlist is fetched again.
Every body is validated before it is landed (see ingest/validate.py).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

import httpx
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile, read_manifest
from axis_pipeline.ingest.http import get_json

# Comtrade monthly data is HS 2022, requested and returned as classification H6.
CLASSIFICATION = "H6"


class MissingSettingError(RuntimeError):
    """A required setting (such as an API key) is not configured."""


def compact(period: str) -> str:
    """'2024-06' -> '202406'."""
    year, month = period.split("-")
    return f"{int(year):04d}{int(month):02d}"


def code_set_hash(codes: Iterable[str]) -> str:
    """A short, order-independent fingerprint of the requested HS codes."""
    return hashlib.sha256(",".join(sorted(set(codes))).encode()).hexdigest()[:16]


def _entry_code_hash(entry: dict) -> str | None:
    if entry.get("code_set_hash"):
        return entry["code_set_hash"]
    cmd = (entry.get("query") or {}).get("cmdCode")
    return code_set_hash(cmd.split(",")) if cmd else None


def landed_keys(writer: BronzeWriter) -> set[tuple[str, str | None, str | None]]:
    """(period, lastReleased, code-set hash) of every landed Comtrade data file."""
    return {
        (e["period"], e.get("release"), _entry_code_hash(e))
        for e in read_manifest(writer.lake)
        if e["source"] == "comtrade" and e.get("kind") == "data"
    }


def fetch_comtrade(
    client: httpx.Client,
    writer: BronzeWriter,
    *,
    periods: Iterable[str],
    hs_codes: list[str],
    reporter_code: str,
    api_key: str | None,
    data_url: str,
    availability_url: str,
    key_env: str = "COMTRADE_API_KEY",
    sleep=None,
) -> list[LandedFile]:
    """Land availability and data JSON for each missing period. Periods are 'YYYY-MM'."""
    if not api_key:
        raise MissingSettingError(
            f"{key_env} is not set: a live Comtrade pull needs the free subscription key "
            "(see .env.example). Nothing was landed."
        )
    headers = {"Ocp-Apim-Subscription-Key": api_key}
    codes_hash = code_set_hash(hs_codes)
    done = landed_keys(writer)
    landed: list[LandedFile] = []
    for period in sorted(set(periods)):
        ym = compact(period)
        avail_query = {"reporterCode": reporter_code, "period": ym}
        avail_what = f"Comtrade availability {period}"
        avail_body = get_json(
            client, availability_url, params=avail_query, headers=headers, what=avail_what, sleep=sleep,
        )
        avail = validate.comtrade_body(avail_body, what=avail_what)
        released = [
            r.get("lastReleased")
            for r in avail["data"]
            if str(r.get("period")) == ym and r.get("lastReleased")
        ]
        release = max(released) if released else None
        if (period, release, codes_hash) in done:
            continue  # this month, at this release, with these codes, is already landed
        landed.append(
            writer.land(
                "comtrade", f"availability_IND_M_{ym}.json", avail_body,
                kind="availability", period=period, url=availability_url, query=avail_query,
            )
        )
        if not release:
            continue  # India has not released this month yet
        data_query = {
            "reporterCode": reporter_code,
            "period": ym,
            "cmdCode": ",".join(hs_codes),
            "flowCode": "M",
            "partner2Code": "0",
            "customsCode": "C00",
            "motCode": "0",
        }
        data_what = f"Comtrade data {period}"
        data_body = get_json(
            client, data_url, params=data_query, headers=headers, what=data_what, sleep=sleep,
        )
        validate.comtrade_body(data_body, what=data_what, classification=CLASSIFICATION,
                               require_rows=True)
        landed.append(
            writer.land(
                "comtrade", f"IND_M_{ym}.json", data_body,
                kind="data", period=period, release=release, url=data_url, query=data_query,
                code_set_hash=codes_hash,
            )
        )
    return landed
