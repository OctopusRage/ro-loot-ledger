"""Build db/items.json from rAthena pre-renewal item_db (+ display names from your game client's itemInfo).

Usage: python3 tools/build_db.py [path/to/System/itemInfo*.lub]   (optional)

Prices: rAthena rule — Sell defaults to Buy/2, Buy defaults to Sell*2.
"""
import json, re, sys, yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'db'
ITEMINFO = None   # optional: path to your client's System/itemInfo*.lub (first argument)

items = {}
for f in ('item_db_usable.yml', 'item_db_etc.yml', 'item_db_equip.yml'):
    for it in yaml.safe_load((DB / f).read_text(encoding='utf-8'))['Body'] or []:
        buy, sell = it.get('Buy'), it.get('Sell')
        if buy is None and sell is None: buy = sell = 0
        elif sell is None: sell = buy // 2
        elif buy is None: buy = sell * 2
        items[it['Id']] = {'name': it['Name'], 'aegis': it['AegisName'], 'type': it.get('Type', ''),
                           'buy': buy, 'sell': sell}

# client names (often the same as rAthena, but server customs/renames show up here)
if len(sys.argv) > 1: ITEMINFO = Path(sys.argv[1])
if ITEMINFO and ITEMINFO.exists():
    txt = ITEMINFO.read_text('latin-1')
    starts = list(re.finditer(r'^\s*\[(\d+)\]\s*=\s*\{', txt, re.M))
    for n, m in enumerate(starts):
        i = int(m.group(1))
        body = txt[m.end():starts[n + 1].start() if n + 1 < len(starts) else len(txt)]
        name = re.search(r'(?<![A-Za-z])identifiedDisplayName\s*=\s*"([^"]*)"', body)
        if i in items and name:
            items[i]['client_name'] = re.sub(r'\^[0-9A-Fa-f]{6}', '', name.group(1)).strip()

json.dump({str(k): v for k, v in sorted(items.items())}, open(DB / 'items.json', 'w', encoding='utf-8'), indent=0)
print(len(items), 'items ->', DB / 'items.json')
