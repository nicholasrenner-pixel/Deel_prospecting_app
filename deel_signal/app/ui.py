"""Small shared pieces of UI used across pages."""

from __future__ import annotations

from deel_signal.core.models import Temperature

TEMPERATURE_COLOR: dict[Temperature, str] = {
    "HOT": "red", "WARM": "orange", "COLD": "blue", "NURTURE": "green", "DISQUALIFIED": "gray",
}


def temp_badge(t: Temperature) -> str:
    """Markdown badge for a temperature, e.g. ':red-badge[HOT]'."""
    return f":{TEMPERATURE_COLOR[t]}-badge[{t}]"
