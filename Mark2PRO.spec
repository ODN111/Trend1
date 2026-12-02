# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
block_cipher = None
root = Path(SPECPATH)
a = Analysis(
    [str(root/'main.py')],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root/'assets'/'logo.png'),'assets'), (str(root/'algorithm_library'),'algorithm_library')],
    hiddenimports=[
        'websocket','websocket._core','websocket._http','websocket._ssl_compat',
        'winotify',
        'certifi','truststore','truststore._api','truststore._windows'
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,a.scripts,[],exclude_binaries=True,name='Mark2PRO',debug=False,
    bootloader_ignore_signals=False,strip=False,upx=True,console=False,icon=str(root/'assets'/'TechnoInvest.ico')
)
coll = COLLECT(exe,a.binaries,a.datas,strip=False,upx=True,upx_exclude=[],name='Mark2PRO')
