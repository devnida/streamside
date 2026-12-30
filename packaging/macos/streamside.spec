# PyInstaller recipe for streamside.app, run through build.sh
import ctypes.util
import os

from PyInstaller.utils.hooks import collect_all

from streamside import __version__

os.environ.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib:/usr/lib")
libmpv = ctypes.util.find_library("mpv")
if not libmpv:
    raise SystemExit("libmpv not found: brew install mpv")

datas, binaries, hiddenimports = collect_all("streamlink")
datas.append(("../../src/streamside/chevron.svg", "streamside"))
binaries.append((libmpv, "."))

a = Analysis(["entry.py"], pathex=["../../src"], datas=datas, binaries=binaries,
             hiddenimports=hiddenimports + ["streamlink_cli.main"], excludes=["tkinter"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="streamside", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="streamside")
app = BUNDLE(coll, name="streamside.app", icon="../../build/streamside.icns",
             bundle_identifier="io.github.devnida.streamside", version=__version__,
             info_plist={"NSHighResolutionCapable": True,
                         "LSApplicationCategoryType": "public.app-category.video"})
