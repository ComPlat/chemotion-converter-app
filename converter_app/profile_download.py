"""
Download of the public Chemotion Converter profiles over HTTPS (no git needed).

This module uses only the standard library and imports nothing from
converter_app, so CI can run it as a plain script before the package is
installed:

    python -I converter_app/profile_download.py <dest_dir> --info-file <file.json>

Sources:

1. ``main`` (default): the small ZIP published by the GitHub Pages build of
   chemotion-converter-profiles. Layout: ``profiles/<file>.json`` plus a root
   ``manifest.json``::

       {"format": 1, "repo": "ComPlat/chemotion-converter-profiles",
        "commit": "<40-char sha or null>", "built_at": "<ISO 8601 UTC>",
        "count": <int>, "files": {"<file>.json": "<sha256 hex>"}}

   Every file is verified against its SHA-256 from the manifest.
2. Fallback (Pages ZIP unavailable or invalid) and any other ref: the GitHub
   codeload ZIP of the repository (``profiles/public/*.json``); the commit hash
   is taken from the ZIP comment.
"""
import argparse
import hashlib
import json
import re
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

DEFAULT_REPO = 'ComPlat/chemotion-converter-profiles'
DEFAULT_REF = 'main'
# Only reflects the "main" branch (GitHub Pages deploys only from main).
PAGES_REF = 'main'
DEFAULT_PAGES_ZIP_URL = 'https://complat.github.io/chemotion-converter-profiles/atch/server/profiles-public.zip'
CODELOAD_SUBDIR = 'profiles/public'
MANIFEST_FORMAT = 1

HTTP_TIMEOUT = 60
USER_AGENT = 'chemotion-converter-app'

_SHA_PATTERN = re.compile(r'^[0-9a-f]{40}$')
_SHA256_PATTERN = re.compile(r'^[0-9a-f]{64}$')
_PROFILE_FILE_PATTERN = re.compile(r'^[A-Za-z0-9_.-]+\.json$')


class ProfileDownloadError(Exception):
    """
    Raised if a profile archive cannot be downloaded or fails verification
    """


def _download_to_file(url: str, target: Path):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response, open(target, 'wb') as fp:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            fp.write(chunk)


def _read_manifest(zf: zipfile.ZipFile, url: str, repo: str) -> dict:
    """
    Reads and validates manifest.json of the Pages profiles ZIP.
    """
    try:
        manifest = json.loads(zf.read('manifest.json').decode('utf-8'))
    except KeyError as e:
        raise ProfileDownloadError(f'{url} has no manifest.json') from e
    if not isinstance(manifest, dict) or manifest.get('format') != MANIFEST_FORMAT:
        raise ProfileDownloadError(f'{url}: unsupported manifest format')
    if manifest.get('repo') != repo:
        raise ProfileDownloadError(f'{url}: manifest is for {manifest.get("repo")!r}, not {repo!r}')
    files = manifest.get('files')
    if (not isinstance(files, dict) or not files
            or any(not _PROFILE_FILE_PATTERN.match(str(n)) or not _SHA256_PATTERN.match(str(h))
                   for n, h in files.items())):
        raise ProfileDownloadError(f'{url}: invalid "files" in manifest.json')
    if manifest.get('count') != len(files):
        raise ProfileDownloadError(f'{url}: manifest count {manifest.get("count")} != {len(files)} files')
    return manifest


def fetch_pages_zip(dest: Path, url: str = DEFAULT_PAGES_ZIP_URL, repo: str = DEFAULT_REPO) -> dict:
    """
    Downloads and verifies the profiles ZIP of the GitHub Pages build and
    writes the profiles into dest (only after the whole archive was verified).

    :return: source information (see fetch_public_profiles)
    """
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / 'profiles-public.zip'
        _download_to_file(url, archive)
        with zipfile.ZipFile(archive) as zf:
            manifest = _read_manifest(zf, url, repo)
            expected = manifest['files']
            contents = {}
            for member in zf.infolist():
                parts = member.filename.split('/')
                if member.is_dir() or len(parts) != 2 or parts[0] != 'profiles':
                    continue
                name = parts[1]
                if name not in expected:
                    raise ProfileDownloadError(f'{url}: profiles/{name} is not listed in manifest.json')
                data = zf.read(member)
                if hashlib.sha256(data).hexdigest() != expected[name]:
                    raise ProfileDownloadError(f'{url}: SHA-256 mismatch for profiles/{name}')
                contents[name] = data
            missing = sorted(set(expected) - set(contents))
            if missing:
                raise ProfileDownloadError(f'{url}: files missing from the archive: {", ".join(missing[:5])}')

    dest.mkdir(parents=True, exist_ok=True)
    for name, data in contents.items():
        (dest / name).write_bytes(data)
    commit = manifest.get('commit')
    return {
        'source': 'pages',
        'url': url,
        'repo': repo,
        'ref': PAGES_REF,
        'sha': commit if isinstance(commit, str) and _SHA_PATTERN.match(commit) else None,
        'built_at': manifest.get('built_at'),
        'count': len(contents),
    }


def fetch_codeload_zip(dest: Path, repo: str = DEFAULT_REPO, ref: str = DEFAULT_REF) -> dict:
    """
    Downloads the repository ZIP of ``repo@ref`` (large: whole repository) and
    extracts ``profiles/public/*.json`` into dest.

    :return: source information (see fetch_public_profiles)
    """
    url = f'https://codeload.github.com/{repo}/zip/{ref}'
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / 'repository.zip'
        _download_to_file(url, archive)
        with zipfile.ZipFile(archive) as zf:
            # GitHub stores the commit hash of the archived tree as ZIP comment
            sha = zf.comment.decode('ascii', errors='ignore').strip()
            if not _SHA_PATTERN.match(sha):
                sha = ref if _SHA_PATTERN.match(ref) else None
            for member in zf.infolist():
                parts = member.filename.split('/')
                # <repo>-<ref>/profiles/public/<file>.json, no sub directories
                if (member.is_dir() or len(parts) != 4 or '/'.join(parts[1:3]) != CODELOAD_SUBDIR
                        or not _PROFILE_FILE_PATTERN.match(parts[3])):
                    continue
                (dest / parts[3]).write_bytes(zf.read(member))
                count += 1
    if count == 0:
        raise ProfileDownloadError(f'No profiles found in {url}')
    return {
        'source': 'codeload',
        'url': url,
        'repo': repo,
        'ref': ref,
        'sha': sha,
        'built_at': None,
        'count': count,
    }


def fetch_public_profiles(dest: Path, repo: str = DEFAULT_REPO, ref: str = DEFAULT_REF,
                          pages_url: Optional[str] = DEFAULT_PAGES_ZIP_URL,
                          echo: Callable[[str], None] = print) -> dict:
    """
    Writes the public profiles (``*.json``) into dest. For ``main`` the GitHub
    Pages ZIP is used; if it is unavailable or invalid, and for every other ref,
    the codeload ZIP of the repository.

    :return: {'source': 'pages'|'codeload', 'url', 'repo', 'ref', 'sha' (or None),
              'built_at' (Pages only, else None), 'count'}
    """
    if ref == PAGES_REF and pages_url:
        echo(f'Downloading public profiles from {pages_url} ...')
        try:
            info = fetch_pages_zip(dest, pages_url, repo)
            echo(f'Downloaded {info["count"]} public profiles ({repo}@{info["sha"] or "unknown commit"}, '
                 f'built {info["built_at"]}).')
            return info
        except Exception as e:  # pylint: disable=broad-exception-caught
            echo(f'Warning: {pages_url} not usable ({type(e).__name__}: {e}); '
                 f'falling back to the repository archive.')
    echo(f'Downloading public profiles from https://codeload.github.com/{repo}/zip/{ref} '
         f'(whole repository, this may take a while) ...')
    info = fetch_codeload_zip(dest, repo, ref)
    echo(f'Downloaded {info["count"]} public profiles ({repo}@{info["sha"] or ref}).')
    return info


def main():
    """
    Command line entry point used by CI (see .github/workflows/_build.yml)
    """
    parser = argparse.ArgumentParser(description='Download the public Chemotion Converter profiles.')
    parser.add_argument('dest', type=Path, help='directory for the profile JSON files')
    parser.add_argument('--info-file', type=Path, help='write the source information as JSON to this file')
    parser.add_argument('--repo', default=DEFAULT_REPO)
    parser.add_argument('--ref', default=DEFAULT_REF)
    parser.add_argument('--pages-url', default=DEFAULT_PAGES_ZIP_URL)
    args = parser.parse_args()
    info = fetch_public_profiles(args.dest, args.repo, args.ref, args.pages_url or None)
    if args.info_file:
        args.info_file.parent.mkdir(parents=True, exist_ok=True)
        args.info_file.write_text(json.dumps(info, indent=2), encoding='utf-8')
    print(json.dumps(info, indent=2))


if __name__ == '__main__':
    sys.exit(main())
