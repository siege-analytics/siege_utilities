"""Database connection configuration with validation by connection type."""

from ipaddress import IPv6Address
import re
from typing import Self
from urllib.parse import quote_plus

from pydantic import (
    BaseModel, ConfigDict, Field, SecretStr, ValidationError, ValidationInfo,
    field_validator, model_validator,
)

__all__ = ["DatabaseConnection"]

_UNSET = object()
# Connection types that require server settings (host, port, credentials). The
# other types (sqlite, duckdb) are file connections with no server identity.
_SERVER_TYPES = ('postgresql', 'mysql')


class DatabaseConnection(BaseModel):
    """Validated settings for existing server and file database connections."""

    model_config = ConfigDict(
        hide_input_in_errors=True,
        json_schema_serialization_mode="json",
        validate_assignment=True,
        extra="forbid"
    )

    name: str = Field(
        min_length=1,
        max_length=50,
        pattern=r'^[a-zA-Z0-9_-]+$',
        description="Connection name (alphanumeric, underscore, hyphen only)"
    )
    connection_type: str = Field(
        pattern=r'^(postgresql|mysql|sqlite|duckdb)$',
        description="Database type"
    )
    host: str = Field(
        default="",
        max_length=255,
        description="Database host (required for server connections)"
    )
    port: int = Field(
        default=0,
        ge=0,
        le=65535,
        description="Database port (1-65535 for servers, 0 allowed for files)"
    )
    database: str = Field(
        min_length=1,
        description="Database name or filesystem path for sqlite and duckdb"
    )
    username: str = Field(
        default="",
        max_length=50,
        description="Database username (required for server connections)"
    )
    password: SecretStr = Field(
        default_factory=lambda: SecretStr(""),
        json_schema_extra={"sensitive": True},
        description="Stored database password (required for server connections)"
    )
    ssl_enabled: bool = Field(
        default=True,
        description="Enable SSL connection"
    )
    connection_timeout: int = Field(
        json_schema_extra={"sensitive": False},
        default=30,
        ge=1,
        le=300,
        description="Connection timeout in seconds"
    )
    max_connections: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum number of connections"
    )

    # Server requirements are enforced as per-field validators so a rejection
    # reports against the offending field, and its error input is only that
    # field's value. A model-level validator captures the whole input mapping
    # (including the stored password) in ValidationError.errors()/.json(), even
    # with hide_input_in_errors — so field-level checks keep the password out of
    # error output (#1911). Each reads the already-validated connection_type
    # from ValidationInfo.data; the thin model validator below re-checks the
    # same requirements after assignment, where single-field validators do not
    # re-run (for example reassigning connection_type).

    @field_validator('host')
    @classmethod
    def validate_host(cls, v: str, info: ValidationInfo) -> str:
        """Allow empty file hosts, hostnames, and bare or bracketed IPv6.

        A server connection must name a non-empty host.
        """
        if not v:
            if info.data.get('connection_type') in _SERVER_TYPES:
                raise ValueError('Server host must not be empty')
            return v
        if v.lower() in ('localhost', '127.0.0.1', '::1'):
            return v.lower()
        if ':' in v or '[' in v or ']' in v:
            address = v[1:-1] if v.startswith('[') and v.endswith(']') else v
            try:
                IPv6Address(address)
            except ValueError:
                raise ValueError('Invalid IPv6 host format') from None
            return v
        if not re.fullmatch(r'[a-zA-Z0-9.-]+', v):
            raise ValueError(
                'Invalid host format - expected a hostname or IP address'
            )
        return v

    @field_validator('port')
    @classmethod
    def validate_port(cls, v: int, info: ValidationInfo) -> int:
        """A server connection requires a port of at least 1."""
        if info.data.get('connection_type') in _SERVER_TYPES and v < 1:
            raise ValueError('Server port must be greater than or equal to 1')
        return v

    @field_validator('username')
    @classmethod
    def validate_username(cls, v: str, info: ValidationInfo) -> str:
        """A server connection requires a non-empty username."""
        if info.data.get('connection_type') in _SERVER_TYPES and not v:
            raise ValueError('String should have at least 1 character for server username')
        return v

    @field_validator('password')
    @classmethod
    def validate_password(cls, v: SecretStr, info: ValidationInfo) -> SecretStr:
        """A server connection requires a non-empty stored password.

        There is no strength policy (#1490); only emptiness is rejected.
        """
        if info.data.get('connection_type') in _SERVER_TYPES and not v.get_secret_value():
            raise ValueError('Server password must not be empty')
        return v

    @field_validator('database')
    @classmethod
    def validate_database(cls, v: str, info: ValidationInfo) -> str:
        """A server database name is bounded and well-formed."""
        if info.data.get('connection_type') in _SERVER_TYPES:
            if len(v) > 50:
                raise ValueError('Server database name must have at most 50 characters')
            if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]*', v):
                raise ValueError(
                    'Database name must start with a letter and contain only '
                    'alphanumeric characters, underscores, and hyphens'
                )
        return v

    @model_validator(mode='after')
    def validate_connection_requirements(self) -> Self:
        """Re-check server requirements after construction and assignment.

        The per-field validators above enforce these on construction (a failed
        field short-circuits before this runs, so the whole-input error never
        reaches error output). This re-check catches assignment paths — such as
        reassigning ``connection_type`` — where single-field validators keyed on
        ``connection_type`` do not re-run. It imposes no stored-password policy.
        """
        if self.connection_type not in _SERVER_TYPES:
            return self

        if not self.host:
            raise ValueError('Server host must not be empty')
        if self.port < 1:
            raise ValueError('Server port must be greater than or equal to 1')
        if not self.username:
            raise ValueError('String should have at least 1 character for server username')
        if not self.password.get_secret_value():
            raise ValueError('Server password must not be empty')
        if len(self.database) > 50:
            raise ValueError('Server database name must have at most 50 characters')
        if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]*', self.database):
            raise ValueError(
                'Database name must start with a letter and contain only '
                'alphanumeric characters, underscores, and hyphens'
            )
        return self

    def __setattr__(self, name: str, value) -> None:
        """Assign with validation; a rejected assignment leaves the object unchanged.

        With ``validate_assignment``, pydantic installs the new value before the
        ``mode='after'`` connection check runs, so a value that check rejects
        would otherwise stay on the object after the ValidationError.
        """
        if name not in type(self).model_fields:
            super().__setattr__(name, value)
            return

        previous = self.__dict__.get(name, _UNSET)
        fields_set = set(self.__pydantic_fields_set__)
        try:
            super().__setattr__(name, value)
        except ValidationError:
            if previous is _UNSET:
                self.__dict__.pop(name, None)
            else:
                self.__dict__[name] = previous
            self.__pydantic_fields_set__.clear()
            self.__pydantic_fields_set__.update(fields_set)
            raise

    def get_connection_string(self) -> str:
        """Generate connection string for the database."""
        user = quote_plus(self.username)
        pw = quote_plus(self.password.get_secret_value())
        host = self.host
        if ':' in host and not host.startswith('['):
            host = f'[{host}]'
        if self.connection_type == 'postgresql':
            ssl_mode = '?sslmode=require' if self.ssl_enabled else ''
            return f"postgresql://{user}:{pw}@{host}:{self.port}/{self.database}{ssl_mode}"
        elif self.connection_type == 'mysql':
            ssl_mode = '?ssl=true' if self.ssl_enabled else ''
            return f"mysql://{user}:{pw}@{host}:{self.port}/{self.database}{ssl_mode}"
        elif self.connection_type == 'sqlite':
            return f"sqlite:///{self.database}"
        elif self.connection_type == 'duckdb':
            return f"duckdb:///{self.database}"
        else:
            raise ValueError(f"Unsupported connection type: {self.connection_type}")
