"""
Client branding management for siege_utilities reporting system.
Handles client-specific configurations, logos, colors, and styling.
"""

import copy
import logging
import re
import yaml
from pathlib import Path
from typing import Dict, Any, Optional, List
import json
import shutil

from siege_utilities.files.operations import atomic_write_path
from siege_utilities.reporting.theming import get_theme, list_themes

log = logging.getLogger(__name__)

# Client-name slug: lowercase alphanumeric + underscore. Spaces collapse
# to underscores; other punctuation (``.``, ``/``, ``\``, ``..``, etc.)
# is stripped rather than passed through into a filesystem path.
_SLUG_SAFE = re.compile(r"[^a-z0-9_-]+")

__all__ = [
    "BrandingColorError",
    "BrandingConfigError",
    "ClientBrandingError",
    "ClientBrandingManager",
    "ClientBrandingNotFoundError",
]


def _slugify_client_name(client_name: str) -> str:
    """Return a filesystem-safe slug for *client_name*.

    Previously the branding manager wrote to a directory whose name was
    just `client_name.lower().replace(" ", "_")`. That left every other
    piece of punctuation untouched — including `../` and OS path
    separators — so a hostile client_name could escape config_dir.
    The new normaliser is an allow-list: lowercase, spaces → `_`, hyphens are
    kept (they are filesystem-safe, so `client-a` stays `client-a` rather than
    being mangled to `client_a`, #1597), and every other character is stripped.
    Two inputs that slugify to the same value collide; that's the same behaviour
    as before for spaces, just now consistent for all punctuation.
    """
    if not isinstance(client_name, str) or not client_name.strip():
        raise ValueError(f"client_name must be a non-empty string, got {client_name!r}")
    s = client_name.strip().lower().replace(" ", "_")
    s = _SLUG_SAFE.sub("_", s)
    # Collapse runs of underscores produced by adjacent unsafe chars
    # (e.g., "Acme  Corp" → "acme__corp" → "acme_corp").
    s = re.sub(r"_+", "_", s)
    # Hyphens are kept but trimmed at the edges so a slug never starts/ends
    # with one (a leading '-' is awkward as a filename / CLI argument).
    s = s.strip("_-")
    if not s:
        raise ValueError(
            f"client_name {client_name!r} contains no slug-safe characters"
        )
    return s


class ClientBrandingError(RuntimeError):
    """Raised when a client-branding operation fails unexpectedly.

    Use the `__cause__` attribute (set via `raise ... from e`) to inspect
    the underlying error (YAMLError, OSError, ValidationError, etc.).
    """


class ClientBrandingNotFoundError(LookupError):
    """Raised when a named client's branding configuration does not exist."""


class BrandingConfigError(ValueError):
    """Raised when a branding configuration entry has the wrong shape.

    The message names the entry, for example ``page_margins.left`` or
    ``footer.page_number_format``, and the value that was given.
    """


class BrandingColorError(BrandingConfigError):
    """Raised when a branding ``colors`` entry cannot be read as a colour.

    The message names the ``colors.<key>`` entry and its value. Accepted forms
    are those matplotlib accepts for charts: names (``"navy"``,
    ``"tab:blue"``), hex with or without alpha (``"#abc"``, ``"#13293D80"``)
    and RGB(A) tuples of floats in 0-1, plus the ``"0x13293D"`` strings and
    integers that ReportLab's ``HexColor`` reads.
    """


class ClientBrandingManager:
    """
    Manages client branding configurations for reports.
    Handles logos, colors, fonts, and styling preferences.
    """

    def __init__(self, config_dir: Optional[Path] = None):
        """
        Initialize the branding manager.
        
        Args:
            config_dir: Directory containing branding configuration files
        """
        self.config_dir = config_dir or Path.home() / ".siege_utilities" / "branding"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self._load_branding_templates()

    def _load_branding_templates(self):
        """Load predefined branding templates."""
        self.branding_templates = {
            'siege_analytics': {
                'name': 'Siege Analytics',
                'colors': {
                    'primary': '#1D365D',
                    'secondary': '#4A90E2',
                    'accent': '#FF6B35',
                    'text_color': '#1A1A1A',
                    'header_footer_text_color': '#666666',
                    'background': '#F6F6F6'
                },
                'fonts': {
                    'default_font': 'Helvetica',
                    'h1': {'font_size': 24, 'leading': 28},
                    'h2': {'font_size': 18, 'leading': 22},
                    'h3': {'font_size': 16, 'leading': 20},
                    'BodyText': {'font_size': 11, 'leading': 14}
                },
                'logo': {
                    'image_url': 'https://siegeanalytics.com/logo.png',
                    'width': 1.5,
                    'height': 0.6
                },
                'header': {
                    'left_text': 'Siege Analytics Report',
                    'right_text': 'Professional Analytics Solutions'
                },
                'footer': {
                    'left_text': 'Prepared by: Siege Analytics',
                    'right_text': 'www.siegeanalytics.com',
                    'page_number_format': 'Page %s'
                },
                'page_margins': {
                    'top': 1.0,
                    'bottom': 1.0,
                    'left': 0.75,
                    'right': 0.75
                }
            },
            'masai_interactive': {
                'name': 'Masai Interactive',
                'colors': {
                    'primary': '#0077CC',
                    'secondary': '#EEEEEE',
                    'accent': '#FF6B35',
                    'text_color': '#333333',
                    'header_footer_text_color': '#666666',
                    'background': '#FFFFFF'
                },
                'fonts': {
                    'default_font': 'Liberation-Serif',
                    'h1': {'font_size': 24, 'leading': 28},
                    'h2': {'font_size': 18, 'leading': 22},
                    'h3': {'font_size': 14, 'leading': 18},
                    'BodyText': {'font_size': 12, 'leading': 14}
                },
                'logo': {
                    'image_url': 'https://masaiinteractive.com/wp-content/uploads/2023/02/Masai-Logo-2023.png',
                    'width': 1.5,
                    'height': 0.6
                },
                'footer_logo': {
                    'image_url': 'https://masaiinteractive.com/wp-content/uploads/2024/02/cropped-Masai-Logo-Abbreviated4.png',
                    'width': 0.5,
                    'height': 0.2
                },
                'header': {
                    'left_text': 'Masai Interactive Report',
                    'right_text': 'Creative Digital Solutions'
                },
                'footer': {
                    'left_text': 'Prepared by: Masai Interactive',
                    'right_text': 'www.masaiinteractive.com',
                    'page_number_format': 'Page %s'
                },
                'page_margins': {
                    'top': 1.0,
                    'bottom': 1.0,
                    'left': 1.0,
                    'right': 1.0
                }
            },
            'hillcrest': {
                'name': 'Hillcrest Children & Family Center',
                'colors': {
                    'primary': '#1E3A5F',
                    'secondary': '#2E7D32',
                    'accent': '#E74C3C',
                    'text_color': '#1A1A1A',
                    'header_footer_text_color': '#666666',
                    'background': '#FFFFFF'
                },
                'fonts': {
                    'default_font': 'Helvetica',
                    'h1': {'font_size': 24, 'leading': 28},
                    'h2': {'font_size': 18, 'leading': 22},
                    'h3': {'font_size': 14, 'leading': 18},
                    'BodyText': {'font_size': 11, 'leading': 14}
                },
                'logo': {
                    'image_url': 'https://hillcrestchildren.org/logo.png',
                    'width': 1.5,
                    'height': 0.6
                },
                'header': {
                    'left_text': 'Google Analytics Report',
                    'right_text': 'Hillcrest Children & Family Center'
                },
                'footer': {
                    'left_text': 'Prepared by: Masai Interactive / Siege Analytics',
                    'right_text': 'hillcrestchildren.org',
                    'page_number_format': 'Page %s'
                },
                'page_margins': {
                    'top': 1.0,
                    'bottom': 1.0,
                    'left': 0.75,
                    'right': 0.75
                }
            },
            # elect.info was unreachable when this template was seeded
            # (2026-04-24). Colors / fonts / logo are civic-tech placeholders —
            # swap in real brand assets when the site is up.
            'elect_info': {
                'name': 'ElectInfo',
                'colors': {
                    'primary': '#0B3D91',
                    'secondary': '#D32F2F',
                    'accent': '#FFB300',
                    'text_color': '#1A1A1A',
                    'header_footer_text_color': '#555555',
                    'background': '#FFFFFF',
                },
                'fonts': {
                    'default_font': 'Helvetica',
                    'h1': {'font_size': 24, 'leading': 28},
                    'h2': {'font_size': 18, 'leading': 22},
                    'h3': {'font_size': 14, 'leading': 18},
                    'BodyText': {'font_size': 11, 'leading': 14},
                },
                'logo': {
                    'image_url': 'https://elect.info/logo.png',
                    'width': 1.5,
                    'height': 0.6,
                },
                'header': {
                    'left_text': 'ElectInfo Analysis',
                    'right_text': 'Political & Civic Analytics',
                },
                'footer': {
                    'left_text': 'Prepared by: ElectInfo',
                    'right_text': 'elect.info',
                    'page_number_format': 'Page %s',
                },
                'page_margins': {
                    'top': 1.0,
                    'bottom': 1.0,
                    'left': 0.75,
                    'right': 0.75,
                },
            },
        }

        # Design tokens are owned by the theming layer (``reporting/theming``),
        # which is the single source of truth for brand colour/typography
        # tokens (#2144). Every bundled theme is registered here as a branding
        # template *derived from that artifact* via ``Theme.to_branding_config``,
        # so a themed brand's colours and fonts are read from
        # ``tokens/<name>.theme.json`` rather than hand-copied into this file.
        # A token-backed entry takes precedence over any hand-maintained
        # template of the same slug, so the token artifact — not a local copy —
        # is authoritative. This is the clean brand source downstream profiles
        # (e.g. the elect.info PDF profile, #1165) consume.
        for theme_name in list_themes():
            self.branding_templates[theme_name] = get_theme(theme_name).to_branding_config()

    def create_client_branding(self, client_name: str, branding_config: Dict[str, Any]) -> Path:
        """
        Create a new client branding configuration.
        
        Args:
            client_name: Name of the client
            branding_config: Branding configuration dictionary
            
        Returns:
            Path to the created configuration file
        """
        try:
            # Validate required fields
            required_fields = ['name', 'colors', 'fonts']
            for field in required_fields:
                if field not in branding_config:
                    raise ValueError(f"Missing required field: {field}")
            
            # Create client directory
            client_dir = self.config_dir / _slugify_client_name(client_name)
            client_dir.mkdir(exist_ok=True)
            
            # Create branding config file
            config_file = client_dir / f"{_slugify_client_name(client_name)}_branding.yaml"
            
            with atomic_write_path(config_file) as tmp:
                with open(tmp, 'w', encoding='utf-8') as f:
                    yaml.dump(branding_config, f, default_flow_style=False, indent=2)

            log.info(f"Created branding configuration for {client_name}: {config_file}")
            return config_file

        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
            log.error(f"Error creating branding configuration for {client_name}: {e}")
            raise

    def get_client_branding(self, client_name: str) -> Dict[str, Any]:
        """
        Get branding configuration for a specific client.

        Args:
            client_name: Name of the client

        Returns:
            Branding configuration dictionary.

        Raises:
            ClientBrandingNotFoundError: If no branding configuration exists.
            ClientBrandingError: If loading fails for another reason.
        """
        try:
            # Resolve through the same slug as the disk lookup so a display
            # name ("Siege Analytics") reaches the slug-keyed template
            # (siege_analytics). Return a deep copy: the templates are shared
            # state and a caller that edits the result must not mutate them.
            slug = _slugify_client_name(client_name)
            if slug in self.branding_templates:
                return copy.deepcopy(self.branding_templates[slug])

            client_dir = self.config_dir / _slugify_client_name(client_name)
            if client_dir.exists():
                for config_file in client_dir.glob("*_branding.yaml"):
                    with open(config_file, 'r', encoding='utf-8') as f:
                        config = yaml.safe_load(f)
                        log.info(f"Loaded branding configuration from {config_file}")
                        return config

            raise ClientBrandingNotFoundError(
                f"No branding configuration found for client: {client_name}"
            )

        except (ClientBrandingNotFoundError, ClientBrandingError):
            raise
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
            raise ClientBrandingError(
                f"Error loading branding configuration for {client_name}: {e}"
            ) from e

    def update_client_branding(self, client_name: str, updates: Dict[str, Any]) -> None:
        """
        Update an existing client branding configuration.

        Args:
            client_name: Name of the client
            updates: Dictionary of updates to apply

        Raises:
            ClientBrandingNotFoundError: If no existing branding exists.
            ClientBrandingError: If the update fails.
        """
        current_config = self.get_client_branding(client_name)

        try:
            for key, value in updates.items():
                if isinstance(value, dict) and key in current_config:
                    current_config[key].update(value)
                else:
                    current_config[key] = value

            client_dir = self.config_dir / _slugify_client_name(client_name)
            config_file = client_dir / f"{_slugify_client_name(client_name)}_branding.yaml"

            with atomic_write_path(config_file) as tmp:
                with open(tmp, 'w', encoding='utf-8') as f:
                    yaml.dump(current_config, f, default_flow_style=False, indent=2)

            log.info(f"Updated branding configuration for {client_name}")

        except (ClientBrandingNotFoundError, ClientBrandingError):
            raise
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
            raise ClientBrandingError(
                f"Error updating branding configuration for {client_name}: {e}"
            ) from e

    def list_clients(self) -> List[str]:
        """
        List all available client branding configurations.
        
        Returns:
            List of client names
        """
        clients = list(self.branding_templates.keys())
        
        # Add custom clients
        if self.config_dir.exists():
            for client_dir in self.config_dir.iterdir():
                if client_dir.is_dir():
                    client_name = client_dir.name.replace('_', ' ').title()
                    if client_name not in clients:
                        clients.append(client_name)
        
        return sorted(clients)

    def delete_client_branding(self, client_name: str) -> None:
        """
        Delete a client branding configuration.

        Args:
            client_name: Name of the client to delete

        Raises:
            ClientBrandingError: If attempting to delete a predefined template.
            ClientBrandingNotFoundError: If no configuration exists for the client.
        """
        try:
            if _slugify_client_name(client_name) in self.branding_templates:
                raise ClientBrandingError(
                    f"Cannot delete predefined template: {client_name}"
                )

            client_dir = self.config_dir / _slugify_client_name(client_name)
            if not client_dir.exists():
                raise ClientBrandingNotFoundError(
                    f"No branding configuration found for {client_name}"
                )

            shutil.rmtree(client_dir)
            log.info(f"Deleted branding configuration for {client_name}")

        except (ClientBrandingNotFoundError, ClientBrandingError):
            raise
        except OSError as e:
            raise ClientBrandingError(
                f"Error deleting branding configuration for {client_name}: {e}"
            ) from e

    def create_branding_from_template(self, client_name: str, template_name: str, 
                                    customizations: Optional[Dict[str, Any]] = None) -> Path:
        """
        Create client branding from a predefined template.
        
        Args:
            client_name: Name of the new client
            template_name: Name of the template to use
            customizations: Optional customizations to apply
            
        Returns:
            Path to the created configuration file
        """
        try:
            if template_name not in self.branding_templates:
                raise ValueError(f"Template '{template_name}' not found")
            
            # Deep copy the template: a shallow copy shares the nested dicts
            # (colors, fonts …), so the per-client customisations below would
            # write straight into the built-in template.
            branding_config = copy.deepcopy(self.branding_templates[template_name])
            branding_config['name'] = client_name
            
            # Apply customizations
            if customizations:
                for key, value in customizations.items():
                    if isinstance(value, dict) and key in branding_config:
                        branding_config[key].update(value)
                    else:
                        branding_config[key] = value
            
            return self.create_client_branding(client_name, branding_config)
            
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
            log.error(f"Error creating branding from template: {e}")
            raise

    def validate_branding_config(self, branding_config: Dict[str, Any]) -> List[str]:
        """
        Validate a branding configuration.
        
        Args:
            branding_config: Branding configuration to validate
            
        Returns:
            List of validation errors (empty if valid)
        """
        errors = []
        
        # Check required fields
        required_fields = ['name', 'colors', 'fonts']
        for field in required_fields:
            if field not in branding_config:
                errors.append(f"Missing required field: {field}")
        
        # Check colors
        if 'colors' in branding_config:
            required_colors = ['primary', 'text_color']
            for color in required_colors:
                if color not in branding_config['colors']:
                    errors.append(f"Missing required color: {color}")
        
        # Check fonts
        if 'fonts' in branding_config:
            required_fonts = ['default_font']
            for font in required_fonts:
                if font not in branding_config['fonts']:
                    errors.append(f"Missing required font: {font}")
        
        # Check logo configuration
        if 'logo' in branding_config:
            logo_config = branding_config['logo']
            if 'image_url' not in logo_config:
                errors.append("Logo configuration missing image_url")
        
        return errors

    def export_branding_config(self, client_name: str, export_path: Path) -> None:
        """
        Export a client branding configuration to a file.

        Args:
            client_name: Name of the client
            export_path: Path where to export the configuration

        Raises:
            ClientBrandingNotFoundError: If no branding configuration exists.
            ClientBrandingError: If the export fails.
        """
        branding_config = self.get_client_branding(client_name)

        try:
            if export_path.suffix.lower() in ['.yaml', '.yml']:
                with open(export_path, 'w', encoding='utf-8') as f:
                    yaml.dump(branding_config, f, default_flow_style=False, indent=2)
            elif export_path.suffix.lower() == '.json':
                with open(export_path, 'w', encoding='utf-8') as f:
                    json.dump(branding_config, f, indent=2)
            else:
                export_path = export_path.with_suffix('.yaml')
                with open(export_path, 'w', encoding='utf-8') as f:
                    yaml.dump(branding_config, f, default_flow_style=False, indent=2)

            log.info(f"Exported branding configuration for {client_name} to {export_path}")

        except (ClientBrandingNotFoundError, ClientBrandingError):
            raise
        except (OSError, ValueError, TypeError) as e:
            raise ClientBrandingError(
                f"Error exporting branding configuration for {client_name}: {e}"
            ) from e

    def import_branding_config(self, import_path: Path, client_name: Optional[str] = None) -> None:
        """
        Import a branding configuration from a file.

        Args:
            import_path: Path to the configuration file
            client_name: Name for the client (if not specified in config)

        Raises:
            ValueError: If the file format is unsupported or validation fails.
            ClientBrandingError: If the import fails.
        """
        try:
            if import_path.suffix.lower() in ['.yaml', '.yml']:
                with open(import_path, 'r', encoding='utf-8') as f:
                    branding_config = yaml.safe_load(f)
            elif import_path.suffix.lower() == '.json':
                with open(import_path, 'r', encoding='utf-8') as f:
                    branding_config = json.load(f)
            else:
                raise ValueError(f"Unsupported file format: {import_path.suffix}")

            errors = self.validate_branding_config(branding_config)
            if errors:
                raise ValueError(f"Invalid branding configuration: {errors}")

            if client_name:
                branding_config['name'] = client_name
            elif 'name' not in branding_config:
                branding_config['name'] = import_path.stem

            self.create_client_branding(branding_config['name'], branding_config)

        except (ClientBrandingError, ValueError):
            raise
        except (OSError, KeyError, TypeError, yaml.YAMLError) as e:
            raise ClientBrandingError(
                f"Error importing branding configuration: {e}"
            ) from e

    def get_branding_summary(self, client_name: str) -> Dict[str, Any]:
        """
        Get a summary of a client's branding configuration.
        
        Args:
            client_name: Name of the client
            
        Returns:
            Dictionary containing branding summary
        """
        try:
            branding_config = self.get_client_branding(client_name)

            return {
                'client_name': branding_config.get('name', client_name),
                'colors': list(branding_config.get('colors', {}).keys()),
                'fonts': list(branding_config.get('fonts', {}).keys()),
                'has_logo': 'logo' in branding_config,
                'has_footer_logo': 'footer_logo' in branding_config,
                'page_margins': branding_config.get('page_margins', {}),
                'header_text': branding_config.get('header', {}).get('left_text', ''),
                'footer_text': branding_config.get('footer', {}).get('left_text', '')
            }

        except (ClientBrandingNotFoundError, ClientBrandingError):
            raise
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
            raise ClientBrandingError(
                f"Error getting branding summary for {client_name}: {e}"
            ) from e
