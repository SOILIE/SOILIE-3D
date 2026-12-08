# Functional-front annotations for the visual review

These annotations describe final placements. They do not rotate, repair, rescale,
or reselect scenes. Original scene digests remain unchanged; new stimulus hashes
and the `functional-fronts-neutral-labels-v3` policy identify the presentation.

| Source | Canonical horizontal front | Conversion to benchmark XY |
| --- | --- | --- |
| SOILIE-3D | +X after per-asset correction in `assets/asset_rotations.csv` | Final world transform applied to +X |
| LayoutGPT / 3D-FRONT | +Z in its Y-up coordinate system | `[sin(theta), cos(theta)]`, theta is the released orientation |
| Infinigen Indoors | +X, tagged `Subpart.Front` | Final asset-root world transform applied to +X |

## Source evidence

- SOILIE `modules/render.py:transform_objects` applies the asset correction then
  bakes it into the mesh. Wall and pair rules rotate this corrected frame.
- LayoutGPT commit `fc31954962553e5b65bf267a904a6930d50b1f5e`,
  `ATISS/scene_synthesis/utils.py:get_textured_objects`, applies the emitted yaw
  with `vertices.dot(R)`. The row-vector +Z transforms to `(sin(theta),0,cos(theta))`.
  The importer maps source X/Z to benchmark X/Y, while box yaw remains `-theta`.
  The upstream [3D-FRONT toolbox](https://github.com/3D-FRONT-FUTURE/3D-FRONT-ToolBox/tree/236c5bd5b66d5ab2ef1e9f70dd3da26a08dad50c)
  `Generator/interface.py:quaternion_to_dir` defaults to `[0,0,1]`;
  `Generator/model.py` uses that direction for furniture, not local +X.
- Infinigen commit `fb7991e06580639202a4687937082cb63e931eb0`,
  `core/tagging.py:CANONICAL_TAG_MEANINGS` assigns Front to maximum local X.
  Bed pillows are placed toward low X and foot bedding toward high X in
  `assets/seating/bed.py`; the chair factory rotates its negative-Y-facing seat
  by +90 degrees; `assets/shelves/simple_desk.py` likewise rotates the working
  depth axis by +90 degrees. These checks establish functional, not arbitrary
  longest-box-axis, directions.

## Review policy

Arrows mean head-to-foot for beds, away from the backrest for seating, toward the
working edge for desks, and toward the accessible face for storage/shelves.
Tables, lamps, rugs and small accessories without an established functional
front receive no arrow and are excluded from facing judgments. An unknown
direction for a marked category aborts packet preparation.

Names and colours share one display vocabulary, separate from the frozen pair
matching rules. Bed subtypes become `bed`, factory names such as `simple_desk`
become `desk`, and spelling variants normalize. Real role differences such as
stools versus backed chairs remain visible. Duplicate instance numbers depend on
position, not source asset IDs. Instructions are in the assigned prompt only;
relative volume numbers appear only for the proportions task.

The same cameras, fit rule, typography, colours and legends apply to both sides.
Panels are independently fitted: absolute canvas size cannot compare physical
size between methods. Matching is not exact inventory identity; judgments concern
objects present, not omitted expected furniture. Geometry itself may reveal a
generator's tendencies, so this is method-name blinding, not guaranteed anonymity.

Validation covers quarter turns and oblique yaw, legacy-to-corrected conversion,
identical cross-source renderings of identical annotated geometry, unknown-axis
rejection, label equivalence, unchanged source digests and immutable image hashes.
Prior votes are never transferred to corrected inputs.

## Checking a numbered object in the operator gallery

In **Check fronts**, locate the number in the original plan, then read the corresponding source entry. The comparison uses the saved generator pose and the arrow endpoints in the sealed source SVG for each view. It also checks that the arrow starts at the projected centre of the numbered object. The displayed direction passes the coordinate check when the difference is at most 0.1 degrees and the start is within 0.05 pixels. These tolerances allow for SVG coordinates rounded to hundredths of a pixel. A coordinate check alone cannot identify a headboard, a backrest or a cabinet opening.

- **LayoutGPT** emits category-labelled boxes and yaw. The private operator lookup binds the original object index, label and box to the selected release row or retained API response. The entry identifies when only the ordered box is available. Visual confirmation of furniture landmarks requires a documented mesh realization using the original retrieval method.
- **Infinigen** saves its asset-root transform. A factory rule explains where a part is normally placed. A check from a native Blender scene identifies the particular assembly and its measured landmarks. The gallery identifies which level of evidence is available for an object.
- **SOILIE-3D** saves the chosen asset, transform and ordered Blender box corners. Where the retained runtime contains the named OBJ and correction entry, **Inspect native asset** shows the mesh and how the proposed front relates to it. The preview identifies any ambiguity in applying the import and correction rotations. An original room render provides another visual check when it can be matched to that exact scene.

Operator source records and generator labels are separate from the frozen reviewer image and rubric.

### Nightstands and side tables

**Placement heading** in the operator gallery shows how the generator rotated an object. On the frozen sheets, a cyan arrow identifies a functional face, such as the side from which a drawer opens. SOILIE can also use its canonical heading for a placement rule even when the mesh has no visible drawer. To test whether a nightstand faces the same way as its bed, compare their two saved headings.

- All 80 SOILIE nightstands in the selected scenes use `night_stand_0004.obj`. Its saved heading agrees with the ordered box corners in every case. The retained mesh has a round top and four legs, with no visible drawer, door or handle distinguishing an access side. **Inspect native asset** opens that mesh.
- All 196 LayoutGPT nightstands have an original category and yaw bound to the selected object. The predictions contain boxes without individual mesh identifiers. The gallery shows the signed model yaw and its bearing in the plan. [LayoutGPT mesh retrieval and rotation](https://github.com/UCSB-AI/LayoutGPT/blob/fc31954962553e5b65bf267a904a6930d50b1f5e/ATISS/scene_synthesis/utils.py)
- The selected Infinigen scenes contain no object labelled nightstand. Their 240 side tables come from two factories that generate a tabletop on legs. The gallery preserves the side-table label and shows its root heading. Neither factory provides a drawer-opening direction.

In SOILIE rooms with both objects, **Check fronts** gives the unsigned heading difference for each numbered bed. Zero degrees means that the nightstand and the bed's head-to-foot axis point the same way. The renderer used for the 10,000-room cohort oriented both objects relative to their nearest walls and omitted a bed–nightstand pair rule. In a room with two beds the gallery reports both angles because the saved layout does not designate a partner.

In the December 8 cohort audit, 107 of the 10,000 rooms contained both objects (58 local bedrooms and 49 Lambda bedrooms). Of the 97 rooms containing exactly one bed and one nightstand, 40 had the same heading, 21 differed by 90°, and 36 differed by 180°. The other ten rooms each contained two beds. In eight of those ten rooms the beds themselves had different headings. The saved transforms and ordered box corners agreed to within 0.01° for all 224 beds and nightstands in the 107 rooms.
