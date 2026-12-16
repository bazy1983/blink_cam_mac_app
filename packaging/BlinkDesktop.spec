# PyInstaller spec for Blink Desktop.app. Build with ./build_app.sh
from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    ["../app.py"],
    pathex=[".."],
    datas=[("../static", "static")],
    hiddenimports=collect_submodules("keyring.backends") + collect_submodules("blinkpy"),
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Blink Desktop",
          console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Blink Desktop", upx=False)
app = BUNDLE(
    coll,
    name="Blink Desktop.app",
    icon="AppIcon.icns",
    bundle_identifier="local.blinkdesktop",
    info_plist={
        "CFBundleDisplayName": "Blink Desktop",
        "CFBundleShortVersionString": "1.0.1",
        "CFBundleVersion": "2",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHumanReadableCopyright": "Personal build",
    },
)
