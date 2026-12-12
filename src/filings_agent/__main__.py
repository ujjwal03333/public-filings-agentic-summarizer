"""Allow `python -m filings_agent ...`."""

import sys

from filings_agent.cli import main

if __name__ == "__main__":
    sys.exit(main())
