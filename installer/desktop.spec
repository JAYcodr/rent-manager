# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：租房管家新桌面端（pywebview + Vue）。

产物是 ``dist/租房管家_桌面版/`` 文件夹版，再由 Inno Setup 打成安装包。
pywebview / clr 的 PyInstaller hook 由 pywebview 与 hooks-contrib 提供，
这里额外显式收集 webview 的 JS、WinForms/WebView2 DLL 和 runtimes。
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [("../frontend/dist", "frontend/dist"), ("app.ico", ".")]
binaries = []
hiddenimports = collect_submodules("rentmgr")

for package in ("webview",):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += [
    "clr",
    "clr_loader",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
]

a = Analysis(
    ["../desktop_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="租房管家",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon="app.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="租房管家_桌面版",
)
