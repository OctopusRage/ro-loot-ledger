# Loot Ledger

Loot & profit tracker for **Ragnarok Online**. Paste or drop a screenshot of your inventory: every item and
stack size is recognised automatically, priced (NPC sell + Overcharge, or your own vending price), and totalled.
Save each farming run and compare it with your past runs.

Works offline after the first start. No AI, no accounts: plain pixel matching against the official item icons.

**[⬇ Download (Windows .exe / Linux)](https://github.com/OctopusRage/ro-loot-ledger/releases/latest)** ·
**[▶ Watch the 40-second demo](https://github.com/OctopusRage/ro-loot-ledger/releases/latest/download/loot-ledger-demo.mp4)**

<p align="center"><img src="assets/icon-512.png" width="128" alt="Loot Ledger icon"></p>

## Quick start (no install needed)

1. Download **`LootLedger-windows.exe`** (or `LootLedger-linux-x86_64`) from
   [Releases](https://github.com/OctopusRage/ro-loot-ledger/releases/latest).
2. Run it. If Windows shows *"Windows protected your PC"*, click **More info → Run anyway**
   (the exe just isn't code-signed).
3. The first start downloads the item icons once (internet needed, 1-3 minutes). After that it works offline.
4. Open your inventory in game, take a screenshot, then **drag it in** or press **Ctrl+V**.

<details>
<summary><b>🇮🇩 Bahasa Indonesia</b></summary>

1. **Gak perlu install.** Download **`LootLedger-windows.exe`** (atau `LootLedger-linux-x86_64`) dari
   [Releases](https://github.com/OctopusRage/ro-loot-ledger/releases/latest).
2. Langsung run. Kalau muncul *"Windows protected your PC"*, klik **More info → Run anyway**
   (exe-nya cuma belum di-sign, aman).
3. Pertama kali buka, app download icon item dulu (butuh internet, 1-3 menit, sekali doang). Habis itu bisa offline.
4. Buka inventory di game, screenshot, terus **drag ke app** atau **Ctrl+V**.
5. Harga vending sendiri: double-click kolom harga, atau buka **My prices**. Simpan hasil farming pakai **Save run**.

</details>

## Download & run

Grab the latest build from **[Releases](https://github.com/OctopusRage/ro-loot-ledger/releases/latest)**:

| System  | File                          | Run                                                     |
|---------|-------------------------------|---------------------------------------------------------|
| Windows | `LootLedger-windows.exe`      | double-click (SmartScreen: *More info → Run anyway*)    |
| Linux   | `LootLedger-linux-x86_64`     | `chmod +x LootLedger-linux-x86_64 && ./LootLedger-linux-x86_64` |

On Linux the first start also adds **Loot Ledger** (with its icon) to your app menu.

**First start** downloads the item icons once (about 6,000 tiny images from Divine Pride, 1-3 minutes).

Your data (prices, runs, labels, settings) is kept in:
- Windows: `%APPDATA%\LootLedger`
- Linux: `~/.local/share/loot-ledger`

## Using it

- **Screenshots**: drag & drop, click the box to browse, or **Ctrl+V** (Win+Shift+S / PrtScn on Windows).
  The game's own screenshot key (JPG) works too. Game UI must be at normal (100%) size.
- **Before farming** (optional): drop your before-shots there to count only what you gained.
- **Match**: `auto` = identified from the icon. `auto · N look-alikes` = other items share that icon (e.g. cards);
  double-click the item to pick the right one. Your pick is remembered (`yours`).
- **Needs you**: icons with no match (server custom items) — type the name once; unreadable numbers — type once.
- **Sell to**: per item **NPC** (NPC price + Overcharge) or **VEND** (your vending price, no Overcharge).
  Double-click a price to type it (numbers only, 0 = reset).
- **Ignore**: leave an item out of all totals (your own gear). Right-click a row for more.
- Items stay in inventory order; click a column header to sort (again = reverse, third = back).

### My prices
All your prices in one list, no screenshot needed: add any item, switch NPC/VEND, edit, ignore, remove.
"Updated" shows each price's age (orange = 7+ days old).
- **Export / share**: JSON, CSV (spreadsheet) or copy to clipboard (paste in Discord).
- **Import**: file or clipboard, with a preview (new / newer / older) before anything changes.
- **Reset all prices**: back to NPC prices, with an automatic backup you can import again.

### Runs
- **Save run**: name (default: date/time), optional duration for zeny/hour, notes. Optionally starts a new run.
- **Recent runs** panel: last runs with ▲/▼ vs the run before; how the loot on screen compares to last/avg/best.
- **Run history**: one run = its loot; Ctrl+click two runs = side-by-side compare. "Value with today's prices"
  compares loot only, not price changes.

## Prices

NPC prices come from rAthena's **pre-renewal** item database (`Sell`, or `Buy / 2`). Servers that change NPC
prices: set your own in My prices.

## Run from source

```
pip install -r requirements.txt
python gui.py                 # the app (also: --prices, --history)
python gui.py --scan shot.png # no window: print what a screenshot contains
python rocalc.py shot.png     # command line totals
python tests/check_samples.py # self-test on the sample screenshots
```

From source, your data is kept next to the code (set `LOOT_LEDGER_HOME` to use another folder).

### Maintenance
- Item DB: download `db/pre-re/item_db_{usable,etc,equip}.yml` from rathena/rathena into `db/`, then
  `python tools/build_db.py [path/to/System/itemInfo.lub]` (client file optional: adds the client's item names).
- Icons: `python tools/fetch_icons.py` (only fetches what's missing).
- App icon: `python tools/make_icon.py`.

### Build
`pip install -r requirements-dev.txt && pyinstaller loot-ledger.spec` → `dist/LootLedger(.exe)`.
Windows builds must be made on Windows; the GitHub workflow builds both and publishes a release when a `v*`
tag is pushed:
```
git tag v1.0.0 && git push --tags
```

## Credits
- Item data: [rAthena](https://github.com/rathena/rathena) (GPL-3.0) — so this project is GPL-3.0 too.
- Item icons: downloaded at first start from [Divine Pride](https://www.divine-pride.net); © Gravity Co.
- Ragnarok Online is a trademark of Gravity Co., Ltd. This is an unofficial fan tool.
