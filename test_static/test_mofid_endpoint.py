import io
import os
import shutil
import subprocess
import sys
import time
import zipfile

import pytest
from flask import Flask
from flask.testing import FlaskClient

from converter_app import router as router_module
from converter_app.app import create_app
from converter_app.models import File
from converter_app.readers import cif as cif_module
from werkzeug.datastructures import FileStorage

CIF_DIR = os.path.join(os.path.dirname(__file__), 'test_files', 'cif_files')

MOFID_KEYS = {
    'mofid.mofid', 'mofid.mofkey', 'mofid.smiles', 'mofid.smiles_nodes',
    'mofid.smiles_linkers', 'mofid.topology', 'mofid.cat',
    'mofid.ccdc_number', 'mofid.node_ratios', 'mofid.linker_ratios',
}

# The mofid pipeline needs the Linux x86_64 wheel and Java (Systre) for the topology.
requires_mofid = pytest.mark.skipif(
    cif_module.cif2mofid is None or shutil.which('java') is None,
    reason='mofid_wrapper or a Java runtime is not available')


@pytest.fixture
def app():
    yield create_app()


@pytest.fixture
def client(app: Flask):
    return app.test_client()


def _post_cif(client: FlaskClient, file_name: str):
    with open(os.path.join(CIF_DIR, file_name), 'rb') as cif_file:
        return client.post('/mofid', data={'file': (cif_file, file_name)},
                           content_type='multipart/form-data')


@requires_mofid
@pytest.mark.timeout(300)
@pytest.mark.parametrize('file_name, expected', [
    ('P1-Cu-BTC.cif', {
        'mofid.smiles_nodes': '[Cu][Cu]',
        'mofid.smiles_linkers': '[O-]C(=O)c1cc(cc(c1)C(=O)[O-])C(=O)[O-]',
        'mofid.topology': 'tbo',
        'mofid.cat': '0',
        'mofid.ccdc_number': '',
        # Cu3(BTC)2: 24 paddlewheels and 32 linkers in the cell
        'mofid.node_ratios': '3',
        'mofid.linker_ratios': '4',
    }),
    ('P1-IRMOF-1.cif', {
        'mofid.smiles_nodes': '[Zn][O]([Zn])([Zn])[Zn]',
        'mofid.smiles_linkers': '[O-]C(=O)c1ccc(cc1)C(=O)[O-]',
        'mofid.topology': 'pcu',
        'mofid.cat': '0',
        'mofid.ccdc_number': '',
        # The unit cell cuts Zn4O clusters, so no trustworthy ratio is reported
        'mofid.node_ratios': '',
        'mofid.linker_ratios': '',
    }),
])
def test_mofid(client: FlaskClient, file_name, expected):
    response = _post_cif(client, file_name)

    assert response.status_code == 200
    result = response.get_json()
    assert set(result) == MOFID_KEYS
    for key, value in expected.items():
        assert result[key] == value, key

    name = os.path.splitext(file_name)[0]
    topology = expected['mofid.topology']
    assert result['mofid.smiles'] in (
        f"{expected['mofid.smiles_nodes']}.{expected['mofid.smiles_linkers']}",
        f"{expected['mofid.smiles_linkers']}.{expected['mofid.smiles_nodes']}")
    assert result['mofid.mofid'].startswith(f"{result['mofid.smiles']} MOFid-v1.{topology}.cat0")
    assert result['mofid.mofid'].endswith(f';{name}')
    assert f'.MOFkey-v1.{topology}' in result['mofid.mofkey']


@requires_mofid
@pytest.mark.timeout(300)
def test_mofid_with_zipped_cif(client: FlaskClient):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.write(os.path.join(CIF_DIR, 'P1-Cu-BTC.cif'), 'P1-Cu-BTC.cif')
    archive.seek(0)

    response = client.post('/mofid', data={'file': (archive, 'P1-Cu-BTC.zip')},
                           content_type='multipart/form-data')

    assert response.status_code == 200
    result = response.get_json()
    assert set(result) == MOFID_KEYS
    assert result['mofid.topology'] == 'tbo'


def test_mofid_with_unparsable_cif(client: FlaskClient):
    response = client.post('/mofid', data={'file': (io.BytesIO(b'data_x\nloop_\n_a\n_b\n1\n'), 'broken.cif')},
                           content_type='multipart/form-data')

    assert response.status_code == 400
    assert response.get_json() == {'error': 'File could not be used to generate MOFid'}


def test_mofid_without_file(client: FlaskClient):
    response = client.post('/mofid', data={}, content_type='multipart/form-data')

    assert response.status_code == 400
    assert response.get_json() == {'error': 'File could not be used to generate MOFid'}


def test_mofid_with_non_cif_file(client: FlaskClient):
    response = client.post('/mofid', data={'file': (io.BytesIO(b'no cif here'), 'test.txt')},
                           content_type='multipart/form-data')

    assert response.status_code == 400
    assert response.get_json() == {'error': 'File could not be used to generate MOFid'}



def test_mofid_requires_auth(app: Flask, client: FlaskClient, monkeypatch):
    # verify_password lets every request through under pytest and without clients
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setitem(app.config, 'CLIENTS', True)
    monkeypatch.setattr(router_module, 'get_clients', lambda: {})

    response = _post_cif(client, 'P1-Cu-BTC.cif')

    assert response.status_code == 401


def test_mofid_rejects_large_upload(app: Flask, client: FlaskClient):
    app.config['MOFID_MAX_CONTENT_LENGTH'] = 1024

    response = _post_cif(client, 'P1-Cu-BTC.cif')

    assert response.status_code == 413


def _read_cif(file_name):
    with open(os.path.join(CIF_DIR, file_name), 'rb') as cif_file:
        reader = cif_module.CifReader(File(FileStorage(
            stream=io.BytesIO(cif_file.read()), filename=file_name, content_type='chemical/x-cif')))
    assert reader.check()
    return reader


def test_conversion_does_not_run_mofid(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError('mofid must not run during a CIF conversion')
    monkeypatch.setattr(cif_module, 'cif2mofid', fail)
    monkeypatch.setattr(cif_module, '_run_mofid_bounded', fail)

    tables = _read_cif('P1-Cu-BTC.cif').prepare_tables()

    assert tables
    assert not any(key.startswith(cif_module.MOFID_METADATA_PREFIX)
                   for table in tables for key in table['metadata'])


@pytest.mark.skipif(sys.platform == 'win32', reason='needs fork and process groups')
@pytest.mark.timeout(60)
def test_mofid_timeout_kills_the_pipeline(tmp_path, monkeypatch):
    pid_file = tmp_path / 'child.pid'

    def hanging_mofid(*_args, **_kwargs):
        # Stands in for sbu: a grandchild that would outlive a plain kill.
        child = subprocess.Popen(['sleep', '60'])
        pid_file.write_text(str(child.pid))
        child.wait()
    monkeypatch.setattr(cif_module, 'cif2mofid', hanging_mofid)

    start = time.monotonic()
    with pytest.raises(cif_module.MofidTimeoutError):
        cif_module._run_mofid_bounded(str(tmp_path / 'x.cif'), str(tmp_path / 'out'), 2)
    assert time.monotonic() - start < 10

    grandchild = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail('the pipeline subprocess survived the timeout')


@pytest.mark.skipif(sys.platform == 'win32', reason='needs fork and process groups')
def test_mofid_endpoint_reports_timeout(app: Flask, client: FlaskClient, monkeypatch):
    def timed_out(*_args, **_kwargs):
        raise cif_module.MofidTimeoutError('too slow')
    monkeypatch.setattr(cif_module, 'cif2mofid', lambda *a, **k: None)
    monkeypatch.setattr(shutil, 'which', lambda _name: '/usr/bin/java')
    monkeypatch.setattr(cif_module, '_run_mofid_bounded', timed_out)

    response = _post_cif(client, 'P1-Cu-BTC.cif')

    assert response.status_code == 504


# A valid CIF that compresses to about a kilobyte and unpacks to 1 MB.
_ZIP_BOMB_CIF = b'data_x\n_a 1\n' + b' ' * (1024 * 1024)


@pytest.mark.parametrize('limit, accepted', [(None, True), (64 * 1024, False)])
def test_cif_check_bounds_the_unpacked_zip_size(limit, accepted):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr('bomb.cif', _ZIP_BOMB_CIF)
    archive.seek(0)
    reader = cif_module.CifReader(File(FileStorage(stream=archive, filename='bomb.zip')))
    reader.max_unpacked_size = limit

    assert reader.check() is accepted


def test_mofid_rejects_zip_that_unpacks_beyond_the_cap(app: Flask, client: FlaskClient):
    app.config['MOFID_MAX_CONTENT_LENGTH'] = 64 * 1024
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr('bomb.cif', _ZIP_BOMB_CIF)
    assert archive.tell() < app.config['MOFID_MAX_CONTENT_LENGTH']
    archive.seek(0)

    response = client.post('/mofid', data={'file': (archive, 'bomb.zip')},
                           content_type='multipart/form-data')

    assert response.status_code == 400
    assert response.get_json() == {'error': 'File could not be used to generate MOFid'}


@pytest.mark.parametrize('worker_timeout, expected', [
    (None, 120),     # not running under gunicorn
    ('0', 120),      # gunicorn timeouts disabled
    ('180', 120),    # worker timeout well above MOFID_TIMEOUT
    ('30', 20),      # gunicorn default: stay below it
    ('5', 1),        # never below one second
])
def test_effective_mofid_timeout(monkeypatch, worker_timeout, expected):
    if worker_timeout is None:
        monkeypatch.delenv('CONVERTER_WORKER_TIMEOUT', raising=False)
    else:
        monkeypatch.setenv('CONVERTER_WORKER_TIMEOUT', worker_timeout)

    assert router_module.effective_mofid_timeout(120) == expected


def test_gunicorn_conf_sets_timeout_and_reports_it(monkeypatch):
    import runpy
    from types import SimpleNamespace
    conf_path = os.path.join(os.path.dirname(__file__), '..', 'gunicorn.conf.py')
    monkeypatch.delenv('GUNICORN_TIMEOUT', raising=False)
    monkeypatch.delenv('CONVERTER_WORKER_TIMEOUT', raising=False)

    conf = runpy.run_path(conf_path)
    assert conf['timeout'] == 180

    conf['post_worker_init'](SimpleNamespace(cfg=SimpleNamespace(timeout=45)))
    assert os.environ['CONVERTER_WORKER_TIMEOUT'] == '45'
