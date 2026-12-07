"""
Prepares everything the PyInstaller build (ChemConverterApp.spec) bundles besides
the converter_app package itself:

* the web client from the pinned npm package (version + integrity in external_refs.json),
* the public profiles of chemotion-converter-profiles (pre-migrated),
  from the GitHub Pages ZIP (fallback: repository archive), see converter_app/profile_download.py,
* build_info.json (version, commit, profiles source/commit, client version),
* on Linux: libmagic.so.1 and magic.mgc, so the binary does not depend on the host.

Configuration via environment variables (all optional):
  CCA_BUILD_KIND    release | dev | ci | local (default: local)
  CCA_COMMIT_SHA    commit of this repository that is built
  CCA_PROFILES_DIR  directory with already downloaded profile JSON files (CI downloads them
                    once for both platforms); default: download them now
  CCA_PROFILES_INFO source information JSON written together with CCA_PROFILES_DIR
                    (python -I converter_app/profile_download.py DIR --info-file FILE)
  CCA_LIBMAGIC      path of libmagic.so.1 to bundle (Linux)
  CCA_MAGIC_MGC     path of magic.mgc to bundle (Linux)

Usage outside of PyInstaller (for debugging): python build_utils/prepare_standalone.py [staging_dir]
"""
import base64
import ctypes.util
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import tomllib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
EXTERNAL_REFS = Path(__file__).resolve().parent / 'external_refs.json'
DEFAULT_STAGING_DIR = ROOT_DIR / 'build' / 'standalone'
DEFAULT_REPOSITORY_URL = 'https://github.com/ComPlat/chemotion-converter-app'

# Backend URL compiled into the client (webpack CONVERTER_APP_URL default).
BAKED_BACKEND_URL = '"http://127.0.0.1:5000"'

SHUTDOWN_SCRIPT = """
    <script>
      window.addEventListener("beforeunload", function () {
        navigator.sendBeacon('/shutdown');
      });
    </script>
    """


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': 'chemotion-converter-app-build'})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def _reset_folder(path: Path):
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def patch_client_build(dest: Path):
    """
    Adapts the client build for the local GUI: shutdown beacon, title,
    navigation links between GUI and admin page, and a relative backend URL.
    """
    for html_path in dest.rglob('index.html'):
        html = html_path.read_text(encoding='utf-8')
        if SHUTDOWN_SCRIPT.strip() in html:
            continue
        html = html.replace('</body>', SHUTDOWN_SCRIPT + '\n</body>', 1)
        html = html.replace('<title></title>', '<title>ChemConverter</title>', 1)
        if html_path.parent.name == 'admin':
            html = html.replace('<body>', '<body>\n\t<a href="/">Home</a>')
            html = html.replace('="index.', '="/admin/index.')
        else:
            html = html.replace('<body>', '<body>\n\t<a href="/admin">Admin</a>')
        html_path.write_text(html, encoding='utf-8')
        print(f'Patched {html_path}')

    for js_path in dest.rglob('*.js'):
        js = js_path.read_text(encoding='utf-8')
        count = js.count(BAKED_BACKEND_URL)
        if count:
            js_path.write_text(js.replace(BAKED_BACKEND_URL, '""'), encoding='utf-8')
            print(f'Replaced backend URL {count}x in {js_path}')


def fetch_client(config: dict, dest: Path):
    """
    Downloads the pinned npm package of the client, verifies its integrity and
    extracts the production build (package/public) into dest.
    """
    package = config['npm_package']
    version = config['version']
    algorithm, expected = config['integrity'].split('-', 1)
    url = f'https://registry.npmjs.org/{package}/-/{package.split("/")[-1]}-{version}.tgz'
    print(f'Downloading client {package}@{version} from {url}')
    data = _download(url)
    actual = base64.b64encode(hashlib.new(algorithm, data).digest()).decode('ascii')
    if actual != expected:
        raise RuntimeError(f'Integrity check of {url} failed: expected {expected}, got {actual}')

    _reset_folder(dest)
    prefix = 'package/public/'
    count = 0
    license_dir = dest.parent / 'client_license'
    _reset_folder(license_dir)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for member in tar.getmembers():
            if member.isfile() and member.name == 'package/LICENSE':
                # license of the client itself, used by build_utils/third_party_licenses.py
                (license_dir / 'LICENSE').write_bytes(tar.extractfile(member).read())
                continue
            if not member.isfile() or not member.name.startswith(prefix):
                continue
            relative = Path(member.name[len(prefix):])
            if relative.is_absolute() or '..' in relative.parts:
                raise RuntimeError(f'Unsafe path in client package: {member.name}')
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())
            count += 1
    for required in ('index.html', 'index.js', 'admin/index.html', 'admin/index.js'):
        if not (dest / required).is_file():
            raise RuntimeError(f'Client package {package}@{version} has no public/{required}')
    print(f'Extracted {count} client files')
    patch_client_build(dest)


def find_libmagic() -> tuple[Path, Path]:
    """
    :return: (libmagic shared library, magic.mgc database) of the build host (Linux)
    """
    lib = os.environ.get('CCA_LIBMAGIC')
    if not lib:
        candidates = [ctypes.util.find_library('magic'), '/usr/lib64/libmagic.so.1',
                      '/usr/lib/x86_64-linux-gnu/libmagic.so.1', '/usr/lib/libmagic.so.1']
        lib = next((c for c in candidates if c and Path(c).is_absolute() and Path(c).is_file()), None)
        if lib is None and candidates[0]:
            # find_library returns only the soname, resolve it via the loader
            lib = _resolve_soname(candidates[0])
    mgc = os.environ.get('CCA_MAGIC_MGC')
    if not mgc:
        candidates = ['/usr/share/misc/magic.mgc', '/usr/lib/file/magic.mgc', '/usr/share/file/magic.mgc']
        mgc = next((c for c in candidates if Path(c).is_file()), None)
    if not lib or not mgc:
        raise RuntimeError(f'libmagic not found (lib={lib}, mgc={mgc}); install file-libs / libmagic1 '
                           'or set CCA_LIBMAGIC and CCA_MAGIC_MGC')
    return Path(lib).resolve(), Path(mgc).resolve()


def _resolve_soname(soname: str):
    for directory in ('/usr/lib64', '/lib64', '/usr/lib/x86_64-linux-gnu', '/lib/x86_64-linux-gnu', '/usr/lib'):
        path = Path(directory) / soname
        if path.is_file():
            return str(path)
    return None


def prepare_libmagic(staging: Path) -> tuple[Path, Path]:
    """
    Copies libmagic and its database into the staging directory under the
    names the runtime hook (pyi_rth_libmagic.py) expects.
    """
    lib, mgc = find_libmagic()
    target_dir = staging / 'libmagic'
    _reset_folder(target_dir)
    shutil.copy2(lib, target_dir / 'libmagic.so.1')
    shutil.copy2(mgc, target_dir / 'magic.mgc')
    print(f'Bundling libmagic {lib} and {mgc}')
    return target_dir / 'libmagic.so.1', target_dir / 'magic.mgc'


def _repository_url() -> str:
    """
    :return: URL of the source repository (GitHub Actions: the repository that is built)
    """
    server = os.environ.get('GITHUB_SERVER_URL', '').strip()
    repository = os.environ.get('GITHUB_REPOSITORY', '').strip()
    if server and repository:
        return f'{server}/{repository}'
    return DEFAULT_REPOSITORY_URL


def prepare_standalone(staging: Path = DEFAULT_STAGING_DIR) -> dict:
    """
    Creates the staging directory with client, profiles and build_info.json.

    :return: build information (also written to staging/build_info.json)
    """
    # imported here: converter_app must be installed in the build environment
    # pylint: disable=import-outside-toplevel
    from converter_app.profile_download import fetch_public_profiles
    from converter_app.standalone import format_version, migrate_profile_dir

    refs = json.loads(EXTERNAL_REFS.read_text(encoding='utf-8'))
    staging.mkdir(parents=True, exist_ok=True)

    fetch_client(refs['client'], staging / 'client_build')

    profiles_cfg = refs['profiles']
    profiles_dir = staging / 'bundled_profiles'
    _reset_folder(profiles_dir)
    profiles_input = os.environ.get('CCA_PROFILES_DIR', '').strip()
    if profiles_input:
        info_file = os.environ.get('CCA_PROFILES_INFO', '').strip()
        if not info_file:
            raise RuntimeError('CCA_PROFILES_DIR requires CCA_PROFILES_INFO')
        profiles_info = json.loads(Path(info_file).read_text(encoding='utf-8'))
        for src in sorted(Path(profiles_input).glob('*.json')):
            shutil.copy2(src, profiles_dir / src.name)
        print(f'Using {profiles_info.get("count")} downloaded profiles from {profiles_input}')
    else:
        profiles_info = fetch_public_profiles(profiles_dir, profiles_cfg['repo'], profiles_cfg['ref'],
                                              profiles_cfg.get('pages_zip_url'))
    count = len(list(profiles_dir.glob('*.json')))
    if count == 0 or count != profiles_info.get('count'):
        raise RuntimeError(f'Expected {profiles_info.get("count")} profiles, found {count}')
    failed = migrate_profile_dir(profiles_dir)

    pyproject = tomllib.loads((ROOT_DIR / 'pyproject.toml').read_text(encoding='utf-8'))
    version = pyproject['project']['version']
    build_kind = os.environ.get('CCA_BUILD_KIND', '').strip() or 'local'
    commit = os.environ.get('CCA_COMMIT_SHA', '').strip() or None

    build_info = {
        'name': pyproject['project']['name'],
        'version': format_version(version, build_kind, commit),
        'base_version': version,
        'build_kind': build_kind,
        'commit': commit,
        'repository': _repository_url(),
        'build_date': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        'platform': sys.platform,
        'profiles': {
            'repo': profiles_info.get('repo'),
            'ref': profiles_info.get('ref'),
            'sha': profiles_info.get('sha'),
            'source': profiles_info.get('source'),
            'url': profiles_info.get('url'),
            'built_at': profiles_info.get('built_at'),
            'count': count,
            'pages_url': profiles_cfg.get('pages_zip_url'),
            'migration_failures': failed,
        },
        'client': {
            'package': refs['client']['npm_package'],
            'version': refs['client']['version'],
        },
    }
    (staging / 'build_info.json').write_text(json.dumps(build_info, indent=2), encoding='utf-8')
    print(json.dumps(build_info, indent=2))
    return build_info


if __name__ == '__main__':
    prepare_standalone(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_STAGING_DIR)
    if sys.platform.startswith('linux'):
        prepare_libmagic(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_STAGING_DIR)
