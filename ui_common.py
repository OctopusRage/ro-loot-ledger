"""Small shared UI helpers (main window + history window)."""
from PyQt6.QtCore import Qt


def parse_zeny(text):
    """'1500', '1,500', '1.5k', '2m' -> int zeny (0 if empty/invalid)."""
    t = text.lower().replace(',', '').replace(' ', '').rstrip('z')
    mult = 1
    if t.endswith('k'): mult, t = 1_000, t[:-1]
    elif t.endswith('m'): mult, t = 1_000_000, t[:-1]
    try: return max(0, int(float(t) * mult))
    except ValueError: return 0


class HeaderSort:
    """Click a column header: sort by it; click again: reverse; third click: original order."""

    def __init__(self, table, on_change, text_cols=()):
        self.table, self.on_change, self.text_cols = table, on_change, set(text_cols)
        self.col, self.desc = None, False
        hh = table.horizontalHeader()
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(False)
        hh.sectionClicked.connect(self.clicked)

    def clicked(self, col):
        first_desc = col not in self.text_cols          # numbers: biggest first, names: A-Z first
        if self.col != col:
            self.col, self.desc = col, first_desc
        elif self.desc == first_desc:
            self.desc = not first_desc
        else:
            self.col = None
        hh = self.table.horizontalHeader()
        if self.col is None:
            hh.setSortIndicatorShown(False)
        else:
            hh.setSortIndicatorShown(True)
            hh.setSortIndicator(col, Qt.SortOrder.DescendingOrder if self.desc else Qt.SortOrder.AscendingOrder)
        self.on_change()

    def apply(self, rows, keyfuncs):
        """rows in original order; keyfuncs: {col: key(row)}. Unknown/None column = keep order."""
        if self.col is None or self.col not in keyfuncs: return rows
        return sorted(rows, key=keyfuncs[self.col], reverse=self.desc)


from PyQt6.QtCore import QRegularExpression
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6.QtWidgets import QLineEdit, QStyledItemDelegate


class PriceDelegate(QStyledItemDelegate):
    """Price cell editor: digits only; starts empty when there is no price yet (shows '← type')."""

    def __init__(self, parent=None, placeholder='zeny, numbers only'):
        super().__init__(parent); self.placeholder = placeholder

    def createEditor(self, parent, option, index):
        ed = QLineEdit(parent)
        ed.setValidator(QRegularExpressionValidator(QRegularExpression(r'\d{0,10}'), ed))
        ed.setPlaceholderText(self.placeholder)
        ed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return ed

    def setEditorData(self, editor, index):
        text = index.data() or ''
        editor.setText('' if '←' in text else ''.join(ch for ch in text if ch.isdigit()))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text())


def item_icon(iid, size=32):
    """Official item icon as a QPixmap (from the downloaded icon pack), or an empty pixmap."""
    import numpy as np
    from PyQt6.QtGui import QImage, QPixmap
    import rocalc as rc
    ref = rc.ref_icons()
    if not ref.ok: return QPixmap()
    idx = getattr(ref, '_index', None)
    if idx is None: idx = ref._index = {int(i): n for n, i in enumerate(ref.ids)}
    n = idx.get(iid)
    if n is None: return QPixmap()
    rgba = np.dstack([ref.rgb[n].astype(np.uint8), ref.alpha[n].astype(np.uint8) * 255]).copy()
    img = QImage(rgba.data, 24, 24, 96, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(img).scaled(size, size, transformMode=Qt.TransformationMode.FastTransformation)
