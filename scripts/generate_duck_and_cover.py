"""Generate the full reproducible Duck and Cover suite, then independently validate it.

uv run --locked --group generation python scripts/generate_duck_and_cover.py
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.duck_and_cover.runner import main

if __name__=='__main__': main()
