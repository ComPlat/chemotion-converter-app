# -*- mode: python ; coding: utf-8 -*-
# Standalone build of the Chemotion Converter (onefile, console window).
# Build: pyinstaller --noconfirm ChemConverterApp.spec
# Environment variables: see build_utils/prepare_standalone.py (CCA_BUILD_KIND, CCA_COMMIT_SHA, ...)
# --- standard imports ---
import sys, os
sys.path.insert(0, os.path.abspath("./build_utils"))
from pathlib import Path
from prepare_standalone import prepare_standalone, prepare_libmagic
from third_party_licenses import generate_notices
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules

# --- custom pre-build step: client (pinned npm package), public profiles, build info ---
STAGING_DIR = Path(os.environ.get("CCA_STAGING_DIR", "build/standalone")).resolve()
prepare_standalone(STAGING_DIR)

# --- normal PyInstaller stuff ---
block_cipher = None

binaries = []
datas = [
    ('converter_app/', 'converter_app/'),
    (str(STAGING_DIR / 'client_build'), 'client_build/'),
    (str(STAGING_DIR / 'bundled_profiles'), 'bundled_profiles/'),
    (str(STAGING_DIR / 'build_info.json'), '.'),
]
hiddenimports = ['numpy', 'yadg', 'yadg.extractors.eclab.techniques', 'fitz', 'openpyxl', 'gemmi', 'jcamp', 'opusFC', 'xmltodict', 'binary_parser']
# readers and migrations are loaded dynamically (importlib), so PyInstaller would miss
# their third-party imports (e.g. gcode_translator) without analysing them explicitly
hiddenimports += collect_submodules('converter_app')
# first runtime hook: prints a 'please wait' notice before the slow application imports
runtime_hooks = ['build_utils/pyi_rth_startup_notice.py']

if sys.platform == "win32":
    # python-magic-bin ships libmagic and its database
    binaries += collect_dynamic_libs("magic")
    hiddenimports += collect_submodules("magic")
elif sys.platform.startswith("linux"):
    # bundle libmagic + magic.mgc of the (old-glibc) build host, see build_utils/pyi_rth_libmagic.py
    libmagic, magic_mgc = prepare_libmagic(STAGING_DIR)
    binaries.append((str(libmagic), '.'))
    datas.append((str(magic_mgc), '.'))
    runtime_hooks.append('build_utils/pyi_rth_libmagic.py')

a = Analysis(
    ['converter_app/__main__.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=runtime_hooks,
    excludes=[],
    noarchive=False,
    optimize=0,
)

# --- third-party notices + license gate (fails the build on UNKNOWN / not allowed licenses) ---
notices_txt, _notices_json = generate_notices(a, STAGING_DIR)
a.datas += [
    ('LICENSE.txt', os.path.abspath('LICENSE'), 'DATA'),
    ('THIRD_PARTY_NOTICES.txt', str(notices_txt), 'DATA'),
]

pyz = PYZ(a.pure)

# Python UTF-8 mode: files and stdio use UTF-8 by default, also on Windows (cp1252 locale).
# The bootloader only recognizes the flag name 'utf8' ('X utf8_mode=1' is silently ignored).
runtime_options = [('X utf8', None, 'OPTION')]

exe = EXE(
    pyz,
    a.scripts,
    runtime_options,
    a.binaries,
    a.datas,
    name='ChemConverterApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX-packed executables are a frequent cause of anti-virus false positives
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    # the console window shows the URL and log messages; closing it stops the server
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
