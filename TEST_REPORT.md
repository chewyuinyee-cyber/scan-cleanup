# Phase 1 validation — 2 November 2026

## Experimental curved-scan extension, same date

After Phase 1 was functional, the user requested reconstruction of a real uploaded pillar cover and confirmed mm / complete cover. The surface extension now passes **15 tests**, including actual curved chart fitting with a preserved hole, excessive-distortion rejection, retention of both sides of input geometry, surface worker orchestration, bidirectional deviation, STEP re-import validity, and the manual export gate. The dashboard production build passes.

The real scan produced 2,145 fitted patches covering 99.381% of captured area, with 6,175 explicitly retained source facets and 198 zero-area triangles excluded. Four STEP trim transfer issues were corrected by subdividing the same curved surface domains; the final full STEP independently re-imported as valid with 9,150 CAD faces and zero solids. Measured deviations and remaining review requirements are in [MYVI_PILLAR_RECONSTRUCTION.md](artifacts/MYVI_PILLAR_RECONSTRUCTION.md).

This supersedes the original below statement that no real scan was supplied: a real scan is now exercised. It also adds experimental local biquadratic curved surface fitting, while general NURBS reconstruction, semantic mechanical feature recovery, watertight CAD solid creation, native feature history, and Geomagic UI import remain unimplemented or unverified. No trained AI model is connected.

The full real-scan dashboard was checked in headless Chromium: units restored as mm, CAD and deviation previews loaded without JavaScript errors, reports available, review action visible, and STEP link hidden before approval. Screenshots are linked in the reconstruction report.

## Original Phase 1 record

Environment: Windows 11, project-local Python 3.12.16 and Node 22.16.0. Installed Geomagic target: Design X 2022.0.0.192. CAD generation uses CadQuery 2.6.1 / OpenCascade; FreeCAD is not used.

Validated:

- `setup.ps1`: completed dependency installation, npm clean install, frontend production build, and pytest.
- Backend tests: **11 passed**. Coverage includes STL/OBJ/PLY dimensions/integrity, open mesh detection, rotated and translated measured planes, unit conversion, rejecting point-only/invalid geometry, identical-surface deviation, real solid creation and STEP re-import with expected volume and placement, changed thickness, operation allowlisting, background worker lifecycle, preserved original scan/hash, export approval and invalidation on rebuild, error logs, and local browser origin restrictions.
- `uv pip check`: all 108 installed Python packages compatible.
- npm audit during setup: zero known vulnerabilities reported at the time of validation.
- Browser integration: headless Chromium with software WebGL. Uploaded the synthetic plate through the dashboard, selected mm units, generated a 4 mm reference pad, displayed deviation, rotated/zoomed the viewer, approved CAD and downloaded a valid STEP file. No JavaScript page errors. Screenshot: [dashboard.png](artifacts/dashboard.png).
- Live HTTP: dashboard and `/api/health` returned 200 on localhost port 8300.

Remaining validation limits:

- No real automotive scan was supplied; acceptance on real scan noise, holes, clips, trim, and large files remains untested.
- STEP files were independently re-imported by CadQuery and checked for validity/volume/placement. Import into the licensed Geomagic Design X 2022 UI has **not** been performed.
- No native Geomagic feature tree, Python API integration, desktop EXE installer, curved surface reconstruction, NURBS, or AI-driven recognition is implemented.
- The planar footprint is a convex reference feature and may fill holes/concavities. Its thickness is user-entered. It must not be treated as a complete reverse-engineered part.
- Existing-environment setup was exercised end to end; a clean second Windows machine was not available.

Non-blocking tool output: Vite reports a large Three.js/React bundle (about 746 kB before gzip); pytest reports third-party Dash plugin and Starlette TestClient deprecation warnings. These did not prevent build or execution.

To repeat backend tests: `.\.venv\Scripts\python.exe -m pytest -q`.

To repeat the optional UI check with the server running, from `frontend` with Node on PATH: `npx playwright install chromium`, then `node scripts/ui-smoke.mjs`. It adds a synthetic demonstration job to the local library.
