# Parallax Scene Packs

## Delainey

Pixel-art scenes and sprites drawn from the *Delainey* cover — night-teal skies, rust canyon walls with painted strata, the teal river and its cream path, and the print grain of the artwork.

| Scene | Sprite | Notes |
|---|---|---|
| `00_cover` | — | The real cover reduced to pixel art; static title / end card (no moons, no HUD) |
| `01_canyon_night` | wanderer | Mesas, canyon walls, riverside path |
| `02_river_run` | canoe | Cliffs dropping into the river, reeds |
| `03_mesa_dusk` | wanderer | Orange dusk glow, buttes and hoodoos |
| `04_moonlit_rim` | wanderer | Deep star field, natural rock arches |
| `05_river_dawn` | canoe | Brighter dawn river with sandbars (climax) |

The skies have no moons painted in — the three moons are drawn live by `parallax_orbits.OrbitOverlay` from the beat-synced three-body choreography made by `orbit_visualizer`, so they orbit and collide on the beat and pass behind the scenery.

```bash
python packs/delainey_pack.py          # (re)build scenes + sprites into packs/delainey/
```

Scene changes can follow a song's sections with `--scene-schedule` (below).

## Engine features used by packs

All available from `parallax_cli.py` for any scene folder:

| Option | What it does |
|---|---|
| `--scene-schedule 0:0,5.9:1,…` | Change scenes at given times (seconds:scene index) instead of every N beats |
| `--transition-beats N` | Bayer-dithered dissolve over the N beats before each scene change |
| `--orbit FILE.npz` | Draw pixel moons from an orbit_visualizer choreography, behind the scenery |

Per-scene settings live in an optional `scene.json` inside each scene folder:

```json
{ "sprite": "_sprite.png", "sprite_frames": 6, "orbit": true, "hud": true }
```

A scene's `_sprite.png` replaces the global `--sprite` while that scene is on screen.
