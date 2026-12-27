import sys
from pathlib import Path

# Tests run from backend/ (or anywhere): make `app` importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
