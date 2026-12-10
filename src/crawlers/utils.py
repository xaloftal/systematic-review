"""Shared HTTP helpers, query translators, OpenAlex/Crossref decoders, and file importers."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
from bs4 import BeautifulSoup

from ..aux_files.models import PaperRecord

_PUBLISHER_ID_CACHE: Dict[str, Optional[str]] = {}
_OPENALEX_LOCK = threading.Lock()
_LAST_OPENALEX_TS: float = 0.0


def _throttle_openalex(min_interval: float = 0.16) -> None:
    """Spaces concurrent OpenAlex requests safely under the 10 req/sec burst limit."""
    global _LAST_OPENALEX_TS
    with _OPENALEX_LOCK:
        now = time.monotonic()
        wait = min_interval - (now - _LAST_OPENALEX_TS)
        if wait > 0:
            time.sleep(wait)
        _LAST_OPENALEX_TS = time.monotonic()


def get_headers(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Builds polite scholarly API headers with mailto contact if configured."""
    email = os.getenv("CONTACT_EMAIL", "").strip()
    ua = "SystematicReviewPipeline/1.0"
    if email and email != "your.email@university.edu":
        ua += f" (mailto:{email})"
    headers = {"User-Agent": ua, "Accept": "application/json"}
    if extra:
        headers.update(extra)
    return headers


def request_with_retry(
    method: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: int = 25,
    retries: int = 3,
) -> requests.Response:
    """Executes an HTTP request with exponential backoff on 429 / 5xx responses."""
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            resp = requests.request(
                method,
                url,
                params=params,
                headers=headers or get_headers(),
                json=json_body,
                timeout=timeout,
            )
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Request failed for {url}")


def strip_html_jats(raw_text: str) -> str:
    """Removes JATS XML / HTML tags (common in Crossref abstracts) cleanly."""
    if not raw_text:
        return ""
    if "<" in raw_text and ">" in raw_text:
        soup = BeautifulSoup(raw_text, "lxml")
        text = soup.get_text(separator=" ")
    else:
        text = raw_text
    text = re.sub(r"^\s*abstract\s*[:.\-]?\s*", "", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def reconstruct_openalex_abstract(inverted_index: Optional[Dict[str, List[int]]]) -> str:
    """Rebuilds plain-text abstract from OpenAlex's abstract_inverted_index."""
    if not inverted_index:
        return ""
    max_pos = -1
    for positions in inverted_index.values():
        if positions:
            max_pos = max(max_pos, max(positions))
    if max_pos < 0:
        return ""
    words = [""] * (max_pos + 1)
    for token, positions in inverted_index.items():
        for pos in positions:
            if 0 <= pos <= max_pos:
                words[pos] = token
    return " ".join(w for w in words if w)


def normalize_doi(raw_doi: Optional[str]) -> str:
    """Normalizes DOI to bare lowercase identifier (e.g., '10.1109/access.2023.1')."""
    if not raw_doi:
        return ""
    d = str(raw_doi).strip()
    d = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", d, flags=re.IGNORECASE)
    d = re.sub(r"^doi:\s*", "", d, flags=re.IGNORECASE)
    return d.strip()


def simplify_query_for_keyword_api(boolean_query: str) -> str:
    """Normalizes a Boolean query string for APIs with simpler search syntax."""
    return " ".join(boolean_query.split())


def normalize_boolean_query(query: str) -> str:
    """Uppercases standalone Boolean operators (AND, OR, NOT) required by OpenAlex & Europe PMC."""
    q = re.sub(r"\b(and|or|not)\b", lambda m: m.group(1).upper(), query, flags=re.IGNORECASE)
    return " ".join(q.split())


def resolve_openalex_publisher_id(search_name: str) -> Optional[str]:
    """Resolves an OpenAlex Publisher ID (e.g., 'P4310319808' for IEEE) dynamically and caches it."""
    if search_name in _PUBLISHER_ID_CACHE:
        return _PUBLISHER_ID_CACHE[search_name]
    try:
        resp = request_with_retry(
            "GET",
            "https://api.openalex.org/publishers",
            params={"search": search_name, "per-page": 5},
        )
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                pub_id = results[0].get("id", "").split("/")[-1]
                _PUBLISHER_ID_CACHE[search_name] = pub_id or None
                return _PUBLISHER_ID_CACHE[search_name]
    except Exception:
        pass
    _PUBLISHER_ID_CACHE[search_name] = None
    return None


def search_openalex_by_publisher(
    query: str,
    *,
    publisher_id: Optional[str] = None,
    publisher_search: Optional[str] = None,
    source_id: Optional[str] = None,
    max_results: int = 50,
    source_key: str,
    source_display: str,
    query_used: str = "main",
) -> List[PaperRecord]:
    """Queries OpenAlex Works API filtered to a specific publisher or repository."""
    norm_query = normalize_boolean_query(query)
    filters: List[str] = []
    if source_id:
        filters.append(f"primary_location.source.id:{source_id}")
    elif publisher_id:
        filters.append(f"primary_location.source.host_organization:{publisher_id}")
    elif publisher_search:
        pub_id = resolve_openalex_publisher_id(publisher_search)
        if pub_id:
            filters.append(f"primary_location.source.host_organization:{pub_id}")

    records: List[PaperRecord] = []
    per_page = min(max(max_results, 1), 100)
    page = 1
    email = os.getenv("CONTACT_EMAIL", "").strip()

    while len(records) < max_results:
        params: Dict[str, Any] = {
            "search": norm_query,
            "per-page": per_page,
            "page": page,
        }
        if filters:
            params["filter"] = ",".join(filters)
        if email and email != "your.email@university.edu":
            params["mailto"] = email

        _throttle_openalex()
        resp = request_with_retry("GET", "https://api.openalex.org/works", params=params, retries=4)
        if resp.status_code != 200:
            break
        data = resp.json()
        items = data.get("results", [])
        if not items:
            break

        for item in items:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            authorships = item.get("authorships") or []
            authors = "; ".join(
                a.get("author", {}).get("display_name", "")
                for a in authorships
                if a.get("author", {}).get("display_name")
            )
            abstract = reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
            pub_date = item.get("publication_date") or ""
            pub_year = item.get("publication_year")
            doi = normalize_doi(item.get("doi"))
            primary_loc = item.get("primary_location") or {}
            link = primary_loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else item.get("id", ""))
            oa_info = item.get("open_access") or {}
            is_oa = oa_info.get("is_oa")
            doc_type = (item.get("type") or "article").lower()
            is_retracted = bool(item.get("is_retracted", False)) or doc_type == "retraction"
            loc_source = (primary_loc.get("source") or {})
            is_preprint = (
                "preprint" in doc_type
                or doc_type == "posted-content"
                or str(loc_source.get("type") or "").lower() == "repository"
                and source_key == "biorxiv"
            )
            pub_status = "retracted" if is_retracted else ("preprint" if is_preprint else "published")
            lang = (item.get("language") or "en").lower()

            records.append(
                PaperRecord(
                    title=title,
                    authors=authors,
                    abstract=abstract,
                    publish_date=pub_date or (str(pub_year) if pub_year else ""),
                    year=int(pub_year) if pub_year else None,
                    doi=doi,
                    link=link,
                    source=source_key,
                    source_display=source_display,
                    query_used=query_used,
                    is_open_access=bool(is_oa) if is_oa is not None else None,
                    document_type=doc_type,
                    publication_status=pub_status,
                    is_retracted=is_retracted,
                    language=lang,
                )
            )
            if len(records) >= max_results:
                break

        if len(items) < per_page:
            break
        page += 1

    return records


def search_crossref_by_prefix(
    query: str,
    *,
    doi_prefix: str,
    max_results: int = 50,
    source_key: str,
    source_display: str,
    query_used: str = "main",
    default_open_access: Optional[bool] = None,
) -> List[PaperRecord]:
    """Queries Crossref Works API filtered to a publisher's DOI prefix as a fallback."""
    records: List[PaperRecord] = []
    norm_query = normalize_boolean_query(query)
    rows = min(max(max_results, 1), 100)
    offset = 0

    while len(records) < max_results:
        resp = request_with_retry(
            "GET",
            f"https://api.crossref.org/prefixes/{doi_prefix}/works",
            params={"query": norm_query, "rows": rows, "offset": offset},
        )
        if resp.status_code != 200:
            break
        items = resp.json().get("message", {}).get("items", [])
        if not items:
            break
        for item in items:
            titles = item.get("title") or []
            title = strip_html_jats(titles[0]).strip() if titles else ""
            if not title:
                continue
            authors = "; ".join(
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in (item.get("author") or [])
            )
            date_parts = (
                item.get("published", {}).get("date-parts", [[]])[0]
                or item.get("issued", {}).get("date-parts", [[]])[0]
            )
            year = int(date_parts[0]) if date_parts and str(date_parts[0]).isdigit() else None
            pub_date = "-".join(str(p).zfill(2) for p in date_parts) if date_parts else ""
            doi = normalize_doi(item.get("DOI"))
            link = item.get("URL") or (f"https://doi.org/{doi}" if doi else "")
            doc_type = str(item.get("type") or "journal-article").lower()
            update_to = item.get("update-to") or []
            is_retracted = doc_type == "retraction" or any(
                "retract" in str(u.get("type", "")).lower() for u in update_to if isinstance(u, dict)
            )
            is_preprint = "preprint" in doc_type or doc_type == "posted-content"
            pub_status = "retracted" if is_retracted else ("preprint" if is_preprint else "published")
            records.append(
                PaperRecord(
                    title=title,
                    authors=authors,
                    abstract=strip_html_jats(item.get("abstract") or ""),
                    publish_date=pub_date,
                    year=year,
                    doi=doi,
                    link=link,
                    source=source_key,
                    source_display=source_display,
                    query_used=query_used,
                    is_open_access=default_open_access,
                    document_type=doc_type,
                    publication_status=pub_status,
                    is_retracted=is_retracted,
                    language=str(item.get("language") or "en").lower(),
                )
            )
            if len(records) >= max_results:
                break
        if len(items) < rows:
            break
        offset += rows

    return records


def import_bibliographic_files(
    file_paths: List[str],
    source_key: str = "researchgate",
    source_display: str = "ResearchGate",
) -> List[PaperRecord]:
    """Imports records from .ris, .bib, or .csv files (e.g., exported from ResearchGate)."""
    records: List[PaperRecord] = []
    for raw_path in file_paths:
        path = Path(raw_path)
        if not path.exists():
            continue
        suffix = path.suffix.lower()
        if suffix == ".ris":
            import rispy

            with path.open("r", encoding="utf-8", errors="ignore") as f:
                entries = rispy.load(f)
            for e in entries:
                title = e.get("title") or e.get("primary_title") or ""
                if not title:
                    continue
                authors = "; ".join(e.get("authors", []))
                year_raw = e.get("year") or e.get("publication_year")
                year = int(str(year_raw)[:4]) if year_raw and str(year_raw)[:4].isdigit() else None
                doi = normalize_doi(e.get("doi"))
                urls = e.get("urls") or []
                link = urls[0] if urls else (f"https://doi.org/{doi}" if doi else "")
                records.append(
                    PaperRecord(
                        title=title,
                        authors=authors,
                        abstract=e.get("abstract") or e.get("notes_abstract") or "",
                        publish_date=str(year_raw or ""),
                        year=year,
                        doi=doi,
                        link=link,
                        source=source_key,
                        source_display=source_display,
                        query_used=f"file:{path.name}",
                        is_open_access=True,
                        document_type="article",
                        language="en",
                    )
                )
        elif suffix == ".bib":
            import bibtexparser

            with path.open("r", encoding="utf-8", errors="ignore") as f:
                bib_db = bibtexparser.load(f)
            entries = bib_db.entries if hasattr(bib_db, "entries") else []
            for e in entries:
                get_val = (lambda k: e[k].value if k in e and hasattr(e[k], "value") else e.get(k, ""))
                title = str(get_val("title")).strip("{} ")
                if not title:
                    continue
                year_str = str(get_val("year")).strip()
                year = int(year_str[:4]) if year_str[:4].isdigit() else None
                doi = normalize_doi(str(get_val("doi")))
                link = str(get_val("url")) or (f"https://doi.org/{doi}" if doi else "")
                records.append(
                    PaperRecord(
                        title=title,
                        authors=str(get_val("author")).replace(" and ", "; "),
                        abstract=str(get_val("abstract")),
                        publish_date=year_str,
                        year=year,
                        doi=doi,
                        link=link,
                        source=source_key,
                        source_display=source_display,
                        query_used=f"file:{path.name}",
                        is_open_access=True,
                        document_type="article",
                        language="en",
                    )
                )
        elif suffix == ".csv":
            df = pd.read_csv(path)
            cols = {c.lower().strip(): c for c in df.columns}
            for _, row in df.iterrows():
                title = str(row.get(cols.get("title", ""), "")).strip()
                if not title or title == "nan":
                    continue
                pub_date = str(row.get(cols.get("date of publish", cols.get("year", "")), "")).strip()
                yr_match = re.search(r"\b(19|20)\d{2}\b", pub_date)
                year = int(yr_match.group(0)) if yr_match else None
                doi = normalize_doi(str(row.get(cols.get("doi", ""), "")))
                if doi == "nan":
                    doi = ""
                link = str(row.get(cols.get("link", cols.get("url", "")), "")).strip()
                if link == "nan":
                    link = f"https://doi.org/{doi}" if doi else ""
                records.append(
                    PaperRecord(
                        title=title,
                        authors=str(row.get(cols.get("authors", ""), "")),
                        abstract=str(row.get(cols.get("abstract", ""), "")),
                        publish_date=pub_date if pub_date != "nan" else "",
                        year=year,
                        doi=doi,
                        link=link,
                        source=source_key,
                        source_display=source_display,
                        query_used=f"file:{path.name}",
                        is_open_access=True,
                        document_type="article",
                        language="en",
                    )
                )
    return records
