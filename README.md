# Nirik

Nirik's third start. Two parts so far: the **test bench**, where the symbol
format is being worked out (this is where the work is), and a Blender add-on
that makes **generated layers**. The add-on doesn't read symbol files.

## Generated layers, in Blender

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

### Use

`make link` once, then in Blender: Edit ▸ Preferences ▸ Add-ons, tick
**Nirik**. Select a Grease Pencil object; the **Nirik** tab is in the
3D view's sidebar (N).

## The test bench

A small window of its own, without Blender, that opens a symbol's files
(format: `Flank/format/symbol-object-draft-2.md`) to show how the data
flows, what each step costs and whether anything is lost. It is not an
animation program. Only source curves can be edited; what is drawn from them
can't be touched. Select a piece to swap it for another symbol. It opens
the last folder it had open (Libre Heart is in
`Bronyversary/libre_heart/puppet`). It can also show Flank's output
(draft 0) as it is, read-only. Saving stops
and asks when a file was changed outside the window. It needs `PySide6-Essentials` in `.venv`:
`.venv/bin/python -m bench [FOLDER]`.

## Layout

| Folder | What |
|---|---|
| `nirik/core/` | No Blender: `grow.py` grows a Bézier island, `symbol.py` reads, places and saves a symbol's files, `flash.py` reads a puppet converted from Flash (edges, masks, colour effects, tweens). Tested in `tests/`. |
| `nirik/bridge/` | The only code touching Blender data: settings on the object, reading and writing layers, live updates. |
| `nirik/ui/` | The sidebar panel. |
| `bench/` | The test bench: `canvas.py` the picture and the mouse, `app.py` the window, tree and report. |
| `assets/` | The characters, and these are the originals: `eye`, a small made-up test. Characters live with their projects (Libre: `Bronyversary/libre_heart/puppet`). |
| `devtools/` | `from_flank.py`: makes a character from Flank ours, once (Flank's draft 0 → draft 2, in a new folder). |

## Not yet

In the bench: editing or saving Flash puppets, shape tweens, gradients, art brushes. In Blender: symbols;
generators reaching across objects; open strokes; more than the current frame
of animated sources.
