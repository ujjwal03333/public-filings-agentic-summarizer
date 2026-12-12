"""Live source: SEC EDGAR.

Rules of the road for EDGAR (https://www.sec.gov/os/webmaster-faq#developers):
* every request must carry a descriptive User-Agent with a contact address
* stay under 10 requests per second (this client defaults to 5)
* back off on HTTP 429 / 503

The User-Agent comes from the SEC_USER_AGENT environment variable. There is
deliberately no default: shipping a made-up identity would be misleading.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from filings_agent.models import Bundle, Document
from filings_agent.text import html_to_text

SEC_WWW = "https://www.sec.gov"
SEC_DATA = "https://data.sec.gov"
_UA_PATTERN = re.compile(r"^.+\s\S+@\S+\.\S+$")


class ConfigError(RuntimeError):
    """Missing or invalid configuration (for example no User-Agent)."""


def validate_user_agent(user_agent: str | None) -> str:
    """SEC asks for 'Company/Person Name contact@domain'. Reject empty and placeholder values."""
    ua = (user_agent or "").strip()
    if not ua:
        raise ConfigError(
            "SEC_USER_AGENT is not set. EDGAR requires a descriptive User-Agent, e.g. "
            "SEC_USER_AGENT='Jane Doe jane.doe@yourdomain.com'"
        )
    if not _UA_PATTERN.match(ua) or re.search(r"@(example|yourdomain|domain)\.", ua, re.I):
        raise ConfigError(f"SEC_USER_AGENT looks like a placeholder or lacks a contact email: {ua!r}")
    return ua


class RateLimiter:
    """Enforces a minimum interval between requests. Clock and sleep are injectable for tests."""

    def __init__(
        self,
        min_interval: float = 0.2,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval, self._clock, self._sleep = min_interval, clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None:
            gap = self.min_interval - (now - self._last)
            if gap > 0:
                self._sleep(gap)
                now = self._clock()
        self._last = now


@dataclass(frozen=True)
class FilingRef:
    form: str
    filed: str
    period: str
    accession: str
    primary_document: str
    items: str  # 8-K item numbers, e.g. "2.02,9.01"


class EdgarClient:
    def __init__(
        self,
        user_agent: str | None,
        session: requests.Session | None = None,
        limiter: RateLimiter | None = None,
        max_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.user_agent = validate_user_agent(user_agent)
        self.session = session or requests.Session()
        self.limiter = limiter or RateLimiter()
        self.max_retries = max_retries
        self._sleep = sleep

    # -- transport ---------------------------------------------------------
    def _get(self, url: str) -> requests.Response:
        headers = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            resp = self.session.get(url, headers=headers, timeout=30)
            if resp.status_code in (429, 503) and attempt < self.max_retries:
                retry_after = resp.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else 2.0 * (2**attempt)
                self._sleep(delay)
                continue
            resp.raise_for_status()
            return resp
        raise RuntimeError("unreachable")  # pragma: no cover

    def get_json(self, url: str) -> Any:
        return self._get(url).json()

    def get_text(self, url: str) -> str:
        return self._get(url).text

    # -- EDGAR endpoints ---------------------------------------------------
    def resolve(self, ticker: str) -> tuple[str, str]:
        """Ticker -> (10-digit CIK, company name) via the SEC ticker file."""
        data = self.get_json(f"{SEC_WWW}/files/company_tickers.json")
        for row in data.values():
            if str(row["ticker"]).upper() == ticker.upper():
                return f"{int(row['cik_str']):010d}", str(row["title"])
        raise KeyError(f"ticker {ticker} not found in the SEC ticker file")

    def recent_filings(self, cik: str) -> list[FilingRef]:
        recent = self.get_json(f"{SEC_DATA}/submissions/CIK{cik}.json")["filings"]["recent"]
        n = len(recent["form"])
        return [
            FilingRef(
                form=recent["form"][i],
                filed=recent["filingDate"][i],
                period=recent["reportDate"][i],
                accession=recent["accessionNumber"][i],
                primary_document=recent["primaryDocument"][i],
                items=recent.get("items", [""] * n)[i],
            )
            for i in range(n)
        ]

    def companyfacts(self, cik: str) -> dict:
        return self.get_json(f"{SEC_DATA}/api/xbrl/companyfacts/CIK{cik}.json")

    @staticmethod
    def document_url(cik: str, accession: str, document: str) -> str:
        return f"{SEC_WWW}/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"

    def fetch_document_text(self, url: str) -> str:
        return html_to_text(self.get_text(url))

    def earnings_exhibit(self, cik: str, accession: str) -> str | None:
        """Best-effort: the press-release exhibit (EX-99.1) of an 8-K, from the filing index."""
        base = f"{SEC_WWW}/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
        index = self.get_json(f"{base}/index.json")
        names = [it["name"] for it in index.get("directory", {}).get("item", [])]
        htm = [n for n in names if n.lower().endswith(".htm") and not n.lower().startswith("r")]
        for pattern in (r"ex-?99", r"99[-_.]?1", r"pr\b|press|earnings|release"):
            for name in htm:
                if re.search(pattern, name, re.I):
                    return f"{base}/{name}"
        return None


class LiveSource:
    """Builds a Bundle from EDGAR: latest 10-K/10-Q, latest 10-K for risks, latest earnings 8-K, XBRL."""

    def __init__(self, client: EdgarClient) -> None:
        self.client = client

    def load(self, ticker: str) -> Bundle:
        c = self.client
        cik, name = c.resolve(ticker)
        filings = c.recent_filings(cik)
        notes: list[str] = []
        periodic = next((f for f in filings if f.form in {"10-K", "10-Q"}), None)
        if periodic is None:
            raise LookupError(f"no 10-K or 10-Q found for {ticker}")
        docs: list[Document] = []

        def make(ref: FilingRef, role: str, url: str, text: str) -> Document:
            return Document(ticker.upper(), ref.form, role, ref.period, ref.filed, ref.accession, url, text)  # type: ignore[arg-type]

        url = c.document_url(cik, periodic.accession, periodic.primary_document)
        docs.append(make(periodic, "primary", url, c.fetch_document_text(url)))
        if periodic.form != "10-K":
            annual = next((f for f in filings if f.form == "10-K"), None)
            if annual:
                aurl = c.document_url(cik, annual.accession, annual.primary_document)
                docs.append(make(annual, "risk", aurl, c.fetch_document_text(aurl)))
        earnings = next(
            (f for f in filings if f.form == "8-K" and "2.02" in f.items and f.filed >= periodic.period), None
        )
        if earnings:
            try:
                eurl = c.earnings_exhibit(cik, earnings.accession)
                if eurl:
                    docs.append(make(earnings, "earnings", eurl, c.fetch_document_text(eurl)))
                else:
                    notes.append("earnings 8-K found but no press-release exhibit identified")
            except requests.RequestException as exc:
                notes.append(f"earnings release skipped: {exc}")
        facts = c.companyfacts(cik)
        notes.append(f"live EDGAR: {len(docs)} documents plus companyfacts for CIK {cik}")
        return Bundle(ticker.upper(), name, cik, docs, facts, "live", notes)
