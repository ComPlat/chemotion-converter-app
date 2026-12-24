"""
The Chemotion-Converter is a versatile Python module designed
to streamline the process of converting data files into the
bagit container format, facilitating seamless integration
with the Chemotion platform. This module comes equipped with
a Flask server that exposes various endpoints, providing
users with the capability to effortlessly create profiles for the conversion process.
"""
import base64
import json
import os
import re
import time
from pathlib import Path

import jsonschema
from flask import Flask, Response, abort, jsonify, make_response, request, send_file
from flask_cors import CORS
from flask_httpauth import HTTPBasicAuth
from werkzeug.exceptions import NotFound

from converter_app.converters import Converter
from converter_app.datasets import Dataset
from converter_app.models import File, Profile
from converter_app.options import compose_options
from converter_app.profile_migration.utils.registration import Migrations
from converter_app.readers import READERS as registry
from converter_app.readers.cif import CifReader, MofidTimeoutError
from converter_app.standalone import DIST_NAME, version_string
from converter_app.utils import checkpw, run_conversion, get_app_root, str_to_bool, FunctionTimer
from converter_app.validation import validate_profile

# OBO ID format for CHMO ontology terms, e.g. "CHMO:0001007".
ONTOLOGY_ID_PATTERN = re.compile(r'^CHMO:\d{7}$')


def validate_ontology(ontology):
    """
    Offline (format-only) validation of the optional ``ontology`` request
    parameter.

    Returns an error message string if the value is present but malformed,
    or ``None`` if it is valid or absent.

    Passing no ontology (``None`` or an empty string) is explicitly allowed for
    backwards compatibility: conversions without an ontology must keep working.

    NOTE: This deliberately performs *offline* format validation only and does
    NOT verify online that the term actually exists. An online lookup against
    the EBI OLS4 / TIB terminology service must not be done here: in a
    productive, silent, headless deployment a conversion must never fail just
    because the OLS4 server is down or unreachable from the backend network,
    with nobody noticing. If online verification is ever added, it has to be
    optional and fail-open (treat any lookup/network error as "valid"), and
    ideally cached -- e.g.:
        # try:
        #     resp = requests.get(f'{OLS4_URL}/ontologies/CHMO/terms',
        #                         params={'obo_id': ontology}, timeout=2)
        #     if resp.ok and not resp.json().get('_embedded'):
        #         return f'Unknown ontology term: "{ontology}".'
        # except requests.RequestException:
        #     pass  # fail open: never block a conversion on a network issue
    """
    if not ontology:
        # No ontology supplied -> nothing to validate (backwards compatible).
        return None
    if not ONTOLOGY_ID_PATTERN.match(ontology):
        return (f'Invalid ontology "{ontology}". Expected a CHMO OBO ID of the '
                f'form "CHMO:0001007".')
    return None


# Maximum accepted length of the free-form ``device`` request parameter.
DEVICE_MAX_LENGTH = 256


def validate_device(device):
    """
    Offline validation of the optional ``device`` request parameter.

    Returns an error message string if the value is present but invalid, or
    ``None`` if it is valid or absent. Passing no device (``None`` or an empty
    string) is explicitly allowed for backwards compatibility.

    Unlike ``ontology`` the ``device`` value is a free-form identifier supplied
    by an external client (e.g. an ELN) -- either a free string or a value the
    client picked from its own drop-down. There is no fixed format and no online
    authority to validate against, so validation is intentionally minimal: we
    only guard against unreasonably long input. The value flows into the file
    metadata (see ``Reader.get_metadata``) where it becomes available as a
    ``fileMetadata`` profile identifier for matching.
    """
    if not device:
        # No device supplied -> nothing to validate (backwards compatible).
        return None
    if len(device) > DEVICE_MAX_LENGTH:
        return (f'Invalid device: exceeds the maximum length of '
                f'{DEVICE_MAX_LENGTH} characters.')
    return None


is_shutdown = False

# Backend URL compiled into older client builds; replaced by a relative URL when
# the client is served, so the local GUI works on any port.
BAKED_CLIENT_BACKEND_URL = '"http://127.0.0.1:5000"'


def send_client_file(full_path: Path):
    """
    Sends a file of the bundled client. JavaScript bundles still containing the
    compiled-in backend URL are rewritten to use relative URLs.
    """
    if full_path.suffix == '.js':
        content = full_path.read_text(encoding='utf-8')
        if BAKED_CLIENT_BACKEND_URL in content:
            return Response(content.replace(BAKED_CLIENT_BACKEND_URL, '""'),
                            mimetype='application/javascript')
    return send_file(full_path)


def get_clients() -> dict[str,str] | None:
    """
    opens (plain) htpasswd file for the clients. Generates dict
    with username->password
    :return: Dict with username->password
    """
    if os.getenv('IS_CLI', False):
        return {'cli': ''}
    htpasswd_path = os.getenv('HTPASSWD_PATH')
    if htpasswd_path:
        clients = {}
        with open(htpasswd_path, encoding='utf8') as fp:
            for line in fp.readlines():
                try:
                    username, password = line.strip().split(':')
                    clients[username] = password
                except ValueError:
                    pass
    else:
        return None
    return clients


# Seconds /mofid leaves between its own time limit and the gunicorn worker
# timeout, so the pipeline is killed and a 504 sent before gunicorn aborts the worker.
MOFID_WORKER_TIMEOUT_MARGIN = 10


def effective_mofid_timeout(configured):
    """
    The /mofid time limit: MOFID_TIMEOUT, capped below the gunicorn worker timeout.

    gunicorn.conf.py reports the worker timeout in effect via CONVERTER_WORKER_TIMEOUT.
    If gunicorn aborted the worker first, the client would get a dropped connection
    instead of a 504.

    :param configured: MOFID_TIMEOUT in seconds
    :return: time limit in seconds
    """
    worker_timeout = float(os.getenv('CONVERTER_WORKER_TIMEOUT') or 0)
    if worker_timeout <= 0:  # not under gunicorn, or gunicorn timeouts disabled
        return configured
    return min(configured, max(1.0, worker_timeout - MOFID_WORKER_TIMEOUT_MARGIN))


def error_router(app: Flask):
    """
    Equips flask app with error handler

    :param app: Flask app
    """

    # configure errorhandler
    @app.errorhandler(404)
    def not_found(_: None):
        return make_response(jsonify({'error': 'Not found'}), 404)


def auth_router(app: Flask) -> HTTPBasicAuth:
    """
    Equips flask app with error handler

    :param app: Flask app
    :return: basic Auth model
    """
    # configure basic auth
    auth = HTTPBasicAuth()

    @auth.verify_password
    def verify_password(username, password):
        if "PYTEST_CURRENT_TEST" in os.environ:
            return 'test'
        if not app.config['CLIENTS']:
            return 'dev'
        if os.getenv('IS_CLI', False):
            return 'cli'
        hashed_password = get_clients().get(username)
        if hashed_password is not None:
            if checkpw(password.encode(), hashed_password.encode()):
                return username
        return None

    return auth


def converting_router(app: Flask, auth: HTTPBasicAuth):
    """
    Equips flask app with all necessary entrypoints for file converting

    :param app: Flask app
    :param auth: Flask HTTPBasicAuth
    """


    if not os.getenv('IS_CLI', False):
        @app.route('/', methods=['GET'])
        def root():
            '''
            Utility endpoint: Just return ok
            '''
            return make_response(jsonify({'status': 'ok'}), 200)
    else:
        index_root = get_app_root() / "client_build"
        admin_root = index_root / "admin"
        if os.getenv('IS_CLI_HOST', False):

            @app.route('/admin', methods=['GET'])
            def index_admin():
                return send_file(admin_root / "index.html")

            @app.route('/', methods=['GET'])
            def index():
                return send_file(index_root / "index.html")
        else:
            @app.route('/', methods=['GET'])
            def index():
                return send_file(admin_root / "index.html")

        @app.before_request
        def auto_cancel_on_activity():
            # Cancel shutdown if ANY route except /shutdown is called
            from flask import request
            if request.endpoint != "shutdown":
                global is_shutdown
                is_shutdown = False

        @app.route('/standalone-info', methods=['GET'])
        def standalone_info():
            '''
            Identifies a running local ChemConverter (used to avoid starting a second instance)
            '''
            return jsonify({'app': DIST_NAME, 'version': version_string(),
                            'host_mode': bool(os.getenv('IS_CLI_HOST', False))})

        @app.route("/shutdown", methods=["POST", "GET"])
        def shutdown():
            global is_shutdown
            import signal
            import time
            import threading

            is_shutdown = True
            def delayed_shutdown():
                time.sleep(2)
                if is_shutdown:
                    os.kill(os.getpid(), signal.SIGINT)

            threading.Thread(target=delayed_shutdown).start()
            return "Server will shut down in 2 seconds..."

        @app.route("/admin/<string:filename>")
        def assets_admin(filename):
            full_path = admin_root / filename
            if not full_path.exists():
                raise NotFound()
            return send_client_file(full_path)

        @app.route("/<string:filename>")
        def assets(filename):
            full_path = index_root / filename
            if not full_path.exists():
                raise NotFound()
            return send_client_file(full_path)

    @app.route('/mofid', methods=['POST'])
    @auth.login_required
    def mofid():
        '''
        Returns the MOFid/MOFkey metadata ('mofid.<key>') of an uploaded CIF file
        '''
        # Tighter than the global upload limit: the pipeline is expensive per byte.
        request.max_content_length = app.config['MOFID_MAX_CONTENT_LENGTH']
        error = jsonify({'error': 'File could not be used to generate MOFid'}), 400
        raw_file = request.files.get('file')
        if not raw_file:
            return error
        reader = CifReader(File(raw_file))
        reader.max_unpacked_size = app.config['MOFID_MAX_CONTENT_LENGTH']
        # check() can accept a .cif that gemmi failed to parse (reader.cif is None)
        if not reader.check() or reader.cif is None:
            return error
        try:
            return jsonify(reader.get_mofid_metadata(
                timeout=effective_mofid_timeout(app.config['MOFID_TIMEOUT']))), 200
        except MofidTimeoutError:
            app.logger.warning('MOFid generation timed out for %s', raw_file.filename)
            return jsonify({'error': 'MOFid generation timed out'}), 504
        except Exception:  # pylint: disable=broad-exception-caught
            app.logger.exception('MOFid generation failed for %s', raw_file.filename)
            return error


    @app.route('/client', methods=['GET'])
    @auth.login_required
    def client():
        '''
        Utility endpoint: Return the client_id iflogged in
        '''
        return make_response(jsonify({'client_id': auth.current_user()}), 200)

    @app.route('/conversions', methods=['POST'])
    @auth.login_required
    def retrieve_conversion():
        '''
        Simple View: upload file, convert to table, search for profile,
        return jcamp based on profiledescription
        '''

        # ft = FunctionTimer()
        client_id = auth.current_user()
        error_msg = 'No file provided.'
        if request.files.get('file'):
            file = File(request.files.get('file'))
            ontology = request.form.get('ontology', None)
            ontology_error = validate_ontology(ontology)
            if ontology_error:
                return jsonify({'error': ontology_error}), 400
            device = request.form.get('device', None)
            device_error = validate_device(device)
            if device_error:
                return jsonify({'error': device_error}), 400
            #marker = ft.start()
            reader = registry.match_reader(file, ontology=ontology, device=device)
            #marker.stop()

            error_msg = 'Your file could not be processed. No Reader available!'

            if reader:
                #marker = ft.start()
                reader.process()
                #marker.stop()
                #marker = ft.start()
                converter = Converter.match_profile(client_id, reader.as_dict)
                #marker.stop()
                #marker = ft.start()
                result = _run_conversion(converter, file)
                #marker.stop()
                #ft.print()
                return result
        return jsonify({'error': error_msg}), 400

    def _run_conversion(converter, file):
        conversion_format = request.form.get('format', 'jcampzip')
        try:
            writer = run_conversion(converter, conversion_format)
        except AssertionError as e:
            return jsonify({'error': 'There was an error while converting your file.'}), 400
        except ValueError as e:
            return jsonify({'error': e.__str__()}), 400

        file_name = Path(file.name).with_suffix(writer.suffix)

        response = Response(writer.write(), mimetype=writer.mimetype)
        response.headers['Content-Disposition'] = f'attachment;filename={file_name}'
        return response

    @app.route('/tables', methods=['POST'])
    @auth.login_required
    def retrieve_table():
        '''
        Step 1 (advanced): upload file and convert to table
        '''
        if request.files.get('file'):
            file = File(request.files.get('file'))
            ontology = request.form.get('ontology', None)
            ontology_error = validate_ontology(ontology)
            if ontology_error:
                return jsonify({'error': ontology_error}), 400
            device = request.form.get('device', None)
            device_error = validate_device(device)
            if device_error:
                return jsonify({'error': device_error}), 400
            reader = registry.match_reader(file, ontology=ontology, device=device)

            if reader:
                reader.process()
                reader.validate()

                # only return the first 10 rows of each table
                for index, table in enumerate(reader.tables):
                    reader.tables[index]['rows'] = table['rows'][:10]

                # as_dict carries attachments as (raw bytes, filename, AttachmentType)
                # tuples, which jsonify cannot serialize. The conversion endpoint needs
                # those raw bytes, so only this preview response gets a JSON-safe form
                # (base64 content + the enum value).
                result = reader.as_dict
                result['attachments'] = [
                    {
                        'filename': filename,
                        'type': file_type.value,
                        'content': base64.b64encode(content).decode('ascii'),
                    }
                    for content, filename, file_type in result['attachments']
                ]

                return jsonify(result), 201
            return jsonify(
                {'error': 'Your file could not be processed.'}), 400
        return jsonify({'error': 'No file provided.'}), 400


def profile_router(app: Flask, auth: HTTPBasicAuth):
    """
    Equips flask app with all necessary entrypoints for managing the converter profiles

    :param app: Flask app
    :param auth: Flask HTTPBasicAuth
    """

    @app.route('/profiles', methods=['GET'])
    @auth.login_required
    def list_profiles():
        client_id = auth.current_user()
        profiles = Profile.list_including_default(client_id)
        return jsonify([profile.as_dict for profile in profiles]), 200

    @app.route('/profiles', methods=['POST'])
    @auth.login_required
    def create_profile():
        client_id = auth.current_user()
        profile_data = json.loads(request.data)
        profile = Profile(profile_data, client_id)
        if profile.clean():
            try:
                Migrations().migrate_profile(profile, True)
            except Exception as e:  # noqa: BLE001 - a migration must never surface as a 500
                profile.errors['Migration'] = 'Profile migration failed.'
                profile.errors['MigrationMsg'] = f'{type(e).__name__}: {e}'
                return jsonify(profile.errors), 400
            try:
                validate_profile(profile.as_dict)
                profile.save()
                return jsonify(profile.as_dict), 201
            except jsonschema.exceptions.ValidationError as e:
                    profile.errors['Validation'] = "Profile is not valid!"
                    profile.errors['Validation Message'] = e.__str__()
        return jsonify(profile.errors), 400

    @app.route('/profiles/<profile_id>', methods=['GET'])
    @auth.login_required
    def retrieve_profile(profile_id):
        client_id = auth.current_user()
        profile = Profile.retrieve(client_id, profile_id)
        if profile:
            return jsonify(profile.as_dict), 200
        abort(404)
        return None

    @app.route('/profiles/<profile_id>', methods=['PUT'])
    @auth.login_required
    def update_profile(profile_id):
        client_id = auth.current_user()
        profile = Profile.retrieve(client_id, profile_id)
        if profile:
            try:
                profile.data = json.loads(request.data)
            except json.decoder.JSONDecodeError:
                return jsonify({'error': 'Bad request'}), 400

            if profile.clean():
                try:
                    Migrations().migrate_profile(profile, add_history=False)
                except Exception as e:  # noqa: BLE001 - a migration must never surface as a 500
                    profile.errors['Migration'] = 'Profile migration failed.'
                    profile.errors['MigrationMsg'] = f'{type(e).__name__}: {e}'
                    return jsonify(profile.errors), 400
                try:
                    validate_profile(profile.as_dict)
                    profile.save()
                    return jsonify(profile.as_dict), 200
                except jsonschema.exceptions.ValidationError as e:
                    profile.errors['Validation'] = "Profile is not valid!"
                    profile.errors['ValidationMsg'] = e.__str__()
            return jsonify(profile.errors), 400
        abort(404)
        return None

    @app.route('/profiles/<profile_id>', methods=['DELETE'])
    @auth.login_required
    def delete_profile(profile_id):
        client_id = auth.current_user()
        profile = Profile.retrieve(client_id, profile_id)
        if profile:
            profile.delete()
            return '', 204
        abort(404)
        return None

    @app.route('/profiles/restore/<profile_id>/<version>', methods=['POST'])
    @auth.login_required
    def restore_profile(profile_id, version):
        hard = str_to_bool(json.loads(request.data).get("hard"))
        client_id = auth.current_user()
        profile = Profile.retrieve(client_id, profile_id)
        if not profile:
            abort(404)
        try:
            profile.restore(version, hard)
        except ValueError as e:
            return jsonify({'error': str(e)}), 404
        except RuntimeError as e:
            return jsonify({'error': str(e)}), 409
        return jsonify(profile.as_dict), 200


def utils_router(app: Flask, auth: HTTPBasicAuth):
    """
    Equips flask app with all necessary entrypoints for getting datasets and options

    :param app: Flask app
    :param auth: Flask HTTPBasicAuth
    """

    @app.route('/datasets', methods=['GET'])
    @auth.login_required
    def list_datasets():
        datasets = Dataset.list()
        return jsonify([dataset.dataset_data for dataset in datasets]), 200

    @app.route('/datasets_units', methods=['GET'])
    @auth.login_required
    def list_datasets_units():
        datasets = Dataset.dataset_units()
        return jsonify(datasets), 200

    @app.route('/options', methods=['GET'])
    @auth.login_required
    def list_options():
        return jsonify(compose_options(app.config['RDF_JSON'])), 200


def setup_flask_routing(app: Flask):
    """
    Equips flask app with all necessary entrypoints

    :param app: Flask app
    """
    if app.config['CORS']:
        CORS(app, expose_headers=['Content-Disposition'])

    error_router(app)
    auth = auth_router(app)
    converting_router(app, auth)
    profile_router(app, auth)
    utils_router(app, auth)
