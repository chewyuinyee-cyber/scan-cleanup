import numpy as np
import pytest
import trimesh
from backend.geometry import inspect, load_mesh, detect_planes, make_plan, deviation


def test_mesh_formats_and_integrity(tmp_path):
    mesh=trimesh.creation.box(extents=[30,20,4])
    for suffix in ('stl','obj','ply'):
        path=tmp_path/('scan.'+suffix)
        mesh.export(path)
        result=inspect(load_mesh(path))
        assert result['triangles']==12
        assert result['watertight']
        assert result['dimensions']==pytest.approx([30,20,4])


def test_open_mesh(tmp_path):
    mesh=trimesh.creation.box(); mesh.update_faces(np.arange(11))
    assert not inspect(mesh)['watertight']


def test_planes_use_rotated_measured_geometry():
    mesh=trimesh.creation.box(extents=[30,20,4])
    mesh.apply_transform(trimesh.transformations.rotation_matrix(.42,[1,1,0]))
    mesh.apply_translation([100,200,-30])
    planes=detect_planes(mesh)
    assert len(planes)>=4
    largest=max(planes,key=lambda p:p['area'])
    assert largest['area']==pytest.approx(600,rel=.04)
    assert largest['rms']<.02
    plan=make_plan(largest,'inch',2)
    assert plan['origin']==pytest.approx(np.array(largest['origin'])*25.4)
    assert plan['thickness_mm']==2


def test_reject_invalid_input(tmp_path):
    path=tmp_path/'points.ply'
    trimesh.points.PointCloud([[0,0,0],[1,1,1]]).export(path)
    with pytest.raises(ValueError): load_mesh(path)
    with pytest.raises(ValueError): make_plan({},'mm',float('nan'))


def test_deviation_identical_surface(tmp_path):
    mesh=trimesh.creation.box(extents=[10,20,3]); path=tmp_path/'cad.stl'; mesh.export(path)
    result=deviation(mesh,path,1)
    assert result['rms']<1e-8
