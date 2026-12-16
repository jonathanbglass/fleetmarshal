#!/usr/bin/env python3
"""Print KEY=VALUE lines from fleetmarshal.yaml for the deploy workflows."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from installer.config import load_config, shell_assignments  # noqa: E402


def main(argv):
    path = argv[1] if len(argv) > 1 else "fleetmarshal.yaml"
    for key, value in shell_assignments(load_config(path)):
        if "\n" in value or "\r" in value:
            raise SystemExit(f"{key} contains a newline")
        sys.stdout.write(f"{key}={value}\n")


if __name__ == "__main__":
    main(sys.argv)
