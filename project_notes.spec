# Build on the target OS. User project data is deliberately excluded.
from pathlib import Path
import runpy
import sys

root = Path(SPECPATH)
mac = sys.platform == 'darwin'
app_version = runpy.run_path(str(root / 'app_paths.py'))['APP_VERSION']
win_version = None
if sys.platform == 'win32':
    from PyInstaller.utils.win32 import versioninfo as vi

    number = tuple(map(int, app_version.split('.'))) + (0,)
    win_version = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=number, prodvers=number),
        kids=[
            vi.StringFileInfo([vi.StringTable('080404B0', [
                vi.StringStruct('FileDescription', '项目札记 · Folio Relay'),
                vi.StringStruct('FileVersion', app_version),
                vi.StringStruct('OriginalFilename', '项目札记.exe'),
                vi.StringStruct('ProductName', '项目札记'),
                vi.StringStruct('ProductVersion', app_version),
            ])]),
            vi.VarFileInfo([vi.VarStruct('Translation', [0x0804, 1200])]),
        ])

a = Analysis([str(root / 'desktop.py')], pathex=[str(root)],
    binaries=[], datas=[(str(root / 'dist'), 'dist'),
                        (str(root / '记录读写说明.md'), '.')],
    hiddenimports=['webview.platforms.cocoa' if mac else 'webview.platforms.edgechromium'],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'tkinter', 'webview.platforms.qt',
              'webview.platforms.gtk', 'webview.platforms.cef'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='项目札记',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None, version=win_version,
    icon=str(root / 'assets' / ('app.icns' if mac else 'app.ico')))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='项目札记')
if mac:
    app = BUNDLE(coll, name='项目札记.app', icon=str(root / 'assets' / 'app.icns'),
        bundle_identifier='local.bujidao.project-notes', version=app_version,
        info_plist={'CFBundleDisplayName': '项目札记',
                    'CFBundleVersion': app_version,
                    'CFBundleDevelopmentRegion': 'zh_CN',
                    'NSHighResolutionCapable': True,
                    'NSAppTransportSecurity': {'NSAllowsLocalNetworking': True},
                    'LSMinimumSystemVersion': '12.0'})
