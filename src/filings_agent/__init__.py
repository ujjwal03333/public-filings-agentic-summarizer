"""Public filings agentic summarizer.

A small, explicit multi-step agent that reads SEC filings (10-K / 10-Q / 8-K
earnings releases), extracts key metrics, cross-checks them against XBRL
facts, ranks risks, pulls guidance and writes a one-page analyst brief.

Not investment advice.
"""

__version__ = "0.1.0"
