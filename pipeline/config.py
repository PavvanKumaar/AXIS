"""Loaders for the checked-in configuration in config/."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from axis_pipeline.metrics.exposure import Thresholds
from axis_pipeline.paths import config_dir
from pydantic import BaseModel, Field, field_validator, model_validator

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
