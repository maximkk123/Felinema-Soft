"""Compatibility entrypoint for the complete desktop/source package builder."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop.build import main

if __name__ == "__main__":
    raise SystemExit(main())
