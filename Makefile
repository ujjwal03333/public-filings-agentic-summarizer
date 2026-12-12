.PHONY: install lint format test smoke samples demo-tamper clean

PY ?= python

install:
	$(PY) -m pip install -r requirements-dev.txt
	$(PY) -m pip install -e . --no-deps

lint:
	ruff check .
	ruff format --check .

format:
	ruff format .
	ruff check --fix .

test:
	$(PY) -m pytest

# Offline end-to-end run on the committed samples; fails if any output is missing.
smoke:
	@rm -rf outputs
	@for t in AAPL MSFT NVDA; do \
		$(PY) -m filings_agent brief $$t --out outputs --quiet || exit 1; \
		test -s outputs/$${t}_brief.md && test -s outputs/$${t}_trace.json || exit 1; \
	done
	@echo "smoke run OK"

# Regenerate the committed sample outputs in reports/ (the test-suite checks they are up to date).
samples:
	@rm -f reports/*_brief.md reports/*_factsheet.json reports/*_trace.json reports/*_dashboard.png reports/comparison.png
	@for t in AAPL MSFT NVDA; do $(PY) -m filings_agent brief $$t --out reports --quiet; done
	$(PY) -m filings_agent compare AAPL MSFT NVDA --dir reports

# Show what a flagged text-vs-XBRL mismatch looks like (input is deliberately altered).
demo-tamper:
	$(PY) scripts/tamper_demo.py

clean:
	rm -rf outputs .pytest_cache .ruff_cache build *.egg-info
