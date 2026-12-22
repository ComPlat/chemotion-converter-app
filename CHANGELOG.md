# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.10.0] – 2026-12-22

Main topic: the standalone release build. Goal: make the PyInstaller standalone build of the converter (Windows `.exe`,
Linux binary) fit for public download from GitHub Releases, linked from the
documentation website of
[chemotion-converter-profiles](https://github.com/ComPlat/chemotion-converter-profiles).

### Added

- **G-code reader** (#238): reads `.gcode` and binary `.bgcode` 3D printer files through the new dependency `gcode_translator`.
  - Readers can now attach files (`add_attachment`, `AttachmentType`: png, jpg, bmp, txt, pdf).
  - Attachments are written to `attachments/` in the JCAMP zip output; the reader preview endpoint returns them base64-encoded.
- **CSV reader: `##XYDATA` marker** (#255): a line with the marker directly before a data block marks that block as a table. A column header line may follow the marker; `XYDATA` itself is kept out of the column names.
- **CSV reader: duration column** (#256, #257): tables with date and time columns get an extra duration column. It is skipped for ragged tables, and values use fixed-point notation (up to 6 decimals).
- **Composed metadata identifiers** (#254): several input metadata values can be matched and combined into one output field. Composed identifiers refer to other identifiers by their id. A profile migration (`20261216000000`) assigns a stable id to every identifier that lacks one.
- **`POST /mofid` endpoint** (#250, #262, #264): upload a CIF (or a `.zip` containing one) and get the MOFid/MOFkey metadata (`mofid.mofid`, `mofid.mofkey`, `mofid.smiles`, `mofid.smiles_nodes`, `mofid.smiles_linkers`, `mofid.topology`, `mofid.cat`, `mofid.ccdc_number`, `mofid.node_ratios`, `mofid.linker_ratios`). This replaces the separate `mof_service` container.
  - Uses the prebuilt `mofid_wrapper` wheel (Linux x86_64 only, pinned by SHA-256) and needs a Java runtime for the Systre topology step. Java is now installed in `Dockerfile.p2d`, CI, the devcontainer and `Dockerfile.Test_Results`.
  - Requires authentication, like the other routes. MOFid is computed only by this endpoint, not during CIF conversions.
  - `MOFID_MAX_CONTENT_LENGTH` (default `16M`) limits the upload size and the unpacked size of a zipped CIF. Larger uploads return `413`.
  - `MOFID_TIMEOUT` (default 120 s) limits the run time and is kept 10 s below the gunicorn worker timeout. When it is reached the endpoint returns `504`.
  - Without `mofid_wrapper` or Java the endpoint returns `200 {}`; an unreadable file, a zipped CIF above the size limit or a pipeline failure returns `400`.
- **`gunicorn.conf.py`** (#264): sets the gunicorn worker timeout from `GUNICORN_TIMEOUT` (default 180 s). Gunicorn loads the file from its working directory; `--timeout` and `GUNICORN_CMD_ARGS` still override it.
- **Release workflows** (replacing `build_executable.yml`):
  - `.github/workflows/_build.yml` (reusable, `workflow_call`):
    - A `resolve` job downloads the public profiles **once** for both platforms and passes them on as a workflow artifact. It also computes the version string.
    - `build-linux` runs in the `quay.io/pypa/manylinux_2_28_x86_64` container (glibc 2.28 baseline) with Python 3.13 from uv. That Python is a python-build-standalone build, which ships the shared libpython PyInstaller needs.
    - `build-windows` uses `windows-latest` with Python 3.13.
    - Every build is smoke-tested and uploaded as an artifact named exactly like the release asset.
    - A clearly marked, **disabled** placeholder step is reserved for Windows code signing.
  - `.github/workflows/ci.yml`: build and smoke test on pull requests and manual dispatch. Artifacts are kept 7 days and nothing is published.
  - `.github/workflows/dev-build.yml`: every push to `master` updates the rolling prerelease `dev-build`.
    - The tag is force-moved to the new commit, and `target_commitish` is set to the full 40-character SHA.
    - Assets are replaced with `--clobber`; the release stays a prerelease with `--latest=false`.
    - Only the latest development build is kept.
    - Guarded to `ComPlat/chemotion-converter-app`, `concurrency: dev-build`.
    - Permissions: `contents: write`, `id-token: write`, `attestations: write`.
  - `.github/workflows/release.yml`: runs on `v*` tags.
    - Verifies that the tag equals `v` + the version in `pyproject.toml`, then builds, creates `SHA256SUMS` and the build provenance attestation.
    - Publishes the GitHub Release automatically, with generated notes.
    - Tags without `-` become "latest"; tags with `-` (e.g. `v2.0.0-rc1`) become prereleases that are never "latest".
  - Fixed, version-less asset names, so `releases/latest/download/<name>` and `releases/download/dev-build/<name>` stay stable: `ChemConverterApp-windows-x64.exe`, `ChemConverterApp-linux-x86_64`, `SHA256SUMS`.
  - Release and dev-build notes state the version, commit, build date, bundled profiles (commit, source, build time) and client version.
- **`converter_app/standalone.py`**: build info / version string, installation of the public profiles, and port selection for the local GUI.
- **`converter_app/profile_download.py`** (standard library only; also runs as a plain script in CI before the package is installed):
  - For `main`, downloads the small profiles ZIP published by the GitHub Pages build of chemotion-converter-profiles (`https://complat.github.io/chemotion-converter-profiles/atch/server/profiles-public.zip`, about 0.9 MB). Every file is verified against the SHA-256 in `manifest.json`.
  - If that ZIP is unavailable or invalid, and for any other ref, it falls back to the GitHub codeload archive of the repository (about 117 MB). The commit is taken from the ZIP comment.
- **New CLI options and commands** (`python -m converter_app` and the executable):
  - `--version`: shows `1.10.0` for releases and `1.10.0+dev.<sha7>` / `+ci.<sha7>` / `+local` otherwise, plus the commit, bundled profiles, client version and build date.
  - `--port`: default 5000; if 5000 is busy a free port is used; an explicitly requested busy port is an error.
  - `--no-browser`.
  - `update-profiles [--overwrite] [--ref] [--repo]`: downloads the public profiles over HTTPS (no git needed). `--overwrite` replaces local copies and restores deleted ones.
  - A startup banner with URL, profiles folder, log file and how to stop the server.
  - A second start detects a running instance (new route `/standalone-info`) and only opens the browser.
- **Bundled content of the executable** (`build_utils/prepare_standalone.py`, called from the spec):
  - the web client from the **pinned npm package** `@complat/chemotion-converter-client@0.16.2`, checked against its sha512 integrity hash;
  - the public profiles, **pre-migrated at build time**, so the first start needs no network;
  - `build_info.json`;
  - on Linux, `libmagic.so.1` and `magic.mgc`, loaded through the new runtime hook `build_utils/pyi_rth_libmagic.py`.
- `build_utils/external_refs.json`: pins the client version and integrity hash, the profiles repository and ref (`main`), and the Pages ZIP URL.
- `build_utils/smoke_test.py` (standard library only). It runs on a fresh home directory:
  - `--version` (exact version check) and `--help`;
  - `convert` of the new fixture `test_static/test_files/smoke/uvvis_wavelength_abs.csv`, which matches public profile `8079b064`;
  - checks that the bundled profiles were installed;
  - starts the GUI with `--no-browser` and checks `/`, `/admin`, `/index.js`, `/admin/index.js` (no hard-coded backend URL) and `/standalone-info`;
  - starts a second time (expects "already running"), then stops via `/shutdown`.
- This changelog.

### Changed

- Version bumped from 1.9.3 to 1.10.0. The release candidate was `v1.10.0-rc` (2026-12-11). A `v1.10.1` tag published on 2026-12-21 from a release branch was withdrawn the same day and is not a release.
- **BRML reader** (#248, #249): BRML files are read as archives. Metadata extraction uses a mapping, and an optional deep parse reads the instrument configuration. Reference outputs of the affected test files were updated.
- **Public profiles on first start.** Profiles now come from chemotion-converter-profiles instead of a git clone of `chemotion_saurus` (about 812 MB, 36 stale profiles).
  - Executables install them offline from the bundled baseline.
  - Python installations without a bundle download them once over HTTPS.
  - Only ids that were never installed before are added, so local edits are never overwritten. A manifest (`~/.ChemConverter/public_profiles_manifest.json`) keeps deleted profiles from coming back.
  - `convert`, the GUI and `edit-cli-profiles` now all seed profiles the same way.
- `ChemConverterApp.spec`:
  - onefile with `upx=False` (fewer anti-virus false positives) and `console=True` (kept);
  - Python UTF-8 mode (`X utf8`);
  - bundled content comes from the staging folder `build/standalone/`, so the tracked `client_build/` is no longer overwritten;
  - `collect_submodules('converter_app')` as hidden imports.
- Local GUI:
  - the backend URL compiled into the client (`http://127.0.0.1:5000`) is replaced by a relative URL, both at build time and when serving `.js` files, so the GUI works on any port;
  - werkzeug's "This is a development server" warning is hidden in local GUI mode only.
- The log file of the local GUI moved from the current directory to `~/.ChemConverter/converter_app.log`.
- RDF vocabulary:
  - the executable never contacts w3.org and always uses the bundled `rdf_terms_info_default.json`;
  - the online refresh of Python installations uses timeouts and falls back to the default on any error.
- The OLS lookup in migration `20250908063445` uses a 10 s timeout and ignores network errors.
- GitPython is no longer a runtime dependency; it stays in the `dev` extra, used by the `test_manager` tooling. `load_public_profiles` (saurus, test tooling only) imports git lazily.

### Fixed

- **`AttributeError: 'bool' object has no attribute 'get'` in reaction variations** (#253): an identifier that did not match the file made the conversion fail. Unmatched identifiers are now ignored, and samples that cannot be resolved are skipped.
- **Crash on every machine without git**: `converter_app/utils.py` imported GitPython at module level. GitPython raises `ImportError` on import when no git executable exists, so every command failed (e.g. on a clean Windows PC).
- **Broken GUI in all CI executables (HTTP 500 on `/`)**: the build cloned `chemotion-converter-client@master`, whose `build/` folder has contained only `admin/index.js` since 2026-04-27. The client now comes from the pinned npm package, which ships a complete production build.
- **Executable crashed on start with `ModuleNotFoundError: gcode_translator`**: readers and migrations are imported dynamically, so PyInstaller missed their third-party imports. Found by the new smoke test.
- **Possible startup crash from w3.org**: only `URLError` was caught, so an HTTP error from the XSD download (e.g. throttling) aborted startup. Requests also had no timeout.
- **Profiles read as cp1252 on Windows**: `Profile.load`, datasets, `options.py` (RDF terms) and the migration's `_save_profile` read and wrote without an explicit encoding. Non-ASCII content (e.g. `°C` in identifiers) was garbled, and identifiers no longer matched. These now use `encoding='utf-8'`, and the executable runs in UTF-8 mode.
- Linux executable built on `ubuntu-latest` (now Ubuntu 26.04, glibc 2.43) did not run on older distributions. It is now built on a glibc 2.28 baseline.
- Linux executable depended on the host's `libmagic1`; it now bundles libmagic and its database.
- Fixed port 5000: a second instance or a reserved port (common with Hyper-V, Docker or WSL on Windows) ended in a traceback.

### Removed

- `.github/workflows/build_executable.yml`: built on every push of every branch, unpinned client, no release.
- `build_utils/github.py`: git clone of the client from `master`.
- `copy_profiles()` in `converter_app/__main__.py`. In the executable it did nothing; in source mode it read the gitignored dev `profiles/` folder.
- The runtime dependency `GitPython==3.1.*`.

### Decisions

Round 1 (problems 1–5 and further findings):

| # | Question | Decision |
|---|----------|----------|
| 1 | How do public profiles reach a fresh installation? | Bundled baseline, pre-migrated in CI, plus an `update-profiles` command over HTTPS; GitPython only for test tooling (lazy import, `dev` extra). |
| 2 | Which state of chemotion-converter-profiles is bundled? | `main` at build time (not pinned), resolved once per build and recorded in build info and release notes. Superseded by the follow-up below: `manifest.commit` of the Pages ZIP. |
| 3 | What happens to profile ids the user already has? | Only add missing ids, never overwrite; `update-profiles --overwrite` replaces; a manifest keeps deleted profiles deleted. |
| 4 | Linux build base? | `manylinux_2_28` container with Python 3.13 via uv. |
| 5 | libmagic on Linux? | Bundle `libmagic.so.1` and `magic.mgc`, with a runtime hook that sets `MAGIC`. |
| 6 | Packaging? | Onefile on both platforms, `upx=False`, disabled and clearly marked Windows signing placeholder. |
| 7 | Source of the web client? | Pinned npm tarball `@complat/chemotion-converter-client` (version and sha512), keeping the HTML injection. |
| 8 | Where do external pins live? | `build_utils/external_refs.json`. |
| 9 | Dev builds? | Only the latest, as rolling prerelease `dev-build`: assets replaced with `--clobber`, `--latest=false`, `target_commitish` = full commit SHA (the website shows it). |
| 10 | Version of dev builds? | `--version` shows `1.10.0+dev.<sha>` for dev builds and the plain version for releases; build info includes the profiles commit. |
| 11 | Smoke test? | CSV fixture matching profile 8079b064 plus `convert` on a fresh HOME, `--version`/`--help`, GUI HTTP check of `/` and `/admin` with `--no-browser`. |
| 12 | Release creation? | The workflow creates and publishes the release automatically with generated notes; the tag must equal `v` + the pyproject version. |
| 13 | Port handling? | All of: relative backend URL in the client, try 5000 then a free port, if our own instance runs just open the browser, `--port`, startup banner. |
| 14 | RDF vocabulary refresh? | Offline by default in the executable (bundled default JSON), catch all exceptions, timeouts; also a timeout for the OLS call in the migration. |
| – | Log file location? | `~/.ChemConverter/converter_app.log`. |
| – | Workflow layout? | `_build.yml` (workflow_call) plus `ci.yml`, `dev-build.yml` (push to `master`) and `release.yml` (`v*` tags), replacing `build_executable.yml`. |
| – | Asset names / rolling tag? | `ChemConverterApp-windows-x64.exe`, `ChemConverterApp-linux-x86_64`, `SHA256SUMS`; tag `dev-build` (the website relies on these). |

Round 2 (follow-up questions):

| # | Question | Decision |
|---|----------|----------|
| 1 | Windows text encoding? | Both: UTF-8 mode in the spec **and** explicit `encoding='utf-8'` for profile, dataset and RDF file access. |
| 2 | Short SHA length in versions? | 7 characters. |
| 3 | Version suffix of CI and local builds? | Keep `+ci.<sha7>` / `+local`. |
| 4 | Profile download size (codeload ZIP is 117 MB)? | Switch now to a small ZIP published by the GitHub Pages build of chemotion-converter-profiles (`profiles/<file>.json` + `manifest.json`, format 1). `manifest.commit` is used as the profiles commit, and every file is verified by SHA-256. The codeload ZIP stays as fallback, and is used for explicit refs other than `main`. |
| 5 | Tags like `v2.0.0-rc1`? | Tags containing `-` become prereleases (never latest); all other tags become latest. |
| 6 | Flask/werkzeug development-server warning? | Hide it in local GUI mode only. |

### Third-party licenses of the standalone executables

Before this change, `licenses/THIRD_PARTY_NOTICES.{md,json}` (PR #221) were generated from a
development environment (pytest, selenium, pyinstaller, ...; 7 packages without license text).
They missed every non-pip component and were neither bundled nor attached to releases.

- **Added** `build_utils/third_party_licenses.py`, called by `ChemConverterApp.spec` right after
  the PyInstaller Analysis:
  - Every bundled file is attributed to its origin: an installed Python distribution, CPython,
    the staging folder, or a non-pip component.
  - For each component it collects the SPDX license and **all** license and notice files.
    For Python packages that means everything in `*.dist-info/licenses/` and
    `LICENSE*`/`COPYING*`/`NOTICE*`; pip-licenses 5.5 does not read PEP 639 license files.
  - Writes `THIRD_PARTY_NOTICES.txt` (bundled into the executable) and
    `third_party_licenses.json` (one per platform, uploaded as a workflow artifact).
- **Added** CPython license files taken from the interpreter used for the build:
  - Linux: the "full" archive of the same python-build-standalone release (`PYTHON.json`
    licenses of the core and every built-in extension, plus `licenses/*`).
  - Windows: `LICENSE.txt` of the python.org build, which includes bzip2, libffi, OpenSSL,
    Tcl/Tk and the Microsoft runtime conditions.
  - Both: CPython's "Licenses and Acknowledgements for Incorporated Software"
    (Doc/license.rst, 3.13).
- **Added** a license gate. The build **fails** on:
  - an UNKNOWN license, or a license that is not allowed;
  - a bundled binary that cannot be attributed to any component;
  - a component without license text.
- **Added** maintained policy and data files in `build_utils/licenses/`:
  - `policy.json`: allowlist, system libraries, pending review (empty), rejected (takes
    precedence over the `BSD-*` pattern, e.g. BSD-4-Clause), and deprecated SPDX ids;
  - `overrides.json`: reviewed overrides for packages with bad metadata;
  - `supplement.json`: non-pip components;
  - `texts/`: maintained license texts, used only where the build host or package ships none.
- **Added** the CLI command `licenses [--output FILE]`. It prints the application license
  (AGPL-3.0-or-later), the exact source code location (tag for releases, commit otherwise, from
  `build_info.json`) and the third-party notices.
- **Added** release assets `LICENSE.txt` and `THIRD_PARTY_NOTICES.txt` (notices of both platforms
  merged) in `dev-build.yml` and `release.yml`; both files are included in `SHA256SUMS`.
- **Added** to the smoke test: `licenses` and `licenses --output`, checking for the AGPL text,
  the source code location and the notices header.
- **Added** unit checks of the license gate: `test_static/test_third_party_licenses.py` (for
  example, BSD-4-Clause is rejected although it matches `BSD-*`).
- **Added** a reviewed override for python-build-standalone's "Apache-2.0, OpenSSL" pair of
  `_ssl`/`_hashlib`. The interpreter links OpenSSL 3, so the license is Apache-2.0; the
  OpenSSL 1.1 license and text do not apply.
- **Added** a repository copy mechanism:
  - The release workflow uploads the per-platform reports plus the generated
    `THIRD_PARTY_NOTICES.{md,json}` as the workflow artifact `third-party-licenses-release`
    (kept 90 days).
  - `python build_utils/third_party_licenses.py markdown --from-release vX.Y.Z` (needs the gh
    CLI) regenerates `licenses/THIRD_PARTY_NOTICES.{md,json}` for a normal PR. CI never pushes
    to `master`.
  - Documented in the README under "Releasing the standalone executables".
- **Changed** `licenses/THIRD_PARTY_NOTICES.{md,json}`: regenerated with the new generator. The
  md header names the environment each report comes from. Until the first release the copy comes
  from a local Linux build (Ubuntu 22.04, python-build-standalone 3.13); it will be replaced by
  the merged Linux + Windows state of the first release.
- **Changed** `pylint==4.*` moved from the runtime dependencies to the `dev` extra. It was never
  imported by the application; its own dependencies (astroid, dill, isort, mccabe, tomlkit) are
  no longer installed at runtime either. `pylint.yml` installs `.[dev]`.
- **Removed** `pip-licenses` from the `dev` extra (no longer used).
- Kept in the executable, and listed in the notices: GitPython, gitdb, smmap, pytest, pluggy,
  iniconfig, setuptools and wheel. Third-party libraries import them, and `load_public_profiles`
  imports git lazily.
- **Fixed** Windows runtime DLLs taken from the runner's Java JDK (found by the license gate in
  CI run 47364906028; the earlier green Windows executable contained the same DLLs):
  - The runner's PATH lists tool caches (Temurin JDK) before System32. PyInstaller always
    collects `MSVCP140.dll`, `ucrtbase.dll` and the `api-ms-win-*.dll` API sets, so it bundled
    the JDK's private copies.
  - The Windows "Build executable" step now runs PyInstaller with a minimal PATH: the
    setup-python directory and its `Scripts`, `System32`, `Windows` and `System32\Wbem`.
  - The supplement regexes are matched case-insensitively (PyInstaller writes `MSVCP140.dll`,
    the patterns are lower case).
  - New supplement component `ucrt` (Microsoft Universal C Runtime: `ucrtbase.dll`,
    `api-ms-win-*.dll`), treated like the MSVC runtime: `LicenseRef-MSVC-Redistributable`
    (system library), no own license text, conditions in the CPython license text.
  - New gate rule (Windows only): a bundled binary must come from the interpreter (base or venv
    prefix), an installed Python distribution (site-packages), `%SystemRoot%\System32` or the
    staging folder. Any other source fails the build, even if its license is known.
  - Unit checks for the case-insensitive matching, the `ucrt` component and the source rule
    (a JDK-sourced `MSVCP140.dll` fails).
- **Fixed** UTF-8 mode was never active in the executables: the spec set `X utf8_mode=1`, but the
  PyInstaller bootloader only recognizes `X utf8` and silently ignored the option. On Windows,
  `licenses` then crashed with `UnicodeEncodeError` (cp1252 stdout, e.g. `ł` in a license text);
  found by the smoke test once the Windows build passed the license gate.

Decisions:

| # | Question | Decision |
|---|----------|----------|
| 1 | How are the licenses delivered? | Everywhere: bundled into the executable plus a `licenses` command; release assets `LICENSE.txt` and `THIRD_PARTY_NOTICES.txt` in dev builds and releases (also in `SHA256SUMS`); linked from the website. |
| 2 | How are the notices generated and checked? | At build time from the actual build environment of each platform (runtime packages only, with license and notice files), plus a maintained supplement for non-pip components (CPython and its bundled libraries, libmagic, python-magic-bin DLLs, npm client, PyInstaller bootloader, MSVC runtime). The build fails on UNKNOWN or non-allowlisted licenses; there is a small reviewed override map. |
| 2a | Which licenses are allowed? | MIT, BSD-\*, 0BSD, ISC, Apache-2.0, PSF-2.0, ZPL-2.1, HPND, MIT-CMU, Unlicense, CC0-1.0, Zlib, MPL-2.0, LGPL-2.1-or-later, LGPL-3.0, GPL-2.0-or-later, GPL-3.0(+), AGPL-3.0(+). Explicitly rejected: GPL-2.0-only, proprietary/commercial-only, non-commercial. |
| 3 | pylint as a runtime dependency? | Move it to the `dev` extra. |
| 4 | `licenses/THIRD_PARTY_NOTICES.{md,json}`? | Replace them with a generated current state (README keeps linking it). |
| 5 | Licenses found in the build but not on the allowlist? | Allowed: Python-2.0, CNRI-Python, bzip2-1.0.6, X11, TCL, Sleepycat, public domain (SQLite, xz). The MSVC runtime is treated as a system library (system-library exception). python-build-standalone's "Apache-2.0, OpenSSL" pair becomes Apache-2.0 (OpenSSL 3) via a reviewed override. Pending review is now empty. |
| 6 | BSD-4-Clause (GPL-incompatible advertising clause)? | Rejected; the rejected list takes precedence over the `BSD-*` pattern; covered by a unit check. |
| 7 | Repository copy and CI? | The repository copy is the merged Linux + Windows state of the latest release. CI does not fail on drift; the release asset and the bundled file are authoritative. Updated by a normal PR with `markdown --from-release vX.Y.Z` from the release artifact; no bot and no CI push. |
| 8 | Exclude bundled but unneeded packages (GitPython, gitdb, smmap, pytest, pluggy, iniconfig, setuptools, wheel)? | No, keep them in the executable; they stay listed in the notices. |
| 9 | pip-licenses in the `dev` extra? | Remove it. |
| 10 | pybind11 (runtime dependency, never imported)? | Keep it as a runtime dependency. |
| 11 | Full license texts in the repository JSON (about 1.1 MB)? | Keep them. |
| 12 | GUI of a plain `pip install` returns HTTP 500 (`client_build/` is not part of the Python package)? | Separate topic later (see open risks and next steps). |
| 13 | Windows build bundled runtime DLLs from the runner's Java JDK (on PATH before System32)? | Build with a PATH without foreign tool caches so the runtime comes from System32; keep `MSVCP140.dll` bundled as the MSVC runtime (system library); attribute the UCRT DLLs the same way because PyInstaller still bundles them; fail the build if a Windows binary comes from anywhere other than Python, site-packages, System32 or the staging folder. |

### Review of PR #259 (2026-12-07)

All ten review comments were addressed:

- **Fixed** `is_port_free` reported a port as busy for about 60 s after the converter stopped
  (TIME_WAIT sockets on Linux/macOS). The probe now sets `SO_REUSEADDR` on non-Windows platforms,
  like werkzeug's own server; Windows keeps `SO_EXCLUSIVEADDRUSE`.
- **Fixed** parallel commands (e.g. several `convert` runs) could crash while seeding the profiles:
  - the manifest and every profile copy are written through a unique temporary file
    (`tempfile.mkstemp` in the target directory) instead of a fixed `*.tmp` name;
  - the manifest is only rewritten when something changed;
  - a failed seeding from the bundled profiles is a warning and never stops the command.
- **Fixed** installations without bundled profiles retried a failed download on every command
  (up to about 2 minutes of waiting each time). A failure is recorded in the manifest
  (`download_failed`); the next automatic attempt waits 24 hours, `update-profiles` always tries
  immediately, and the warning says so.
- **Fixed** the check for a running instance could go through an HTTP proxy (`HTTP_PROXY`, Windows
  system proxy) and miss the instance; the local probe now ignores proxy settings.
- **Fixed** `dev-build.yml`: a newer push could cancel the publish job halfway (tag moved, only some
  assets replaced, `SHA256SUMS` not matching). The build and publish jobs now have separate
  concurrency groups; a newer push cancels an older build, but never a running publish.
- **Fixed** `release.yml`: PEP 440 prerelease tags without a hyphen (`v2.0.0rc1`, `v2.0.0a1`,
  `v2.0.0b1`, `v2.0.0.dev1`) were published as "latest"; they are now prereleases too.
- **Fixed** `--port` / `--no-browser` given before `edit-cli-profiles` were silently ignored; they
  are now passed through as fallbacks (values given after the subcommand take precedence).
- **Fixed** starting the full GUI while a profile-editor-only instance (`edit-cli-profiles`) runs
  opened the profile editor. Without `--port` a new instance starts on a free port; with `--port`
  the command stops with a clear message.
- **Fixed** the license gate exempted every file under the repository checkout, including virtual
  environments such as `.build-venv`; only the `converter_app` package and the staging folder are
  exempt now.
- **Fixed** `smoke_test.py` removed every `--` from the tested command; only the leading separator
  is removed now.
- **Added** a start notice in the executable: a runtime hook prints "Starting ChemConverter - this
  can take 7 to 20 seconds, please wait and do not close this window ..." on an interactive
  console (stderr only, so script output stays clean). It is the earliest point Python code can
  run; the first seconds, while the onefile executable unpacks itself, stay silent.
- **Added** `test_static/test_standalone.py`: parallel installs, manifest rewrite, download
  back-off, bundled-seeding warning, TIME_WAIT port, proxy-free probe, mode conflict and the
  group-option pass-through.

Decisions:

| # | Question | Decision |
|---|----------|----------|
| 1 | How to limit automatic retries after a failed profile download? | 24-hour back-off recorded in the manifest; `update-profiles` always tries immediately. |
| 2 | Full GUI requested while a profile-editor-only instance runs? | Without `--port`: start on a free port with a notice; with `--port`: stop with a message. |
| 3 | GUI options given before a subcommand? | Pass them through as fallbacks to `edit-cli-profiles`. |
| 4 | Start notice of the executable? | English message on start that it can take 7 to 20 seconds, so users do not close the window. |

### Not yet verified / open risks

- Checked locally (WSL Ubuntu 22.04, Python 3.13 from uv):
  - source mode and a local frozen Linux onefile pass the smoke test;
  - the bundled libmagic is the one loaded at runtime;
  - Pages ZIP download, tamper detection and codeload fallback work;
  - the existing pytest suite passes;
  - actionlint is clean except the intentional `if: false` of the signing placeholder.
- **Not yet run anywhere:**
  - the `manylinux_2_28` container job: uv Python inside the container, compilation of the git dependencies (binaryparser, gcode_translator), and the actual glibc 2.28 baseline of the result;
  - the Windows build and smoke test (python-magic-bin, `SO_EXCLUSIVEADDRUSE`, `taskkill` cleanup, onefile start time, UTF-8 mode);
  - the publish jobs (`gh release edit --latest=false` / `--target`, `--generate-notes` with `--notes-file`, `actions/attest-build-provenance@v2`, `astral-sh/setup-uv@v6`).
- The Pages profiles ZIP URL returns 404 until the chemotion-converter-profiles branch is merged and deployed; until then every build and `update-profiles` falls back to the 117 MB codeload archive.
- `dev-build` breaks if GitHub "immutable releases" gets enabled for the repository or a tag ruleset blocks force-moving the tag. During `--clobber`, each asset is briefly missing.
- Unsigned executables trigger Windows SmartScreen and possibly anti-virus false positives.
- Local builds bundle untracked files under `converter_app/`; CI checkouts are clean.
- Public profile `15400217` fails schema validation and logs a warning at every start (data issue in chemotion-converter-profiles).
- A plain `pip install` of the package (not a checkout) serves no GUI: `/` returns HTTP 500 because `client_build/` is not part of the Python package. This is older than this work; to be addressed separately.
- Third-party licenses:
  - The repository copy `licenses/THIRD_PARTY_NOTICES.*` comes from a local Linux build until the
    first release.
  - The Windows notices (python.org `LICENSE.txt`, python-magic-bin override, MSVC runtime as a
    system library), the python-build-standalone license download in the manylinux container,
    and the `--from-release` download (needs a release run) are not yet tested.

### Related changes in chemotion-converter-profiles

Pull request ComPlat/chemotion-converter-profiles#14 (branch `standaloneAndMoreDocu`).

- New `profile_manager/standalone_release.py`:
  - At docs build time, one GitHub API call lists the chemotion-converter-app releases. It uses `GITHUB_TOKEN` if set; `STANDALONE_RELEASES_JSON` supplies fixture data for a local preview.
  - Releases are matched by the fixed asset names; drafts and releases without assets are skipped. They are sorted by the full publication timestamp, so two releases on the same day are ordered correctly.
  - At most 10 regular releases are shown, plus the rolling `dev-build` as "Development build (master)" (date from the assets' `updated_at`, short commit from `target_commitish`).
  - Failures show "coming soon" and never break the build.
- Website UI:
  - The download card in "Documentation & downloads" stays compact like the other cards: short text, latest version, and a "Downloads & versions →" button.
  - All details are in a modal: a native `<dialog>` opened via invoker commands (`command="show-modal"`, works without JS), with a JS fallback and backdrop-click close in `docs/assets/app.js`.
  - A version dropdown (choose a specific release or the development build of `master`) with optgroups Releases / Development and one pre-rendered panel per release. Each panel shows size and SHA-256 from the API `digest`; the dev build links the live `SHA256SUMS` instead, because its assets are replaced on every push.
  - Notes on SmartScreen (until signed; `WINDOWS_SIGNED` flag), `chmod +x`, and offline use: data lives in `~/.ChemConverter`, and GitHub is only contacted by `update-profiles`.
  - No third-party requests from the page (GDPR): data is fetched at build time and the page only has plain links.
  - Binaries are hosted as GitHub Release assets of chemotion-converter-app, not in the profiles repository (100 MB git file limit, 1 GB Pages limit).
- New `profile_manager/profiles_bundle.py`: `build_index` generates `docs/atch/server/profiles-public.zip`, served by GitHub Pages. It is about 0.9 MB, holding 55 profiles plus `manifest.json` (format, repo, commit, built_at, count, per-file SHA-256), and replaces the 117 MB codeload download.
- Template placeholders `STANDALONE_STATUS` / `STANDALONE_CARD` / `STANDALONE_DIALOG`, CSS in `docs/global.css`, `GITHUB_TOKEN` passed by the Pages workflow, and an updated `CLAUDE.md`.
- Pages workflow: a daily scheduled rebuild picks up new app releases and dev builds (decision: daily schedule only, no cross-repo dispatch token), and the deployment is refused unless `profiles-public.zip` exists and matches its manifest.
- Review decisions on that PR: the dev build is labelled "Development build (master)" because `dev-build.yml` publishes from `master`.
- Follow-up PR ComPlat/chemotion-converter-profiles#15 (branch `standaloneLicenseLinks`): each panel links the release's `LICENSE.txt` / `THIRD_PARTY_NOTICES.txt` assets and the exact source. After its review the dev build's source link points to the moving `dev-build` tag (it stays in step with the replaced assets; a commit link could lag up to a day behind the daily site rebuild), and tags are URL-encoded in that link.

Code signing (planning only; nothing implemented beyond the disabled placeholder step):

- Options researched:
  - **SignPath Foundation**: free for open source; publisher "SignPath Foundation". Conditions: OSI license, no proprietary components, MFA, approval per signature, a code signing policy page, reputation.
  - **GÉANT TCS via DFN/HARICA**: publisher KIT; availability, cost and token requirements still to be asked at KIT SCC / DFN.
  - **Azure Artifact Signing**: paid, EU organisations eligible, OV only.
- Free in any case: `upx=False` and submitting false positives to Microsoft.
- Recommendation: apply to SignPath and ask KIT SCC in parallel.
- Since 2024 even EV certificates no longer give instant SmartScreen reputation.

### Planned next steps

1. First CI run of the new workflows: manylinux container build, Windows build and smoke test, then the `dev-build` publish job on `master`.
2. Merge and deploy the chemotion-converter-profiles branch so that `profiles-public.zip` goes live (builds then stop falling back to the codeload archive).
3. First tagged release (`v<version>` matching `pyproject.toml`).
4. Code signing (see above), then enable the Windows signing step.
5. Website freshness: new app releases and dev builds appear on the website after the daily Pages rebuild (up to 24 h). GitHub pauses scheduled workflows after 60 days without repository activity.
6. Fix profile `15400217`, which fails schema validation (data issue in chemotion-converter-profiles).
7. After every release: `python build_utils/third_party_licenses.py markdown --from-release v<version>` and open a PR with the updated `licenses/THIRD_PARTY_NOTICES.{md,json}` (README, "Releasing the standalone executables").
8. Separate topic: ship the web client with the Python package (or serve a clear message), so a plain `pip install` has a working GUI.
