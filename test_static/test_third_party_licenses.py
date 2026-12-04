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
