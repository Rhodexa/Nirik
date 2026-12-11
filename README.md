# Nirik

Nirik's third start, inside Blender. First piece: **generated layers**.

You draw shapes in a Grease Pencil layer as usual. A generated layer is
made from them automatically and kept up to date as you edit:

- **Outline**: the shapes grown outward by each point's thickness ×
  a weight. Paint thickness per point (Alt+S in Edit Mode, or *Set
  thickness*); a point at 0 makes the line taper away there. Corners stay
  sharp.
- **Copy** (weight 0): the exact same shapes, in another color, so it can
  be masked differently (Libre's dark stripe).

A generated layer is an ordinary layer: put it anywhere in the order, mask
it, use it as a mask. It is locked: it is rewritten from its sources.

## Use

`make link` once, then in Blender: Edit ▸ Preferences ▸ Add-ons, tick
**Nirik**. Select a Grease Pencil object; the **Nirik** tab is in the
3D view's sidebar (N).

`make try` makes `try/mane_live.blend`: a copy of Libre's mane (never the
original) with its outline and dark-stripe layers turned into generated
ones, and `try/before.png` / `try/after.png`.

## Layout

| Folder | What |
|---|---|
| `nirik/core/` | Pure math, no Blender: `grow.py` grows a Bézier island. Tested in `tests/`. |
| `nirik/bridge/` | The only code touching Blender data: settings on the object, reading and writing layers, live updates. |
| `nirik/ui/` | The sidebar panel. |
| `devtools/` | `try_mane.py`, the mane experiment. |
| `old work/` | Blends, converted library and screenshots from Nirik's second start. Not in git. |

## Not yet

Symbols, render groups (slots), swaps; generators reaching across objects;
open strokes; more than the current frame of animated sources.
