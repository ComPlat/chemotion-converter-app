import uuid

from converter_app.profile_migration import ProfileMigration


class ProfileMigrationScript(ProfileMigration):
    """
    Assigns a stable #<hex> id to every identifier that lacks one.
    Composed identifiers reference other identifiers by id; without ids
    those identifiers are invisible to the composed-identifier resolver.
    """

    def up(self, profile: dict):
        for identifier in profile.get('identifiers', []):
            if not identifier.get('id'):
                identifier['id'] = '#' + uuid.uuid4().hex[:8]

    def to_be_applied_after_migration(self) -> str:
        return '20260513094819'

    @property
    def identifier(self) -> str:
        return '20261216000000'
