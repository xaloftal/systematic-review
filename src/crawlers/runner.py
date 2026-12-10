"""Orchestrates concurrent crawling across enabled sources using user-provided search queries."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from ..aux_files.models import PaperRecord
from .sources import (
    SOURCE_DISPLAY_NAMES,
    crawl_biorxiv,
    crawl_bmj,
    crawl_frontiers,
    crawl_ieee_xplore,
    crawl_jmir,
    crawl_mdpi,
    crawl_pubmed,
    crawl_researchgate,
    crawl_sciencedirect,
)


def _dedup_within_source(records: List[PaperRecord]) -> List[PaperRecord]:
    """Deduplicates records returned by multiple queries within the same source."""
    seen_keys = set()
    unique: List[PaperRecord] = []
    for rec in records:
        doi_part = rec.doi.lower().strip() if rec.doi else ""
        title_Author_part = f"{' '.join(rec.title.lower().split())}::{' '.join(rec.authors.lower().split())}"
        key = doi_part or title_Author_part
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique.append(rec)
    return unique


def _crawl_single_source(
    source_key: str,
    queries: List[str],
    max_results: int,
    sources_config: Dict[str, Any],
) -> Tuple[str, List[PaperRecord]]:
    """Executes the search query (and any additional queries) against one scholarly source."""
    prefer_native = bool(sources_config.get("prefer_native_api", True))
    allow_fallback = bool(sources_config.get("allow_keyless_fallback", True))
    rg_files = sources_config.get("researchgate_import_files") or []

    collected: List[PaperRecord] = []
    per_query_limit = max_results if len(queries) == 1 else max(15, int(max_results * 0.75))

    for idx, q_str in enumerate(queries):
        if not q_str.strip():
            continue
        if source_key == "pubmed":
            batch = crawl_pubmed(q_str, max_results=per_query_limit, query_used=q_str)
        elif source_key == "ieee_xplore":
            batch = crawl_ieee_xplore(
                q_str,
                max_results=per_query_limit,
                query_used=q_str,
                prefer_native=prefer_native,
                allow_fallback=allow_fallback,
            )
        elif source_key == "sciencedirect":
            batch = crawl_sciencedirect(
                q_str,
                max_results=per_query_limit,
                query_used=q_str,
                prefer_native=prefer_native,
                allow_fallback=allow_fallback,
            )
        elif source_key == "biorxiv":
            batch = crawl_biorxiv(q_str, max_results=per_query_limit, query_used=q_str)
        elif source_key == "mdpi":
            batch = crawl_mdpi(q_str, max_results=per_query_limit, query_used=q_str)
        elif source_key == "researchgate":
            files_for_pass = rg_files if idx == 0 else []
            batch = crawl_researchgate(
                q_str,
                max_results=per_query_limit,
                query_used=q_str,
                import_files=files_for_pass,
                allow_fallback=allow_fallback,
            )
        elif source_key == "jmir":
            batch = crawl_jmir(q_str, max_results=per_query_limit, query_used=q_str)
        elif source_key == "frontiers":
            batch = crawl_frontiers(q_str, max_results=per_query_limit, query_used=q_str)
        elif source_key == "bmj":
            batch = crawl_bmj(q_str, max_results=per_query_limit, query_used=q_str)
        else:
            raise ValueError(f"Unsupported source '{source_key}'. Supported: {list(SOURCE_DISPLAY_NAMES)}")
        collected.extend(batch)

    deduped = _dedup_within_source(collected)[:max_results]
    return source_key, deduped


def crawl_all_sources(
    search_query: Union[str, List[str]],
    sources_config: Dict[str, Any],
    *,
    additional_queries: Optional[List[str]] = None,
    progress_callback: Callable[[str, int], None] | None = None,
) -> Tuple[List[PaperRecord], Dict[str, int]]:
    """Crawls all enabled sources concurrently for the configured search query."""
    enabled = [s.strip().lower() for s in sources_config.get("enabled", []) if s.strip()]
    max_results = int(sources_config.get("max_results_per_source", 50))

    if isinstance(search_query, list):
        queries = [q.strip() for q in search_query if q and q.strip()]
    else:
        queries = [search_query.strip()] if search_query and search_query.strip() else []
    if additional_queries:
        queries.extend(q.strip() for q in additional_queries if q and q.strip())

    if not queries:
        raise ValueError("`search_query` cannot be empty. Set `search_query` in src/config/config.json.")

    results_by_source: Dict[str, List[PaperRecord]] = {}
    with ThreadPoolExecutor(max_workers=min(len(enabled) or 1, 6)) as pool:
        future_map = {
            pool.submit(_crawl_single_source, src, queries, max_results, sources_config): src
            for src in enabled
        }
        for fut in as_completed(future_map):
            src = future_map[fut]
            try:
                _, recs = fut.result()
            except Exception as exc:
                print(f"[WARN] Source '{src}' failed: {exc}")
                recs = []
            results_by_source[src] = recs
            if progress_callback:
                progress_callback(SOURCE_DISPLAY_NAMES.get(src, src), len(recs))

    all_records: List[PaperRecord] = []
    source_counts: Dict[str, int] = {}
    for src in enabled:
        display = SOURCE_DISPLAY_NAMES.get(src, src)
        recs = results_by_source.get(src, [])
        source_counts[display] = len(recs)
        all_records.extend(recs)

    return all_records, source_counts
