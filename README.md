# Automated Systematic Literature Review (PRISMA)

An end-to-end Python package, CLI, and Jupyter Notebook pipeline to automate systematic literature reviews using custom **Boolean search queries** and the **PRISMA methodology**.

---

## Supported Sites & Databases

Enable or disable any combination of the 9 supported scholarly sources under `sources.enabled` in `src/config/config.json`:

| Config Key | Source / Site | Access Method & Fallback | API Key Required? |
| :--- | :--- | :--- | :--- |
| `"pubmed"` | **PubMed** (NCBI) | Official NCBI E-utilities (`Bio.Entrez`) | Optional (`NCBI_API_KEY` boosts rate limit) |
| `"ieee_xplore"` | **IEEE Xplore** | Native IEEE Xplore REST API -> OpenAlex / Crossref (`10.1109`) fallback | Optional (`IEEE_API_KEY` for native API) |
| `"sciencedirect"` | **ScienceDirect** (Elsevier) | Native Elsevier REST API -> OpenAlex / Crossref (`10.1016`) fallback | Optional (`ELSEVIER_API_KEY` + university IP/token) |
| `"biorxiv"` | **bioRxiv** | Europe PMC Preprint REST API -> OpenAlex bioRxiv repository fallback | No |
| `"mdpi"` | **MDPI** | OpenAlex MDPI Publisher Index -> Crossref (`10.3390`) fallback | No |
| `"researchgate"` | **ResearchGate** | Local `.ris` / `.bib` / `.csv` export import + Semantic Scholar / OpenAlex fallback | No (supports browser file exports) |
| `"jmir"` | **JMIR Publications** | OpenAlex JMIR Publisher Index -> Crossref (`10.2196`) fallback | No |
| `"frontiers"` | **Frontiers** | OpenAlex Frontiers Media Index -> Crossref (`10.3389`) fallback | No |
| `"bmj"` | **BMJ** | OpenAlex BMJ Publisher Index -> Crossref (`10.1136`) fallback | No |

---

## Features

1. **Private, Git-Ignored Configuration (`src/config/config.json`)**
   - Your active `src/config/config.json` is ignored by Git so your research queries and topic filters remain private. A tracked template is provided at `src/config/config.example.json`.
2. **Configurable Inclusion & Exclusion Criteria (`src/aux_files/screening.py`)**
   - **Deduplication**: By normalized DOI (`by_doi`) and combined fuzzy title + author matching (`by_title_and_authors`).
   - **Screening Stage (`Records excluded`)**:
     - `Publications outside specified period` (`year_min` – `year_max`)
     - `Non-English publications` (`allowed_languages`)
     - Optional open-access filter (`open_access_only`)
   - **Eligibility Stage (`Full-text articles excluded`)**:
     - `Irrelevant research topic` (whole-word matching, case-sensitive acronym support, title-anchoring `match_fields: ["title"]`, prominence threshold `require_title_or_min_count`, OR-of-AND `any_of_combinations`, and `irrelevant_keywords`)
     - `Ineligible publication type` (editorials & opinion pieces, news & blog posts, standalone corrections & errata)
     - `Retracted publications` (API retraction flags + `[Retracted]` / `Retraction:` / `Withdrawn:` notices)
     - `Insufficient bibliographic information` (identifiable title, authors, publication date, DOI/link, optional abstract length)
     - `Ineligible study design` *(automatically displayed on the PRISMA diagram when configured)*
3. **Query-Organized Outputs & PRISMA Flow Diagram (`output/<search-query>/`)**
   - `output/<search-query>/all_papers_results.csv`: Result of **every collected paper** (`included`, `status`, `exclusion_reason`, `source`, `title`, `authors`, `abstract`, `date of publish`, `year`, `publication_status`, `document_type`, `is_retracted`, `is_open_access`, `language`, `doi`, `link`, `query_used`).
   - `output/<search-query>/included_studies.csv`: Filtered CSV of included papers (`title`, `authors`, `abstract`, `date of publish`, `publication_status`, `doi`, `link`).
   - `output/<search-query>/prisma_flow_diagram.png`: Publication-ready 4-stage PRISMA flow diagram (`Identification`, `Screening`, `Eligibility`, `Included`).
   - `output/<search-query>/prisma_summary.json`: Saved PRISMA stage counts and search query metadata.

---

## Setup & Usage

### 1. Install Dependencies
```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Create Your Private `config.json`
Copy the example configuration template to `src/config/config.json` (which is listed in `.gitignore`):
```powershell
Copy-Item src\config\config.example.json src\config\config.json
```

Edit `src/config/config.json` to configure your review:
- **`search_query` & `additional_queries`**: Main Boolean search string (and optional extra queries) sent to all enabled crawlers.
- **`sources`**: Choose enabled sites (`enabled`), `max_results_per_source`, API fallback behavior, and optional `researchgate_import_files` (`.ris`, `.bib`, `.csv`).
- **`screening_criteria`**: Set `year_min`, `year_max`, `allowed_languages` (e.g., `["en"]`), and `open_access_only`.
- **`eligibility_criteria`**:
  - Toggle `exclude_retracted`, `allow_preprints`, `exclude_literature_reviews`, `require_abstract`, and `min_abstract_words`.
  - Under **`topic_relevance`**, define concept combinations (`any_of_combinations` or `required_concept_groups`) and negative filters (`irrelevant_keywords`). Use `"match_fields": ["title"]` to require a concept in the title, `"require_title_or_min_count": 2` to ignore single passing mentions in abstracts, and `"case_sensitive_any_of"` for uppercase/lowercase-sensitive acronyms.

### 3. Configure API Keys (Optional)
Copy `.env.example` to `.env` (also git-ignored):
```powershell
Copy-Item .env.example .env
```

| Variable | Source / Purpose | Where to Obtain |
| :--- | :--- | :--- |
| `CONTACT_EMAIL` | OpenAlex, Crossref & NCBI Polite Pool | Your university email (free, no signup required). |
| `NCBI_API_KEY` | **PubMed** (Optional) | https://www.ncbi.nlm.nih.gov/account/settings/ (boosts rate limit from 3 to 10 req/sec). |
| `IEEE_API_KEY` | **IEEE Xplore** Native API | https://developer.ieee.org/ (falls back to OpenAlex/Crossref if unset). |
| `ELSEVIER_API_KEY` | **ScienceDirect** Native API | https://dev.elsevier.com/ (falls back to OpenAlex/Crossref if off-campus `401` or unset). |

### 4. Run via CLI or Jupyter Notebook

**Command Line (`python -m src`):**
```powershell
# Run the full pipeline using src/config/config.json
.\venv\Scripts\python.exe -m src run

# Override the search query or max results per source from the terminal
.\venv\Scripts\python.exe -m src run --query "(\"machine learning\") AND (FHIR OR EHR)" --max-results 100

# Re-render the PRISMA diagram from saved counts without re-crawling
.\venv\Scripts\python.exe -m src replot

# Check configured API keys and fallback status
.\venv\Scripts\python.exe -m src check-keys
```

**Jupyter Notebook:**
Open `src/main.ipynb` using the `venv` kernel and run the cells sequentially to crawl, screen, render the PRISMA diagram inline, and inspect `all_papers_df` and `included_df`.
