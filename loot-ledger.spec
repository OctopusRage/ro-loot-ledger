# PyInstaller recipe: `pyinstaller loot-ledger.spec` -> dist/LootLedger(.exe), a single file.
import sys

a = Analysis(
    ['gui.py'],
    datas=[('db/items.json', 'db'), ('db/digits.json', 'db'), ('db/slot_bg.npy', 'db'), ('db/icons.npz', 'db'),
           ('assets/icon.png', 'assets'), ('assets/icon-512.png', 'assets')],
    excludes=['tkinter', 'yaml', 'matplotlib', 'scipy', 'pandas', 'PyQt6.QtWebEngineCore',
              'PyQt6.QtQml', 'PyQt6.QtQuick', 'PyQt6.QtMultimedia', 'PyQt6.QtPdf', 'PyQt6.Qt3DCore'],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='LootLedger',
    console=False,
    icon='assets/icon.ico' if sys.platform == 'win32' else None,
    upx=False,
)
