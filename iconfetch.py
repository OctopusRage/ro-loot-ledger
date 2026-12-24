"""Item icons: downloaded once from Divine Pride (public 24x24 icons), packed into db/icons.npz.

Not bundled with the app: they're the game's artwork, and fetching keeps the download small.
"""
import io, json, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

import rocalc as rc

URL = 'https://static.divine-pride.net/images/items/item/{}.png'
CACHE = rc.DATA / 'db' / 'item_icons'          # one png per item, so an interrupted download resumes


def _fetch(iid):
    p = CACHE / f'{iid}.png'
    if p.exists() or (CACHE / f'{iid}.none').exists(): return 'cached'
    for attempt in range(3):
        try:
            req = urllib.request.Request(URL.format(iid), headers={'User-Agent': 'Mozilla/5.0'})
            data = urllib.request.urlopen(req, timeout=20).read()
            Image.open(io.BytesIO(data)).verify()
            p.write_bytes(data); return 'ok'
        except urllib.error.HTTPError as e:
            if e.code == 404: (CACHE / f'{iid}.none').touch(); return 'missing'
        except Exception:
            pass
        time.sleep(1 + attempt)
    return 'failed'


def pack():
    ids, rgb, alpha = [], [], []
    for p in sorted(CACHE.glob('*.png'), key=lambda p: int(p.stem)):
        try: im = Image.open(p).convert('RGBA')
        except Exception: continue
        if im.size != (24, 24): im = im.resize((24, 24), Image.NEAREST)
        a = np.asarray(im)
        ids.append(int(p.stem)); rgb.append(a[..., :3]); alpha.append(a[..., 3] > 127)
    rc.REF_FILE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(rc.REF_FILE, ids=np.array(ids), rgb=np.array(rgb), alpha=np.array(alpha))
    return len(ids)


def download(progress=None, threads=12):
    """Fetch every item's icon, then pack. progress(done, total) is called as it goes.
    Returns (packed icons, failed downloads)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    ids = [int(k) for k in json.loads(rc.DB_FILE.read_text(encoding='utf-8'))]
    failed = 0
    with ThreadPoolExecutor(threads) as ex:
        for n, r in enumerate(ex.map(_fetch, ids), 1):
            failed += r == 'failed'
            if progress and (n % 25 == 0 or n == len(ids)): progress(n, len(ids))
    return pack(), failed


if __name__ == '__main__':
    n, failed = download(lambda d, t: print(f'\r{d}/{t}', end='', flush=True))
    print(f'\npacked {n} icons -> {rc.REF_FILE}' + (f' ({failed} failed, run again to retry)' if failed else ''))
