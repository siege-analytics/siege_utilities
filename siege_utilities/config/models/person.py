"""
Base Person model with comprehensive validation and credential management.
"""

from pydantic import SecretStr, SecretBytes, BaseModel, Field, field_validator, ConfigDict
from typing import List, Optional, Dict, Any, Union
from collections import deque
from datetime import datetime
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType
import re

import yaml

from siege_utilities.files.secure_write import secure_write_text

from siege_utilities.core._http import redact_url_secrets

from .credential import Credential, OnePasswordCredential
from .google_account import GoogleAccount
from .oauth_integration import OAuthIntegration
from .database_connection import DatabaseConnection
from ._sensitivity import SECRET_FIELD_NAME, field_has_sensitive_name

__all__ = ["Person"]


class Person(BaseModel):
    """
    Base person/actor model with common capabilities.
    
    Provides the foundation for all person types (User, Client, Collaborator)
    with shared credential management, relationships, and common fields.
    """
    
    model_config = ConfigDict()
    
    # Core Identity
    person_id: str = Field(
        min_length=1,
        max_length=50,
        pattern=r'^[a-zA-Z0-9_-]+$',
        description="Unique person identifier"
    )
    name: str = Field(
        min_length=1,
        max_length=100,
        description="Full name"
    )
    email: str = Field(
        description="Primary email address"
    )
    
    # Contact Information
    phone: Optional[str] = Field(
        default=None,
        max_length=20,
        description="Phone number"
    )
    address: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Physical address"
    )
    website: Optional[str] = Field(
        default=None,
        description="Website URL"
    )
    linkedin: Optional[str] = Field(
        default=None,
        description="LinkedIn profile URL"
    )
    
    # Credentials & Access
    credentials: List[Credential] = Field(
        json_schema_extra={"sensitive": False},
        default_factory=list,
        description="List of credentials for this person"
    )
    oauth_integrations: List[OAuthIntegration] = Field(
        default_factory=list,
        description="OAuth integrations for this person"
    )
    database_connections: List[DatabaseConnection] = Field(
        default_factory=list,
        description="Database connections for this person"
    )
    onepassword_credentials: List[OnePasswordCredential] = Field(
        json_schema_extra={"sensitive": False},
        default_factory=list,
        description="1Password credential references"
    )
    google_accounts: List[GoogleAccount] = Field(
        default_factory=list,
        description="Google accounts for this person"
    )

    # Organizational Relationships
    organizations: List[str] = Field(
        default_factory=list,
        description="List of organization IDs this person belongs to"
    )
    primary_organization: Optional[str] = Field(
        default=None,
        description="Primary organization ID"
    )
    collaborations: List[str] = Field(
        default_factory=list,
        description="List of collaboration IDs this person participates in"
    )
    
    # Metadata
    created_date: datetime = Field(
        default_factory=datetime.now,
        description="Person creation date"
    )
    last_updated: datetime = Field(
        default_factory=datetime.now,
        description="Last update date"
    )
    status: str = Field(
        default="active",
        pattern=r'^(active|inactive|suspended|archived)$',
        description="Person status"
    )
    notes: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Additional notes about this person"
    )
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v):
        """Validate email format."""
        if not re.match(r'^[^@]+@[^@]+\.[^@]+$', v.strip()):
            raise ValueError('Invalid email format')
        return v.strip()
    
    @field_validator('phone')
    @classmethod
    def validate_phone(cls, v):
        """Validate phone number format."""
        if v and len(v.strip()) > 0:
            digits = ''.join(filter(str.isdigit, v))
            if len(digits) < 10 or len(digits) > 15:
                raise ValueError('Phone number must have 10-15 digits')
        return v.strip() if v else None
    
    @field_validator('website')
    @classmethod
    def validate_website(cls, v):
        """Validate website URL format."""
        if v and len(v.strip()) > 0:
            if not re.match(r'^https?://[^\s/$.?#].[^\s]*$', v.strip()):
                raise ValueError('Invalid website URL format')
        return v.strip() if v else None
    
    @field_validator('linkedin')
    @classmethod
    def validate_linkedin(cls, v):
        """Validate LinkedIn URL format."""
        if v and len(v.strip()) > 0:
            # Accept both personal profiles (/in/) and company pages (/company/)
            if not re.match(r'^https?://(www\.)?linkedin\.com/(in|company)/[a-zA-Z0-9-]+/?$', v.strip()):
                raise ValueError('Invalid LinkedIn URL format - must be a LinkedIn profile or company page')
        return v.strip() if v else None
    
    @field_validator('organizations')
    @classmethod
    def validate_organizations(cls, v):
        """Validate organizations list."""
        if v:
            # Check for duplicates
            if len(v) != len(set(v)):
                raise ValueError('Organizations must be unique')
        return v
    
    @field_validator('collaborations')
    @classmethod
    def validate_collaborations(cls, v):
        """Validate collaborations list."""
        if v:
            # Check for duplicates
            if len(v) != len(set(v)):
                raise ValueError('Collaborations must be unique')
        return v
    
    # Credential Management Methods
    def add_credential(self, credential: Credential) -> None:
        """Add a credential to this person."""
        # Check for name conflicts
        if any(cred.name == credential.name for cred in self.credentials):
            raise ValueError(f'Credential "{credential.name}" already exists')
        
        self.credentials.append(credential)
        self.last_updated = datetime.now()
    
    def remove_credential(self, credential_name: str) -> bool:
        """Remove a credential by name."""
        for i, cred in enumerate(self.credentials):
            if cred.name == credential_name:
                del self.credentials[i]
                self.last_updated = datetime.now()
                return True
        return False
    
    def get_credential(self, credential_name: str) -> Optional[Credential]:
        """Get a credential by name."""
        for cred in self.credentials:
            if cred.name == credential_name:
                return cred
        return None
    
    def get_credentials_for_service(self, service: str) -> List[Credential]:
        """Get all credentials for a specific service."""
        return [cred for cred in self.credentials if cred.service == service]
    
    def get_valid_credentials(self) -> List[Credential]:
        """Get all valid (active and not expired) credentials."""
        return [cred for cred in self.credentials if cred.is_valid()]
    
    # OAuth Integration Methods
    def add_oauth_integration(self, integration: OAuthIntegration) -> None:
        """Add an OAuth integration to this person."""
        # Check for name conflicts
        if any(integration.name == oauth.name for oauth in self.oauth_integrations):
            raise ValueError(f'OAuth integration "{integration.name}" already exists')
        
        self.oauth_integrations.append(integration)
        self.last_updated = datetime.now()
    
    def remove_oauth_integration(self, integration_name: str) -> bool:
        """Remove an OAuth integration by name."""
        for i, oauth in enumerate(self.oauth_integrations):
            if oauth.name == integration_name:
                del self.oauth_integrations[i]
                self.last_updated = datetime.now()
                return True
        return False
    
    def get_oauth_integration(self, integration_name: str) -> Optional[OAuthIntegration]:
        """Get an OAuth integration by name."""
        for oauth in self.oauth_integrations:
            if oauth.name == integration_name:
                return oauth
        return None
    
    def get_valid_oauth_integrations(self) -> List[OAuthIntegration]:
        """Get all valid OAuth integrations."""
        return [oauth for oauth in self.oauth_integrations if oauth.is_valid()]
    
    # Database Connection Methods
    def add_database_connection(self, connection: DatabaseConnection) -> None:
        """Add a database connection to this person."""
        # Check for name conflicts
        if any(conn.name == connection.name for conn in self.database_connections):
            raise ValueError(f'Database connection "{connection.name}" already exists')
        
        self.database_connections.append(connection)
        self.last_updated = datetime.now()
    
    def remove_database_connection(self, connection_name: str) -> bool:
        """Remove a database connection by name."""
        for i, conn in enumerate(self.database_connections):
            if conn.name == connection_name:
                del self.database_connections[i]
                self.last_updated = datetime.now()
                return True
        return False
    
    def get_database_connection(self, connection_name: str) -> Optional[DatabaseConnection]:
        """Get a database connection by name."""
        for conn in self.database_connections:
            if conn.name == connection_name:
                return conn
        return None
    
    # 1Password Integration Methods
    def add_onepassword_credential(self, credential: OnePasswordCredential) -> None:
        """Add a 1Password credential reference to this person."""
        # Check for conflicts
        if any(cred.credential_name == credential.credential_name and 
               cred.vault_id == credential.vault_id for cred in self.onepassword_credentials):
            raise ValueError(f'1Password credential "{credential.credential_name}" already exists in vault {credential.vault_id}')
        
        self.onepassword_credentials.append(credential)
        self.last_updated = datetime.now()
    
    def remove_onepassword_credential(self, credential_name: str, vault_id: str) -> bool:
        """Remove a 1Password credential reference."""
        for i, cred in enumerate(self.onepassword_credentials):
            if cred.credential_name == credential_name and cred.vault_id == vault_id:
                del self.onepassword_credentials[i]
                self.last_updated = datetime.now()
                return True
        return False
    
    def get_onepassword_credentials_for_service(self, service: str) -> List[OnePasswordCredential]:
        """Get all 1Password credentials for a specific service."""
        return [cred for cred in self.onepassword_credentials if cred.service == service]
    
    # Google Account Management Methods
    def add_google_account(self, account: GoogleAccount) -> None:
        """Add a Google account to this person."""
        if any(a.google_account_id == account.google_account_id for a in self.google_accounts):
            raise ValueError(f'Google account "{account.google_account_id}" already exists')
        # Enforce single default
        if account.is_default:
            for a in self.google_accounts:
                a.is_default = False
        self.google_accounts.append(account)
        # Ensure we always have a default if any account exists.
        if not any(a.is_default for a in self.google_accounts):
            self.google_accounts[0].is_default = True
        self.last_updated = datetime.now()

    def remove_google_account(self, google_account_id: str) -> bool:
        """Remove a Google account by ID."""
        for i, a in enumerate(self.google_accounts):
            if a.google_account_id == google_account_id:
                removed_default = a.is_default
                del self.google_accounts[i]
                if removed_default and self.google_accounts:
                    # Promote first remaining account as default.
                    self.google_accounts[0].is_default = True
                self.last_updated = datetime.now()
                return True
        return False

    def get_google_account(self, google_account_id: str) -> Optional[GoogleAccount]:
        """Get a Google account by ID."""
        for a in self.google_accounts:
            if a.google_account_id == google_account_id:
                return a
        return None

    def get_google_account_by_email(self, email: str) -> Optional[GoogleAccount]:
        """Get a Google account by email address."""
        for a in self.google_accounts:
            if a.email == email:
                return a
        return None

    def get_default_google_account(self) -> Optional[GoogleAccount]:
        """Get the default Google account."""
        for a in self.google_accounts:
            if a.is_default:
                return a
        return None

    def set_default_google_account(self, google_account_id: str) -> None:
        """Set a Google account as the default."""
        found = False
        for a in self.google_accounts:
            if a.google_account_id == google_account_id:
                a.is_default = True
                found = True
            else:
                a.is_default = False
        if not found:
            raise ValueError(f'Google account "{google_account_id}" not found')
        self.last_updated = datetime.now()

    def list_google_accounts(self, active_only: bool = False) -> List[GoogleAccount]:
        """List Google accounts, optionally filtering to active only."""
        if active_only:
            return [a for a in self.google_accounts if a.is_active()]
        return list(self.google_accounts)

    # Organization Management Methods
    def add_organization(self, org_id: str) -> None:
        """Add an organization to this person."""
        if org_id not in self.organizations:
            self.organizations.append(org_id)
            self.last_updated = datetime.now()
    
    def remove_organization(self, org_id: str) -> None:
        """Remove an organization from this person."""
        if org_id in self.organizations:
            self.organizations.remove(org_id)
            if self.primary_organization == org_id:
                self.primary_organization = None
            self.last_updated = datetime.now()
    
    def set_primary_organization(self, org_id: str) -> None:
        """Set the primary organization for this person."""
        if org_id not in self.organizations:
            self.organizations.append(org_id)
        self.primary_organization = org_id
        self.last_updated = datetime.now()
    
    # Collaboration Management Methods
    def add_collaboration(self, collab_id: str) -> None:
        """Add a collaboration to this person."""
        if collab_id not in self.collaborations:
            self.collaborations.append(collab_id)
            self.last_updated = datetime.now()
    
    def remove_collaboration(self, collab_id: str) -> None:
        """Remove a collaboration from this person."""
        if collab_id in self.collaborations:
            self.collaborations.remove(collab_id)
            self.last_updated = datetime.now()
    
    # Utility Methods
    def get_summary(self) -> Dict[str, Any]:
        """Get person summary information."""
        return {
            'person_id': self.person_id,
            'name': self.name,
            'email': self.email,
            'status': self.status,
            'organizations': len(self.organizations),
            'primary_organization': self.primary_organization,
            'collaborations': len(self.collaborations),
            'credentials': len(self.credentials),
            'valid_credentials': len(self.get_valid_credentials()),
            'oauth_integrations': len(self.oauth_integrations),
            'valid_oauth_integrations': len(self.get_valid_oauth_integrations()),
            'database_connections': len(self.database_connections),
            'onepassword_credentials': len(self.onepassword_credentials),
            'google_accounts': len(self.google_accounts),
            'active_google_accounts': len(self.list_google_accounts(active_only=True)),
            'created_date': self.created_date.isoformat(),
            'last_updated': self.last_updated.isoformat()
        }
    
    def is_active(self) -> bool:
        """Check if person is active."""
        return self.status == "active"
    
    def has_organization(self, org_id: str) -> bool:
        """Check if person belongs to an organization."""
        return org_id in self.organizations
    
    def has_collaboration(self, collab_id: str) -> bool:
        """Check if person participates in a collaboration."""
        return collab_id in self.collaborations
    
    # 1Password Credential Management Methods
    def get_onepassword_credential(self, credential_name: str) -> Optional[OnePasswordCredential]:
        """Get a 1Password credential by name."""
        for cred in self.onepassword_credentials:
            if cred.credential_name == credential_name:
                return cred
        return None
    
    def get_onepassword_credentials_for_service(self, service: str) -> List[OnePasswordCredential]:
        """Get all 1Password credentials for a specific service."""
        return [cred for cred in self.onepassword_credentials if cred.service == service]
    
    def get_onepassword_credentials_for_vault(self, vault_id: str) -> List[OnePasswordCredential]:
        """Get all 1Password credentials for a specific vault."""
        return [cred for cred in self.onepassword_credentials if cred.vault_id == vault_id]
    
    def has_onepassword_credential(self, credential_name: str) -> bool:
        """Check if person has a specific 1Password credential."""
        return any(cred.credential_name == credential_name for cred in self.onepassword_credentials)
    
    def has_onepassword_credentials_for_service(self, service: str) -> bool:
        """Check if person has 1Password credentials for a specific service."""
        return any(cred.service == service for cred in self.onepassword_credentials)
    
    def get_onepassword_services(self) -> List[str]:
        """Get list of services that have 1Password credentials."""
        services = set(cred.service for cred in self.onepassword_credentials)
        return sorted(list(services))
    
    def get_onepassword_vaults(self) -> List[str]:
        """Get list of 1Password vaults used by this person."""
        vaults = set(cred.vault_id for cred in self.onepassword_credentials)
        return sorted(list(vaults))
    
    def get_credential_coverage(self) -> Dict[str, Dict[str, Any]]:
        """Get comprehensive credential coverage analysis."""
        coverage = {
            'direct_credentials': {
                'total': len(self.credentials),
                'valid': len(self.get_valid_credentials()),
                'services': list(set(cred.service for cred in self.credentials)),
                'types': list(set(cred.credential_type for cred in self.credentials))
            },
            'oauth_integrations': {
                'total': len(self.oauth_integrations),
                'valid': len(self.get_valid_oauth_integrations()),
                'providers': list(set(oauth.provider for oauth in self.oauth_integrations)),
                'services': list(set(oauth.service for oauth in self.oauth_integrations))
            },
            'onepassword_credentials': {
                'total': len(self.onepassword_credentials),
                'services': self.get_onepassword_services(),
                'vaults': self.get_onepassword_vaults(),
                'auto_sync_enabled': len([cred for cred in self.onepassword_credentials if cred.auto_sync])
            },
            'database_connections': {
                'total': len(self.database_connections),
                'types': list(set(conn.connection_type for conn in self.database_connections)),
                'hosts': list(set(conn.host for conn in self.database_connections))
            },
            'google_accounts': {
                'total': len(self.google_accounts),
                'active': len(self.list_google_accounts(active_only=True)),
                'types': list(set(a.account_type.value for a in self.google_accounts)),
                'has_default': self.get_default_google_account() is not None,
            }
        }
        
        # Calculate coverage overlap
        all_services = set()
        all_services.update(coverage['direct_credentials']['services'])
        all_services.update(coverage['oauth_integrations']['services'])
        all_services.update(coverage['onepassword_credentials']['services'])
        
        coverage['summary'] = {
            'total_services': len(all_services),
            'services_with_direct_creds': len(coverage['direct_credentials']['services']),
            'services_with_oauth': len(coverage['oauth_integrations']['services']),
            'services_with_1password': len(coverage['onepassword_credentials']['services']),
            'services_with_multiple_types': len([
                service for service in all_services 
                if sum([
                    service in coverage['direct_credentials']['services'],
                    service in coverage['oauth_integrations']['services'],
                    service in coverage['onepassword_credentials']['services']
                ]) > 1
            ])
        }
        
        return coverage
    
    def get_security_recommendations(self) -> List[str]:
        """Get security recommendations based on credential analysis."""
        recommendations = []
        
        # Check for expired credentials
        expired_creds = [cred for cred in self.credentials if cred.status == "expired"]
        if expired_creds:
            recommendations.append(f"Remove {len(expired_creds)} expired credentials")
        
        # Check for weak passwords
        weak_passwords = [
            cred for cred in self.credentials
            if cred.credential_type == "username_password"
            and cred.password is not None
            and len(cred.password.get_secret_value()) < 12
        ]
        if weak_passwords:
            recommendations.append(f"Strengthen {len(weak_passwords)} weak passwords")
        
        # Check for missing 1Password coverage
        direct_services = set(cred.service for cred in self.credentials)
        onepassword_services = set(cred.service for cred in self.onepassword_credentials)
        uncovered_services = direct_services - onepassword_services
        if uncovered_services:
            recommendations.append(f"Consider moving {len(uncovered_services)} services to 1Password: {', '.join(sorted(uncovered_services))}")
        
        # Check for auto-sync disabled
        manual_sync_creds = [cred for cred in self.onepassword_credentials if not cred.auto_sync]
        if manual_sync_creds:
            recommendations.append(f"Enable auto-sync for {len(manual_sync_creds)} 1Password credentials")
        
        # Check for OAuth tokens needing refresh
        oauth_needing_refresh = [oauth for oauth in self.oauth_integrations if oauth.needs_refresh()]
        if oauth_needing_refresh:
            recommendations.append(f"Refresh {len(oauth_needing_refresh)} OAuth tokens")
        
        return recommendations
    
    # YAML Serialization Methods
    def to_dict(self, exclude_sensitive: bool = False) -> dict:
        """Convert to dictionary, optionally stripping sensitive credential data."""
        data = _strip_sensitive_fields(self) if exclude_sensitive else self.model_dump()
        return _convert_to_yaml_safe(data)

    def to_yaml(self, path: Optional[Path] = None, exclude_sensitive: bool = False) -> str:
        """Serialize to YAML string, optionally writing to a file."""
        data = self.to_dict(exclude_sensitive=exclude_sensitive)
        yaml_str = yaml.safe_dump(data, default_flow_style=False, sort_keys=False)
        if path is not None:
            path = Path(path)
            secure_write_text(path, yaml_str)
        return yaml_str

    @classmethod
    def from_yaml(cls, yaml_str_or_path: Union[str, Path]) -> 'Person':
        """Deserialize from a YAML string or file path.

        Raises
        ------
        ValueError
            If the document contains redacted placeholders. Use an
            unredacted export to restore credentials.
        """
        source = yaml_str_or_path
        if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source and Path(source).exists()):
            source = Path(source).read_text()
        data = yaml.safe_load(source)
        _reject_redacted_values(data)
        return cls(**data)

    model_config = {
        "json_schema_serialization_mode": "json",
        "validate_assignment": True,
        "hide_input_in_errors": True,
        "extra": "forbid"
    }


def _convert_to_yaml_safe(obj: Any) -> Any:
    """Recursively convert Python objects to YAML-safe types."""
    if isinstance(obj, SecretStr):
        return obj.get_secret_value()
    if isinstance(obj, dict):
        return {k: _convert_to_yaml_safe(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [_convert_to_yaml_safe(item) for item in obj]
    elif is_dataclass(obj) and not isinstance(obj, type):
        return {field.name: _convert_to_yaml_safe(getattr(obj, field.name))
                for field in fields(obj)}
    elif isinstance(obj, Path):
        return str(obj)
    elif isinstance(obj, datetime):
        return obj.isoformat()
    elif isinstance(obj, Enum):
        return obj.value
    elif hasattr(obj, '__dict__') and not isinstance(obj, type):
        return _convert_to_yaml_safe(vars(obj))
    else:
        return obj


_REDACTED = '***REDACTED***'


# Sized builtin types whose genuinely empty value carries no secret and is
# preserved in a sensitive position (matching develop's empty-value behaviour).
# Dispatch is by class IDENTITY (``exact is cls``), never ``in`` membership or
# ``==``, so a hostile metaclass cannot forge a match and emptiness is decided by
# ``len`` on the real builtin rather than an attacker-controlled ``__eq__``.
_SIZED_EMPTY_TYPES = (str, bytes, list, dict, tuple, set, frozenset)

# Reference empty/zero forms by exact type. This is DATA ONLY: it is never used
# for the redaction decision (which dispatches by class identity plus ``len``),
# so no attacker-influenced ``in`` membership or ``==`` touches it. It documents
# the preserved forms and lets tests confirm the redactor returns the input's own
# empty object rather than a shared sentinel.
_EMPTY_SENTINELS = {
    str: '', bytes: b'', list: [], dict: {}, tuple: (),
    set: set(), frozenset: frozenset(), int: 0, float: 0.0, bool: False,
}


def _redact_sensitive_value(value: Any) -> Any:
    """Redact a value whose field or key is classified sensitive.

    Fail-closed allowlist decided purely by class IDENTITY (``type(v) is cls``),
    with no hashing, no ``in`` membership, and no ``==`` against anything an
    attacker can influence. ``None`` stays ``None``. Otherwise a value is
    preserved only when:

    * its exact type is a sized builtin (``str``, ``bytes``, ``list``, ``dict``,
      ``tuple``, ``set``, ``frozenset``) and it is empty by ``len``; or
    * its exact type is ``bool``/``int``/``float`` and it is that type's zero
      (``False``, ``0``, ``0.0``; ``-0.0`` is preserved, ``NaN``/``inf`` are
      redacted); or
    * it is exactly ``SecretStr`` or ``SecretBytes`` AND its raw payload is
      exactly ``str``/``bytes`` with ``len`` 0 -- an empty Pydantic secret, which
      carries no secret and which the model defaults rely on for a working
      export -> import round-trip.

    Everything else is redacted: any non-empty value, any custom object, any
    metaclass-forged type, and any SUBCLASS of ``str``/``bytes``/``SecretStr``/
    ``SecretBytes`` -- even one whose ``__eq__`` lies or that unwraps to empty --
    because identity dispatch never matches a subclass and the raw secret
    payload's type is checked exactly. A sensitive position therefore cannot
    export a wrapped or custom-object credential as plaintext.
    """
    if value is None:
        return None
    exact = type(value)
    if any(exact is cls for cls in _SIZED_EMPTY_TYPES):
        return value if len(value) == 0 else _REDACTED
    if exact is bool:
        return value if value is False else _REDACTED
    if exact is int:
        return value if value == 0 else _REDACTED
    if exact is float:
        # 0.0 and -0.0 are preserved; NaN and inf compare unequal to 0.0.
        return value if value == 0.0 else _REDACTED
    if exact is SecretStr or exact is SecretBytes:
        raw = value.get_secret_value()
        expected = bytes if exact is SecretBytes else str
        if type(raw) is expected and len(raw) == 0:
            # A SecretStr / SecretBytes instance has a writable ``__dict__``, so
            # an exact empty secret can still smuggle an extra attribute (e.g. a
            # ``client_secret``) that a downstream attribute-walking conversion
            # would expose. If the instance carries anything beyond its own
            # ``_secret_value``, return a fresh clean wrapper; a genuinely clean
            # empty is returned unchanged (preserving the same-object contract
            # for an untouched empty secret) (#2056).
            if set(vars(value)) - {"_secret_value"}:
                return SecretBytes(b"") if exact is SecretBytes else SecretStr("")
            return value
        return _REDACTED
    return _REDACTED
_URL_PASSWORD = re.compile(r'([a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:?#@]*:)[^\s/?#]*(@)')


def _sensitive_name(name: Any) -> bool:
    """Classify metadata keys without changing their output representation.

    #2011 item 2: a key's *subclass* is not trusted at face value. A ``bytes``
    subclass could override ``decode`` to return a benign string and hide a
    secret-naming key, so bytes are decoded through the base ``bytes.decode`` /
    ``bytearray.decode`` method, not the instance's (possibly overridden) one.
    Only EXACT numeric / ``None`` types are treated as unable to name a
    credential; an ``int`` subclass (or any other unexpected key type) fails
    closed and is classified sensitive.
    """
    if isinstance(name, (bytes, bytearray)):
        decoder = bytes.decode if isinstance(name, bytes) else bytearray.decode
        try:
            text = decoder(name, 'utf-8')
        except UnicodeDecodeError:
            return True
        return SECRET_FIELD_NAME.search(text) is not None
    if isinstance(name, str):
        return SECRET_FIELD_NAME.search(name) is not None
    # Only exact numeric/null keys cannot name credentials. A subclass of int
    # (e.g. an IntEnum) or any other unexpected key type fails closed.
    if type(name) in (int, float, bool, type(None)):
        return False
    return True


def _strip_sensitive_fields(data: Any) -> Any:
    """Walk live model fields before serialization so subclass markers survive.

    A field's ``json_schema_extra['sensitive']`` declares its policy. True
    redacts the entire value; False explicitly permits a non-secret field.
    Unmarked secret-like names and aliases fail closed. Metadata keys also
    fail closed for unknown types or bytes that cannot be decoded as UTF-8.
    Secrets with innocuous names (e.g. ``pin`` or ``material``) are covered
    only by an explicit ``sensitive`` marker, not by the name floor.
    Empty values remain empty, and public containers are still traversed.
    URL userinfo passwords and secret query/fragment parameters are redacted
    in string values regardless of the field name. Secrets inside JSON-encoded
    strings are NOT redacted by name: store them in dict fields or explicitly
    marked sensitive fields.
    """
    if isinstance(data, BaseModel):
        result = {}
        for name, field in type(data).model_fields.items():
            if field.exclude:
                continue
            value = getattr(data, name)
            extra = field.json_schema_extra
            policy = extra.get('sensitive') if isinstance(extra, dict) else None
            sensitive = policy is True or (policy is not False and field_has_sensitive_name(name, field))
            # A sensitive field is redacted via _redact_sensitive_value (a
            # fail-closed allowlist that, by exact class identity, preserves only
            # a genuinely empty builtin or an exact empty SecretStr/SecretBytes
            # and redacts the whole value otherwise); a non-sensitive value is
            # recursed, including falsey ones.
            result[name] = _redact_sensitive_value(value) if sensitive else _strip_sensitive_fields(value)
        # Computed fields are part of the public serialized output (model_dump
        # emits them) but live in model_computed_fields, not model_fields, so
        # iterating model_fields alone silently dropped them. Include them here,
        # applying the same sensitivity policy (explicit marker, else the
        # secret-name floor on the field name and its alias).
        for name, info in type(data).model_computed_fields.items():
            value = getattr(data, name)
            extra = info.json_schema_extra
            policy = extra.get('sensitive') if isinstance(extra, dict) else None
            alias = getattr(info, 'alias', None)
            names = [name] + ([alias] if isinstance(alias, str) else [])
            name_floor = any(SECRET_FIELD_NAME.search(n) is not None for n in names)
            sensitive = policy is True or (policy is not False and name_floor)
            result[name] = _redact_sensitive_value(value) if sensitive else _strip_sensitive_fields(value)
        if data.model_extra is not None:
            result.update(_strip_sensitive_fields(data.model_extra))
        return result
    if is_dataclass(data) and not isinstance(data, type):
        # A Pydantic dataclass carries each field's marker and alias in
        # __pydantic_fields__ (FieldInfo), but dataclasses.fields() exposes only
        # the Python attribute name. Flattening to a plain {attr: value} dict and
        # classifying by attr name alone dropped the sensitive marker and the
        # alias, so a credential-aliased field with an innocuous attr name (and a
        # field explicitly marked sensitive on an innocuous name) leaked verbatim
        # (#2011 item 1). Classify each field with the same marker/name-floor/
        # alias rules as the BaseModel branch; plain dataclasses have no alias or
        # marker, so they fall back to the key-name floor (unchanged behaviour).
        pyd_fields = getattr(type(data), '__pydantic_fields__', {})
        result = {}
        for field in fields(data):
            value = getattr(data, field.name)
            info = pyd_fields.get(field.name)
            if info is not None:
                extra = info.json_schema_extra
                policy = extra.get('sensitive') if isinstance(extra, dict) else None
                sensitive = policy is True or (
                    policy is not False
                    and field_has_sensitive_name(field.name, info)
                )
            else:
                sensitive = _sensitive_name(field.name)
            result[field.name] = (
                _redact_sensitive_value(value) if sensitive
                else _strip_sensitive_fields(value)
            )
        return result
    if isinstance(data, (dict, MappingProxyType)):
        # MappingProxyType (a read-only dict view) is not a dict subclass, so it
        # was not traversed and leaked its values verbatim (#2011 item 3).
        return {
            # A sensitive mapping key redacts its value via _redact_sensitive_value
            # (fail-closed allowlist by exact class identity: only a genuinely
            # empty builtin or an exact empty SecretStr/SecretBytes is kept); a
            # non-sensitive key recurses, including falsey values.
            name: _redact_sensitive_value(value) if _sensitive_name(name)
            else _strip_sensitive_fields(value)
            for name, value in data.items()
        }
    if isinstance(data, (list, tuple, set, frozenset, deque)):
        # set/frozenset/deque were not traversed and leaked contained secret
        # strings verbatim (#2011 item 3). They serialize to a list like
        # list/tuple; order of an unordered container is not meaningful.
        return [_strip_sensitive_fields(item) for item in data]
    if isinstance(data, str):
        data = _URL_PASSWORD.sub(lambda match: match[1] + _REDACTED + match[2], data)
        return redact_url_secrets(data, replacement=_REDACTED)
    if hasattr(data, '__dict__') and not isinstance(data, type):
        return _strip_sensitive_fields(vars(data))
    slots = _slot_items(data)
    if slots is not None:
        # A __slots__ object has no __dict__, so it fell through and leaked its
        # attributes verbatim (#2011 item 3). Traverse its slot attributes with
        # the same key-sensitivity rules as a mapping.
        return _strip_sensitive_fields(slots)
    return data


def _slot_items(data: Any):
    """Attribute dict of a slots-only instance, or None if not applicable.

    Returns ``None`` for a class/type, an instance that also has a ``__dict__``
    (handled by the ``vars`` branch), a serialization leaf that
    ``_convert_to_yaml_safe`` handles by value (``Path``/``datetime``/``Enum``
    and Pydantic secret wrappers -- all slotted, and exploding them would break
    the export round-trip), or any object without ``__slots__``. Slot names are
    collected across the MRO; unset slots are skipped.
    """
    if isinstance(data, type) or hasattr(data, '__dict__'):
        return None
    if isinstance(data, (Path, datetime, Enum, SecretStr, SecretBytes)):
        return None
    names: list[str] = []
    for klass in type(data).__mro__:
        slot_spec = klass.__dict__.get('__slots__')
        if slot_spec is None:
            continue
        if isinstance(slot_spec, str):
            slot_spec = (slot_spec,)
        names.extend(slot_spec)
    if not names:
        return None
    return {name: getattr(data, name) for name in names
            if name != '__weakref__' and hasattr(data, name)}


def _reject_redacted_values(data: Any) -> None:
    """Reject placeholders anywhere in an import before constructing models."""
    if isinstance(data, str) and _REDACTED in data:
        raise ValueError(
            'Cannot import redacted values (***REDACTED***); use an unredacted export.'
        )
    if isinstance(data, dict):
        for value in data.values():
            _reject_redacted_values(value)
    elif isinstance(data, (list, tuple)):
        for value in data:
            _reject_redacted_values(value)
