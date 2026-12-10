"""Source-specific crawlers for PubMed, IEEE Xplore, ScienceDirect, bioRxiv, MDPI, and ResearchGate.

Each crawler supports:
- Official Publisher REST APIs when the corresponding API key is configured in `.env`
- Automatic keyless scholarly API fallback (PubMed E-utilities, Europe PMC, OpenAlex, Semantic Scholar)
  when an API key is not configured or `allow_keyless_fallback` is enabled.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional

from Bio import Entrez

from ..aux_files.models import PaperRecord
from .utils import (
    get_headers,
    import_bibliographic_files,
    normalize_boolean_query,
    normalize_doi,
    request_with_retry,
    search_crossref_by_prefix,
    search_openalex_by_publisher,
    strip_html_jats,
)

logger = logging.getLogger(__name__)

SOURCE_DISPLAY_NAMES: Dict[str, str] = {
    "pubmed": "PubMed",
    "ieee_xplore": "IEEE Xplore",
    "sciencedirect": "ScienceDirect",
    "biorxiv": "bioRxiv",
    "mdpi": "MDPI",
    "researchgate": "ResearchGate",
    "jmir": "JMIR",
    "frontiers": "Frontiers",
    "bmj": "BMJ",
}

_MONTH_MAP = {
    "jan": "01",
    "feb": "02",
    "mar": "03",
    "apr": "04",
    "may": "05",
    "jun": "06",
    "jul": "07",
    "aug": "08",
    "sep": "09",
    "oct": "10",
    "nov": "11",
    "dec": "12",
}


# ---------------------------------------------------------------------------
# 1. PubMed (NCBI E-utilities via Biopython)
# ---------------------------------------------------------------------------
def crawl_pubmed(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Crawls PubMed using official NCBI E-utilities (Entrez)."""
    email = os.getenv("CONTACT_EMAIL", "").strip()
    Entrez.email = email if (email and email != "your.email@university.edu") else "systematic.review@example.org"
    ncbi_key = os.getenv("NCBI_API_KEY", "").strip()
    if ncbi_key:
        Entrez.api_key = ncbi_key

    records: List[PaperRecord] = []
    try:
        with Entrez.esearch(db="pubmed", term=query, retmax=max_results, sort="relevance") as handle:
            search_res = Entrez.read(handle)
        id_list = search_res.get("IdList", [])
        if not id_list:
            return []

        articles = []
        for start_idx in range(0, len(id_list), 200):
            chunk_ids = id_list[start_idx : start_idx + 200]
            with Entrez.efetch(db="pubmed", id=",".join(chunk_ids), rettype="xml", retmode="xml") as handle:
                fetch_data = Entrez.read(handle)
            articles.extend(fetch_data.get("PubmedArticle", []))
        for art in articles:
            medline = art.get("MedlineCitation", {})
            article_info = medline.get("Article", {})
            pmid = str(medline.get("PMID", ""))
            title = strip_html_jats(str(article_info.get("ArticleTitle", ""))).strip()
            if not title:
                continue

            # Abstract
            abs_obj = article_info.get("Abstract", {})
            abs_texts = abs_obj.get("AbstractText", [])
            if isinstance(abs_texts, list):
                parts = []
                for seg in abs_texts:
                    label = getattr(seg, "attributes", {}).get("Label", "")
                    txt = strip_html_jats(str(seg))
                    parts.append(f"{label}: {txt}" if label else txt)
                abstract = " ".join(parts)
            else:
                abstract = strip_html_jats(str(abs_texts))

            # Authors
            author_list = article_info.get("AuthorList", [])
            author_names = []
            for a in author_list:
                last = a.get("LastName", "")
                fore = a.get("ForeName", "") or a.get("Initials", "")
                collective = a.get("CollectiveName", "")
                if last:
                    author_names.append(f"{fore} {last}".strip())
                elif collective:
                    author_names.append(str(collective))

            # Publication Date
            pub_date_info = article_info.get("Journal", {}).get("JournalIssue", {}).get("PubDate", {})
            year_str = str(pub_date_info.get("Year", "")).strip()
            if not year_str:
                medline_date = str(pub_date_info.get("MedlineDate", ""))
                m = re.search(r"\b(19|20)\d{2}\b", medline_date)
                year_str = m.group(0) if m else ""
            month_raw = str(pub_date_info.get("Month", "")).strip()
            month = _MONTH_MAP.get(month_raw[:3].lower(), month_raw.zfill(2) if month_raw.isdigit() else "")
            day_raw = str(pub_date_info.get("Day", "")).strip()
            day = day_raw.zfill(2) if day_raw.isdigit() else ""
            pub_date = "-".join(p for p in (year_str, month, day) if p)
            year = int(year_str) if year_str.isdigit() else None

            # DOI and Open Access (PMC presence indicates free full text in PMC)
            article_ids = art.get("PubmedData", {}).get("ArticleIdList", [])
            doi = ""
            has_pmc = False
            for aid in article_ids:
                id_type = getattr(aid, "attributes", {}).get("IdType", "")
                if id_type == "doi":
                    doi = normalize_doi(str(aid))
                elif id_type == "pmc":
                    has_pmc = True

            # Publication types (Journal Article, Review, Systematic Review, Editorial, Retracted, Preprint, etc.)
            pub_types = [str(pt).lower() for pt in article_info.get("PublicationTypeList", [])]
            is_retracted = any("retract" in pt for pt in pub_types)
            is_preprint = any("preprint" in pt for pt in pub_types)
            if is_retracted:
                doc_type = "retraction"
            elif any(pt in ("editorial", "letter", "comment", "published erratum", "news", "newspaper article") for pt in pub_types):
                doc_type = next(
                    pt for pt in pub_types
                    if pt in ("editorial", "letter", "comment", "published erratum", "news", "newspaper article")
                )
            elif any("systematic review" in pt or "meta-analysis" in pt or "review" in pt for pt in pub_types):
                doc_type = "review"
            elif is_preprint:
                doc_type = "preprint"
            else:
                doc_type = "article"

            pub_status = "retracted" if is_retracted else ("preprint" if is_preprint else "published")
            langs = [str(l).lower() for l in article_info.get("Language", ["eng"])]
            lang = "en" if ("eng" in langs or "en" in langs) else (langs[0] if langs else "en")

            records.append(
                PaperRecord(
                    title=title,
                    authors="; ".join(author_names),
                    abstract=abstract,
                    publish_date=pub_date,
                    year=year,
                    doi=doi,
                    link=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else f"https://doi.org/{doi}",
                    source="pubmed",
                    source_display="PubMed",
                    query_used=query_used,
                    is_open_access=has_pmc,
                    document_type=doc_type,
                    publication_status=pub_status,
                    is_retracted=is_retracted,
                    language=lang,
                )
            )
    except Exception as exc:
        logger.warning("PubMed crawl encountered an error: %s", exc)
    return records


# ---------------------------------------------------------------------------
# 2. IEEE Xplore (Native API + Keyless OpenAlex Fallback)
# ---------------------------------------------------------------------------
def crawl_ieee_xplore(
    query: str,
    max_results: int = 50,
    query_used: str = "main",
    prefer_native: bool = True,
    allow_fallback: bool = True,
) -> List[PaperRecord]:
    """Crawls IEEE Xplore via official API if IEEE_API_KEY is set, else OpenAlex/Crossref IEEE filter."""
    api_key = os.getenv("IEEE_API_KEY", "").strip()
    norm_q = normalize_boolean_query(query)
    if prefer_native and api_key:
        try:
            records: List[PaperRecord] = []
            start_record = 1
            page_size = min(max_results, 200)
            while len(records) < max_results:
                resp = request_with_retry(
                    "GET",
                    "https://ieeexploreapi.ieee.org/api/v1/search/articles",
                    params={
                        "apikey": api_key,
                        "querytext": norm_q,
                        "max_records": min(page_size, max_results - len(records)),
                        "start_record": start_record,
                    },
                    timeout=40,
                    retries=2,
                )
                if resp.status_code != 200:
                    logger.warning("IEEE Xplore API returned status %s; using fallback.", resp.status_code)
                    break
                payload = resp.json()
                articles = payload.get("articles", [])
                if not articles:
                    break
                for item in articles:
                    title = (item.get("title") or "").strip()
                    if not title:
                        continue
                    author_objs = item.get("authors", {}).get("authors", [])
                    authors = "; ".join(a.get("full_name", "") for a in author_objs if a.get("full_name"))
                    pub_year = item.get("publication_year")
                    year = int(pub_year) if pub_year and str(pub_year).isdigit() else None
                    doi = normalize_doi(item.get("doi"))
                    link = item.get("html_url") or item.get("pdf_url") or (f"https://doi.org/{doi}" if doi else "")
                    access_type = str(item.get("access_type", "")).upper()
                    is_oa = "OPEN" in access_type or access_type == "EPHEMERA"
                    ctype = str(item.get("content_type", "Journals")).lower()
                    doc_type = "article" if ("journal" in ctype or "conference" in ctype or "magazine" in ctype) else ctype
                    records.append(
                        PaperRecord(
                            title=title,
                            authors=authors,
                            abstract=strip_html_jats(item.get("abstract") or ""),
                            publish_date=str(item.get("publication_date") or pub_year or ""),
                            year=year,
                            doi=doi,
                            link=link,
                            source="ieee_xplore",
                            source_display="IEEE Xplore",
                            query_used=query_used,
                            is_open_access=is_oa,
                            document_type=doc_type,
                            language="en",
                        )
                    )
                    if len(records) >= max_results:
                        break
                total_avail = int(payload.get("total_records", 0) or 0)
                start_record += len(articles)
                if start_record > total_avail or len(articles) < page_size:
                    break
            if records or not allow_fallback:
                return records[:max_results]
        except Exception as exc:
            logger.warning("IEEE Xplore native API failed (%s); using fallback.", exc)

    if allow_fallback:
        oa_records = search_openalex_by_publisher(
            norm_q,
            publisher_id="P4310319808",
            publisher_search="Institute of Electrical and Electronics Engineers",
            max_results=max_results,
            source_key="ieee_xplore",
            source_display="IEEE Xplore",
            query_used=query_used,
        )
        if oa_records:
            return oa_records
        return search_crossref_by_prefix(
            norm_q,
            doi_prefix="10.1109",
            max_results=max_results,
            source_key="ieee_xplore",
            source_display="IEEE Xplore",
            query_used=query_used,
        )
    return []


# ---------------------------------------------------------------------------
# 3. ScienceDirect / Elsevier (Native API + Keyless OpenAlex Fallback)
# ---------------------------------------------------------------------------
def crawl_sciencedirect(
    query: str,
    max_results: int = 50,
    query_used: str = "main",
    prefer_native: bool = True,
    allow_fallback: bool = True,
) -> List[PaperRecord]:
    """Crawls ScienceDirect via Elsevier API if ELSEVIER_API_KEY is set, else OpenAlex Elsevier filter."""
    api_key = os.getenv("ELSEVIER_API_KEY", "").strip()
    inst_token = os.getenv("ELSEVIER_INST_TOKEN", "").strip()
    norm_q = normalize_boolean_query(query)

    if prefer_native and api_key:
        headers = get_headers({"X-ELS-APIKey": api_key})
        if inst_token:
            headers["X-ELS-Insttoken"] = inst_token
        try:
            resp = request_with_retry(
                "GET",
                "https://api.elsevier.com/content/search/sciencedirect",
                params={"query": norm_q, "count": min(max_results, 100)},
                headers=headers,
                retries=1,
            )
            if resp.status_code == 200:
                entries = resp.json().get("search-results", {}).get("entry", [])
                records: List[PaperRecord] = []
                for e in entries:
                    if e.get("error"):
                        continue
                    title = strip_html_jats(e.get("dc:title") or "").strip()
                    if not title:
                        continue
                    authors_block = e.get("authors", {})
                    author_items = authors_block.get("author", []) if isinstance(authors_block, dict) else []
                    if isinstance(author_items, dict):
                        author_items = [author_items]
                    authors = "; ".join(
                        (a.get("$", "") if isinstance(a, dict) else str(a)) for a in author_items
                    ).strip()
                    if not authors and e.get("dc:creator"):
                        authors = str(e.get("dc:creator"))

                    cover_date = str(e.get("prism:coverDate") or "")
                    year = int(cover_date[:4]) if len(cover_date) >= 4 and cover_date[:4].isdigit() else None
                    doi = normalize_doi(e.get("prism:doi"))
                    pii = str(e.get("pii") or "").strip()
                    link = (
                        f"https://www.sciencedirect.com/science/article/pii/{pii}"
                        if pii
                        else (f"https://doi.org/{doi}" if doi else "")
                    )
                    oa_raw = e.get("openaccess")
                    is_oa = str(oa_raw).lower() in ("true", "1")
                    records.append(
                        PaperRecord(
                            title=title,
                            authors=authors,
                            abstract=strip_html_jats(e.get("dc:description") or ""),
                            publish_date=cover_date,
                            year=year,
                            doi=doi,
                            link=link,
                            source="sciencedirect",
                            source_display="ScienceDirect",
                            query_used=query_used,
                            is_open_access=is_oa,
                            document_type="article",
                            language="en",
                        )
                    )
                if records:
                    return records
            logger.warning("ScienceDirect API returned status %s; checking fallback.", resp.status_code)
        except Exception as exc:
            logger.warning("ScienceDirect native API failed (%s); checking fallback.", exc)

    if allow_fallback:
        oa_records = search_openalex_by_publisher(
            norm_q,
            publisher_id="P4310320990",
            publisher_search="Elsevier",
            max_results=max_results,
            source_key="sciencedirect",
            source_display="ScienceDirect",
            query_used=query_used,
        )
        if oa_records:
            return oa_records
        return search_crossref_by_prefix(
            norm_q,
            doi_prefix="10.1016",
            max_results=max_results,
            source_key="sciencedirect",
            source_display="ScienceDirect",
            query_used=query_used,
        )
    return []


# ---------------------------------------------------------------------------
# 4. bioRxiv (Europe PMC Preprint Search API + OpenAlex bioRxiv Fallback)
# ---------------------------------------------------------------------------
def crawl_biorxiv(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Searches bioRxiv preprints via Europe PMC's full-metadata REST API."""
    norm_q = normalize_boolean_query(query)
    epmc_query = f'({norm_q}) AND (SRC:PPR) AND (PUBLISHER:"bioRxiv" OR JOURNAL:"bioRxiv")'
    records: List[PaperRecord] = []
    try:
        resp = request_with_retry(
            "GET",
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={
                "query": epmc_query,
                "resultType": "core",
                "pageSize": min(max_results, 100),
                "format": "json",
            },
        )
        if resp.status_code == 200:
            results = resp.json().get("resultList", {}).get("result", [])
            for r in results:
                title = strip_html_jats(r.get("title") or "").strip()
                if not title:
                    continue
                authors = str(r.get("authorString") or "").strip()
                abstract = strip_html_jats(r.get("abstractText") or "")
                pub_date = str(r.get("firstPublicationDate") or r.get("pubYear") or "")
                pub_year = r.get("pubYear")
                year = int(pub_year) if pub_year and str(pub_year).isdigit() else None
                doi = normalize_doi(r.get("doi"))
                link = f"https://www.biorxiv.org/content/{doi}" if doi else ""
                lang_raw = str(r.get("language") or "eng").lower()
                lang = "en" if lang_raw in ("eng", "en") else lang_raw
                records.append(
                    PaperRecord(
                        title=title,
                        authors=authors,
                        abstract=abstract,
                        publish_date=pub_date,
                        year=year,
                        doi=doi,
                        link=link,
                        source="biorxiv",
                        source_display="bioRxiv",
                        query_used=query_used,
                        is_open_access=True,  # bioRxiv preprints are open access
                        document_type="preprint",
                        publication_status="preprint",
                        language=lang,
                    )
                )
            if records:
                return records[:max_results]
    except Exception as exc:
        logger.warning("Europe PMC bioRxiv search error: %s", exc)

    # Fallback via OpenAlex bioRxiv repository
    return search_openalex_by_publisher(
        query,
        source_id="S4306402567",
        max_results=max_results,
        source_key="biorxiv",
        source_display="bioRxiv",
        query_used=query_used,
    )


# ---------------------------------------------------------------------------
# 5. MDPI (OpenAlex MDPI Publisher Index + Crossref 10.3390 Fallback)
# ---------------------------------------------------------------------------
def crawl_mdpi(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Crawls MDPI open-access journals via OpenAlex (with Crossref 10.3390 fallback)."""
    records = search_openalex_by_publisher(
        query,
        publisher_id="P4310310987",
        publisher_search="Multidisciplinary Digital Publishing Institute",
        max_results=max_results,
        source_key="mdpi",
        source_display="MDPI",
        query_used=query_used,
    )
    if records:
        return records

    # Crossref fallback on MDPI DOI prefix 10.3390
    try:
        resp = request_with_retry(
            "GET",
            "https://api.crossref.org/prefixes/10.3390/works",
            params={"query": query, "rows": min(max_results, 100)},
        )
        if resp.status_code == 200:
            items = resp.json().get("message", {}).get("items", [])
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
                records.append(
                    PaperRecord(
                        title=title,
                        authors=authors,
                        abstract=strip_html_jats(item.get("abstract") or ""),
                        publish_date=pub_date,
                        year=year,
                        doi=doi,
                        link=link,
                        source="mdpi",
                        source_display="MDPI",
                        query_used=query_used,
                        is_open_access=True,  # MDPI is a pure open-access publisher
                        document_type=str(item.get("type") or "journal-article").lower(),
                        language=str(item.get("language") or "en").lower(),
                    )
                )
    except Exception as exc:
        logger.warning("MDPI Crossref fallback failed: %s", exc)
    return records[:max_results]


# ---------------------------------------------------------------------------
# 6. ResearchGate (File Import + Open Academic Repository Fallback)
# ---------------------------------------------------------------------------
def crawl_researchgate(
    query: str,
    max_results: int = 50,
    query_used: str = "main",
    import_files: Optional[List[str]] = None,
    allow_fallback: bool = True,
) -> List[PaperRecord]:
    """Handles ResearchGate records safely without bypassing anti-bot protections.

    1. Imports `.ris`, `.bib`, or `.csv` files exported by the user from ResearchGate if configured.
    2. If `allow_fallback` is True and fewer than `max_results` were imported, queries Semantic Scholar's
       open academic index (or Crossref fallback) for self-archived / open-access papers matching the query.
    """
    records: List[PaperRecord] = []
    if import_files:
        records.extend(import_bibliographic_files(import_files, "researchgate", "ResearchGate"))
        if len(records) >= max_results or not allow_fallback:
            return records[:max_results]

    if not allow_fallback:
        return records

    remaining = max_results - len(records)
    # Semantic Scholar Graph API (supports plain keyword strings best, strip heavy parentheses)
    clean_q = re.sub(r"[()\"]", " ", query)
    clean_q = re.sub(r"\b(?:AND|OR|NOT)\b", " ", clean_q, flags=re.IGNORECASE)
    clean_q = " ".join(clean_q.split())

    try:
        resp = request_with_retry(
            "GET",
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={
                "query": clean_q,
                "limit": min(remaining, 100),
                "fields": "title,authors,abstract,year,publicationDate,externalIds,url,isOpenAccess,publicationTypes",
            },
            retries=1,
        )
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            for item in data:
                title = (item.get("title") or "").strip()
                if not title:
                    continue
                authors = "; ".join(a.get("name", "") for a in (item.get("authors") or []) if a.get("name"))
                ext_ids = item.get("externalIds") or {}
                doi = normalize_doi(ext_ids.get("DOI"))
                year = item.get("year")
                pub_date = item.get("publicationDate") or (str(year) if year else "")
                pub_types = [str(pt).lower() for pt in (item.get("publicationTypes") or [])]
                doc_type = "review" if "review" in pub_types else "article"
                records.append(
                    PaperRecord(
                        title=title,
                        authors=authors,
                        abstract=(item.get("abstract") or "").strip(),
                        publish_date=pub_date,
                        year=int(year) if year else None,
                        doi=doi,
                        link=item.get("url") or (f"https://doi.org/{doi}" if doi else ""),
                        source="researchgate",
                        source_display="ResearchGate",
                        query_used=query_used,
                        is_open_access=item.get("isOpenAccess"),
                        document_type=doc_type,
                        language="en",
                    )
                )
            if records:
                return records[:max_results]
    except Exception as exc:
        logger.warning("Semantic Scholar discovery fallback error: %s", exc)

    # Secondary fallback via OpenAlex green/repository OA works if Semantic Scholar rate-limited
    repo_records = search_openalex_by_publisher(
        query,
        max_results=remaining,
        source_key="researchgate",
        source_display="ResearchGate",
        query_used=query_used,
    )
    records.extend(repo_records)
    return records[:max_results]


# ---------------------------------------------------------------------------
# 7. JMIR Publications (OpenAlex JMIR Index + Crossref 10.2196 Fallback)
# ---------------------------------------------------------------------------
def crawl_jmir(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Crawls JMIR Publications journals via OpenAlex (with Crossref 10.2196 fallback)."""
    records = search_openalex_by_publisher(
        query,
        publisher_id="P4310320608",
        publisher_search="JMIR Publications",
        max_results=max_results,
        source_key="jmir",
        source_display="JMIR",
        query_used=query_used,
    )
    if records:
        return records
    try:
        return search_crossref_by_prefix(
            query,
            doi_prefix="10.2196",
            max_results=max_results,
            source_key="jmir",
            source_display="JMIR",
            query_used=query_used,
            default_open_access=True,
        )
    except Exception as exc:
        logger.warning("JMIR Crossref fallback failed: %s", exc)
        return []


# ---------------------------------------------------------------------------
# 8. Frontiers (OpenAlex Frontiers Media Index + Crossref 10.3389 Fallback)
# ---------------------------------------------------------------------------
def crawl_frontiers(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Crawls Frontiers journals via OpenAlex (with Crossref 10.3389 fallback)."""
    records = search_openalex_by_publisher(
        query,
        publisher_id="P4310320527",
        publisher_search="Frontiers Media",
        max_results=max_results,
        source_key="frontiers",
        source_display="Frontiers",
        query_used=query_used,
    )
    if records:
        return records
    try:
        return search_crossref_by_prefix(
            query,
            doi_prefix="10.3389",
            max_results=max_results,
            source_key="frontiers",
            source_display="Frontiers",
            query_used=query_used,
            default_open_access=True,
        )
    except Exception as exc:
        logger.warning("Frontiers Crossref fallback failed: %s", exc)
        return []


# ---------------------------------------------------------------------------
# 9. BMJ (OpenAlex BMJ Index + Crossref 10.1136 Fallback)
# ---------------------------------------------------------------------------
def crawl_bmj(query: str, max_results: int = 50, query_used: str = "main") -> List[PaperRecord]:
    """Crawls BMJ journals via OpenAlex (with Crossref 10.1136 fallback)."""
    records = search_openalex_by_publisher(
        query,
        publisher_id="P4310319945",
        publisher_search="BMJ",
        max_results=max_results,
        source_key="bmj",
        source_display="BMJ",
        query_used=query_used,
    )
    if records:
        return records
    try:
        return search_crossref_by_prefix(
            query,
            doi_prefix="10.1136",
            max_results=max_results,
            source_key="bmj",
            source_display="BMJ",
            query_used=query_used,
            default_open_access=None,
        )
    except Exception as exc:
        logger.warning("BMJ Crossref fallback failed: %s", exc)
        return []
