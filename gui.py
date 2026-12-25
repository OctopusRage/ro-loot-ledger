#!/usr/bin/env python3
"""Loot Ledger — loot & profit tracker for Ragnarok Online (drag & drop window).

Drop inventory screenshots on the left box (or Ctrl+V a screenshot from the clipboard).
Optional: drop "before farming" shots on the right box to count only what you gained.
New icons show up under "Label new items": type the name, press Enter, done forever.
Per item: sell to NPC (+Overcharge) or VEND at your price (saved to my_prices.json).
"""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path

import numpy as np
from PyQt6.QtCore import Qt, QStringListModel, QEvent, QObject, QTimer, QThread, pyqtSignal, QRegularExpression
from PyQt6.QtGui import QImage, QPixmap, QKeySequence, QFont, QColor, QIcon, QShortcut, QRegularExpressionValidator
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout, QTableWidget,
    QTableWidgetItem, QHeaderView, QLineEdit, QCompleter, QPushButton, QScrollArea, QFrame,
    QComboBox, QCheckBox, QFileDialog, QMenu, QMessageBox, QSplitter, QInputDialog, QAbstractItemView, QDialog, QListWidget,
    QListWidgetItem)

import rocalc as rc
from ui_common import HeaderSort, parse_zeny, PriceDelegate, item_icon
import history
import prices_io

APP_NAME = rc.APP_NAME
PASTE_DIR = rc.DATA / 'shots'
SETTINGS = rc.DATA / 'settings.json'
OVERCHARGE = [7, 9, 11, 13, 15, 17, 19, 21, 23, 24]   # pre-renewal Overcharge % by skill level
IMG_EXT = ('.png', '.bmp', '.jpg', '.jpeg', '.webp')
# styled once per table (per-button stylesheets are slow to re-create)
BUTTON_CSS = ('QPushButton#mode { padding: 3px 10px; font-weight: bold; border-radius: 6px;'
              ' background: #374151; color: #e5e7eb; }'
              'QPushButton#mode:checked { background: #7e22ce; color: white; }'
              'QPushButton#ign { padding: 3px 8px; border-radius: 6px; border: 1px solid #9ca3af; }'
              'QPushButton#ign:hover { border-color: #ef4444; color: #ef4444; }')


def view_of(e):
    """Picture of a slot for the UI: icon plus the whole number (older scans: the matching crop)."""
    return e.get('view', e['crop'][0])


def pixmap(crop, scale=2):
    c = np.ascontiguousarray(crop.astype(np.uint8))
    h, w, _ = c.shape
    img = QImage(c.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(img).scaled(w * scale, h * scale, transformMode=Qt.TransformationMode.FastTransformation)


class DropBox(QLabel):
    """Box that accepts dropped image files / images, or opens a file picker on click."""

    def __init__(self, title, on_files):
        super().__init__()
        self.title, self.on_files, self.files = title, on_files, []
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(110)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh(False)

    def refresh(self, hover):
        border = '#3b82f6' if hover else '#9ca3af'
        bg = '#eff6ff' if hover else '#f9fafb'
        self.setStyleSheet(f'QLabel {{ border: 2px dashed {border}; border-radius: 10px; background: {bg};'
                           f' color: #374151; padding: 8px; font-size: 13px; }}')
        names = ', '.join(Path(f).name for f in self.files[-4:])
        more = f' (+{len(self.files) - 4} more)' if len(self.files) > 4 else ''
        body = f'{len(self.files)} screenshot(s): {names}{more}' if self.files else 'drop screenshots here<br>or click to browse'
        self.setText(f'<b>{self.title}</b><br><span style="color:#6b7280">{body}</span>')

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction(); self.refresh(True)

    def dragLeaveEvent(self, e):
        self.refresh(False)

    def dropEvent(self, e):
        self.refresh(False)
        md, files = e.mimeData(), []
        for u in md.urls():
            p = u.toLocalFile()
            if p and Path(p).is_dir():
                files += sorted(str(x) for x in Path(p).iterdir() if x.suffix.lower() in IMG_EXT)
            elif p and p.lower().endswith(IMG_EXT):
                files.append(p)
        if not files and md.hasImage():
            files.append(save_image(md.imageData()))
        if files: self.on_files(self, files)

    def mousePressEvent(self, e):
        files, _ = QFileDialog.getOpenFileNames(self, 'Screenshots', str(Path.home()),
                                                'Images (*.png *.bmp *.jpg *.jpeg *.webp)')
        if files: self.on_files(self, files)


def image_hash(path):
    try:
        return hashlib.md5(rc.load(path).astype(np.uint8).tobytes()).hexdigest()   # pixels, not file bytes
    except Exception:
        return path


def save_image(img):
    PASTE_DIR.mkdir(exist_ok=True)
    p = PASTE_DIR / time.strftime('paste_%Y%m%d_%H%M%S.png')
    n = 1
    while p.exists():
        p = PASTE_DIR / time.strftime(f'paste_%Y%m%d_%H%M%S_{n}.png'); n += 1
    QImage(img).save(str(p))
    return str(p)


class ItemInput(QLineEdit):
    """Line edit with item-name autocomplete; emits the chosen item id via callback."""

    def __init__(self, win, on_pick, placeholder='type item name or ID, Enter', model=None, only=None):
        super().__init__()
        self.win, self.on_pick, self.only = win, on_pick, only
        self.setPlaceholderText(placeholder)
        comp = QCompleter(model or win.completer_model, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setMaxVisibleItems(12)
        comp.activated.connect(self.pick)
        self.setCompleter(comp)
        self.returnPressed.connect(lambda: self.pick(self.text()))

    def pick(self, text):
        m = re.search(r'\(#(\d+)\)\s*$', text)
        if m:
            iid = int(m.group(1))
        else:
            hits = self.win.db.search(text) if text.strip() else []
            if self.only: hits = [i for i in hits if self.only(i)]
            if len(hits) != 1:
                self.completer().setCompletionPrefix(text)
                self.completer().complete()
                return
            iid = hits[0]
        self.on_pick(iid)


class ScanWorker(QThread):
    done = pyqtSignal(dict)

    def __init__(self, files, icons, digits):
        super().__init__(); self.files, self.icons, self.digits = files, icons, digits

    def run(self):
        out = {}
        for p in self.files:
            try:
                out[p] = rc.scan(p, self.icons, self.digits)
            except Exception as ex:      # unreadable file etc.
                out[p] = None
                print(p, ex, file=sys.stderr)
        self.done.emit(out)


class Window(QWidget):
    def __init__(self, paths):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self.db, self.icons = rc.ItemDB(), rc.IconStore()
        self.digits = rc.load_digits()
        self.manual = {}      # (path, cx, cy) -> {'qty': str} / {'id': int}
        self.qty_fix = {}     # item id -> quantity you typed in the Qty column (this run only)
        self.extra = {}       # item id -> quantity of items you added by hand (this run only)
        self._new_paths = set()
        self._pending, self._worker = set(), None
        self.scans = {}       # path -> list of entries (None = no grid)
        self.hashes = {}      # drop box -> pixel hashes, to skip the same screenshot twice
        self.completer_model = QStringListModel(sorted(
            {f'{self.db.name(i)} (#{i})' for i in self.db.items}, key=str.lower))
        self.card_model = QStringListModel(sorted(
            {f'{self.db.name(i)} (#{i})' for i in self.db.items if self.is_card(i)}, key=str.lower))

        # ── left column: drops + options ──
        self.after_box = DropBox('Loot screenshots', self.add_files)
        self.before_box = DropBox('Before farming (optional)', self.add_files)
        clear = QPushButton('Clear all'); clear.clicked.connect(self.clear)
        prices_btn = QPushButton('My prices…  (update vending prices)'); prices_btn.clicked.connect(self.open_prices)
        self.show_ignored = QCheckBox('Show ignored items')
        self.show_ignored.setToolTip('Ignored items (your own gear etc.) never count in totals')
        self.show_ignored.toggled.connect(lambda: self.render())
        self.prices_win = None
        paste_btn = QPushButton('Paste screenshot  (Ctrl+V)'); paste_btn.clicked.connect(self.paste)
        add_btn = QPushButton('＋  Add item…  (not in a screenshot)'); add_btn.clicked.connect(self.open_add_item)
        add_btn.setToolTip('Search by name or item ID and add loot by hand (Ctrl+N)')
        QShortcut(QKeySequence('Ctrl+N'), self, self.open_add_item)
        self.settings = json.loads(SETTINGS.read_text(encoding='utf-8')) if SETTINGS.exists() else {}
        self.overcharge = QComboBox()
        self.overcharge.addItem('Off', 0)
        for lv, pct in enumerate(OVERCHARGE, 1): self.overcharge.addItem(f'Lv {lv}  (+{pct}%)', pct)
        self.overcharge.setCurrentIndex(self.settings.get('overcharge_lv', 10))   # default: Overcharge Lv 10
        self.overcharge.currentIndexChanged.connect(self.settings_changed)
        oc = QHBoxLayout(); oc.addWidget(QLabel('Overcharge')); oc.addWidget(self.overcharge)
        hint = QLabel('Items are identified automatically.\n'
                      'Double-click an item to change it.\n\n'
                      'Sell to: click NPC / VEND per item.\n'
                      '  NPC  = NPC price + Overcharge\n'
                      '  VEND = your vending price, no OC\n'
                      'Double-click a price or Qty to type it\n(numbers only; 0 = reset).\n'
                      'Choices are remembered.\n\n'
                      'Ignore = leave out of totals\n(your own gear). Right-click\na row for more.\n\n'
                      '+ Add item (Ctrl+N): loot that\nis not in a screenshot.\n\n'
                      'Ctrl+V pastes a screenshot.\nNPC prices: rAthena pre-renewal.')
        hint.setStyleSheet('color:#6b7280')
        self.status = QLabel(); self.status.setWordWrap(True); self.status.setStyleSheet('color:#b45309')
        left = QVBoxLayout()
        for w in (self.after_box, self.before_box): left.addWidget(w)
        left.addWidget(paste_btn); left.addWidget(add_btn); left.addLayout(oc); left.addWidget(prices_btn); left.addWidget(self.show_ignored); left.addWidget(clear); left.addWidget(hint); left.addWidget(self.status); left.addStretch()
        leftw = QWidget(); leftw.setLayout(left); leftw.setFixedWidth(280)

        # ── middle: results ──
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(['', 'Item', 'Match', 'Qty', 'Sell to', 'Price (z)', 'Overcharged',
                                              'Total (z)', 'Total OC (z)', ''])
        self.table.setStyleSheet(BUTTON_CSS)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        self._layout_key = None
        self.table.horizontalHeaderItem(4).setToolTip('Click to switch: sell to NPC (Overcharge applies) or VEND it')
        self.table.horizontalHeaderItem(5).setToolTip('Double-click to type a price (vending price for VEND items, '
                                                      'custom NPC price for NPC items). 0 = reset')
        self.sorter = HeaderSort(self.table, lambda: self.render(), text_cols=(1, 2, 4, 9))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3, 4, 5, 6, 7, 8, 9): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(58)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.table.itemChanged.connect(self.price_typed)
        self.price_delegate = PriceDelegate(self.table)
        self.table.setItemDelegateForColumn(5, self.price_delegate)
        self.qty_delegate = PriceDelegate(self.table, 'quantity, numbers only')
        self.table.setItemDelegateForColumn(3, self.qty_delegate)
        self._rendering = False
        self.table.cellDoubleClicked.connect(self.cell_clicked)
        self.row_slots = []
        self.total = QLabel('0 z')
        self.total.setTextFormat(Qt.TextFormat.RichText)
        self.total.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.save_btn = QPushButton('💾  Save run…'); self.save_btn.clicked.connect(self.save_run)
        self.save_btn.setEnabled(False)
        hist_btn = QPushButton('📈  Run history'); hist_btn.clicked.connect(self.open_history)
        self.history_win = None
        bottom = QHBoxLayout()
        bb = QVBoxLayout(); bb.addWidget(self.save_btn); bb.addWidget(hist_btn)
        bottom.addLayout(bb); bottom.addStretch(); bottom.addWidget(self.total)
        mid = QVBoxLayout(); mid.addWidget(self.table, 1); mid.addLayout(bottom, 0)
        midw = QWidget(); midw.setLayout(mid)

        # ── right: things to label ──
        self.todo = QVBoxLayout(); self.todo.addStretch()
        todow = QWidget(); todow.setLayout(self.todo)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(todow)
        self.todo_title = QLabel('<b>Needs you</b>')
        right = QVBoxLayout(); right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.todo_title); right.addWidget(scroll)
        needw = QWidget(); needw.setLayout(right)
        self.recent = history.RecentRuns(self.open_history, self.settings.get('recent_category', history.ALL),
                                         self.recent_category_changed)
        rightw = QSplitter(Qt.Orientation.Vertical); rightw.addWidget(needw); rightw.addWidget(self.recent)
        rightw.setSizes([330, 330])

        split = QSplitter(); split.addWidget(midw); split.addWidget(rightw); split.setSizes([760, 300])
        root = QHBoxLayout(self); root.addWidget(leftw); root.addWidget(split)

        if paths: self.add_files(self.after_box, paths)
        else: self.render()

    # ── input ──
    def add_files(self, box, files):
        new, dup = [], 0
        for f in files:
            h = image_hash(f)
            if h in self.hashes.get(id(box), set()):
                dup += 1
                if Path(f).parent == PASTE_DIR: Path(f).unlink(missing_ok=True)
                continue
            self.hashes.setdefault(id(box), set()).add(h); new.append(f)
        box.files += new
        self._new_paths.update(new)
        box.refresh(False)
        self.rescan(new)
        if dup: self.status.setText(f'Skipped {dup} screenshot(s) already added.')

    def paste(self):
        """Clipboard image (screenshot tool, browser 'copy image') or copied image files."""
        md = QApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in md.urls() if u.toLocalFile().lower().endswith(IMG_EXT)]
        if not files and md.hasImage():
            img = QApplication.clipboard().image()
            if not img.isNull(): files = [save_image(img)]
        if not files:
            self.status.setText('Clipboard has no image. Copy a screenshot first.'); return False
        self.add_files(self.after_box, files)
        return True

    def clear(self):
        for b in (self.after_box, self.before_box): b.files = []; b.refresh(False)
        self.scans.clear(); self.manual.clear(); self.hashes.clear(); self._pending.clear()
        self.qty_fix.clear(); self._new_paths.clear(); self.extra.clear()
        self.status.setText(''); self.render()

    # ── scanning ──
    def rescan(self, files=None):
        """Scan in a background thread so the window never freezes."""
        todo = list(files) if files else list(self.scans)
        self._pending.update(todo)
        if self._worker is None or not self._worker.isRunning():
            self._start_scan()

    def _start_scan(self):
        if not self._pending: return
        files, self._pending = sorted(self._pending, key=self._file_order), set()
        self.status.setText(f'Scanning {len(files)} screenshot(s)…')
        self._worker = ScanWorker(files, self.icons, self.digits)
        self._worker.done.connect(self._scan_done)
        self._worker.start()

    def _file_order(self, p):
        allf = self.after_box.files + self.before_box.files
        return allf.index(p) if p in allf else 1e9

    def _scan_done(self, results):
        live = set(self.after_box.files + self.before_box.files)
        self.scans.update({p: r for p, r in results.items() if p in live})   # ignore files cleared meanwhile
        for p in set(results) & self._new_paths:    # more of an item came in: its typed quantity is stale
            self._new_paths.discard(p)
            for e in results[p] or []:
                for i in e['ids'][:1]: self.qty_fix.pop(i, None)
        if self.status.text().startswith('Scanning'): self.status.setText('')
        self._layout_key = None                # icons may have changed: rebuild rows
        self.render()
        if self._pending: self._start_scan()

    def entries(self, files):
        """(key, entry, item id or None, qty) for every occupied slot."""
        for p in files:
            for e in self.scans.get(p) or []:
                k = (p, e['cx'], e['cy'])
                man = self.manual.get(k, {})
                iid = man.get('id') or (e['ids'][0] if e['ids'] else None)
                if not man.get('id') and self.card_slot(e) and self.last_card(): iid = self.last_card()
                yield k, e, iid, man.get('qty', e['qty'])

    # ── cards: every card has the same icon, so ask per slot (default: the card you named last) ──
    def is_card(self, iid):
        return self.db.items.get(iid, {}).get('type') == 'Card'

    def card_slot(self, e):
        return bool(e['ids']) and self.is_card(e['ids'][0])

    def last_card(self):
        i = self.settings.get('last_card')
        return i if i in self.db.items else None

    def open_add_item(self):
        AddItemDialog(self).exec()

    def add_extra(self, iid, n=1):
        self.extra[iid] = self.extra.get(iid, 0) + n
        self.render()
        r = next((r for r, (i, _) in enumerate(self.row_slots) if i == iid), None)
        if r is not None: self.table.scrollToItem(self.table.item(r, 1)); self.table.selectRow(r)

    def set_card(self, keys, iid):
        if not self.is_card(iid): return
        for k in keys: self.manual.setdefault(k, {}).update(id=iid, card=True)
        self.settings['last_card'] = iid
        SETTINGS.write_text(encoding='utf-8', data=json.dumps(self.settings))
        QTimer.singleShot(0, self.render)

    def totals(self, files):
        t = {}
        for k, e, iid, qty in self.entries(files):
            if iid and qty.isdigit(): t[iid] = t.get(iid, 0) + int(qty)
        return t

    # ── output ──
    def render(self):
        after, before = self.totals(self.after_box.files), self.totals(self.before_box.files)
        self._shot_ids = set(after)
        for i, q in self.extra.items(): after[i] = after.get(i, 0) + q
        gained = {i: q - before.get(i, 0) for i, q in after.items() if q - before.get(i, 0) > 0}
        self._read_qty = dict(gained)
        for i, q in self.qty_fix.items():
            if i in after: gained[i] = q
        show_ign = self.show_ignored.isChecked()
        n_ignored = sum(1 for i in gained if self.db.ignored(i))
        if not show_ign: gained = {i: q for i, q in gained.items() if not self.db.ignored(i)}
        pct = self.overcharge.currentData() or 0
        slots, order = {}, {}
        for k, e, iid, q in self.entries(self.after_box.files):
            if iid:
                slots.setdefault(iid, []).append((k, e)); order.setdefault(iid, len(order))
        # default: the order items appear in your screenshots; sorted only when a header is clicked
        rows = sorted(gained.items(), key=lambda kv: order.get(kv[0], 1e9))
        P = self.db
        rows = self.sorter.apply(rows, {
            1: lambda kv: P.name(kv[0]).lower(),
            2: lambda kv: (slots.get(kv[0]) or [(0, {'source': ''})])[0][1]['source'] or '',
            3: lambda kv: kv[1],
            4: lambda kv: P.mode(kv[0]),
            5: lambda kv: P.price(kv[0]),
            6: lambda kv: P.price_oc(kv[0], pct),
            7: lambda kv: kv[1] * P.price(kv[0]),
            8: lambda kv: kv[1] * P.price_oc(kv[0], pct),
            9: lambda kv: P.ignored(kv[0])})
        if self.table.state() == QAbstractItemView.State.EditingState:
            self._rendering = True; self.table.setCurrentItem(None)     # close a stale price box
        self._rendering = True
        layout_key = [iid for iid, _ in rows]
        rebuild = layout_key != self._layout_key
        self._layout_key = layout_key
        self.table.setUpdatesEnabled(False)
        if rebuild:
            self.table.setRowCount(0)
            self.table.setRowCount(len(rows))
        self.row_slots = []
        total = total_oc = npc_sum = vend_sum = 0
        for r, (iid, q) in enumerate(rows):
            sl = [x for x in slots.get(iid, []) if x[1]]
            self.row_slots.append((iid, sl))
            ign = self.db.ignored(iid)
            each, each_oc = self.db.price(iid), self.db.price_oc(iid, pct)
            if not ign:
                total += each * q; total_oc += each_oc * q
                if self.db.mode(iid) == 'vend' and self.db.vend_price(iid): vend_sum += each_oc * q
                else: npc_sum += each_oc * q
            self.fill_row(r, iid, q, sl, each, each_oc, ign, rebuild)
        self.table.setUpdatesEnabled(True)
        self._rendering = False
        lv = self.overcharge.currentIndex()
        self.last_result = {
            'overcharge_lv': lv, 'overcharge_pct': pct,
            'rows': [(iid, q) for iid, q in rows if not self.db.ignored(iid)],
            'ignored': sorted(i for i in after if self.db.ignored(i)),
            'totals': {'npc': npc_sum, 'vend': vend_sum, 'base': total, 'total': total_oc},
            'shots': list(self.after_box.files), 'before_shots': list(self.before_box.files)}
        self.save_btn.setEnabled(bool(self.last_result['rows']))
        if hasattr(self, 'recent'): self.recent.set_current(total_oc if self.last_result['rows'] else None)
        oc_name = f'Overcharge Lv {lv} (+{pct}%)' if pct else 'Overcharge off'
        self.table.horizontalHeaderItem(6).setText(f'Overcharged (+{pct}%)' if pct else 'Overcharged')
        ign_txt = f'  ·  {n_ignored} ignored' + ('' if show_ign else ' (hidden)') if n_ignored else ''
        self.total.setText(f'<span style="font-size:12pt;color:#6b7280">NPC ({oc_name}): {npc_sum:,} z'
                           f'  ·  Vending: {vend_sum:,} z  ·  without Overcharge: {total:,} z{ign_txt}</span><br>'
                           f'<span style="font-size:20pt"><b>Total: {total_oc:,} z</b></span>')
        # screenshots without an inventory (e.g. this window by mistake): drop them, say so once
        bad = [p for p, s in self.scans.items() if s is None]
        if bad:
            for box in (self.after_box, self.before_box):
                box.files = [f for f in box.files if f not in bad]; box.refresh(False)
            for p in bad:
                self.scans.pop(p)
                if Path(p).parent == PASTE_DIR: Path(p).unlink(missing_ok=True)
            self.status.setText(f'Skipped {len(bad)} image(s) with no inventory window in it.')
        self.render_todo()
        if getattr(self, 'prices_win', None) and self.prices_win.isVisible(): self.prices_win.render()

    def cell(self, r, c, rebuild):
        it = None if rebuild else self.table.item(r, c)
        if it is None:
            it = QTableWidgetItem()
            if c >= 3: it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if c not in (3, 5): it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, c, it)
        return it

    def fill_row(self, r, iid, q, sl, each, each_oc, ign, rebuild):
        """Create (rebuild) or just update one row in place: no widget churn on price changes."""
        e = sl[0][1] if sl else None
        vend = self.db.mode(iid) == 'vend'
        has_vend = vend and self.db.vend_price(iid)
        grey, normal = QColor('#6b7280'), self.table.palette().text().color()
        bold = QFont(self.table.font()); bold.setBold(True)
        plain = QFont(self.table.font())
        if rebuild and e:
            self.cell(r, 0, rebuild).setData(Qt.ItemDataRole.DecorationRole, pixmap(view_of(e)))
        elif rebuild:
            self.cell(r, 0, rebuild).setData(Qt.ItemDataRole.DecorationRole, item_icon(iid, 48))
        name = self.cell(r, 1, rebuild)
        name.setText(f'{self.db.name(iid)}  #{iid}' + ('   (ignored)' if ign else ''))
        name.setForeground(grey if ign else normal)
        alts = sorted({i for _, x in sl for i in x['ids']} - {iid})
        src = e['source'] if e else None
        if not sl: how, color = 'added by you', '#0ea5e9'
        elif src == 'learned': how, color = 'yours', '#15803d'
        elif alts: how, color = f'auto · {len(alts)} look-alike' + ('s' if len(alts) > 1 else ''), '#b45309'
        else: how, color = 'auto', '#6b7280'
        m = self.cell(r, 2, rebuild); m.setText(how); m.setForeground(QColor(color))
        m.setToolTip('Same icon as: ' + ', '.join(self.db.name(i) for i in alts[:15]) if alts else '')
        qty = self.cell(r, 3, rebuild); qty.setText(f'{q:,}')
        if iid in self.qty_fix:
            qty.setForeground(QColor('#0ea5e9')); qty.setFont(bold)
            qty.setToolTip(f'You typed this. Read from the screenshot: {self._read_qty.get(iid, 0):,}. 0 = use that again.')
        else:
            qty.setForeground(normal); qty.setFont(plain)
            qty.setToolTip('Double-click to change how many. 0 = remove.' if not sl else
                           'Wrong? Double-click to type the real number.')
        pr = self.cell(r, 5, rebuild)
        npc_db = self.db.items[iid]['sell']
        if has_vend:
            pr.setText(f'{each:,}'); pr.setForeground(QColor('#a855f7')); pr.setFont(bold)
            pr.setToolTip(f'Your vending price. NPC would pay {self.db.npc_price(iid):,} z (+OC).')
        elif vend:
            pr.setText(f'{each:,}  ← type'); pr.setForeground(QColor('#b45309')); pr.setFont(plain)
            pr.setToolTip('VEND chosen but no vending price yet: using NPC price. Double-click to type it.')
        elif self.db.custom_npc(iid):
            pr.setText(f'{each:,}'); pr.setForeground(QColor('#15803d')); pr.setFont(bold)
            pr.setToolTip(f'Your NPC price (rAthena: {npc_db:,} z). 0 = reset.')
        else:
            pr.setText(f'{each:,}'); pr.setForeground(normal); pr.setFont(plain)
            pr.setToolTip('NPC sell price (rAthena). Double-click to type your own.')
        oc = self.cell(r, 6, rebuild)
        oc.setText('—' if has_vend else f'{each_oc:,}'); oc.setForeground(grey if has_vend else normal)
        oc.setToolTip('No Overcharge when vending' if has_vend else '')
        t1, t2 = self.cell(r, 7, rebuild), self.cell(r, 8, rebuild)
        t1.setText('—' if ign else f'{each * q:,}'); t2.setText('—' if ign else f'{each_oc * q:,}')
        t1.setForeground(normal); t2.setForeground(normal)
        for it in (qty, pr, t1, t2):
            if ign: it.setForeground(grey)
        if rebuild:
            btn = QPushButton(); btn.setObjectName('mode'); btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip('Click to switch between selling to NPC and vending')
            btn.toggled.connect(lambda on, iid=iid: self.set_mode(iid, on))
            ib = QPushButton(); ib.setObjectName('ign'); ib.setCursor(Qt.CursorShape.PointingHandCursor)
            ib.clicked.connect(lambda _, iid=iid: self.toggle_ignore(iid))
            for c, wdg in ((4, btn), (9, ib)):
                holder = QWidget(); hl = QHBoxLayout(holder); hl.setContentsMargins(4, 0, 4, 0); hl.addWidget(wdg)
                self.table.setCellWidget(r, c, holder)
        btn = self.table.cellWidget(r, 4).findChild(QPushButton)
        btn.blockSignals(True); btn.setChecked(bool(vend)); btn.setText('VEND' if vend else 'NPC'); btn.blockSignals(False)
        ib = self.table.cellWidget(r, 9).findChild(QPushButton)
        ib.setText('Unignore' if ign else 'Ignore')
        ib.setToolTip('Count this item again' if ign else
                      'Leave this item out of totals from now on (e.g. your own gear)')

    def cell_clicked(self, row, col):
        if row >= len(self.row_slots): return
        iid, sl = self.row_slots[row]
        if col in (3, 4, 5): return              # qty editor / toggle button / inline price editor
        if sl: self.change_item(iid, sl)

    def set_mode(self, iid, vend):
        self.db.set_mode(iid, 'vend' if vend else 'npc')
        def after():
            self.render()
            if self.db.mode(iid) == 'vend' and not self.db.vend_price(iid):
                self.edit_price_row(iid)             # ask for the vending price right away
        QTimer.singleShot(0, after)

    def toggle_ignore(self, iid):
        self.db.set_ignore(iid, not self.db.ignored(iid))
        QTimer.singleShot(0, self.render)

    def table_menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid() or idx.row() >= len(self.row_slots): return
        iid, sl = self.row_slots[idx.row()]
        menu = QMenu(self)
        menu.addAction('＋ Add item…', self.open_add_item)
        menu.addSeparator()
        menu.addAction('Change item…', lambda: sl and self.change_item(iid, sl))
        menu.addAction('Set price…', lambda: self.edit_price_row(iid))
        menu.addAction('Set quantity…', lambda: self.edit_price_row(iid, 3))
        menu.addAction('Sell to NPC' if self.db.mode(iid) == 'vend' else 'Vend it', lambda: self.set_mode(iid, self.db.mode(iid) != 'vend'))
        menu.addSeparator()
        menu.addAction(('Unignore ' if self.db.ignored(iid) else 'Ignore ') + self.db.name(iid), lambda: self.toggle_ignore(iid))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def edit_price_row(self, iid, col=5):
        r = next((r for r, (i, _) in enumerate(self.row_slots) if i == iid), None)
        if r is None: return
        self.table.setCurrentCell(r, col)
        self.table.editItem(self.table.item(r, col))

    def price_typed(self, item):
        if self._rendering or item.row() >= len(self.row_slots): return
        iid = self.row_slots[item.row()][0]
        text = item.text().strip()
        if item.column() == 3:
            n = int(text.replace(',', '')) if text.replace(',', '').isdigit() else None
            if iid in self.extra and iid not in self._shot_ids:      # added by hand: 0 removes it
                if n: self.extra[iid] = n
                elif n == 0: self.extra.pop(iid)
                self.qty_fix.pop(iid, None)
                QTimer.singleShot(0, self.render); return
            if n: self.qty_fix[iid] = n
            elif n == 0: self.qty_fix.pop(iid, None)
            QTimer.singleShot(0, self.render); return
        if item.column() != 5: return
        if text.endswith('← type'): return
        if not text and self.db.mode(iid) == 'vend' and not self.db.vend_price(iid):
            QTimer.singleShot(0, self.render); return
        val = parse_zeny(text)
        if self.db.mode(iid) == 'vend':
            if val: self.db.set_vend(iid, val)
            elif text in ('0', '0z'): self.db.set_vend(iid, None)
        else:
            self.db.set_npc(iid, val)
        QTimer.singleShot(0, self.render)

    def recent_category_changed(self, cat):
        self.settings['recent_category'] = cat
        SETTINGS.write_text(encoding='utf-8', data=json.dumps(self.settings))

    def save_run(self):
        res = getattr(self, 'last_result', None)
        if not res or not res['rows']: return
        dlg = history.SaveRunDialog(self, res['totals']['total'], self.settings.get('clear_after_save', True),
                                    self.recent.category())
        if not dlg.exec(): return
        run = history.save_run(self.db, res, dlg.name(), dlg.duration_min(), dlg.notes(), dlg.category())
        self.settings['clear_after_save'] = dlg.clear_after(); SETTINGS.write_text(encoding='utf-8', data=json.dumps(self.settings))
        if dlg.clear_after(): self.clear()
        self.status.setText(f'Saved run "{run["name"]}" ({run["totals"]["total"]:,} z).'
                            + (' Ready for the next run.' if dlg.clear_after() else ''))
        self.recent.reload(None if dlg.clear_after() else res['totals']['total'])
        if self.history_win and self.history_win.isVisible(): self.history_win.reload()

    def open_history(self, run_id=None):
        if self.history_win is None:
            self.history_win = history.HistoryWindow(self.db, lambda: self.overcharge.currentData() or 0)
            self.history_win.changed = lambda: self.recent.reload(self.last_result['totals']['total']
                                                                  if self.last_result['rows'] else None)
        self.history_win.reload(); self.history_win.show(); self.history_win.raise_(); self.history_win.activateWindow()
        if run_id: self.history_win.select_run(run_id)
        else: self.history_win.show_category(history.ALL)

    def open_prices(self):
        if self.prices_win is None: self.prices_win = PricesWindow(self)
        self.prices_win.render(); self.prices_win.show(); self.prices_win.raise_(); self.prices_win.activateWindow()

    def settings_changed(self):
        self.settings.update(overcharge_lv=self.overcharge.currentIndex())
        SETTINGS.write_text(encoding='utf-8', data=json.dumps(self.settings))
        self.render()

    def change_item(self, iid, sl):
        e = sl[0][1]
        alts = list(dict.fromkeys(i for _, x in sl for i in x['ids']))
        dlg = ChangeDialog(self, e, iid, alts, learned=e['source'] == 'learned')
        if not dlg.exec(): return
        if all(self.card_slot(x) for _, x in sl) and dlg.result_id is not None and self.is_card(dlg.result_id):
            self.set_card([k for k, _ in sl], dlg.result_id); return
        for _, x in sl: self.icons.remove_like(*x['crop'])
        for k, _ in sl: self.manual.get(k, {}).pop('id', None)
        if dlg.result_id is not None:          # remember: this icon = that item
            done = []
            for _, x in sl:
                if not any(rc.distance(*x['crop'], *d) <= rc.MATCH_MAX for d in done):
                    self.icons.add(*x['crop'], dlg.result_id); done.append(x['crop'])
        self.rescan()

    # ── needs-attention panel ──
    def render_todo(self):
        while self.todo.count() > 1:
            w = self.todo.takeAt(0).widget()
            if w: w.setParent(None); w.deleteLater()
        files = self.after_box.files + self.before_box.files
        groups = []      # identical unknown icons share one answer
        for k, e, iid, qty in self.entries(files):
            if iid: continue
            for g in groups:
                if rc.distance(*e['crop'], *g[0][1]['crop']) <= rc.MATCH_MAX:
                    g.append((k, e)); break
            else:
                groups.append([(k, e)])
        n = 0
        for g in groups:
            self.add_card(view_of(g[0][1]), 'Not recognised' + (f' ({len(g)} slots)' if len(g) > 1 else '')
                          + ' — server custom item?', ItemInput(self, lambda iid, g=g: self.label(g, iid)))
            n += 1
        for k, e, iid, qty in self.entries(files):
            if self.card_slot(e) and not self.manual.get(k, {}).get('card'):
                box = ItemInput(self, lambda c, k=k: self.set_card([k], c), 'card name, Enter',
                                model=self.card_model, only=self.is_card)
                last = self.last_card()
                if last:
                    box.setText(f'{self.db.name(last)} (#{last})'); box.selectAll()
                    text = (f'Card: which one? Counted as <b>{self.db.name(last)}</b> (your last card). '
                            'Enter = yes, or type another.')
                else:
                    text = 'Card: which one? (all cards share this picture)'
                self.add_card(view_of(e), text, box); n += 1
        for k, e, iid, qty in self.entries(files):
            if iid and not qty.isdigit():
                box = QLineEdit(); box.setPlaceholderText('real quantity, Enter')
                box.returnPressed.connect(lambda k=k, e=e, b=box: self.set_qty(k, e, b.text().strip()))
                self.add_card(view_of(e), f'{self.db.name(iid)}: number unreadable ({qty})', box); n += 1
        self.todo_title.setText(f'<b>Needs you</b> ({n})' if n else '<b>Needs you</b> — nothing ✓')

    def add_card(self, crop, text, widget):
        card = QFrame(); card.setFrameShape(QFrame.Shape.StyledPanel)
        lay = QGridLayout(card)
        pic = QLabel(); pic.setPixmap(pixmap(crop, 3))
        lay.addWidget(pic, 0, 0, 2, 1)
        lab = QLabel(text); lab.setWordWrap(True)
        lay.addWidget(lab, 0, 1)
        lay.addWidget(widget, 1, 1)
        self.todo.insertWidget(self.todo.count() - 1, card)

    def label(self, group, iid):
        self.icons.add(*group[0][1]['crop'], iid)
        self.rescan()

    def set_qty(self, k, e, q):
        if not q.isdigit(): return
        if rc.learn_digits(self.digits, e['glyphs'], q):
            self.rescan()
        else:
            self.manual.setdefault(k, {})['qty'] = q
            self.render()


class AddItemDialog(QDialog):
    """Add loot by hand: live search by name or ID, pick, set the amount, Add. Stays open for more."""

    def __init__(self, win):
        super().__init__(win)
        self.win, self.db = win, win.db
        self.setWindowTitle('Add item')
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel('Loot that is not in your screenshots. Search by name or item ID:'))
        self.search = QLineEdit(); self.search.setPlaceholderText('e.g.  elunium   or   985')
        self.search.setClearButtonEnabled(True)
        lay.addWidget(self.search)
        self.list = QListWidget(); self.list.setIconSize(QPixmap(32, 32).size())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel('Amount'))
        self.qty = QLineEdit('1'); self.qty.setFixedWidth(110)
        self.qty.setValidator(QRegularExpressionValidator(QRegularExpression(r'[1-9]\d{0,8}'), self.qty))
        row.addWidget(self.qty)
        self.add_btn = QPushButton('Add'); self.add_btn.setDefault(True)
        row.addWidget(self.add_btn); row.addStretch()
        close = QPushButton('Done'); close.clicked.connect(self.accept); row.addWidget(close)
        lay.addLayout(row)
        self.note = QLabel(' '); self.note.setStyleSheet('color:#15803d'); lay.addWidget(self.note)
        self.search.textChanged.connect(self.refresh)
        self.search.returnPressed.connect(self.to_qty)
        self.qty.returnPressed.connect(self.add)
        self.add_btn.clicked.connect(self.add)
        self.list.itemDoubleClicked.connect(lambda _: self.to_qty())
        self.search.installEventFilter(self)
        self.resize(520, 460)
        self.refresh('')

    def eventFilter(self, obj, ev):      # arrow keys in the search box move through the results
        if obj is self.search and ev.type() == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            r = self.list.currentRow() + (1 if ev.key() == Qt.Key.Key_Down else -1)
            self.list.setCurrentRow(max(0, min(r, self.list.count() - 1)))
            return True
        return super().eventFilter(obj, ev)

    def find(self, q):
        q = q.strip().lower()
        if not q: return []
        db = self.db
        out = [int(q)] if q.isdigit() and int(q) in db.items else []
        hits = [(not n.startswith(q), len(n), i) for n, i in db.names.items() if q in n]
        out += [i for _, _, i in sorted(hits)]
        if not out: out = db.search(q)
        return list(dict.fromkeys(out))[:60]

    def refresh(self, text):
        self.list.clear()
        ids = self.find(text)
        for i in ids:
            vend = self.db.mode(i) == 'vend' and self.db.vend_price(i)
            price = f'{self.db.price(i):,} z' + (' (your vend price)' if vend else '')
            it = QListWidgetItem(QIcon(item_icon(i, 32)), f'{self.db.name(i)}   #{i}   ·   {price}   ·   {self.db.items[i]["type"]}')
            it.setData(Qt.ItemDataRole.UserRole, i)
            self.list.addItem(it)
        if ids: self.list.setCurrentRow(0)
        elif text.strip():
            it = QListWidgetItem('No item found'); it.setFlags(Qt.ItemFlag.NoItemFlags); self.list.addItem(it)
        self.add_btn.setEnabled(bool(ids))

    def to_qty(self):
        if self.list.currentItem() and self.list.currentItem().data(Qt.ItemDataRole.UserRole):
            self.qty.setFocus(); self.qty.selectAll()

    def add(self):
        it = self.list.currentItem()
        iid = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not iid or not self.qty.text().isdigit(): return
        n = int(self.qty.text())
        self.win.add_extra(iid, n)
        self.note.setText(f'Added {n:,} × {self.db.name(iid)}. Search for the next one, or Done.')
        self.qty.setText('1'); self.search.clear(); self.search.setFocus()


class ChangeDialog(QDialog):
    """Pick the right item for an icon: look-alikes first, or search any item."""

    def __init__(self, win, entry, current, alts, learned):
        super().__init__(win)
        self.setWindowTitle('Which item is this?')
        self.result_id = current
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        pic = QLabel(); pic.setPixmap(pixmap(view_of(entry), 3)); top.addWidget(pic)
        top.addWidget(QLabel(f'Now: <b>{win.db.name(current)}</b> #{current}<br>'
                             f'<span style="color:#6b7280">{"your label" if learned else "automatic match"}</span>'))
        top.addStretch(); lay.addLayout(top)
        self.list = QListWidget()
        for i in alts:
            it = QListWidgetItem(f'{win.db.name(i)}  #{i}   —  {win.db.price(i):,} z   ({win.db.items[i]["type"]})')
            it.setData(Qt.ItemDataRole.UserRole, i)
            self.list.addItem(it)
            if i == current: self.list.setCurrentItem(it)
        if alts:
            lay.addWidget(QLabel('Items with this same icon:'))
            lay.addWidget(self.list)
            self.list.itemDoubleClicked.connect(lambda it: self.done_with(it.data(Qt.ItemDataRole.UserRole)))
        lay.addWidget(QLabel('Or search any item:'))
        lay.addWidget(ItemInput(win, self.done_with))
        btns = QHBoxLayout()
        if learned:
            auto = QPushButton('Forget my label (back to automatic)')
            auto.clicked.connect(lambda: self.done_with(None))
            btns.addWidget(auto)
        btns.addStretch()
        ok = QPushButton('Use selected'); ok.setDefault(True)
        ok.clicked.connect(lambda: self.list.currentItem() and self.done_with(self.list.currentItem().data(Qt.ItemDataRole.UserRole)))
        cancel = QPushButton('Cancel'); cancel.clicked.connect(self.reject)
        btns.addWidget(ok); btns.addWidget(cancel); lay.addLayout(btns)
        self.resize(520, 380)

    def done_with(self, iid):
        self.result_id = iid
        self.accept()


class PricesWindow(QWidget):
    """Your price list, editable any time without a screenshot."""
    STALE_DAYS = 7

    def __init__(self, win):
        super().__init__(None, Qt.WindowType.Window)
        self.win, self.db = win, win.db
        self.setWindowTitle(f'{APP_NAME} — My prices')
        self.resize(980, 640)
        lay = QVBoxLayout(self)
        intro = QLabel('Your prices, used for every screenshot. <b>VEND</b> = your vending price (no Overcharge), '
                       '<b>NPC</b> = sold to NPC (+Overcharge). Double-click a price to change it '
                       '(numbers only; empty = remove). '
                       f'Prices not updated for {self.STALE_DAYS}+ days are orange.')
        intro.setWordWrap(True); lay.addWidget(intro)
        top = QHBoxLayout()
        top.addWidget(QLabel('Add item:'))
        self.add_box = ItemInput(win, self.add_item, 'type item name or ID, Enter')
        top.addWidget(self.add_box, 2)
        top.addSpacing(20); top.addWidget(QLabel('Filter:'))
        self.filter = QLineEdit(); self.filter.setPlaceholderText('name…'); self.filter.textChanged.connect(self.render)
        top.addWidget(self.filter, 1)
        top.addSpacing(20)
        imp = QPushButton('Import ▾'); menu = QMenu(imp)
        menu.addAction('From file (JSON / CSV)…', self.import_file)
        menu.addAction('From clipboard (pasted from a friend)', self.import_clipboard)
        imp.setMenu(menu); top.addWidget(imp)
        exp = QPushButton('Export / share…'); exp.clicked.connect(self.export); top.addWidget(exp)
        rst = QPushButton('Reset all prices…'); rst.clicked.connect(self.reset_all); top.addWidget(rst)
        lay.addLayout(top)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(['', 'Item', 'Sell to', 'Vend price', 'My NPC price',
                                              'rAthena NPC', 'Updated', 'Ignore', ''])
        self.table.setStyleSheet(BUTTON_CSS)
        self.table.horizontalHeaderItem(4).setToolTip('Only if your server pays a different NPC price. Empty = rAthena price.')
        self.sorter = HeaderSort(self.table, lambda: self.render(), text_cols=(1, 2))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3, 4, 5, 6, 7, 8): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSortingEnabled(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.itemChanged.connect(self.typed)
        self.price_delegate = PriceDelegate(self.table)
        for c in (3, 4): self.table.setItemDelegateForColumn(c, self.price_delegate)
        lay.addWidget(self.table)
        self.summary = QLabel(); self.summary.setStyleSheet('color:#6b7280'); lay.addWidget(self.summary)
        self._rendering, self.ids = False, []
        self.render()

    def icon(self, iid):
        return item_icon(iid, 32)

    def render(self):
        if self.table.state() == QAbstractItemView.State.EditingState:
            self._rendering = True; self.table.setCurrentItem(None)
        self._rendering = True
        q = self.filter.text().strip().lower()
        ids = [i for i in self.db.my if i in self.db.items and (not q or q in self.db.name(i).lower() or q == str(i))]
        # default: the order you added them; sorted only when a header is clicked
        my = lambda i: self.db.my.get(i, {})
        ids = self.sorter.apply(ids, {
            1: lambda i: self.db.name(i).lower(),
            2: lambda i: self.db.mode(i),
            3: lambda i: my(i).get('vend') or 0,
            4: lambda i: my(i).get('npc') or 0,
            5: lambda i: self.db.items[i]['sell'],
            6: lambda i: my(i).get('updated') or '',
            7: lambda i: self.db.ignored(i)})
        self.ids = ids
        self.table.setRowCount(0)           # drops old row buttons before rebuilding
        self.table.setRowCount(len(ids))
        today = time.time()
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        stale = 0
        for r, iid in enumerate(ids):
            e = self.db.my.get(iid, {})
            vend = self.db.mode(iid) == 'vend'
            ic = QTableWidgetItem(); ic.setData(Qt.ItemDataRole.DecorationRole, self.icon(iid))
            name = QTableWidgetItem(f'{self.db.name(iid)}  #{iid}')
            vp = QTableWidgetItem(f'{e["vend"]:,}' if e.get('vend') else '')
            if vend and e.get('vend'):
                vp.setForeground(QColor('#a855f7')); f = vp.font(); f.setBold(True); vp.setFont(f)
            elif vend:
                vp.setText('← type'); vp.setForeground(QColor('#b45309'))
            npc = QTableWidgetItem(f'{e["npc"]:,}' if e.get('npc') else '')
            if e.get('npc'): npc.setForeground(QColor('#15803d'))
            db_npc = QTableWidgetItem(f'{self.db.items[iid]["sell"]:,}'); db_npc.setForeground(QColor('#6b7280'))
            upd = e.get('updated', '')
            age = ''
            if upd:
                days = int((today - time.mktime(time.strptime(upd, '%Y-%m-%d'))) // 86400)
                age = 'today' if days <= 0 else f'{days} day' + ('s' if days > 1 else '') + ' ago'
            ut = QTableWidgetItem(age or '—'); ut.setToolTip(upd)
            if upd and age != 'today' and days >= self.STALE_DAYS:
                ut.setForeground(QColor('#f97316')); stale += 1
            cells = [ic, name, QTableWidgetItem(''), vp, npc, db_npc, ut, QTableWidgetItem(''), QTableWidgetItem('')]
            for c, it in enumerate(cells):
                if c in (3, 4, 5): it.setTextAlignment(right)
                if c not in (3, 4): it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, it)
            btn = QPushButton('VEND' if vend else 'NPC'); btn.setObjectName('mode')
            btn.setCheckable(True); btn.setChecked(vend)
            btn.toggled.connect(lambda on, iid=iid: self.set_mode(iid, on))
            rm = QPushButton('✕'); rm.setToolTip('Remove: back to plain NPC price'); rm.setFixedWidth(32)
            rm.clicked.connect(lambda _, iid=iid: self.remove(iid))
            ig = QCheckBox(); ig.setChecked(self.db.ignored(iid)); ig.setToolTip('Leave out of all totals (e.g. your own gear)')
            ig.toggled.connect(lambda on, iid=iid: (self.db.set_ignore(iid, on), self.changed()))
            for c, wdg in ((2, btn), (7, ig), (8, rm)):
                holder = QWidget(); hl = QHBoxLayout(holder); hl.setContentsMargins(4, 0, 4, 0); hl.addWidget(wdg)
                self.table.setCellWidget(r, c, holder)
        self._rendering = False
        nv = sum(1 for i in self.db.my if self.db.mode(i) == 'vend')
        ni = sum(1 for i in self.db.my if self.db.ignored(i))
        self.summary.setText(f'{len(self.db.my)} item(s) · {nv} vended · {ni} ignored'
                             + (f' · {stale} not updated for {self.STALE_DAYS}+ days' if stale else '')
                             + f'  ·  saved in {rc.PRICES_FILE.name}')

    def changed(self):
        QTimer.singleShot(0, self.render)
        self.win.render()

    def export(self):
        prices_io.ExportDialog(self, self.db).exec()

    def reset_all(self):
        if not self.db.my:
            QMessageBox.information(self, 'Reset all prices', 'Your price list is already empty.'); return
        n_ign = sum(1 for e in self.db.my.values() if e.get('ignore'))
        box = QMessageBox(self)
        box.setWindowTitle('Reset all prices')
        box.setText(f'Reset all {len(self.db.my)} item(s) back to plain NPC prices?\n\n'
                    'A backup is saved first; you can bring it back with Import → From file.')
        keep = QCheckBox(f'Keep my ignore list ({n_ign} item(s))'); keep.setChecked(True)
        if n_ign: box.setCheckBox(keep)
        box.setStandardButtons(QMessageBox.StandardButton.Reset | QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Reset: return
        backup_dir = rc.DATA / 'backups'; backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / time.strftime('my_prices_%Y%m%d_%H%M%S.json')
        backup.write_text(encoding='utf-8', data=prices_io.to_json(prices_io.export_entries(self.db, include_ignored=True)))
        keep_ign = keep.isChecked() and n_ign
        self.db.my = {i: {'ignore': True} for i, e in self.db.my.items() if keep_ign and e.get('ignore')}
        self.db._save()
        self.changed()
        QTimer.singleShot(50, lambda: self.summary.setText(f'All prices reset. Backup: {backup}'))

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import prices', str(Path.home()), 'Price list (*.json *.csv *.txt)')
        if not path: return
        self._import(Path(path).read_text(encoding='utf-8', errors='replace'), Path(path).name)

    def import_clipboard(self):
        text = QApplication.clipboard().text()
        if not text.strip():
            QMessageBox.information(self, 'Import prices', 'Clipboard is empty. Copy the price list text first.'); return
        self._import(text, 'clipboard')

    def _import(self, text, source):
        n = prices_io.import_from(self, self.db, text, source)
        if n:
            self.changed()
            QTimer.singleShot(50, lambda: self.summary.setText(f'Imported {n} item(s) from {source}.  ' + self.summary.text()))

    def add_item(self, iid):
        self.add_box.clear()
        if iid not in self.db.my: self.db.set_mode(iid, 'vend')
        self.filter.clear()
        self.render(); self.win.render()
        self.edit(iid, 3)

    def edit(self, iid, col):
        if iid in self.ids:
            r = self.ids.index(iid)
            self.table.setCurrentCell(r, col); self.table.editItem(self.table.item(r, col))

    def set_mode(self, iid, vend):
        self.db.set_mode(iid, 'vend' if vend else 'npc')
        self.changed()
        if vend and not self.db.vend_price(iid): QTimer.singleShot(0, lambda: self.edit(iid, 3))

    def remove(self, iid):
        self.db.remove(iid); self.changed()

    def typed(self, item):
        if self._rendering or item.row() >= len(self.ids) or item.column() not in (3, 4): return
        iid, text = self.ids[item.row()], item.text().strip()
        if text == '← type': return
        val = parse_zeny(text)
        if item.column() == 3: self.db.set_vend(iid, val)
        else: self.db.set_npc(iid, val)
        self.changed()


def clipboard_has_image():
    md = QApplication.clipboard().mimeData()
    return md.hasImage() or any(u.toLocalFile().lower().endswith(IMG_EXT) for u in md.urls())


class IconDownload(QThread):
    progress = pyqtSignal(int, int)
    finished_ok = pyqtSignal(int, int)

    def run(self):
        import iconfetch
        try:
            n, failed = iconfetch.download(lambda d, t: self.progress.emit(d, t))
        except Exception as ex:
            print('icon download failed:', ex, file=sys.stderr); n, failed = 0, -1
        self.finished_ok.emit(n, failed)


def first_run_icons(parent):
    """Item icons aren't shipped with the app: download them once (about 6,000 small files)."""
    from PyQt6.QtWidgets import QProgressDialog
    dlg = QProgressDialog('Downloading item icons (one time only)…\n'
                          'Needed to recognise items in screenshots. About 1-3 minutes.', 'Later', 0, 100, parent)
    dlg.setWindowTitle(f'{APP_NAME} — first start'); dlg.setMinimumDuration(0); dlg.setMinimumWidth(420)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    th = IconDownload(parent)
    th.progress.connect(lambda d, t: (dlg.setMaximum(t), dlg.setValue(d), dlg.setLabelText(
        f'Downloading item icons (one time only)…\n{d:,} / {t:,}')))
    def done(n, failed):
        dlg.canceled.disconnect(); dlg.close()
        rc._REF = None                       # reload the icon pack
        if n and parent.scans: parent.rescan()
        if failed:
            parent.status.setText('Some icons failed to download. Restart the app to retry.' if failed > 0
                                  else 'Icon download failed (no internet?). Restart the app to retry.')
    th.finished_ok.connect(done)
    dlg.canceled.connect(lambda: parent.status.setText('Icons not downloaded yet: items can\'t be recognised. '
                                                       'Restart the app to download.'))
    th.start()
    parent._icon_thread = th
    dlg.show()


class PasteFilter(QObject):
    """Ctrl+V anywhere in the window pastes a screenshot — even while typing in a box,
    as long as the clipboard holds an image (plain text still pastes normally)."""

    def __init__(self, win):
        super().__init__(); self.win = win

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and ev.matches(QKeySequence.StandardKey.Paste):
            if clipboard_has_image():
                if ev.type() == QEvent.Type.KeyPress: self.win.paste()
                ev.accept()
                return True
            if obj is self.win or not hasattr(obj, 'paste'):   # no text box focused
                if ev.type() == QEvent.Type.KeyPress: self.win.paste()
                return ev.type() == QEvent.Type.KeyPress
        return False


def install_linux_launcher():
    """Packaged Linux app: add an app-menu entry + icon for this user (updated if the file moved)."""
    if not (rc.FROZEN and sys.platform.startswith('linux')): return
    from PIL import Image
    share = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share'))
    exe = os.path.realpath(sys.executable)
    desktop = share / 'applications' / 'loot-ledger.desktop'
    entry = (f'[Desktop Entry]\nType=Application\nName={APP_NAME}\n'
             'GenericName=Ragnarok Online loot & profit tracker\n'
             'Comment=Screenshot your inventory, see what your farming run is worth\n'
             f'Exec="{exe}" %F\nIcon=loot-ledger\nTerminal=false\nCategories=Game;Utility;\n'
             'StartupWMClass=loot-ledger\nKeywords=ragnarok;ro;loot;profit;vending;zeny;\n'
             'MimeType=image/png;image/jpeg;image/bmp;\nActions=prices;history;\n\n'
             f'[Desktop Action prices]\nName=My prices\nExec="{exe}" --prices\n\n'
             f'[Desktop Action history]\nName=Run history\nExec="{exe}" --history\n')
    try:
        if desktop.exists() and desktop.read_text(encoding='utf-8') == entry: return
        src = Image.open(rc.RES / 'assets' / 'icon-512.png')
        for size in (16, 24, 32, 48, 64, 128, 256, 512):
            d = share / 'icons' / 'hicolor' / f'{size}x{size}' / 'apps'
            d.mkdir(parents=True, exist_ok=True)
            src.resize((size, size), Image.LANCZOS).save(d / 'loot-ledger.png')
        desktop.parent.mkdir(parents=True, exist_ok=True)
        desktop.write_text(entry, encoding='utf-8')
        for cmd in (['update-desktop-database', str(desktop.parent)],
                    ['gtk-update-icon-cache', '-q', '-t', str(share / 'icons' / 'hicolor')]):
            try: subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.SubprocessError): pass
    except OSError as ex:
        print('could not add the app-menu entry:', ex, file=sys.stderr)


def main():
    if '--scan' in sys.argv:      # no window: print what a screenshot contains (for checking a build)
        db, icons = rc.ItemDB(), rc.IconStore()
        digits = rc.load_digits()
        for p in [a for a in sys.argv[1:] if not a.startswith('--')]:
            es = rc.scan(p, icons, digits)
            print(p, 'no inventory found' if es is None else '')
            for e in es or []:
                print(f"  {(db.name(e['ids'][0]) if e['ids'] else '?? unknown'):<28} x{e['qty']}")
        return
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName('loot-ledger')
    install_linux_launcher()
    icon = rc.RES / 'assets' / 'icon-512.png'
    if icon.exists(): app.setWindowIcon(QIcon(str(icon)))
    w = Window([p for p in sys.argv[1:] if Path(p).is_file()])
    pf = PasteFilter(w); app.installEventFilter(pf)
    if '--prices' in sys.argv:      # straight to the price list
        w.open_prices()
    elif '--history' in sys.argv:
        w.open_history()
    else:
        w.show()
    if not rc.ref_path().exists():
        QTimer.singleShot(300, lambda: first_run_icons(w))
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
