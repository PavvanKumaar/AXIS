"""Loaders for the checked-in configuration in config/."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, get_args

import yaml
from axis_pipeline.metrics.exposure import Thresholds
from axis_pipeline.paths import config_dir
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HS6 = re.compile(r"^\d{6}$")
Group = Literal["oils", "pharma", "chips"]


class WatchedCode(BaseModel):
    hs6: str
    group: Group
    label: str

    @field_validator("hs6", mode="before")
    @classmethod
    def _six_digits(cls, value: object) -> str:
        text = str(value).strip()
        if not HS6.match(text):
            raise ValueError(f"invalid HS6 code {text!r}: must be exactly 6 digits (quote it in YAML)")
        return text


class CommodityConfig(BaseModel):
    hs_revision: Literal["HS17"]
    codes: list[WatchedCode]

    @model_validator(mode="after")
    def _unique(self) -> CommodityConfig:
        seen: set[str] = set()
        for code in self.codes:
            if code.hs6 in seen:
                raise ValueError(f"HS6 code {code.hs6} is listed twice")
            seen.add(code.hs6)
        return self

    @property
    def hs6_codes(self) -> list[str]:
        return [c.hs6 for c in self.codes]


def load_commodities(path: Path | None = None) -> CommodityConfig:
    path = path or config_dir() / "commodities.yaml"
    return CommodityConfig.model_validate(yaml.safe_load(path.read_text()))


@dataclass(frozen=True)
class SourcesConfig:
    india_code: str
    baci_release: str
    baci_url_template: str
    baci_published: dict[str, date]
    comtrade_data_url: str
    comtrade_availability_url: str
    comtrade_key_env: str

    def baci_url(self, release: str) -> str:
        return self.baci_url_template.format(release=release)


def load_sources(path: Path | None = None) -> SourcesConfig:
    raw = yaml.safe_load((path or config_dir() / "sources.yaml").read_text())
    baci, comtrade = raw["baci"], raw["comtrade"]
    return SourcesConfig(
        india_code=str(raw["india_code"]),
        baci_release=baci["current_release"],
        baci_url_template=baci["url_template"],
        baci_published={k: date.fromisoformat(str(v)) for k, v in baci["releases"].items()},
        comtrade_data_url=comtrade["data_url"],
        comtrade_availability_url=comtrade["availability_url"],
        comtrade_key_env=comtrade["key_env"],
    )


class HhiBands(BaseModel):
    moderate: float = Field(gt=0, lt=1)
    high: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> HhiBands:
        if not self.moderate < self.high:
            raise ValueError(
                f"hhi_bands out of order: moderate {self.moderate} must be below high {self.high}")
        return self


class MetricsConfig(BaseModel):
    """config/metrics.yaml: AXIS's default thresholds for the exposure metrics (not calibrated cut-offs)."""

    hhi_bands: HhiBands
    major_source_share: float = Field(gt=0, lt=1)
    trend_window_years: int = Field(ge=2, le=20)
    min_quantity_coverage: float = Field(ge=0, le=1)

    def thresholds(self) -> Thresholds:
        return Thresholds(
            hhi_moderate=self.hhi_bands.moderate,
            hhi_high=self.hhi_bands.high,
            major_source_share=self.major_source_share,
            trend_window_years=self.trend_window_years,
            min_quantity_coverage=self.min_quantity_coverage,
        )


def load_metrics(path: Path | None = None) -> MetricsConfig:
    path = path or config_dir() / "metrics.yaml"
    return MetricsConfig.model_validate(yaml.safe_load(path.read_text()))


def _read_csv(name: str, directory: Path | None = None) -> list[dict[str, str]]:
    with open((directory or config_dir()) / name, newline="") as handle:
        return list(csv.DictReader(handle))


def load_countries(directory: Path | None = None) -> list[dict[str, str]]:
    """config/countries.csv: iso3, name, region and an approximate centroid per country."""
    return _read_csv("countries.csv", directory)


def load_hs_map(directory: Path | None = None) -> list[dict[str, str]]:
    """config/hs22_to_hs17.csv: maps Comtrade HS2022 codes back to the HS2017 codes AXIS uses."""
    return _read_csv("hs22_to_hs17.csv", directory)


def load_aggregates(directory: Path | None = None) -> list[dict[str, str]]:
    """config/aggregate_codes.csv: numeric partner codes that are regions or totals, not countries."""
    return _read_csv("aggregate_codes.csv", directory)


# --- Events (config/events.yaml, config/event_countries.csv) ---------------------------------

Severity = Literal["low", "medium", "high"]
GdacsType = Literal["EQ", "TC", "FL", "VO", "DR", "WF"]
AlertLevel = Literal["green", "orange", "red"]
PagerAlert = Literal["green", "yellow", "orange", "red"]
PROMPT_NAME = re.compile(r"^events_v\d+$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WindowConfig(_Strict):
    overlap_hours: int = Field(ge=0)
    first_lookback_days: int = Field(gt=0)


class GdacsConfig(_Strict):
    url: str
    event_types: list[GdacsType] = Field(min_length=1)
    alert_levels: list[AlertLevel] = Field(min_length=1)
    first_lookback_days: int = Field(gt=0)


class UsgsConfig(_Strict):
    url: str
    min_magnitude: float = Field(ge=0)


class GdeltConfig(_Strict):
    url: str
    max_records: int = Field(gt=0, le=250)
    min_interval_seconds: float = Field(ge=0)
    retry_backoff_seconds: float = Field(gt=0)
    queries: dict[str, str] = Field(min_length=1)
    disruption_keywords: list[str] = Field(min_length=1)
    commodity_keywords: dict[Group, list[str]]
    ambiguous_country_names: list[str]
    blocked_domains: list[str]
    max_kept_per_run: int = Field(gt=0)

    @field_validator("queries")
    @classmethod
    def _queries_not_blank(cls, value: dict[str, str]) -> dict[str, str]:
        for name, query in value.items():
            if not query.strip():
                raise ValueError(f"gdelt query {name!r} is empty")
        return value


class ExtractConfig(_Strict):
    url: str
    model: str
    key_env: str
    prompt: str
    batch_size: int = Field(gt=0)
    requests_per_minute: int = Field(gt=0)
    requests_per_day: int = Field(gt=0)
    max_articles_per_run: int = Field(gt=0)
    max_tries: int = Field(gt=0)
    max_age_hours: int = Field(gt=0)

    @field_validator("prompt")
    @classmethod
    def _prompt_name(cls, value: str) -> str:
        if not PROMPT_NAME.match(value):
            raise ValueError(f"extract prompt {value!r} must look like events_v1")
        return value


class DedupConfig(_Strict):
    distance_km: float = Field(gt=0)
    window_hours: int = Field(gt=0)
    policy_window_days: int = Field(gt=0)


class MagnitudeBands(_Strict):
    medium: float = Field(gt=0)
    high: float = Field(gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> MagnitudeBands:
        if not self.medium < self.high:
            raise ValueError(
                f"magnitude_bands out of order: medium {self.medium} must be below high {self.high}")
        return self


class SeverityConfig(_Strict):
    gdacs: dict[AlertLevel, Severity]
    pager: dict[PagerAlert, Severity]
    magnitude_bands: MagnitudeBands

    @model_validator(mode="after")
    def _complete(self) -> SeverityConfig:
        for name, mapping, levels in (("gdacs", self.gdacs, AlertLevel), ("pager", self.pager, PagerAlert)):
            missing = set(get_args(levels)) - set(mapping)
            if missing:
                raise ValueError(f"severity.{name} has no mapping for {sorted(missing)}")
        return self


class EventsConfig(_Strict):
    """config/events.yaml: AXIS's default event settings (design §2-§7, not calibrated values)."""

    window: WindowConfig
    gdacs: GdacsConfig
    usgs: UsgsConfig
    gdelt: GdeltConfig
    extract: ExtractConfig
    dedup: DedupConfig
    severity: SeverityConfig


def load_events(path: Path | None = None) -> EventsConfig:
    path = path or config_dir() / "events.yaml"
    return EventsConfig.model_validate(yaml.safe_load(path.read_text()))


def _is_code(alias: str) -> bool:
    """Short upper-case aliases ("CA", "US", "U.S.") match only as written, never case-folded."""
    letters = alias.replace(".", "")
    return letters.isalpha() and letters.isupper() and len(letters) <= 3


@dataclass(frozen=True)
class EventCountries:
    """config/event_countries.csv: the country reference for events (iso3, name, aliases)."""

    names: dict[str, str]
    _by_text: dict[str, str]
    _by_code: dict[str, str]

    @property
    def iso3_codes(self) -> frozenset[str]:
        return frozenset(self.names)

    def terms(self) -> list[tuple[str, str, bool]]:
        """Every (term, iso3, is_code) in the reference: names and aliases ignore case, codes do not."""
        return ([(t, iso3, False) for t, iso3 in self._by_text.items()]
                + [(t, iso3, True) for t, iso3 in self._by_code.items()])

    def lookup(self, text: str) -> str | None:
        """The ISO3 code for a country name or alias, or None. Names ignore case; codes do not."""
        text = " ".join(text.split())
        return self._by_code.get(text) or self._by_text.get(text.casefold())


def load_event_countries(directory: Path | None = None) -> EventCountries:
    names: dict[str, str] = {}
    by_text: dict[str, str] = {}
    by_code: dict[str, str] = {}
    for row in _read_csv("event_countries.csv", directory):
        iso3 = row["iso3"]
        if iso3 in names:
            raise ValueError(f"event_countries.csv lists {iso3} twice")
        names[iso3] = row["name"]
        for term in [row["name"], *filter(None, row["aliases"].split(";"))]:
            table, key = (by_code, term) if _is_code(term) else (by_text, term.casefold())
            if table.get(key, iso3) != iso3:
                raise ValueError(f"event_countries.csv: {term!r} names both {table[key]} and {iso3}")
            table[key] = iso3
    return EventCountries(names=names, _by_text=by_text, _by_code=by_code)
