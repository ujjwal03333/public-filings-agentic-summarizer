from __future__ import annotations

import pytest

from filings_agent.sources.edgar import (
    ConfigError,
    EdgarClient,
    LiveSource,
    RateLimiter,
    validate_user_agent,
)


class FakeResponse:
    def __init__(self, payload=None, text="", status=200, headers=None):
        self._payload, self.text, self.status_code, self.headers = payload, text, status, headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    """Serves canned responses by URL substring and records every request."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def get(self, url, headers=None, timeout=None):
        self.requests.append((url, headers))
        for key, value in self.routes.items():
            if key in url:
                if isinstance(value, list):
                    return value.pop(0)
                return value
        return FakeResponse(status=404)


UA = "Jane Doe jane.doe@acme-research.com"


def test_user_agent_is_required_and_must_include_contact() -> None:
    assert validate_user_agent(UA) == UA
    for bad in (None, "", "   ", "python-requests", "Jane Doe", "Jane Doe jane@example.com"):
        with pytest.raises(ConfigError):
            validate_user_agent(bad)


def test_rate_limiter_spaces_requests() -> None:
    now = [100.0]
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        now[0] += s

    limiter = RateLimiter(0.2, clock=lambda: now[0], sleep=sleep)
    limiter.wait()  # first call never waits
    now[0] += 0.05
    limiter.wait()
    assert sleeps == [pytest.approx(0.15)]
    now[0] += 1.0
    limiter.wait()
    assert len(sleeps) == 1  # already far enough apart


def test_requests_carry_the_user_agent_and_retry_on_429() -> None:
    session = FakeSession(
        {
            "/files/company_tickers.json": [
                FakeResponse(status=429, headers={"Retry-After": "3"}),
                FakeResponse({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}),
            ]
        }
    )
    waits: list[float] = []
    client = EdgarClient(UA, session=session, limiter=RateLimiter(0, sleep=lambda s: None), sleep=waits.append)  # type: ignore[arg-type]
    assert client.resolve("aapl") == ("0000320193", "Apple Inc.")
    assert waits == [3.0] and len(session.requests) == 2
    assert all(h["User-Agent"] == UA for _, h in session.requests)


def test_unknown_ticker_raises_keyerror() -> None:
    session = FakeSession({"company_tickers": FakeResponse({"0": {"cik_str": 1, "ticker": "ZZZ", "title": "Z"}})})
    client = EdgarClient(UA, session=session, limiter=RateLimiter(0))  # type: ignore[arg-type]
    with pytest.raises(KeyError):
        client.resolve("AAPL")


def test_gives_up_after_max_retries() -> None:
    import requests

    session = FakeSession({"x": FakeResponse(status=503)})
    client = EdgarClient(UA, session=session, limiter=RateLimiter(0), max_retries=2, sleep=lambda s: None)  # type: ignore[arg-type]
    with pytest.raises(requests.HTTPError):
        client.get_json("https://data.sec.gov/x")
    assert len(session.requests) == 3


def test_document_url_strips_dashes_and_leading_zeros() -> None:
    assert EdgarClient.document_url("0000320193", "0000320193-26-000020", "aapl-20260627.htm") == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm"
    )


SUBMISSIONS = {
    "filings": {
        "recent": {
            "form": ["8-K", "10-Q", "10-K"],
            "filingDate": ["2026-11-02", "2026-07-31", "2025-10-31"],
            "reportDate": ["2026-11-02", "2026-06-27", "2025-09-27"],
            "accessionNumber": ["0000320193-26-000024", "0000320193-26-000020", "0000320193-25-000079"],
            "primaryDocument": ["x8k.htm", "aapl-20260627.htm", "aapl-20250927.htm"],
            "items": ["2.02,9.01", "", ""],
        }
    }
}
HTML = "<html><body><p>Item 1A. Risk Factors</p><table><tr><td>Revenue</td><td>$1</td></tr></table></body></html>"


def test_live_source_assembles_a_bundle_from_edgar_responses() -> None:
    session = FakeSession(
        {
            "company_tickers": FakeResponse({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}),
            "submissions/CIK0000320193": FakeResponse(SUBMISSIONS),
            "000032019326000024/index.json": FakeResponse(
                {"directory": {"item": [{"name": "R1.htm"}, {"name": "ex99-1.htm"}]}}
            ),
            "ex99-1.htm": FakeResponse(text=HTML),
            "aapl-2026": FakeResponse(text=HTML),
            "aapl-2025": FakeResponse(text=HTML),
            "companyfacts": FakeResponse({"entityName": "Apple Inc.", "facts": {}}),
        }
    )
    client = EdgarClient(UA, session=session, limiter=RateLimiter(0))  # type: ignore[arg-type]
    bundle = LiveSource(client).load("AAPL")
    assert [(d.form, d.role) for d in bundle.documents] == [("10-Q", "primary"), ("10-K", "risk"), ("8-K", "earnings")]
    assert bundle.origin == "live" and bundle.companyfacts == {"entityName": "Apple Inc.", "facts": {}}
    assert "| Revenue | $1 |" in bundle.documents[0].text
    assert all(h["User-Agent"] == UA for _, h in session.requests)
