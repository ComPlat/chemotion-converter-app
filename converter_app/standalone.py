"""
Helpers for the local CLI / standalone (PyInstaller) distribution:

* build information (version string shown by ``--version``),
* installing the public profiles from chemotion-converter-profiles into the
  local CLI profile directory (bundled baseline or HTTPS download),
* choosing a local port for the web GUI.

Nothing in this module needs a git executable.
"""
import importlib.metadata
import json
import os
import shutil
import socket
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import requests

from converter_app.profile_download import (DEFAULT_PAGES_ZIP_URL, DEFAULT_REF as DEFAULT_PROFILES_REF,
                                            DEFAULT_REPO as DEFAULT_PROFILES_REPO, fetch_public_profiles)
from converter_app.utils import cli_home_path, get_app_root

DIST_NAME = 'chemotion-converter-app'
APP_LICENSE = 'AGPL-3.0-or-later'
SOURCE_REPOSITORY_URL = 'https://github.com/ComPlat/chemotion-converter-app'
THIRD_PARTY_NOTICES_URL = f'{SOURCE_REPOSITORY_URL}/blob/master/licenses/THIRD_PARTY_NOTICES.md'

BUILD_INFO_FILE = 'build_info.json'
BUNDLED_PROFILES_DIR = 'bundled_profiles'
MANIFEST_FILE = 'public_profiles_manifest.json'

# After a failed automatic profile download (installations without bundled
# profiles), the next automatic attempt waits this long; update-profiles always tries.
DOWNLOAD_RETRY_INTERVAL = timedelta(hours=24)

DEFAULT_PORT = 5000
LOCAL_HOST = '127.0.0.1'
# Number of commit hash characters used in non-release version strings.
SHORT_SHA_LENGTH = 7


# ----------------------------
# Build information / version
# ----------------------------
def load_build_info() -> dict:
    """
    :return: content of build_info.json written by the standalone build, or {}
             when running from a normal Python installation.
    """
    try:
        return json.loads((get_app_root() / BUILD_INFO_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def base_version() -> str:
    """
    :return: version of the installed chemotion-converter-app distribution
    """
    try:
        return importlib.metadata.version(DIST_NAME)
    except importlib.metadata.PackageNotFoundError:
        return 'unknown'


def format_version(version: str, build_kind: Optional[str], commit: Optional[str]) -> str:
    """
    Builds the version string of a standalone build.
    Releases use the plain package version, all other builds append a local
    version label, e.g. ``1.9.3+dev.0123abc``.

    :param version: package version (pyproject.toml)
    :param build_kind: 'release', 'dev', 'ci', 'local', ...
    :param commit: full commit hash of the build, if known
    """
    if build_kind == 'release':
        return version
    kind = build_kind or 'local'
    if commit:
        return f'{version}+{kind}.{commit[:SHORT_SHA_LENGTH]}'
    return f'{version}+{kind}'


def version_string() -> str:
    """
    :return: version of this program (build version for standalone builds)
    """
    return load_build_info().get('version') or base_version()


def version_text() -> str:
    """
    :return: multi-line text printed by ``--version``
    """
    info = load_build_info()
    lines = [f'{DIST_NAME} {version_string()}']
    if info:
        if info.get('commit'):
            lines.append(f'commit:   {info["commit"]}')
        profiles = info.get('profiles') or {}
        if profiles:
            lines.append(f'profiles: {profile_source_label(profiles)} ({profiles.get("ref")}, '
                         f'{profiles.get("count")} profiles from {profiles.get("source")})')
        client = info.get('client') or {}
        if client.get('version'):
            lines.append(f'client:   {client.get("package")}@{client["version"]}')
        if info.get('build_date'):
            lines.append(f'built:    {info["build_date"]}')
    return '\n'.join(lines)


# ----------------------------
# Licenses
# ----------------------------
def app_license_text() -> Optional[str]:
    """
    :return: the license text of this application (GNU AGPL v3), or None if not found
    """
    for path in (get_app_root() / 'LICENSE.txt', get_app_root() / 'LICENSE'):
        if path.is_file():
            return path.read_text(encoding='utf-8')
    try:
        dist = importlib.metadata.distribution(DIST_NAME)
    except importlib.metadata.PackageNotFoundError:
        return None
    for file in dist.files or []:
        if '.dist-info' in str(file) and Path(str(file)).name in ('LICENSE', 'LICENSE.txt'):
            return Path(dist.locate_file(file)).read_text(encoding='utf-8')
    return None


def source_code_location() -> str:
    """
    :return: URL of the corresponding source code of this build
    """
    info = load_build_info()
    repository = info.get('repository') or SOURCE_REPOSITORY_URL
    if info.get('build_kind') == 'release' and info.get('base_version'):
        return f'{repository}/tree/v{info["base_version"]}'
    if info.get('commit'):
        return f'{repository}/tree/{info["commit"]}'
    return f'{repository} (version {base_version()})'


def third_party_notices_text() -> Optional[str]:
    """
    :return: the bundled THIRD_PARTY_NOTICES.txt (standalone build) or the notices of a source checkout
    """
    for path in (get_app_root() / 'THIRD_PARTY_NOTICES.txt',
                 get_app_root() / 'licenses' / 'THIRD_PARTY_NOTICES.md'):
        if path.is_file():
            return path.read_text(encoding='utf-8')
    return None


def licenses_text() -> str:
    """
    :return: text printed by the ``licenses`` command: license, source code location, third-party notices
    """
    separator = '=' * 79
    parts = [
        f'Chemotion Converter ({DIST_NAME}) {version_string()}',
        f'License: GNU Affero General Public License v3.0 or later ({APP_LICENSE})',
        f'Corresponding source code: {source_code_location()}',
        '',
        'This program comes with ABSOLUTELY NO WARRANTY. It is free software: you can',
        'redistribute it and/or modify it under the terms of the GNU Affero General',
        'Public License as published by the Free Software Foundation, either version 3',
        'of the License, or (at your option) any later version.',
        '',
        separator,
        'LICENSE.txt',
        separator,
        app_license_text() or f'License text not found; see {SOURCE_REPOSITORY_URL}/blob/master/LICENSE',
        separator,
    ]
    notices = third_party_notices_text()
    if notices:
        parts.append(notices)
    else:
        parts.append(f'THIRD-PARTY NOTICES: not bundled with this installation, see {THIRD_PARTY_NOTICES_URL}')
    return '\n'.join(parts) + '\n'


# ----------------------------
# Public profiles
# ----------------------------
def cli_profile_dir() -> Path:
    """
    :return: directory with the profiles of the local CLI user
    """
    return cli_home_path() / 'profiles' / 'cli'


def manifest_path() -> Path:
    """
    The manifest lives next to (not inside) the profiles directory, so that it
    is never picked up as a profile.
    """
    return cli_home_path() / MANIFEST_FILE


def _load_manifest() -> dict:
    try:
        manifest = json.loads(manifest_path().read_text(encoding='utf-8'))
        if isinstance(manifest, dict):
            return manifest
    except (OSError, ValueError):
        pass
    return {}


def _replace_atomic(path: Path, write: Callable[[Path], None]):
    """
    Writes ``path`` via a unique temporary file in the same directory, so that
    concurrent processes (e.g. parallel ``convert`` runs) never share a temp file.

    :param write: callback that writes the content to the given temporary path
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        write(tmp_path)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _write_json_atomic(path: Path, data: dict):
    text = json.dumps(data, indent=2, sort_keys=True)
    _replace_atomic(path, lambda tmp: tmp.write_text(text, encoding='utf-8'))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def profile_source_label(profiles: dict) -> str:
    """
    :param profiles: source information of fetch_public_profiles / build_info.json
    :return: e.g. "ComPlat/chemotion-converter-profiles@<sha>" or "...@main (built <date>)"
    """
    repo = profiles.get('repo', DEFAULT_PROFILES_REPO)
    if profiles.get('sha'):
        return f'{repo}@{profiles["sha"]}'
    if profiles.get('built_at'):
        return f'{repo}@{profiles.get("ref")} (built {profiles["built_at"]})'
    return f'{repo}@{profiles.get("ref") or "unknown"}'


def migrate_profile_dir(directory: Path, echo: Callable[[str], None] = print) -> list[str]:
    """
    Runs all profile migrations on the JSON files in ``directory`` (in place).

    :return: names of the files which could not be migrated (they are kept unchanged)
    """
    # pylint: disable=import-outside-toplevel
    from converter_app.profile_migration.utils.registration import Migrations

    failed = []
    for path in sorted(directory.glob('*.json')):
        try:
            Migrations().prepare_and_run_migration(path, False)
        except Exception as e:  # pylint: disable=broad-exception-caught
            failed.append(path.name)
            echo(f'Warning: profile {path.name} could not be migrated: {type(e).__name__}: {e}')
    return failed


def install_profiles(source_dir: Path, target_dir: Path, source_label: str, overwrite: bool = False) -> dict:
    """
    Copies public profiles into the CLI profile directory.

    Without ``overwrite`` only profile ids which were never installed before are
    copied: existing files (possibly edited by the user) are never replaced, and
    profiles the user deleted are not brought back (tracked in the manifest).
    With ``overwrite`` all profiles of ``source_dir`` replace the local files.

    :return: dict with the lists 'added', 'replaced' and 'skipped' (profile ids)
    """
    manifest = _load_manifest()
    known = manifest.setdefault('profiles', {})
    result = {'added': [], 'replaced': [], 'skipped': []}
    changed = False
    target_dir.mkdir(parents=True, exist_ok=True)

    for src in sorted(source_dir.glob('*.json')):
        profile_id = src.stem
        dst = target_dir / src.name
        if not overwrite:
            if profile_id in known:
                result['skipped'].append(profile_id)
                continue
            if dst.exists():
                # profile already present (e.g. from an older installation): adopt, keep the local file
                known[profile_id] = {'source': 'existing', 'installed': _now()}
                result['skipped'].append(profile_id)
                changed = True
                continue
        result['replaced' if dst.exists() else 'added'].append(profile_id)
        _replace_atomic(dst, lambda tmp, src=src: shutil.copyfile(src, tmp))
        known[profile_id] = {'source': source_label, 'installed': _now()}
        changed = True

    # rewrite the manifest only if something changed (it is checked on every command)
    if changed or 'updated' not in manifest or manifest.get('last_source') != source_label \
            or 'download_failed' in manifest:
        manifest['last_source'] = source_label
        manifest['updated'] = _now()
        manifest.pop('download_failed', None)
        _write_json_atomic(manifest_path(), manifest)
    return result


def update_profiles(repo: str = DEFAULT_PROFILES_REPO, ref: str = DEFAULT_PROFILES_REF, overwrite: bool = False,
                    echo: Callable[[str], None] = print) -> dict:
    """
    Downloads, migrates and installs the public profiles (HTTPS, no git needed).
    ``main`` comes from the GitHub Pages ZIP (fallback: repository archive),
    other refs from the repository archive.
    """
    pages_url = (load_build_info().get('profiles') or {}).get('pages_url') or DEFAULT_PAGES_ZIP_URL
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        info = fetch_public_profiles(tmp_dir, repo, ref, pages_url, echo)
        migrate_profile_dir(tmp_dir, echo)
        return install_profiles(tmp_dir, cli_profile_dir(), profile_source_label(info), overwrite)


def _download_recently_failed(manifest: dict) -> bool:
    try:
        failed = datetime.fromisoformat(manifest['download_failed'])
    except (KeyError, TypeError, ValueError):
        return False
    return datetime.now(timezone.utc) - failed < DOWNLOAD_RETRY_INTERVAL


def ensure_cli_profiles(echo: Callable[[str], None] = print):
    """
    Makes sure the local CLI profile directory contains the public profiles.

    Standalone builds install new profiles from the bundled baseline (offline).
    Python installations without a bundle download the profiles once; a failed
    download only prints a warning and is retried automatically after
    DOWNLOAD_RETRY_INTERVAL (``update-profiles`` always tries immediately).
    Never raises: a problem with the profiles must not stop a command.
    """
    bundled = get_app_root() / BUNDLED_PROFILES_DIR
    target = cli_profile_dir()
    if bundled.is_dir():
        label = profile_source_label(load_build_info().get('profiles') or {'ref': 'bundled'})
        try:
            result = install_profiles(bundled, target, label)
        except OSError as e:
            echo(f'Warning: the bundled public profiles could not be installed into {target} '
                 f'({type(e).__name__}: {e}).')
            return
        if result['added']:
            echo(f'Installed {len(result["added"])} public profiles into {target}')
        return
    manifest = _load_manifest()
    if 'updated' in manifest or _download_recently_failed(manifest):
        target.mkdir(parents=True, exist_ok=True)
        return
    try:
        result = update_profiles(echo=echo)
        echo(f'Installed {len(result["added"])} public profiles into {target}')
    except Exception as e:  # pylint: disable=broad-exception-caught
        target.mkdir(parents=True, exist_ok=True)
        hours = int(DOWNLOAD_RETRY_INTERVAL.total_seconds() // 3600)
        echo(f'Warning: public profiles could not be downloaded ({type(e).__name__}: {e}). '
             f'The next automatic attempt is in {hours} hours; run "update-profiles" to try now.')
        try:
            manifest['download_failed'] = _now()
            _write_json_atomic(manifest_path(), manifest)
        except OSError:
            pass


# ----------------------------
# Local web server port
# ----------------------------
def is_port_free(port: int, host: str = LOCAL_HOST) -> bool:
    """
    :return: True if a server can bind to host:port
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == 'win32':
            # without exclusive use Windows allows binding a port that is already in use
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # pylint: disable=no-member
        else:
            # like werkzeug's server: ignore TIME_WAIT sockets left by a just stopped instance
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def find_free_port(host: str = LOCAL_HOST) -> int:
    """
    :return: a currently unused TCP port chosen by the operating system
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def probe_running_instance(port: int, host: str = LOCAL_HOST) -> Optional[dict]:
    """
    :return: the /standalone-info response if a local ChemConverter runs on the port, else None
    """
    try:
        with requests.Session() as session:
            # never ask a proxy (HTTP_PROXY, Windows system proxy) for a local address
            session.trust_env = False
            response = session.get(f'http://{host}:{port}/standalone-info', timeout=2)
            data = response.json() if response.ok else None
    except (requests.RequestException, ValueError):
        return None
    if isinstance(data, dict) and data.get('app') == DIST_NAME:
        return data
    return None


def choose_port(requested: Optional[int]) -> tuple[Optional[int], Optional[dict]]:
    """
    Selects the port for the local web GUI.

    :param requested: port given with --port, or None for the default behaviour
                      (5000, falling back to a free port)
    :return: (port, info) -- info is set if a ChemConverter instance already runs
             on that port; port is None if the requested port is used by another program
    """
    preferred = requested or DEFAULT_PORT
    if is_port_free(preferred):
        return preferred, None
    info = probe_running_instance(preferred)
    if info is not None:
        return preferred, info
    if requested:
        return None, None
    return find_free_port(), None
