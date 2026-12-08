import json

import numpy as np
import open3d as o3d
import trimesh
from scipy.spatial.transform import Rotation

from backend.scanprep import Options, fill_small_holes, run


def _part():
    """Asymmetric test part (no rotational symmetry, so alignment has one answer)."""
    body = trimesh.creation.box([60, 40, 20])
    boss = trimesh.creation.cylinder(radius=8, height=18).apply_translation([18, 8, 14])
    rib = trimesh.creation.box([10, 30, 8]).apply_translation([-22, -3, 14])
    knob = trimesh.creation.icosphere(2, radius=6).apply_translation([-10, 14, 10])
    return trimesh.util.concatenate([body, boss, rib, knob])


def _cloud(points, path):
    cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
    o3d.io.write_point_cloud(str(path), cloud)


def test_merges_two_partial_point_cloud_scans(tmp_path):
    rng = np.random.default_rng(1)
    points, _ = trimesh.sample.sample_surface_even(_part(), 60000, seed=1)
    a = points[points[:, 0] < 20]     # like two passes on a turntable: ~50% shared surface
    b = points[points[:, 0] > -15]
    # turntable under scan A, debris and noise in both
    grid = np.stack(np.meshgrid(np.linspace(-50, 50, 120), np.linspace(-40, 40, 100)), -1).reshape(-1, 2)
    table = np.column_stack([grid, np.full(len(grid), -10.6)])
    debris = rng.normal([60, 60, 40], 1.0, (30, 3))
    a = np.vstack([a, table, debris]) + rng.normal(0, 0.02, (len(a) + len(table) + len(debris), 3))
    move = np.eye(4)
    move[:3, :3] = Rotation.from_euler('xyz', [30, 50, -80], degrees=True).as_matrix()
    move[:3, 3] = [25, -10, 40]
    b = np.vstack([b, debris + 5]) @ move[:3, :3].T + move[:3, 3]
    _cloud(a, tmp_path / 'a.ply')
    _cloud(b, tmp_path / 'b.ply')

    report = run([tmp_path / 'a.ply', tmp_path / 'b.ply'], tmp_path / 'out.stl',
                 Options(remove_plane=True, max_triangles=200000), log=lambda _: None)

    found = np.array(report['scans'][1]['alignment']['transformation'])
    truth = np.linalg.inv(move)
    assert not report['poor_alignments']
    assert np.degrees(Rotation.from_matrix(found[:3, :3] @ truth[:3, :3].T).magnitude()) < 0.5
    assert np.linalg.norm(found[:3, 3] - truth[:3, 3]) < 0.3
    assert report['scans'][0]['plane_points_removed'] >= len(table) * 0.9
    merged = trimesh.load(tmp_path / 'out.stl')
    assert np.allclose(merged.extents, _part().extents, atol=1.5)  # table and debris are gone
    samples, _ = trimesh.sample.sample_surface(merged, 3000, seed=2)
    assert np.percentile(trimesh.proximity.closest_point(_part(), samples)[1], 95) < 0.3
    assert json.loads((tmp_path / 'out.report.json').read_text())['result']['triangles'] <= 200000


def test_single_mesh_cleanup_keeps_original_triangles(tmp_path):
    part = trimesh.creation.icosphere(5, radius=20)
    speck = trimesh.creation.icosphere(1, radius=0.5).apply_translation([40, 0, 0])
    trimesh.util.concatenate([part, speck]).export(tmp_path / 'scan.stl')
    report = run([tmp_path / 'scan.stl'], tmp_path / 'clean.ply', log=lambda _: None)
    assert report['fusion']['method'].startswith('concatenate')
    assert report['result']['parts'] == 1
    assert report['result']['triangles'] == len(part.faces)


def test_lasso_cut_selects_through_depth_and_keep_mode_inverts():
    from backend.scanprep import cut_mask
    points = np.array([[0, 0, 0], [0, 0, 5], [3, 3, 0], [-3, 0, 1]], float)
    view = np.eye(4) * [0.2, 0.2, 0.2, 1]           # orthographic: x,y scaled into [-1, 1]
    square = [[-0.3, -0.3], [0.3, -0.3], [0.3, 0.3], [-0.3, 0.3]]
    delete = cut_mask(points, [{'matrix': view.ravel().tolist(), 'polygon': square, 'mode': 'delete'}])
    keep = cut_mask(points, [{'matrix': view.ravel().tolist(), 'polygon': square, 'mode': 'keep'}])
    assert delete.tolist() == [True, True, False, False]  # both depths at the centre
    assert keep.tolist() == [False, False, True, True]


def test_main_object_only_drops_far_pieces_but_keeps_close_ones(tmp_path):
    part = trimesh.creation.icosphere(4, radius=20)
    clip = trimesh.creation.icosphere(2, radius=1.5).apply_translation([22, 0, 0])   # 0.5 mm away: real
    junk = trimesh.creation.icosphere(3, radius=5).apply_translation([80, 0, 0])     # big but far: junk
    trimesh.util.concatenate([part, clip, junk]).export(tmp_path / 'scan.ply')
    report = run([tmp_path / 'scan.ply'], tmp_path / 'clean.ply', log=lambda _: None)
    assert report['result']['parts'] == 2
    assert report['result']['dimensions'][0] < 45


def test_patch_closes_hole_and_follows_the_curved_surface():
    from backend.scanprep import fill_loops, list_holes
    sphere = o3d.geometry.TriangleMesh.create_sphere(10, 60)
    centres = np.asarray(sphere.vertices)[np.asarray(sphere.triangles)].mean(axis=1)
    sphere.remove_triangles_by_mask(np.linalg.norm(centres - [0, 0, 10], axis=1) < 5)  # ~10 mm hole
    sphere.remove_unreferenced_vertices()
    holes = list_holes(sphere)
    assert len(holes) == 1 and 8 < holes[0]['size'] < 12
    patched = fill_loops(sphere, [holes[0]['loop']])
    assert patched.is_watertight() and patched.is_edge_manifold()
    radius = np.linalg.norm(np.asarray(patched.vertices), axis=1)
    # A flat lid would sit ~1.3 mm inside the sphere at its centre; a faired patch bulges out.
    assert radius.min() > 9.6
    assert len(list_holes(patched)) == 0


def test_pinched_hole_is_listed_and_patched():
    """Two holes whose edges touch at one vertex (a figure-8 opening) must still be found."""
    from backend.scanprep import fill_loops, is_closed, list_holes
    sphere = o3d.geometry.TriangleMesh.create_sphere(10, 60)
    vertices, triangles = np.asarray(sphere.vertices), np.asarray(sphere.triangles)
    top = int(np.argmax(vertices[:, 2]))                  # pole vertex: shared by both holes
    around = np.flatnonzero((triangles == top).any(axis=1))
    angle = np.arctan2(*vertices[triangles[around]].mean(axis=1)[:, :2].T[::-1])
    remove = np.zeros(len(triangles), bool)
    remove[around[(angle > 0.3) & (angle < 1.4)]] = True   # two separate fans of the pole
    remove[around[(angle > -2.6) & (angle < -1.5)]] = True
    sphere.remove_triangles_by_mask(remove)
    holes = list_holes(sphere)
    assert len(holes) == 2
    patched = fill_loops(sphere, [h['loop'] for h in holes])
    assert is_closed(patched) and len(list_holes(patched)) == 0


def test_smooth_region_removes_roughness_and_keeps_the_rest():
    from backend.scanprep import smooth_region
    sphere = o3d.geometry.TriangleMesh.create_sphere(10, 80)
    vertices = np.asarray(sphere.vertices).copy()
    rough = np.linalg.norm(vertices - [0, 0, 10], axis=1) < 4            # rough patch on top
    noise = np.random.default_rng(1).normal(0, 0.3, (int(rough.sum()), 1))
    vertices[rough] *= 1 + noise / 10
    sphere.vertices = o3d.utility.Vector3dVector(vertices)
    centres = vertices[np.asarray(sphere.triangles)].mean(axis=1)
    selected = np.linalg.norm(centres - [0, 0, 10], axis=1) < 5
    before = vertices.copy()
    moved = smooth_region(sphere, selected)
    after = np.asarray(sphere.vertices)
    assert moved > 0
    inside = np.linalg.norm(before - [0, 0, 10], axis=1) < 3.5
    assert np.abs(np.linalg.norm(after[inside], axis=1) - 10).max() < 0.15   # noise was up to ~0.9
    outside = np.linalg.norm(before - [0, 0, 10], axis=1) > 6
    assert np.allclose(after[outside], before[outside])


def test_even_region_flattens_a_bumpy_rim_without_eroding_it():
    from backend.scanprep import even_region
    box = o3d.geometry.TriangleMesh.create_box(20, 10, 2)
    box.compute_triangle_normals()
    pcd = box.sample_points_uniformly(60_000, use_triangle_normal=True)
    points = np.asarray(pcd.points).copy()
    rim = 10 - points[:, 1] < 0.8
    points[rim, 1] += 0.15 * np.sin(points[rim, 0] * 5.3) * np.cos(points[rim, 0] * 2.1)
    pcd.points = o3d.utility.Vector3dVector(points)
    mesh, _ = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(pcd, depth=7)
    vertices = np.asarray(mesh.vertices).copy()
    centres = vertices[np.asarray(mesh.triangles)].mean(axis=1)
    selected = ((10 - centres[:, 1]) < 2) & (centres[:, 0] > 3) & (centres[:, 0] < 17)
    face = (vertices[:, 0] > 7) & (vertices[:, 0] < 13) & (10 - vertices[:, 1] < 0.4) & (vertices[:, 2] > 0.5) & (vertices[:, 2] < 1.5)
    assert even_region(mesh, selected, max_shift=0.4) > 0
    after = np.asarray(mesh.vertices)
    assert after[face, 1].std() < 0.6 * vertices[face, 1].std()            # bumps evened out
    assert abs(after[face, 1].mean() - vertices[face, 1].mean()) < 0.05    # rim stays where it was
    assert np.linalg.norm(after - vertices, axis=1).max() <= 0.4 + 1e-9


def test_mesh_edits_can_be_undone(tmp_path):
    import base64
    from backend.scanprep import _save_result_extras, stage_mesh_smooth, stage_mesh_undo
    sphere = o3d.geometry.TriangleMesh.create_sphere(10, 40)
    (tmp_path / 'out').mkdir()
    state = {'options': {}, 'result': {'triangles': len(sphere.triangles)}}
    _save_result_extras(tmp_path, state, sphere)
    original = np.asarray(o3d.io.read_triangle_mesh(str(tmp_path / 'out' / 'merged_work.ply')).vertices).copy()
    preview = o3d.io.read_triangle_mesh(str(tmp_path / 'out' / 'preview.stl'))
    top = np.asarray(preview.vertices)[np.asarray(preview.triangles)].mean(axis=1)[:, 2] > 7
    packed = base64.b64encode(np.packbits(top, bitorder='little').tobytes()).decode()
    log = lambda message: None
    for mode in ('smooth', 'even'):
        state = stage_mesh_smooth(tmp_path, state, packed, state['mesh_version'], log, mode)
    assert [step['label'] for step in state['mesh_history']] == ['Smooth', 'Even']
    edited = np.asarray(o3d.io.read_triangle_mesh(str(tmp_path / 'out' / 'merged_work.ply')).vertices)
    assert not np.allclose(edited, original)
    state = stage_mesh_undo(tmp_path, state, log)
    state = stage_mesh_undo(tmp_path, state, log)
    restored = np.asarray(o3d.io.read_triangle_mesh(str(tmp_path / 'out' / 'merged_work.ply')).vertices)
    assert np.allclose(restored, original) and state['mesh_history'] == []
    assert not list((tmp_path / 'out' / 'history').iterdir())


def test_fills_small_holes_but_not_large_openings():
    sphere = o3d.geometry.TriangleMesh.create_sphere(10, 40)
    vertices = np.asarray(sphere.vertices)
    centres = vertices[np.asarray(sphere.triangles)].mean(axis=1)
    small = np.linalg.norm(centres - [0, 0, 10], axis=1) < 1.5      # small hole at the top
    large = centres[:, 2] < -6                                      # big cut at the bottom
    sphere.remove_triangles_by_mask(small | large)
    mesh, filled, left = fill_small_holes(sphere, max_size=4)
    assert (filled, left) == (1, 1)
    mesh.compute_vertex_normals()
    assert mesh.is_edge_manifold()
