chemotion-converter-app
=======================

Development setup
-----------------

First, ensure that basic Python development prerequisites are installed on the system. For Debian or Ubuntu this can be done using:

```bash
apt-get install build-essential python3-dev python3-pip python3-venv
```

After cloning the repository, we recommend to create a [virtual environment](https://docs.python.org/3/tutorial/venv.html) for the application:

```bash
python3 -m venv env
source env/bin/activate  # this needs to be done in each new terminal session
```

Then, the application and its dependencies can be installed:

```bash
pip install -e .                     # installs the package in editable mode
pip install .[dev]  # only needed for the development setup
```

MOFid/MOFkey generation (the `/mofid` endpoint) additionally requires a Java runtime on the `PATH`, in development and in production. Without it, `/mofid` returns an empty result.

```bash
apt install default-jre-headless
```

The application is configured using environment variables, which can be read from a `.env` file. The file `.env.dev` can be used as template. At least `FLASK_APP=converter_app.app` needs to be set.

The Flask development server can be started now:

```bash
flask run
```

Troubleshooting (when unsing Windows, updated 04.03.2024)
---------------

### as of version 1.4

> [!CAUTION]
> ChemConverter no longer supports Windows and requires Python 3.12 due to "little endian" binary parsing used by some binary readers.

Currently there are no further Windows version planed. If you really need one, please get in touch with us.

> [!TIP]
> If you are rely on Windows you could still use a Python Interpreter on WSL2.
> Further instructions and tips how to do so will follow soon. 

### before version 1.4 (added 25.07.2024)
1. Please make sure that you are using a fresh Python3.10 virtual environment (without any packages installed, 3.12 and 3.9 are not supported)
2. Before installing the requirements ```pip install wheel setuptools pip pybind11 # always using pip of your virtual environment ```
3. After installing all requirements via ```pip install -e .``` and ```pip install -r requirements/dev.txt``` check if you have ```python-magic-bin``` and / or ```python-magic``` installed. If not ```pip install python-magic-bin```
4. Now try starting it with the following env variables ```PYTHONUNBUFFERED=1;FLASK_APP=converter_app/app.py;FLASK_ENV=development;FLASK_DEBUG=1```
5. If you are still getting ERRORS containing "libmagic" try uninstalling ```python-magic``` but keeping ```python-magic-bin```  


### Develop new reader

To develop a new reader run:

```shell
python -m converter_app new_reader
```

For more details see the _Test Drive Development_ section in  [Test Strategy](docu/TEST_STRATEGY.md). It explains how to develop a reader test drive.


### Profile Versioning 

To change the structure of profiles, you can create a new profile migration script with the following command:

```shell
python -m converter_app new_migration
```

For more details see: [Profile Versioning](docu/MIGRATION.md)

### MOFid / MOFkey

`POST /mofid` computes the MOFid and MOFkey of a metal-organic framework from a CIF file. The file is sent as the multipart form field `file` (`.cif`, or a `.zip` containing one). Like the other endpoints, it requires authentication.

```bash
curl -u <user>:<password> -X POST -F "file=@test_static/test_files/cif_files/P1-Cu-BTC.cif" http://localhost:5000/mofid
```

```json
{
  "mofid.mofid": "[Cu][Cu].[O-]C(=O)c1cc(cc(c1)C(=O)[O-])C(=O)[O-] MOFid-v1.tbo.cat0.mofidwrapper0.1.0-mofid36873683;P1-Cu-BTC",
  "mofid.mofkey": "Cu.QMKYBPDZANOJGF.MOFkey-v1.tbo.mofidwrapper0.1.0-mofid36873683",
  "mofid.smiles": "[Cu][Cu].[O-]C(=O)c1cc(cc(c1)C(=O)[O-])C(=O)[O-]",
  "mofid.smiles_nodes": "[Cu][Cu]",
  "mofid.smiles_linkers": "[O-]C(=O)c1cc(cc(c1)C(=O)[O-])C(=O)[O-]",
  "mofid.topology": "tbo",
  "mofid.cat": "0",
  "mofid.ccdc_number": "",
  "mofid.node_ratios": "3",
  "mofid.linker_ratios": "4"
}
```

- `node_ratios` / `linker_ratios` are the smallest-integer stoichiometry of the building blocks, aligned with the `.`-separated `smiles_nodes` / `smiles_linkers`. They are empty when the ratio cannot be determined reliably.
- `ccdc_number` is read from `_database_code_depnum_ccdc_archive` and is empty if the CIF has none.
- A missing file, a file that is not a readable CIF, or a failure of the MOFid pipeline returns `400` with `{"error": "File could not be used to generate MOFid"}`.
- Uploads above `MOFID_MAX_CONTENT_LENGTH` (default `16M`) return `413`. For a `.zip` the limit also applies to the unpacked CIF, which returns `400`.
- The run time is limited by `MOFID_TIMEOUT` (default 120 s, kept below the gunicorn worker timeout). When it is reached, the endpoint returns `504`.
- MOFid generation relies on `mofid_wrapper` (Linux x86_64 only) and a Java runtime. If either is missing, the endpoint returns `200` with an empty object `{}`.

Production setup
----------------

For the production deployment, we recommend to create a dedicated user:

```
groupadd chemotion -g 2002
useradd chemotion -u 2002 -g 2002 -c Chemotion -m -d /srv/chemotion -s /bin/bash
```

Again we create a virtual environment, but now we install the application directly from GitHub:

```bash
python3 -m venv env
source env/bin/activate
pip install git+https://github.com/ComPlat/converter-app
```

In production, HTTP basic auth is used to seperate clients. First, create a `htpasswd` file using the `sha1` hashing algorithm:

```bash
htpasswd -s -c htpasswd client  # create a new file with the client_id "client"
htpasswd -s htpasswd client     # update an existing file for the client_id "client"
```

The path to this file needs to be provided in `.env` as `HTPASSWD_PATH`.

The development server is not suited for a production deployment. Instead we recomend to use a reverse-proxy setup using [gunicorn](https://gunicorn.org/) and [NGINX](https://www.nginx.com/).

Create the `.env` file in `/srv/chemotion/.env`, but use `.env.prod` as template, since it contains the variables we need to set for gunicorn.

In order to create the needed `log` and `run` directories create a `tmpfiles.d` config in `/etc/tmpfiles.d/chemotion-converter.conf`. A sample file can be found in [etc/tmpfiles.d/chemotion-converter.conf](etc/tmpfiles.d/chemotion-converter.conf). Create the directories using:

```
systemd-tmpfiles --create
```

Next, create a systemd service file in `/etc/systemd/system/chemotion-converter.service`. Again, a sample file can be found in [etc/systemd/system/chemotion-converter.service](etc/systemd/system/chemotion-converter.service). Reload systemd and start (and enable) the service:

```bash
systemctl daemon-reload
systemctl start chemotion-converter
systemctl enable chemotion-converter
```

If the service won't start, `journalctl -xf` might indicate what is wrong.

The guincorn server listens on the port given in the env file (default: 9000) on localhost. Using the following code in your NGINX configuration, it can be reversed proxied to the `/api/v1` route:

```nginx
    location /api/v1 {
        proxy_pass         http://127.0.0.1:9000/;
        proxy_redirect     off;

        proxy_set_header   Host                 $host;
        proxy_set_header   X-Real-IP            $remote_addr;
        proxy_set_header   X-Forwarded-For      $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto    $scheme;
    }

    client_max_body_size 64M;  # set this to the maximum file size allowed for upload
```

## Licenses

Please see [LICENSE](./LICENSE) and [THIRD PARTY LICENSES](licenses/THIRD_PARTY_NOTICES.md).

The standalone executables contain their own, complete notices: `ChemConverterApp licenses`
prints the license, the source code location and all third-party license texts, and every
GitHub Release has `LICENSE.txt` and `THIRD_PARTY_NOTICES.txt` attached. They are generated
during the build by `build_utils/third_party_licenses.py`, which also fails the build on
unknown or not allowed licenses (policy, overrides and non-pip components in
`build_utils/licenses/`).

## Releasing the standalone executables

1. Set the new version in `pyproject.toml` and merge it to `master`.
2. Push the tag `v<version>` (e.g. `v1.10.0`; tags containing `-` or a PEP 440 pre/dev segment such as `v2.0.0rc1` become prereleases).
   `.github/workflows/release.yml` builds both executables, runs the smoke tests and
   publishes the GitHub Release with `ChemConverterApp-windows-x64.exe`,
   `ChemConverterApp-linux-x86_64`, `LICENSE.txt`, `THIRD_PARTY_NOTICES.txt` and `SHA256SUMS`.
3. Update the repository copy of the third-party notices in a normal PR (CI never pushes it):

   ```bash
   python build_utils/third_party_licenses.py markdown --from-release v<version>
   ```

   This needs the [gh CLI](https://cli.github.com/) and downloads the merged Linux + Windows
   reports of the release run (workflow artifact `third-party-licenses-release`, kept 90 days).

## Acknowledgments

This project has been funded by the **[DFG]**.

[![DFG Logo]][DFG]


Funded by the [Deutsche Forschungsgemeinschaft (DFG, German Research Foundation)](https://www.dfg.de/) under the [National Research Data Infrastructure – NFDI4Chem](https://nfdi4chem.de/) – Projektnummer **441958208** since 2020.

[DFG]: https://www.dfg.de/en/
[DFG Logo]: https://chemotion.net/img/logos/DFG_logo.png
