"""PRISMA Deduplication, Screening, Eligibility Assessment, and CSV Export."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from rapidfuzz import fuzz

from .models import PaperRecord, PrismaStats

# Canonical PRISMA Eligibility exclusion categories
CAT_IRRELEVANT_TOPIC = "Irrelevant research topic"
CAT_INELIGIBLE_PUB_TYPE = "Ineligible publication type"
CAT_RETRACTED = "Retracted publications"
CAT_INSUFFICIENT_BIBLIO = "Insufficient bibliographic information"
CAT_INELIGIBLE_DESIGN = "Ineligible study design"

DEFAULT_INELIGIBLE_DOC_TYPES = [
    "editorial",
    "opinion",
    "comment",
    "commentary",
    "letter",
    "news",
    "newspaper article",
    "blog",
    "blog-post",
    "erratum",
    "published erratum",
    "corrigendum",
    "correction",
    "paratext",
    "book",
    "book-chapter",
    "book-section",
    "dataset",
    "peer-review",
    "grant",
]

_RETRACTED_TITLE_PAT = re.compile(
    r"^(?:\[?\s*retracted\b|retraction\s*(?:note|of|notice)?\s*[:\-]|"
    r"notice\s+of\s+retraction\b|withdrawn\s*[:\-])|\[\s*retracted\s*\]",
    re.IGNORECASE,
)

_CORRECTION_ERRATUM_TITLE_PAT = re.compile(
    r"^(?:correction|correction\s+to|author\s+correction|publisher\s+correction|"
    r"erratum|erratum\s+to|corrigendum|corrigendum\s+to)\s*(?:[:\-]|$)",
    re.IGNORECASE,
)

_EDITORIAL_OPINION_TITLE_PAT = re.compile(
    r"^(?:editorial|guest\s+editorial|opinion|invited\s+commentary|commentary|"
    r"letter\s+to\s+the\s+editor|author'?s?\s+reply)\s*(?:[:\-]|$)",
    re.IGNORECASE,
)

_NEWS_BLOG_TITLE_PAT = re.compile(
    r"^(?:news|news\s+in\s+brief|news\s+&\s+views|news\s+and\s+views|blog\s+post)\s*(?:[:\-]|$)",
    re.IGNORECASE,
)

_LITERATURE_REVIEW_PATTERNS = re.compile(
    r"\b(?:systematic\s+literature\s+review|systematic\s+review|scoping\s+review|"
    r"narrative\s+review|umbrella\s+review|literature\s+review|meta-analysis|"
    r"bibliometric\s+analysis|a\s+survey|comprehensive\s+survey|literature\s+survey)\b",
    re.IGNORECASE,
)

_PLACEHOLDER_TITLES = {
    "",
    "untitled",
    "no title",
    "[no title]",
    "no title available",
    "n/a",
    "none",
    "nan",
}


def _normalize_title_for_dedup(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", title.lower())
    return " ".join(cleaned.split())


def _normalize_authors_for_dedup(authors: str) -> str:
    cleaned = re.sub(r"[^a-z\s]", " ", (authors or "").lower())
    tokens = cleaned.split()
    surnames_or_names = [t for t in tokens if len(t) > 1]
    return " ".join(surnames_or_names if surnames_or_names else tokens)


def _titles_match(norm_a: str, norm_b: str, fuzzy_threshold: int) -> bool:
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    if fuzzy_threshold < 100 and abs(len(norm_a) - len(norm_b)) <= max(len(norm_a), len(norm_b)) * 0.2:
        return fuzz.token_sort_ratio(norm_a, norm_b) >= fuzzy_threshold
    return False


def _authors_match(norm_auth_a: str, norm_auth_b: str, fuzzy_threshold: int = 75) -> bool:
    if not norm_auth_a or not norm_auth_b:
        return False
    if norm_auth_a == norm_auth_b:
        return True
    return fuzz.token_set_ratio(norm_auth_a, norm_auth_b) >= fuzzy_threshold


def deduplicate_records(
    records: List[PaperRecord],
    *,
    by_doi: bool = True,
    by_title_and_authors: bool = True,
    by_title_only: bool = False,
    fuzzy_threshold: int = 92,
    fuzzy_authors_threshold: int = 75,
) -> int:
    """Marks duplicate records across sources using DOI and/or (title + authors) matching."""
    seen_dois: set[str] = set()
    seen_entries: List[Tuple[str, str]] = []
    duplicates_count = 0

    for rec in records:
        doi_key = rec.doi.lower().strip() if rec.doi else ""
        norm_title = _normalize_title_for_dedup(rec.title)
        norm_authors = _normalize_authors_for_dedup(rec.authors)

        is_dup = False
        if by_doi and doi_key and doi_key in seen_dois:
            is_dup = True
        elif (by_title_and_authors or by_title_only) and norm_title:
            for existing_title, existing_authors in seen_entries:
                if _titles_match(norm_title, existing_title, fuzzy_threshold):
                    if by_title_only:
                        is_dup = True
                        break
                    if norm_authors and existing_authors:
                        if _authors_match(norm_authors, existing_authors, fuzzy_authors_threshold):
                            is_dup = True
                            break
                    elif not norm_authors and not existing_authors:
                        is_dup = True
                        break

        if is_dup:
            rec.included = False
            rec.status = "duplicate"
            rec.exclusion_reason = "Duplicate records"
            duplicates_count += 1
        else:
            if doi_key:
                seen_dois.add(doi_key)
            if norm_title:
                seen_entries.append((norm_title, norm_authors))

    return duplicates_count


def _check_screening_criteria(rec: PaperRecord, criteria: Dict[str, Any]) -> str:
    """Evaluates PRISMA Screening stage criteria (period, language, access)."""
    open_access_only = bool(criteria.get("open_access_only", False))
    year_min = criteria.get("year_min")
    year_max = criteria.get("year_max")

    allowed_langs_raw = criteria.get("allowed_languages")
    if allowed_langs_raw is not None:
        allowed_langs = [str(l).lower().strip() for l in allowed_langs_raw if str(l).strip()]
    elif criteria.get("english_only", True):
        allowed_langs = ["en"]
    else:
        allowed_langs = []

    if open_access_only and rec.is_open_access is False:
        return "Non-open access"

    # Known year outside [year_min, year_max] -> excluded in Screening.
    # (Records completely missing publication date/year are caught under Insufficient bibliographic information.)
    if (year_min is not None or year_max is not None) and rec.year is not None:
        if year_min is not None and rec.year < int(year_min):
            return "Publications outside specified period"
        if year_max is not None and rec.year > int(year_max):
            return "Publications outside specified period"

    if allowed_langs:
        lang = (rec.language or "en").lower().strip()
        if lang and not any(lang.startswith(al) for al in allowed_langs):
            return "Non-English publications" if allowed_langs == ["en"] else "Excluded language"

    return ""


def _build_searchable_text(rec: PaperRecord, match_fields: List[str], *, lowercase: bool = True) -> str:
    fields = {f.lower().strip() for f in match_fields} if match_fields else {"title", "abstract"}
    parts: List[str] = []
    if "title" in fields:
        parts.append(rec.title)
    if "abstract" in fields:
        parts.append(rec.abstract)
    joined = " ".join(parts)
    return joined.lower() if lowercase else joined


def _count_term_in_text(
    term: str,
    raw_text: str,
    lower_text: str,
    *,
    whole_word: bool = True,
    case_sensitive: bool = False,
) -> int:
    """Counts occurrences of a keyword/phrase in text using whole-word boundaries by default."""
    t = term.strip()
    if not t:
        return 0
    target_text = raw_text if case_sensitive else lower_text
    target_term = t if case_sensitive else t.lower()

    if not whole_word:
        return target_text.count(target_term)

    tokens = [re.escape(tok) for tok in target_term.split()]
    body = r"[\s\-]+".join(tokens)
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])"
    return len(re.findall(pattern, target_text, flags=flags))


def _term_in_text(
    term: str,
    raw_text: str,
    lower_text: str,
    *,
    whole_word: bool = True,
    case_sensitive: bool = False,
) -> bool:
    """Checks if a keyword/phrase appears at least once in text."""
    return (
        _count_term_in_text(
            term,
            raw_text,
            lower_text,
            whole_word=whole_word,
            case_sensitive=case_sensitive,
        )
        > 0
    )


def _group_matches(
    group: Dict[str, Any],
    rec: PaperRecord,
    default_raw: str,
    default_lower: str,
    whole_word: bool,
) -> bool:
    """Evaluates a concept group with optional per-group match_fields and prominence threshold.

    Supported group fields:
    - `any_of`: case-insensitive keywords/phrases
    - `case_sensitive_any_of`: case-sensitive keywords/acronyms (e.g. "EHR", "pet")
    - `match_fields`: optional override (e.g. ["title"] to require a title match)
    - `require_title_or_min_count`: int N — passes only if matched in the title OR >= N total hits
      in the abstract (filters out single throwaway/incidental mentions in abstracts).
    """
    any_terms = [
        str(t).strip()
        for t in (group.get("any_of") or group.get("must_match_any") or [])
        if str(t).strip()
    ]
    cs_terms = [
        str(t).strip()
        for t in (group.get("case_sensitive_any_of") or [])
        if str(t).strip()
    ]
    if not any_terms and not cs_terms:
        return True

    group_fields = group.get("match_fields")
    if group_fields:
        raw_text = _build_searchable_text(rec, group_fields, lowercase=False)
        lower_text = raw_text.lower()
    else:
        raw_text = default_raw
        lower_text = default_lower

    min_prominence = int(group.get("require_title_or_min_count", 0) or 0)
    if min_prominence > 1:
        ti_raw = rec.title or ""
        ti_low = ti_raw.lower()
        in_title = any(
            _term_in_text(t, ti_raw, ti_low, whole_word=whole_word, case_sensitive=False)
            for t in any_terms
        ) or any(
            _term_in_text(t, ti_raw, ti_low, whole_word=whole_word, case_sensitive=True)
            for t in cs_terms
        )
        if in_title:
            return True

        total_hits = sum(
            _count_term_in_text(t, raw_text, lower_text, whole_word=whole_word, case_sensitive=False)
            for t in any_terms
        ) + sum(
            _count_term_in_text(t, raw_text, lower_text, whole_word=whole_word, case_sensitive=True)
            for t in cs_terms
        )
        return total_hits >= min_prominence

    if any(_term_in_text(t, raw_text, lower_text, whole_word=whole_word, case_sensitive=False) for t in any_terms):
        return True
    if any(_term_in_text(t, raw_text, lower_text, whole_word=whole_word, case_sensitive=True) for t in cs_terms):
        return True
    return False


def _is_retracted_record(rec: PaperRecord) -> bool:
    doc_type = (rec.document_type or "").lower().strip()
    if rec.is_retracted or rec.publication_status == "retracted":
        return True
    if doc_type in {"retraction", "retracted", "retracted publication", "retraction of publication"}:
        return True
    if _RETRACTED_TITLE_PAT.search(rec.title.strip()):
        return True
    return False


def _has_insufficient_biblio(rec: PaperRecord, biblio_cfg: Dict[str, Any], eligibility_cfg: Dict[str, Any]) -> bool:
    title_clean = (rec.title or "").strip()
    if len(title_clean) < 4 or title_clean.lower() in _PLACEHOLDER_TITLES:
        return True

    if bool(biblio_cfg.get("require_authors", True)) and not (rec.authors or "").strip():
        return True

    if bool(biblio_cfg.get("require_publication_date", True)):
        if rec.year is None and not (rec.publish_date or "").strip():
            return True

    if bool(biblio_cfg.get("require_doi_or_link", True)):
        if not (rec.doi or "").strip() and not (rec.link or "").strip():
            return True

    if bool(eligibility_cfg.get("require_doi", False)) and not (rec.doi or "").strip():
        return True

    if bool(eligibility_cfg.get("require_abstract", False)) and not (rec.abstract or "").strip():
        return True

    min_words = int(eligibility_cfg.get("min_abstract_words", 0) or 0)
    if min_words > 0 and len((rec.abstract or "").split()) < min_words:
        return True

    return False


def _is_ineligible_pub_type(
    rec: PaperRecord,
    screening_cfg: Dict[str, Any],
    eligibility_cfg: Dict[str, Any],
) -> bool:
    doc_type = (rec.document_type or "article").lower().strip()
    title_clean = (rec.title or "").strip()

    allow_preprints = bool(
        eligibility_cfg.get("allow_preprints", screening_cfg.get("allow_preprints", True))
    )
    if not allow_preprints and (rec.publication_status == "preprint" or "preprint" in doc_type):
        return True

    ineligible_types = {
        str(t).lower().strip()
        for t in (
            eligibility_cfg.get("ineligible_publication_types")
            or screening_cfg.get("excluded_document_types")
            or DEFAULT_INELIGIBLE_DOC_TYPES
        )
        if str(t).strip()
    }
    # Do not treat retractions as publication-type exclusions (they have their own category)
    ineligible_types.discard("retraction")

    if bool(screening_cfg.get("articles_only", True)) or eligibility_cfg.get("ineligible_publication_types") is not None:
        if doc_type in ineligible_types:
            return True

    # Standalone title detection for editorials/opinions, news/blogs, and corrections/errata
    if bool(eligibility_cfg.get("exclude_editorials_and_opinions", True)):
        if _EDITORIAL_OPINION_TITLE_PAT.search(title_clean):
            return True
    if bool(eligibility_cfg.get("exclude_news_and_blogs", True)):
        if _NEWS_BLOG_TITLE_PAT.search(title_clean):
            return True
    if bool(eligibility_cfg.get("exclude_corrections_and_errata", True)):
        if _CORRECTION_ERRATUM_TITLE_PAT.search(title_clean):
            return True

    # Reviews are INCLUDED by default per protocol unless explicitly toggled off
    if bool(eligibility_cfg.get("exclude_literature_reviews", False)):
        if doc_type == "review" or _LITERATURE_REVIEW_PATTERNS.search(title_clean):
            return True

    return False


def _check_eligibility_criteria(
    rec: PaperRecord,
    screening_cfg: Dict[str, Any],
    eligibility_cfg: Dict[str, Any],
) -> str:
    """Evaluates PRISMA Eligibility criteria and maps exclusions to canonical PRISMA categories."""
    # 1. Retracted publications
    if bool(eligibility_cfg.get("exclude_retracted", True)) and _is_retracted_record(rec):
        rec.is_retracted = True
        rec.publication_status = "retracted"
        return CAT_RETRACTED

    # 2. Insufficient bibliographic information
    biblio_cfg = eligibility_cfg.get("bibliographic_requirements") or {}
    if _has_insufficient_biblio(rec, biblio_cfg, eligibility_cfg):
        return CAT_INSUFFICIENT_BIBLIO

    # 3. Ineligible publication type (editorials/opinions, news/blogs, corrections/errata, etc.)
    if _is_ineligible_pub_type(rec, screening_cfg, eligibility_cfg):
        return CAT_INELIGIBLE_PUB_TYPE

    match_fields = eligibility_cfg.get("keyword_match_fields") or ["title", "abstract"]
    raw_text = _build_searchable_text(rec, match_fields, lowercase=False)
    text = raw_text.lower()

    # 4. Ineligible study design (if applicable)
    design_cfg = eligibility_cfg.get("ineligible_study_designs") or {}
    if isinstance(design_cfg, list):
        design_terms = [str(k).strip() for k in design_cfg if str(k).strip()]
    elif isinstance(design_cfg, dict):
        design_terms = [str(k).strip() for k in (design_cfg.get("excluded_keywords") or []) if str(k).strip()]
    else:
        design_terms = []
    if design_terms and any(_term_in_text(term, raw_text, text, whole_word=True) for term in design_terms):
        return CAT_INELIGIBLE_DESIGN

    # 5. Irrelevant research topic (publications unrelated to the research question)
    topic_cfg = eligibility_cfg.get("topic_relevance") or eligibility_cfg.get("inclusion_keywords") or {}
    if isinstance(topic_cfg, dict):
        whole_word = bool(topic_cfg.get("whole_word_match", True))
        topic_fields = topic_cfg.get("match_fields") or match_fields
        topic_raw = _build_searchable_text(rec, topic_fields, lowercase=False)
        topic_text = topic_raw.lower()

        irrelevant_kws = [
            str(k).strip()
            for k in (topic_cfg.get("irrelevant_keywords") or [])
            if str(k).strip()
        ]
        if irrelevant_kws and any(_term_in_text(kw, topic_raw, topic_text, whole_word=whole_word) for kw in irrelevant_kws):
            return CAT_IRRELEVANT_TOPIC

        must_all = [str(k).strip() for k in (topic_cfg.get("must_contain_all") or []) if str(k).strip()]
        if any(not _term_in_text(kw, topic_raw, topic_text, whole_word=whole_word) for kw in must_all):
            return CAT_IRRELEVANT_TOPIC

        must_any = [str(k).strip() for k in (topic_cfg.get("must_contain_any") or []) if str(k).strip()]
        if must_any and not any(_term_in_text(kw, topic_raw, topic_text, whole_word=whole_word) for kw in must_any):
            return CAT_IRRELEVANT_TOPIC

        groups = topic_cfg.get("required_concept_groups") or topic_cfg.get("concept_groups") or []
        for group in groups:
            if not _group_matches(group, rec, topic_raw, topic_text, whole_word):
                return CAT_IRRELEVANT_TOPIC

        # Optional OR-of-AND topic combinations (`any_of_combinations`):
        # if non-empty, the paper must satisfy ALL groups inside at least ONE combination.
        combinations = topic_cfg.get("any_of_combinations") or []
        if combinations:
            combo_matched = False
            for combo in combinations:
                combo_groups = combo.get("groups", []) if isinstance(combo, dict) else combo
                if combo_groups and all(
                    _group_matches(g, rec, topic_raw, topic_text, whole_word) for g in combo_groups
                ):
                    combo_matched = True
                    break
            if not combo_matched:
                return CAT_IRRELEVANT_TOPIC

    excl_rules = eligibility_cfg.get("exclusion_keywords") or []
    for item in excl_rules:
        if isinstance(item, str) and item.strip():
            if _term_in_text(item.strip(), raw_text, text, whole_word=True):
                return CAT_IRRELEVANT_TOPIC
        elif isinstance(item, dict):
            reason = item.get("category") or item.get("reason") or CAT_IRRELEVANT_TOPIC
            bad_terms = [
                str(t).strip()
                for t in (item.get("any_of") or item.get("keywords") or [])
                if str(t).strip()
            ]
            if bad_terms and any(_term_in_text(t, raw_text, text, whole_word=True) for t in bad_terms):
                return reason

    return ""


def run_prisma_screening(
    records: List[PaperRecord],
    source_counts: Dict[str, int],
    screening_cfg: Dict[str, Any],
    eligibility_cfg: Dict[str, Any],
    dedup_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[List[PaperRecord], PrismaStats]:
    """Runs the complete PRISMA pipeline (Deduplication -> Screening -> Eligibility -> Included)."""
    stats = PrismaStats(
        source_counts=dict(source_counts),
        total_identified=len(records),
    )

    d_cfg = dedup_cfg or {}
    by_doi = bool(d_cfg.get("by_doi", True))
    by_title_and_authors = bool(d_cfg.get("by_title_and_authors", True))
    by_title_only = bool(d_cfg.get("by_title_only", False))
    fuzzy_threshold = int(
        d_cfg.get("fuzzy_title_threshold", screening_cfg.get("fuzzy_title_dedup_threshold", 92))
    )
    fuzzy_authors_threshold = int(d_cfg.get("fuzzy_authors_threshold", 75))
    stats.duplicates_removed = deduplicate_records(
        records,
        by_doi=by_doi,
        by_title_and_authors=by_title_and_authors,
        by_title_only=by_title_only,
        fuzzy_threshold=fuzzy_threshold,
        fuzzy_authors_threshold=fuzzy_authors_threshold,
    )

    non_duplicates = [r for r in records if r.status != "duplicate"]
    stats.records_screened = len(non_duplicates)

    # Seed active Screening criteria in canonical order
    screening_reasons: Dict[str, int] = {}
    if screening_cfg.get("year_min") is not None or screening_cfg.get("year_max") is not None:
        screening_reasons["Publications outside specified period"] = 0
    if screening_cfg.get("allowed_languages", ["en"]):
        screening_reasons["Non-English publications"] = 0
    if screening_cfg.get("open_access_only", False):
        screening_reasons["Non-open access"] = 0

    eligible_candidates: List[PaperRecord] = []
    for rec in non_duplicates:
        reason = _check_screening_criteria(rec, screening_cfg)
        if reason:
            rec.included = False
            rec.status = "excluded_screening"
            rec.exclusion_reason = reason
            screening_reasons[reason] = screening_reasons.get(reason, 0) + 1
            stats.screening_excluded_total += 1
        else:
            eligible_candidates.append(rec)

    stats.screening_excluded_reasons = screening_reasons
    stats.fulltext_assessed = len(eligible_candidates)

    # Seed canonical PRISMA Eligibility exclusion categories in exact protocol order
    eligibility_reasons: Dict[str, int] = {
        CAT_IRRELEVANT_TOPIC: 0,
        CAT_INELIGIBLE_PUB_TYPE: 0,
        CAT_RETRACTED: 0,
        CAT_INSUFFICIENT_BIBLIO: 0,
    }
    design_cfg = eligibility_cfg.get("ineligible_study_designs")
    design_configured = bool(
        (isinstance(design_cfg, list) and any(str(x).strip() for x in design_cfg))
        or (isinstance(design_cfg, dict) and any(str(x).strip() for x in (design_cfg.get("excluded_keywords") or [])))
    )
    if design_configured:
        eligibility_reasons[CAT_INELIGIBLE_DESIGN] = 0

    included: List[PaperRecord] = []
    for rec in eligible_candidates:
        reason = _check_eligibility_criteria(rec, screening_cfg, eligibility_cfg)
        if reason:
            rec.included = False
            rec.status = "excluded_eligibility"
            rec.exclusion_reason = reason
            eligibility_reasons[reason] = eligibility_reasons.get(reason, 0) + 1
            stats.eligibility_excluded_total += 1
        else:
            rec.included = True
            rec.status = "included"
            rec.exclusion_reason = ""
            included.append(rec)

    stats.eligibility_excluded_reasons = eligibility_reasons
    stats.studies_included = len(included)
    return included, stats


def records_to_dataframes(
    all_records: List[PaperRecord],
    included_records: List[PaperRecord],
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Converts all collected papers and included papers into pandas DataFrames."""
    all_cols = [
        "included",
        "status",
        "exclusion_reason",
        "source",
        "title",
        "authors",
        "abstract",
        "date of publish",
        "year",
        "publication_status",
        "document_type",
        "is_retracted",
        "is_open_access",
        "language",
        "doi",
        "link",
        "query_used",
    ]
    all_df = pd.DataFrame([r.to_full_result_row() for r in all_records], columns=all_cols)

    included_cols = [
        "title",
        "authors",
        "abstract",
        "date of publish",
        "publication_status",
        "doi",
        "link",
    ]
    included_df = pd.DataFrame([r.to_included_row() for r in included_records], columns=included_cols)
    return all_df, included_df


def query_to_folder_name(search_query: str, custom_folder: str = "", max_len: int = 80) -> str:
    """Converts a search query into a clean, Windows-safe folder slug under output/."""
    if custom_folder and custom_folder.strip():
        safe = re.sub(r'[<>:"/\\|?*]+', "-", custom_folder.strip())
        safe = re.sub(r"\s+", "-", safe).strip(" .-")
        if safe:
            return safe[:max_len]

    slug = re.sub(r"[^a-z0-9]+", "-", (search_query or "query").lower()).strip("-")
    if not slug:
        slug = "query"
    if len(slug) > max_len:
        short_hash = hashlib.sha1(search_query.encode("utf-8")).hexdigest()[:6]
        trimmed = slug[: max_len - 7].rsplit("-", 1)[0] or slug[: max_len - 7]
        slug = f"{trimmed.rstrip('-')}-{short_hash}"
    return slug


def export_results(
    all_records: List[PaperRecord],
    included_records: List[PaperRecord],
    stats: PrismaStats,
    search_query: str,
    output_cfg: Dict[str, Any],
    base_dir: Path,
    additional_queries: Optional[List[str]] = None,
) -> Dict[str, Path]:
    """Writes per-paper full results CSV, included studies CSV, and PRISMA JSON summary to output/<search-query>/."""
    root_out_dir = base_dir / str(output_cfg.get("directory", "output"))
    query_folder = query_to_folder_name(
        search_query,
        custom_folder=str(output_cfg.get("query_folder", "")),
    )
    out_dir = root_out_dir / query_folder
    out_dir.mkdir(parents=True, exist_ok=True)

    all_csv_name = str(output_cfg.get("all_papers_csv", output_cfg.get("audit_csv", "all_papers_results.csv")))
    included_csv_name = str(output_cfg.get("included_csv", "included_studies.csv"))
    summary_json_name = str(output_cfg.get("summary_json", "prisma_summary.json"))

    all_csv_path = out_dir / all_csv_name
    included_csv_path = out_dir / included_csv_name
    summary_json_path = out_dir / summary_json_name

    all_df, included_df = records_to_dataframes(all_records, included_records)
    all_df.to_csv(all_csv_path, index=False, encoding="utf-8-sig")
    included_df.to_csv(included_csv_path, index=False, encoding="utf-8-sig")

    summary_payload = {
        "search_query": search_query,
        "additional_queries": additional_queries or [],
        "prisma": stats.to_dict(),
    }
    with summary_json_path.open("w", encoding="utf-8") as f:
        json.dump(summary_payload, f, indent=2, ensure_ascii=False)

    return {
        "all_papers_csv": all_csv_path,
        "included_csv": included_csv_path,
        "summary_json": summary_json_path,
        "output_dir": out_dir,
    }
