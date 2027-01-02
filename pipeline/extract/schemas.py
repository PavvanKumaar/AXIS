"""The extractor's request and answer models, and the strict JSON schema sent to Groq.

The schema is generated from `ExtractionBatch`, so what the model is told and what Pydantic
checks can never drift (design §1, §5). Strict mode needs every field present, so optional
fields are nullable rather than omitted. Pydantic checks the answer again after the model,
including the rules the schema cannot say (the confidence range, ISO dates, known countries).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, get_args

from axis_pipeline.config import Group, Severity
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

EventType = Literal["export_ban", "import_restriction", "tariff", "strike", "port_closure",
                    "conflict", "shortage"]
PolicyStatus = Literal["announced", "narrowed", "widened", "effective", "lifted"]
POLICY_TYPES: frozenset[str] = frozenset({"export_ban", "import_restriction", "tariff"})
EVENT_TYPES: tuple[str, ...] = get_args(EventType)
STATUSES: tuple[str, ...] = get_args(PolicyStatus)

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO3 = re.compile(r"^[A-Z]{3}$")
SCHEMA_NAME = "event_extraction"
# The JSON Schema keywords kept in the schema sent to Groq. Strict mode supports a subset of
# JSON Schema; the ranges and formats it may not enforce are checked by Pydantic instead.
SCHEMA_KEYWORDS = frozenset({"type", "properties", "required", "additionalProperties", "items",
                             "enum", "anyOf", "description"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ArticleIn(_Model):
    """One headline as sent to the LLM: only public GDELT fields, never article text or user data."""

    article_id: str
    title: str
    domain: str | None
    language: str | None
    seendate: str | None


class ArticleResult(_Model):
    """The model's answer for one article: not relevant, or one disruption event."""

    article_id: str = Field(description="The article_id of the headline, copied exactly.")
    relevant: bool = Field(description="false for natural hazards, speculation without a "
                                       "decision, and anything that is not a supply disruption.")
    event_type: EventType | None = Field(description="null when not relevant.")
    countries: list[str] = Field(description="ISO 3166-1 alpha-3 codes of the countries where "
                                             "the disruption originates: the country imposing "
                                             "the measure, or where it happens. Empty when not "
                                             "relevant.")
    affected_countries: list[str] = Field(description="ISO 3166-1 alpha-3 codes of the countries "
                                                      "the headline names as targeted or cut off. "
                                                      "Empty when none is named.")
    commodity_groups: list[Group] = Field(description="The watched groups the event affects. "
                                                      "Empty when none or not relevant.")
    status: PolicyStatus | None = Field(description="For export_ban, import_restriction and "
                                                    "tariff only; null for other types.")
    status_date: str | None = Field(description="YYYY-MM-DD the status applies from, when the "
                                                "headline gives it; otherwise null.")
    severity: Severity | None = Field(description="null when not relevant.")
    confidence: float = Field(ge=0, le=1, description="Your own estimate from 0 to 1 that this "
                                                      "result is correct.")
    reason: str | None = Field(description="A short reason, at most one sentence.")

    @field_validator("countries", "affected_countries", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        if isinstance(value, list):
            return [v.strip().upper() if isinstance(v, str) else v for v in value]
        return value

    @field_validator("countries", "affected_countries")
    @classmethod
    def _iso3_shape(cls, value: list[str]) -> list[str]:
        bad = [v for v in value if not ISO3.match(v)]
        if bad:
            raise ValueError(f"countries must be ISO3 codes, got {bad}")
        return list(dict.fromkeys(value))

    @field_validator("commodity_groups")
    @classmethod
    def _unique_groups(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("status_date")
    @classmethod
    def _iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not ISO_DATE.match(value):
            raise ValueError(f"status_date {value!r} is not YYYY-MM-DD")
        date.fromisoformat(value)  # rejects 2026-02-30
        return value

    @model_validator(mode="after")
    def _consistent(self) -> ArticleResult:
        if not self.relevant:
            return self
        if self.event_type is None:
            raise ValueError("a relevant result needs an event_type")
        if self.severity is None:
            raise ValueError("a relevant result needs a severity")
        if self.event_type in POLICY_TYPES and self.status is None:
            raise ValueError(f"a {self.event_type} result needs a status")
        if self.event_type not in POLICY_TYPES and (self.status or self.status_date):
            raise ValueError(f"a {self.event_type} result has no status or status_date")
        return self


class ExtractionBatch(_Model):
    """The model's whole answer for one request: one result per article in the batch."""

    results: list[ArticleResult]


class ExtractionBatchShell(_Model):
    """Only the outer shape of an answer, so one bad result does not reject the batch."""

    results: list[Any]


def _resolve(node: Any, defs: dict[str, Any]) -> Any:
    """Inline $refs and drop every keyword outside SCHEMA_KEYWORDS."""
    if isinstance(node, list):
        return [_resolve(n, defs) for n in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _resolve(defs[node["$ref"].rsplit("/", 1)[-1]], defs)
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "properties":
            out[key] = {name: _resolve(prop, defs) for name, prop in value.items()}
        elif key in SCHEMA_KEYWORDS:
            out[key] = _resolve(value, defs)
    if out.get("type") == "object":
        out["additionalProperties"] = False
        out["required"] = list(out.get("properties", {}))
    return out


def strict_schema() -> dict[str, Any]:
    """The JSON schema for `response_format.json_schema.schema`, generated from the models."""
    raw = ExtractionBatch.model_json_schema()
    return _resolve(raw, raw.get("$defs", {}))


def response_format() -> dict[str, Any]:
    """The OpenAI-compatible `response_format` for a strict json_schema answer."""
    return {"type": "json_schema",
            "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": strict_schema()}}


@dataclass(frozen=True)
class CheckedResult:
    """A validated result, with the unknown country codes it dropped from either country list."""

    result: ArticleResult
    dropped_countries: tuple[str, ...] = ()


@dataclass
class BatchCheck:
    """A batch answer checked against its request."""

    results: list[CheckedResult] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)      # requested, no valid result: stay pending
    unexpected: list[str] = field(default_factory=list)   # not in the batch: discarded
    invalid: list[str] = field(default_factory=list)      # one message per rejected result


def check_result(data: object, known_countries: Iterable[str]) -> CheckedResult:
    """Validate one result. Unknown country codes are dropped and flagged, not fatal, and an
    affected country that is also an originating country is kept only as originating."""
    result = ArticleResult.model_validate(data)
    known = frozenset(known_countries)
    dropped = tuple(dict.fromkeys(c for c in (*result.countries, *result.affected_countries)
                                  if c not in known))
    countries = [c for c in result.countries if c in known]
    affected = [c for c in result.affected_countries if c in known and c not in countries]
    if (countries, affected) != (result.countries, result.affected_countries):
        result = result.model_copy(update={"countries": countries, "affected_countries": affected})
    return CheckedResult(result=result, dropped_countries=dropped)


def check_batch(answer: str | bytes | dict, batch_ids: Iterable[str],
                known_countries: Iterable[str]) -> BatchCheck:
    """Check a batch answer. Raises ValidationError when it is not a batch at all (not JSON,
    or no `results` list), so the caller keeps the whole batch pending. Otherwise each result
    is checked on its own: valid ones are kept, the rest of the batch stays pending."""
    shell = (ExtractionBatchShell.model_validate(answer) if isinstance(answer, dict)
             else ExtractionBatchShell.model_validate_json(answer))
    wanted = list(dict.fromkeys(batch_ids))
    known = frozenset(known_countries)
    check = BatchCheck()
    seen: set[str] = set()
    for item in shell.results:
        article = item.get("article_id") if isinstance(item, dict) else None
        if article not in wanted:
            check.unexpected.append(str(article))
            continue
        if article in seen:
            check.invalid.append(f"{article}: more than one result")
            continue
        try:
            checked = check_result(item, known)
        except ValidationError as exc:
            check.invalid.append(f"{article}: {_first_error(exc)}")
            continue
        seen.add(article)
        check.results.append(checked)
    check.missing = [a for a in wanted if a not in seen]
    return check


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    where = ".".join(str(p) for p in error["loc"])
    return f"{where}: {error['msg']}" if where else error["msg"]


@dataclass(frozen=True)
class Prompt:
    """A versioned prompt: its version is the file name (events_v1.md -> events_v1)."""

    version: str
    text: str


def load_prompt(name: str, directory: Path | None = None) -> Prompt:
    path = (directory or PROMPTS_DIR) / f"{name}.md"
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"prompt {path} is empty")
    return Prompt(version=path.stem, text=text)
