"""
PyInstaller runtime hook: tells the user right away that the start takes a while.

The onefile executable first unpacks itself and then imports the application,
which takes several seconds (longer on the first start or while a virus scanner
checks the unpacked files). Without a message the console window stays empty and
users tend to close it. Runtime hooks run before the application's own imports,
so this is the earliest point Python code can print anything.

Printed to stderr and only on an interactive console, so the output of
--version, licenses, convert etc. stays clean for scripts and pipes.
"""
import sys

if sys.stderr is not None and sys.stderr.isatty():
    print('Starting ChemConverter - this can take 7 to 20 seconds, please wait '
          'and do not close this window ...', file=sys.stderr, flush=True)
