"""
Centralized Credential Management for siege_utilities

This module provides secure credential storage and retrieval using multiple backends:
- 1Password CLI integration
- Environment variables
- Apple Keychain (macOS)
- Interactive prompts (fallback)

Default resolution order: environment variables, 1Password, service-scoped
local files, Apple Keychain, then interactive prompts. Callers may override
backend_priority. Files must name the service (for example postgres/password.txt
or postgres_password.txt); unscoped password.txt, credentials.json, and
client_secret_*.json files are not searched outside a service directory.
Keychain supports only the password field; other fields skip it.
1Password retrieval errors stop resolution, including exit code 1: no
documented exit-code distinction establishes that an item is merely absent.
1Password reads and writes target the exact item title or ID; stores refuse
legacy title variations rather than writing an item the reader cannot find.

Supports all analytics services (Google Analytics, Facebook Business, etc.)
and database connections with a unified interface.
"""

import subprocess
import json
import os
import tempfile
from contextlib import contextmanager
from collections.abc import Iterator
from typing import Dict, Any, Optional, List, Union, Tuple
from pathlib import Path

from siege_utilities.exceptions import SiegeConfigError

# Import logging functions
import logging
import re

from siege_utilities.files.secure_write import secure_write_text

_logger = logging.getLogger(__name__)

__all__ = [
    'GA_OAUTH_ITEM_TITLE',
    'GA_SERVICE_ACCOUNT_ITEM_TITLE',
    'CredentialManager',
    'CredentialNotFoundError',
    'create_temporary_service_account_file',
    'credential_status',
    'get_credential',
    'get_ga_credentials',
    'get_ga_service_account_credentials',
    'get_google_oauth_document_from_1password',
    'get_google_oauth_from_1password',
    'get_google_service_account_from_1password',
    'store_credential',
    'store_ga_credentials_from_file',
    'store_ga_service_account_from_file',
]

# 1Password reads and writes target the exact item title. A store helper and
# its matching getter MUST use the same title, or the round-trip silently
# fails: the item is created but the getter looks under a different name,
# raises CredentialNotFoundError, and (for stores that gate file deletion on
# a read-back) invites duplicate creates on retry (#1525). These constants are
# the single source of truth for the Google Analytics item titles.
GA_OAUTH_ITEM_TITLE = "Google Analytics API"
GA_SERVICE_ACCOUNT_ITEM_TITLE = "Google Analytics Service Account"

try:
    from ..core.logging import log_info, log_warning, log_error
except ImportError:
    # Fallback if core logging not available
    def log_info(message): _logger.info(message)
    def log_warning(message): _logger.warning(message)
    def log_error(message): _logger.error(message)


# Redact patterns that look like secrets from log lines. The CLIs we
# call (`op`, `security`, gcloud-style stderr) usually print field
# names rather than secret values, but any error path can echo back
# tokens — better to be paranoid for the small cost of a regex pass.
#
# Two branches:
#   1. Pure-hex runs of 32+ chars EXCEPT exactly 40 chars (Git SHA-1).
#      Many real API tokens are hex; we previously redacted them
#      unconditionally, which lost legitimate commit IDs in error
#      messages. Carving out the exact SHA-1 length keeps those
#      readable without weakening token redaction.
#   2. Mixed-class runs of 32+ chars: at least one non-hex letter
#      (``g-z`` / ``G-Z``) or base64/JWT delimiter (``_-+/=``). Catches
#      JWTs, base64-encoded secrets, GitHub PATs, etc.
# The key=value rule still catches anything quoted after token=/secret=/etc.
_REDACT_PATTERNS = [
    re.compile(
        r"\b(?:"
        r"(?![A-Fa-f0-9]{40}\b)[A-Fa-f0-9]{32,}"
        r"|"
        r"(?=[A-Za-z0-9_\-+/=]{32,}\b)"
        r"[A-Za-z0-9_\-+/=]*[g-zG-Z_\-+/=]"
        r"[A-Za-z0-9_\-+/=]*"
        r")\b"
    ),
    re.compile(r"(?i)(token|secret|password|api[_-]?key|auth)[\"\':=\s]+[^\s\"\']+"),
]


def _validate_cli_value(value: str, name: str) -> None:
    """Reject option-like values without exposing credential contents."""
    if value.startswith('-'):
        raise ValueError(f"{name} must not start with '-'")


class CredentialNotFoundError(LookupError):
    """Raised by ``get_credential`` when no configured backend yields a value.

    Distinct from backend transport / auth errors, which propagate directly
    from the per-backend helpers (``_get_from_1password`` etc.). This error
    means: every available backend was consulted, each said "I don't have
    this credential," and there's nothing left to try. Callers that want
    to treat absence as a soft condition should catch this explicitly --
    do NOT swallow the broader ``LookupError`` / ``Exception``, since that
    masks the per-backend transport errors the helpers raise.

    Carries the per-backend attempt log on ``attempts`` so callers can
    surface actionable diagnostics ("1Password skipped: CLI not installed;
    keychain: no entry; env: no matching variable").
    """

    def __init__(self, service: str, field: str,
                 attempts: List[Tuple[str, str]]):
        self.service = service
        self.field = field
        self.attempts = list(attempts)
        if attempts:
            lines = "\n".join(f"  - {b}: {o}" for b, o in attempts)
        else:
            lines = "  (no backends configured)"
        super().__init__(
            f"Could not retrieve {field!r} for {service!r} from any backend.\n"
            f"Backends tried:\n{lines}"
        )


def _redact(text: str, *, max_len: int = 300) -> str:
    """Redact likely-secret substrings and clamp length for logging."""
    if not text:
        return ""
    s = str(text)
    for p in _REDACT_PATTERNS:
        s = p.sub("[REDACTED]", s)
    if len(s) > max_len:
        s = s[:max_len] + "...[truncated]"
    return s


def _safe_error(error: Exception) -> str:
    """Describe failures without command vectors or potentially secret output."""
    if isinstance(error, subprocess.TimeoutExpired):
        return "TimeoutExpired (command and output omitted)"
    if isinstance(error, subprocess.CalledProcessError):
        return f"CalledProcessError (exit code {error.returncode})"
    return _redact(type(error).__name__)


def _op_edit_refusal_reason(item: Dict[str, Any]) -> Optional[str]:
    """Fail closed when CLI JSON cannot establish safe template replacement."""
    category = item.get('category')
    if not isinstance(category, str):
        return "missing or unsupported category; cannot establish passkey safety"
    if category == 'LOGIN':
        return ("LOGIN items can contain passkeys, but op 2.34.0 item get JSON "
                "and --fields expose no reliable passkey-absence signal; "
                "JSON template edits can delete passkeys")
    if category in ('SSH_KEY', 'DOCUMENT'):
        return "SSH key or document material cannot be safely round-tripped by this JSON edit path"
    # Unknown/new categories may carry material the CLI omits, including passkeys.
    if category not in {
        'API_CREDENTIAL', 'BANK_ACCOUNT', 'CREDIT_CARD', 'CRYPTO_WALLET',
        'DATABASE', 'DRIVER_LICENSE', 'EMAIL_ACCOUNT', 'IDENTITY',
        'MEDICAL_RECORD', 'MEMBERSHIP', 'OUTDOOR_LICENSE', 'PASSPORT',
        'PASSWORD', 'REWARD_PROGRAM', 'SECURE_NOTE', 'SERVER',
        'SOCIAL_SECURITY_NUMBER', 'SOFTWARE_LICENSE', 'WIRELESS_ROUTER',
    }:
        return "missing or unsupported category; cannot establish passkey safety"
    if item.get('files'):
        return "document/file attachments are not fully represented in item JSON"
    if item.get('passkey') or item.get('passkeys'):
        return "passkey material is not supported by JSON templates"
    fields = item.get('fields')
    if not isinstance(fields, list) or any(not isinstance(entry, dict) for entry in fields):
        return "invalid item fields; cannot establish safe JSON replacement"
    for entry in fields:
        if entry.get('type') in ('PASSKEY', 'SSHKEY', 'OTP', 'TOTP', 'FILE', 'DOCUMENT'):
            return ("passkey, SSH key, document, or OTP/TOTP field present; "
                    "this edit path does not guarantee its JSON round-trip")
    if not isinstance(item.get('id'), str) or not item['id']:
        return "missing item ID; cannot safely target the inspected item"
    return None


#: Environment opt-out. When set to a truthy value, the external secret-store
#: backends (1Password and the macOS keychain) are never probed or looked up,
#: everywhere — including through the module-level helpers that build a default
#: manager. The test suite sets it by default (see tests/conftest.py).
DISABLE_EXTERNAL_BACKENDS_ENV = "SIEGE_UTILITIES_DISABLE_EXTERNAL_SECRET_BACKENDS"

_EXTERNAL_BACKENDS = ("1password", "keychain")


def _external_backends_disabled() -> bool:
    """True when the external-backend opt-out env var is set to a truthy value."""
    return os.environ.get(DISABLE_EXTERNAL_BACKENDS_ENV, "").strip().lower() in (
        "1", "true", "yes", "on",
    )


class _LazyBackendAvailability(dict):
    """A backend-availability map that probes external backends lazily.

    ``files``/``env``/``prompt`` are always available and stored eagerly.
    ``1password``/``keychain`` are probed the first time they are read (not at
    construction), and the result is cached. Explicitly assigning a value
    (``mgr.available_backends['1password'] = True`` or ``.update(...)``) records
    it directly and suppresses probing for that key, so callers and tests can
    still force a backend on or off.
    """

    def __init__(self, manager: "CredentialManager"):
        super().__init__(files=True, env=True, prompt=True)
        self._manager = manager

    def _resolve(self, key):
        if key in _EXTERNAL_BACKENDS and not dict.__contains__(self, key):
            dict.__setitem__(self, key, self._manager._probe_backend(key))

    def __getitem__(self, key):
        self._resolve(key)
        return dict.__getitem__(self, key)

    def __contains__(self, key):
        self._resolve(key)
        return dict.__contains__(self, key)

    def get(self, key, default=None):
        self._resolve(key)
        return dict.get(self, key, default)


class CredentialManager:
    """
    Unified credential management system with fallback hierarchy.

    Default fallback priority:
    1. Environment variables (for existing workflows)
    2. 1Password CLI (secure storage)
    3. Service-scoped local files (JSON, tokens, etc.)
    4. Apple Keychain (macOS only)
    5. Interactive prompts (fallback)
    """

    def __init__(self,
                 backend_priority: List[str] = None,
                 default_vault: str = "Private",
                 default_account: Optional[str] = None,
                 credential_paths: List[Union[str, Path]] = None,
                 detect_backends: bool = True,
                 include_default_paths: bool = True,
                 create_default_paths: bool = True):
        """
        Initialize credential manager.

        Args:
            backend_priority: List of backends in priority order
                            ['env', '1password', 'files', 'keychain', 'prompt']
            default_vault: Default 1Password vault to use
            default_account: Default 1Password account shorthand or UUID
            credential_paths: Additional paths to search for credential files.
            detect_backends: When False, the external secret-manager backends
                (1Password, Keychain) are treated as unavailable and never
                probed. When True (default) they are detected lazily — the
                first time that backend's availability is read or it is actually
                consulted for a credential — never during construction. The
                SIEGE_UTILITIES_DISABLE_EXTERNAL_SECRET_BACKENDS env var forces
                them off regardless.
            include_default_paths: When False, do not add the current working
                directory or home credential directories to the file search path.
            create_default_paths: When False, do not create credential
                directories during construction.
        """
        self.backend_priority = backend_priority or ['env', '1password', 'files', 'keychain', 'prompt']
        self.default_vault = default_vault
        self.default_account = default_account
        self.credential_paths = self._setup_credential_paths(
            credential_paths,
            include_default_paths=include_default_paths,
            create_default_paths=create_default_paths,
        )
        # External backends (1Password, keychain) are detected lazily on first
        # access, not here — constructing a manager must run no subprocess.
        self._detect_backends = detect_backends
        self.available_backends = _LazyBackendAvailability(self)

        log_info(
            "Credential manager initialized; external backend detection is "
            f"{'disabled' if not detect_backends else 'lazy'}"
        )
        log_info(f"Credential search paths: {self.credential_paths}")

    def _probe_backend(self, name: str) -> bool:
        """Probe a single external backend's availability (may run a CLI).

        Honours the ``detect_backends`` flag and the environment opt-out; both
        short-circuit to ``False`` without running any subprocess.
        """
        if not self._detect_backends or _external_backends_disabled():
            return False
        if name == "1password":
            return self._check_1password_available()
        if name == "keychain":
            return self._check_keychain_available()
        return False

    def _setup_credential_paths(
        self,
        additional_paths: Optional[List[Union[str, Path]]],
        *,
        include_default_paths: bool = True,
        create_default_paths: bool = True,
    ) -> List[Path]:
        """Setup credential file search paths."""
        paths = []

        if include_default_paths:
            # Current working directory credentials folder
            paths.append(Path.cwd() / "credentials")

            # User's siege utilities credentials directory
            home_creds = Path.home() / ".siege_utilities" / "credentials"
            paths.append(home_creds)

            # Ensure directories exist only when caller allows construction
            # side effects. Notebooks/CI can disable this for offline demos.
            if create_default_paths:
                for path in paths:
                    path.mkdir(parents=True, exist_ok=True)

        # Add user-configured paths. An explicit [] means exactly no extra paths.
        if additional_paths:
            for path in additional_paths:
                paths.append(Path(path))

        return paths

    def _detect_available_backends(self, *, detect_external: bool = True) -> Dict[str, bool]:
        """Detect which credential backends are available."""
        backends = {
            'files': True,  # Always available
            'env': True,  # Always available
            'prompt': True,  # Always available
            '1password': False,
            'keychain': False,
        }
        if detect_external and not _external_backends_disabled():
            backends['1password'] = self._check_1password_available()
            backends['keychain'] = self._check_keychain_available()

        available = [k for k, v in backends.items() if v]
        log_info(f"Available credential backends: {available}")
        return backends

    def _check_1password_available(self) -> bool:
        """Check if 1Password CLI is available and authenticated."""
        try:
            result = subprocess.run(['op', 'account', 'list'],
                                  capture_output=True, text=True,
                                  timeout=5)
            return result.returncode == 0
        except FileNotFoundError:
            return False
        except subprocess.TimeoutExpired:
            log_warning("1Password availability probe timed out after 5 seconds; backend unavailable")
            return False
        except (OSError, subprocess.SubprocessError) as exc:
            # A probe that errors means the backend is not usable right now;
            # treat it as unavailable rather than letting the error escape the
            # (now lazy) detection path. Log the type only, never the output.
            log_warning(f"1Password availability probe failed ({type(exc).__name__}); backend unavailable")
            return False

    def _check_keychain_available(self) -> bool:
        """Check if Apple Keychain is available (macOS only)."""
        if os.name != 'posix' or not os.path.exists('/usr/bin/security'):
            return False
        try:
            result = subprocess.run(['security', 'list-keychains'],
                                  capture_output=True, text=True,
                                  timeout=5)
            return result.returncode == 0
        except FileNotFoundError:
            return False
        except subprocess.TimeoutExpired:
            log_warning("Keychain availability probe timed out after 5 seconds; backend unavailable")
            return False
        except (OSError, subprocess.SubprocessError) as exc:
            # A probe that errors means the backend is not usable right now;
            # treat it as unavailable rather than letting the error escape the
            # (now lazy) detection path. Log the type only, never the output.
            log_warning(f"Keychain availability probe failed ({type(exc).__name__}); backend unavailable")
            return False

    def _build_op_flags(self, vault: Optional[str] = None,
                        account: Optional[str] = None) -> List[str]:
        """Build common op CLI flags for vault and account targeting.

        Args:
            vault: Vault override. Falls back to self.default_vault if None.
            account: Account override. Falls back to self.default_account if None.

        Returns:
            List of CLI flag strings to append to op commands.
        """
        flags = []
        effective_vault = vault or self.default_vault
        effective_account = account or self.default_account

        if effective_vault:
            flags.append(f'--vault={effective_vault}')
        if effective_account:
            flags.append(f'--account={effective_account}')

        return flags

    def get_credential(self, service: str, username: str, field: str = "password",
                      search_paths: Optional[List[Path]] = None,
                      vault: Optional[str] = None,
                      account: Optional[str] = None) -> str:
        """
        Retrieve credential using configured backend priority.

        Args:
            service: Service name (e.g., 'google-analytics', 'postgres')
            username: Username or identifier
            field: Field to retrieve ('password', 'client_id', 'client_secret', etc.)
            search_paths: Additional paths to search for credential files
            vault: 1Password vault override (falls back to default_vault)
            account: 1Password account override (falls back to default_account)

        Returns:
            Credential value as a string.

        Raises:
            ValueError: If a CLI backend receives a service or username
                starting with '-'.
            CredentialNotFoundError: when every configured + available backend
                was consulted and none had the credential. The error's
                ``attempts`` list names each backend and its outcome
                ("skipped" / "no credential" / unknown-backend), so callers
                can surface a precise diagnostic instead of guessing.
            Exception: backend-specific transport / auth / permission errors
                (including every nonzero 1Password retrieval exit) propagate
                directly from the per-backend helpers without being
                wrapped. See SU-1 in CLAUDE.md.
        """
        # Backend helpers return None for "this backend does not have the
        # credential" and raise for transport / auth / permission failures.
        # An earlier version caught all exceptions here and continued to
        # the next backend, which silently fell through from 1Password to
        # keychain to prompt on transient errors -- causing the operator
        # to be prompted for credentials 1Password actually has.
        #
        # The aggregate previously also `return None` on total miss,
        # giving the caller no way to distinguish "credential not
        # configured" from "every backend silently said no." Per SU-1
        # ("errors are not data") that endstate now raises with a
        # per-backend attempt log.
        attempts: List[Tuple[str, str]] = []
        for backend in self.backend_priority:
            if not self.available_backends.get(backend, False):
                attempts.append((backend, "skipped: backend not available"))
                continue

            if backend == 'files':
                value = self._get_from_files(service, username, field, search_paths)
            elif backend == 'env':
                value = self._get_from_env(service, username, field)
            elif backend == '1password':
                value = self._get_from_1password(service, field, vault=vault, account=account)
            elif backend == 'keychain':
                value = self._get_from_keychain(service, username, field)
            elif backend == 'prompt':
                value = self._get_from_prompt(service, username, field)
            else:
                attempts.append((backend, "skipped: unknown backend"))
                continue

            if value:
                log_info(f"Retrieved {field} for {service} from {backend}")
                return value
            attempts.append((backend, "no credential found"))

        log_warning(f"Could not retrieve {field} for {service} from any backend")
        raise CredentialNotFoundError(service, field, attempts)

    def _get_from_files(self, service: str, username: str, field: str,
                       additional_paths: Optional[List[Path]] = None) -> Optional[str]:
        """Get credential from local files."""
        search_paths = self.credential_paths.copy()
        if additional_paths:
            search_paths.extend(additional_paths)

        # Every candidate belongs to the requested service.
        patterns = [
            f"{service}/{field}.txt",
            f"{service}/{field}.json",
            f"{service}/credentials.json",
            f"{service}/client_secret.json",
            f"{service}_{field}.txt",
            f"{service}_{field}.json",
            f"{service}_credentials.json",
            f"{service}.json",
            f"client_secret_{service}.json",  # Google-style, exact service
        ]

        for path in search_paths:
            if not path.exists():
                continue

            for pattern in patterns:
                file_path = path / pattern
                if file_path.exists():
                    value = self._extract_from_file(file_path, service, field)
                    if value:
                        return value

        return None

    def _extract_from_file(self, file_path: Path, service: str, field: str) -> Optional[str]:
        """Extract credential from a specific file."""
        try:
            if file_path.suffix.lower() == '.json':
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                # Handle different JSON structures
                if 'installed' in data:  # Google OAuth format
                    return data['installed'].get(field)
                elif field in data:  # Direct field access
                    return data[field]
                elif service in data:  # Service-specific section
                    service_data = data[service]
                    if isinstance(service_data, dict):
                        return service_data.get(field)
                    else:
                        return service_data if field == 'password' else None
                else:
                    # Try to find field in nested structure
                    return self._find_field_in_dict(data, field)

            else:  # Plain text file
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    return content if content else None

        except KeyError:
            # Field not present in the file's structure -- legitimate "not found".
            return None
        except (OSError, json.JSONDecodeError) as e:
            raise SiegeConfigError(
                f"Failed to read credential file {file_path}: {e}"
            ) from e

    def _find_field_in_dict(self, data: Dict[str, Any], field: str) -> Optional[str]:
        """Recursively search for field in nested dictionary."""
        if isinstance(data, dict):
            if field in data:
                return str(data[field])
            for value in data.values():
                if isinstance(value, dict):
                    result = self._find_field_in_dict(value, field)
                    if result:
                        return result
        return None

    def _get_from_env(self, service: str, username: str, field: str) -> Optional[str]:
        """Get credential from environment variables."""
        # Try multiple environment variable patterns
        patterns = [
            f"{service.upper()}_{field.upper()}",
            f"{service.upper()}_{username.upper()}_{field.upper()}",
            f"{field.upper()}_{service.upper()}",
        ]

        for pattern in patterns:
            value = os.getenv(pattern.replace('-', '_'))
            if value:
                return value
        return None

    def _get_from_1password(self, service: str, field: str,
                            vault: Optional[str] = None,
                            account: Optional[str] = None) -> str:
        """Get credential from 1Password.

        Return the requested field on success. Every nonzero exit raises:
        exit code 1 also covers server errors, so it cannot establish an
        item miss. No error text or exit-code map reliably distinguishes
        absence here. Callers must supply the exact item title or ID;
        failed lookups do not try name variations or another backend.

        Args:
            service: Item title or identifier in 1Password
            field: Field name to retrieve
            vault: Vault override (falls back to default_vault)
            account: Account override (falls back to default_account)
        """
        _validate_cli_value(service, 'service')
        op_flags = self._build_op_flags(vault=vault, account=account)
        cmd = ['op', 'item', 'get', service, f'--field={field}', '--reveal'] + op_flags
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0:
            return result.stdout.strip()
        raise RuntimeError(
            f"1Password CLI (`op item get {service} --field={field}`) "
            f"exited with code {result.returncode}: "
            f"{_redact(result.stderr or result.stdout, max_len=200)!r}. "
            f"Resolve the 1Password CLI state before falling back "
            f"to other backends."
        )

    def _get_from_keychain(self, service: str, username: str,
                           field: str = "password") -> Optional[str]:
        """Get credential from Apple Keychain.

        Only the password field uses the item's password. Other fields
        return None without querying Keychain. Returns None when the keychain
        doesn't contain the credential (exit code 44 = item not found). Raises on
        transport / permission errors so the caller doesn't silently
        fall through to the next backend.
        """
        if field != 'password':
            return None
        _validate_cli_value(service, 'service')
        _validate_cli_value(username, 'username')
        result = subprocess.run([
            'security', 'find-generic-password',
            '-s', service,
            '-a', username,
            '-w'
        ], capture_output=True, text=True, timeout=60)

        if result.returncode == 0:
            return result.stdout.strip()
        if result.returncode == 44:
            return None
        raise RuntimeError(
            f"Keychain lookup for {service}/{username} failed with "
            f"exit code {result.returncode}: "
            f"{(result.stderr or result.stdout)[:200]!r}"
        )

    def _get_from_prompt(self, service: str, username: str, field: str) -> Optional[str]:
        """Get credential via interactive prompt."""
        # Only prompt in interactive shells
        if not (os.isatty(0) and os.isatty(1)):
            return None

        try:
            import getpass
            prompt = f"Enter {field} for {service} ({username}): "

            if field.lower() in {'client_id', 'client_email', 'project_id', 'username'}:
                return input(prompt)
            return getpass.getpass(prompt)

        except KeyboardInterrupt:
            # User deliberately cancelled — propagate so the caller does
            # not silently fall through to a less-trusted backend.
            raise
        except EOFError as e:
            raise SiegeConfigError(
                f"Interactive credential prompt for {service}/{field} "
                f"received EOF — stdin may not be connected"
            ) from e

    def store_credential(self, service: str, username: str, value: str,
                        field: str = "password", backend: str = "1password",
                        vault: Optional[str] = None,
                        account: Optional[str] = None) -> bool:
        """
        Store credential in specified backend.

        Args:
            service: Service name
            username: Username or identifier
            value: Credential value
            field: Field name
            backend: Backend to use ('1password', 'keychain', 'env')
            vault: 1Password vault override (falls back to default_vault)
            account: 1Password account override (falls back to default_account)

        Returns:
            True if successful, False otherwise

        Raises:
            SiegeConfigError: An existing 1Password item cannot be safely
                replaced as JSON, or its updated value cannot be verified.
                Also raised when only a legacy title variation exists;
                supply the exact item title or ID instead.
                See ``_store_in_1password`` for the supported edit scope.
            ValueError: If a CLI service/field name or Keychain username
                starts with '-', or Keychain is asked to store a field
                other than password.
        """
        if backend == '1password' and self.available_backends.get('1password'):
            return self._store_in_1password(service, username, value, field,
                                            vault=vault, account=account)
        elif backend == 'keychain' and self.available_backends.get('keychain'):
            return self._store_in_keychain(service, username, value, field)
        elif backend == 'env':
            return self._store_in_env(service, username, value, field)
        else:
            log_error(f"Backend '{backend}' not available")
            return False

    def _store_in_1password(self, service: str, username: str, value: str, field: str,
                            vault: Optional[str] = None,
                            account: Optional[str] = None) -> bool:
        """Store a credential using JSON on stdin, never secret argv values.

        For edits, fetch the complete item JSON and change only the target
        field's value (or append a concealed field when absent). op 2.34.0
        documents ``op item edit ITEM`` with piped JSON, without ``-`` or
        ``--template``. Read the field back before reporting success.

        JSON templates overwrite passkeys. Neither item JSON nor --fields
        provides a documented, reliable passkey-absence signal, so ALL LOGIN
        edits are refused, including password-only Logins. Missing/unknown
        categories are also refused. SSH_KEY/DOCUMENT categories, attachments,
        and passkey/SSHKEY/OTP/TOTP/file fields are conservatively refused:
        this path does not guarantee their round-trip, even though CLI
        templates support OTP values. Use the 1Password app for these edits.
        New items use API_CREDENTIAL so subsequent rotations remain editable.
        A read-back check cannot detect data omitted by item JSON.

        Resolve only the exact service title or ID, as retrieval does. Before
        creating an item, refuse legacy title variations found in the same
        vault/account; callers must supply their exact title or ID explicitly.

        Raises SiegeConfigError on unsafe edits or failed persistence checks.
        CLI/JSON errors return False with a diagnostic that omits secrets.
        """
        _validate_cli_value(service, 'service')
        _validate_cli_value(field, 'field')
        try:
            op_flags = self._build_op_flags(vault=vault, account=account)

            # Determine existence from the item, not a possibly empty/missing
            # password. Never resolve an alternate title that reads cannot find.
            item = None
            current = subprocess.run(
                ['op', 'item', 'get', service, '--format=json'] + op_flags,
                capture_output=True, text=True, timeout=60,
            )
            if current.returncode == 1:
                # `op item get` exits 1 for a genuine miss, but ALSO for an
                # ambiguous exact title (more than one match) or a transient/
                # server error -- the CLI gives no reliable signal to tell these
                # apart. The structured listing does: an item with this exact
                # title means the lookup should have succeeded, so the exit 1 was
                # ambiguity or a transient failure, NOT an absence. Creating then
                # would duplicate the item, so refuse. Metadata is used only to
                # discriminate absence and refuse aliases, never to select an item
                # for editing or retrieve its secret fields.
                listing = subprocess.run(
                    ['op', 'item', 'list', '--format=json'] + op_flags,
                    capture_output=True, text=True, timeout=60,
                )
                listing.check_returncode()
                summaries = json.loads(listing.stdout)
                if not isinstance(summaries, list) or any(not isinstance(entry, dict) for entry in summaries):
                    raise SiegeConfigError(f"Refusing to create 1Password item {service!r}: invalid item list JSON")
                if any(entry.get('title') == service for entry in summaries):
                    raise SiegeConfigError(
                        f"Refusing to create 1Password item {service!r}: `op item get` exited 1 but an "
                        "item with this exact title exists, so the lookup was ambiguous or hit a transient "
                        "error rather than a true miss. Resolve the 1Password state (or pass the item ID) "
                        "and retry; refusing to avoid creating a duplicate item."
                    )
                legacy_titles = {
                    f"{service} API", f"{service} Credentials",
                    f"{service.replace('-', ' ').title()} API",
                    f"{service.replace('-', ' ').title()} Credentials",
                }
                if any(entry.get('title') in legacy_titles for entry in summaries):
                    raise SiegeConfigError(
                        f"Refusing to store 1Password item {service!r}: a legacy title variation exists. "
                        "Use the exact item title or ID for both storing and retrieving credentials."
                    )
            else:
                current.check_returncode()
                item = json.loads(current.stdout)
                if not isinstance(item, dict):
                    raise SiegeConfigError(f"Refusing to update 1Password item {service!r}: invalid item JSON")

            editing = item is not None
            if editing:
                reason = _op_edit_refusal_reason(item)
                if reason:
                    raise SiegeConfigError(
                        f"Refusing to update 1Password item {service!r}: {reason}. "
                        "Use the 1Password app to update this item without losing material."
                    )
                fields = item['fields']
                matches = [entry for entry in fields if entry.get('id') == field]
                if not matches:
                    matches = [entry for entry in fields if entry.get('label') == field]
                if len(matches) > 1:
                    raise SiegeConfigError(
                        f"Refusing to update 1Password item {service!r}: ambiguous target field; use its ID"
                    )
                target = matches[0] if matches else None
                if target is None:
                    target = {'label': field, 'type': 'CONCEALED'}
                    fields.append(target)
                target['value'] = value
                # Pin the edit and verification to the item actually inspected.
                item_id = item['id']
                cmd = ['op', 'item', 'edit', item_id] + op_flags
            else:
                secret_field = {'id': field, 'label': field, 'type': 'CONCEALED', 'value': value}
                item = {'fields': [
                    {'id': 'username', 'label': 'username', 'type': 'STRING',
                     'value': username},
                    secret_field,
                ]}
                cmd = [
                    'op', 'item', 'create', '-',
                    '--category=API Credential',
                    f'--title={service}',
                    f'--tags=siege-utilities,{service}'
                ] + op_flags

            result = subprocess.run(
                cmd, input=json.dumps(item), capture_output=True, text=True, timeout=60,
            )

            if result.returncode == 0:
                if editing:
                    verified = subprocess.run(
                        ['op', 'item', 'get', item_id, '--format=json'] + op_flags,
                        capture_output=True, text=True, check=True, timeout=60,
                    )
                    saved = json.loads(verified.stdout)
                    saved_fields = saved['fields']
                    matches = [entry for entry in saved_fields
                               if (entry.get('id') == target['id'] if target.get('id')
                                   else entry.get('label') == field)]
                    if len(matches) != 1 or matches[0].get('value') != value:
                        raise SiegeConfigError(
                            f"1Password item {service!r}: edit did not persist the requested field value; "
                            "check the item in the 1Password app"
                        )
                log_info(f"Stored {field} for {service} in 1Password")
                return True
            else:
                log_error(f"Failed to store in 1Password: exit code {result.returncode}")
                return False

        except (subprocess.SubprocessError, OSError, KeyError, json.JSONDecodeError) as e:
            log_error(f"Error storing in 1Password: {_safe_error(e)}")
            return False

    def _store_in_keychain(self, service: str, username: str, value: str,
                           field: str = "password") -> bool:
        """Store a password via stdin; reject other fields with ValueError.

        Return False with an error for unsafe or oversized stdin input.
        """
        if field != 'password':
            raise ValueError("Keychain supports only the password field")
        _validate_cli_value(service, 'service')
        _validate_cli_value(username, 'username')
        # value is encoded as -X hex in the stdin command, never an option.
        if any(char in service + username for char in '\r\n\0'):
            log_error("Keychain service and username must not contain line breaks or NUL")
            return False

        # security -i has its own parser, not a shell: quote whole arguments
        # and escape backslashes and double quotes. Hex keeps password bytes,
        # including line breaks, within one command. Never use verbose mode.
        arguments = ['add-generic-password', '-s', service, '-a', username,
                     '-X', value.encode('utf-8').hex(), '-U']
        command = ' '.join('"' + arg.replace('\\', '\\\\').replace('"', '\\"') + '"'
                           for arg in arguments) + '\n'
        # Apple's interactive reader uses a 4096-byte buffer, including NUL.
        if len(command.encode('utf-8')) >= 4096:
            log_error("Keychain command exceeds the 4095-byte stdin limit; use 1Password")
            return False
        try:
            result = subprocess.run(
                ['security', '-i'], input=command,
                capture_output=True, text=True, timeout=60,
            )

            if result.returncode == 0:
                log_info(f"Stored credential for {service} in Keychain")
                return True
            else:
                log_error(f"Failed to store in Keychain: exit code {result.returncode}")
                return False

        except (subprocess.SubprocessError, OSError) as e:
            log_error(f"Error storing in Keychain: {_safe_error(e)}")
            return False

    def _store_in_env(self, service: str, username: str, value: str, field: str) -> bool:
        """Store credential as environment variable (session only)."""
        env_var = f"{service.upper()}_{field.upper()}".replace('-', '_')
        os.environ[env_var] = value
        log_info(f"Stored {field} for {service} as environment variable {env_var}")
        return True

    def store_google_analytics_credentials(self, credentials_data: Dict[str, Any],
                                         item_title: str = GA_OAUTH_ITEM_TITLE,
                                         vault: Optional[str] = None) -> bool:
        """
        Store Google Analytics OAuth credentials.

        Args:
            credentials_data: OAuth2 credentials from Google Cloud Console
            item_title: Title for the credential item
            vault: 1Password vault (uses default if not specified)

        Returns:
            True if successful, False otherwise
        """
        if not self.available_backends.get('1password'):
            log_error("1Password not available for storing GA credentials")
            return False

        vault = vault or self.default_vault

        try:
            if 'installed' not in credentials_data:
                log_error("Invalid Google Analytics credentials format")
                return False

            creds = credentials_data['installed']

            # Create comprehensive 1Password item with both individual fields and raw JSON
            raw_json = json.dumps(credentials_data, indent=2)
            fields = [
                {'label': name, 'type': 'CONCEALED' if name == 'client_secret' else 'STRING',
                 'value': creds[name]}
                for name in ('client_id', 'client_secret', 'auth_uri', 'token_uri')
            ]
            fields.append({'label': 'raw_json', 'type': 'CONCEALED', 'value': raw_json})

            cmd = [
                'op', 'item', 'create', '-',
                '--category=API Credential',
                f'--title={item_title}',
                f'--vault={vault}',
                '--tags=google-analytics,api,oauth2,siege-utilities'
            ]

            # Add redirect URIs if present
            if 'redirect_uris' in creds:
                redirect_uris = ','.join(creds['redirect_uris'])
                fields.append({'label': 'redirect_uris', 'type': 'STRING', 'value': redirect_uris})

            result = subprocess.run(cmd, input=json.dumps({'fields': fields}),
                                    capture_output=True, text=True, timeout=60)

            if result.returncode == 0:
                log_info(f"Stored Google Analytics credentials: '{item_title}'")

                # Verify storage by reading back the EXACT item we just
                # created, from 1Password only (by its title). The old code
                # verified via get_credential('google-analytics', ...), which
                # (a) looked up a DIFFERENT title than the one written, so a
                # successful store "failed" verification and returned False,
                # and (b) fell through the whole backend chain down to the
                # interactive prompt, so a *store* could ask the operator to
                # type a client_id (#1525). _get_from_1password targets the
                # item title directly and never falls through. It raises
                # RuntimeError on a nonzero op exit; treat that (and an empty
                # value) as "could not verify".
                try:
                    test_client_id = self._get_from_1password(item_title, 'client_id')
                except RuntimeError:
                    test_client_id = None
                if test_client_id:
                    log_info("Google Analytics credential storage verified")
                    return True
                else:
                    log_warning("Could not verify GA credential storage")
                    return False
            else:
                log_error(f"Failed to store GA credentials: exit code {result.returncode}")
                return False

        except (subprocess.SubprocessError, OSError, KeyError, TypeError) as e:
            log_error(f"Error storing Google Analytics credentials: {_safe_error(e)}")
            return False

    def get_google_analytics_credentials(self, item_title: str = GA_OAUTH_ITEM_TITLE) -> Tuple[str, str]:
        """
        Get Google Analytics credentials for GoogleAnalyticsConnector.

        Args:
            item_title: Title of the credential item

        Returns:
            Tuple of (client_id, client_secret).

        Raises:
            RuntimeError: when 1Password retrieval exits nonzero. This stops
                fallback because the exit code cannot establish item absence.
            CredentialNotFoundError: when neither 1Password item lookup
                nor the general credential backends yield both
                ``client_id`` and ``client_secret``.  The error's
                ``field`` attribute names which field was missing;
                ``attempts`` carries per-backend diagnostics so callers
                can surface an actionable message.
        """
        # Try to get from 1Password using item title
        client_id = self._get_from_1password(item_title, 'client_id')
        client_secret = self._get_from_1password(item_title, 'client_secret')

        if client_id and client_secret:
            return client_id, client_secret

        # Fallback to general credential retrieval.
        # get_credential raises CredentialNotFoundError on miss, so no
        # need to check return values — if we reach the second call, the
        # first succeeded.
        client_id = self.get_credential('google-analytics', 'api', 'client_id')
        client_secret = self.get_credential('google-analytics', 'api', 'client_secret')
        return client_id, client_secret

    def list_stored_credentials(self, service_filter: Optional[str] = None,
                                vault: Optional[str] = None,
                                account: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        List stored credentials across all backends.

        Args:
            service_filter: Optional service name to filter by
            vault: 1Password vault override (falls back to default_vault)
            account: 1Password account override (falls back to default_account)

        Returns:
            List of credential information dictionaries
        """
        credentials = []

        # List from 1Password
        if self.available_backends.get('1password'):
            try:
                tags = 'siege-utilities'
                if service_filter:
                    tags += f',{service_filter}'

                op_flags = self._build_op_flags(vault=vault, account=account)
                cmd = ['op', 'item', 'list', f'--tags={tags}', '--format=json'] + op_flags
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)

                op_items = []
                if result.returncode == 0:
                    op_items = json.loads(result.stdout)

                if op_items:
                    for item in op_items:
                        credentials.append({
                            'backend': '1password',
                            'service': item.get('title', ''),
                            'id': item.get('id', ''),
                            'vault': item.get('vault', {}).get('name', ''),
                            'tags': item.get('tags', [])
                        })
                else:
                    # No tagged items — check total vault size so the user
                    # knows 1Password itself is working fine.
                    all_cmd = ['op', 'item', 'list', '--format=json'] + op_flags
                    all_result = subprocess.run(all_cmd, capture_output=True, text=True, timeout=60)
                    total = 0
                    if all_result.returncode == 0:
                        total = len(json.loads(all_result.stdout))
                    log_info(
                        f"0 items tagged 'siege-utilities' in 1Password "
                        f"({total} total items in vault). "
                        f"Tag items with 'siege-utilities' to include them."
                    )
            except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as e:
                log_warning(f"Error listing 1Password credentials: {_safe_error(e)}")

        # List environment variables (siege-utilities related)
        env_credentials = []
        for key, value in os.environ.items():
            if any(pattern in key.lower() for pattern in ['siege', 'analytics', 'postgres', 'mysql']):
                if any(field in key.lower() for field in ['password', 'secret', 'key', 'token']):
                    env_credentials.append({
                        'backend': 'env',
                        'service': key.lower(),
                        'variable': key,
                        'has_value': bool(value)
                    })

        credentials.extend(env_credentials)

        log_info(f"Found {len(credentials)} stored credentials")
        return credentials

    def backend_status(self) -> Dict[str, Dict[str, Any]]:
        """Get detailed status of all credential backends."""
        status = {}

        # Environment variables
        status['env'] = {
            'available': True,
            'status': 'Always available',
            'description': 'Environment variables'
        }

        # 1Password CLI
        if self.available_backends.get('1password'):
            try:
                result = subprocess.run(['op', 'account', 'list'], capture_output=True, text=True, timeout=60)
                if result.returncode == 0:
                    accounts = result.stdout.strip().split('\n')
                    status['1password'] = {
                        'available': True,
                        'status': f'Authenticated ({len(accounts)} accounts)',
                        'description': '1Password CLI'
                    }
                else:
                    status['1password'] = {
                        'available': False,
                        'status': 'Not authenticated',
                        'description': '1Password CLI (run: op signin)'
                    }
            except (subprocess.SubprocessError, OSError):
                status['1password'] = {
                    'available': False,
                    'status': 'Error checking status',
                    'description': '1Password CLI'
                }
        else:
            status['1password'] = {
                'available': False,
                'status': 'Not installed',
                'description': '1Password CLI (install: brew install 1password-cli)'
            }

        # Apple Keychain
        if self.available_backends.get('keychain'):
            status['keychain'] = {
                'available': True,
                'status': 'Available',
                'description': 'Apple Keychain (macOS)'
            }
        else:
            status['keychain'] = {
                'available': False,
                'status': 'Not available',
                'description': 'Apple Keychain (requires macOS)'
            }

        # Interactive prompts
        status['prompt'] = {
            'available': True,
            'status': 'Available (fallback)',
            'description': 'Interactive prompts'
        }

        return status


_default_managers: Dict[tuple, "CredentialManager"] = {}


def _get_default_manager(vault: Optional[str] = None,
                         account: Optional[str] = None) -> "CredentialManager":
    """Return a cached CredentialManager for the given vault/account pair."""
    key = (vault or "Private", account)
    if key not in _default_managers:
        _default_managers[key] = CredentialManager(
            default_vault=key[0], default_account=key[1],
        )
    return _default_managers[key]


# Convenience functions for common operations
def get_credential(service: str, username: str, field: str = "password",
                  search_paths: Optional[List[Union[str, Path]]] = None,
                  vault: Optional[str] = None,
                  account: Optional[str] = None) -> str:
    """
    Get credential using default credential manager.

    Args:
        service: Service name (or 1Password item title)
        username: Username or identifier
        field: Field to retrieve
        search_paths: Additional paths to search for credential files
        vault: 1Password vault (overrides default "Private")
        account: 1Password account shorthand or UUID

    Returns:
        Credential value as a string.

    Raises:
        CredentialNotFoundError: when no configured backend yields the
            credential. See ``CredentialManager.get_credential`` for the
            attempt-log shape.
        Exception: backend-specific transport / auth errors propagate
            from the underlying helpers (e.g., 1Password CLI nonzero
            retrieval exits).
    """
    manager = _get_default_manager(vault=vault, account=account)
    path_objects = [Path(p) for p in search_paths] if search_paths else None
    return manager.get_credential(service, username, field, path_objects,
                                  vault=vault, account=account)


def store_credential(service: str, username: str, value: str,
                    field: str = "password", backend: str = "1password",
                    vault: Optional[str] = None,
                    account: Optional[str] = None) -> bool:
    """
    Store credential using default credential manager.

    Args:
        service: Service name
        username: Username or identifier
        value: Credential value
        field: Field name
        backend: Backend to use
        vault: 1Password vault (overrides default "Private")
        account: 1Password account shorthand or UUID

    Returns:
        True if successful

    Raises:
        SiegeConfigError: A 1Password edit is unsafe or its value fails
            verification. Login items are refused because CLI JSON cannot
            establish passkey absence; use the 1Password app for these edits.
    """
    manager = _get_default_manager(vault=vault, account=account)
    return manager.store_credential(service, username, value, field, backend,
                                    vault=vault, account=account)


def store_ga_credentials_from_file(credentials_file: Union[str, Path],
                                 item_title: str = GA_OAUTH_ITEM_TITLE,
                                 vault: str = "Private",
                                 delete_file: bool = True) -> bool:
    """
    Store Google Analytics credentials from JSON file.

    Args:
        credentials_file: Path to OAuth2 JSON file
        item_title: Title for 1Password item
        vault: 1Password vault
        delete_file: Whether to delete source file

    Returns:
        True if successful
    """
    try:
        credentials_file = Path(credentials_file)

        if not credentials_file.exists():
            log_error(f"Credentials file not found: {credentials_file}")
            return False

        with open(credentials_file, 'r', encoding='utf-8') as f:
            credentials_data = json.load(f)

        manager = CredentialManager(default_vault=vault)
        success = manager.store_google_analytics_credentials(
            credentials_data, item_title, vault
        )

        if success and delete_file:
            credentials_file.unlink()
            log_info(f"Deleted source credentials file: {credentials_file}")

        return success

    except (OSError, json.JSONDecodeError, KeyError, subprocess.SubprocessError) as e:
        log_error(f"Error storing GA credentials from file: {_safe_error(e)}")
        return False


def get_ga_credentials() -> Tuple[str, str]:
    """
    Get Google Analytics credentials for connector.

    Returns:
        Tuple of (client_id, client_secret).

    Raises:
        CredentialNotFoundError: when no configured backend yields both
            ``client_id`` and ``client_secret``.  See
            ``CredentialManager.get_google_analytics_credentials`` for
            details.
    """
    manager = _get_default_manager()
    return manager.get_google_analytics_credentials()


def credential_status() -> Dict[str, Dict[str, Any]]:
    """Get status of all credential backends."""
    manager = _get_default_manager()
    return manager.backend_status()


def store_ga_service_account_from_file(credentials_file: Union[str, Path],
                                      item_title: str = GA_SERVICE_ACCOUNT_ITEM_TITLE,
                                      vault: str = "Private",
                                      delete_file: bool = False) -> bool:
    """
    Store Google Analytics service account credentials in 1Password.

    Args:
        credentials_file: Path to service account JSON file
        item_title: Title for 1Password item
        vault: 1Password vault name
        delete_file: Whether to delete file after storing

    Returns:
        True if successful
    """
    try:
        credentials_file = Path(credentials_file)

        if not credentials_file.exists():
            log_error(f"Service account file not found: {credentials_file}")
            return False

        # Read service account JSON
        with open(credentials_file, 'r', encoding='utf-8') as f:
            service_account_data = json.load(f)

        # Validate service account format
        required_fields = ['type', 'project_id', 'private_key_id', 'private_key', 'client_email']
        if not all(field in service_account_data for field in required_fields):
            log_error("Invalid service account credentials format")
            return False

        if service_account_data.get('type') != 'service_account':
            log_error("Not a service account credentials file")
            return False

        # Create comprehensive 1Password item with service account data
        raw_json = json.dumps(service_account_data, indent=2)
        fields = [
            {'label': name, 'type': 'CONCEALED' if name == 'private_key' else 'STRING',
             'value': service_account_data[name]}
            for name in ('project_id', 'client_email', 'private_key_id', 'private_key')
        ]
        fields.append({'label': 'raw_json', 'type': 'CONCEALED', 'value': raw_json})

        cmd = [
            'op', 'item', 'create', '-',
            '--category=API Credential',
            f'--title={item_title}',
            f'--vault={vault}',
            '--tags=google-analytics,service-account,ga4,siege-utilities'
        ]

        # Add optional fields if present
        for name in ('client_id', 'auth_uri', 'token_uri'):
            if name in service_account_data:
                fields.append({'label': name, 'type': 'STRING', 'value': service_account_data[name]})

        # Execute 1Password command — check=True raises on non-zero so
        # we don't need to bind the result to a name.
        subprocess.run(cmd, input=json.dumps({'fields': fields}),
                       capture_output=True, text=True, check=True, timeout=60)

        log_info(f"Stored Google Analytics service account: '{item_title}'")

        # Delete original file if requested
        if delete_file:
            credentials_file.unlink()
            log_info(f"Deleted original file: {credentials_file}")

        return True

    except subprocess.SubprocessError as e:
        log_error(f"Failed to store service account credentials: {_safe_error(e)}")
        return False
    except (OSError, json.JSONDecodeError, KeyError) as e:
        log_error(f"Error storing service account credentials: {_safe_error(e)}")
        return False


def get_ga_service_account_credentials(
    item_title: str = GA_SERVICE_ACCOUNT_ITEM_TITLE,
) -> Dict[str, str]:
    """
    Get Google Analytics service account credentials.

    Args:
        item_title: 1Password item title to read. Defaults to
            :data:`GA_SERVICE_ACCOUNT_ITEM_TITLE`, the same title
            :func:`store_ga_service_account_from_file` writes, so the two
            round-trip with default arguments.

    Returns:
        Dict with keys ``client_email``, ``project_id``, ``private_key``,
        ``private_key_id``, ``type`` (always ``"service_account"``).

    Raises:
        CredentialNotFoundError: when any required field cannot be
            retrieved from any configured backend. The error's ``field``
            attribute names which field was missing; ``attempts`` carries
            per-backend diagnostics so callers can surface an actionable
            message instead of a generic "service account not configured."
    """
    manager = CredentialManager()
    # Resolve against the item TITLE the store helper wrote. The old code
    # looked up the service name 'google-analytics-sa', which no store helper
    # ever creates, so the round-trip always missed (#1525). get_credential's
    # 1Password backend treats its first argument as the item title.
    return {
        'client_email': manager.get_credential(item_title, 'service', 'client_email'),
        'project_id': manager.get_credential(item_title, 'service', 'project_id'),
        'private_key': manager.get_credential(item_title, 'service', 'private_key'),
        'private_key_id': manager.get_credential(item_title, 'service', 'private_key_id'),
        'type': 'service_account',
    }


def get_google_service_account_from_1password(item_title: str = "Google Analytics Service Account - Multi-Client Reporter",
                                              vault: Optional[str] = None,
                                              account: Optional[str] = None) -> Dict[str, str]:
    """
    Get Google service account credentials from 1Password.
    Based on working implementation from GA project.

    Args:
        item_title: Title of the 1Password item containing service account
        vault: 1Password vault name
        account: 1Password account shorthand or UUID

    Returns:
        Service account credentials dictionary.

    Raises:
        ValueError: If item_title starts with '-'.
        subprocess.CalledProcessError: If 1Password CLI fails (item not found,
            auth required, etc.)
        subprocess.TimeoutExpired: If the ``op`` command exceeds 60 s.
        OSError: If the ``op`` binary cannot be executed.
    """
    _validate_cli_value(item_title, 'item_title')
    op_flags = []
    if vault:
        op_flags.append(f'--vault={vault}')
    if account:
        op_flags.append(f'--account={account}')

    def get_field(field_name: str) -> str:
        cmd = ['op', 'item', 'get', item_title, f'--field={field_name}', '--reveal'] + op_flags
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
        value = result.stdout.strip()

        if field_name == 'private_key':
            value = value.strip('"')
            value = value.replace('\\n', '\n')

        return value

    service_account = {
        "type": "service_account",
        "project_id": get_field('project_id'),
        "private_key_id": get_field('private_key_id'),
        "private_key": get_field('private_key'),
        "client_email": get_field('client_email'),
        "client_id": get_field('client_id'),
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs"
    }

    log_info(f"Retrieved Google service account: {service_account['client_email']}")
    return service_account


def get_google_oauth_from_1password(
    item_title: str = "Google Analytics API - Multi-Client Reporter",
    vault: Optional[str] = None,
    account: Optional[str] = None,
) -> Dict[str, str]:
    """Get Google OAuth2 client credentials from 1Password.

    Returns dict with client_id, client_secret, project_id, redirect_uri
    suitable for GoogleAnalyticsConnector(auth_method="oauth2").

    Args:
        item_title: Title of the 1Password item containing OAuth2 credentials
        vault: 1Password vault name (e.g., 'Private')
        account: 1Password account shorthand or UUID

    Returns:
        Dict with OAuth2 credential fields.

    Raises:
        subprocess.CalledProcessError: If 1Password CLI fails.
        subprocess.TimeoutExpired: If the ``op`` command exceeds 60 s.
        ValueError: If item_title starts with '-', or the item exists but lacks
            client_id or client_secret.
        OSError: If the ``op`` binary cannot be executed.
    """
    _validate_cli_value(item_title, 'item_title')
    op_flags = []
    if vault:
        op_flags.append(f'--vault={vault}')
    if account:
        op_flags.append(f'--account={account}')

    def get_field(field_name: str) -> Optional[str]:
        cmd = ['op', 'item', 'get', item_title, f'--field={field_name}', '--reveal'] + op_flags
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0:
            return result.stdout.strip()
        return None

    client_id = get_field('client_id')
    client_secret = get_field('client_secret')

    if not client_id or not client_secret:
        missing = 'client_id' if not client_id else 'client_secret'
        raise ValueError(
            f"1Password item '{item_title}' is missing required field '{missing}'"
        )

    creds: Dict[str, str] = {
        'client_id': client_id,
        'client_secret': client_secret,
    }

    redirect_uris = get_field('redirect_uris')
    if redirect_uris:
        creds['redirect_uri'] = redirect_uris.split(',')[0].strip()

    raw_json_str = get_field('raw_json')
    if raw_json_str:
        try:
            raw_data = json.loads(raw_json_str)
            installed = raw_data.get('installed', raw_data)
            if 'project_id' in installed:
                creds['project_id'] = installed['project_id']
        except (json.JSONDecodeError, TypeError):
            pass

    log_info(f"Retrieved Google OAuth2 credentials from 1Password: {client_id[:20]}...")
    return creds


def get_google_oauth_document_from_1password(
    item_title: str = "Google OAuth Client - siege_utilities",
    vault: Optional[str] = None,
    account: Optional[str] = None,
) -> Dict[str, Any]:
    """Get Google OAuth2 client secret JSON from a 1Password DOCUMENT item.

    Unlike :func:`get_google_oauth_from_1password` which reads individual fields,
    this function downloads an attached JSON file (client_secret_*.json) stored as
    a 1Password Document item.

    Args:
        item_title: Title of the 1Password Document item.
        vault: 1Password vault name.
        account: 1Password account shorthand or UUID.

    Returns:
        Parsed client secret dict (contains ``"installed"`` or ``"web"`` key).

    Raises:
        ValueError: If item_title starts with '-'.
        subprocess.CalledProcessError: If 1Password CLI fails (item not found,
            auth required, etc.)
        subprocess.TimeoutExpired: If the ``op`` command exceeds 60 s.
        json.JSONDecodeError: If the document content is not valid JSON.
        OSError: If the ``op`` binary cannot be executed.
    """
    _validate_cli_value(item_title, 'item_title')
    cmd = ['op', 'document', 'get', item_title]
    if vault:
        cmd.append(f'--vault={vault}')
    if account:
        cmd.append(f'--account={account}')

    result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
    client_config = json.loads(result.stdout)
    log_info(f"Retrieved Google OAuth document from 1Password: {item_title}")
    return client_config


@contextmanager
def create_temporary_service_account_file(service_account_data: Dict[str, str]) -> Iterator[str]:
    """
    Yield a private service account file for Google APIs inside a with block.

    The key and its private directory are deleted on exit, including on error.

    Args:
        service_account_data: Service account credentials dictionary

    Yields:
        Path to a mode-0600 JSON file, valid only inside the context.

    Raises:
        OSError: If the temporary file cannot be created.
        TypeError: If service_account_data is not JSON-serializable.
    """
    with tempfile.TemporaryDirectory(prefix="siege_service_account_") as directory:
        path = Path(directory) / "key.json"
        secure_write_text(path, json.dumps(service_account_data, indent=2))
        yield str(path)
