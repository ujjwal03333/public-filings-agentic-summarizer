# Study guide

A plain-words walkthrough of this project, so you can explain it without notes. Read it next to the code; every section names the file.

## 1. The one-minute version

> "It's a small agent that reads SEC filings. It finds the sections, pulls out revenue, margins and debt, and then checks every number against the XBRL data the company filed with the SEC. If a number doesn't match, it says so instead of quietly using it. It ranks the risk factors, pulls out guidance, and writes a one-page brief. The writing step only gets verified facts, and by default it is a template, so the whole thing runs offline and gives the same output every time."

## 2. Words you need

| Term | Plain meaning |
| --- | --- |
| **10-K** | Annual report. Long. Has Risk Factors and audited statements. |
| **10-Q** | Quarterly report. Shorter, unaudited. This project takes its numbers from the latest one. |
| **8-K** | A "something happened" filing. Earnings press releases are attached as Exhibit 99.1. |
| **MD&A** | Management's Discussion and Analysis: management explains the quarter in words and tables. |
| **XBRL** | Machine-readable tags on every number in a filing ("this number is Revenue, for 27 Mar to 27 Jun 2026"). The SEC serves them as JSON. |
| **companyfacts** | The SEC JSON with every XBRL fact a company has filed. The cross-check reads it. |
| **CIK** | The SEC's company ID, for example 0000320193 for Apple. |
| **Accession number** | The ID of one filing, for example 0000320193-26-000020. |
| **Guidance / outlook** | What management says it expects next. |
| **GAAP** | The standard accounting rules. Many companies also publish "non-GAAP" numbers. |
| **pp** | Percentage points: 32.6% minus 30.0% is +2.6 pp. |

## 3. Follow one number from filing to brief

Apple's revenue for the quarter ended 2026-06-27:

1. **Load.** `SampleSource` reads `samples/AAPL/10-Q_2026-06-27.txt` (`sources/samples.py`).
2. **Find the table.** `metrics.py` walks the pipe tables and picks the first one that has revenue, operating income, net income **and** a per-share row. It does not look at headings.
3. **Pick the column.** The header says "Three Months Ended | Nine Months Ended" with dates. The agent chooses the shortest duration with the latest date (the quarter), and the same duration a year earlier for the comparison.
4. **Read the row.** "Total net sales | 109,417 | 94,036 | ..." gives 109,417 and 94,036. The caption "(In millions...)" gives the scale, so the values become 109.417 billion and 94.036 billion.
5. **Look up XBRL.** `xbrl.py` tries the revenue tags in order. `Revenues` has nothing for this period, so it falls through to `RevenueFromContractWithCustomerExcludingAssessedTax`, finds the fact that starts 2026-03-29 and ends 2026-06-27, and gets 109,417,000,000.
6. **Compare.** `crosscheck.py` allows half a printed unit of difference. Equal, so the check is `match`. The prior-year figure is checked the same way.
7. **Check the words too.** The MD&A table says "Total net sales ... 16%". XBRL gives (109,417 - 94,036) / 94,036 = 16.4%. 16.4 rounds to 16, so that check is also `match`.
8. **Write.** `factsheet.py` formats it as "$109.4B, +16.4%, verified". The writer can only use that string.

## 4. The pieces, in the order you would explain them

* **`agent.py`**: `PLAN` is a tuple of `Step(id, tool, goal, needs)`. `Agent.run` loops over it. If a step raises, the exception is caught, the step is marked `failed`, and every step that needs it is marked `skipped`. The trace is always written.
* **`sections.py`**: three finders (Risk Factors, MD&A, Outlook). Each has a fallback because real filings are messy. Microsoft's text has no MD&A heading at all; the finder falls back to the sentence "The following Management's Discussion and Analysis...".
* **`crosscheck.py`**: three kinds of check (statement figure vs XBRL, stated percentage vs XBRL, stated dollar amount vs XBRL) and three outcomes (`match`, `mismatch`, `unverified`). Missing data is never counted as a match.
* **`risks.py`**: splits the risk section into headline + body, then scores each. See the formula in the README. The output keeps the *reasons*.
* **`guidance.py`**: one regex layer for explicit numeric guidance, one scoring layer for qualitative sentences, and a blacklist for accounting-standard notes and legal boilerplate.
* **`brief.py`**: the mock writer, the optional LLM writer, and `ground_check`, which pulls every number out of the LLM's text and verifies it exists in the fact sheet.
* **`sources/edgar.py`**: the live client. Required User-Agent, rate limiter, back-off on 429/503. Tested with a fake session.

## 5. Likely interview questions

**1. Walk me through the architecture.**
A fixed plan of 13 typed steps: load, locate sections, extract metrics, index XBRL, extract claims, cross-check, rank risks, extract guidance, find movers, quality gate, write, chart, save. Each step reads from and writes to a shared `RunState`, and each produces one trace event.

**2. Is this really an "agent"? There's no LLM deciding what to do.**
Fair question. It is an agentic *workflow*: planned steps, tools, checks that can change the outcome (a mismatch lowers the quality gate and changes the brief), fallbacks (tag fallback, heading fallback, LLM-to-mock fallback) and a trace. The control flow is fixed on purpose. If the plan needed to change at runtime I would let a model choose tools, but I would keep the same checks around it.

**3. Why compare with XBRL?**
Scraping text is error-prone: wrong column, wrong period, wrong units. XBRL is what the company itself tagged. If the two agree, I am much more confident. If they disagree, I surface it.

**4. What happens on a mismatch?**
The step reports `mismatch`, the quality gate drops to `low`, the snapshot row shows MISMATCH, the verification block quotes both numbers and the percentage difference, and the bottom line tells the reader to treat the figure as unverified. `make demo-tamper` shows it with an altered input; `test_a_tampered_revenue_figure_is_flagged_not_hidden` tests it.

**5. All your real checks matched. How do I know the check can fail?**
Because I made it fail on purpose: the tamper test and the demo change one figure and the check fires. In the committed real runs, 55 of 55 matched, and I say so rather than staging a failure.

**6. Where does the GenAI come in, and how do you keep it honest?**
At the very end. The writer gets a fact sheet with pre-formatted verified numbers. An LLM draft is accepted only if every number in it exists in the fact sheet and all required sections are present; otherwise the agent falls back to the deterministic template and records why. The committed outputs were all written by the template, and the briefs say "MOCK".

**7. Why is the default writer a template?**
Reproducibility and zero setup: tests, CI and the demo are deterministic and need no keys. The LLM adapter is behind a small interface (`complete(system, user)`), so swapping it in is a flag.

**8. How do you find the right table when filings differ?**
By content. An income statement is the first table that has revenue, operating income, net income and a per-share row. A balance sheet has "Total assets" and "Total liabilities". NVIDIA's balance sheet had no "(In millions)" caption in the text, so units are inherited from the income statement in the same filing.

**9. How does the risk ranking work, and can you defend it?**
It is a weighted sum of visible signals: "material adverse" language, severity words, evidence the risk is already happening, quantified exposure, a category prior, whether the MD&A repeats the topic, and position. I can defend that it is *explainable and deterministic*. I cannot claim it is *accurate*; there is no labelled data behind the weights. That is listed as a limitation and as the first next step.

**10. What are the weakest parts?**
Heuristic extraction tuned to three companies' layouts; five of seven sample documents are excerpts; the live EDGAR path and the LLM adapters were never run against the real services (only mocks).

**11. How do you respect EDGAR's rules?**
A descriptive User-Agent with a contact address is mandatory (there is deliberately no default), requests are spaced to 5 per second against a limit of 10, and 429/503 responses back off, honouring Retry-After.

**12. Why did Apple's revenue lookup need a fallback?**
Companies choose different XBRL tags for revenue. Apple's `Revenues` tag has no fact for this period; it uses `RevenueFromContractWithCustomerExcludingAssessedTax`. The lookup walks a candidate list and logs which tag matched.

**13. How is a "stated percentage" verified?**
I recompute year-over-year growth from XBRL's current and prior-year facts and require it to round to the stated number (within 0.5 points). Apple states 16%; XBRL gives 16.4%.

**14. How would you scale or extend it?**
Cache EDGAR responses; parse inline XBRL so statements come from tagged facts instead of text tables; add a labelled set of risk headlines to evaluate the ranker; add a year-over-year and multi-quarter view; add a second source for guidance (earnings-call transcripts).

**15. How did you test it without network access?**
Real filings are committed as samples, so tests use the same inputs as the demo. The EDGAR client is tested with a fake HTTP session (retries, rate limiting, UA validation), the LLM path with fake clients. One test regenerates every brief and compares it with `reports/`, so the documented results cannot go stale.

**16. Was AI used to build this?**
Yes, an AI coding assistant drafted much of the code, tests and docs. The honest way to present it: you understand the design (this guide), you can run and change it, and the numbers in the docs come from real runs. Read the code before the interview.

## 6. Things to be able to say honestly

* "The sample text came through a fetch tool because direct requests to sec.gov were blocked from the build machine; most files are first-100k-character excerpts."
* "All 55 cross-checks matched on real data; the mismatch demo uses a deliberately altered input."
* "The brief is written by a template by default. The LLM path exists and is guarded, but I have not run it against a real model yet."
* "It is not investment advice."

## 7. Try this

1. `python -m filings_agent brief NVDA --print-trace --quiet` and read the 13 trace lines.
2. `make demo-tamper`, then open `reports/demo_tampered/AAPL_brief.md`.
3. In `tests/test_crosscheck.py`, change the tampered number and see which assertion fails.
4. Edit a weight in `risks.py` and watch `test_committed_sample_reports_match_a_fresh_run` tell you the committed reports are now stale (then run `make samples`).
