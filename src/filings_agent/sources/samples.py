"""Offline source: the committed sample filings listed in `samples/manifest.json`."""

from __future__ import annotations

import json
import os
from pathlib import Path

from filings_agent.models import Bundle, Document


def default_samples_dir() -> Path:
    env = os.environ.get("FILINGS_SAMPLES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "samples"


class SampleSource:
    """Reads documents and a trimmed XBRL facts file from the samples directory."""

    def __init__(self, samples_dir: Path | None = None) -> None:
        self.dir = samples_dir or default_samples_dir()
        manifest = self.dir / "manifest.json"
        if not manifest.exists():
            raise FileNotFoundError(f"samples manifest not found at {manifest}")
        self.manifest: dict[str, dict] = json.loads(manifest.read_text())["companies"]

    def tickers(self) -> list[str]:
        return sorted(self.manifest)

    def load(self, ticker: str) -> Bundle:
        key = ticker.upper()
        if key not in self.manifest:
            raise KeyError(f"no sample for {ticker}; available: {', '.join(self.tickers())}")
        entry = self.manifest[key]
        docs = [
            Document(
                ticker=key,
                form=d["form"],
                role=d["role"],
                period_end=d["period_end"],
                filed=d["filed"],
                accession=d["accession"],
                url=d["url"],
                text=(self.dir / d["file"]).read_text(),
                is_excerpt=bool(d["excerpt"]),
            )
            for d in entry["documents"]
        ]
        facts = json.loads((self.dir / entry["facts_file"]).read_text())
        notes = [f"offline sample: {len(docs)} documents and a trimmed XBRL facts file"]
        return Bundle(key, entry["company"], entry["cik"], docs, facts, "sample", notes)
