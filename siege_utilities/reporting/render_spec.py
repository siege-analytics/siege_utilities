"""Per-channel render resolution for charts (``RenderSpec``).

A chart is a channel-free description; the *channel* decides pixels-per-inch,
canvas size, byte budget and format. A themed bar reads differently in an
email client (large inline image, no byte ceiling) than in an MMS (carrier
size cap, smaller canvas), yet both come from the same figure.

``RenderSpec`` carries those per-channel knobs and owns the one piece of
behaviour that cannot live in the caller: honouring a hard byte cap. Its
``save_figure`` saves a matplotlib figure, and if the result is over the cap it
degrades the DPI **once** and, if still over, drops the file and returns
``None`` rather than ship an oversized image that fails at the carrier. The
caller then falls back (e.g. to text).

This is additive and entirely opt-in: nothing in the existing chart path
constructs or requires a ``RenderSpec``. Pass one to a chart method that
accepts it to route through the byte-aware save; omit it and behaviour is
unchanged.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional, Tuple

log = logging.getLogger(__name__)

# Built-in channel profiles. ``mms`` is the default and the only capped
# channel; ``email`` clients render large inline images, so it is uncapped.
_MMS_DPI = 100
_MMS_FIGSIZE = (6.0, 3.2)
_MMS_BYTE_CAP = 500_000

_EMAIL_DPI = 200
_EMAIL_FIGSIZE = (7.5, 4.2)

# How far a single degrade step drops the DPI, and the floor it will not cross.
_DEGRADE_DPI_STEP = 30
_MIN_DPI = 72


@dataclass(frozen=True)
class RenderSpec:
    """Per-channel render resolution: DPI, canvas size, byte cap and format.

    Attributes:
        channel: Channel name (e.g. ``"mms"`` or ``"email"``). Informational.
        dpi: Dots per inch the figure is saved at.
        figsize: ``(width, height)`` in inches for a single panel. A facet grid
            scales the width by the number of columns.
        byte_cap: Hard maximum output size in bytes, or ``None`` for uncapped.
            Only ``save_figure`` enforces it (degrade-DPI-once-then-drop).
        fmt: Image format passed to ``savefig`` (default ``"png"``).
    """

    channel: str
    dpi: int
    figsize: Tuple[float, float]
    byte_cap: Optional[int]
    fmt: str = "png"

    @classmethod
    def for_channel(cls, channel: str) -> "RenderSpec":
        """Return the built-in profile for ``channel``.

        ``"email"`` is a larger, higher-DPI, uncapped canvas. Everything else
        — including ``"mms"``, an empty string and any unknown channel — maps
        to the MMS profile (smaller canvas, carrier byte cap), so an unknown
        channel fails safe toward the capped, honest-drop behaviour rather
        than silently shipping an uncapped image.
        """
        ch = (channel or "mms").strip().lower()
        if ch == "email":
            return cls("email", dpi=_EMAIL_DPI, figsize=_EMAIL_FIGSIZE,
                       byte_cap=None, fmt="png")
        return cls("mms", dpi=_MMS_DPI, figsize=_MMS_FIGSIZE,
                   byte_cap=_MMS_BYTE_CAP, fmt="png")

    def save_figure(self, fig, output_path) -> Optional[str]:
        """Save ``fig`` to ``output_path``, honouring ``byte_cap``.

        Saves at ``self.dpi``. When ``byte_cap`` is set and the file exceeds
        it, the DPI is dropped by one step (never below ``72``) and the figure
        is re-saved. If it is *still* over the cap the file is removed and
        ``None`` is returned — an oversized image is never shipped. With no cap
        (or a comfortably small figure) the saved path is returned.

        The figure is not closed here; the caller owns its lifecycle.

        Args:
            fig: A matplotlib ``Figure``.
            output_path: Destination path (``str`` or ``os.PathLike``).

        Returns:
            The saved path as ``str``, or ``None`` if the result could not be
            brought under the byte cap.
        """
        out = os.fspath(output_path)
        parent = os.path.dirname(out)
        if parent:
            os.makedirs(parent, exist_ok=True)

        fig.savefig(out, format=self.fmt, bbox_inches="tight", dpi=self.dpi)

        if self.byte_cap and os.path.getsize(out) > self.byte_cap:
            degraded_dpi = max(_MIN_DPI, self.dpi - _DEGRADE_DPI_STEP)
            fig.savefig(out, format=self.fmt, bbox_inches="tight", dpi=degraded_dpi)
            if os.path.getsize(out) > self.byte_cap:
                try:
                    os.remove(out)
                except OSError:
                    log.warning("could not remove over-cap render %s", out)
                log.info(
                    "render for channel %s over byte cap (%d) after degrade; dropped",
                    self.channel, self.byte_cap,
                )
                return None
        return out
