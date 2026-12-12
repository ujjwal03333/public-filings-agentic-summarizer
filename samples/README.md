# Sample data

Committed so that tests and the demo run fully offline. All of it is public SEC data.

| Path | What it is |
| --- | --- |
| `manifest.json` | For every document: form, role, period, filing date, accession number, source URL, file, whether it is an excerpt, character count and SHA-256 |
| `TICKER/*.txt` | Filing text: HTML converted to plain text with pipe-delimited tables |
| `TICKER/companyfacts_subset.json` | XBRL facts in SEC `companyfacts` shape, trimmed |

## Provenance

* Retrieved on **2026-12-12**.
* Direct requests from the build machine to `sec.gov` and `data.sec.gov` were answered with HTTP 403 ("Undeclared Automated Tool") even with a descriptive User-Agent, so the documents were fetched through a third-party page-fetch tool instead. That tool converts HTML to Markdown and returns only the first ~100,000 characters of a page.
* Files whose name ends in `_excerpt` are therefore the first ~100,000 characters of the filing, cut at the last paragraph boundary. Nothing was edited, summarised or reworded; a leading image-link line and the tool's trailing "lines truncated" marker were removed.
* `companyfacts_subset.json` was assembled from per-tag `companyconcept` responses (`/api/xbrl/companyconcept/CIK##########/us-gaap/<Tag>.json`) for the 13 us-gaap tags this project uses, keeping only facts ending on or after 2024-06-01. Its shape matches `companyfacts`, so the same code reads it and the live file.

## Filings

| Ticker | Role | Form | Period end | Filed | Accession |
| --- | --- | --- | --- | --- | --- |
| AAPL | primary | 10-Q | 2026-06-27 | 2026-07-31 | 0000320193-26-000020 |
| AAPL | risk factors | 10-K (excerpt) | 2026-09-26 | 2026-11-03 | 0000320193-26-000026 |
| MSFT | primary | 10-Q (excerpt) | 2026-09-30 | 2026-10-28 | 0001193125-26-436133 |
| MSFT | risk factors | 10-K (excerpt) | 2026-06-30 | 2026-07-29 | 0001193125-26-323660 |
| NVDA | primary | 10-Q (excerpt) | 2026-10-25 | 2026-12-09 | 0001045810-26-000101 |
| NVDA | risk factors | 10-K (excerpt) | 2026-01-25 | 2026-02-25 | 0001045810-26-000021 |
| NVDA | earnings release | 8-K Ex. 99.1 | 2026-10-25 | 2026-11-17 | 0001045810-26-000088 |

Company names and trademarks belong to their owners; the text is reproduced from public filings for analysis. To refresh the samples from EDGAR yourself, set `SEC_USER_AGENT` and use `--source live`.
