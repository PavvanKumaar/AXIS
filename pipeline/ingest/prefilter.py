"""The GDELT keyword pre-filter: which landed articles go to the extractor (design §4).

Pure Python over article records; no HTTP. An article is kept when its headline has a
disruption keyword and a commodity or country keyword (whole words or phrases, ignoring case;
short country codes such as "US" only as written), its domain is not blocked, and neither its
normalised URL nor its normalised headline was seen earlier. Kept articles get a stable id
(the first 16 hex characters of the SHA-256 of the normalised URL) and the keywords that
matched. At most `max_kept_per_run` go on, newest first; the rest are counted as held back.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from axis_pipeline.config import CommodityConfig, EventCountries, GdeltConfig

# Fields stored from each GDELT article; the rest of the artlist record is not used.
FIELDS = ("url", "title", "domain", "language", "sourcecountry", "seendate")
# Two-letter codes are mostly US state codes ("OK", "IN", "OR"), which are ordinary words in
# headlines. Only these two, and codes of three or more letters, count as countries.
HEADLINE_SHORT_CODES = frozenset({"US", "UK"})


def normalise_url(url: str) -> str:
    """Scheme, `www.`, query string, fragment and a trailing slash removed; host lower-cased."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}"


def article_id(url: str) -> str:
    return hashlib.sha256(normalise_url(url).encode()).hexdigest()[:16]


def normalise_headline(title: str) -> str:
    """Lower case, punctuation removed, whitespace collapsed."""
    return " ".join(re.sub(r"[^\w\s]", " ", title.casefold()).split())


def _pattern(terms: Iterable[str], *, ignore_case: bool) -> re.Pattern | None:
    escaped = sorted({r"\s+".join(map(re.escape, t.split())) for t in terms if t.strip()},
                     key=len, reverse=True)
    if not escaped:
        return None
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(r"(?<![\w.])(" + "|".join(escaped) + r")(?!\w)", flags)


def _found(pattern: re.Pattern | None, text: str) -> list[str]:
    return [] if pattern is None else [m.group(1) for m in pattern.finditer(text)]


class Matcher:
    """Keyword matching for one configuration."""

    def __init__(self, gdelt: GdeltConfig, countries: EventCountries,
                 commodities: CommodityConfig | None = None):
        self._disruption = _pattern(gdelt.disruption_keywords, ignore_case=True)
        self._groups: dict[str, re.Pattern | None] = {}
        for group, words in gdelt.commodity_keywords.items():
            labels = [c.label for c in commodities.codes if c.group == group] if commodities else []
            self._groups[group] = _pattern([*words, *labels], ignore_case=True)
        ambiguous = {n.casefold() for n in gdelt.ambiguous_country_names}
        names: dict[str, str] = {}
        codes: dict[str, str] = {}
        for term, iso3, is_code in countries.terms():
            if is_code:
                if len(term.replace(".", "")) >= 3 or term.replace(".", "") in HEADLINE_SHORT_CODES:
                    codes[term] = iso3
            elif term.casefold() not in ambiguous:
                names[term.casefold()] = iso3
        self._names, self._codes = names, codes
        self._name_pattern = _pattern(names, ignore_case=True)
        self._code_pattern = _pattern(codes, ignore_case=False)

    def match(self, title: str) -> dict:
        text = " ".join(title.split())
        groups = {g: sorted({w.casefold() for w in _found(p, text)}) for g, p in self._groups.items()}
        country_terms = _found(self._name_pattern, text) + _found(self._code_pattern, text)
        iso3 = {self._names.get(" ".join(t.casefold().split())) or self._codes.get(t)
                for t in country_terms}
        return {
            "disruption": sorted({w.casefold() for w in _found(self._disruption, text)}),
            "commodity": {g: words for g, words in groups.items() if words},
            "country": sorted(c for c in iso3 if c),
        }


@dataclass
class PrefilterResult:
    kept: list[dict] = field(default_factory=list)
    held_back: int = 0
    dropped: Counter = field(default_factory=Counter)


def _blocked(domain: str, blocked: Iterable[str]) -> bool:
    domain = domain.lower().removeprefix("www.")
    return any(domain == b or domain.endswith("." + b)
               for b in (x.lower().removeprefix("www.") for x in blocked))


def prefilter(articles: Iterable[dict], matcher: Matcher, gdelt: GdeltConfig) -> PrefilterResult:
    """Filter, dedupe, id and cap `articles` (GDELT artlist records, in landing order)."""
    result = PrefilterResult()
    candidates = []
    for order, record in enumerate(articles):
        title, url = (record.get("title") or "").strip(), (record.get("url") or "").strip()
        if not title or not url:
            result.dropped["missing_title_or_url"] += 1
            continue
        matched = matcher.match(title)
        if not matched["disruption"]:
            result.dropped["no_disruption_keyword"] += 1
            continue
        if not matched["commodity"] and not matched["country"]:
            result.dropped["no_commodity_or_country"] += 1
            continue
        if _blocked(record.get("domain") or urlsplit(url).netloc, gdelt.blocked_domains):
            result.dropped["blocked_domain"] += 1
            continue
        candidates.append((record.get("seendate") or "", order, record, matched))
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    kept = []
    for _, _, record, matched in sorted(candidates, key=lambda c: (c[0], c[1])):  # earliest first
        url_key, title_key = normalise_url(record["url"]), normalise_headline(record["title"])
        if url_key in seen_urls:
            result.dropped["duplicate_url"] += 1
            continue
        if title_key in seen_titles:
            result.dropped["duplicate_headline"] += 1
            continue
        seen_urls.add(url_key)
        seen_titles.add(title_key)
        kept.append({"article_id": article_id(record["url"]),
                     **{f: record.get(f) for f in FIELDS}, "matched": matched})
    kept.sort(key=lambda a: (a["seendate"] or "", a["article_id"]), reverse=True)  # newest first
    result.kept = kept[: gdelt.max_kept_per_run]
    result.held_back = len(kept) - len(result.kept)
    return result


def read_articles(paths: Iterable[Path]) -> list[dict]:
    """The article records of landed GDELT bodies, in the given order."""
    records = []
    for path in paths:
        records.extend(json.loads(Path(path).read_bytes()).get("articles", []))
    return records
