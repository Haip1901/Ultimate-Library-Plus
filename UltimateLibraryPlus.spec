# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('app.ico', '.')]
binaries = [('C:/Windows/System32/vcruntime140.dll', '.'), ('C:/Windows/System32/vcruntime140_1.dll', '.'), ('C:/Windows/System32/msvcp140.dll', '.'), ('C:/Windows/System32/msvcp140_1.dll', '.'), ('C:/Windows/System32/msvcp140_2.dll', '.')]
hiddenimports = ['PIL.JpegImagePlugin', 'PIL.PngImagePlugin', 'PIL.WebPImagePlugin', 'PIL.BmpImagePlugin']
tmp_ret = collect_all('imageio_ffmpeg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['KeyPrefix.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'pandas', 'matplotlib', 'scipy', 'PyQt6.QtQml', 'PyQt6.QtQuick', 'PyQt6.QtPdf', 'PyQt6.QtSql', 'PyQt6.QtTest', 'PyQt6.QtBluetooth'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='UltimateLibraryPlus',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='UltimateLibraryPlus',
)
