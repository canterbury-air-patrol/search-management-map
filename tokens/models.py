"""
Models for revocable API token authentication.
"""

import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from assets.models import Asset
from mission.models import Mission
from organization.models import Organization


# Every raw token starts with this marker so secret scanners can recognise a
# leaked token, e.g. in a KML URL copied into a GIS client or a log file.
TOKEN_MARKER = 'smm_'
# Stored and shown to identify a token: the marker plus 8 hex characters.
TOKEN_PREFIX_LENGTH = len(TOKEN_MARKER) + 8

SCOPE_GLOBAL = 'global'
SCOPE_ALL_ORGANIZATIONS = 'all_orgs'
SCOPE_ORGANIZATION = 'org'
SCOPE_ALL_MISSIONS = 'all_missions'
SCOPE_MISSION = 'mission'
SCOPE_ALL_ASSETS = 'all_assets'
SCOPE_ASSET = 'asset'

SCOPE_CHOICES = [
    (SCOPE_GLOBAL, 'Global (all resources)'),
    (SCOPE_ALL_ORGANIZATIONS, 'All organizations'),
    (SCOPE_ORGANIZATION, 'Specific organization'),
    (SCOPE_ALL_MISSIONS, 'All missions'),
    (SCOPE_MISSION, 'Specific mission'),
    (SCOPE_ALL_ASSETS, 'All assets'),
    (SCOPE_ASSET, 'Specific asset'),
]

# Resource fields each scope may set, and those it must set. The collection
# scopes all_missions and all_assets accept an optional organization that
# restricts them to that organization's missions or assets.
SCOPE_RESOURCE_FIELDS = ('organization', 'mission', 'asset')
SCOPE_ALLOWED_RESOURCES = {
    SCOPE_GLOBAL: frozenset(),
    SCOPE_ALL_ORGANIZATIONS: frozenset(),
    SCOPE_ORGANIZATION: frozenset(('organization',)),
    SCOPE_ALL_MISSIONS: frozenset(('organization',)),
    SCOPE_MISSION: frozenset(('mission',)),
    SCOPE_ALL_ASSETS: frozenset(('organization',)),
    SCOPE_ASSET: frozenset(('asset',)),
}
SCOPE_REQUIRED_RESOURCES = {
    SCOPE_ORGANIZATION: frozenset(('organization',)),
    SCOPE_MISSION: frozenset(('mission',)),
    SCOPE_ASSET: frozenset(('asset',)),
}


def _scope_resources_q():
    """
    Return a Q that holds only when the resource fields match scope_type.
    """
    condition = None
    for scope_type, allowed in SCOPE_ALLOWED_RESOURCES.items():
        required = SCOPE_REQUIRED_RESOURCES.get(scope_type, frozenset())
        scope_q = models.Q(scope_type=scope_type)
        for field in SCOPE_RESOURCE_FIELDS:
            if field in required:
                scope_q &= models.Q(**{f'{field}__isnull': False})
            elif field not in allowed:
                scope_q &= models.Q(**{f'{field}__isnull': True})
        condition = scope_q if condition is None else condition | scope_q
    return condition


class APIToken(models.Model):
    """
    Revocable API token stored as a SHA-256 digest.

    Tokens contain 32 cryptographically random bytes. The digest provides
    an indexed lookup key. User-chosen passwords need a slow password hasher.

    scope_type has no default: every token must state its scope. Database
    constraints keep the resource fields consistent with scope_type and
    require write permission for admin permission.

    Deleting a scoped organization, mission or asset deletes its tokens.
    Nulling the reference instead would turn a narrow token into a broad one.
    """
    key = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=TOKEN_PREFIX_LENGTH)
    name = models.CharField(max_length=255)
    description = models.CharField(max_length=500, blank=True, default="")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='api_tokens')
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(null=True, blank=True)
    last_used = models.DateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, editable=False)

    scope_type = models.CharField(max_length=16, choices=SCOPE_CHOICES)
    organization = models.ForeignKey(Organization, null=True, blank=True, on_delete=models.CASCADE)
    mission = models.ForeignKey(Mission, null=True, blank=True, on_delete=models.CASCADE)
    asset = models.ForeignKey(Asset, null=True, blank=True, on_delete=models.CASCADE)

    can_read = models.BooleanField(default=True)
    can_write = models.BooleanField(default=False)
    can_admin = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=_scope_resources_q(),
                name='apitoken_scope_resources_match',
                violation_error_message='The scope resources do not match the scope type.',
            ),
            models.CheckConstraint(
                condition=models.Q(can_admin=False) | models.Q(can_write=True),
                name='apitoken_admin_requires_write',
                violation_error_message='Admin permission requires write permission.',
            ),
        ]

    @classmethod
    def generate(cls):
        """
        Return (raw_token, prefix, hashed_key).

        The raw token is shown once and must not be stored.
        """
        raw = TOKEN_MARKER + secrets.token_hex(32)
        prefix = raw[:TOKEN_PREFIX_LENGTH]
        key = hashlib.sha256(raw.encode()).hexdigest()
        return raw, prefix, key

    @classmethod
    def lookup(cls, raw_token):
        """
        Return the active token matching raw_token, or None.
        """
        if not raw_token or not raw_token.startswith(TOKEN_MARKER):
            return None
        key = hashlib.sha256(raw_token.encode()).hexdigest()
        try:
            token = cls.objects.select_related(
                'owner',
                'organization',
                'mission',
                'asset',
            ).get(key=key, revoked=False, owner__is_active=True, organization__deleted__isnull=True)
        except cls.DoesNotExist:
            return None

        if token.expires and token.expires <= timezone.now():
            return None
        return token

    def __str__(self):
        return f'{self.name} ({self.prefix})'


class TokenCreation(models.Model):
    """Keep a reservation even if the original token is revoked or deleted."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    key_hash = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    token = models.OneToOneField(APIToken, null=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['owner', 'key_hash'], name='unique_token_creation_per_owner'),
        ]


class TokenEvent(models.Model):
    """Historical IDs survive removal of the credential and its account."""

    timestamp = models.DateTimeField(auto_now_add=True)
    token_id = models.PositiveBigIntegerField(db_index=True)
    owner_id = models.PositiveBigIntegerField(db_index=True)
    actor_id = models.PositiveBigIntegerField(null=True)
    action = models.CharField(max_length=24)
    details = models.JSONField(default=dict)

    @classmethod
    def record(cls, token, actor, action, **details):
        """Only pass explicitly selected metadata, never a request or model dump."""
        cls.objects.create(token_id=token.pk, owner_id=token.owner_id, actor_id=actor.pk if actor else None,
                           action=action, details=details)
