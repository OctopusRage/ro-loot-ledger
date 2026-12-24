"""Share price lists: export / import (JSON or CSV), with a preview before anything changes."""
import csv, io, json, time

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QMessageBox, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

FORMAT = 'loot-ledger-prices'
OLD_FORMATS = ('uaro-loot-prices',)   # still readable
CSV_COLS = ['id', 'name', 'mode', 'vend_price', 'npc_price', 'ignore', 'updated']


# ───────────────────────────── data ─────────────────────────────

def export_entries(db, include_ignored=False):
    out = []
    for i, e in db.my.items():
        if i not in db.items: continue
        if e.get('ignore') and not include_ignored and not (e.get('vend') or e.get('npc')): continue
        out.append({'id': i, 'name': db.name(i), 'mode': e.get('mode', 'npc'),
                    'vend': e.get('vend'), 'npc': e.get('npc'),
                    'ignore': bool(e.get('ignore')) if include_ignored else False,
                    'updated': e.get('updated')})
    return out

def to_json(entries, compact=False):
    data = {'format': FORMAT, 'version': 1, 'exported': time.strftime('%Y-%m-%d %H:%M'),
            'items': {str(e['id']): {k: v for k, v in e.items() if k != 'id' and v not in (None, False)}
                      for e in entries}}
    return json.dumps(data, separators=(',', ':')) if compact else json.dumps(data, indent=1)

def to_csv(entries):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLS)
    for e in entries:
        w.writerow([e['id'], e['name'], e['mode'], e['vend'] or '', e['npc'] or '',
                    'yes' if e.get('ignore') else '', e.get('updated') or ''])
    return buf.getvalue()

def _int(v):
    if v in (None, ''): return None
    try: return int(float(str(v).replace(',', '').replace('z', '').strip()))
    except ValueError: return None

def parse(text, db):
    """JSON (ours) or CSV -> list of entries. Items are matched by ID, or by name when there's no ID."""
    text = text.strip().lstrip('\ufeff')
    raw = []
    if text.startswith('{'):
        data = json.loads(text)
        items = data.get('items', data)
        for k, v in items.items():
            if isinstance(v, dict): raw.append({'id': k, **v})
            else: raw.append({'id': k, 'vend': v, 'mode': 'vend'})     # {"607": 70000} shorthand
    else:
        rows = list(csv.DictReader(io.StringIO(text)))
        for r in rows:
            r = {(k or '').strip().lower(): (v or '').strip() for k, v in r.items()}
            raw.append({'id': r.get('id'), 'name': r.get('name'), 'mode': r.get('mode') or None,
                        'vend': r.get('vend_price') or r.get('vend') or r.get('price'),
                        'npc': r.get('npc_price') or r.get('npc'),
                        'ignore': r.get('ignore', '').lower() in ('yes', 'true', '1', 'x'),
                        'updated': r.get('updated') or None})
    out, unknown = [], []
    for r in raw:
        iid = _int(r.get('id'))
        if iid not in db.items:
            iid = db.exact(r['name']) if r.get('name') else None
        if iid is None:
            unknown.append(r.get('name') or str(r.get('id'))); continue
        vend, npc = _int(r.get('vend')), _int(r.get('npc'))
        mode = (r.get('mode') or ('vend' if vend else 'npc')).lower()
        out.append({'id': iid, 'mode': 'vend' if mode.startswith('v') else 'npc', 'vend': vend, 'npc': npc,
                    'ignore': bool(r.get('ignore')), 'updated': r.get('updated')})
    return out, unknown

def status(db, e):
    """new / same / newer / older / different, comparing an imported entry with yours."""
    mine = db.my.get(e['id'])
    if not mine: return 'new'
    same = (mine.get('mode', 'npc') == e['mode'] and (mine.get('vend') or None) == e['vend']
            and (mine.get('npc') or None) == e['npc'] and bool(mine.get('ignore')) == e['ignore'])
    if same: return 'same'
    a, b = mine.get('updated') or '', e.get('updated') or ''
    if a and b: return 'newer' if b > a else 'older' if b < a else 'different'
    return 'different'

def apply(db, entries):
    for e in entries:
        cur = db.my.setdefault(e['id'], {})
        cur['mode'] = e['mode']
        cur['vend'] = e['vend']; cur['npc'] = e['npc']
        if e['ignore']: cur['ignore'] = True
        else: cur.pop('ignore', None)
        cur['updated'] = e.get('updated') or time.strftime('%Y-%m-%d')
    db._save()


# ───────────────────────────── dialogs ─────────────────────────────

class ExportDialog(QDialog):
    def __init__(self, parent, db):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle('Export my prices')
        lay = QVBoxLayout(self)
        n = len(export_entries(db, True))
        lay.addWidget(QLabel(f'<b>{n}</b> item(s) in your price list.'))
        self.ign = QCheckBox('Include my ignore list (usually personal: your own gear)')
        lay.addWidget(self.ign)
        self.msg = QLabel(); self.msg.setStyleSheet('color:#16a34a'); lay.addWidget(self.msg)
        row = QHBoxLayout()
        for text, fn in (('Save as file (JSON)…', self.save_json), ('Save as CSV (spreadsheet)…', self.save_csv),
                         ('Copy to clipboard', self.copy)):
            b = QDialogButtonBox(); btn = b.addButton(text, QDialogButtonBox.ButtonRole.ActionRole)
            btn.clicked.connect(fn); row.addWidget(b)
        lay.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close); close.rejected.connect(self.reject)
        lay.addWidget(close)

    def entries(self): return export_entries(self.db, self.ign.isChecked())

    def _save(self, text, ext, filt):
        name = f'loot-ledger-prices-{time.strftime("%Y%m%d")}.{ext}'
        path, _ = QFileDialog.getSaveFileName(self, 'Export prices', name, filt)
        if not path: return
        with open(path, 'w', encoding='utf-8', newline='') as f: f.write(text)
        self.msg.setText(f'Saved {len(self.entries())} item(s) to {path}')

    def save_json(self): self._save(to_json(self.entries()), 'json', 'Price list (*.json)')
    def save_csv(self): self._save(to_csv(self.entries()), 'csv', 'CSV (*.csv)')

    def copy(self):
        QApplication.clipboard().setText(to_json(self.entries(), compact=True))
        self.msg.setText(f'Copied {len(self.entries())} item(s). Paste it in Discord / chat; '
                         'your friend uses Import → From clipboard.')


class ImportDialog(QDialog):
    """Preview: what's new or different, tick what to take."""
    COLORS = {'new': '#16a34a', 'newer': '#2563eb', 'older': '#b45309', 'different': '#b45309', 'same': '#6b7280'}

    def __init__(self, parent, db, entries, unknown, source):
        super().__init__(parent)
        self.db, self.entries = db, entries
        self.setWindowTitle('Import prices')
        self.resize(900, 600)
        lay = QVBoxLayout(self)
        counts = {}
        for e in entries: counts[status(db, e)] = counts.get(status(db, e), 0) + 1
        info = f'<b>{len(entries)}</b> item(s) from {source}: ' + ', '.join(f'{n} {k}' for k, n in counts.items())
        if unknown: info += f'<br><span style="color:#b45309">Skipped {len(unknown)} unknown: {", ".join(unknown[:8])}</span>'
        lab = QLabel(info); lab.setWordWrap(True); lay.addWidget(lab)

        pick = QHBoxLayout(); pick.addWidget(QLabel('Take:'))
        self.r_new = QRadioButton('only new items')
        self.r_smart = QRadioButton('new + newer prices (recommended)')
        self.r_all = QRadioButton('everything (overwrite mine)')
        self.r_smart.setChecked(True)
        for r in (self.r_new, self.r_smart, self.r_all): r.toggled.connect(self.preset); pick.addWidget(r)
        pick.addStretch(); lay.addLayout(pick)

        self.table = QTableWidget(len(entries), 5)
        self.table.setHorizontalHeaderLabels(['Take', 'Item', 'Theirs', 'Yours now', 'Status'])
        hh = self.table.horizontalHeader()
        for c in range(5): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for r, e in enumerate(entries):
            st = status(db, e)
            take = QTableWidgetItem(); take.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            take.setData(Qt.ItemDataRole.UserRole, st)
            cells = [take, QTableWidgetItem(f'{db.name(e["id"])}  #{e["id"]}'),
                     QTableWidgetItem(self.describe(e)), QTableWidgetItem(self.describe(db.my.get(e['id']))),
                     QTableWidgetItem(st + (f'  ({e["updated"]})' if e.get('updated') else ''))]
            cells[4].setForeground(QColor(self.COLORS[st]))
            for c, it in enumerate(cells): self.table.setItem(r, c, it)
        lay.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText('Import ticked')
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.preset()

    @staticmethod
    def describe(e):
        if not e: return '—'
        parts = []
        if e.get('mode') == 'vend': parts.append(f'VEND {e["vend"]:,}' if e.get('vend') else 'VEND (no price)')
        else: parts.append(f'NPC {e["npc"]:,}' if e.get('npc') else 'NPC')
        if e.get('ignore'): parts.append('ignored')
        return ' · '.join(parts)

    def preset(self):
        take = {'new'} if self.r_new.isChecked() else {'new', 'newer'} if self.r_smart.isChecked() \
            else {'new', 'newer', 'older', 'different'}
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            st = it.data(Qt.ItemDataRole.UserRole)
            it.setCheckState(Qt.CheckState.Checked if st in take else Qt.CheckState.Unchecked)

    def chosen(self):
        return [e for r, e in enumerate(self.entries)
                if self.table.item(r, 0).checkState() == Qt.CheckState.Checked]


def import_from(parent, db, text, source):
    """Parse, preview, apply. Returns number of items imported (0 = nothing)."""
    try:
        entries, unknown = parse(text, db)
    except Exception as ex:
        QMessageBox.warning(parent, 'Import prices', f"Couldn't read that price list:\n{ex}"); return 0
    if not entries:
        QMessageBox.information(parent, 'Import prices', 'No known items found in it.'); return 0
    dlg = ImportDialog(parent, db, entries, unknown, source)
    if not dlg.exec(): return 0
    chosen = dlg.chosen()
    apply(db, chosen)
    return len(chosen)
