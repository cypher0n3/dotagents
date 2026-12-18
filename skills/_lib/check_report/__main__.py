"""Entry point for `python3 -m check_report`."""

import sys

from .runner import main

sys.exit(main(sys.argv[1:]))
