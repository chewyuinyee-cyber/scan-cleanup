# YUINSWORKS AI CAD — Phase 1

Local Windows 11 scan analysis and CAD reconstruction prototype for Geomagic Design X 2022, with an experimental full-scan surface fitting extension. **No FreeCAD dependency.** The original FreeCAD/FCStd design was replaced at the user's request. Geomagic is the review/editing destination; CadQuery/OpenCascade is an internal geometry library, not another desktop CAD application.

## Run on this PC

Dependencies and the dashboard have been installed locally in this project. Double-click **start.bat**, then visit **http://127.0.0.1:8300**. Keep the console open; Ctrl+C stops the service. A browser is the Windows dashboard; this is not a packaged native EXE.

For a fresh installation, from PowerShell in this directory:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
.\start.bat
```

Internet access and an existing Python with pip are needed during setup. The script downloads project-local Python 3.12, Node 22.16, Python packages, and npm packages. It does not install FreeCAD or modify Geomagic or other YUINSWORKS apps. No administrator rights are needed. Allow several GB of disk space for Open3D/CAD libraries and scans. Initial environment inspection found Python 3.14 rather than the stated 3.12; the project-local 3.12 runtime avoids compatibility issues.

## Workflow

1. Drop an STL, OBJ, or triangle-mesh PLY into the library (200 MiB and 2 million triangle limits). The original file is saved verbatim with a SHA-256 hash. External OBJ textures/material packages are outside scope.
2. Wait for a separate worker process to analyze it. Inspect dimensions, bounds, topology, and detected planes. Viewer: left drag rotates, wheel zooms, right drag pans.
3. Select a plane. Its green outline shows the measured convex footprint; the arrow shows the positive extrusion direction. Plane dimensions, area, and fit RMS use the original scan coordinate units.
4. Explicitly confirm mm/cm/m/inch. Enter a **user-specified thickness in mm**. The system does not infer wall thickness. Generate the reference feature.
5. Compare the amber CAD overlay and optional deviation points. Inspect the JSON plan. Change thickness or units and generate again if needed; a rebuild revokes prior approval.
6. Approve the generated CAD to unlock STEP download. JSON parameters remain available for inspection. Use Geomagic's File/Open or import command to load the STEP, checking units/orientation and comparing with the original scan. STEP exports are in mm.

The included `examples/synthetic-plate-mm.stl` is a **synthetic test plate**, 80 × 40 × 4 mm, rotated in space. It is not an automotive scan or a claimed reconstruction result.

## Implemented scope and limitations

Implemented: mesh upload, persistent library/SQLite statuses, background process workers, 3D viewer, dimensions/bounding box/triangle count, watertightness/winding/component/degenerate triangle checks, Open3D RANSAC planes, plane selection and measurements, explicit units, allowlisted JSON planner, partial planar CAD generation, editable thickness through regeneration, STEP export, original/plan/log downloads, unsigned scan-to-CAD deviation and review-gated export.

The original planar CAD feature is a **convex measured plane footprint extruded by a user-entered thickness**. It is never generated from the overall scan bounding box. It can bridge holes, concavities, and disconnected coplanar regions. It is a reference feature, not automatic reconstruction of a full bracket, clip, trim panel, or dashboard. Review the footprint before generating. Normal direction comes from plane fitting and can point either way; inspect the arrow.

Plane detection area-samples up to 60,000 points, uses a distance threshold of 0.1% of scan diagonal, and finds up to eight planes. This is a heuristic: small features, noise, curved scans, and sparse support can yield missed or spurious planes. Integrity checks do not certify manifoldness, self-intersection freedom, or manufacturability. STL duplicate vertices are merged in memory for topology analysis only.

Deviation: 5,000 deterministic area-weighted scan samples to nearest triangles on the generated CAD surface, in mm, without alignment. CAD tessellation tolerance is 0.1 mm. RMS/P95/max and blue-to-red sample colors are approximate, unsigned, one-way diagnostics. This does not measure bidirectional coverage or prove the part is reconstructed. A partial reference model normally has high deviations elsewhere on a scan.

STEP transfers B-rep geometry, **not a native Geomagic feature tree**. The application retains measured origin, basis, polygon, units, and thickness in `plan.json` and SQLite, so it can regenerate the feature. FCStd export is intentionally removed. No `.xrl` native project writing, Geomagic Python API, mouse automation, LLM execution, semantic hole/boss recognition, general NURBS reconstruction, or runtime LLM automation is implemented. The experimental extension fits local biquadratic Bezier CAD surfaces; it is not a general-purpose surface reconstruction system. The planner is deterministic and modular; the product name does not imply a trained AI model is connected.

Geomagic Design X **2022.0.0.192** was found at `C:\Program Files\3D Systems\Geomagic Design X 2022.0`. Installation files did not establish a supported Python API. STEP generation is tested with an independent kernel round trip; import in the licensed Geomagic UI still requires the user's manual check. No Geomagic settings/files are changed.


## Experimental complete-scan surface candidate

After Phase 1 passed its tests, a measured surface-fitting extension was added for the uploaded **MYVI GEN2 PILLAR COVER.ply**. The user confirmed **millimetres** and requested the **complete cover**, including captured back surfaces and mounting geometry.

Select the job, confirm reconstruction units, and choose **Reconstruct all scanned surfaces**. The initial threshold is 0.3 mm, a fitting setting rather than a guaranteed tolerance. No wall thickness is required or invented. Local regions use scan connectivity, spatial position, normal direction, and sharp-edge separation. Opposite sides of thin walls are kept separate. Each chart fits scan vertices and triangle centroids to a quadratic height surface, represented as a 3 by 3 Bezier control net. Boundary trims are the union of projected scan triangles, preserving holes rather than using a convex hull or rectangular footprint. Failed charts subdivide; small or unresolved regions retain explicitly counted source facets. Zero-area triangles cannot form valid CAD faces and are excluded with a count.

The output is a **mixed surface compound**, not a stitched watertight CAD solid, a native parametric feature tree, or a certified complete part. Independent patch seams may have gaps or overlaps. Tiny components can be scan debris or real geometry; the system retains them rather than guessing their purpose. Missing scan geometry is not completed. Surface control points and trims are downloadable as `surface_patches.json`; `reconstruction_report.json` gives fitted area, source facet counts, and limitations. These files are inspection/regeneration data; importing edited control nets through the dashboard is not yet implemented.

The preview includes all represented surfaces. Unsigned deviation is measured in **both directions**, using 5,000 samples each without alignment, with 0.05 mm CAD tessellation tolerance. Inspect seams and mounting regions in Geomagic before stitching or solidification. The export remains locked until manual review and approval. This extension uses trusted deterministic geometry fitting, guided by this coding agent; it does not connect a separate trained AI model or execute generated Python.

Long fitting jobs update their progress in the dashboard and job log. No cancellation is implemented yet. Do not restart the server while fitting. A limit of 50,000 unresolved facets stops cases needing manual segmentation rather than exporting an unmanageably large faceted result.

## Scan prep: clean, merge, clean up (before the dashboard)

### Web page (port 8600)

Double-click **scanprep_ui.bat** to open **http://127.0.0.1:8600** in your browser. Keep the console window open while you work. Job data (uploads, cleaned scans and results) is stored in `E:\yuinsworks-scanprep`. To use another folder, set `SCANPREP_DATA` before starting.

1. **Upload.** Drop your scans on the left and order them with ↑. The first scan is the reference. Tick *Remove turntable* if the scan includes the turntable, then click **Clean & align**.
2. **Cut leftover junk.** Click **✂ Cut junk** on a scan. The other scans show in grey for comparison.
   - **✨ Auto-mark junk** marks red the compact lumps that only this scan saw, typically the supports or putty the part stood on, because the other scans saw the part in another pose. It looks for points farther from every other scan than the distance shown, which defaults to 6× the alignment RMS. It then grows each lump down to where it meets the part, stopping at surface the other scans also saw, so the stub goes too. A region larger than 10% of the scan is left alone and reported, because it is more likely real surface that only this scan could see. Always check the red before deleting.
   - **Loops:** left-drag draws a loop. Right-drag rotates, Shift+right-drag pans and the wheel zooms. A loop *marks inside*, *marks outside* or *unmarks inside*, the last one to keep something real. A loop cuts through the whole depth, so turn the view until the junk is clear of the part.
   - **Delete** (the button or your Delete key) removes the red points and keeps you in the tool, so you can deal with every piece. **Undo** (Ctrl+Z) steps back one loop, auto-mark or delete at a time.
   - **Save cuts** saves exactly what disappeared on screen: each point follows its nearest preview point. Then press **Auto realign** on the flagged scans, which are highlighted. Changing the reference scan flags all the others. **Reset cuts** restores the automatic cleanup.
   - **🧹 Remove edge specks (all scans)**, in the Alignment section, removes scan-edge fuzz from every scan in one go. Where the scanner looked at a grazing angle, Revopoint leaves small flaps and stray points floating just off the surface. The step removes two things:
     - tiny groups (≤30 points) farther than 4× the measured scan-to-scan noise from every other scan;
     - a strip of width *trim* (default 0.8 mm) along each scan's own border, but only where another scan measured the same surface away from its own border, so nothing only one scan saw is lost and two scans never trim each other into a gap.

     Larger off-surface regions are kept, such as the edge face of a thin wall that only one scan saw. On the test bracket this removed the edge fuzz and cut the loose debris in the merged mesh from 113 pieces to 16, with no new holes. **Reset cuts** undoes it per scan.
3. **Check the alignment.** Each scan appears in its own colour, with an overlap score. Poor results are marked in red. Rotate the view and look for cleanly interleaved colours, with no doubled walls. For a bad scan, use **Auto realign** (more attempts) or **Manual align**. Manual align shows the other scans in grey and this scan in colour beside them. Click a point on the grey scans, then the same spot on the coloured scan, and repeat 3 or more times on distinct features spread far apart. *Turn scan* rotates the coloured scan's display, which helps with an upside-down scan. The picked points give the starting position and ICP refines it.
4. **Build the merged mesh.** Choose the merge method, hole filling, smoothing and maximum triangles. You can rebuild with other settings without redoing step 1.
   - **🩹 Patch holes** marks every opening in the merged mesh with an orange outline and a dot. Click dots to select holes, or use *Select all up to N mm*, then click **Patch**. Each patch is a fine mesh faired with a thin-plate (biharmonic) solve. The hole edge and the ring of surface around it stay fixed, so the patch carries on the surrounding curvature instead of sitting flat. Automatic filling uses the same patch. Large openings, such as where a support touched or an area the scanner never saw, are smooth guesses, not measured surface. You can patch repeatedly, and rebuilding the mesh starts over from the scans.
5. **Export.** Download the STL and report, or click **Send to CAD dashboard**. That uploads the merged mesh as a new job on port 8300, so `start.bat` must be running.

Each step runs in a separate worker process, so a crash shows as an error on the job without stopping the page. The page is local only: it binds to 127.0.0.1 and rejects write requests that come from other websites. Browser check: `node scripts/scanprep-ui-smoke.mjs <scan1> <scan2>`, run from `frontend` with the server running.

### Command line

`scanprep` takes one or more Revo Scan exports (PLY/OBJ/STL meshes or PLY point clouds, in mm), cleans each, aligns them, fuses them into one mesh and cleans the result. The output fits the dashboard's 2M-triangle limit.

```powershell
.\scanprep.bat top.ply bottom.ply -o merged.stl --remove-plane --view
.\scanprep.bat single.ply -o cleaned.stl        # cleanup only, keeps original triangles
```

You can also drag scan files onto `scanprep.bat`. The output then goes next to the first file as `<name>_merged.stl`.

1. **Clean each scan.** `--remove-plane` removes a turntable or table under the part. A plane is removed only when the whole part sits on one side of it, so the part's own flat faces are kept. Only the main object is kept. A piece is dropped when it is farther from the part than `--max-gap` (default 2.5% of the part's size, at least 1 mm), however big it is. A piece is also dropped when it is smaller than `--min-part` (default 0.5% of the largest piece). Real separate pieces, such as clips, touch or nearly touch the part, so they stay. `--keep-all-pieces` turns the distance rule off. Statistical outliers are also removed from point clouds. The plane step allows a board seen from both sides and some junk under the turntable edge. It removes a thin band whose thickness comes from how flat the surface actually is. The alignment resolution comes from the cleaned part, not the raw scan with its turntable, and it is never finer than the actual point spacing.
2. **Align.** The first file sets the reference position. Each next scan is aligned to everything merged so far, using FPFH features with RANSAC and then multi-scale point-to-plane ICP. Scans need roughly 30% or more shared surface. A fitness below `--min-fitness` is reported as poor and the exit code is 1. However, mostly flat parts can still align wrongly with a decent fitness. **Use `--view` to check the coloured overlay.** `--manual-fallback` (or `--manual`) opens two windows where you Shift+click at least 3 matching points in the same order, then ICP refines the result.
3. **Fuse.** With two or more scans the default is screened Poisson: one blended surface, with the surface trimmed wherever it is farther than `--trim` from real scan points. `--fuse concat` keeps the original triangles, but overlaps are not blended.
4. **Final cleanup.** This removes degenerate and duplicate triangles, non-manifold edges and small parts. It fills holes up to `--fill-holes` (default 5 × voxel). Larger openings are areas the scanner never saw and stay open. `--smooth N` applies Taubin smoothing (off by default). The mesh is decimated above `--max-triangles`.

Each run writes `<output>.report.json` with point counts removed at each step, alignment fitness, RMS and transform for each scan, and final mesh statistics. `--save-intermediate` also saves each cleaned, aligned scan.

Tested on the pillar cover scan, split into two overlapping parts with one rotated and moved, plus noise, a fake turntable and debris. The rotation error was 0.006°, the translation error was 0.006 mm, and the merged surface was within 0.010 mm (mean) of the original. `tests/test_scanprep.py` covers point-cloud merging, single-mesh cleanup and hole filling.

## Project structure

```text
backend/
  main.py         FastAPI, upload, review/export API, worker pool lifecycle
  store.py        SQLite and local job storage
  geometry.py     Trimesh, Open3D, NumPy/SciPy measurements and deviation
  worker.py       Separate-process analysis/CAD job orchestration and logging
  cad.py          Trusted CadQuery operations registry
  surfaces.py     Experimental local Bezier surface fitting and measured trims
frontend/
  src/main.jsx    React dashboard and Three.js viewer
  src/style.css   Dashboard styling
tests/            Geometry, CAD round trip, API and process-worker tests
examples/         Synthetic input scan
data/             Generated at runtime: SQLite, immutable original uploads, previews,
                  plans, STEP, tessellated CAD, results and logs per UUID
```

`data/` stays entirely inside this new application directory. Back it up to preserve jobs. Set `YUINS_DATA` before startup to select another storage directory. Scan data never needs to leave this PC; setup downloads dependencies only. No telemetry or external AI service is configured by this application.

## Development and tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8300
```

Frontend changes require `npm run build` from `frontend` with the local Node directory on PATH; `setup.ps1` does this. `npm run dev` supports Vite development on port 5173 and proxies `/api` to 8300. API docs: http://127.0.0.1:8300/docs.

See [TEST_REPORT.md](TEST_REPORT.md) for executed checks, browser preview, and untested behavior. The optional browser check uses Playwright: install Chromium with `npx playwright install chromium`, keep the API running, and execute `node scripts/ui-smoke.mjs` from `frontend`.

`requirements.txt` declares direct dependencies; `requirements.lock.txt` records the tested environment. Setup uses that lock when present. npm uses `package-lock.json`. Third-party licenses apply to dependencies.

Workers use Windows spawn (two workers). Long jobs do not run on request threads. A restart marks interrupted jobs as errors; use Re-analyze to recover. Logs are available through the review panel and in `data/<job-id>/job.log`. There is no job cancellation, automatic resumable queue, multiuser authentication, or hard per-job time/memory limit yet. Bind to localhost only. For large scans, reduce the mesh externally while retaining your original source.

## Future phases

After evaluating Phase 1 on real scans: robust connected plane boundaries, hole/cylinder detection, measured wall thickness, signed/bidirectional deviation and registration, then additional allowlisted CAD operations for mechanical parts. General curved automotive reconstruction, robust seam stitching, watertight solid recovery and general NURBS need further validated development. Any Geomagic automation requires verified supported integration documentation and separate authorization.

References: [CadQuery installation](https://cadquery.readthedocs.io/en/stable/installation.html), [CadQuery export behavior](https://cadquery.readthedocs.io/en/latest/importexport.html), [Geomagic supported file formats](https://support.geomagic.com/s/article/Supported-File-Formats-in-Design-X?language=en_US), [Open3D documentation](https://www.open3d.org/docs/release/getting_started.html). Current vendor file-format documentation may cover newer releases; it is not proof of every 2022 behavior.
