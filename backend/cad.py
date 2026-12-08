"""Allowlisted CAD operations; JSON is data, never executable code."""
import json
from pathlib import Path
import numpy as np


def planar_reference_pad(plan, directory):
    import cadquery as cq
    if plan.get('schema_version') != 1 or plan.get('units') != 'mm':
        raise ValueError('Unsupported plan schema or units')
    polygon = np.asarray(plan['polygon'], dtype=float)
    if polygon.ndim != 2 or polygon.shape[1] != 2 or not 3 <= len(polygon) <= 10000 or not np.isfinite(polygon).all():
        raise ValueError('Invalid footprint')
    thickness = float(plan['thickness_mm'])
    if not np.isfinite(thickness) or not 0 < thickness <= 10000:
        raise ValueError('Invalid thickness')
    u, v, normal = (np.asarray(plan[k], dtype=float) for k in ('u', 'v', 'normal'))
    basis = np.column_stack((u,v,normal))
    if not np.allclose(basis.T@basis,np.eye(3),atol=1e-6) or np.linalg.det(basis)<0.99:
        raise ValueError('Invalid plane frame')
    frame = cq.Plane(origin=tuple(plan['origin']),xDir=tuple(u),normal=tuple(normal))
    model = cq.Workplane(frame).polyline(polygon.tolist()).close().extrude(thickness)
    solid = model.val()
    if not solid.isValid() or len(model.solids().vals()) != 1 or solid.Volume() <= 0:
        raise ValueError('CAD kernel returned an invalid solid')
    directory = Path(directory)
    cq.exporters.export(model,str(directory/'model.step'))
    cq.exporters.export(model,str(directory/'cad.stl'),tolerance=0.1,angularTolerance=0.2)
    result = {'valid':True,'volume_mm3':solid.Volume(),'engine':'CadQuery / OpenCascade'}
    (directory/'cad_result.json').write_text(json.dumps(result))
    return result


OPERATIONS = {'planar_reference_pad': planar_reference_pad}


def generate(plan, directory):
    operation = OPERATIONS.get(plan.get('operation'))
    if operation is None: raise ValueError('Unsupported CAD operation')
    return operation(plan,directory)


def validate_step_transfer(directory, log=lambda message:None):
    """Round-trip gate: never make a failed STEP transfer available for approval."""
    import cadquery as cq
    directory=Path(directory)
    log('Independently re-importing STEP and checking CAD validity')
    imported=cq.importers.importStep(str(directory/'model.step')).val()
    face_count=len(imported.Faces());area=imported.Area()
    repair=False
    subdivision_faces=0
    repaired_count=0
    if not imported.isValid():
        # STEP may invert very small inner trim loops. Subdivide those UV domains
        # on the SAME measured curved surface; do not fill holes or flatten them.
        import shapely
        from shapely.geometry import Polygon
        from .surfaces import _surface,_face
        path=directory/'surface_patches.json'
        if not path.is_file(): raise ValueError('Invalid STEP transfer; no surface provenance for repair')
        patches=json.loads(path.read_text())['patches']
        domains=[(patch,trim) for patch in patches for trim in patch['trims']]
        replacement=[]
        for index,face in enumerate(imported.Faces()):
            if face.isValid(): replacement.append(face);continue
            if index>=len(domains): raise ValueError('Invalid retained source facet in STEP transfer')
            patch,trim=domains[index]
            surface=_surface(np.array(patch['control_points']))
            polygon=Polygon(trim['outer'],trim['holes'])
            original=_face(surface,polygon)
            if abs(original.Area()-face.Area())>max(1e-6,face.Area()*1e-6):
                raise ValueError('STEP face provenance mismatch; export blocked')
            triangles=shapely.constrained_delaunay_triangles(polygon)
            pieces=[_face(surface,triangle) for triangle in triangles.geoms]
            if abs(sum(f.Area() for f in pieces)-original.Area())>max(1e-6,original.Area()*1e-6):
                raise ValueError('Surface subdivision changed measured area; export blocked')
            replacement.extend(pieces);subdivision_faces+=len(pieces);repaired_count+=1
        log(f'Subdividing {repaired_count} problematic trim domains into {subdivision_faces} exact curved faces; holes retained')
        healed=cq.Compound.makeCompound(replacement)
        if not healed.isValid() or abs(healed.Area()-area)>max(.001,area*.0001):
            raise ValueError('Surface subdivision failed validity/area check; export blocked')
        cq.exporters.export(healed,str(directory/'validated.step'))
        log('Re-importing subdivided STEP to verify transfer validity')
        imported=cq.importers.importStep(str(directory/'validated.step')).val()
        if not imported.isValid() or len(imported.Faces())!=len(replacement):
            raise ValueError('Repaired STEP failed re-import validation; export blocked')
        (directory/'validated.step').replace(directory/'model.step')
        # Keep deviation and display tied to the validated export geometry.
        cq.exporters.export(imported,str(directory/'cad.stl'),tolerance=.05,angularTolerance=.2)
        repair=True
    result=dict(valid=True,faces=len(imported.Faces()),solids=len(imported.Solids()),
        area_mm2=imported.Area(),trim_subdivision=repair,
        original_faces=face_count,subdivided_trim_domains=repaired_count,
        exact_curved_subdivision_faces=subdivision_faces)
    (directory/'step_validation.json').write_text(json.dumps(result,indent=2))
    return result
