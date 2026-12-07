"""
Smoke test for the standalone executable (or any ChemConverter command line).

Runs with a fresh, empty home directory:
  1. --version (optionally compared with --expect-version) and --help
  2. convert of a CSV fixture matching the public profile 8079b064 (UV-VIS, Wavelength/Abs)
  3. licenses: AGPL text, source code location and third-party notices (also with --output)
  4. local web GUI with --no-browser: GET /, /admin, /index.js, /standalone-info,
     a second start must detect the running instance, then /shutdown

Only the standard library is used.

Usage:
  python build_utils/smoke_test.py [--expect-version X] [--expect-bundled-profiles] -- <command...>
  e.g. -- dist/ChemConverterApp     or     -- python -m converter_app
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURE = ROOT_DIR / 'test_static' / 'test_files' / 'smoke' / 'uvvis_wavelength_abs.csv'
STARTUP_TIMEOUT = 240
COMMAND_TIMEOUT = 600


def log(message: str):
    print(f'[smoke] {message}', flush=True)


def fail(message: str):
    log(f'FAILED: {message}')
    sys.exit(1)


def run(cmd: list[str], env: dict, cwd: Path, timeout: int = COMMAND_TIMEOUT) -> subprocess.CompletedProcess:
    log(f'$ {" ".join(cmd)}')
    start = time.monotonic()
    result = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=timeout, check=False)
    log(f'  exit code {result.returncode} after {time.monotonic() - start:.1f}s')
    for name, text in (('stdout', result.stdout), ('stderr', result.stderr)):
        if text.strip():
            log(f'  {name}:\n' + '\n'.join(f'    {line}' for line in text.strip().splitlines()[-40:]))
    return result


def http_get(url: str, timeout: float = 10) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, response.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', errors='replace')


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def kill_tree(process: subprocess.Popen):
    if process.poll() is not None:
        return
    if sys.platform == 'win32':
        # the onefile bootloader starts a child process, kill the whole tree
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True, check=False)
    else:
        process.kill()
    process.wait(timeout=30)


def check_version(cmd, env, work, expect_version):
    result = run(cmd + ['--version'], env, work)
    if result.returncode != 0:
        fail('--version returned a non-zero exit code')
    first_line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ''
    if not first_line.startswith('chemotion-converter-app '):
        fail(f'unexpected --version output: {first_line!r}')
    if expect_version and first_line != f'chemotion-converter-app {expect_version}':
        fail(f'expected version {expect_version!r}, got {first_line!r}')
    if run(cmd + ['--help'], env, work).returncode != 0:
        fail('--help returned a non-zero exit code')


def check_convert(cmd, env, work, home, expect_bundled_profiles):
    input_file = work / FIXTURE.name
    shutil.copy(FIXTURE, input_file)
    result = run(cmd + ['convert', '-i', str(input_file), '-o', 'jcampzip'], env, work)
    if result.returncode != 0:
        fail('convert returned a non-zero exit code')
    output_file = Path(str(input_file) + '.zip')
    if not output_file.is_file():
        fail(f'convert did not create {output_file}')
    with zipfile.ZipFile(output_file) as zf:
        names = zf.namelist()
    if not names:
        fail(f'{output_file} is empty')
    log(f'  {output_file.name} contains {len(names)} files')

    profiles = list((home / '.ChemConverter' / 'profiles' / 'cli').glob('*.json'))
    log(f'  {len(profiles)} profiles installed in the fresh home directory')
    if expect_bundled_profiles and not profiles:
        fail('no bundled profiles were installed')


def check_licenses(cmd, env, work, expect_bundled_notices):
    result = run(cmd + ['licenses'], env, work)
    if result.returncode != 0:
        fail('licenses returned a non-zero exit code')
    text = result.stdout
    for marker in ('GNU AFFERO GENERAL PUBLIC LICENSE', 'Corresponding source code: https://github.com/'):
        if marker not in text:
            fail(f'licenses output does not contain {marker!r}')
    notices_marker = 'THIRD-PARTY NOTICES' if expect_bundled_notices else 'hird-party notices'
    if notices_marker.lower() not in text.lower():
        fail(f'licenses output does not contain {notices_marker!r}')
    output_file = work / 'licenses.txt'
    result = run(cmd + ['licenses', '--output', str(output_file)], env, work)
    if result.returncode != 0 or not output_file.is_file():
        fail('licenses --output did not write the file')
    written = output_file.read_text(encoding='utf-8')
    if written.strip() != text.strip():
        fail('licenses --output differs from the terminal output')
    log(f'  licenses: {len(text.splitlines())} lines, {len(text)} characters')


def check_gui(cmd, env, work):
    port = free_port()
    base = f'http://127.0.0.1:{port}'
    log(f'$ {" ".join(cmd)} --no-browser --port {port}  (background)')
    start = time.monotonic()
    server_log = work / 'gui.log'
    with open(server_log, 'w', encoding='utf-8') as log_fp:
        process = subprocess.Popen(cmd + ['--no-browser', '--port', str(port)], env=env, cwd=work,
                                   stdout=log_fp, stderr=subprocess.STDOUT)
    try:
        while True:
            if process.poll() is not None:
                fail(f'GUI server exited with code {process.returncode}:\n{server_log.read_text(errors="replace")}')
            try:
                status, _ = http_get(f'{base}/standalone-info', timeout=2)
                if status == 200:
                    break
            except (urllib.error.URLError, OSError):
                pass
            if time.monotonic() - start > STARTUP_TIMEOUT:
                fail(f'GUI server not reachable after {STARTUP_TIMEOUT}s')
            time.sleep(1)
        log(f'  GUI server ready after {time.monotonic() - start:.1f}s')

        for path, marker in (('/', '<div id="root">'), ('/admin', '<div id="root">'),
                             ('/index.js', None), ('/admin/index.js', None)):
            status, body = http_get(base + path)
            if status != 200:
                fail(f'GET {path} returned {status}')
            if marker and marker not in body:
                fail(f'GET {path} does not contain {marker!r}')
            if path.endswith('.js') and '127.0.0.1:5000' in body:
                fail(f'GET {path} still contains the hard-coded backend URL')
            log(f'  GET {path} -> {status} ({len(body)} bytes)')

        status, body = http_get(base + '/standalone-info')
        log(f'  GET /standalone-info -> {status} {body.strip()}')
        info = json.loads(body)
        if info.get('app') != 'chemotion-converter-app':
            fail('unexpected /standalone-info response')

        second = run(cmd + ['--no-browser', '--port', str(port)], env, work, timeout=STARTUP_TIMEOUT)
        if second.returncode != 0 or 'already running' not in second.stdout:
            fail('second start did not detect the running instance')

        http_get(base + '/shutdown')
        try:
            process.wait(timeout=30)
            log(f'  GUI server stopped via /shutdown (exit code {process.returncode})')
        except subprocess.TimeoutExpired:
            fail('GUI server did not stop after /shutdown')
    finally:
        kill_tree(process)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--expect-version', help='exact version expected in the first line of --version')
    parser.add_argument('--expect-bundled-profiles', action='store_true',
                        help='fail if no profiles are installed into the fresh home directory')
    parser.add_argument('command', nargs=argparse.REMAINDER, help='command to test (after --)')
    args = parser.parse_args()
    # drop only the leading separator; later '--' belong to the tested command
    cmd = args.command[1:] if args.command[:1] == ['--'] else list(args.command)
    if not cmd:
        parser.error('no command given')
    if Path(cmd[0]).exists():
        cmd[0] = str(Path(cmd[0]).absolute())

    with tempfile.TemporaryDirectory(prefix='cca-smoke-') as tmp:
        home = Path(tmp) / 'home'
        work = Path(tmp) / 'work'
        home.mkdir()
        work.mkdir()
        env = dict(os.environ)
        env.update({'HOME': str(home), 'USERPROFILE': str(home), 'PYTHONUNBUFFERED': '1'})
        env.pop('LOG_FILE', None)

        check_version(cmd, env, work, args.expect_version)
        check_convert(cmd, env, work, home, args.expect_bundled_profiles)
        check_licenses(cmd, env, work, args.expect_bundled_profiles)
        check_gui(cmd, env, work)
    log('all checks passed')


if __name__ == '__main__':
    main()
