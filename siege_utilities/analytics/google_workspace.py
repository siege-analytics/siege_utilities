"""
Google Workspace base client for Docs, Sheets, and Slides write APIs.

Provides shared authentication and service-building logic reused by
the Sheets, Slides, and Docs service modules.

Authentication follows the same patterns as GoogleAnalyticsConnector:
- OAuth2 (interactive flow with token file)
- Service Account (from 1Password or file)
- Explicit Credentials object

Usage:
    from siege_utilities.analytics.google_workspace import GoogleWorkspaceClient

    # OAuth2 with token file
    client = GoogleWorkspaceClient.from_oauth(
        client_id="...", client_secret="...", token_file="token.json",
    )

    # Service Account from 1Password
    client = GoogleWorkspaceClient.from_service_account()

    # Get a specific API service
    sheets = client.sheets_service()
    docs = client.docs_service()
    slides = client.slides_service()
"""

from __future__ import annotations

import logging
import subprocess
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING, Union

from siege_utilities.files.secure_write import secure_write_text

if TYPE_CHECKING:
    from siege_utilities.config.models.google_account import GoogleAccount
    from siege_utilities.config.google_account_registry import GoogleAccountRegistry
    from siege_utilities.config.models.person import Person

log = logging.getLogger(__name__)

try:
    from google.oauth2.credentials import Credentials
    from google.oauth2 import service_account
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    _GOOGLE_AVAILABLE = True
except ImportError:
    _GOOGLE_AVAILABLE = False

__all__ = [
    "WORKSPACE_SCOPES",
    "GoogleWorkspaceClient",
]

# Scopes needed for read/write on Docs, Sheets, Slides
WORKSPACE_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/drive.file",
]


def _require_google():
    if not _GOOGLE_AVAILABLE:
        raise ImportError(
            "Google API libraries not installed. "
            "Install with: pip install siege-utilities[analytics]"
        )


# The OAuth out-of-band redirect is retired; desktop authorization uses
# InstalledAppFlow.run_local_server, which supplies its own loopback URI
# (mirrors google_analytics.py, #1472 / #2094).
_OOB_REDIRECT_URIS = frozenset({
    "urn:ietf:wg:oauth:2.0:oob",
    "urn:ietf:wg:oauth:2.0:oob:auto",
    "oob",
})
_LOOPBACK_REDIRECT_URI = "http://localhost"


def _drop_oob_redirect_uri(redirect_uri: Optional[str]) -> Optional[str]:
    """Ignore the retired OAuth out-of-band redirect URI, with a warning."""
    if redirect_uri in _OOB_REDIRECT_URIS:
        warnings.warn(
            f"redirect_uri={redirect_uri!r} is the retired OAuth out-of-band "
            "redirect and is ignored; desktop authorization uses a localhost "
            "loopback redirect. Omit redirect_uri.",
            DeprecationWarning,
            stacklevel=3,
        )
        return None
    return redirect_uri


class GoogleWorkspaceClient:
    """Authenticated client that builds Google API service objects.

    Do not instantiate directly — use the ``from_oauth()`` or
    ``from_service_account()`` class methods.
    """

    def __init__(self, credentials):
        _require_google()
        self._credentials = credentials
        self._services: Dict[str, Any] = {}

    # ── Factory methods ──────────────────────────────────────────

    @classmethod
    def from_oauth(
        cls,
        client_id: str,
        client_secret: str,
        token_file: Optional[Union[str, Path]] = None,
        redirect_uri: Optional[str] = None,
        scopes: Optional[List[str]] = None,
    ) -> "GoogleWorkspaceClient":
        """Authenticate via OAuth2 interactive flow.

        If *token_file* exists and contains a valid/refreshable token,
        no browser interaction is needed.

        Leave *redirect_uri* as ``None``: desktop authorization uses a
        localhost loopback redirect. The retired out-of-band URI
        ``urn:ietf:wg:oauth:2.0:oob`` is ignored with a ``DeprecationWarning``
        (#2094).
        """
        _require_google()
        redirect_uri = _drop_oob_redirect_uri(redirect_uri)
        scopes = scopes or WORKSPACE_SCOPES
        creds = None

        if token_file:
            token_path = Path(token_file)
            if token_path.exists():
                creds = Credentials.from_authorized_user_file(str(token_path), scopes)

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        elif not creds or not creds.valid:
            client_config = {
                "installed": {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uris": [redirect_uri or _LOOPBACK_REDIRECT_URI],
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
            flow = InstalledAppFlow.from_client_config(client_config, scopes)
            creds = flow.run_local_server(port=0)

        if token_file and creds:
            secure_write_text(token_file, creds.to_json())

        return cls(creds)

    @classmethod
    def from_1password(
        cls,
        item_title: str = "Google OAuth Client - siege_utilities",
        vault: Optional[str] = None,
        account: Optional[str] = "TLTQ3ANAABGCNEK7KIAOTDNK2Q",  # Siege_Analytics
        token_file: Optional[Union[str, Path]] = None,
        scopes: Optional[List[str]] = None,
    ) -> "GoogleWorkspaceClient":
        """Authenticate using credentials stored in a 1Password Document item.

        Auto-detects whether the JSON document is an **OAuth client secret**
        (has ``"installed"`` or ``"web"`` key) or a **service account key**
        (has ``"type": "service_account"``), and routes to the appropriate
        auth flow.

        For OAuth: runs the installed-app flow (browser required on first
        use; cached token reused afterward).

        For service account: authenticates server-to-server with no
        browser interaction.

        Args:
            item_title: Title of the 1Password Document item.
            vault: 1Password vault name.
            account: 1Password account shorthand or UUID.
            token_file: Path to cache the OAuth token (ignored for service
                accounts). Default: ``~/.siege/tokens/workspace_token.json``.
            scopes: OAuth scopes (defaults to ``WORKSPACE_SCOPES``).

        Returns:
            Authenticated GoogleWorkspaceClient.
        """
        _require_google()
        from siege_utilities.config.credential_manager import (
            get_google_oauth_document_from_1password,
        )

        client_config = get_google_oauth_document_from_1password(
            item_title=item_title, vault=vault, account=account,
        )

        # Auto-detect: service account vs OAuth client secret
        if client_config.get("type") == "service_account":
            return cls.from_service_account(
                service_account_data=client_config,
                scopes=scopes,
            )

        # OAuth client secret — extract from "installed" or "web" wrapper
        inner = client_config.get("installed") or client_config.get("web") or client_config
        client_id = inner.get("client_id")
        client_secret = inner.get("client_secret")

        if not client_id or not client_secret:
            raise ValueError(
                f"1Password item '{item_title}' does not contain a valid "
                f"OAuth client secret or service account key"
            )

        if token_file is None:
            token_dir = Path.home() / ".siege" / "tokens"
            token_dir.mkdir(parents=True, exist_ok=True)
            token_file = str(token_dir / "workspace_token.json")

        return cls.from_oauth(
            client_id=client_id,
            client_secret=client_secret,
            token_file=token_file,
            scopes=scopes,
        )

    @classmethod
    def from_service_account(
        cls,
        service_account_data: Optional[Dict[str, Any]] = None,
        service_account_file: Optional[Union[str, Path]] = None,
        scopes: Optional[List[str]] = None,
    ) -> "GoogleWorkspaceClient":
        """Authenticate via service account credentials.

        Provide *service_account_data* (dict) or *service_account_file* (path).
        If neither is given, attempts to fetch from 1Password via
        ``CredentialManager.get_google_service_account_from_1password()``.
        """
        _require_google()
        scopes = scopes or WORKSPACE_SCOPES

        if service_account_file:
            creds = service_account.Credentials.from_service_account_file(
                str(service_account_file), scopes=scopes,
            )
        elif service_account_data:
            creds = service_account.Credentials.from_service_account_info(
                service_account_data, scopes=scopes,
            )
        else:
            from siege_utilities.config.credential_manager import (
                get_google_service_account_from_1password,
            )
            try:
                data = get_google_service_account_from_1password()
            except (subprocess.CalledProcessError, OSError) as e:
                raise ValueError(
                    "No service account credentials found. Provide "
                    "service_account_data, service_account_file, or "
                    "configure 1Password with a Google service account item."
                ) from e
            creds = service_account.Credentials.from_service_account_info(
                data, scopes=scopes,
            )

        return cls(creds)

    @classmethod
    def from_credentials(cls, credentials) -> GoogleWorkspaceClient:
        """Wrap an already-authenticated ``google.auth.credentials.Credentials``."""
        _require_google()
        return cls(credentials)

    @classmethod
    def from_account(
        cls,
        account: GoogleAccount,
        person: Optional[Person] = None,
        scopes: Optional[List[str]] = None,
    ) -> GoogleWorkspaceClient:
        """Build a client from a :class:`GoogleAccount`.

        For OAuth accounts the method looks for a cached *token_file* first,
        then resolves *oauth_integration_name* from *person* to get
        client_id/client_secret for the OAuth flow.

        For service accounts the method resolves *service_account_ref* via
        ``CredentialManager`` (1Password) or treats it as a file path.
        """
        from siege_utilities.config.models.google_account import GoogleAccountType

        scopes = scopes or WORKSPACE_SCOPES

        if account.account_type == GoogleAccountType.SERVICE_ACCOUNT:
            ref = account.service_account_ref
            if ref and Path(ref).is_file():
                return cls.from_service_account(
                    service_account_file=ref, scopes=scopes
                )
            if ref:
                # Treat non-file refs as account-specific 1Password item titles.
                from siege_utilities.config.credential_manager import (
                    get_google_service_account_from_1password,
                )
                try:
                    data = get_google_service_account_from_1password(item_title=ref)
                except (subprocess.CalledProcessError, OSError) as e:
                    raise ValueError(
                        f"Could not resolve service_account_ref '{ref}' — "
                        f"not a file path and 1Password lookup failed."
                    ) from e
                return cls.from_service_account(
                    service_account_data=data, scopes=scopes
                )
            # Fall back to 1Password
            return cls.from_service_account(scopes=scopes)

        # OAuth path
        if account.token_file and Path(account.token_file).exists():
            _require_google()
            from google.oauth2.credentials import Credentials as OAuthCreds
            from google.auth.transport.requests import Request

            creds = OAuthCreds.from_authorized_user_file(
                account.token_file, scopes
            )
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            if creds and creds.valid:
                return cls(creds)

        # Resolve via OAuthIntegration on Person
        if person and account.oauth_integration_name:
            integration = person.get_oauth_integration(account.oauth_integration_name)
            if integration:
                # Refuse a deactivated integration before starting any OAuth
                # flow (#2014). Token EXPIRY is deliberately NOT gated here: an
                # expired access token is exactly the case the refresh flow in
                # from_oauth should handle. Only an administratively disabled
                # integration (is_active=False) is rejected.
                if not integration.is_active:
                    raise ValueError(
                        f"OAuthIntegration '{integration.name}' is deactivated "
                        f"(is_active=False); refusing to authenticate Google account "
                        f"'{account.google_account_id}'. Re-activate the integration "
                        f"before use."
                    )
                return cls.from_oauth(
                    client_id=integration.client_id,
                    client_secret=integration.client_secret.get_secret_value(),
                    token_file=account.token_file,
                    scopes=scopes,
                )

        raise ValueError(
            f"Cannot resolve credentials for Google account "
            f"'{account.google_account_id}': no valid token_file and no "
            f"OAuthIntegration found on person"
        )

    @classmethod
    def from_registry(
        cls,
        registry: GoogleAccountRegistry,
        google_account_id: Optional[str] = None,
        person: Optional[Person] = None,
        scopes: Optional[List[str]] = None,
    ) -> GoogleWorkspaceClient:
        """Build a client from a registry's default or specified account.

        If *google_account_id* is given, looks it up directly; otherwise
        uses the registry's default account.
        """
        if google_account_id:
            account = registry.get(google_account_id)
        else:
            account = registry.get_default()

        if account is None:
            target = google_account_id or "default"
            raise ValueError(
                f"No Google account '{target}' found in registry"
            )

        return cls.from_account(account, person=person, scopes=scopes)

    # ── Service builders ─────────────────────────────────────────

    def _get_service(self, api: str, version: str):
        key = f"{api}:{version}"
        if key not in self._services:
            self._services[key] = build(api, version, credentials=self._credentials)
        return self._services[key]

    def sheets_service(self):
        """Return the Google Sheets API v4 service object."""
        return self._get_service("sheets", "v4")

    def docs_service(self):
        """Return the Google Docs API v1 service object."""
        return self._get_service("docs", "v1")

    def slides_service(self):
        """Return the Google Slides API v1 service object."""
        return self._get_service("slides", "v1")

    def drive_service(self):
        """Return the Google Drive API v3 service object."""
        return self._get_service("drive", "v3")

    @property
    def credentials(self):
        return self._credentials

    # ── Batch update helpers ─────────────────────────────────────

    def batch_update_spreadsheet(
        self,
        spreadsheet_id: str,
        requests: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Execute a batch of Sheets API requests.

        Args:
            spreadsheet_id: Target spreadsheet ID.
            requests: List of request dicts per the Sheets API batchUpdate spec.

        Returns:
            The API response dict.
        """
        body = {"requests": requests}
        result = (
            self.sheets_service()
            .spreadsheets()
            .batchUpdate(spreadsheetId=spreadsheet_id, body=body)
            .execute()
        )
        log.info("Executed %d batch requests on spreadsheet %s", len(requests), spreadsheet_id)
        return result

    def batch_update_document(
        self,
        document_id: str,
        requests: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Execute a batch of Docs API requests.

        Args:
            document_id: Target document ID.
            requests: List of request dicts per the Docs API batchUpdate spec.

        Returns:
            The API response dict.
        """
        body = {"requests": requests}
        return (
            self.docs_service()
            .documents()
            .batchUpdate(documentId=document_id, body=body)
            .execute()
        )

    def batch_update_presentation(
        self,
        presentation_id: str,
        requests: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Execute a batch of Slides API requests.

        Args:
            presentation_id: Target presentation ID.
            requests: List of request dicts per the Slides API batchUpdate spec.

        Returns:
            The API response dict.
        """
        body = {"requests": requests}
        return (
            self.slides_service()
            .presentations()
            .batchUpdate(presentationId=presentation_id, body=body)
            .execute()
        )

    # ── URL helpers ────────────────────────────────────────────────

    @staticmethod
    def spreadsheet_url(spreadsheet_id: str) -> str:
        """Return the live Google Sheets URL for a spreadsheet ID."""
        return f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"

    @staticmethod
    def document_url(document_id: str) -> str:
        """Return the live Google Docs URL for a document ID."""
        return f"https://docs.google.com/document/d/{document_id}"

    @staticmethod
    def presentation_url(presentation_id: str) -> str:
        """Return the live Google Slides URL for a presentation ID."""
        return f"https://docs.google.com/presentation/d/{presentation_id}"

    @staticmethod
    def file_url(file_id: str, mime_type: Optional[str] = None) -> str:
        """Return the live Google Drive URL for a file ID.

        If *mime_type* is provided, returns the appropriate editor URL.
        Otherwise returns the generic Drive file URL.
        """
        mime_map = {
            "application/vnd.google-apps.spreadsheet": f"https://docs.google.com/spreadsheets/d/{file_id}",
            "application/vnd.google-apps.document": f"https://docs.google.com/document/d/{file_id}",
            "application/vnd.google-apps.presentation": f"https://docs.google.com/presentation/d/{file_id}",
        }
        if mime_type and mime_type in mime_map:
            return mime_map[mime_type]
        return f"https://drive.google.com/file/d/{file_id}"

    # ── Drive utilities (copy, share, permissions) ───────────────

    def copy_file(self, file_id: str, title: Optional[str] = None) -> str:
        """Copy a Drive file (spreadsheet, doc, presentation) and return the new ID.

        Args:
            file_id: The ID of the file to copy.
            title: Optional title for the copy. ``None`` keeps the default
                "Copy of ..." naming.

        Returns:
            The new file's ID.
        """
        body: Dict[str, Any] = {}
        if title:
            body["name"] = title
        result = self.drive_service().files().copy(fileId=file_id, body=body).execute()
        new_id = result["id"]
        log.info("Copied %s → %s", file_id, new_id)
        return new_id

    def share_file(
        self,
        file_id: str,
        email: str,
        role: str = "writer",
        send_notification: bool = False,
    ) -> Dict[str, Any]:
        """Share a Drive file with a user.

        Args:
            file_id: The file to share.
            email: Email address of the recipient.
            role: ``"reader"``, ``"writer"``, or ``"commenter"``.
            send_notification: Whether to send an email notification.

        Returns:
            The permission resource dict.
        """
        permission = {"type": "user", "role": role, "emailAddress": email}
        result = (
            self.drive_service()
            .permissions()
            .create(
                fileId=file_id,
                body=permission,
                sendNotificationEmail=send_notification,
            )
            .execute()
        )
        log.info("Shared %s with %s (%s)", file_id, email, role)
        return result

    def move_to_folder(self, file_id: str, folder_id: str) -> Dict[str, Any]:
        """Move a file into a Drive folder.

        Args:
            file_id: The file to move.
            folder_id: Target folder ID.

        Returns:
            The updated file resource dict.
        """
        # Get current parents to remove
        f = self.drive_service().files().get(fileId=file_id, fields="parents").execute()
        previous_parents = ",".join(f.get("parents", []))

        result = (
            self.drive_service()
            .files()
            .update(
                fileId=file_id,
                addParents=folder_id,
                removeParents=previous_parents,
                fields="id, parents",
            )
            .execute()
        )
        log.info("Moved %s to folder %s", file_id, folder_id)
        return result

    def upload_file(
        self,
        local_path: str,
        name: Optional[str] = None,
        mime_type: Optional[str] = None,
        folder_id: Optional[str] = None,
    ) -> str:
        """Upload a local file to Drive and return its file ID.

        Args:
            local_path: Path to the file on disk.
            name: Drive file name. Defaults to the local basename.
            mime_type: MIME type of the upload (e.g. ``image/png``).
            folder_id: Optional Drive folder to place the file in.

        Returns:
            The new Drive file's ID.
        """
        import os
        from googleapiclient.http import MediaFileUpload

        body: Dict[str, Any] = {"name": name or os.path.basename(local_path)}
        if folder_id:
            body["parents"] = [folder_id]
        media = MediaFileUpload(local_path, mimetype=mime_type, resumable=False)
        result = (
            self.drive_service()
            .files()
            .create(body=body, media_body=media, fields="id")
            .execute()
        )
        file_id = result["id"]
        log.info("Uploaded %s -> Drive %s", local_path, file_id)
        return file_id

    def public_url(self, file_id: str) -> str:
        """Grant anyone-with-link read access and return a fetchable URL.

        The returned URL is usable as an image source for Slides
        ``insertImage`` requests, which require the image to be reachable
        without authentication.

        Args:
            file_id: The Drive file to publish.

        Returns:
            A public, directly-fetchable URL for the file.
        """
        self.drive_service().permissions().create(
            fileId=file_id,
            body={"type": "anyone", "role": "reader"},
        ).execute()
        log.debug("Published %s with anyone-reader access", file_id)
        return f"https://drive.google.com/uc?export=view&id={file_id}"
