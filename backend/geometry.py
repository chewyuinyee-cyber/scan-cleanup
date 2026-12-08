"""Measured geometry only. All analysis is in original scan coordinates/units."""
import numpy as np
import trimesh
from scipy.spatial import ConvexHull


def load_mesh(path):
    mesh = trimesh.load(path, force='mesh', process=False)
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise ValueError('A triangle mesh is required; point-only PLY is not supported.')
    if not np.isfinite(mesh.vertices).all():
        raise ValueError('Mesh contains non-finite coordinates.')
    if len(mesh.faces) > 2000000:
        raise ValueError('Prototype limit: 2 million triangles.')
    return mesh


def inspect(mesh):
    clean = mesh.copy()
    clean.merge_vertices()
    return dict(dimensions=mesh.extents.tolist(), bounds=mesh.bounds.tolist(),
                triangles=len(mesh.faces), vertices=len(mesh.vertices),
                watertight=bool(clean.is_watertight), winding_consistent=bool(clean.is_winding_consistent),
                degenerate_triangles=int(np.sum(mesh.area_faces < 1e-14)),
                components=len(trimesh.graph.connected_components(clean.face_adjacency,
                    nodes=np.arange(len(clean.faces)),min_len=1,engine='scipy')),
                note='Integrity computed after merging coincident vertices in memory; original preserved.')


def detect_planes(mesh):
    import open3d as o3d
    o3d.utility.random.seed(42)
    # Area sampling prevents dense tessellation from dominating the fit.
    points, _ = trimesh.sample.sample_surface(mesh, min(60000, max(5000, len(mesh.faces)*3)), seed=42)
    threshold = max(float(np.linalg.norm(mesh.extents))*0.001, 1e-7)
    remaining = points.copy()
    planes = []
    for _ in range(8):
        if len(remaining) < 150: break
        cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(remaining))
        equation, indices = cloud.segment_plane(threshold, 3, 1000)
        if len(indices) < max(150, len(points)*0.025): break
        support = remaining[indices]
        normal = np.asarray(equation[:3]); normal /= np.linalg.norm(normal)
        origin = support.mean(axis=0)
        axis = np.eye(3)[np.argmin(np.abs(normal))]
        u = np.cross(normal, axis); u /= np.linalg.norm(u)
        v = np.cross(normal, u)
        uv = np.column_stack(((support-origin)@u, (support-origin)@v))
        hull = ConvexHull(uv)
        polygon = uv[hull.vertices]
        world = origin + polygon[:, :1]*u + polygon[:, 1:]*v
        planes.append(dict(id=len(planes), origin=origin.tolist(), normal=normal.tolist(),
            u=u.tolist(), v=v.tolist(), polygon=polygon.tolist(), world_polygon=world.tolist(),
            area=float(hull.volume), spans=np.ptp(uv, axis=0).tolist(),
            rms=float(np.sqrt(np.mean(((support-origin)@normal)**2))),
            support_points=len(indices), threshold=threshold))
        remaining = np.delete(remaining, indices, axis=0)
    return planes


def make_plan(plane, unit, thickness):
    factors = {'mm': 1., 'cm': 10., 'm': 1000., 'inch': 25.4}
    if unit not in factors or not np.isfinite(thickness) or not 0 < thickness <= 10000:
        raise ValueError('Confirm units and enter thickness in mm (0–10000).')
    scale = factors[unit]
    return dict(schema_version=1, operation='planar_reference_pad', units='mm',
        origin=(np.array(plane['origin'])*scale).tolist(), normal=plane['normal'],
        u=plane['u'], v=plane['v'], polygon=(np.array(plane['polygon'])*scale).tolist(),
        thickness_mm=thickness, source_plane_id=plane['id'], scan_scale=scale,
        disclosure='Convex measured plane footprint: bridges holes and concavities. Thickness is user supplied. Partial reference feature, not a complete reconstructed part.')


def deviation(scan, cad_path, scale):
    cad = load_mesh(cad_path)
    cad.update_faces(cad.area_faces>1e-12)
    points, _ = trimesh.sample.sample_surface(scan, 5000, seed=42)
    distances=np.concatenate([trimesh.proximity.closest_point(cad,chunk)[1]
        for chunk in np.array_split(points*scale,40)])
    if not np.isfinite(distances).all(): raise ValueError('Non-finite scan-to-CAD distances; review mesh degeneracies')
    return dict(method='5000 area-weighted scan samples to tessellated CAD surface; unsigned, one-way, no alignment',
        units='mm', mean=float(distances.mean()), rms=float(np.sqrt(np.mean(distances**2))),
        p95=float(np.percentile(distances,95)), maximum=float(distances.max()),
        points=(points*scale).tolist(), distances=distances.tolist())


def reverse_deviation(scan,cad_path,scale):
    physical=scan.copy();physical.apply_scale(scale)
    physical.update_faces(physical.area_faces>1e-12)
    cad=load_mesh(cad_path)
    points,_=trimesh.sample.sample_surface(cad,5000,seed=123)
    distances=np.concatenate([trimesh.proximity.closest_point(physical,chunk)[1]
        for chunk in np.array_split(points,40)])
    if not np.isfinite(distances).all(): raise ValueError('Non-finite CAD-to-scan distances; review mesh degeneracies')
    return dict(method='5000 area-weighted tessellated CAD samples to scan; unsigned, no alignment',
        rms=float(np.sqrt(np.mean(distances**2))),p95=float(np.percentile(distances,95)),
        maximum=float(distances.max()),units='mm')
