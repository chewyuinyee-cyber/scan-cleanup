import numpy as np
import pytest
from backend.cad import generate


def plan():
    return dict(schema_version=1,operation='planar_reference_pad',units='mm',origin=[10,20,30],
        u=[0,1,0],v=[0,0,1],normal=[1,0,0],polygon=[[0,0],[20,0],[20,10],[0,10]],thickness_mm=3)


def test_real_step_roundtrip(tmp_path):
    import cadquery as cq
    result=generate(plan(),tmp_path)
    assert result['valid'] and result['volume_mm3']==pytest.approx(600)
    model=cq.importers.importStep(str(tmp_path/'model.step'))
    solid=model.val()
    assert solid.isValid() and solid.Volume()==pytest.approx(600)
    bounds=solid.BoundingBox()
    assert [bounds.xmin,bounds.xmax,bounds.ymin,bounds.ymax,bounds.zmin,bounds.zmax]==pytest.approx([10,13,20,40,30,40])
    assert (tmp_path/'cad.stl').stat().st_size>100


def test_parametric_thickness_change(tmp_path):
    p=plan(); p['thickness_mm']=6
    assert generate(p,tmp_path)['volume_mm3']==pytest.approx(1200)


def test_allowlist_and_frame(tmp_path):
    p=plan();p['operation']='exec'
    with pytest.raises(ValueError): generate(p,tmp_path)
    p=plan();p['normal']=[2,0,0]
    with pytest.raises(ValueError): generate(p,tmp_path)
