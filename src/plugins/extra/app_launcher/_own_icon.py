"""jff's icon for the launcher button, one for each mode of the panel."""

from pathlib import Path

from src.shared.theme_mode import DARK, LIGHT

FOLDER = Path(__file__).resolve().parents[4] / "resources" / "icons" / "app_launcher"
# The icon for a light panel is dark itself.
ICONS = {DARK: "jff-start", LIGHT: "jff-start-light"}
