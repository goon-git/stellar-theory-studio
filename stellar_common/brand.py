"""Canonical Stellar Theory Studio design tokens (Mowzy sleeve palette) and logo loader."""

from __future__ import annotations

from .paths import asset_path

# Mowzy Split-Tone Vinyl Sleeve palette (sampled from artwork/013_Mowzy.jpg)
# Light matte sleeve-paper rail + dark worn vinyl charcoal workspace.
THEME: dict[str, str] = {
    "bg_deep": "#15171B",      # console & deep charcoal well
    "bg_dark": "#1E2025",      # main worn matte vinyl workspace
    "bg_mid": "#16181C",       # recessed input well
    "bg_lift": "#282B32",      # section bar / raised surface
    "bg_groove": "#3B3E48",    # subtle groove divider
    "rail_bg": "#E8E3DA",      # light sleeve-paper tool selector rail
    "rail_active": "#FAF8F4",  # active tool card on paper rail
    "rail_ink": "#0E1014",     # crisp charcoal ink on paper rail
    "sky": "#7B98CE",          # Mowzy cerulean sky
    "sky_lt": "#B4C6E7",       # Mowzy horizon sky
    "indigo": "#323E78",       # Mowzy deep crescent indigo
    "terracotta": "#D49488",   # Mowzy desert sand (primary CTA)
    "terracotta_lt": "#E2A99E",
    "rust": "#A85249",         # Mowzy distant mesa rust
    "paper": "#E8E3DA",        # Mowzy sleeve badge paper
    "border": "#4F5360",       # crisp hairline border
    "text_bright": "#FAF9F5",  # pure warm white
    "text_main": "#EAE8E2",    # crisp off-white primary
    "text_dim": "#C9C8D0",     # high-contrast secondary/hints
    "text_ghost": "#9A9CA8",   # legible placeholders
    "green": "#7CC28B",        # status ok
    "red": "#E07A70",          # status error
}

_FALLBACK_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
    '<rect x="6" y="6" width="52" height="52" rx="6" fill="none" stroke="currentColor" stroke-width="2.5"/>'
    '<circle cx="32" cy="32" r="14" fill="none" stroke="currentColor" stroke-width="2.5"/>'
    '<rect x="27" y="27" width="10" height="10" fill="currentColor"/>'
    "</svg>"
)


def theme_css_vars() -> str:
    """Render THEME as CSS custom properties inside :root { ... }."""
    lines = [":root {"]
    for key, value in THEME.items():
        css_name = key.replace("_", "-")
        lines.append(f"  --st-{css_name}: {value};")
    lines.append("}")
    return "\n".join(lines)


def load_logo_svg(color: str = "currentColor") -> str:
    """
    Load the vector Stellar Theory pinwheel-coin logo SVG from logo/exports/
    and recolor its strokes/fills to `color` (default: CSS currentColor).
    """
    svg_file = asset_path("logo", "exports", "stellar_theory_logo_white_transparent.svg")
    if svg_file.is_file():
        import re
        svg = svg_file.read_text(encoding="utf-8")
        # Remove fixed giant pixel dimensions so SVG scales cleanly to its CSS box
        svg = re.sub(r'\s+(?:width|height)="[0-9.]+"', "", svg, count=2)
        # Replace hardcoded white fills/strokes with requested color, leaving mask #fff untouched
        svg = svg.replace('fill="#ffffff"', f'fill="{color}"')
        svg = svg.replace('stroke="#ffffff"', f'stroke="{color}"')
        return svg
    return _FALLBACK_LOGO_SVG


def vinyl_sleeve_texture_path():
    """Return path to the canonical dark weathered vinyl sleeve background texture."""
    return asset_path("stellar_studio", "ui", "assets", "vinyl_sleeve_bg.jpg")


def vinyl_sleeve_light_texture_path():
    """Return path to the reversed dark-on-light weathered vinyl sleeve background texture."""
    return asset_path("stellar_studio", "ui", "assets", "vinyl_sleeve_light_bg.jpg")

