# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：单文件 TimeSeek.exe（PySide6 界面，启动无控制台闪烁）。"""

from pathlib import Path
import sys

project_root = Path(SPECPATH).resolve()
assets = project_root / "assets"

# 兼容 Anaconda / Miniconda 环境：其中的 _ctypes / pyexpat 依赖 Library\bin 下的 DLL，
# 标准 CPython（python.org 安装包与 GitHub Actions runners）不需要这一步。
extra_binaries = []
_conda_bin = Path(sys.base_prefix) / "Library" / "bin"
for _dll_name in ("ffi.dll", "libexpat.dll"):
    _dll_path = _conda_bin / _dll_name
    if _dll_path.exists():
        extra_binaries.append((str(_dll_path), "."))

a = Analysis(
    [str(project_root / "timeseek" / "__main__.py")],
    pathex=[str(project_root)],
    binaries=extra_binaries,
    datas=[
        (str(assets / "icon.ico"), "assets"),
        (str(assets / "icon.png"), "assets"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 仅使用 QtCore / QtGui / QtWidgets，排除未使用的 Qt 模块以减小体积
        "PySide6.QtNetwork",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickControls2",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtXml",
        "PySide6.QtDBus",
        "PySide6.QtPrintSupport",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtSvg",
        "PySide6.QtConcurrent",
        "PySide6.QtHelp",
        "PySide6.QtDesigner",
        "PySide6.QtUiTools",
        "PySide6.QtWebSockets",
        "PySide6.QtWebChannel",
        "tkinter",
        "pystray",
        "PIL",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="TimeSeek",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    # 控制台子系统 + hide-early：从命令行运行时保留输出；从资源管理器/任务计划启动时隐藏自建控制台
    console=True,
    hide_console="hide-early",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(assets / "icon.ico"),
    version=str(assets / "version_info.txt"),
)
