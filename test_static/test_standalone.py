"""
Unit checks of the standalone helpers (converter_app/standalone.py) and the local GUI start
"""
import json
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import click
import pytest
from click.testing import CliRunner

from converter_app import standalone
from converter_app import __main__ as cli_main


@pytest.fixture(name='home')
def fixture_home(monkeypatch, tmp_path):
    home = tmp_path / 'home'
    monkeypatch.setattr(standalone, 'cli_home_path', lambda: home)
    monkeypatch.setattr(standalone, 'get_app_root', lambda: tmp_path / 'app')
    return home


@pytest.fixture(name='source')
def fixture_source(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    for i in range(20):
        (source / f'profile{i}.json').write_text(json.dumps({'id': f'profile{i}'}), encoding='utf-8')
    return source


def test_parallel_install_uses_unique_temp_files(home, source):
    errors = []

    def install():
        try:
            standalone.install_profiles(source, standalone.cli_profile_dir(), 'test')
        except Exception as e:  # pylint: disable=broad-exception-caught
            errors.append(e)

    threads = [threading.Thread(target=install) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(list(standalone.cli_profile_dir().glob('*.json'))) == 20
    assert not list(home.rglob('*.tmp'))


def test_manifest_only_rewritten_on_change(home, source, monkeypatch):
    target = standalone.cli_profile_dir()
    standalone.install_profiles(source, target, 'test')
    assert standalone.manifest_path().is_file()

    def fail(*_args):
        raise AssertionError('manifest rewritten without a change')

    monkeypatch.setattr(standalone, '_write_json_atomic', fail)
    result = standalone.install_profiles(source, target, 'test')
    assert len(result['skipped']) == 20
    assert str(home)


def test_failed_download_backs_off(home, monkeypatch):
    calls = []

    def failing_update(**_kwargs):
        calls.append(1)
        raise OSError('network unreachable')

    monkeypatch.setattr(standalone, 'update_profiles', failing_update)
    messages = []
    standalone.ensure_cli_profiles(messages.append)
    standalone.ensure_cli_profiles(messages.append)
    assert len(calls) == 1
    assert 'update-profiles' in messages[0]
    manifest = json.loads(standalone.manifest_path().read_text(encoding='utf-8'))
    assert 'download_failed' in manifest and 'updated' not in manifest

    # after the retry interval the next command tries again
    manifest['download_failed'] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    standalone.manifest_path().write_text(json.dumps(manifest), encoding='utf-8')
    standalone.ensure_cli_profiles(messages.append)
    assert len(calls) == 2
    assert home.is_dir()


def test_successful_install_clears_download_failure(home, source):
    standalone.manifest_path().parent.mkdir(parents=True)
    standalone.manifest_path().write_text(json.dumps({'download_failed': '2026-01-01T00:00:00+00:00'}),
                                          encoding='utf-8')
    standalone.install_profiles(source, standalone.cli_profile_dir(), 'test')
    manifest = json.loads(standalone.manifest_path().read_text(encoding='utf-8'))
    assert 'download_failed' not in manifest and 'updated' in manifest
    assert home.is_dir()


def test_bundled_seeding_failure_is_a_warning(home, tmp_path, monkeypatch):
    (tmp_path / 'app' / standalone.BUNDLED_PROFILES_DIR).mkdir(parents=True)

    def broken_install(*_args, **_kwargs):
        raise PermissionError('file in use')

    monkeypatch.setattr(standalone, 'install_profiles', broken_install)
    messages = []
    standalone.ensure_cli_profiles(messages.append)
    assert messages and messages[0].startswith('Warning')
    assert not home.exists()


@pytest.mark.skipif(sys.platform == 'win32', reason='TIME_WAIT reuse is a POSIX socket behaviour')
def test_port_free_despite_time_wait():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((standalone.LOCAL_HOST, 0))
        server.listen()
        port = server.getsockname()[1]
        client = socket.create_connection((standalone.LOCAL_HOST, port))
        connection, _ = server.accept()
        connection.close()  # the server side closes first -> TIME_WAIT on the server port
        client.close()
    assert standalone.is_port_free(port)


def test_probe_ignores_proxy(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        """Answers /standalone-info like a running ChemConverter"""

        def do_GET(self):  # pylint: disable=invalid-name
            body = json.dumps({'app': standalone.DIST_NAME, 'host_mode': True}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer((standalone.LOCAL_HOST, 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for name in ('HTTP_PROXY', 'http_proxy', 'ALL_PROXY'):
            monkeypatch.setenv(name, 'http://127.0.0.1:9')  # discard port: a proxy that never answers
        for name in ('NO_PROXY', 'no_proxy'):
            monkeypatch.delenv(name, raising=False)
        info = standalone.probe_running_instance(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
    assert info and info['app'] == standalone.DIST_NAME


@pytest.fixture(name='gui')
def fixture_gui(monkeypatch):
    started = {}

    class App:  # pylint: disable=too-few-public-methods
        """Stand-in for the Flask app"""

        def run(self, host, port):
            started.update(host=host, port=port)

    monkeypatch.setattr(standalone, 'ensure_cli_profiles', lambda echo: None)
    monkeypatch.setattr(standalone, 'find_free_port', lambda: 6001)
    monkeypatch.setattr(cli_main, 'create_app', lambda *_args: App())
    return started


def test_full_gui_does_not_reuse_profile_editor_instance(monkeypatch, gui):
    monkeypatch.setattr(standalone, 'choose_port', lambda port: (port or 5000, {'host_mode': False}))
    cli_main.run_local_gui(False, None, True)
    assert gui['port'] == 6001
    with pytest.raises(click.ClickException):
        cli_main.run_local_gui(False, 5000, True)


def test_profile_editor_reuses_full_instance(monkeypatch, gui):
    monkeypatch.setattr(standalone, 'choose_port', lambda port: (5000, {'host_mode': True}))
    cli_main.run_local_gui(True, None, True)
    assert not gui


def test_group_gui_options_reach_edit_cli_profiles(monkeypatch):
    calls = []
    monkeypatch.setattr(cli_main, 'run_local_gui', lambda *args: calls.append(args))
    result = CliRunner().invoke(cli_main.cli, ['--port', '6000', '--no-browser', 'edit-cli-profiles'])
    assert result.exit_code == 0, result.output
    assert calls == [(True, 6000, True)]
    result = CliRunner().invoke(cli_main.cli, ['--port', '6000', 'edit-cli-profiles', '--port', '7000'])
    assert calls[-1] == (True, 7000, False)
