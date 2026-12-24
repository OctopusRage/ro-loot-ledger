"""Download / refresh item icons (same as the app's first-run download)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import runpy
runpy.run_module('iconfetch', run_name='__main__')
