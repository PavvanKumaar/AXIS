"""UN Comtrade monthly imports with India as reporter, for the watched codes.

The free key has a daily call quota, so only periods with no data file in the bronze
manifest are requested. Each period makes two calls: data availability (for
`lastReleased`, which becomes published_at) and the data itself.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import httpx
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile, read_manifest
from axis_pipeline.ingest.http import get_json


class MissingSettingError(RuntimeError):
    """A required setting (such as an API key) is not configured."""


def compact(period: str) -> str:
    """'2024-06' -> '202406'."""
    year, month = period.split("-")
    return f"{int(year):04d}{int(month):02d}"


def landed_periods(writer: BronzeWriter) -> set[str]:
    return {
        e["period"]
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
    done = landed_periods(writer)
    landed: list[LandedFile] = []
    for period in sorted(set(periods) - done):
        ym = compact(period)
        avail_query = {"reporterCode": reporter_code, "period": ym}
        avail_body = get_json(
            client, availability_url, params=avail_query, headers=headers,
            what=f"Comtrade availability {period}", sleep=sleep,
        )
        released = [
            r.get("lastReleased")
            for r in json.loads(avail_body).get("data") or []
            if str(r.get("period")) == ym and r.get("lastReleased")
        ]
        landed.append(
            writer.land(
                "comtrade", f"availability_IND_M_{ym}.json", avail_body,
                kind="availability", period=period, url=availability_url, query=avail_query,
            )
        )
        if not released:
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
        data_body = get_json(
            client, data_url, params=data_query, headers=headers,
            what=f"Comtrade data {period}", sleep=sleep,
        )
        landed.append(
            writer.land(
                "comtrade", f"IND_M_{ym}.json", data_body,
                kind="data", period=period, release=max(released), url=data_url, query=data_query,
            )
        )
    return landed
