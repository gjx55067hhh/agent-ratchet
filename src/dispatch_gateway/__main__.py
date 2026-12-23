"""Module entrypoint for python -m dispatch_gateway."""

import sys
from dispatch_gateway.cli import main

if __name__ == "__main__":
    sys.exit(main())
