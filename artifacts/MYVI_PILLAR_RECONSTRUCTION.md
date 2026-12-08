# MYVI GEN2 pillar cover — surface reconstruction candidate

The user confirmed millimetres and requested the complete cover, including back surfaces and mounting geometry. The candidate represents all **nondegenerate scanned** surfaces; complete capture and original design intent cannot be established from this scan alone.

Job: `1d46c9be071d432a8e2d585994fe11c8`. Open http://127.0.0.1:8300, refresh the dashboard, and select **MYVI GEN2 PILLAR COVER.ply**.

## Measured result

| Item | Result |
| --- | --- |
| Original scan | 821,044 triangles |
| Fitted curved patches | 2,145 |
| Captured scan surface area fitted | 99.381% |
| Remaining measured area retained as source facets | 0.619% / 6,175 triangles |
| Zero-area triangles excluded | 198 |
| Exported CAD faces after trim subdivision | 9,150 |
| Independent STEP re-import | Valid |
| Watertight CAD solids | 0 — surface compound |

Every nondegenerate source triangle is accounted for by a fitted region or a retained source facet: 814,671 + 6,175 = 820,846. This accounting does **not** prove missing scan surfaces or design features have been recovered.

| Sampled deviation, no registration | RMS | P95 | Maximum |
| --- | --- | --- | --- |
| Scan → tessellated CAD | 0.0652 mm | 0.1496 mm | 0.3351 mm |
| Tessellated CAD → scan | 0.0678 mm | 0.1534 mm | 0.3627 mm |

Each direction uses 5,000 deterministic area-weighted samples. The validated CAD preview uses 0.05 mm tessellation tolerance. These are sampled diagnostics, not certified error bounds; the initial 0.3 mm chart fit setting is not a maximum final part tolerance.

## Transfer validity correction

The first STEP transfer failed validity checks on four faces with inner trim loops. Those four UV domains were subdivided into 297 exact curved faces **on the same fitted surfaces**, preserving holes and area. This is topological subdivision, not flattening or filling. The full corrected STEP was independently re-imported and validated: 9,150 faces, zero solids, 35,398.8757 mm² surface area. Geometry validity alone does not establish seam closure, absence of interference, or manufacturability.

The original SHA-256 remains `6f5008bd6302e136cf96ab6a5ae2d812ad10857057b4ddd5bc5f4ee31bc29253`.

## Manual review still required

- Inspect the CAD overlay and deviation display, especially edges, back surfaces, disconnected components, and mounting regions.
- Remaining source facets are explicitly unresolved; they are not reconstructed mounting features.
- Independent patch seams can have gaps or overlaps. This is not a stitched solid, a native Geomagic feature tree, or a certified complete cover.
- No unscanned geometry, thickness, design dimensions, or semantic mounting functions were invented.
- After review, choose **I reviewed the CAD · enable export**, download STEP, and import it into Geomagic Design X 2022 for seam stitching and further feature work. Import inside the Geomagic UI has not yet been tested.

The reconstruction and validation are complete for this **candidate**. The job intentionally remains `cad_review`; no approval was supplied on the user's behalf.

Downloads in the dashboard: `surface_patches.json` (Bezier control nets and measured trims), `reconstruction_report.json` (statistics, deviations, and validation). Generated files remain under `data/<job-id>/`; the original PLY is preserved separately.

Preview: [surface overlay](pillar-reconstruction.png), [deviation display](pillar-reconstruction-deviation.png).
