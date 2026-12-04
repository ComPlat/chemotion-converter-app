"""
PyInstaller runtime hook (Linux): use the libmagic library and database bundled
with the executable instead of relying on the host's libmagic1 package.

Pre-loading the bundled library by its full path makes the later
ctypes.CDLL('libmagic.so.1') of python-magic resolve to it; MAGIC tells
libmagic which database to load.
"""
import ctypes
import os
import sys

_BUNDLE_DIR = getattr(sys, '_MEIPASS', None)
if _BUNDLE_DIR:
    _MGC = os.path.join(_BUNDLE_DIR, 'magic.mgc')
    _LIB = os.path.join(_BUNDLE_DIR, 'libmagic.so.1')
    if os.path.isfile(_MGC):
        os.environ['MAGIC'] = _MGC
    if os.path.isfile(_LIB):
        try:
            ctypes.CDLL(_LIB)
        except OSError:
            pass
