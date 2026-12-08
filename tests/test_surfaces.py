import numpy as np
import pytest
import trimesh
from backend.surfaces import fit_chart,reconstruct
from backend.cad import validate_step_transfer


def curved_mesh(hole=False):
    points=[]
    for x in np.linspace(-10,10,21):
        for y in np.linspace(-8,8,17): points.append([x,y,.005*x*x+.003*y*y])
    faces=[]
    for i in range(20):
        for j in range(16):
            if hole and 8<=i<12 and 6<=j<10: continue
            a=i*17+j;b=(i+1)*17+j
            faces.extend([[a,b,b+1],[a,b+1,a+1]])
    return trimesh.Trimesh(points,faces,process=False)


def test_measured_curved_surface_and_hole(tmp_path):
    import cadquery as cq
    mesh=curved_mesh(True)
    shapes,patch=fit_chart(mesh,np.arange(len(mesh.faces)),.02)
    assert patch['fit_max_mm']<.01
    assert len(shapes)==1 and shapes[0].isValid()
    assert len(patch['trims'][0]['holes'])==1
    cq.exporters.export(cq.Compound.makeCompound(shapes),str(tmp_path/'model.step'))
    validation=validate_step_transfer(tmp_path)
    assert validation['valid'] and validation['faces']==1
    imported=cq.importers.importStep(str(tmp_path/'model.step'))
    assert len(imported.faces().vals())==1
    assert imported.val().Area()==pytest.approx(shapes[0].Area(),rel=1e-5)
    # A hole must remain empty; this must not become an untrimmed rectangle.
    assert imported.val().Area()<20*16-10


def test_full_scan_candidate_preserves_both_sides(tmp_path):
    mesh=trimesh.creation.box(extents=[12,8,2])
    report=reconstruct(mesh,tmp_path,tolerance=.1,patch_size=8)
    assert report['valid'] and not report['solid']
    assert report['fitted_source_faces']+report['unresolved_facets']==len(mesh.faces)
    assert report['fitted_area_percent']+report['retained_source_area_percent']==pytest.approx(100)
    assert (tmp_path/'model.step').is_file()


def test_chart_rejects_excessive_distortion():
    mesh=curved_mesh();mesh.vertices[100,2]+=3
    with pytest.raises(ValueError,match='Fit exceeds'): fit_chart(mesh,np.arange(len(mesh.faces)),.01)
