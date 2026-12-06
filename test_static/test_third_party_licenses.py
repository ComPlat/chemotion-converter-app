"""
Unit checks of the license gate of the standalone build (build_utils/third_party_licenses.py)
"""
import pytest

from build_utils import third_party_licenses as tpl


@pytest.fixture(name='policy')
def fixture_policy():
    return tpl.Policy()


def status(expression, policy):
    return tpl.evaluate(tpl.parse_expression(expression), policy)[0]


@pytest.mark.parametrize('expression', [
    'MIT', 'BSD-3-Clause', 'BSD-2-Clause', 'LicenseRef-BSD-unspecified', 'Apache-2.0', 'MPL-2.0',
    'GPL-2.0-or-later', 'GPL-3.0-only', 'GPL-3.0+', 'AGPL-3.0', 'LGPL-2.1-or-later', 'ZPL-2.1',
    'Python-2.0 AND CNRI-Python', 'bzip2-1.0.6', 'Sleepycat', 'LicenseRef-Public-Domain',
    'GPL-3.0-or-later WITH GCC-exception-3.1', 'GPL-2.0-or-later WITH Bootloader-exception',
    'LicenseRef-MSVC-Redistributable',
])
def test_allowed(expression, policy):
    assert status(expression, policy) == 'allowed'


@pytest.mark.parametrize('expression', [
    'BSD-4-Clause', 'GPL-2.0-only', 'GPL-2.0', 'UNKNOWN', 'LicenseRef-Proprietary', 'CC-BY-NC-4.0',
    'SomeUnknownLicense', 'MIT AND GPL-2.0-only', 'OpenSSL',
])
def test_rejected(expression, policy):
    assert status(expression, policy) == 'rejected'


def test_bsd_4_clause_rejected_although_bsd_pattern_matches(policy):
    assert any(p.search('BSD-4-Clause') for p in policy.allowed_patterns)
    assert policy.status('BSD-4-Clause') == 'rejected'


def test_dual_license_uses_allowed_alternative(policy):
    result, used = tpl.evaluate(tpl.parse_expression('AGPL-3.0-only OR LicenseRef-Artifex-Commercial'), policy)
    assert result == 'allowed'
    assert tpl.to_expression(used) == 'AGPL-3.0-only'


def test_no_pending_review(policy):
    assert not policy.pending


def test_gate_errors():
    text = [{'name': 'LICENSE', 'text': 'x'}]
    components = [
        {'id': 'a', 'kind': 'python-package', 'name': 'a', 'license': 'UNKNOWN', 'texts': text},
        {'id': 'b', 'kind': 'python-package', 'name': 'b', 'license': 'Foo Bar License', 'texts': text},
        {'id': 'c', 'kind': 'python-package', 'name': 'c', 'license': 'MIT', 'texts': []},
        {'id': 'd', 'kind': 'python-package', 'name': 'd', 'license': 'MIT', 'texts': text},
    ]
    errors, warnings = tpl.apply_gate(components)
    assert len(errors) == 3
    assert not warnings
    assert components[3]['status'] == 'allowed'


@pytest.mark.parametrize('text,expected', [
    ('License :: OSI Approved :: MIT License', 'MIT'),
    ('License :: OSI Approved :: BSD License', 'LicenseRef-BSD-unspecified'),
    ('Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License',
     'AGPL-3.0-only OR LicenseRef-Artifex-Commercial'),
    ('License :: OSI Approved :: GNU General Public License v2 (GPLv2)', 'GPL-2.0-only'),
])
def test_license_name_mapping(text, expected):
    assert tpl.name_to_expression(text) == expected


@pytest.fixture(name='windows_supplement')
def fixture_windows_supplement():
    return [c for c in tpl.load_json('supplement.json')['components'] if 'win32' in c['platforms']]


@pytest.mark.parametrize('filename,expected', [
    ('VCRUNTIME140.dll', 'msvc-runtime'),
    ('vcruntime140_1.dll', 'msvc-runtime'),
    ('MSVCP140.dll', 'msvc-runtime'),
    ('msvcp140_2.dll', 'msvc-runtime'),
    ('ucrtbase.dll', 'ucrt'),
    ('api-ms-win-crt-runtime-l1-1-0.dll', 'ucrt'),
    ('API-MS-WIN-CORE-SYNCH-L1-2-0.DLL', 'ucrt'),
    ('jvm.dll', None),
    ('libssl-3.dll', None),
])
def test_windows_runtime_supplement_match(filename, expected, windows_supplement):
    assert tpl.match_supplement(filename, windows_supplement) == expected


def test_runtime_components_need_no_own_text():
    components = [{'id': cid, 'kind': 'native-library', 'name': cid,
                   'license': 'LicenseRef-MSVC-Redistributable', 'texts': []}
                  for cid in tpl.CPYTHON_COVERED_COMPONENTS]
    errors, _ = tpl.apply_gate(components)
    assert not errors


def test_binary_source_dirs_only_checked_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(tpl.sys, 'platform', 'linux')
    assert tpl.allowed_binary_dirs(tmp_path) is None
    monkeypatch.setattr(tpl.sys, 'platform', 'win32')
    monkeypatch.setenv('SystemRoot', str(tmp_path / 'Windows'))
    dirs = tpl.allowed_binary_dirs(tmp_path / 'staging')
    assert tmp_path / 'Windows' / 'System32' in dirs
    assert tmp_path / 'staging' in dirs


def test_binary_from_foreign_directory_fails(monkeypatch, tmp_path):
    """A runtime DLL taken from e.g. a JDK on PATH must fail although its license is known."""
    python_dir, system32, jdk = tmp_path / 'python', tmp_path / 'System32', tmp_path / 'jdk' / 'bin'
    staging = tmp_path / 'staging'
    for directory in (python_dir, system32, jdk, staging):
        directory.mkdir(parents=True)
    files = {name: directory / name for name, directory in (
        ('VCRUNTIME140.dll', python_dir),
        ('ucrtbase.dll', system32), ('MSVCP140.dll', jdk), ('api-ms-win-crt-heap-l1-1-0.dll', jdk))}
    for path in files.values():
        path.write_bytes(b'')

    class Analysis:  # pylint: disable=too-few-public-methods
        """Minimal stand-in for a PyInstaller Analysis"""
        pure, datas = [], []
        binaries = [(name, str(path), 'BINARY') for name, path in files.items()]

    monkeypatch.setattr(tpl.sys, 'platform', 'win32')
    monkeypatch.setattr(tpl, 'allowed_binary_dirs', lambda _staging: [python_dir, system32, staging])
    monkeypatch.setattr(tpl, 'build_file_owner_map', dict)
    for helper in ('cpython_component', 'client_component', 'profiles_component'):
        monkeypatch.setattr(tpl, helper, lambda _path, name=helper: {'id': name})
    monkeypatch.setattr(tpl, 'pyinstaller_component', lambda: {'id': 'pyinstaller'})

    components, errors = tpl.collect_components(Analysis(), staging)
    assert len(errors) == 2
    assert all('unexpected directory' in e for e in errors)
    assert any('MSVCP140.dll' in e for e in errors)
    assert any('api-ms-win-crt-heap-l1-1-0.dll' in e for e in errors)
    assert {'msvc-runtime', 'ucrt'} <= {c['id'] for c in components}
