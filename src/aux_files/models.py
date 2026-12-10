"""Data models for the PRISMA systematic review pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class PaperRecord:
    """Standardized representation of a scholarly record and its screening result."""

    title: str
    authors: str = ""
    abstract: str = ""
    publish_date: str = ""
    year: Optional[int] = None
    doi: str = ""
    link: str = ""
    source: str = ""
    source_display: str = ""
    query_used: str = ""
    is_open_access: Optional[bool] = None
    document_type: str = "article"
    publication_status: str = "published"  # published | preprint | retracted
    is_retracted: bool = False
    language: str = "en"
    # Per-paper PRISMA result fields
    included: bool = False
    status: str = "identified"  # identified | duplicate | excluded_screening | excluded_eligibility | included
    exclusion_reason: str = ""

    def to_included_row(self) -> Dict[str, str]:
        """Columns for the filtered included studies CSV (with publication_status recorded)."""
        return {
            "title": self.title,
            "authors": self.authors,
            "abstract": self.abstract,
            "date of publish": self.publish_date,
            "publication_status": self.publication_status,
            "doi": self.doi,
            "link": self.link,
        }

    def to_full_result_row(self) -> Dict[str, Any]:
        """Complete result row for every collected paper (included, duplicate, or excluded)."""
        return {
            "included": self.included,
            "status": self.status,
            "exclusion_reason": self.exclusion_reason,
            "source": self.source_display or self.source,
            "title": self.title,
            "authors": self.authors,
            "abstract": self.abstract,
            "date of publish": self.publish_date,
            "year": self.year if self.year is not None else "",
            "publication_status": self.publication_status,
            "document_type": self.document_type,
            "is_retracted": self.is_retracted,
            "is_open_access": self.is_open_access,
            "language": self.language,
            "doi": self.doi,
            "link": self.link,
            "query_used": self.query_used,
        }


@dataclass
class PrismaStats:
    """Tracks record counts at each PRISMA stage to render the flow diagram."""

    source_counts: Dict[str, int] = field(default_factory=dict)
    total_identified: int = 0
    duplicates_removed: int = 0
    records_screened: int = 0
    screening_excluded_total: int = 0
    screening_excluded_reasons: Dict[str, int] = field(default_factory=dict)
    fulltext_assessed: int = 0
    eligibility_excluded_total: int = 0
    eligibility_excluded_reasons: Dict[str, int] = field(default_factory=dict)
    studies_included: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewConfig:
    """Structured wrapper around config.json."""

    raw: Dict[str, Any]

    @property
    def search_query(self) -> str:
        return str(self.raw.get("search_query", "")).strip()

    @property
    def additional_queries(self) -> List[str]:
        return [str(q).strip() for q in (self.raw.get("additional_queries") or []) if str(q).strip()]

    @property
    def sources_config(self) -> Dict[str, Any]:
        return self.raw.get("sources", {})

    @property
    def deduplication_config(self) -> Dict[str, Any]:
        return self.raw.get("deduplication", {})

    @property
    def screening_criteria(self) -> Dict[str, Any]:
        return self.raw.get("screening_criteria", {})

    @property
    def eligibility_criteria(self) -> Dict[str, Any]:
        return self.raw.get("eligibility_criteria", {})

    @property
    def output_config(self) -> Dict[str, Any]:
        return self.raw.get("output", {})
