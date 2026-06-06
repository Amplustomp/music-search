from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import hashlib
import json
import logging
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from .backoff import RateLimiter, RetryPolicy, backoff_delay
from .index import YEAR_RE, ArchiveIndex, _normalize_text


LOGGER = logging.getLogger(__name__)
TRANSIENT_HTTP_STATUS = {429, 500, 502, 503, 504}
SEARCH_LIMIT = 10
NOISE_TOKEN_RE = re.compile(
    r"\b(?:flac|eac[- ]?flac|mp3|aac|alac|lossless|web|cd|vinyl|lp|torrent|remaster(?:ed)?|promo|deluxe|expanded|reissue|qed)\b",
    re.IGNORECASE,
)
CATALOG_TOKEN_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9.-]{2,}\b")
SOUNDTRACK_TOKEN_RE = re.compile(
    r"\b(?:o\.?\s*s\.?\s*t\.?|sdtk|soundtrack|original soundtrack|original motion picture soundtrack|motion picture soundtrack)\b",
    re.IGNORECASE,
)
SPACE_RE = re.compile(r"\s+")
VARIOUS_ARTISTS_NAMES = {"various artists"}
VARIOUS_ARTISTS_ALIASES = {"va", "v a", "v/a", "various", "various artist", *VARIOUS_ARTISTS_NAMES}
JSONDict = dict[str, object]


@dataclass(slots=True)
class CachedResponse:
    payload: JSONDict
    cache_key: str
    endpoint: str
    from_cache: bool


@dataclass(slots=True)
class EnrichmentOutcome:
    identifier: str
    album_path: str
    match_state: str
    confidence_score: float
    confidence_source: str
    query_artist: str | None
    query_title: str
    canonical_artist: str | None = None
    canonical_title: str | None = None
    release_id: str | None = None


@dataclass(slots=True)
class EnrichmentBatchResult:
    outcomes: list[EnrichmentOutcome]
    matched: int
    possible_match: int
    no_match: int
    errors: int
    cache_hits: int
    live_requests: int


class MusicBrainzClient:
    def __init__(
        self,
        index: ArchiveIndex,
        *,
        base_url: str = "https://musicbrainz.org",
        user_agent: str = "music-search/0.1.0 (local enrichment)",
        policy: RetryPolicy | None = None,
        sleeper=time.sleep,
    ) -> None:
        self.index = index
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self.policy = policy or RetryPolicy(min_interval=1.1, max_retries=4)
        self._limiter = RateLimiter(self.policy.min_interval, sleeper=sleeper)
        self._sleep = sleeper
        self.cache_hits = 0
        self.live_requests = 0

    def search_releases(self, *, artist: str | None, title: str, year: str | None) -> CachedResponse:
        def _query(a: str | None, t: str, y: str | None) -> CachedResponse:
            clauses = [f'release:"{_escape_query_value(t)}"']
            if a:
                clauses.append(f'artist:"{_escape_query_value(a)}"')
            if y:
                clauses.append(f'date:{y}')
            return self._cached_json(
                "/ws/2/release",
                {
                    "fmt": "json",
                    "limit": str(SEARCH_LIMIT),
                    "query": " AND ".join(clauses),
                },
            )

        normalized_artist = _normalize_query_artist(artist)
        attempts: list[tuple[str | None, str, str | None]] = []
        seen_attempts: set[tuple[str | None, str, str | None]] = set()
        for title_variant in _query_title_variants(title):
            for attempt in [
                (normalized_artist, title_variant, year),
                (normalized_artist, title_variant, None),
                (None, title_variant, None),
            ]:
                if attempt in seen_attempts:
                    continue
                seen_attempts.add(attempt)
                attempts.append(attempt)

        last_response = None
        for a, t, y in attempts:
            resp = _query(a, t, y)
            last_response = resp
            if resp.payload.get("releases"):
                return resp
        assert last_response is not None
        return last_response

    def lookup_release(self, release_id: str) -> CachedResponse:
        return self._cached_json(
            f"/ws/2/release/{release_id}",
            {
                "fmt": "json",
                "inc": "labels",
            },
        )

    def _cached_json(self, path: str, params: dict[str, str]) -> CachedResponse:
        query_string = urlencode(sorted(params.items()))
        endpoint = f"{path}?{query_string}"
        cache_key = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
        cached = self.index.get_musicbrainz_cache(cache_key)
        if cached:
            self.cache_hits += 1
            return CachedResponse(
                payload=_safe_json_loads(cached["response_json"]),
                cache_key=cache_key,
                endpoint=endpoint,
                from_cache=True,
            )

        payload = self._request_json(endpoint)
        fetched_at = _utc_now()
        self.index.put_musicbrainz_cache(
            cache_key=cache_key,
            endpoint=endpoint,
            response_json=json.dumps(payload, ensure_ascii=True, sort_keys=True),
            fetched_at=fetched_at,
        )
        self.live_requests += 1
        return CachedResponse(payload=payload, cache_key=cache_key, endpoint=endpoint, from_cache=False)

    def _request_json(self, endpoint: str) -> JSONDict:
        url = urljoin(self.base_url + "/", endpoint.lstrip("/"))
        last_error: Exception | None = None
        for attempt in range(self.policy.max_retries + 1):
            try:
                self._limiter.wait()
                request = Request(
                    url,
                    headers={
                        "Accept": "application/json",
                        "User-Agent": self.user_agent,
                    },
                )
                with urlopen(request, timeout=30) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                    return payload if isinstance(payload, dict) else {}
            except HTTPError as exc:
                last_error = exc
                if exc.code not in TRANSIENT_HTTP_STATUS or attempt >= self.policy.max_retries:
                    raise
                delay = backoff_delay(attempt, self.policy)
                LOGGER.warning("MusicBrainz HTTP %s for %s; retrying in %.2fs", exc.code, url, delay)
                self._sleep(delay)
            except URLError as exc:
                last_error = exc
                if attempt >= self.policy.max_retries:
                    raise
                delay = backoff_delay(attempt, self.policy)
                LOGGER.warning("MusicBrainz network error for %s; retrying in %.2fs", url, delay)
                self._sleep(delay)
            except TimeoutError as exc:
                last_error = exc
                if attempt >= self.policy.max_retries:
                    raise
                delay = backoff_delay(attempt, self.policy)
                LOGGER.warning("MusicBrainz timeout for %s; retrying in %.2fs", url, delay)
                self._sleep(delay)
        if last_error:
            raise last_error
        raise RuntimeError(f"failed to request {url}")


class MusicBrainzEnricher:
    def __init__(self, index: ArchiveIndex, client: MusicBrainzClient, *, min_confidence: float = 0.78) -> None:
        self.index = index
        self.client = client
        self.min_confidence = min_confidence
        # lower bound to consider something worth human review
        self.possible_threshold = min_confidence * 0.5

    def enrich_batch(
        self,
        *,
        limit: int,
        refresh: bool = False,
        identifiers: list[str] | None = None,
    ) -> EnrichmentBatchResult:
        rows = self.index.list_albums_for_enrichment(limit=limit, refresh=refresh, identifiers=identifiers)
        outcomes: list[EnrichmentOutcome] = []
        matched = 0
        possible_match = 0
        no_match = 0
        errors = 0
        for row in rows:
            outcome = self.enrich_album(row)
            outcomes.append(outcome)
            if outcome.match_state == "matched":
                matched += 1
            elif outcome.match_state == "possible_match":
                possible_match += 1
            elif outcome.match_state == "error":
                errors += 1
            else:
                no_match += 1
        return EnrichmentBatchResult(
            outcomes=outcomes,
            matched=matched,
            possible_match=possible_match,
            no_match=no_match,
            errors=errors,
            cache_hits=self.client.cache_hits,
            live_requests=self.client.live_requests,
        )

    def enrich_album(self, row: sqlite3.Row) -> EnrichmentOutcome:
        query_artist = _normalize_query_artist(clean_query_text(row["album_artist"] or row["creator"] or ""))
        query_title = clean_query_text(row["album_name"] or row["album_path"])
        query_year = _extract_year_text(row["release_year"], row["date"], row["album_path"])
        identifier = row["identifier"]
        album_path = row["album_path"]

        try:
            search_response = self.client.search_releases(artist=query_artist, title=query_title, year=query_year)
            releases = search_response.payload.get("releases", [])
            if not isinstance(releases, list) or not releases:
                return self._store_no_match(
                    identifier=identifier,
                    album_path=album_path,
                    query_artist=query_artist,
                    query_title=query_title,
                    query_year=query_year,
                    confidence_score=0.0,
                    confidence_source="search:no-results",
                    cache_key=search_response.cache_key,
                    raw_payload=search_response.payload,
                )

            best = max(
                releases,
                key=lambda candidate: _candidate_score(
                    query_artist=query_artist,
                    query_title=query_title,
                    query_year=query_year,
                    candidate=candidate,
                )[0],
            )
            confidence_score, confidence_source = _candidate_score(
                query_artist=query_artist,
                query_title=query_title,
                query_year=query_year,
                candidate=best,
            )
            if confidence_score < self.min_confidence:
                if confidence_score >= self.possible_threshold:
                    return self._store_possible_match(
                        identifier=identifier,
                        album_path=album_path,
                        query_artist=query_artist,
                        query_title=query_title,
                        query_year=query_year,
                        confidence_score=confidence_score,
                        confidence_source=confidence_source,
                        cache_key=search_response.cache_key,
                        raw_payload=search_response.payload,
                        candidate=best,
                        all_releases=releases,
                        query_artist_norm=query_artist,
                        query_title_norm=query_title,
                        query_year_str=query_year,
                    )
                return self._store_no_match(
                    identifier=identifier,
                    album_path=album_path,
                    query_artist=query_artist,
                    query_title=query_title,
                    query_year=query_year,
                    confidence_score=confidence_score,
                    confidence_source=confidence_source,
                    cache_key=search_response.cache_key,
                    raw_payload=search_response.payload,
                )

            detail_payload = best
            detail_cache_key = search_response.cache_key
            release_id = str(best.get("id") or "")
            if release_id:
                try:
                    detail_response = self.client.lookup_release(release_id)
                except HTTPError:
                    detail_response = None
                else:
                    detail_payload = detail_response.payload or best
                    detail_cache_key = detail_response.cache_key

            canonical_artist = _artist_credit_name(best.get("artist-credit"))
            canonical_title = _coalesce_text(detail_payload.get("title"), best.get("title"))
            label = _extract_label_name(detail_payload)
            release_group_value = detail_payload.get("release-group") or best.get("release-group") or {}
            release_group = release_group_value if isinstance(release_group_value, dict) else {}
            self.index.upsert_album_enrichment(
                identifier=identifier,
                album_path=album_path,
                source="musicbrainz",
                query_artist=query_artist,
                query_title=query_title,
                query_year=query_year,
                match_state="matched",
                confidence_score=confidence_score,
                confidence_source=confidence_source,
                release_id=release_id or None,
                release_group_id=_coalesce_text(release_group.get("id")),
                artist_id=_extract_artist_id(best.get("artist-credit")),
                canonical_title=canonical_title,
                canonical_artist=canonical_artist,
                release_date=_coalesce_text(detail_payload.get("date"), best.get("date")),
                country=_coalesce_text(detail_payload.get("country"), best.get("country")),
                label=label,
                release_type=_release_type_text(release_group),
                release_status=_coalesce_text(detail_payload.get("status"), best.get("status")),
                cache_key=detail_cache_key,
                raw_json=json.dumps(detail_payload, ensure_ascii=True, sort_keys=True),
                fetched_at=_utc_now(),
            )
            return EnrichmentOutcome(
                identifier=identifier,
                album_path=album_path,
                match_state="matched",
                confidence_score=confidence_score,
                confidence_source=confidence_source,
                query_artist=query_artist,
                query_title=query_title,
                canonical_artist=canonical_artist,
                canonical_title=canonical_title,
                release_id=release_id or None,
            )
        except Exception as exc:
            LOGGER.exception("MusicBrainz enrichment failed for %s:%s", identifier, album_path)
            payload = {"error": str(exc)}
            self.index.upsert_album_enrichment(
                identifier=identifier,
                album_path=album_path,
                source="musicbrainz",
                query_artist=query_artist,
                query_title=query_title,
                query_year=query_year,
                match_state="error",
                confidence_score=0.0,
                confidence_source="error",
                release_id=None,
                release_group_id=None,
                artist_id=None,
                canonical_title=None,
                canonical_artist=None,
                release_date=None,
                country=None,
                label=None,
                release_type=None,
                release_status=None,
                cache_key=None,
                raw_json=json.dumps(payload, ensure_ascii=True, sort_keys=True),
                fetched_at=_utc_now(),
            )
            return EnrichmentOutcome(
                identifier=identifier,
                album_path=album_path,
                match_state="error",
                confidence_score=0.0,
                confidence_source="error",
                query_artist=query_artist,
                query_title=query_title,
            )

    def _store_no_match(
        self,
        *,
        identifier: str,
        album_path: str,
        query_artist: str | None,
        query_title: str,
        query_year: str,
        confidence_score: float,
        confidence_source: str,
        cache_key: str,
        raw_payload: JSONDict,
    ) -> EnrichmentOutcome:
        self.index.upsert_album_enrichment(
            identifier=identifier,
            album_path=album_path,
            source="musicbrainz",
            query_artist=query_artist,
            query_title=query_title,
            query_year=query_year,
            match_state="no_match",
            confidence_score=confidence_score,
            confidence_source=confidence_source,
            release_id=None,
            release_group_id=None,
            artist_id=None,
            canonical_title=None,
            canonical_artist=None,
            release_date=None,
            country=None,
            label=None,
            release_type=None,
            release_status=None,
            cache_key=cache_key,
            raw_json=json.dumps(raw_payload, ensure_ascii=True, sort_keys=True),
            fetched_at=_utc_now(),
        )
        return EnrichmentOutcome(
            identifier=identifier,
            album_path=album_path,
            match_state="no_match",
            confidence_score=confidence_score,
            confidence_source=confidence_source,
            query_artist=query_artist,
            query_title=query_title,
        )

    def _store_possible_match(
        self,
        *,
        identifier: str,
        album_path: str,
        query_artist: str | None,
        query_title: str,
        query_year: str,
        confidence_score: float,
        confidence_source: str,
        cache_key: str,
        raw_payload: JSONDict,
        candidate: JSONDict,
        all_releases: list[JSONDict] | None = None,
        query_artist_norm: str = "",
        query_title_norm: str = "",
        query_year_str: str = "",
    ) -> EnrichmentOutcome:
        release_id = str(candidate.get("id") or "") or None
        canonical_artist = _artist_credit_name(candidate.get("artist-credit"))
        canonical_title = _coalesce_text(candidate.get("title"))

        candidates_json = None
        if all_releases:
            scored = sorted(
                all_releases,
                key=lambda c: _candidate_score(
                    query_artist=query_artist_norm,
                    query_title=query_title_norm,
                    query_year=query_year_str,
                    candidate=c,
                )[0],
                reverse=True,
            )
            top5 = []
            for c in scored[:5]:
                top5.append({
                    "release_id": str(c.get("id") or ""),
                    "artist": _artist_credit_name(c.get("artist-credit")),
                    "title": _coalesce_text(c.get("title")),
                    "date": c.get("date", ""),
                    "country": c.get("country", ""),
                    "score": round(_candidate_score(
                        query_artist=query_artist_norm,
                        query_title=query_title_norm,
                        query_year=query_year_str,
                        candidate=c,
                    )[0], 4),
                })
            candidates_json = json.dumps(top5, ensure_ascii=True)

        self.index.upsert_album_enrichment(
            identifier=identifier,
            album_path=album_path,
            source="musicbrainz",
            query_artist=query_artist,
            query_title=query_title,
            query_year=query_year,
            match_state="possible_match",
            confidence_score=confidence_score,
            confidence_source=confidence_source,
            release_id=release_id,
            release_group_id=None,
            artist_id=None,
            canonical_title=canonical_title,
            canonical_artist=canonical_artist,
            release_date=None,
            country=None,
            label=None,
            release_type=None,
            release_status=None,
            review_status="pending",
            candidates_json=candidates_json,
            cache_key=cache_key,
            raw_json=json.dumps(raw_payload, ensure_ascii=True, sort_keys=True),
            fetched_at=_utc_now(),
        )

        return EnrichmentOutcome(
            identifier=identifier,
            album_path=album_path,
            match_state="possible_match",
            confidence_score=confidence_score,
            confidence_source=confidence_source,
            query_artist=query_artist,
            query_title=query_title,
            canonical_artist=canonical_artist,
            canonical_title=canonical_title,
            release_id=release_id,
        )


def clean_query_text(value: str | None) -> str:
    if not value:
        return ""
    text = value.strip()
    text = re.sub(r"\{[^{}]*\}?", " ", text)
    text = re.sub(r"\[[^\[\]]*\]?", _strip_bracket_if_noise, text)
    text = re.sub(r"\([^()]*\)?", _strip_bracket_if_noise, text)
    text = YEAR_RE.sub(" ", text)
    text = NOISE_TOKEN_RE.sub(" ", text)
    text = re.sub(r"\b\d{1,2}bit\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"[\[\]{}()]", " ", text)
    text = re.sub(r"\s+-\s*$", " ", text)
    text = SPACE_RE.sub(" ", text)
    # Remove residual short tokens left from partial noise stripping (e.g. 'C', 'WE')
    text = re.sub(r"(?:\b(?:C|WE)\b\s*)+$", "", text, flags=re.IGNORECASE)
    text = SPACE_RE.sub(" ", text)
    return text.strip(" -_/.,") or value.strip()


def _normalize_query_artist(value: str | None) -> str | None:
    if not value:
        return None
    normalized = _normalize_text(value)
    if normalized in VARIOUS_ARTISTS_ALIASES:
        return "Various Artists"
    return value.strip() or None


def _query_title_variants(title: str) -> list[str]:
    variants: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        normalized = SPACE_RE.sub(" ", value).strip(" -_/.,:")
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        variants.append(normalized)

    def strip_catalog_suffix(value: str) -> str:
        parts = [part.strip() for part in re.split(r"\s+-\s+", value) if part.strip()]
        if len(parts) < 2 or not _looks_like_catalog_token(parts[-1]):
            return value
        return " - ".join(parts[:-1])

    def normalize_subtitle_separator(value: str) -> str:
        return re.sub(r"(?<=[A-Za-z0-9])\-\s+(?=[A-Z])", ": ", value)

    add(title)
    add(strip_catalog_suffix(title))

    soundtrack_stripped = SOUNDTRACK_TOKEN_RE.sub(" ", title)
    add(soundtrack_stripped)
    stripped_catalog_and_soundtrack = strip_catalog_suffix(soundtrack_stripped)
    add(stripped_catalog_and_soundtrack)

    for variant in list(variants):
        add(normalize_subtitle_separator(variant))

    return variants


def _strip_bracket_if_noise(match: re.Match[str]) -> str:
    segment = match.group(0)
    inner = segment[1:-1].strip()
    normalized = _normalize_text(inner)
    if not normalized:
        return " "
    if NOISE_TOKEN_RE.search(inner) or CATALOG_TOKEN_RE.search(inner) or YEAR_RE.fullmatch(inner):
        return " "
    return f" {inner} "


def _looks_like_catalog_token(value: str) -> bool:
    if CATALOG_TOKEN_RE.fullmatch(value):
        return True
    return bool(re.fullmatch(r"[A-Z]{0,2}\d[A-Z0-9.-]{4,}", value))


def _candidate_score(
    *,
    query_artist: str | None,
    query_title: str,
    query_year: str,
    candidate: JSONDict,
) -> tuple[float, str]:
    title_score = _string_similarity(query_title, str(candidate.get("title") or ""))
    artist_score = 0.7
    source_parts = ["heuristic", f"title:{title_score:.2f}"]
    if query_artist:
        artist_score = _string_similarity(query_artist, _artist_credit_name(candidate.get("artist-credit")))
        source_parts.append(f"artist:{artist_score:.2f}")
    year_score = _year_similarity(query_year, str(candidate.get("date") or ""))
    if query_year:
        source_parts.append(f"year:{year_score:.2f}")
    weights = (0.65, 0.25, 0.10) if query_artist else (0.85, 0.0, 0.15)
    score = (title_score * weights[0]) + (artist_score * weights[1]) + (year_score * weights[2])

    title_norm = _normalize_text(query_title)
    candidate_title_norm = _normalize_text(str(candidate.get("title") or ""))
    if title_norm and title_norm == candidate_title_norm:
        score += 0.08
        source_parts.append("exact-title")
    if query_artist:
        artist_norm = _normalize_text(query_artist)
        candidate_artist_norm = _normalize_text(_artist_credit_name(candidate.get("artist-credit")))
        if artist_norm and artist_norm == candidate_artist_norm:
            score += 0.05
            source_parts.append("exact-artist")
    if query_year and _extract_year_text(candidate.get("date")) == query_year:
        score += 0.03
        source_parts.append("exact-year")
    return min(score, 0.99), ",".join(source_parts)


def _string_similarity(left: str | None, right: str | None) -> float:
    left_norm = _normalize_text(left)
    right_norm = _normalize_text(right)
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm:
        return 1.0
    left_tokens = set(left_norm.split())
    right_tokens = set(right_norm.split())
    overlap = 0.0
    if left_tokens and right_tokens:
        overlap = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    sequence = SequenceMatcher(None, left_norm, right_norm).ratio()
    if left_norm in right_norm or right_norm in left_norm:
        overlap = max(overlap, 0.9)
    return max(overlap, sequence)


def _year_similarity(query_year: str | None, candidate_date: str | None) -> float:
    if not query_year:
        return 0.0
    candidate_year = _extract_year_text(candidate_date)
    if not candidate_year:
        return 0.0
    if candidate_year == query_year:
        return 1.0
    try:
        difference = abs(int(candidate_year) - int(query_year))
    except ValueError:
        return 0.0
    if difference == 1:
        return 0.6
    return 0.0


def _artist_credit_name(value: object) -> str:
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        artist_value = entry.get("artist")
        artist: JSONDict = artist_value if isinstance(artist_value, dict) else {}
        name = _coalesce_text(entry.get("name"), artist.get("name"))
        if name:
            parts.append(name)
        joinphrase = str(entry.get("joinphrase") or "")
        if joinphrase:
            parts.append(joinphrase)
    return "".join(parts).strip()


def _extract_artist_id(value: object) -> str | None:
    if not isinstance(value, list):
        return None
    for entry in value:
        if not isinstance(entry, dict):
            continue
        artist = entry.get("artist") if isinstance(entry.get("artist"), dict) else None
        artist_id = _coalesce_text(artist.get("id")) if artist else None
        if artist_id:
            return artist_id
    return None


def _extract_label_name(payload: JSONDict) -> str | None:
    label_info = payload.get("label-info")
    if not isinstance(label_info, list):
        return None
    for entry in label_info:
        if not isinstance(entry, dict):
            continue
        label = entry.get("label") if isinstance(entry.get("label"), dict) else None
        name = _coalesce_text(label.get("name")) if label else None
        if name:
            return name
    return None


def _release_type_text(release_group: object) -> str | None:
    if not isinstance(release_group, dict):
        return None
    release_group_dict: JSONDict = release_group
    primary = _coalesce_text(release_group_dict.get("primary-type"))
    secondary = release_group_dict.get("secondary-types")
    if isinstance(secondary, list):
        secondary_types = [str(entry) for entry in secondary if entry]
    else:
        secondary_types = []
    parts = [part for part in [primary, ", ".join(secondary_types) if secondary_types else None] if part]
    return " / ".join(parts) if parts else None


def _coalesce_text(*values: object) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _extract_year_text(*values: object) -> str:
    for value in values:
        if value is None:
            continue
        match = YEAR_RE.search(str(value))
        if match:
            return match.group(1)
    return ""


def _escape_query_value(value: str) -> str:
    return value.replace('"', r'\"')


def _safe_json_loads(raw: str) -> JSONDict:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DiscogsClient:
    BASE_URL = "https://api.discogs.com"

    def __init__(
        self,
        *,
        user_agent: str = "music-search/0.1.0 (local enrichment)",
        policy: RetryPolicy | None = None,
        sleeper=time.sleep,
    ) -> None:
        self.user_agent = user_agent
        self.policy = policy or RetryPolicy(min_interval=1.5, max_retries=3)
        self._limiter = RateLimiter(self.policy.min_interval, sleeper=sleeper)
        self._sleep = sleeper

    def search_releases(self, *, artist: str | None, title: str) -> list[JSONDict]:
        params: dict[str, str] = {
            "type": "release",
            "format": "FLAC",
        }
        if artist:
            params["artist"] = artist
        if title:
            params["release_title"] = title

        query_string = urlencode(sorted(params.items()))
        url = f"{self.BASE_URL}/database/search?{query_string}"

        last_error: Exception | None = None
        for attempt in range(self.policy.max_retries + 1):
            try:
                self._limiter.wait()
                request = Request(
                    url,
                    headers={
                        "Accept": "application/json",
                        "User-Agent": self.user_agent,
                    },
                )
                with urlopen(request, timeout=30) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                    results = payload.get("results", [])
                    return results if isinstance(results, list) else []
            except HTTPError as exc:
                last_error = exc
                if exc.code not in TRANSIENT_HTTP_STATUS or attempt >= self.policy.max_retries:
                    LOGGER.warning("Discogs HTTP %s for %s; skipping", exc.code, url)
                    return []
                delay = backoff_delay(attempt, self.policy)
                self._sleep(delay)
            except (URLError, TimeoutError) as exc:
                last_error = exc
                if attempt >= self.policy.max_retries:
                    LOGGER.warning("Discogs network error for %s; skipping", url)
                    return []
                delay = backoff_delay(attempt, self.policy)
                self._sleep(delay)
        return []

    @staticmethod
    def normalize_result(result: JSONDict) -> JSONDict:
        return {
            "release_id": str(result.get("id", "")),
            "artist": "",
            "title": result.get("title", ""),
            "date": result.get("year", ""),
            "country": result.get("country", ""),
            "genre": ", ".join(result.get("genre", [])) if isinstance(result.get("genre"), list) else "",
            "style": ", ".join(result.get("style", [])) if isinstance(result.get("style"), list) else "",
        }


def enrich_with_discogs_fallback(
    index: ArchiveIndex,
    discogs_client: DiscogsClient,
    *,
    identifier: str,
    album_path: str,
    query_artist: str | None,
    query_title: str,
    query_year: str,
) -> bool:
    results = discogs_client.search_releases(artist=query_artist, title=query_title)
    if not results:
        return False

    top5 = []
    for r in results[:5]:
        normalized = DiscogsClient.normalize_result(r)
        title_parts = normalized["title"].split(" - ", 1)
        if len(title_parts) == 2:
            normalized["artist"] = title_parts[0].strip()
            normalized["title"] = title_parts[1].strip()
        score = _candidate_score(
            query_artist=query_artist or "",
            query_title=query_title,
            query_year=query_year,
            candidate={
                "title": normalized["title"],
                "artist-credit": [{"name": normalized["artist"]}] if normalized["artist"] else [],
                "date": normalized["date"],
                "country": normalized["country"],
            },
        )[0]
        normalized["score"] = round(score, 4)
        top5.append(normalized)

    best = top5[0] if top5 else None
    if not best:
        return False

    index.upsert_album_enrichment(
        identifier=identifier,
        album_path=album_path,
        source="discogs",
        query_artist=query_artist,
        query_title=query_title,
        query_year=query_year,
        match_state="possible_match",
        confidence_score=best["score"],
        confidence_source="discogs:search",
        release_id=best["release_id"],
        release_group_id=None,
        artist_id=None,
        canonical_title=best["title"],
        canonical_artist=best["artist"],
        release_date=best["date"],
        country=best["country"],
        label=None,
        release_type=None,
        release_status=None,
        review_status="pending",
        candidates_json=json.dumps(top5, ensure_ascii=True),
        cache_key=None,
        raw_json=None,
        fetched_at=_utc_now(),
    )
    return True
