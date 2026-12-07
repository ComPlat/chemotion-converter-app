import os
import json
import logging
import re
import shutil
import sys
import threading
import uuid
import mimetypes
from datetime import datetime
from pathlib import Path
import webbrowser

import click
from jsonschema.exceptions import ValidationError
from jinja2 import Template
from werkzeug.datastructures import FileStorage

from converter_app.app import create_app
from converter_app.profile_migration.utils.registration import Migrations
from converter_app import standalone
from converter_app.utils import get_app_root, run_conversion
from converter_app.converters import Converter
from converter_app.models import File
from converter_app.readers import Readers
from converter_app.validation import validate_profile

os.environ["TYPEGUARD_DISABLE"] = "1"


class HideDevServerWarning(logging.Filter):
    """
    Drops werkzeug's "This is a development server" warning: the local GUI is
    meant to run on the development server (bound to 127.0.0.1 only).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return 'This is a development server' not in record.getMessage()


def run_local_gui(admin_only: bool, port: int | None, no_browser: bool):
    """
    Starts the local web GUI (Flask development server bound to 127.0.0.1).

    :param admin_only: True serves only the profile editor (edit-cli-profiles)
    :param port: port given with --port, None = 5000 with fallback to a free port
    :param no_browser: do not open a web browser
    """
    standalone.ensure_cli_profiles(click.echo)

    chosen_port, running = standalone.choose_port(port)
    if running is not None and not admin_only and not running.get('host_mode'):
        # a profile-editor-only instance (edit-cli-profiles) serves no converter GUI
        if port is not None:
            raise click.ClickException(f'Port {port} is used by a ChemConverter profile editor '
                                       f'(edit-cli-profiles). Stop it or choose another port with --port.')
        click.echo(f'A ChemConverter profile editor (edit-cli-profiles) runs on port {chosen_port}.')
        chosen_port, running = standalone.find_free_port(), None
    if running is not None:
        path = '/admin' if admin_only and running.get('host_mode') else '/'
        url = f'http://{standalone.LOCAL_HOST}:{chosen_port}{path}'
        click.echo(f'ChemConverter is already running at {url}')
        if not no_browser:
            webbrowser.open(url)
        return
    if chosen_port is None:
        raise click.ClickException(f'Port {port} is used by another program. Choose another one with --port.')
    if port is None and chosen_port != standalone.DEFAULT_PORT:
        click.echo(f'Port {standalone.DEFAULT_PORT} is in use, using port {chosen_port} instead.')

    app = create_app(True, not admin_only)
    url = f'http://{standalone.LOCAL_HOST}:{chosen_port}/'
    click.echo('=' * 72)
    click.echo(f' ChemConverter {standalone.version_string()}')
    click.echo(f' Open {url} in your web browser.')
    click.echo(f' Profiles: {standalone.cli_profile_dir()}')
    click.echo(f' Log file: {os.environ.get("LOG_FILE", "")}')
    click.echo(' Close this window or press Ctrl+C to stop the converter.')
    click.echo('=' * 72)

    logging.getLogger('werkzeug').addFilter(HideDevServerWarning())
    if not no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=standalone.LOCAL_HOST, port=chosen_port)


def print_version(ctx, _param, value):
    """
    Click callback for --version
    """
    if not value or ctx.resilient_parsing:
        return
    click.echo(standalone.version_text())
    ctx.exit()


# ----------------------------
# Custom Click Types & Validators
# ----------------------------
class ExistingFile(click.Path):
    def convert(self, value, param, ctx):
        path = Path(value)
        if not path.exists():
            raise click.BadParameter(f"{path} does not exist!")
        if path.is_dir():
            raise click.BadParameter(f"{path} is a directory!")
        return path


class ProfileFile(ExistingFile):
    def convert(self, value, param, ctx):
        path = super().convert(value, param, ctx)
        return self.convert_path_to_profile(Path(path))

    @classmethod
    def convert_path_to_profile(cls, path: Path):
        try:
            Migrations().prepare_and_run_migration(path, False)
            content = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, KeyError):
            raise click.BadParameter(f"{path} is not a valid JSON!")
        try:
            validate_profile(content)
        except  ValidationError as e:
            raise click.BadParameter(e.message)
        return path


class CamelCaseName(click.ParamType):
    name = "CamelCaseName"
    regex = re.compile(r'^[A-Za-z]+$')

    def convert(self, value, param, ctx):
        if isinstance(value, list):
            return value
        if not self.regex.match(value):
            raise click.BadParameter(f"{value} is not a valid name! Must be letters only.")
        # Transform to snake-case list like original code
        value = f'{value[0].lower()}{value[1:]}'
        return re.sub(r'([A-Z])', lambda m: f' {m.group(0).lower()}', value).split()


class OutputType(click.Choice):
    def __init__(self):
        super().__init__(["jcampzip", "rdf", "jcamp"])


# ----------------------------
# Main CLI Group
# ----------------------------
port_option = click.option('--port', type=click.IntRange(1, 65535), default=None,
                           help=f'Port of the local web GUI [default: {standalone.DEFAULT_PORT}, '
                                f'or a free port if it is in use]')
no_browser_option = click.option('--no-browser', is_flag=True, help='Do not open a web browser')


@click.group(invoke_without_command=True)
@click.option('--version', is_flag=True, expose_value=False, is_eager=True, callback=print_version,
              help='Show the version and exit.')
@port_option
@no_browser_option
@click.pass_context
def cli(ctx, port, no_browser):
    """Run the Converter in web browser"""
    # GUI options given before a subcommand are fallbacks for edit-cli-profiles
    ctx.ensure_object(dict).update(port=port, no_browser=no_browser)
    if ctx.invoked_subcommand is None:
        run_local_gui(False, port, no_browser)
# ----------------------------
# Main dev Group
# ----------------------------
@click.group()
def dev():
    """Converter App development tools"""
    pass


# ----------------------------
# Edit CLI Profiles
# ----------------------------
@cli.command()
@port_option
@no_browser_option
@click.pass_obj
def edit_cli_profiles(group_options, port, no_browser):
    """Run the profile editor in web browser"""
    group_options = group_options or {}
    run_local_gui(True, port if port is not None else group_options.get('port'),
                  no_browser or bool(group_options.get('no_browser')))


# ----------------------------
# Update public profiles
# ----------------------------
@cli.command()
@click.option('--overwrite', is_flag=True,
              help='Replace local copies of the public profiles (local changes to them are lost) '
                   'and restore deleted ones.')
@click.option('--ref', default=standalone.DEFAULT_PROFILES_REF, show_default=True,
              help='Branch, tag or commit of the profiles repository')
@click.option('--repo', default=standalone.DEFAULT_PROFILES_REPO, show_default=True,
              help='GitHub repository with the public profiles')
def update_profiles(overwrite, ref, repo):
    """Download the latest public profiles (HTTPS, no git needed)"""
    try:
        result = standalone.update_profiles(repo, ref, overwrite, click.echo)
    except Exception as e:  # pylint: disable=broad-exception-caught
        raise click.ClickException(f'Updating the public profiles failed: {type(e).__name__}: {e}')
    click.echo(f'Added: {len(result["added"])}, replaced: {len(result["replaced"])}, '
               f'unchanged: {len(result["skipped"])} -> {standalone.cli_profile_dir()}')


# ----------------------------
# Licenses
# ----------------------------
@cli.command()
@click.option('-o', '--output', type=click.Path(dir_okay=False, writable=True, path_type=Path),
              help='Write the text to this file instead of the terminal')
def licenses(output):
    """Show the license, the source code location and the third-party notices"""
    text = standalone.licenses_text()
    if output:
        output.write_text(text, encoding='utf-8')
        click.echo(f'Written to {output}')
    else:
        click.echo(text)


# ----------------------------
# New Reader
# ----------------------------
@dev.command()
@click.option('-n', '--name', type=CamelCaseName(), prompt=True,
              help='Reader name in CamelCase')
@click.option('-p', '--priority', type=int, prompt=True,
              help='Lower number → higher priority for reader selection')
@click.option('--profile', type=ProfileFile(), help='Optional test profile JSON')
@click.option('-t', '--test-file', type=ExistingFile(), prompt=True,
              help='Test file for development')
def new_reader(name, priority, profile, test_file):
    reader_name_sc = "_".join(name)
    context = {
        "READER_NAME_CC": "".join([x.capitalize() for x in name]),
        "READER_NAME_SC": reader_name_sc,
        "UUID": str(uuid.uuid4()),
        "PRIO": priority,
        "TEST_FILE": f"test_static/test_files/{reader_name_sc}_{test_file.name}"
    }

    template_path = get_app_root() / 'converter_app/readers/helper/READER_TEMPLATE.py.txt'
    test_template_path = get_app_root() / 'converter_app/readers/helper/TEST_TEMPLATE.py.txt'
    target_reader_path = get_app_root() / f'converter_app/readers/{reader_name_sc}_reader.py'
    target_reader_test_path = get_app_root() / f'test_static/test_{reader_name_sc}_reader.py'
    target_reader_test_file_path = get_app_root() / context["TEST_FILE"]

    os.makedirs(target_reader_test_file_path.parent, exist_ok=True)
    shutil.copy(test_file, target_reader_test_file_path)

    for src, dst in [(template_path, target_reader_path), (test_template_path, target_reader_test_path)]:
        with open(src, 'r', encoding='utf-8') as f:
            template = Template(f.read())
        with open(dst, 'w+', encoding='utf-8') as f:
            f.write(template.render(**context))


# ----------------------------
# Convert Command
# ----------------------------
@cli.command()
@click.option('-i', '--input-file', type=ExistingFile(), required=True,
              help='File to convert')
@click.option('-o', '--output', type=OutputType(), required=True,
              help='Output type')
def convert(input_file, output):
    """Convert a File -> Output will be in the same directory as the input file!"""
    standalone.ensure_cli_profiles(lambda msg: click.echo(msg, err=True))

    with open(input_file, 'rb') as f:
        content_type, _ = mimetypes.guess_type(input_file.name)
        content_type = content_type or "application/octet-stream"
        content_length = os.fstat(f.fileno()).st_size
        fs = FileStorage(stream=f, filename=input_file.name, content_type=content_type,
                         content_length=content_length, )
        file = File(fs)
        reader = Readers.instance().match_reader(file)
        if not reader:
            raise click.ClickException(f"No reader available for {input_file}")
        reader.process()
        converter = Converter.match_profile('cli', reader.as_dict)
        writer = run_conversion(converter, output)
    output_file = str(input_file) + writer.suffix
    with open(output_file, 'wb+') as out_f:
        out_f.write(writer.write())
    click.echo(f"Conversion complete: {output_file}")


# ----------------------------
# Migrate Command
# ----------------------------
@cli.command()
@click.option('-f', '--force', is_flag=True, help="Apply all migrations")
@click.option('--profile', type=ProfileFile(), help='Optional test profile JSON')
def migrate(force, profile):
    if profile is not None and force:
        pf = Path(profile)
        Migrations().prepare_and_run_migration(pf, force)
    else:
        profile_dir = create_app().config['PROFILES_DIR']
        click.echo(f'Migrating all profiles in {profile_dir}')
        Migrations().run_migration(profile_dir, force)
    click.echo("Migration complete!")


# ----------------------------
# New Migration
# ----------------------------
@dev.command()
def new_migration():
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    context = {
        'LAST_IDENTIFIER': Migrations().last,
        'IDENTIFIER': timestamp,
    }

    template_path = get_app_root() / 'converter_app/profile_migration/utils/MIGRATION_TEMPLATE.py.txt'
    target_path = get_app_root() / f'converter_app/profile_migration/{timestamp}_migration.py'

    with open(template_path, 'r', encoding='utf-8') as f:
        template = Template(f.read())

    with open(target_path, 'w+', encoding='utf-8') as f:
        f.write(template.render(**context))

    click.echo(f"Migration created: {target_path}")


# ----------------------------
# Entry Point
# ----------------------------
if __name__ == "__main__":
    if not getattr(sys, 'frozen', False):
        cli.add_command(dev)
    cli()
