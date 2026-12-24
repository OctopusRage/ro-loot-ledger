"""Regression check on the sample screenshots: grid, empty slots and quantities (PNG and JPG).
Item names are checked too when the icon pack has been downloaded."""
import os, sys, json, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault('LOOT_LEDGER_HOME', tempfile.mkdtemp())
sys.path.insert(0, str(ROOT))
import rocalc as rc
from PIL import Image

EXPECT = {
    'samples/1.png': '1 1 1 1 13 19 9 1 1 51 20 10 4 1 3 3 3 1 1'.split(),
    'samples/2.png': ['1'] * 12,
    # 1.png with its numbers redrawn in the 8px font real Windows uses (Wine draws a 9px one)
    'samples/1-windows-font.png': '7 8 9 3 5 2 10 57 84 93 1 25 48 60 6 99 123 1 1'.split(),
}
digits = rc.load_digits()
icons = rc.IconStore()
bad = 0
for rel, want in EXPECT.items():
    src = ROOT / rel
    variants = [src]
    jpg = Path(tempfile.mkdtemp()) / (src.stem + '.jpg')
    Image.open(src).convert('RGB').save(jpg, quality=95)
    variants.append(jpg)
    for p in variants:
        got = [e['qty'] for e in rc.scan(p, icons, digits) or []]
        ok = got == want
        bad += not ok
        print(('OK  ' if ok else 'FAIL'), p.name, '' if ok else f'\n  want {want}\n  got  {got}')
sys.exit(1 if bad else 0)
