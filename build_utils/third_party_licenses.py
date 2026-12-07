"""
Third-party license notices and license gate of the standalone executables.

Generation (called by ChemConverterApp.spec after the PyInstaller Analysis):
every file PyInstaller bundles is attributed to its origin -- an installed
Python distribution, CPython, the staging folder of prepare_standalone.py, or
a non-pip component of build_utils/licenses/supplement.json. For each
component the license (SPDX expression) and all license/notice files are
collected, and the license gate is applied (build_utils/licenses/policy.json,
reviewed overrides in build_utils/licenses/overrides.json):

* UNKNOWN or rejected licenses fail the build,
* a binary that cannot be attributed to any component fails the build,
* a component without license text fails the build,
* licenses listed under 'pending_review' pass with a warning.

Output: THIRD_PARTY_NOTICES.txt (bundled into the executable) and
third_party_licenses.json (per platform, merged by the release workflows).

Only the standard library is used, so the 'render' and 'markdown' commands
also run on a plain runner:

  python -I build_utils/third_party_licenses.py render linux.json windows.json -o THIRD_PARTY_NOTICES.txt
  python -I build_utils/third_party_licenses.py markdown linux.json windows.json
  python -I build_utils/third_party_licenses.py markdown --from-release vX.Y.Z   (needs the gh CLI)

'markdown' writes licenses/THIRD_PARTY_NOTICES.{md,json} (the repository copy, updated by a
normal PR after a release; CI never pushes it).
"""
import argparse
import glob
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

LICENSES_DIR = Path(__file__).resolve().parent / 'licenses'
ROOT_DIR = Path(__file__).resolve().parent.parent
# supplement components without own license text: their conditions are part of the
# CPython license text ('Additional Conditions for this Windows binary build')
CPYTHON_COVERED_COMPONENTS = ('msvc-runtime', 'ucrt')
APP_DIST = 'chemotion-converter-app'
APP_REPOSITORY = 'ComPlat/chemotion-converter-app'
RELEASE_WORKFLOW = 'release.yml'
RELEASE_ARTIFACT = 'third-party-licenses-release'
FORMAT = 1
PLATFORM_LABELS = {'linux': 'Linux x86_64', 'win32': 'Windows x64'}

# Distributions that are part of the build tooling; their bundled run-time parts
# (PyInstaller bootloader and run-time hooks) are covered by the 'pyinstaller' component.
PYINSTALLER_DISTS = {'pyinstaller', 'pyinstaller-hooks-contrib'}

_LICENSE_FILE_PATTERN = re.compile(r'^(LICEN[CS]E|COPYING|NOTICE|COPYRIGHT)', re.IGNORECASE)
_SPDX_ID_PATTERN = re.compile(r'^(LicenseRef-[A-Za-z0-9.-]+|[A-Za-z0-9][A-Za-z0-9.+-]*)$')

# Free-text license names and trove classifiers (lower case, without the
# "License :: " / "OSI Approved :: " prefixes) mapped to SPDX expressions.
LICENSE_NAME_MAP = {
    'mit': 'MIT', 'mit license': 'MIT', 'the mit license': 'MIT', 'mit-cmu': 'MIT-CMU',
    'bsd': 'LicenseRef-BSD-unspecified', 'bsd license': 'LicenseRef-BSD-unspecified',
    'new bsd': 'BSD-3-Clause', 'new bsd license': 'BSD-3-Clause', 'modified bsd': 'BSD-3-Clause',
    '3-clause bsd': 'BSD-3-Clause', '3-clause bsd license': 'BSD-3-Clause', 'bsd 3-clause': 'BSD-3-Clause',
    'bsd 3-clause license': 'BSD-3-Clause', 'bsd-3': 'BSD-3-Clause', 'simplified bsd': 'BSD-2-Clause',
    'bsd 2-clause license': 'BSD-2-Clause',
    'apache software license': 'Apache-2.0', 'apache 2.0': 'Apache-2.0', 'apache 2': 'Apache-2.0',
    'apache license 2.0': 'Apache-2.0', 'apache license, version 2.0': 'Apache-2.0',
    'apache license version 2.0': 'Apache-2.0', 'apache-2': 'Apache-2.0', 'apache': 'Apache-2.0',
    'python software foundation license': 'PSF-2.0', 'psf': 'PSF-2.0', 'psfl': 'PSF-2.0',
    'psf license': 'PSF-2.0',
    'mozilla public license 2.0 (mpl 2.0)': 'MPL-2.0', 'mpl 2.0': 'MPL-2.0', 'mpl-2': 'MPL-2.0',
    'isc license (iscl)': 'ISC', 'isc license': 'ISC',
    'zope public license': 'ZPL-2.1', 'zpl 2.1': 'ZPL-2.1', 'zpl': 'ZPL-2.1',
    'historical permission notice and disclaimer (hpnd)': 'HPND',
    'the unlicense (unlicense)': 'Unlicense', 'unlicense': 'Unlicense',
    'cc0 1.0 universal (cc0 1.0) public domain dedication': 'CC0-1.0',
    'zlib/libpng license': 'Zlib',
    'gnu affero general public license v3': 'AGPL-3.0-only',
    'gnu affero general public license v3 or later (agplv3+)': 'AGPL-3.0-or-later',
    'gnu general public license v2 (gplv2)': 'GPL-2.0-only',
    'gnu general public license v2 or later (gplv2+)': 'GPL-2.0-or-later',
    'gnu general public license v3 (gplv3)': 'GPL-3.0-only',
    'gnu general public license v3 or later (gplv3+)': 'GPL-3.0-or-later',
    'gnu lesser general public license v2 (lgplv2)': 'LGPL-2.0-only',
    'gnu lesser general public license v2 or later (lgplv2+)': 'LGPL-2.0-or-later',
    'gnu lesser general public license v3 (lgplv3)': 'LGPL-3.0-only',
    'gnu lesser general public license v3 or later (lgplv3+)': 'LGPL-3.0-or-later',
    'gpl': 'LicenseRef-GPL-unspecified', 'gnu general public license (gpl)': 'LicenseRef-GPL-unspecified',
    'gnu library or lesser general public license (lgpl)': 'LicenseRef-LGPL-unspecified',
    'public domain': 'LicenseRef-Public-Domain',
    'other/proprietary license': 'LicenseRef-Proprietary',
    'dual licensed - gnu affero gpl 3.0 or artifex commercial license':
        'AGPL-3.0-only OR LicenseRef-Artifex-Commercial',
}


class LicenseGateError(Exception):
    """
    Raised if the bundled components violate the license policy
    """


# ----------------------------
# Policy and SPDX expressions
# ----------------------------
def load_json(name: str) -> dict:
    """
    :return: content of build_utils/licenses/<name>
    """
    return json.loads((LICENSES_DIR / name).read_text(encoding='utf-8'))


class Policy:
    """
    License allowlist (see build_utils/licenses/policy.json)
    """

    def __init__(self, data: Optional[dict] = None):
        data = data or load_json('policy.json')
        self.allowed = set(data['allowed'])
        self.allowed_patterns = [re.compile(p) for p in data.get('allowed_patterns', [])]
        self.pending = dict(data.get('pending_review', {}))
        self.system_libraries = dict(data.get('system_libraries', {}))
        self.rejected = set(data.get('rejected', []))
        self.deprecated = dict(data.get('deprecated_ids', {}))

    def normalize(self, license_id: str) -> str:
        """
        :return: current SPDX id for deprecated ids
        """
        return self.deprecated.get(license_id, license_id)

    def status(self, license_id: str) -> str:
        """
        :return: 'allowed', 'pending' or 'rejected' (unknown ids are rejected)
        """
        license_id = self.normalize(license_id)
        if license_id in self.rejected:
            return 'rejected'
        if (license_id in self.allowed or license_id in self.system_libraries
                or any(p.search(license_id) for p in self.allowed_patterns)):
            return 'allowed'
        if license_id in self.pending:
            return 'pending'
        return 'rejected'


def tokenize(expression: str) -> list[str]:
    """
    Splits an SPDX license expression into tokens.
    """
    return re.findall(r'\(|\)|[^\s()]+', expression)


def parse_expression(expression: str):
    """
    Parses an SPDX expression into nested tuples:
    ('OR', [..]), ('AND', [..]) or ('ID', license_id, exception_or_None).
    :raises ValueError: if the expression is invalid
    """
    tokens = tokenize(expression)
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else None

    def take():
        nonlocal position
        position += 1
        return tokens[position - 1]

    def parse_or():
        items = [parse_and()]
        while peek() and peek().upper() == 'OR':
            take()
            items.append(parse_and())
        return items[0] if len(items) == 1 else ('OR', items)

    def parse_and():
        items = [parse_atom()]
        while peek() and peek().upper() == 'AND':
            take()
            items.append(parse_atom())
        return items[0] if len(items) == 1 else ('AND', items)

    def parse_atom():
        token = peek()
        if token is None:
            raise ValueError(f'unexpected end of {expression!r}')
        if token == '(':
            take()
            node = parse_or()
            if peek() != ')':
                raise ValueError(f'missing ")" in {expression!r}')
            take()
            return node
        take()
        if token.upper() in ('AND', 'OR', 'WITH') or token == ')' or not _SPDX_ID_PATTERN.match(token):
            raise ValueError(f'unexpected {token!r} in {expression!r}')
        exception = None
        if peek() and peek().upper() == 'WITH':
            take()
            exception = take() if peek() else None
            if exception is None:
                raise ValueError(f'missing exception in {expression!r}')
        return ('ID', token, exception)

    node = parse_or()
    if position != len(tokens):
        raise ValueError(f'unexpected {tokens[position]!r} in {expression!r}')
    return node


def license_ids(node) -> list[str]:
    """
    :return: all license ids of a parsed expression
    """
    if node[0] == 'ID':
        return [node[1]]
    return [i for child in node[1] for i in license_ids(child)]


def to_expression(node) -> str:
    """
    :return: SPDX expression string of a parsed expression
    """
    if node[0] == 'ID':
        return node[1] + (f' WITH {node[2]}' if node[2] else '')
    parts = [to_expression(c) if c[0] == 'ID' or c[0] == node[0] else f'({to_expression(c)})' for c in node[1]]
    return f' {node[0]} '.join(parts)


def evaluate(node, policy: Policy) -> tuple[str, Optional[object]]:
    """
    Applies the policy to a parsed expression. OR picks the best alternative,
    AND requires every part.

    :return: (status, node actually used) -- status 'allowed', 'pending' or 'rejected'
    """
    rank = {'allowed': 0, 'pending': 1, 'rejected': 2}
    if node[0] == 'ID':
        return policy.status(node[1]), node
    results = [evaluate(child, policy) for child in node[1]]
    if node[0] == 'OR':
        return min(results, key=lambda r: rank[r[0]])
    worst = max((r[0] for r in results), key=lambda s: rank[s])
    return worst, ('AND', [r[1] for r in results])


def name_to_expression(text: str) -> Optional[str]:
    """
    Maps a free-text license name or a trove classifier to an SPDX expression.
    """
    key = text.strip().lower()
    for prefix in ('license :: ', 'osi approved :: '):
        if key.startswith(prefix):
            key = key[len(prefix):]
    key = key.removeprefix('osi approved :: ')
    return LICENSE_NAME_MAP.get(key)


def is_spdx_expression(text: str, policy: Policy) -> bool:
    """
    :return: True if text parses as SPDX expression with ids known to the policy
    """
    try:
        node = parse_expression(text)
    except ValueError:
        return False
    known = (policy.allowed | policy.rejected | set(policy.pending) | set(policy.deprecated)
             | set(policy.system_libraries))
    return all(i in known or any(p.search(i) for p in policy.allowed_patterns) for i in license_ids(node))


# ----------------------------
# Python distributions
# ----------------------------
def canonical(name: str) -> str:
    """
    :return: normalized distribution name (PEP 503)
    """
    return re.sub(r'[-_.]+', '-', name).lower()


def distribution_license(dist, policy: Policy, overrides: dict) -> tuple[str, str]:
    # pylint: disable=too-many-return-statements
    """
    Determines the SPDX expression of an installed distribution.

    :return: (expression, source) -- expression 'UNKNOWN' if nothing usable is declared
    """
    name = canonical(dist.metadata['Name'])
    if name in overrides:
        return overrides[name]['license'], 'override'
    meta = dist.metadata
    expression = (meta.get('License-Expression') or '').strip()
    if expression:
        return expression, 'License-Expression'
    license_field = (meta.get('License') or '').strip()
    if license_field and len(license_field) < 120 and '\n' not in license_field:
        mapped = name_to_expression(license_field)
        if mapped:
            return mapped, 'License'
        if is_spdx_expression(license_field, policy):
            return license_field, 'License'
    elif license_field:
        # the whole license text in the License field: use its title line (e.g. "MIT License")
        mapped = name_to_expression(license_field.splitlines()[0])
        if mapped:
            return mapped, 'License (title line of the license text)'
    classifiers = [c for c in meta.get_all('Classifier') or [] if c.startswith('License ::')]
    mapped = [name_to_expression(c) for c in classifiers]
    mapped = [m for m in mapped if m]
    if mapped:
        # several license classifiers: conservatively all of them must be acceptable
        unique = list(dict.fromkeys(mapped))
        return (' AND '.join(f'({m})' if ' ' in m else m for m in unique)), 'Classifier'
    return 'UNKNOWN', 'none'


def distribution_texts(dist) -> list[dict]:
    """
    :return: all license / notice files shipped in the .dist-info folder
    """
    texts = {}
    for file in dist.files or []:
        parts = Path(str(file)).parts
        if not parts or not parts[0].endswith('.dist-info'):
            continue
        if not ('licenses' in parts[1:-1] or _LICENSE_FILE_PATTERN.match(parts[-1]) or
                (len(parts) > 2 and parts[1] == 'licenses')):
            continue
        path = Path(dist.locate_file(file))
        if path.is_file():
            relative = '/'.join(parts[1:])
            texts[relative] = path.read_text(encoding='utf-8', errors='replace')
    return [{'name': name, 'text': text} for name, text in sorted(texts.items())]


def distribution_url(dist) -> str:
    """
    :return: project URL of a distribution
    """
    meta = dist.metadata
    urls = {}
    for entry in meta.get_all('Project-URL') or []:
        label, _, url = entry.partition(',')
        urls[label.strip().lower()] = url.strip()
    for key in ('source', 'source code', 'repository', 'homepage', 'home', 'github'):
        if urls.get(key):
            return urls[key]
    return meta.get('Home-page') or next(iter(urls.values()), '')


def build_file_owner_map() -> dict[str, object]:
    """
    :return: absolute (resolved) file path -> installed distribution
    """
    owners = {}
    for dist in importlib.metadata.distributions():
        for file in dist.files or []:
            try:
                owners[os.path.normcase(str(Path(dist.locate_file(file)).resolve()))] = dist
            except (OSError, RuntimeError):
                continue
    return owners


# ----------------------------
# Texts of non-pip components
# ----------------------------
def read_text_spec(spec: dict) -> dict:
    """
    Reads a supplement text: first existing candidate path (glob), else the maintained file.
    """
    for candidate in spec.get('candidates', []):
        for path in sorted(glob.glob(candidate)):
            if os.path.isfile(path):
                return {'name': path, 'text': Path(path).read_text(encoding='utf-8', errors='replace')}
    if spec.get('file'):
        path = LICENSES_DIR / spec['file']
        return {'name': f'build_utils/licenses/{spec["file"]}', 'text': path.read_text(encoding='utf-8')}
    raise LicenseGateError(f'No license text found for {spec}')


def python_build_standalone_licenses(cache_dir: Path) -> Optional[dict]:
    # pylint: disable=too-many-locals
    """
    For a python-build-standalone interpreter (uv), downloads the "full"
    archive of exactly the same release and returns its license metadata and
    files (the install_only archive used by uv does not contain them).

    :return: component dict, or None if the interpreter is not python-build-standalone
    """
    base = Path(sys.base_prefix).resolve()
    build_file = base / 'BUILD'
    match = re.match(r'^cpython-(\d+\.\d+\.\d+)-linux-(x86_64|aarch64)-gnu$', base.name)
    if not build_file.is_file() or not match:
        return None
    release = build_file.read_text(encoding='utf-8').strip()
    version, arch = match.groups()
    asset = f'cpython-{version}+{release}-{arch}-unknown-linux-gnu-debug-full.tar.zst'
    url = (f'https://github.com/astral-sh/python-build-standalone/releases/download/{release}/'
           f'{asset.replace("+", "%2B")}')
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / asset
    if not archive.is_file():
        print(f'Downloading CPython license files from {url}')
        request = urllib.request.Request(url, headers={'User-Agent': 'chemotion-converter-app-build'})
        with urllib.request.urlopen(request, timeout=300) as response, open(str(archive) + '.part', 'wb') as fp:
            while chunk := response.read(1024 * 1024):
                fp.write(chunk)
        os.replace(str(archive) + '.part', archive)

    files = {}
    with subprocess.Popen(['zstd', '-dc', str(archive)], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode='r|') as tar:
            for member in tar:
                if member.isfile() and (member.name == 'python/PYTHON.json'
                                        or member.name.startswith('python/licenses/')):
                    files[member.name] = tar.extractfile(member).read().decode('utf-8', errors='replace')
    if proc.returncode:
        raise LicenseGateError(f'zstd failed for {archive}')
    info = json.loads(files.pop('python/PYTHON.json'))
    ids = list(info.get('licenses') or [])
    for variants in info['build_info']['extensions'].values():
        for variant in variants:
            ids += variant.get('licenses') or []
            if variant.get('license_public_domain'):
                ids.append('LicenseRef-Public-Domain')
    ids = list(dict.fromkeys(ids))
    note = None
    # Reviewed override: python-build-standalone lists "Apache-2.0, OpenSSL" for _ssl/_hashlib because
    # it ships the OpenSSL 1.1 text next to the OpenSSL 3 text. The interpreter links OpenSSL 3,
    # which is Apache-2.0 only, so the old OpenSSL license (and its text) does not apply.
    if 'OpenSSL' in ids and 'python/licenses/LICENSE.openssl-3.txt' in files:
        ids.remove('OpenSSL')
        if 'Apache-2.0' not in ids:
            ids.append('Apache-2.0')
        files.pop('python/licenses/LICENSE.openssl-1.1.txt', None)
        note = ('OpenSSL 3 (Apache-2.0): the "OpenSSL" license id and the OpenSSL 1.1 text listed by '
                'python-build-standalone do not apply (reviewed override).')
    texts = [{'name': name.removeprefix('python/'), 'text': text} for name, text in sorted(files.items())]
    return {
        'id': 'cpython',
        'kind': 'runtime',
        'name': 'CPython (python-build-standalone)',
        'version': f'{version} (python-build-standalone {release})',
        'license': ' AND '.join(ids),
        'license_source': 'python-build-standalone PYTHON.json (core and all built-in extension modules)',
        'url': 'https://github.com/astral-sh/python-build-standalone',
        'texts': texts,
        **({'note': note} if note else {}),
    }


def cpython_component(cache_dir: Path) -> dict:
    """
    :return: component of the CPython interpreter used for the build
    """
    incorporated = read_text_spec({'file': 'texts/cpython-3.13-incorporated-software.txt'})
    version = '.'.join(map(str, sys.version_info[:3]))
    if sys.platform.startswith('linux'):
        component = python_build_standalone_licenses(cache_dir)
        if component is None:
            if os.environ.get('CCA_ALLOW_INCOMPLETE_NOTICES') != '1':
                raise LicenseGateError(
                    'Linux builds need python-build-standalone (uv) to collect the CPython license files; '
                    'set CCA_ALLOW_INCOMPLETE_NOTICES=1 for local experiments')
            component = {'id': 'cpython', 'kind': 'runtime', 'name': 'CPython', 'version': version,
                         'license': 'Python-2.0', 'license_source': 'reviewed',
                         'url': 'https://www.python.org/', 'texts': [],
                         'note': 'INCOMPLETE: license files of the bundled libraries were not collected.'}
            license_txt = Path(sys.base_prefix) / 'lib' / f'python{sys.version_info[0]}.{sys.version_info[1]}' / 'LICENSE.txt'
            if license_txt.is_file():
                component['texts'].append({'name': 'LICENSE.txt', 'text': license_txt.read_text(encoding='utf-8')})
        component['texts'].append(incorporated)
        return component

    # Windows: python.org build; LICENSE.txt contains the licenses of the bundled
    # libraries (bzip2, libffi, OpenSSL, Tcl/Tk) and the Microsoft runtime conditions.
    license_txt = Path(sys.base_prefix) / 'LICENSE.txt'
    if not license_txt.is_file():
        raise LicenseGateError(f'{license_txt} not found')
    return {
        'id': 'cpython',
        'kind': 'runtime',
        'name': 'CPython (python.org Windows build)',
        'version': version,
        'license': ('Python-2.0 AND CNRI-Python AND bzip2-1.0.6 AND MIT AND Apache-2.0 AND TCL AND Zlib '
                    'AND BSD-2-Clause AND LicenseRef-Public-Domain'),
        'license_source': 'reviewed (LICENSE.txt of the python.org Windows build and Doc/license.rst)',
        'url': 'https://www.python.org/',
        'texts': [
            {'name': 'LICENSE.txt', 'text': license_txt.read_text(encoding='utf-8', errors='replace')},
            incorporated,
            read_text_spec({'file': 'texts/sqlite-LICENSE.txt'}),
            read_text_spec({'file': 'texts/xz-5.2-COPYING.txt'}),
        ],
    }


def pyinstaller_component() -> dict:
    """
    :return: component of the PyInstaller bootloader and run-time modules
    """
    dist = importlib.metadata.distribution('pyinstaller')
    return {
        'id': 'pyinstaller',
        'kind': 'runtime',
        'name': 'PyInstaller bootloader and run-time modules',
        'version': dist.version,
        'license': 'GPL-2.0-or-later WITH Bootloader-exception AND Apache-2.0',
        'license_source': 'reviewed (COPYING.txt: bootloader GPL-2.0-or-later with bootloader exception, '
                          'run-time hooks Apache-2.0)',
        'url': 'https://pyinstaller.org/',
        'texts': distribution_texts(dist),
    }


def client_component(staging: Path) -> dict:
    """
    :return: component of the bundled web client (npm package)
    """
    refs = json.loads((ROOT_DIR / 'build_utils' / 'external_refs.json').read_text(encoding='utf-8'))
    texts = []
    license_file = staging / 'client_license' / 'LICENSE'
    if license_file.is_file():
        texts.append({'name': 'LICENSE', 'text': license_file.read_text(encoding='utf-8', errors='replace')})
    for path in sorted((staging / 'client_build').rglob('*.LICENSE.txt')):
        texts.append({'name': 'public/' + path.relative_to(staging / 'client_build').as_posix(),
                      'text': path.read_text(encoding='utf-8', errors='replace')})
    return {
        'id': 'npm-client',
        'kind': 'javascript',
        'name': refs['client']['npm_package'],
        'version': refs['client']['version'],
        'license': 'AGPL-3.0-or-later',
        'license_source': 'package.json of the npm package; bundled third-party notices in *.LICENSE.txt',
        'url': 'https://github.com/ComPlat/chemotion-converter-client',
        'texts': texts,
    }


def profiles_component(staging: Path) -> dict:
    """
    :return: component of the bundled public profiles (data)
    """
    info = {}
    build_info = staging / 'build_info.json'
    if build_info.is_file():
        info = json.loads(build_info.read_text(encoding='utf-8')).get('profiles') or {}
    return {
        'id': 'public-profiles',
        'kind': 'data',
        'name': f'Public profiles ({info.get("repo", "ComPlat/chemotion-converter-profiles")})',
        'version': info.get('sha') or info.get('built_at') or '',
        'license': 'AGPL-3.0-only',
        'license_source': 'repository license (same text as LICENSE.txt of this application)',
        'url': 'https://github.com/ComPlat/chemotion-converter-profiles',
        'texts': [{'name': 'LICENSE (AGPL-3.0)', 'text': 'Same license text as LICENSE.txt (GNU AGPL v3).'}],
    }


# ----------------------------
# Generation from a PyInstaller Analysis
# ----------------------------
def _toc_entries(analysis) -> list[tuple[str, str, str]]:
    entries = []
    for toc in (analysis.pure, analysis.binaries, analysis.datas):
        for entry in toc:
            if len(entry) >= 3 and entry[1]:
                entries.append((entry[0], entry[1], entry[2]))
    return entries


def _is_within(path: str, directory: Path) -> bool:
    # compare case-normalized paths (Windows file systems are case-insensitive)
    path = os.path.normcase(os.path.abspath(path))
    directory = os.path.normcase(os.path.abspath(str(directory)))
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


def match_supplement(filename: str, supplement: list[dict]) -> Optional[str]:
    """
    :return: id of the first supplement component matching the file name, or None
             (case-insensitive: Windows DLL names come in any case, e.g. MSVCP140.dll)
    """
    for component in supplement:
        if any(re.search(pattern, filename, re.IGNORECASE) for pattern in component['match']):
            return component['id']
    return None


def allowed_binary_dirs(staging: Path) -> Optional[list[Path]]:
    """
    Directories a bundled Windows binary may be taken from, besides the files of installed
    Python distributions: the interpreter (base and venv prefix), the staging folder and
    System32. Anything else (e.g. a JDK or another tool earlier on PATH) is a build-host leak.

    :return: the directories, or None if the platform is not checked
    """
    if not sys.platform.startswith('win'):
        return None
    system_root = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    return [Path(sys.base_prefix), Path(sys.prefix), staging, system_root / 'System32']


def collect_components(analysis, staging: Path) -> tuple[list[dict], list[str]]:
    # pylint: disable=too-many-locals
    """
    Attributes every bundled file to a component.

    :return: (components, errors)
    """
    policy = Policy()
    overrides = {canonical(k): v for k, v in load_json('overrides.json').get('packages', {}).items()}
    supplement = [c for c in load_json('supplement.json')['components']
                  if any(sys.platform.startswith(p) for p in c['platforms'])]
    owners = build_file_owner_map()
    base_prefix = Path(sys.base_prefix).resolve()
    staging = staging.resolve()
    # only the application package itself; not the whole checkout, which may contain
    # virtual environments (.build-venv, .venv*) whose unowned binaries must fail the gate
    app_package = (ROOT_DIR / 'converter_app').resolve()

    allowed_dirs = allowed_binary_dirs(staging)

    dists, supplement_hits, unattributed, foreign = {}, set(), [], []
    for dest, src, typecode in _toc_entries(analysis):
        resolved = os.path.normcase(str(Path(src).resolve()))
        hit = match_supplement(Path(dest).name, supplement)
        if hit:
            supplement_hits.add(hit)
        owner = owners.get(resolved)
        if owner is None and allowed_dirs is not None and typecode in ('BINARY', 'EXTENSION') \
                and not any(_is_within(resolved, d) for d in allowed_dirs):
            foreign.append(f'{dest} ({src})')
        if owner is not None:
            dists[canonical(owner.metadata['Name'])] = owner
        elif hit or _is_within(resolved, base_prefix) or _is_within(resolved, staging) \
                or _is_within(resolved, app_package):
            continue
        elif typecode in ('BINARY', 'EXTENSION'):
            unattributed.append(f'{dest} ({src})')

    errors = [f'Bundled binary not attributable to any component (add it to '
              f'build_utils/licenses/supplement.json): {u}' for u in sorted(set(unattributed))]
    errors += [f'Bundled binary taken from an unexpected directory (only Python, site-packages, '
               f'System32 and the staging folder are allowed; check PATH): {f}' for f in sorted(set(foreign))]

    components = [cpython_component(staging.parent / 'license-cache'), pyinstaller_component()]
    for name in sorted(dists):
        if name == APP_DIST or name in PYINSTALLER_DISTS:
            continue
        dist = dists[name]
        expression, source = distribution_license(dist, policy, overrides)
        component = {
            'id': f'pypi:{name}',
            'kind': 'python-package',
            'name': dist.metadata['Name'],
            'version': dist.version,
            'license': expression,
            'license_source': source,
            'url': distribution_url(dist),
            'texts': distribution_texts(dist),
        }
        override = overrides.get(name, {})
        if override.get('reason'):
            component['note'] = override['reason']
        for spec in override.get('texts', []):
            component['texts'].append(read_text_spec(spec))
        components.append(component)

    for entry in supplement:
        if entry['id'] not in supplement_hits:
            continue
        components.append({
            'id': entry['id'],
            'kind': 'native-library',
            'name': entry['name'],
            'version': entry.get('version', ''),
            'license': entry['license'],
            'license_source': 'build_utils/licenses/supplement.json (reviewed)',
            'url': entry.get('url', ''),
            'texts': [read_text_spec(spec) for spec in entry.get('texts', [])],
            **({'note': entry['note']} if entry.get('note') else {}),
        })
    components.append(client_component(staging))
    components.append(profiles_component(staging))
    return components, errors


def apply_gate(components: list[dict], policy: Optional[Policy] = None) -> tuple[list[str], list[str]]:
    """
    Evaluates every component against the policy (adds 'status' and 'used_under').

    :return: (errors, warnings)
    """
    policy = policy or Policy()
    errors, warnings = [], []
    for component in components:
        label = f'{component["name"]} {component.get("version", "")}'.strip()
        try:
            node = parse_expression(component['license'])
        except ValueError as e:
            component['status'] = 'rejected'
            errors.append(f'{label}: invalid or unknown license {component["license"]!r} ({e})')
            continue
        status, used = evaluate(node, policy)
        component['status'] = status
        component['used_under'] = to_expression(used)
        if status == 'rejected':
            bad = [i for i in license_ids(used) if policy.status(i) == 'rejected']
            errors.append(f'{label}: license {component["license"]!r} not allowed ({", ".join(bad)})')
        elif status == 'pending':
            pending = sorted({policy.normalize(i) for i in license_ids(used) if policy.status(i) == 'pending'})
            warnings.append(f'{label}: {", ".join(pending)} pending review (not on the allowlist yet)')
        if component['kind'] != 'data' and not component.get('texts'):
            if component['id'] in CPYTHON_COVERED_COMPONENTS:
                continue  # conditions are part of the CPython license text
            errors.append(f'{label}: no license text found')
    return errors, warnings


def build_environment() -> str:
    """
    :return: human-readable description of the build environment (shown in the repository copy)
    """
    parts = []
    if sys.platform.startswith('linux'):
        os_name = ''
        try:
            for line in Path('/etc/os-release').read_text(encoding='utf-8').splitlines():
                if line.startswith('PRETTY_NAME='):
                    os_name = line.split('=', 1)[1].strip().strip('"')
        except OSError:
            pass
        libc, libc_version = platform.libc_ver()
        parts.append(f'{os_name or "Linux"} ({libc} {libc_version}, {platform.machine()})')
    else:
        parts.append(f'{platform.system()} {platform.release()} ({platform.machine()})')
    flavour = 'python-build-standalone' if (Path(sys.base_prefix) / 'BUILD').is_file() else 'python.org/system'
    parts.append(f'Python {platform.python_version()} ({flavour})')
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        parts.append(f'GitHub Actions {os.environ.get("GITHUB_REPOSITORY", "")} '
                     f'{os.environ.get("GITHUB_WORKFLOW", "")} run {os.environ.get("GITHUB_RUN_ID", "")}')
    else:
        parts.append('local build')
    return ', '.join(parts)


def generate_notices(analysis, staging: Path, build_info: Optional[dict] = None) -> tuple[Path, Path]:
    """
    Called from ChemConverterApp.spec after the Analysis. Writes
    staging/THIRD_PARTY_NOTICES.txt and staging/third_party_licenses.json.

    :raises LicenseGateError: if the license gate fails
    """
    components, errors = collect_components(analysis, staging)
    gate_errors, warnings = apply_gate(components)
    errors += gate_errors
    for warning in warnings:
        print(f'LICENSE WARNING: {warning}')
    if errors:
        raise LicenseGateError('License gate failed:\n  ' + '\n  '.join(errors))
    if build_info is None and (staging / 'build_info.json').is_file():
        build_info = json.loads((staging / 'build_info.json').read_text(encoding='utf-8'))
    report = {
        'format': FORMAT,
        'platform': 'linux' if sys.platform.startswith('linux') else sys.platform,
        'generated_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        'environment': build_environment(),
        'build': {k: (build_info or {}).get(k) for k in ('version', 'commit', 'build_kind', 'repository')},
        'warnings': warnings,
        'components': components,
    }
    json_path = staging / 'third_party_licenses.json'
    json_path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
    txt_path = staging / 'THIRD_PARTY_NOTICES.txt'
    txt_path.write_text(render_text([report]), encoding='utf-8')
    print(f'Third-party notices: {len(components)} components, {len(warnings)} pending review -> {txt_path}')
    return txt_path, json_path


# ----------------------------
# Rendering
# ----------------------------
def merge_reports(reports: list[dict]) -> list[dict]:
    """
    Merges the components of several platform reports.

    :return: merged components with 'platforms' and per-platform versions
    """
    merged = {}
    for report in reports:
        platform_id = report.get('platform', '?')
        for component in report['components']:
            # same component on several platforms; differing name or license stay separate entries
            key = (component['id'], component['name'], component['license'])
            entry = merged.setdefault(key, {**component, 'platforms': [], 'versions': {},
                                            'texts': [], '_text_hashes': set()})
            entry['platforms'].append(platform_id)
            entry['versions'][platform_id] = component.get('version', '')
            for text in component.get('texts', []):
                digest = hashlib.sha256(text['text'].encode('utf-8')).hexdigest()
                if digest not in entry['_text_hashes']:
                    entry['_text_hashes'].add(digest)
                    entry['texts'].append(text)
    result = []
    for entry in merged.values():
        entry.pop('_text_hashes')
        result.append(entry)
    order = {'runtime': 0, 'python-package': 1, 'native-library': 2, 'javascript': 3, 'data': 4}
    return sorted(result, key=lambda c: (order.get(c['kind'], 9), c['name'].lower()))


def _version_label(component: dict) -> str:
    versions = component.get('versions') or {}
    unique = set(versions.values())
    if len(unique) <= 1:
        return next(iter(unique), component.get('version', '')) or ''
    return ', '.join(f'{v} ({PLATFORM_LABELS.get(p, p)})' for p, v in versions.items())


def render_text(reports: list[dict]) -> str:
    """
    :return: THIRD_PARTY_NOTICES.txt content for one or more platform reports
    """
    components = merge_reports(reports)
    platforms = ', '.join(PLATFORM_LABELS.get(r.get('platform'), r.get('platform', '?')) for r in reports)
    build = reports[0].get('build') or {}
    out = io.StringIO()
    out.write('THIRD-PARTY NOTICES\n')
    out.write('===================\n\n')
    out.write('Chemotion Converter (chemotion-converter-app) standalone executable\n')
    if build.get('version'):
        out.write(f'Version: {build["version"]}\n')
    if build.get('commit'):
        out.write(f'Commit:  {build["commit"]}\n')
    out.write(f'Platforms: {platforms}\n\n')
    out.write('The application itself is licensed under the GNU Affero General Public License v3.0\n'
              '(see LICENSE.txt). The executable also contains the third-party components listed\n'
              'below; each is distributed under its own license, reproduced in full in this file.\n'
              'Where a component offers a choice of licenses, "used under" names the license\n'
              'under which it is distributed here.\n\n')
    out.write('SUMMARY\n-------\n\n')
    for component in components:
        used = component.get('used_under') or component['license']
        line = f'- {component["name"]} {_version_label(component)}'.rstrip()
        out.write(f'{line}\n    License: {component["license"]}\n')
        if used != component['license']:
            out.write(f'    Used under: {used}\n')
        if len(reports) > 1:
            out.write(f'    Platforms: {", ".join(PLATFORM_LABELS.get(p, p) for p in component["platforms"])}\n')
        if component.get('url'):
            out.write(f'    URL: {component["url"]}\n')
    out.write('\n')
    for component in components:
        title = f'{component["name"]} {_version_label(component)}'.rstrip()
        out.write('=' * 79 + '\n')
        out.write(f'{title}\n')
        out.write(f'License: {component["license"]}\n')
        if component.get('used_under') and component['used_under'] != component['license']:
            out.write(f'Used under: {component["used_under"]}\n')
        if component.get('url'):
            out.write(f'URL: {component["url"]}\n')
        if component.get('note'):
            out.write(f'Note: {component["note"]}\n')
        out.write('=' * 79 + '\n\n')
        for text in component.get('texts', []):
            out.write(f'--- {text["name"]} ---\n\n')
            out.write(text['text'].rstrip() + '\n\n')
    return out.getvalue()


def render_markdown(reports: list[dict]) -> str:
    """
    :return: licenses/THIRD_PARTY_NOTICES.md content (summary table)
    """
    components = merge_reports(reports)
    lines = [
        '# Third-party notices',
        '',
        'Generated by `build_utils/third_party_licenses.py` from the build environments of the standalone '
        'executables. Do not edit by hand; regenerate after a release with '
        '`python build_utils/third_party_licenses.py markdown --from-release vX.Y.Z`.',
        '',
        'Generated from:',
        '',
    ]
    for report in reports:
        build = report.get('build') or {}
        label = PLATFORM_LABELS.get(report.get('platform'), report.get('platform', '?'))
        version = f'version {build["version"]}' if build.get('version') else 'unknown version'
        commit = f', commit {build["commit"][:7]}' if build.get('commit') else ''
        lines.append(f'- {label}: {version}{commit}, built {report.get("generated_at", "?")} -- '
                     f'{report.get("environment", "environment unknown")}')
    lines += [
        '',
        'The full license texts are bundled in the executables (`ChemConverterApp licenses`) and attached to '
        'every GitHub Release as `THIRD_PARTY_NOTICES.txt`. The application itself is licensed under the '
        '[GNU AGPL v3](../LICENSE).',
        '',
        '| Component | Version | License | Used under | Kind | URL |',
        '|-----------|---------|---------|------------|------|-----|',
    ]
    for c in components:
        used = c.get('used_under') or ''
        used = '' if used == c['license'] else f'`{used}`'
        lines.append(f'| {c["name"]} | {_version_label(c)} | `{c["license"]}` | {used} | {c["kind"]} | '
                     f'{c.get("url", "")} |')
    return '\n'.join(lines) + '\n'


def reports_from_release(tag: str, repository: str = APP_REPOSITORY) -> list[Path]:
    """
    Downloads the per-platform reports of the release workflow run of a tag
    (workflow artifact, kept 90 days) with the gh CLI.

    :return: paths of the downloaded reports (Linux first)
    """
    gh = shutil.which('gh')
    if not gh:
        raise SystemExit('The gh CLI is required for --from-release (https://cli.github.com/)')
    # filtered here instead of --branch/--status, which older gh versions do not have
    listing = subprocess.run(
        [gh, 'run', 'list', '--repo', repository, '--workflow', RELEASE_WORKFLOW, '--limit', '100',
         '--json', 'databaseId,headBranch,conclusion'],
        check=False, capture_output=True, text=True)
    if listing.returncode:
        raise SystemExit(f'gh run list failed: {listing.stderr.strip()}')
    runs = [r for r in json.loads(listing.stdout or '[]')
            if r.get('headBranch') == tag and r.get('conclusion') == 'success']
    if not runs:
        raise SystemExit(f'No successful {RELEASE_WORKFLOW} run found for {tag} in {repository}')
    target = Path(tempfile.mkdtemp(prefix='third-party-licenses-'))
    download = subprocess.run([gh, 'run', 'download', str(runs[0]['databaseId']), '--repo', repository,
                               '--name', RELEASE_ARTIFACT, '--dir', str(target)], check=False)
    if download.returncode:
        raise SystemExit(f'Downloading artifact {RELEASE_ARTIFACT} of run {runs[0]["databaseId"]} failed '
                         '(workflow artifacts are kept 90 days)')
    paths = sorted(target.glob('third_party_licenses-*.json'), key=lambda p: 'linux' not in p.name)
    if not paths:
        raise SystemExit(f'Artifact {RELEASE_ARTIFACT} of run {runs[0]["databaseId"]} contains no reports')
    print(f'Using {", ".join(str(p) for p in paths)}')
    return paths


def main():
    """
    Command line: render / markdown from per-platform JSON reports
    """
    parser = argparse.ArgumentParser(description='Render third-party notices from platform reports.')
    sub = parser.add_subparsers(dest='command', required=True)
    render = sub.add_parser('render', help='write THIRD_PARTY_NOTICES.txt')
    render.add_argument('reports', nargs='+', type=Path)
    render.add_argument('-o', '--output', type=Path, required=True)
    markdown = sub.add_parser('markdown', help='write licenses/THIRD_PARTY_NOTICES.{md,json}')
    markdown.add_argument('reports', nargs='*', type=Path, help='per-platform third_party_licenses.json')
    markdown.add_argument('--from-release', metavar='TAG',
                          help=f'download the reports of the {RELEASE_WORKFLOW} run of this tag (gh CLI)')
    markdown.add_argument('--repo', default=APP_REPOSITORY, help='GitHub repository for --from-release')
    markdown.add_argument('--md', type=Path, default=ROOT_DIR / 'licenses' / 'THIRD_PARTY_NOTICES.md')
    markdown.add_argument('--json', type=Path, default=ROOT_DIR / 'licenses' / 'THIRD_PARTY_NOTICES.json')
    args = parser.parse_args()
    if args.command == 'markdown' and args.from_release:
        report_paths = reports_from_release(args.from_release, args.repo)
    else:
        report_paths = args.reports
    if not report_paths:
        parser.error('no reports given')
    reports = [json.loads(Path(p).read_text(encoding='utf-8')) for p in report_paths]
    if args.command == 'render':
        args.output.write_text(render_text(reports), encoding='utf-8')
        print(f'Wrote {args.output}')
    else:
        args.md.write_text(render_markdown(reports), encoding='utf-8')
        merged = merge_reports(reports)
        summary = {'format': FORMAT, 'platforms': [r.get('platform') for r in reports],
                   'components': merged}
        args.json.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
        print(f'Wrote {args.md} and {args.json}')


if __name__ == '__main__':
    sys.exit(main())
