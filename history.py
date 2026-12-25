"""Saved runs: snapshot the current loot + profit, browse past runs, compare two of them."""
import json, re, shutil, subprocess, time
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget)

import rocalc as rc
from ui_common import HeaderSort, item_icon

RUNS_DIR = rc.DATA / 'runs'
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
GREEN, RED, GREY = QColor('#16a34a'), QColor('#dc2626'), QColor('#6b7280')
ALL, NONE = '\x00all', '\x00none'       # category filter values (real categories are plain text)


# ───────────────────────────── storage ─────────────────────────────

def parse_duration(text):
    """'45' -> 45, '1:30' -> 90, '1h30m' / '1h 30' / '2h' -> minutes. Empty/invalid -> None."""
    t = text.strip().lower().replace(' ', '')
    if not t: return None
    m = re.fullmatch(r'(\d+):(\d{1,2})', t)
    if m: return int(m.group(1)) * 60 + int(m.group(2))
    m = re.fullmatch(r'(?:(\d+(?:\.\d+)?)h)?(?:(\d+)m?)?', t)
    if m and (m.group(1) or m.group(2)):
        return int(float(m.group(1) or 0) * 60) + int(m.group(2) or 0)
    return None

def fmt_duration(minutes):
    if not minutes: return ''
    h, m = divmod(int(minutes), 60)
    return f'{h}h {m:02d}m' if h else f'{m}m'

def per_hour(total, minutes):
    return int(total * 60 / minutes) if minutes else None

def save_run(db, res, name, duration_min, notes, category=''):
    """Write runs/<id>/run.json and copy the screenshots next to it."""
    rid = time.strftime('%Y%m%d_%H%M%S')
    d = RUNS_DIR / rid
    n = 1
    while d.exists():
        d = RUNS_DIR / f'{rid}_{n}'; n += 1
    (d / 'shots').mkdir(parents=True)
    shots = []
    for kind in ('shots', 'before_shots'):
        for i, src in enumerate(res.get(kind, [])):
            if not Path(src).exists(): continue
            dst = d / 'shots' / f'{"before_" if kind == "before_shots" else ""}{i + 1:02d}{Path(src).suffix.lower()}'
            shutil.copy2(src, dst); shots.append(dst.name)
    pct = res['overcharge_pct']
    run = {
        'id': d.name,
        'name': name or time.strftime('%Y-%m-%d %H:%M'),
        'saved': time.strftime('%Y-%m-%d %H:%M'),
        'duration_min': duration_min,
        'notes': notes,
        'category': category,
        'overcharge_lv': res['overcharge_lv'], 'overcharge_pct': pct,
        'items': [{'id': i, 'name': db.name(i), 'qty': q, 'mode': db.mode(i),
                   'price': db.price(i), 'price_oc': db.price_oc(i, pct)} for i, q in res['rows']],
        'ignored': res['ignored'],
        'totals': res['totals'],
        'shots': shots,
    }
    (d / 'run.json').write_text(encoding='utf-8', data=json.dumps(run, indent=1))
    return run

def load_runs():
    runs = []
    for f in sorted(RUNS_DIR.glob('*/run.json')) if RUNS_DIR.exists() else []:
        try: runs.append(json.loads(f.read_text(encoding='utf-8')))
        except Exception: pass
    runs.sort(key=lambda r: r['id'], reverse=True)      # newest first
    return runs

def categories(runs=None):
    """Every category used so far, most used first."""
    n = {}
    for r in runs if runs is not None else load_runs():
        c = r.get('category') or ''
        if c: n[c] = n.get(c, 0) + 1
    return sorted(n, key=lambda c: (-n[c], c.lower()))

def in_category(run, cat):
    if cat in (None, ALL): return True
    if cat == NONE: return not run.get('category')
    return (run.get('category') or '').lower() == cat.lower()

def category_combo(runs, current=ALL):
    """'Show:' filter: All runs / each category (with count) / No category."""
    cb = QComboBox()
    fill_category_combo(cb, runs, current)
    return cb

def fill_category_combo(cb, runs, current):
    cb.blockSignals(True); cb.clear()
    cb.addItem(f'All runs ({len(runs)})', ALL)
    for c in categories(runs):
        cb.addItem(f'{c} ({sum(1 for r in runs if in_category(r, c))})', c)
    nn = sum(1 for r in runs if not r.get('category'))
    if nn and cb.count() > 1: cb.addItem(f'No category ({nn})', NONE)
    i = cb.findData(current)
    cb.setCurrentIndex(i if i >= 0 else 0)
    cb.blockSignals(False)

def write_run(run):
    (RUNS_DIR / run['id'] / 'run.json').write_text(encoding='utf-8', data=json.dumps(run, indent=1))

def valued(run, db, current, pct_now):
    """Items + total of a run, either as saved or re-priced with today's prices/modes/Overcharge."""
    if not current:
        return {it['id']: (it['qty'], it['price_oc']) for it in run['items']}, run['totals']['total']
    out = {}
    for it in run['items']:
        i = it['id']
        if i in db.items and db.ignored(i): continue
        out[i] = (it['qty'], db.price_oc(i, pct_now) if i in db.items else it['price_oc'])
    return out, sum(q * p for q, p in out.values())


# ───────────────────────────── save dialog ─────────────────────────────

class SaveRunDialog(QDialog):
    def __init__(self, parent, total, clear_default=True, category=''):
        super().__init__(parent)
        self.setWindowTitle('Save run')
        lay = QFormLayout(self)
        lay.addRow(QLabel(f'<span style="font-size:14pt"><b>{total:,} z</b></span>'))
        self._name = QLineEdit(); self._name.setPlaceholderText(time.strftime('%Y-%m-%d %H:%M') + '  (default)')
        self._dur = QLineEdit(); self._dur.setPlaceholderText('optional: 45, 1:30, 1h30 → shows zeny/hour')
        self._notes = QLineEdit(); self._notes.setPlaceholderText('optional: map, party, buffs…')
        self._cat = QComboBox(); self._cat.setEditable(True)
        self._cat.addItems([''] + categories())
        self._cat.lineEdit().setPlaceholderText('optional: Endless Tower, Dungeon… (pick or type new)')
        self._cat.setCurrentText(category or '')
        lay.addRow('Name', self._name)
        lay.addRow('Category', self._cat)
        lay.addRow('Duration', self._dur)
        lay.addRow('Notes', self._notes)
        self._clear = QCheckBox('Start a new run after saving (clear the screenshots)')
        self._clear.setChecked(clear_default)
        lay.addRow(self._clear)
        self._err = QLabel(); self._err.setStyleSheet('color:#dc2626'); lay.addRow(self._err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.check); bb.rejected.connect(self.reject)
        lay.addRow(bb)
        self.resize(460, 0)

    def check(self):
        if self._dur.text().strip() and parse_duration(self._dur.text()) is None:
            self._err.setText('Duration not understood. Try 45, 1:30 or 1h30.'); return
        self.accept()

    def name(self): return self._name.text().strip()
    def duration_min(self): return parse_duration(self._dur.text())
    def notes(self): return self._notes.text().strip()
    def category(self):
        c = ' '.join(self._cat.currentText().split())
        same = [x for x in categories() if x.lower() == c.lower()]      # keep the existing spelling
        return same[0] if same else c
    def clear_after(self): return self._clear.isChecked()


# ───────────────────────────── history window ─────────────────────────────

def icon(iid):
    return item_icon(iid, 32)

def item(text='', align=None, color=None, bold=False, sort=None):
    it = QTableWidgetItem(text)
    if align: it.setTextAlignment(align)
    if color: it.setForeground(color)
    if bold: f = it.font(); f.setBold(True); it.setFont(f)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it

def signed(n, pct=None):
    s = f'{n:+,}' if n else '±0'
    if pct is not None: s += f'  ({pct:+.0f}%)'
    return s


class HistoryWindow(QWidget):
    COLS = ['Date', 'Name', 'Category', 'Time', 'Loot qty', 'NPC', 'Vend', 'Total (z)', 'Zeny / hour', 'Notes']

    def __init__(self, db, pct_now):
        super().__init__(None, Qt.WindowType.Window)
        self.db, self.pct_now = db, pct_now
        self.setWindowTitle(f'{rc.APP_NAME} — Run history')
        self.resize(1150, 720)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel('<b>Show</b>'))
        self.cat = category_combo([]); self.cat.setMinimumWidth(200)
        self.cat.setToolTip('All runs, or only the runs of one category (set it when saving, or with "Set category…")')
        self.cat.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.cat); top.addSpacing(16)
        top.addWidget(QLabel('Select one run to see its loot, or <b>two runs</b> (Ctrl+click) to compare.'))
        top.addStretch()
        top.addWidget(QLabel('Value with:'))
        self.as_saved = QRadioButton('prices when saved'); self.as_saved.setChecked(True)
        self.today = QRadioButton("today's prices")
        self.today.setToolTip("Re-price every run with your current prices, NPC/VEND choices and Overcharge,\n"
                              "so runs are compared on loot only, not on price changes.")
        for b in (self.as_saved, self.today): b.toggled.connect(self.refresh); top.addWidget(b)
        lay.addLayout(top)

        self.runs = QTableWidget(0, len(self.COLS))
        self.runs.setHorizontalHeaderLabels(self.COLS)
        self.runs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.runs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.runs.verticalHeader().setVisible(False)
        hh = self.runs.horizontalHeader()
        for c in range(len(self.COLS)): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        self.runs.itemSelectionChanged.connect(self.show_selection)
        self.runs.cellDoubleClicked.connect(lambda r, c: self.rename())
        self.sorter = HeaderSort(self.runs, self.refresh, text_cols=(1, 2, 9))

        btns = QHBoxLayout()
        for text, fn in (('Rename / edit…', self.rename), ('Set category…', self.set_category),
                         ('Open screenshots', self.open_folder), ('Delete', self.delete)):
            b = QPushButton(text); b.clicked.connect(fn); btns.addWidget(b)
        btns.addStretch()
        self.best = QLabel(); self.best.setStyleSheet('color:#6b7280'); btns.addWidget(self.best)
        topw = QWidget(); tl = QVBoxLayout(topw); tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.runs); tl.addLayout(btns)

        self.summary = QLabel(); self.summary.setTextFormat(Qt.TextFormat.RichText); self.summary.setWordWrap(True)
        self.detail = QTableWidget(0, 0)
        self.detail.verticalHeader().setVisible(False)
        self.detail.verticalHeader().setDefaultSectionSize(36)
        self.dsorter = HeaderSort(self.detail, self.show_selection, text_cols=(1,))
        botw = QWidget(); bl = QVBoxLayout(botw); bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(self.summary); bl.addWidget(self.detail)

        split = QSplitter(Qt.Orientation.Vertical); split.addWidget(topw); split.addWidget(botw)
        split.setSizes([300, 420])
        lay.addWidget(split)
        self.data = []
        self._last_layout = None
        self.changed = lambda: None

    # ── runs list ──
    def reload(self):
        self.data = load_runs()
        fill_category_combo(self.cat, self.data, self.cat.currentData() or ALL)
        self.refresh()

    def show_category(self, cat):
        i = self.cat.findData(cat)
        if i >= 0: self.cat.setCurrentIndex(i)

    def value(self, run):
        return valued(run, self.db, self.today.isChecked(), self.pct_now())

    def refresh(self):
        sel = {self.data_view[r.row()]['id'] for r in self.runs.selectionModel().selectedRows()} \
            if getattr(self, 'data_view', None) else set()
        rows = []
        cat = self.cat.currentData() or ALL
        for run in self.data:
            if not in_category(run, cat): continue
            items, total = self.value(run)
            rows.append((run, items, total))
        rows = self.sorter.apply(rows, {
            0: lambda x: x[0]['id'], 1: lambda x: x[0]['name'].lower(), 2: lambda x: (x[0].get('category') or '~').lower(),
            3: lambda x: x[0].get('duration_min') or 0,
            4: lambda x: len(x[1]), 5: lambda x: x[0]['totals']['npc'], 6: lambda x: x[0]['totals']['vend'],
            7: lambda x: x[2], 8: lambda x: per_hour(x[2], x[0].get('duration_min')) or 0,
            9: lambda x: x[0].get('notes', '').lower()})
        self.data_view = [r[0] for r in rows]
        self.runs.blockSignals(True)
        self.runs.clearSelection()
        self.runs.setRowCount(len(rows))
        best_total = max((t for _, _, t in rows), default=0)
        best_ph = max((per_hour(t, r.get('duration_min')) or 0 for r, _, t in rows), default=0)
        for i, (run, items, total) in enumerate(rows):
            ph = per_hour(total, run.get('duration_min'))
            cells = [item(run['saved'], color=GREY), item(run['name'], bold=True),
                     item(run.get('category') or '—', color=None if run.get('category') else GREY),
                     item(fmt_duration(run.get('duration_min')), RIGHT),
                     item(f'{sum(q for q, _ in items.values()):,}', RIGHT),
                     item(f'{run["totals"]["npc"]:,}', RIGHT), item(f'{run["totals"]["vend"]:,}', RIGHT),
                     item(f'{total:,}', RIGHT, GREEN if total == best_total and len(rows) > 1 else None, True),
                     item(f'{ph:,}' if ph else '—', RIGHT, GREEN if ph and ph == best_ph and len(rows) > 1 else None),
                     item(run.get('notes', ''), color=GREY)]
            if self.today.isChecked():
                cells[5] = item('', RIGHT); cells[6] = item('', RIGHT)
            for c, it in enumerate(cells): self.runs.setItem(i, c, it)
            if run['id'] in sel:
                sm = self.runs.selectionModel()
                sm.select(self.runs.model().index(i, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
        self.runs.blockSignals(False)
        for c in (5, 6): self.runs.setColumnHidden(c, self.today.isChecked())
        self.runs.setColumnHidden(2, cat not in (ALL, NONE) or not categories(self.data))
        self.best.setText(f'{len(rows)} run(s)' + (f' · best total {best_total:,} z' if rows else '')
                          + (f' · best {best_ph:,} z/h' if best_ph else ''))
        self.show_selection()

    def select_run(self, rid):
        if not any(r['id'] == rid for r in self.data_view): self.show_category(ALL)   # filtered out: show all
        for i, run in enumerate(self.data_view):
            if run['id'] == rid:
                self.runs.clearSelection(); self.runs.selectRow(i); self.runs.scrollToItem(self.runs.item(i, 0))
                return

    def selected(self):
        rows = sorted(r.row() for r in self.runs.selectionModel().selectedRows())
        return [self.data_view[r] for r in rows]

    # ── detail / compare ──
    def show_selection(self):
        sel = self.selected()
        if len(sel) == 1: self.show_one(sel[0])
        elif len(sel) == 2:
            a, b = sorted(sel, key=lambda r: r['id'])        # older = A, newer = B
            self.show_compare(a, b)
        else:
            self.detail.setRowCount(0); self.detail.setColumnCount(0)
            self._last_layout = None          # columns are gone: rebuild them on the next selection
            self.summary.setText('<span style="color:#6b7280">Select one run, or two runs to compare.</span>'
                                 if not sel else '<span style="color:#6b7280">Select only two runs to compare.</span>')

    def _setup_detail(self, headers):
        if self._last_layout != tuple(headers):
            self.detail.setColumnCount(len(headers))
            self.detail.setHorizontalHeaderLabels(headers)
            hh = self.detail.horizontalHeader()
            for c in range(len(headers)): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            self._last_layout = tuple(headers)
            self.dsorter.col = None
            hh.setSortIndicatorShown(False)

    def show_one(self, run):
        items, total = self.value(run)
        ph = per_hour(total, run.get('duration_min'))
        oc = f'Overcharge +{run["overcharge_pct"]}%' if run.get('overcharge_pct') else 'no Overcharge'
        self.summary.setText(
            f'<span style="font-size:14pt"><b>{run["name"]}</b></span> &nbsp; <span style="color:#6b7280">{run["saved"]}'
            f'{" · " + fmt_duration(run.get("duration_min")) if run.get("duration_min") else ""} · {oc}'
            f'{" · " + run["notes"] if run.get("notes") else ""}</span><br>'
            f'<span style="font-size:16pt"><b>{total:,} z</b></span>'
            + (f' &nbsp; <span style="font-size:12pt">{ph:,} z/hour</span>' if ph else ''))
        self._setup_detail(['', 'Item', 'Qty', 'Sold to', 'Each (z)', 'Total (z)'])
        names = {it['id']: it for it in run['items']}
        rows = [(i, q, p) for i, (q, p) in items.items()]
        rows = self.dsorter.apply(rows, {1: lambda x: names[x[0]]['name'].lower(), 2: lambda x: x[1],
                                         3: lambda x: names[x[0]]['mode'], 4: lambda x: x[2], 5: lambda x: x[1] * x[2]})
        self.detail.setRowCount(len(rows))
        for r, (i, q, p) in enumerate(rows):
            it = names[i]
            ic = item(); ic.setData(Qt.ItemDataRole.DecorationRole, icon(i))
            mode = it['mode'] if not self.today.isChecked() or i not in self.db.items else self.db.mode(i)
            cells = [ic, item(f'{it["name"]}  #{i}'), item(f'{q:,}', RIGHT),
                     item('VEND' if mode == 'vend' else 'NPC', color=QColor('#a855f7') if mode == 'vend' else GREY),
                     item(f'{p:,}', RIGHT), item(f'{q * p:,}', RIGHT, bold=True)]
            for c, x in enumerate(cells): self.detail.setItem(r, c, x)

    def show_compare(self, a, b):
        ia, ta = self.value(a)
        ib, tb = self.value(b)
        pa, pb = per_hour(ta, a.get('duration_min')), per_hour(tb, b.get('duration_min'))
        d = tb - ta
        pct = (d / ta * 100) if ta else None
        col = '#16a34a' if d > 0 else '#dc2626' if d < 0 else '#6b7280'
        line_ph = ''
        if pa and pb:
            dph = pb - pa
            c2 = '#16a34a' if dph > 0 else '#dc2626' if dph < 0 else '#6b7280'
            line_ph = (f'<br>Zeny/hour: {pa:,} → {pb:,} &nbsp; <b style="color:{c2}">{signed(dph, dph / pa * 100)}</b>'
                       f' <span style="color:#6b7280">(fair comparison when run lengths differ)</span>')
        self.summary.setText(
            f'<b>A</b> {a["name"]} <span style="color:#6b7280">({a["saved"]})</span>: <b>{ta:,} z</b>'
            f' &nbsp;→&nbsp; <b>B</b> {b["name"]} <span style="color:#6b7280">({b["saved"]})</span>: <b>{tb:,} z</b>'
            f'<br><span style="font-size:16pt"><b style="color:{col}">{signed(d, pct)}</b></span>' + line_ph)
        self._setup_detail(['', 'Item', 'Qty A', 'Qty B', 'Δ Qty', 'Total A', 'Total B', 'Δ Total'])
        names = {it['id']: it['name'] for it in a['items'] + b['items']}
        ids = list(dict.fromkeys([it['id'] for it in a['items']] + [it['id'] for it in b['items']]))
        ids = [i for i in ids if i in ia or i in ib]
        def nums(i):
            qa, pa_ = ia.get(i, (0, 0)); qb, pb_ = ib.get(i, (0, 0))
            return qa, qb, qa * pa_, qb * pb_
        ids = self.dsorter.apply(ids, {1: lambda i: names[i].lower(), 2: lambda i: nums(i)[0], 3: lambda i: nums(i)[1],
                                       4: lambda i: nums(i)[1] - nums(i)[0], 5: lambda i: nums(i)[2],
                                       6: lambda i: nums(i)[3], 7: lambda i: nums(i)[3] - nums(i)[2]})
        self.detail.setRowCount(len(ids))
        for r, i in enumerate(ids):
            qa, qb, va, vb = nums(i)
            ic = item(); ic.setData(Qt.ItemDataRole.DecorationRole, icon(i))
            dq, dv = qb - qa, vb - va
            cells = [ic, item(f'{names[i]}  #{i}'), item(f'{qa:,}' if qa else '—', RIGHT, None if qa else GREY),
                     item(f'{qb:,}' if qb else '—', RIGHT, None if qb else GREY),
                     item(signed(dq), RIGHT, GREEN if dq > 0 else RED if dq < 0 else GREY),
                     item(f'{va:,}', RIGHT), item(f'{vb:,}', RIGHT),
                     item(signed(dv), RIGHT, GREEN if dv > 0 else RED if dv < 0 else GREY, bold=True)]
            for c, x in enumerate(cells): self.detail.setItem(r, c, x)

    # ── actions ──
    def rename(self):
        sel = self.selected()
        if len(sel) != 1: return
        run = sel[0]
        dlg = SaveRunDialog(self, self.value(run)[1]); dlg.setWindowTitle('Edit run'); dlg._clear.hide()
        dlg._name.setText(run['name']); dlg._dur.setText(fmt_duration(run.get('duration_min')).replace(' ', ''))
        dlg._notes.setText(run.get('notes', ''))
        dlg._cat.setCurrentText(run.get('category') or '')
        if not dlg.exec(): return
        run['name'] = dlg.name() or run['name']
        run['category'] = dlg.category()
        run['duration_min'] = dlg.duration_min()
        run['notes'] = dlg.notes()
        write_run(run); self.reload(); self.changed()

    def set_category(self):
        sel = self.selected()
        if not sel: return
        cats = [''] + categories(self.data)
        cur = sel[0].get('category') or ''
        c, ok = QInputDialog.getItem(self, 'Set category', f'Category for {len(sel)} run(s)\n'
                                     '(pick one, type a new one, or leave empty for none):',
                                     cats, cats.index(cur) if cur in cats else 0, True)
        if not ok: return
        c = ' '.join(c.split())
        same = [x for x in cats if x and x.lower() == c.lower()]
        for r in sel: r['category'] = same[0] if same else c; write_run(r)
        self.reload(); self.changed()

    def delete(self):
        sel = self.selected()
        if not sel: return
        names = ', '.join(r['name'] for r in sel)
        if QMessageBox.question(self, 'Delete run', f'Delete {len(sel)} run(s)?\n{names}') != QMessageBox.StandardButton.Yes:
            return
        for r in sel: shutil.rmtree(RUNS_DIR / r['id'], ignore_errors=True)
        self.reload(); self.changed()

    def open_folder(self):
        sel = self.selected()
        if len(sel) == 1:
            rc.open_path(RUNS_DIR / sel[0]['id'] / 'shots')


class RecentRuns(QWidget):
    """Small panel: last runs, change vs the run before, and how the current loot compares."""
    SHOW = 8

    def __init__(self, on_open, category=ALL, on_category=lambda c: None):
        super().__init__()
        self.on_open, self.on_category = on_open, on_category
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.addWidget(QLabel('<b>Recent runs</b>'))
        self.cat = category_combo([], category)
        self.cat.setToolTip('Compare with all runs, or only with one category (e.g. the map you farm now).\n'
                            'New runs are saved in this category by default.')
        self.cat.currentIndexChanged.connect(self._cat_changed)
        head.addWidget(self.cat, 1)
        more = QPushButton('All runs…'); more.setFlat(True); more.clicked.connect(lambda: on_open(None))
        head.addWidget(more)
        lay.addLayout(head)
        self._want = category
        self.now = QLabel(); self.now.setTextFormat(Qt.TextFormat.RichText); self.now.setWordWrap(True)
        lay.addWidget(self.now)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Run', 'Total (z)', 'vs prev'])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(lambda r, c: self.on_open(self.ids[r]))
        self.table.setToolTip('Double-click a run to open it in Run history')
        lay.addWidget(self.table)
        self.ids, self.runs = [], []
        self.reload()

    def category(self):
        c = self.cat.currentData()
        return c if c not in (None, ALL, NONE) else ''

    def _cat_changed(self):
        self._want = self.cat.currentData() or ALL
        self.on_category(self._want)
        self.reload(self._current)

    def reload(self, current_total=None):
        self._current = current_total
        everything = load_runs()
        fill_category_combo(self.cat, everything, self._want)
        self.cat.setVisible(self.cat.count() > 1)
        self.runs = [r for r in everything if in_category(r, self.cat.currentData())]
        shown = self.runs[:self.SHOW]
        self.ids = [r['id'] for r in shown]
        self.table.setRowCount(len(shown))
        for i, run in enumerate(shown):
            total = run['totals']['total']
            prev = self.runs[i + 1]['totals']['total'] if i + 1 < len(self.runs) else None
            name = item(run['name'], bold=True)
            name.setToolTip(f'{run["saved"]}' + (f' · {fmt_duration(run["duration_min"])}' if run.get('duration_min') else '')
                            + (f' · {run["notes"]}' if run.get('notes') else ''))
            ph = per_hour(total, run.get('duration_min'))
            tot = item(f'{total:,}', RIGHT); tot.setToolTip(f'{ph:,} z/hour' if ph else '')
            if prev is None:
                dv = item('—', RIGHT, GREY)
            else:
                d = total - prev
                dv = item((f'▲ {d / prev * 100:.0f}%' if d > 0 else f'▼ {-d / prev * 100:.0f}%' if d < 0 else '=')
                          if prev else signed(d), RIGHT, GREEN if d > 0 else RED if d < 0 else GREY)
                dv.setToolTip(f'{signed(d)} z vs the run before')
            for c, x in enumerate((name, tot, dv)): self.table.setItem(i, c, x)
        self.set_current(current_total)

    def set_current(self, total):
        self._current = total
        if not self.runs:
            self.now.setText('<span style="color:#6b7280">No saved runs yet. Use "Save run…" after a run.</span>'); return
        if not total:
            self.now.setText(f'<span style="color:#6b7280">{len(self.runs)} saved run(s).</span>'); return
        last = self.runs[0]['totals']['total']
        best = max(r['totals']['total'] for r in self.runs)
        avg = sum(r['totals']['total'] for r in self.runs) // len(self.runs)
        def cmp(ref, label):
            d = total - ref
            col = '#16a34a' if d > 0 else '#dc2626' if d < 0 else '#6b7280'
            pct = f' ({d / ref * 100:+.0f}%)' if ref else ''
            return f'{label}: <b style="color:{col}">{signed(d)}{pct}</b>'
        self.now.setText(f'This loot <b>{total:,} z</b> vs<br>' + ' · '.join(
            [cmp(last, 'last'), cmp(avg, 'avg'), cmp(best, 'best')]))
