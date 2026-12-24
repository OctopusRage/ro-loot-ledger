#!/usr/bin/env python3
"""Loot Ledger — loot & profit tracker for Ragnarok Online (command line).

Reads inventory screenshots, recognises each item icon and its quantity, and prices
them with NPC sell prices from rAthena's pre-renewal item DB (db/items.json).

    python3 rocalc.py shot1.png shot2.png            # count everything in the shots
    python3 rocalc.py after.png --before before.png  # only what you gained
    python3 rocalc.py shot.png --overcharge 24       # Merchant Overcharge bonus (%)

Unknown icons are asked once (type a name or item ID) and remembered in icons/.
Your prices (set them in the GUI) live in my_prices.json: NPC or vending per item.
"""
import argparse, difflib, json, os, subprocess, sys, time
from pathlib import Path

import numpy as np
from PIL import Image

APP_NAME = 'Loot Ledger'
FROZEN = getattr(sys, 'frozen', False)                   # running as the packaged .exe / app

def _data_dir():
    """Where your own files live. From source: this folder. Packaged: a per-user folder."""
    if os.environ.get('LOOT_LEDGER_HOME'): return Path(os.environ['LOOT_LEDGER_HOME'])
    if not FROZEN: return Path(__file__).resolve().parent
    if sys.platform == 'win32': return Path(os.environ.get('APPDATA', Path.home())) / 'LootLedger'
    if sys.platform == 'darwin': return Path.home() / 'Library' / 'Application Support' / 'LootLedger'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share')) / 'loot-ledger'

RES = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))   # bundled read-only files
ROOT = DATA = _data_dir()
DATA.mkdir(parents=True, exist_ok=True)
DB_FILE = RES / 'db' / 'items.json'
ICON_DIR = DATA / 'icons'
ICON_FILE = ICON_DIR / 'icons.json'
DIGIT_FILE = DATA / 'db' / 'digits.json'                  # learned digits (seeded from the bundled copy)

def load_digits():
    """Digits the user taught, plus every bundled shape they don't have yet (new app versions add some)."""
    mine = json.loads(DIGIT_FILE.read_text(encoding='utf-8')) if DIGIT_FILE.exists() else {}
    out = json.loads((RES / 'db' / 'digits.json').read_text(encoding='utf-8'))
    out.update({k: v for k, v in WIN_GUESS.items() if k not in out})
    out.update(mine)
    if out != mine:
        DIGIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        DIGIT_FILE.write_text(encoding='utf-8', data=json.dumps(out, indent=0))
    return out
OVERRIDE_FILE = DATA / 'prices_override.json'   # old format, read once
PRICES_FILE = DATA / 'my_prices.json'

def open_path(path):
    """Open a file or folder with the system's default app (Windows / macOS / Linux)."""
    try:
        if sys.platform == 'win32': os.startfile(str(path))
        elif sys.platform == 'darwin': subprocess.Popen(['open', str(path)])
        else: subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass

PITCH = 32                 # slot spacing in px (game UI at 100% scale)
ICON_BOX = (-16, -17, 16, 10)   # crop around slot centre (x0, y0, x1, y1)
MATCH_MAX = 0.15           # icon distance above this = unknown (different items score > 0.23)

# ───────────────────────────── image helpers ─────────────────────────────

def load(path):
    return np.asarray(Image.open(path).convert('RGB')).astype(np.int16)

# PNG/BMP screenshots are pixel-exact; JPG (the game's own screenshot key) has compression noise,
# so lossy files get looser colour thresholds and match tolerances.
EXACT = dict(lossy=False, white=245, black=40, dwhite=245, tol=10, empty_mae=2.0, auto=0.80, tie=0.01)
LOSSY = dict(lossy=True, white=215, black=110, dwhite=190, tol=45, empty_mae=7.0, auto=0.60, tie=0.005)
T = dict(EXACT)

def is_lossy(path):
    return Path(path).suffix.lower() in ('.jpg', '.jpeg', '.webp')

def masks(a):
    mn, mx = a.min(axis=2), a.max(axis=2)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    white = (mn >= T['white']) & (b - np.minimum(r, g) < 12)
    shadow = ~white & (mn >= 180) & (b >= r + 8) & (b >= g + 4)
    black = mx < T['black']
    return white, shadow, black

def shift(m, dy, dx):
    """out[y, x] = m[y+dy, x+dx] (False outside)."""
    h, w = m.shape
    out = np.zeros_like(m)
    ys, yd = (slice(dy, h), slice(0, h - dy)) if dy >= 0 else (slice(0, h + dy), slice(-dy, h))
    xs, xd = (slice(dx, w), slice(0, w - dx)) if dx >= 0 else (slice(0, w + dx), slice(-dx, w))
    out[yd, xd] = m[ys, xs]
    return out

# ───────────────────────────── grid detection ─────────────────────────────

def find_slots(a):
    """Return list of grids; each grid is a list of (col, row, cx, cy) slot centres."""
    W, S, _ = masks(a)
    # every slot (empty or not) shows the left tip of its bluish shadow ellipse,
    # with white gap to its left and white above/below the tip.
    tip = (shift(S, -1, -13).astype(int) + shift(S, 0, -13) + shift(S, 1, -13)) >= 2
    E = tip & shift(S, 0, -12) & shift(W, 0, -16) & shift(W, -8, -13) & shift(W, 9, -13)
    ys, xs = np.nonzero(E)
    if not len(xs):
        return []
    # strongest lattice phase
    hist = np.zeros((PITCH, PITCH))
    np.add.at(hist, (ys % PITCH, xs % PITCH), 1)
    sm = sum(np.roll(np.roll(hist, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
    py, px = np.unravel_index(sm.argmax(), sm.shape)
    # lattice points with evidence nearby
    pts = set()
    for y, x in zip(ys, xs):
        dy = (y - py + PITCH // 2) % PITCH - PITCH // 2
        dx = (x - px + PITCH // 2) % PITCH - PITCH // 2
        if abs(dy) <= 1 and abs(dx) <= 1:
            pts.add(((x - dx - px) // PITCH, (y - dy - py) // PITCH))
    # group into connected grids (4-neighbour), fill each grid's rectangle
    grids, seen = [], set()
    for p in sorted(pts):
        if p in seen: continue
        stack, comp = [p], []
        seen.add(p)
        while stack:
            q = stack.pop(); comp.append(q)
            for d in ((1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (0, 2)):
                n = (q[0] + d[0], q[1] + d[1])
                if n in pts and n not in seen:
                    seen.add(n); stack.append(n)
        if len(comp) < 4: continue
        c0 = min(c for c, _ in comp); c1 = max(c for c, _ in comp)
        r0 = min(r for _, r in comp); r1 = max(r for _, r in comp)
        if c1 - c0 + 1 < 4 or r1 - r0 + 1 < 3: continue     # hotkey bars etc., not an item window
        grids.append([(c - c0, r - r0, px + c * PITCH, py + r * PITCH)
                      for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)])
    return grids

# ───────────────────────────── quantity (digits) ─────────────────────────────

def digit_glyphs(a, cx, cy, black, white):
    """Black text pixels with a pure black/white neighbourhood, split into glyph bitmaps."""
    y0, y1, x0, x1 = cy - 1, cy + 11, cx - 2, cx + 33   # next slot's digits start at cx+35
    y1 = min(y1, a.shape[0] - 1); x1 = min(x1, a.shape[1] - 1)
    bw = black | white
    ok = black.copy()
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):   # text outline is 4-connected
        ok &= shift(bw, dy, dx)
    g = ok[y0:y1, x0:x1]
    cols = g.any(axis=0)
    glyphs, x = [], 0
    while x < len(cols):
        if not cols[x]: x += 1; continue
        s = x
        while x < len(cols) and cols[x]: x += 1
        bm = g[:, s:x]
        rows = np.nonzero(bm.any(axis=1))[0]
        if len(rows) >= 6:   # real digits are 9px tall
            glyphs.append((s + x0, bm[rows[0]:rows[-1] + 1]))
    # the number starts right of the slot centre; keep the first tight run of glyphs
    run = []
    for gx, bm in glyphs:
        if not run:
            if cx <= gx <= cx + 6: run.append((gx, bm))
        elif gx - (run[-1][0] + run[-1][1].shape[1]) <= 3:
            run.append((gx, bm))
        else:
            break
    return [bm for _, bm in run], ok

def digit_templates(digits):
    """One clean bitmap per digit (from the learned digit list), for noisy screenshots."""
    best = {}                       # (digit, height) -> bitmap; 9px = Wine font, 8px = Windows font
    for k, d in sorted(digits.items(), key=lambda kv: kv[0] in GUESSED):   # real shapes first
        bm = unkey(k)
        if bm.shape[0] not in (8, 9): continue
        b = best.setdefault((d, bm.shape[0]), [])
        if k in GUESSED and b and unkey_real(b): continue
        b.append(bm)
    return [(d, bm) for (d, h), bms in best.items()
            for bm in ([min(bms, key=lambda m: abs(m.shape[1] - 5))] if unkey_real(bms) else bms)]

def unkey_real(bms):
    return any(key(m) not in GUESSED for m in bms)

def read_qty_lossy(a, cx, cy, tmpl, care=None):
    """JPG: slide digit shapes (black glyph + white outline) along the number row, left to right.
    care: pixels to look at (the next slot's icon can cover the end of a long number).
    Returns (qty string, mask of the number's pixels)."""
    Y = (a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114)
    mask = np.zeros(a.shape[:2], bool)
    shapes = {}
    for i, (d, bm) in enumerate(tmpl):
        ring = np.zeros((bm.shape[0] + 2, bm.shape[1] + 2), bool)
        g = np.pad(bm, 1)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if abs(dy) + abs(dx) == 1: ring |= np.roll(np.roll(g, dy, 0), dx, 1)
        shapes[i] = (d, g, ring & ~g)
    out, x, top = '', cx + 1, cy + 1        # glyph box starts 1px left/up of the digit (outline)
    for pos in range(6):
        cands = []
        for d, g, ring in shapes.values():
            h, w = g.shape
            for xx in range(x - (2 if pos == 0 else 0), x + (6 if pos == 0 else 2)):
                for yy in (top - 1, top, top + 1):
                    if yy + h > a.shape[0] or xx + w > a.shape[1]: continue
                    patch = Y[yy:yy + h, xx:xx + w]
                    if care is None:
                        cost = (patch[g].mean() / 255) + (1 - patch[ring].mean() / 255)
                    else:
                        c = care[yy:yy + h, xx:xx + w]
                        gc, rc_ = g & c, ring & c
                        if gc.sum() < 0.4 * g.sum() or rc_.sum() < 0.4 * ring.sum(): continue
                        cost = (patch[gc].mean() / 255) + (1 - patch[rc_].mean() / 255)
                    cands.append((cost, -g.sum(), d, xx, yy, g, ring))
        good = [c for c in cands if c[0] <= 0.55]
        if not good: break
        if pos == 0:   # the number starts at the leftmost good fit (not the best fit: that may be the 2nd digit)
            left = min(c[3] + c[5].shape[1] for c in good)
            good = [c for c in good if c[3] < left - 1]
        cost, _, d, xx, yy, g, ring = min(good)
        out += d
        h, w = g.shape
        mask[yy:yy + h, xx:xx + w] |= (g | ring)
        x = xx + w - 1                      # next glyph's outline overlaps this one's
    return out, mask

def key(bm):
    return '/'.join(''.join('#' if v else '.' for v in row) for row in bm)

def unkey(k):
    return np.array([[c == '#' for c in row] for row in k.split('/')])

# 7 and 8 were drawn by hand (not seen in a real screenshot yet): trust them only on an exact match,
# otherwise ask, so a real 7/8 gets learned instead of being misread.
# Two fonts: Wine draws the numbers 9px tall, Windows 8px. The Windows 3, 5, 8 and 9 below are derived from
# the 9px ones (Windows drops one repeated row) and are not seen in a real screenshot yet: exact match only.
WIN_GUESS = {
    '.###./#...#/....#/..##./....#/....#/#...#/.###.': '3',
    '.###./#...#/....#/....#/..##./....#/#...#/.###.': '3',
    '#####/#..../####./#...#/....#/....#/#...#/####.': '5',
    '#####/#..../#..../####./#...#/....#/#...#/####.': '5',
    '.###./#...#/#...#/.###./#...#/#...#/#...#/.###.': '8',
    '.###./#...#/#...#/#...#/.###./#...#/#...#/.###.': '8',
    '.###./#...#/#...#/#...#/.####/....#/#...#/.###.': '9',
}
GUESSED = {'#####/#...#/....#/...#./...#./..#../..#../..#../..#..',
           '.###./#...#/#...#/#...#/.###./#...#/#...#/#...#/.###.'} | set(WIN_GUESS)

def read_digit(bm, digits, tol=5):
    """Nearest digit template (icon pixels can touch the number, so allow a few off)."""
    if key(bm) in digits: return digits[key(bm)]
    # same height first; then 1 row taller (icon pixels touching the top). Never against the other font's size.
    for extra in (0, 1):
        ch = _nearest(bm[extra:], digits, tol)
        if ch != '?': return ch
    return '?'

def _nearest(bm, digits, tol):
    best, ch = 99, '?'
    for k, d in digits.items():
        if k in GUESSED: continue
        t = unkey(k)
        if t.shape[0] != bm.shape[0]: continue
        h, w = max(t.shape[0], bm.shape[0]), max(t.shape[1], bm.shape[1]) + 4
        for ox in range(-2, 3):
            A = np.zeros((h, w), bool); B = np.zeros((h, w), bool)
            A[:t.shape[0], 2:2 + t.shape[1]] = t
            B[:bm.shape[0], 2 + ox:2 + ox + bm.shape[1]] = bm
            dist = (A ^ B).sum()
            if dist < best: best, ch = dist, d
    return ch if best <= tol else '?'

# ───────────────────────────── icon matching ─────────────────────────────

def icon_crop(a, cx, cy, ok):
    x0, y0, x1, y1 = ICON_BOX
    crop = a[cy + y0:cy + y1, cx + x0:cx + x1].copy()
    W, S, _ = masks(crop)
    # dilated digit mask: glyph pixels + their white outline
    d = ok[cy + y0:cy + y1, cx + x0:cx + x1]
    dm = d.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            dm |= shift(d, dy, dx)
    fg = ~W & ~S & ~dm
    return crop, fg, dm

def distance(c1, f1, m1, c2, f2, m2):
    valid = ~m1 & ~m2
    if valid.sum() == 0: return 1.0
    a, b = f1 & valid, f2 & valid
    union = (a | b).sum()
    if union == 0: return 1.0
    mismatch = (a ^ b).sum() / union
    both = a & b
    col = np.abs(c1[both] - c2[both]).mean() / 255 if both.any() else 1.0
    return 0.6 * mismatch + 0.4 * col

class IconStore:
    def __init__(self):
        ICON_DIR.mkdir(exist_ok=True)
        self.meta = json.loads(ICON_FILE.read_text(encoding='utf-8')) if ICON_FILE.exists() else []
        self.cache = []
        for m in self.meta:
            arr = np.load(ICON_DIR / m['file'])
            self.cache.append((arr['c'].astype(np.int16), arr['f'], arr['m'], m['id']))

    def match(self, c, f, m):
        scored = sorted(((distance(c, f, m, c2, f2, m2), iid) for c2, f2, m2, iid in self.cache))
        if not scored or scored[0][0] > MATCH_MAX: return None, []
        best = scored[0][0]
        ids = []
        for s, iid in scored:          # same icon, several items (e.g. cards)
            if s <= best + 0.02 and iid not in ids: ids.append(iid)
        return best, ids

    def remove_like(self, c, f, m):
        """Forget your labels for this icon (back to automatic matching)."""
        keep_meta, keep_cache = [], []
        for meta, cached in zip(self.meta, self.cache):
            if distance(c, f, m, *cached[:3]) <= MATCH_MAX:
                for ext in ('.npz', '.png'): (ICON_DIR / meta['file'].replace('.npz', ext)).unlink(missing_ok=True)
            else:
                keep_meta.append(meta); keep_cache.append(cached)
        self.meta, self.cache = keep_meta, keep_cache
        ICON_FILE.write_text(encoding='utf-8', data=json.dumps(self.meta, indent=0))

    def add(self, c, f, m, iid):
        name = f'{iid}_{len(self.meta)}.npz'
        np.savez_compressed(ICON_DIR / name, c=c.astype(np.uint8), f=f, m=m)
        Image.fromarray(c.astype(np.uint8)).save(ICON_DIR / name.replace('.npz', '.png'))
        self.meta.append({'id': iid, 'file': name})
        self.cache.append((c, f, m, iid))
        ICON_FILE.write_text(encoding='utf-8', data=json.dumps(self.meta, indent=0))

REF_FILE = DATA / 'db' / 'icons.npz'                     # a fresher download (iconfetch.py) wins
REF_BUNDLED = RES / 'db' / 'icons.npz'                   # shipped with the app

def ref_path():
    return REF_FILE if REF_FILE.exists() else REF_BUNDLED
SLOT_BG = np.load(RES / 'db' / 'slot_bg.npy').astype(np.int16)   # an empty slot, 24x24 at ICON_OFS
ICON_OFS = (-13, -16)      # where the 24x24 item sprite sits relative to the slot centre
AUTO_MIN = 0.80            # reference-icon score needed to auto-identify

class RefIcons:
    """Every item's official 24x24 icon (db/icons.npz, from tools/fetch_icons.py).
    Two passes: a quick check on a pixel grid from the icon's top part (numbers never cover it)
    picks ~200 candidates, then the full 24x24 comparison runs on those only."""
    SAMPLE = (slice(0, 16, 2), slice(0, 24, 2))
    KEEP = 200

    def __init__(self):
        self.ok = ref_path().exists()
        if not self.ok: return
        z = np.load(ref_path())
        self.ids, self.rgb, self.alpha = z['ids'], z['rgb'].astype(np.int16), z['alpha']
        ys, xs = self.SAMPLE
        self.s_rgb = np.ascontiguousarray(self.rgb[:, ys, xs])
        self.s_alpha = np.ascontiguousarray(self.alpha[:, ys, xs])
        # for noisy (JPG) screenshots: every icon drawn onto an empty slot's background
        self.comp = np.where(self.alpha[..., None], self.rgb, SLOT_BG[None]).astype(np.int16)
        self.s_comp = np.ascontiguousarray(self.comp[:, ys, xs])

    @staticmethod
    def _score(rgb, alpha, reg, valid, cell_fg):
        eq = (np.abs(rgb - reg[None]).max(axis=3) <= T['tol'])
        op = alpha & valid[None]
        matched = (eq & op).sum(axis=(1, 2))
        extra = (cell_fg[None] & ~alpha).sum(axis=(1, 2))
        return matched / np.maximum(op.sum(axis=(1, 2)) + extra, 1)

    def quick_best(self, a, cx, cy):
        """Lowest first-pass colour difference to any icon (top rows only: no digits there)."""
        x0, y0 = cx + ICON_OFS[0], cy + ICON_OFS[1]
        if y0 < 0 or x0 < 0 or y0 + 24 > a.shape[0] or x0 + 24 > a.shape[1]: return 999.0
        ys, xs = self.SAMPLE
        return float(np.abs(self.s_comp - a[y0:y0 + 24, x0:x0 + 24][ys, xs][None]).mean(axis=(1, 2, 3)).min())

    def match_lossy(self, a, cx, cy, digit_mask):
        """JPG: average colour difference of the whole 24x24 slot vs icon-on-background."""
        x0, y0 = cx + ICON_OFS[0], cy + ICON_OFS[1]
        if y0 < 0 or x0 < 0 or y0 + 24 > a.shape[0] or x0 + 24 > a.shape[1]: return []
        reg = a[y0:y0 + 24, x0:x0 + 24]
        valid = ~digit_mask[y0:y0 + 24, x0:x0 + 24]
        ys, xs = self.SAMPLE
        sv = valid[ys, xs]
        quick = (np.abs(self.s_comp - reg[ys, xs][None]).mean(axis=3) * sv).sum(axis=(1, 2)) / max(sv.sum(), 1)
        cand = np.argpartition(quick, self.KEEP)[:self.KEEP]
        mae = (np.abs(self.comp[cand] - reg[None]).mean(axis=3) * valid).sum(axis=(1, 2)) / max(valid.sum(), 1)
        score = np.clip(1 - mae / 40, 0, 1)
        order = np.argsort(-score)[:40]
        return [(float(score[i]), int(self.ids[cand[i]])) for i in order]

    def alpha_of(self, iid):
        idx = getattr(self, '_index', None)
        if idx is None: idx = self._index = {int(i): n for n, i in enumerate(self.ids)}
        n = idx.get(iid)
        return None if n is None else self.alpha[n]

    def match(self, a, cx, cy, digit_mask):
        """[(score, id), ...] best first; items sharing the exact same icon tie."""
        if not self.ok: return []
        if T.get('lossy'): return self.match_lossy(a, cx, cy, digit_mask)
        x0, y0 = cx + ICON_OFS[0], cy + ICON_OFS[1]
        if y0 < 0 or x0 < 0 or y0 + 24 > a.shape[0] or x0 + 24 > a.shape[1]: return []
        reg = a[y0:y0 + 24, x0:x0 + 24]
        W, S, _ = masks(reg)
        valid = ~digit_mask[y0:y0 + 24, x0:x0 + 24]
        cell_fg = ~W & ~S & valid
        ys, xs = self.SAMPLE
        quick = self._score(self.s_rgb, self.s_alpha, reg[ys, xs], valid[ys, xs], cell_fg[ys, xs])
        cand = np.argpartition(-quick, self.KEEP)[:self.KEEP]
        score = self._score(self.rgb[cand], self.alpha[cand], reg, valid, cell_fg)
        order = np.argsort(-score)[:40]
        return [(float(score[i]), int(self.ids[cand[i]])) for i in order]

def dilate(m):
    out = m.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            out |= shift(m, dy, dx)
    return out

# ───────────────────────────── item DB / prompts ─────────────────────────────

class ItemDB:
    """Items + your prices. my_prices.json: {"607": {"mode": "vend", "vend": 70000, "npc": null}}
    mode 'npc'  -> NPC sell price (rAthena, or your own 'npc' number), Overcharge applies
    mode 'vend' -> your vending price, no Overcharge"""
    def __init__(self):
        self.items = {int(k): v for k, v in json.loads(DB_FILE.read_text(encoding='utf-8')).items()}
        self.names = {}
        for i, it in self.items.items():
            for n in (it['name'], it['aegis'], it.get('client_name', '')):
                if n: self.names.setdefault(n.lower(), i)
        self.my = {}
        if PRICES_FILE.exists():
            self.my = {int(k): v for k, v in json.loads(PRICES_FILE.read_text(encoding='utf-8')).items()}
        elif OVERRIDE_FILE.exists():   # old format {"name or id": price} = vending prices
            for k, v in json.loads(OVERRIDE_FILE.read_text(encoding='utf-8')).items():
                iid = int(k) if str(k).isdigit() else self.exact(k)
                if iid: self.my[iid] = {'mode': 'vend', 'vend': int(v)}

    def exact(self, name):
        return self.names.get(name.lower())

    def search(self, q):
        q = q.strip().lower()
        if q.isdigit() and int(q) in self.items: return [int(q)]
        if q in self.names: return [self.names[q]]
        hits = [i for n, i in self.names.items() if q in n]
        if not hits:
            hits = [self.names[n] for n in difflib.get_close_matches(q, self.names, 8, 0.6)]
        return list(dict.fromkeys(hits))[:10]

    # ── prices ──
    def _save(self):
        self.my = {i: v for i, v in self.my.items()
                   if v.get('mode') == 'vend' or v.get('vend') or v.get('npc') or v.get('ignore')}
        PRICES_FILE.write_text(encoding='utf-8', data=json.dumps({str(k): v for k, v in self.my.items()}, indent=1))   # keep your order

    def mode(self, i): return self.my.get(i, {}).get('mode', 'npc')
    def npc_price(self, i): return self.my.get(i, {}).get('npc') or self.items[i]['sell']
    def vend_price(self, i): return self.my.get(i, {}).get('vend')
    def custom_npc(self, i): return bool(self.my.get(i, {}).get('npc'))

    def set_mode(self, i, mode):
        self.my.setdefault(i, {})['mode'] = mode; self._save()

    def set_vend(self, i, price):
        e = self.my.setdefault(i, {}); e['vend'] = price or None; e['updated'] = time.strftime('%Y-%m-%d'); self._save()

    def set_npc(self, i, price):
        """Your own NPC price (server custom); None/0 = back to rAthena."""
        e = self.my.setdefault(i, {}); e['npc'] = price or None; e['updated'] = time.strftime('%Y-%m-%d'); self._save()

    def ignored(self, i): return bool(self.my.get(i, {}).get('ignore'))

    def set_ignore(self, i, on):
        """Ignored items (your own gear etc.) are left out of every total."""
        self.my.setdefault(i, {})['ignore'] = True if on else None
        if not on: self.my[i].pop('ignore', None)
        self._save()

    def remove(self, i):
        self.my.pop(i, None); self._save()

    def reload(self):
        if PRICES_FILE.exists():
            self.my = {int(k): v for k, v in json.loads(PRICES_FILE.read_text(encoding='utf-8')).items()}

    def price(self, i):
        """Base price for the chosen way of selling (vend without a price falls back to NPC)."""
        if self.mode(i) == 'vend' and self.vend_price(i): return self.vend_price(i)
        return self.npc_price(i)

    def price_oc(self, i, pct):
        """Price with Overcharge %: only when the item goes to an NPC."""
        p = self.price(i)
        return p if self.mode(i) == 'vend' and self.vend_price(i) else p * (100 + pct) // 100

    def name(self, i): return self.items[i].get('client_name') or self.items[i]['name']

def ask_item(db, prompt):
    while True:
        q = input(prompt).strip()
        if not q: return None
        hits = db.search(q)
        if not hits: print('   no match, try again'); continue
        if len(hits) == 1:
            print(f'   -> {db.name(hits[0])} (#{hits[0]}, sells {db.price(hits[0]):,}z)')
            return hits[0]
        for n, i in enumerate(hits, 1):
            print(f'   {n}) {db.name(i)} (#{i}, {db.items[i]["type"]}, sells {db.price(i):,}z)')
        c = input('   pick number: ').strip()
        if c.isdigit() and 1 <= int(c) <= len(hits): return hits[int(c) - 1]

def show_sheet(crops, path, per_row=8, s=4):
    from PIL import ImageDraw, ImageFont
    cw, ch = 32 * s + 16, 27 * s + 44
    rows = (len(crops) + per_row - 1) // per_row
    sheet = Image.new('RGB', (min(len(crops), per_row) * cw + 16, rows * ch + 8), 'white')
    d = ImageDraw.Draw(sheet)
    try: font = ImageFont.load_default(size=22)
    except TypeError: font = ImageFont.load_default()
    for n, c in enumerate(crops):
        im = Image.fromarray(c.astype(np.uint8)).resize((c.shape[1] * s, c.shape[0] * s), Image.NEAREST)
        x, y = 16 + (n % per_row) * cw, 8 + (n // per_row) * ch
        d.text((x, y), f'#{n + 1}', fill='red', font=font)
        sheet.paste(im, (x, y + 32))
    sheet.save(path)
    open_path(path)

# ───────────────────────────── main ─────────────────────────────

_REF = None
def ref_icons():
    global _REF
    if _REF is None: _REF = RefIcons()
    return _REF

def scan(path, icons, digits):
    """All occupied slots in a screenshot: dicts with cx, cy, qty (str), glyphs, crop,
    ids (candidates, best first), source ('learned' / 'auto' / None) and score.
    Your own labels (icons/) win over automatic matching. None = no inventory grid found."""
    ref = ref_icons()
    T.clear(); T.update(LOSSY if is_lossy(path) else EXACT)
    a = load(path)
    W, S, B = masks(a)
    Wd = W if T['dwhite'] == T['white'] else (a.min(axis=2) >= T['dwhite'])   # digit outline
    grids = find_slots(a)
    if not grids: return None
    out = []
    for grid in grids:
        cells = []
        for col, row, cx, cy in grid:
            x0, y0, x1, y1 = ICON_BOX
            if cy + y0 < 1 or cx + x0 < 1 or cy + y1 + 1 > a.shape[0] or cx + x1 + 1 > a.shape[1]: continue
            cells.append((cx, cy))
        if is_lossy(path):     # the grid can be off by a pixel on noisy images: find the best fit
            dx, dy = refine_offset(a, cells, ref, B, Wd)
            cells = [(cx + dx, cy + dy) for cx, cy in cells]
        tmpl = digit_templates(digits) if T['lossy'] else None
        for cx, cy in cells:
            glyphs, ok = digit_glyphs(a, cx, cy, B, Wd)
            if tmpl:
                lq, ok = read_qty_lossy(a, cx, cy, tmpl)
            c, f, m = icon_crop(a, cx, cy, ok)
            reg = a[cy + ICON_OFS[1]:cy + ICON_OFS[1] + 24, cx + ICON_OFS[0]:cx + ICON_OFS[0] + 24]
            if reg.shape[:2] == (24, 24) and np.abs(reg - SLOT_BG).mean() < T['empty_mae']: continue   # empty slot
            qty = (lq if tmpl else ''.join(read_digit(g, digits) for g in glyphs)) or '1'
            score, ids = icons.match(c, f, m)
            source = 'learned' if ids else None
            if not ids:
                cands = ref.match(a, cx, cy, dilate(ok))
                if cands and cands[0][0] >= T['auto']:
                    best = cands[0][0]
                    # same icon used by several items: classic (lowest) item ID first
                    ids = sorted(i for sc, i in cands if sc >= best - T['tie'])
                    score, source = best, 'auto'
            view = a[cy - 17:cy + 11, max(cx - 16, 0):cx + 22].copy()   # for display: the whole number
            out.append({'cx': cx, 'cy': cy, 'qty': qty, 'glyphs': glyphs, 'crop': (c, f, m), 'view': view,
                        'ids': ids, 'source': source, 'score': score})
    fix_covered_numbers(a, out, digits, ref)
    return out

def fix_covered_numbers(a, out, digits, ref):
    """Slots are drawn left to right, so the next slot's icon is painted over the end of a long number
    (e.g. the 0 of 520). Read those again, ignoring the pixels that icon covers."""
    if not ref.ok: return
    tmpl = None
    at = {(e['cx'], e['cy']): e for e in out}
    for e in out:
        known = e['qty'].split('?')[0]
        if len(known) < 2: continue                     # only a 3rd digit reaches the next icon
        if '?' not in e['qty'] and not T['lossy']: continue   # PNG: a clean read is exact
        nb = at.get((e['cx'] + PITCH, e['cy']))
        alpha = ref.alpha_of(nb['ids'][0]) if nb and nb['ids'] else None
        if alpha is None: continue
        x0, y0 = nb['cx'] + ICON_OFS[0], nb['cy'] + ICON_OFS[1]
        care = np.ones(a.shape[:2], bool)
        care[y0:y0 + 24, x0:x0 + 24] = ~alpha
        tmpl = tmpl or digit_templates(digits)
        q, _ = read_qty_lossy(a, e['cx'], e['cy'], tmpl, care)
        if q.startswith(known) and len(q) >= len(e['qty']): e['qty'] = q

def refine_offset(a, cells, ref, B, Wd, sample=5):
    """The grid can be a few px off on noisy images: try shifts of -3..3 px and keep the one where
    the busiest slots look most like some item icon (fast first-pass score only)."""
    if not ref.ok or not cells: return 0, 0
    busy = [(cx, cy) for cx, cy in cells
            if np.abs(a[cy - 16:cy + 8, cx - 13:cx + 11] - SLOT_BG).mean() > 20][:sample]
    if not busy: return 0, 0
    best, best_off = None, (0, 0)
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            tot = sum(ref.quick_best(a, cx + dx, cy + dy) for cx, cy in busy)
            if best is None or tot < best: best, best_off = tot, (dx, dy)
    return best_off

def learn_digits(digits, glyphs, qty):
    """Teach digit templates from a quantity the user typed. True if learned."""
    if not qty.isdigit() or len(qty) != len(glyphs): return False
    for ch, g in zip(qty, glyphs): digits[key(g)] = ch
    DIGIT_FILE.write_text(encoding='utf-8', data=json.dumps(digits, indent=0))
    return True

def read_shot(path, db, icons, digits, learn):
    entries = scan(path, icons, digits)
    if entries is None:
        print(f'{path}: no inventory grid found (is the game UI at 100% scale?)'); return {}
    found = [e for e in entries if e['ids']]
    unknown = [e for e in entries if not e['ids']]

    if unknown and learn:
        sheet = ROOT / 'unknown.png'
        show_sheet([e['crop'][0] for e in unknown], sheet)
        print(f'\n{len(unknown)} new item(s) in {Path(path).name}. Picture: {sheet}')
        print('Type item name or ID for each (Enter = skip).')
        for n, e in enumerate(unknown, 1):
            iid = ask_item(db, f' #{n} (qty {e["qty"]}): ')
            if iid:
                icons.add(*e['crop'], iid)
                e['ids'] = [iid]
                found.append(e)
    for e in found:   # learn unreadable digits from the user
        if '?' in e['qty'] and learn:
            q = input(f' quantity of {db.name(e["ids"][0])} unreadable ({e["qty"]}), type it: ').strip()
            if q.isdigit():
                learn_digits(digits, e['glyphs'], q)
                e['qty'] = q
    for e in found:   # same icon for several items (cards etc.)
        if len(e['ids']) > 1 and learn and e.get('source') == 'learned':
            print(f' icon at ({e["cx"]},{e["cy"]}) qty {e["qty"]} could be:')
            for n, i in enumerate(e['ids'], 1): print(f'   {n}) {db.name(i)}')
            c = input('   pick number (or type another name): ').strip()
            if c.isdigit() and 1 <= int(c) <= len(e['ids']):
                e['ids'] = [e['ids'][int(c) - 1]]
            elif c:
                hit = db.search(c)
                if hit:
                    e['ids'] = [hit[0]]
                    icons.add(*e['crop'], hit[0])

    totals = {}
    for e in found:
        if not e['qty'].isdigit(): continue
        totals[e['ids'][0]] = totals.get(e['ids'][0], 0) + int(e['qty'])
    skipped = len(unknown) - sum(1 for e in unknown if e['ids'])
    if skipped: print(f' ({skipped} unknown item(s) skipped in {Path(path).name})')
    return totals

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('shots', nargs='+', help='inventory screenshots (PNG/BMP)')
    ap.add_argument('--before', nargs='*', default=[], help='screenshots taken before farming')
    ap.add_argument('--overcharge', type=int, default=0, help='sell bonus %% (Overcharge lv10 = 24)')
    ap.add_argument('--no-learn', action='store_true', help='never ask, skip unknown icons')
    args = ap.parse_args()

    db, icons = ItemDB(), IconStore()
    digits = load_digits()
    learn = not args.no_learn and sys.stdin.isatty()

    def count(paths):
        tot = {}
        for p in paths:
            for i, q in read_shot(p, db, icons, digits, learn).items():
                tot[i] = tot.get(i, 0) + q
        return tot

    after, before = count(args.shots), count(args.before)
    gained = {i: q - before.get(i, 0) for i, q in after.items()
              if q - before.get(i, 0) > 0 and not db.ignored(i)}

    pct = args.overcharge
    rows = sorted(((db.name(i), q, db.price_oc(i, pct), i) for i, q in gained.items()), key=lambda r: -r[1] * r[2])
    w = max([len(r[0]) for r in rows] + [4])
    print(f'\n{"Item":<{w}}  {"Qty":>5}  {"Each":>9}  {"Total":>11}  To')
    print('-' * (w + 38))
    total = 0
    for name, q, p, i in rows:
        total += q * p
        print(f'{name:<{w}}  {q:>5}  {p:>9,}  {q * p:>11,}  {"vend" if db.mode(i) == "vend" else "npc"}')
    print('-' * (w + 38))
    print(f'{"TOTAL":<{w}}  {sum(r[1] for r in rows):>5}  {"":>9}  {total:>11,} z')
    if pct: print(f'(NPC items include +{pct:g}% overcharge)')

if __name__ == '__main__':
    main()
