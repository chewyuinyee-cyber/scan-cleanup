"""Scan preparation: clean individual 3D scans, align/merge them, then clean the merged mesh.

Intended for Revopoint Revo Scan exports (PLY/OBJ/STL meshes or PLY point clouds), but works
with any scan. All lengths are in scan units (Revo Scan exports millimetres).

Pipeline
  1. clean each scan    - optional turntable/table plane removal, floating debris, outliers
  2. align              - FPFH + RANSAC global registration, multi-scale point-to-plane ICP,
                          or manual 3-point picking (fallback for low-overlap scans)
  3. fuse               - screened Poisson surface from all aligned points (single watertight
                          surface, trimmed where there was no data) or plain concatenation
  4. final cleanup      - bad/duplicate triangles, non-manifold edges, small parts, small holes,
                          optional Taubin smoothing, decimation to a triangle budget
"""
import json
import math
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import open3d as o3d
from scipy.spatial import cKDTree

reg = o3d.pipelines.registration


@dataclass
class Options:
    voxel: float = 0.0              # registration voxel; 0 = auto (diagonal / 400)
    detail: float = 0.0             # fusion point spacing; 0 = voxel / 2
    remove_plane: bool = False      # remove a dominant flat support surface (turntable/table)
    outlier_std: float = 2.0        # statistical outlier threshold (point clouds); 0 disables
    min_part: float = 0.005         # keep pieces with >= this fraction of the largest piece
    main_only: bool = True          # drop pieces farther than max_gap from the main object
    max_gap: float = 0.0            # 0 = auto (2.5% of the main object's size, at least 1 mm)
    manual: bool = False            # always pick correspondences by hand
    manual_fallback: bool = False   # pick by hand when automatic alignment looks poor
    min_fitness: float = 0.3        # below this the automatic alignment is reported as poor
    fuse: str = 'auto'              # 'poisson', 'concat' or 'auto'
    depth: int = 0                  # Poisson octree depth; 0 = auto from detail
    trim: float = 0.0               # remove Poisson surface farther than this from data; 0 = 2*detail
    fill_holes: float = 0.0         # fill holes up to this size; 0 = 5*voxel; <0 disables
    smooth: int = 0                 # Taubin smoothing iterations
    max_triangles: int = 1_500_000  # decimate above this (dashboard limit is 2M); 0 disables
    view: bool = False              # show aligned scans before fusion
    save_intermediate: bool = False
    seed: int = 42


@dataclass
class Scan:
    name: str
    pcd: o3d.geometry.PointCloud
    mesh: o3d.geometry.TriangleMesh | None = None
    report: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------------- loading

def load_scan(path):
    path = Path(path)
    mesh = o3d.io.read_triangle_mesh(str(path))
    if mesh.has_triangles():
        mesh.remove_duplicated_vertices()
        mesh.compute_vertex_normals()
        pcd = o3d.geometry.PointCloud(mesh.vertices)
        pcd.normals = mesh.vertex_normals
        if mesh.has_vertex_colors():
            pcd.colors = mesh.vertex_colors
        scan = Scan(path.stem, pcd, mesh)
    else:
        pcd = o3d.io.read_point_cloud(str(path))
        if not pcd.has_points():
            raise ValueError(f'{path.name}: no triangles or points could be read')
        scan = Scan(path.stem, pcd)
    points = np.asarray(scan.pcd.points)
    if not np.isfinite(points).all():
        keep = np.isfinite(points).all(axis=1)
        scan.pcd = scan.pcd.select_by_index(np.flatnonzero(keep))
        if scan.mesh is not None:
            scan.mesh.remove_vertices_by_mask(~keep)
    scan.report.update(file=str(path), kind='mesh' if scan.mesh is not None else 'point cloud',
                       points=len(scan.pcd.points),
                       triangles=len(scan.mesh.triangles) if scan.mesh is not None else 0)
    return scan


def diagonal(pcd):
    return float(np.linalg.norm(pcd.get_max_bound() - pcd.get_min_bound()))


def point_spacing(pcd, sample=20000, seed=0):
    """Median distance between neighbouring points."""
    points = np.asarray(pcd.points)
    if len(points) < 3:
        return 0.0
    pick = np.random.default_rng(seed).choice(len(points), min(sample, len(points)), replace=False)
    distance, _ = cKDTree(points).query(points[pick], k=2, workers=-1)
    return float(np.median(distance[:, 1]))


def alignment_voxel(scans, opt):
    """Resolution for alignment/fusion, from the cleaned part (not the turntable around it),
    but never finer than the scan data actually is."""
    if opt.voxel:
        return opt.voxel
    size = max(diagonal(s.pcd) for s in scans) / 400
    spacing = max(point_spacing(s.pcd) for s in scans)
    return max(size, 1.5 * spacing)


# ----------------------------------------------------------------------------------- cleaning

def _thin(points, spacing):
    return np.asarray(o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points)).voxel_down_sample(spacing).points)


def _plane_mask(points, seed):
    """Boolean mask of points on or under a dominant support plane (turntable, table, base plate),
    or None if there is none. The removal band adapts to how flat the surface really is."""
    o3d.utility.random.seed(seed)
    extent = float(np.linalg.norm(np.ptp(points, axis=0)))
    spacing = max(extent / 800, 0.25)
    sample = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points)).voxel_down_sample(spacing)
    everything = np.asarray(sample.points)
    total = len(everything)
    remaining = np.arange(total)
    best = None
    # RANSAC is random, so a face of the part can come out before the turntable: look at several
    # planes and take the biggest one that behaves like a support.
    for _ in range(6):
        if len(remaining) < 0.10 * total:
            break
        _, found = sample.select_by_index(remaining).segment_plane(1.5 * spacing, 3, 3000)
        inliers = remaining[found]
        if len(inliers) < 0.03 * total:
            break
        remaining = np.setdiff1d(remaining, inliers, assume_unique=True)
        if len(inliers) < 0.10 * total or (best and len(inliers) <= len(best[0])):
            continue
        support = everything[inliers]
        centre = support.mean(axis=0)
        normal = np.linalg.svd(support - centre, full_matrices=False)[2][2]  # least-squares refit
        sigma = float(np.std((support - centre) @ normal))
        signed = (everything - centre) @ normal
        margin = max(3.0, 10 * sigma)
        above, below = np.sum(signed > margin), np.sum(signed < -margin)
        # The object sits on one side. Allow some geometry under it (the underside of a base
        # plate, junk below a turntable edge), but not a face with lots of part on both sides.
        if min(above, below) <= 0.10 * total and max(above, below) >= 0.02 * total:
            best = (inliers, centre, normal, sigma, 1 if above >= below else -1)
    if best is None:
        return None
    inliers, centre, normal, sigma, sign = best
    band = max(4 * sigma, 0.4)
    # Board seen from both sides: a second large parallel face just above the first.
    side = sign * ((everything - centre) @ normal)
    near = np.flatnonzero((side > band) & (side < 3.0))
    if len(near) >= 0.5 * len(inliers):
        _, second = sample.select_by_index(near).segment_plane(1.5 * spacing, 3, 2000)
        if len(second) >= 0.5 * len(inliers):
            face = everything[near[second]]
            face_normal = np.linalg.svd(face - face.mean(axis=0), full_matrices=False)[2][2]
            if abs(face_normal @ normal) > 0.98:
                band = float(np.percentile(side[near[second]], 99)) + 0.4
    return sign * ((points - centre) @ normal) < band


def _main_object_groups(points, labels, min_part, main_only, max_gap):
    """Decide which point groups (connected pieces) to keep. labels: group per point, -1 = noise.
    Keeps the largest piece, plus pieces >= min_part of it that (with main_only) lie within
    max_gap of the kept pieces. Returns (keep flag per group, gap used)."""
    counts = np.bincount(labels[labels >= 0])
    keep = np.zeros(len(counts), bool)
    if not len(counts):
        return keep, 0.0
    main = int(counts.argmax())
    keep[main] = True
    main_points = points[labels == main]
    gap = max_gap if max_gap > 0 else max(1.0, 0.025 * float(np.linalg.norm(np.ptp(main_points, axis=0))))
    tree = cKDTree(_thin(main_points, gap / 3)) if main_only else None
    order = np.argsort(-counts)
    big = order[counts[order] >= min_part * counts[main]]
    if main_only and len(big) > 1:
        sort = np.argsort(labels, kind='stable')
        starts = np.searchsorted(labels[sort], big)
        for g, s in zip(big[1:], starts[1:]):
            members = points[sort[s:s + counts[g]]]
            sample = members[::max(1, len(members) // 2000)]
            if tree.query(sample, distance_upper_bound=gap)[0].min() <= gap:
                keep[g] = True
    else:
        keep[big] = True
    return keep, gap


def _small_cluster_mask(pcd, voxel, opt):
    """Boolean mask of points belonging to debris (small or far-away clusters)."""
    sample = pcd.voxel_down_sample(voxel)
    labels = np.asarray(sample.cluster_dbscan(eps=2.5 * voxel, min_points=4))
    if labels.max(initial=-1) < 0:
        return np.zeros(len(pcd.points), bool)
    keep_label, _ = _main_object_groups(np.asarray(sample.points), labels, opt.min_part, opt.main_only, opt.max_gap)
    keep_sample = np.where(labels >= 0, keep_label[np.maximum(labels, 0)], False)
    _, nearest = cKDTree(np.asarray(sample.points)).query(np.asarray(pcd.points), workers=-1)
    return ~keep_sample[nearest]


def _clean_mesh_triangles(mesh):
    mesh.remove_degenerate_triangles()
    mesh.remove_duplicated_triangles()
    mesh.remove_duplicated_vertices()
    mesh.remove_non_manifold_edges()
    mesh.remove_unreferenced_vertices()
    return mesh


def _remove_small_components(mesh, min_part, main_only=False, max_gap=0.0):
    """Drop small pieces and (main_only) pieces far from the main object. Returns (mesh, removed)."""
    if not mesh.has_triangles():
        return mesh, 0
    clusters, sizes, _ = mesh.cluster_connected_triangles()
    clusters = np.asarray(clusters)
    if len(sizes) == 1:
        return mesh, 0
    triangles = np.asarray(mesh.triangles)
    vertex_label = np.full(len(mesh.vertices), -1)
    vertex_label[triangles.ravel()] = np.repeat(clusters, 3)
    # Group size is measured in vertices here; close enough to triangles for the threshold.
    keep, _ = _main_object_groups(np.asarray(mesh.vertices), vertex_label, min_part, main_only, max_gap)
    keep = np.pad(keep, (0, max(0, len(sizes) - len(keep))))
    mesh.remove_triangles_by_mask(~keep[clusters])
    mesh.remove_unreferenced_vertices()
    return mesh, int((~keep).sum())


def clean_scan(scan, opt, voxel):
    r = scan.report
    if scan.mesh is not None:
        mesh = _clean_mesh_triangles(scan.mesh)
        if opt.remove_plane:
            mask = _plane_mask(np.asarray(mesh.vertices), opt.seed)
            r['plane_points_removed'] = int(mask.sum()) if mask is not None else 0
            if mask is not None:
                mesh.remove_vertices_by_mask(mask)
        mesh, r['debris_parts_removed'] = _remove_small_components(mesh, opt.min_part, opt.main_only, opt.max_gap)
        mesh.compute_vertex_normals()
        scan.mesh = mesh
        scan.pcd = o3d.geometry.PointCloud(mesh.vertices)
        scan.pcd.normals = mesh.vertex_normals
        if mesh.has_vertex_colors():
            scan.pcd.colors = mesh.vertex_colors
        r['triangles_after_clean'] = len(mesh.triangles)
    else:
        pcd = scan.pcd.remove_duplicated_points()
        if opt.remove_plane:
            mask = _plane_mask(np.asarray(pcd.points), opt.seed)
            r['plane_points_removed'] = int(mask.sum()) if mask is not None else 0
            if mask is not None:
                pcd = pcd.select_by_index(np.flatnonzero(~mask))
        if opt.outlier_std > 0:
            before = len(pcd.points)
            pcd, _ = pcd.remove_statistical_outlier(20, opt.outlier_std)
            r['outlier_points_removed'] = before - len(pcd.points)
        debris = _small_cluster_mask(pcd, voxel, opt)
        r['debris_points_removed'] = int(debris.sum())
        pcd = pcd.select_by_index(np.flatnonzero(~debris))
        scan.pcd = pcd
    r['points_after_clean'] = len(scan.pcd.points)
    if len(scan.pcd.points) < 100:
        raise ValueError(f'{scan.name}: almost nothing left after cleanup; try without --remove-plane '
                         'or with a smaller --min-part')
    return scan


# ----------------------------------------------------------------------------------- alignment

def _prepare(pcd, voxel):
    down = pcd.voxel_down_sample(voxel)
    down.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=2.5 * voxel, max_nn=30))
    fpfh = reg.compute_fpfh_feature(down, o3d.geometry.KDTreeSearchParamHybrid(radius=5 * voxel, max_nn=100))
    return down, fpfh


def refine_icp(source, target, voxel, init):
    """Coarse-to-fine point-to-plane ICP. Returns (transformation, fitness, rmse)."""
    transform = init
    for scale in (4, 2, 1):
        v = voxel * scale
        s = source.voxel_down_sample(v)
        t = target.voxel_down_sample(v)
        for cloud in (s, t):
            cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=2.5 * v, max_nn=30))
        result = reg.registration_icp(s, t, 1.5 * v, transform, reg.TransformationEstimationPointToPlane(),
                                      reg.ICPConvergenceCriteria(max_iteration=60))
        transform = result.transformation
    final = reg.evaluate_registration(source.voxel_down_sample(voxel), target.voxel_down_sample(voxel),
                                      1.5 * voxel, transform)
    return transform, float(final.fitness), float(final.inlier_rmse)


def align_auto(source, target, voxel, seed, attempts=4):
    """Global feature registration followed by ICP; keeps the best of several RANSAC runs."""
    s_down, s_fpfh = _prepare(source, voxel)
    t_down, t_fpfh = _prepare(target, voxel)
    best = None
    for attempt in range(attempts):
        o3d.utility.random.seed(seed + attempt)
        coarse = reg.registration_ransac_based_on_feature_matching(
            s_down, t_down, s_fpfh, t_fpfh, True, 1.5 * voxel,
            reg.TransformationEstimationPointToPoint(False), 3,
            [reg.CorrespondenceCheckerBasedOnEdgeLength(0.9),
             reg.CorrespondenceCheckerBasedOnDistance(1.5 * voxel)],
            reg.RANSACConvergenceCriteria(200000, 0.9995))
        result = refine_icp(source, target, voxel, coarse.transformation)
        if best is None or result[1] > best[1]:
            best = result
        if best[1] > 0.85:  # otherwise keep trying: flat faces can give a wrong but decent fit
            break
    return best


def _pick(pcd, title):
    print(f'\n[{title}]  Shift+Left-click to pick points (same order in both windows, at least 3).'
          '  Shift+Right-click undoes. Close the window (Q) when done.')
    vis = o3d.visualization.VisualizerWithEditing()
    vis.create_window(window_name=title, width=1280, height=800)
    vis.add_geometry(pcd)
    vis.run()
    vis.destroy_window()
    return vis.get_picked_points()


def align_manual(source, target, voxel):
    view_s = source.voxel_down_sample(voxel / 2)
    view_t = target.voxel_down_sample(voxel / 2)
    for cloud, colour in ((view_s, (0.95, 0.55, 0.1)), (view_t, (0.2, 0.5, 0.95))):
        if not cloud.has_colors():
            cloud.paint_uniform_color(colour)
    picked_t = _pick(view_t, 'REFERENCE (already merged) - pick points')
    picked_s = _pick(view_s, 'NEW SCAN - pick the SAME points in the SAME order')
    n = min(len(picked_s), len(picked_t))
    if n < 3:
        raise ValueError('Manual alignment needs at least 3 matching points in each window')
    pairs = o3d.utility.Vector2iVector(np.column_stack([picked_s[:n], picked_t[:n]]))
    init = reg.TransformationEstimationPointToPoint().compute_transformation(view_s, view_t, pairs)
    return refine_icp(source, target, voxel, init)


def merge_scans(scans, opt, voxel, log):
    """Align every scan into the frame of the first, growing the reference as scans are added."""
    reference = o3d.geometry.PointCloud(scans[0].pcd)
    scans[0].report['alignment'] = dict(method='reference', fitness=1.0, rmse=0.0)
    transforms = [np.eye(4)]
    for scan in scans[1:]:
        log(f'Aligning {scan.name}')
        method = 'manual' if opt.manual else 'auto'
        if opt.manual:
            transform, fitness, rmse = align_manual(scan.pcd, reference, voxel)
        else:
            transform, fitness, rmse = align_auto(scan.pcd, reference, voxel, opt.seed)
            if fitness < opt.min_fitness and opt.manual_fallback:
                log(f'  automatic fitness {fitness:.2f} is low; switching to manual point picking')
                transform, fitness, rmse = align_manual(scan.pcd, reference, voxel)
                method = 'manual (fallback)'
        poor = fitness < opt.min_fitness
        scan.report['alignment'] = dict(method=method, fitness=round(fitness, 4), rmse=round(rmse, 5),
                                        poor=poor, transformation=np.round(transform, 8).tolist())
        log(f'  overlap fitness {fitness:.2f}, RMS {rmse:.4f}' + ('  <-- POOR, check result' if poor else ''))
        scan.pcd.transform(transform)
        if scan.mesh is not None:
            scan.mesh.transform(transform)
        transforms.append(transform)
        reference += scan.pcd
        reference = reference.voxel_down_sample(voxel / 2)
    return transforms


# ----------------------------------------------------------------------------------- fusion

def fuse_poisson(scans, detail, depth, trim, log):
    cloud = o3d.geometry.PointCloud()
    for scan in scans:
        cloud += scan.pcd
    cloud = cloud.voxel_down_sample(detail)
    if not cloud.has_normals():
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=3 * detail, max_nn=30))
        cloud.orient_normals_consistent_tangent_plane(15)
    else:
        # Averaged normals are not unit length; re-estimate direction locally, keep orientation.
        old = np.asarray(cloud.normals).copy()
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=3 * detail, max_nn=30))
        new = np.asarray(cloud.normals)
        flip = np.einsum('ij,ij->i', old, new) < 0
        new[flip] *= -1
        cloud.normals = o3d.utility.Vector3dVector(new)
    if not depth:
        depth = int(np.clip(math.ceil(math.log2(1.1 * diagonal(cloud) / detail)), 7, 11))
    log(f'Poisson surface from {len(cloud.points):,} points, depth {depth}')
    mesh, densities = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(cloud, depth=depth, scale=1.1)
    densities = np.asarray(densities)
    # Poisson closes everything; drop surface invented far from any scanned point.
    distance, _ = cKDTree(np.asarray(cloud.points)).query(np.asarray(mesh.vertices), workers=-1)
    remove = (distance > trim) | (densities < np.quantile(densities, 0.01))
    mesh.remove_vertices_by_mask(remove)
    return mesh, dict(method='screened Poisson', depth=depth, points=len(cloud.points),
                      trimmed_vertices=int(remove.sum()), trim_distance=trim)


def fuse_concat(scans):
    mesh = o3d.geometry.TriangleMesh()
    for scan in scans:
        if scan.mesh is None:
            raise ValueError(f'{scan.name} is a point cloud; concat fusion needs meshes (use --fuse poisson)')
        mesh += scan.mesh
    return mesh, dict(method='concatenate aligned meshes (overlaps are not blended)')


def boundary_loops(triangles):
    """Closed boundary loops (vertex index lists) following face winding. A boundary that
    touches itself at a vertex (pinched, figure-8) is split there into simple loops, so every
    opening can be listed and patched; open chains (non-manifold leftovers) are dropped."""
    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    key = np.sort(edges, axis=1)
    _, inverse, counts = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    boundary = edges[counts[inverse.ravel()] == 1]
    outgoing = {}
    for a, b in boundary.tolist():
        outgoing.setdefault(a, []).append(b)
    loops = []
    for start in list(outgoing):
        while outgoing[start]:
            # Walk unused boundary edges; whenever the walk returns to a vertex already on it,
            # peel that cycle off as one loop. Every edge is used once.
            path, position, v = [start], {start: 0}, start
            while outgoing.get(v):
                w = outgoing[v].pop()
                if w in position:
                    i = position[w]
                    if len(path) - i >= 3:
                        loops.append(path[i:])
                    for x in path[i + 1:]:
                        del position[x]
                    del path[i + 1:]
                else:
                    position[w] = len(path)
                    path.append(w)
                v = w
    return loops


def is_closed(mesh):
    """Watertight in the usual sense: every edge is shared by exactly two triangles (no holes,
    no non-manifold edges). Open3D's is_watertight() also runs a brute-force self-intersection
    test, which on a closed mesh of ~600k triangles takes hours, so it is not used."""
    triangles = np.asarray(mesh.triangles)
    if not len(triangles):
        return False
    edges = np.sort(np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]]), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return bool((counts == 2).all())


def hole_size(vertices, loop):
    ring = vertices[loop]
    return float(2 * np.linalg.norm(ring - ring.mean(axis=0), axis=1).max())


def _resample_ring(ring, count):
    """count points spaced evenly by arc length along a closed polyline."""
    closed = np.vstack([ring, ring[:1]])
    lengths = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    cumulative = np.concatenate([[0], np.cumsum(lengths)])
    targets = np.linspace(0, cumulative[-1], count, endpoint=False)
    out = np.empty((count, 3))
    for axis in range(3):
        out[:, axis] = np.interp(targets, cumulative, closed[:, axis])
    return out


def _patch_loop(vertices, loop, start_index, adjacency=None):
    """Patch for one boundary loop: concentric rings shrinking to the centre, zipped together,
    then faired to continue the surrounding surface. Returns (new vertices, new triangles).
    Winding follows the surrounding surface."""
    ring = vertices[loop]
    n = len(loop)
    centre = ring.mean(axis=0)
    edge = float(np.mean(np.linalg.norm(np.roll(ring, -1, axis=0) - ring, axis=1))) or 1.0
    radius = float(np.mean(np.linalg.norm(ring - centre, axis=1)))
    layers = int(np.clip(np.ceil(radius / edge), 1, 60))
    new_vertices = [centre]
    centre_index = start_index
    triangles = []
    outer = list(loop)
    for layer in range(1, layers):
        t = layer / layers
        count = max(3, int(round(n * (1 - t))))
        points = _resample_ring(ring, count) * (1 - t) + centre * t
        inner = list(range(start_index + len(new_vertices), start_index + len(new_vertices) + count))
        new_vertices.extend(points)
        # Zip outer ring (edges used backwards, as the existing faces use them forwards) to inner.
        p, q, i, j = len(outer), len(inner), 0, 0
        while i < p or j < q:
            if j >= q or (i < p and (i + 1) / p <= (j + 1) / q):
                triangles.append([outer[(i + 1) % p], outer[i % p], inner[j % q]])
                i += 1
            else:
                triangles.append([outer[i % p], inner[j % q], inner[(j + 1) % q]])
                j += 1
        outer = inner
    for a, b in zip(outer, outer[1:] + outer[:1]):
        triangles.append([b, a, centre_index])
    triangles = np.asarray(triangles)
    new_vertices = np.asarray(new_vertices, float)
    if adjacency is not None:
        new_vertices = _fair_patch(vertices, adjacency, np.asarray(loop), triangles, new_vertices, start_index)
    return new_vertices, triangles


def _fair_patch(vertices, adjacency, loop, triangles, new_vertices, start_index):
    """Place the patch vertices so the patch is as smooth as possible (biharmonic / thin-plate
    fairing). The hole edge and one ring of surrounding surface are fixed, so the patch carries
    on the curvature of the surface around it instead of being a flat lid."""
    from scipy.sparse import coo_matrix, diags, identity
    from scipy.sparse.linalg import spsolve
    ring = np.setdiff1d(adjacency[loop].indices, loop)
    fixed = np.concatenate([loop, ring])
    count_fixed, count_new = len(fixed), len(new_vertices)
    total = count_fixed + count_new
    local_of = {int(v): i for i, v in enumerate(fixed)}
    tri = np.vectorize(lambda v: count_fixed + v - start_index if v >= start_index else local_of[int(v)])(triangles)
    existing = adjacency[fixed][:, fixed].tocoo()
    rows = np.concatenate([tri[:, 0], tri[:, 1], tri[:, 2], existing.row])
    cols = np.concatenate([tri[:, 1], tri[:, 2], tri[:, 0], existing.col])
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(total, total)).tocsr()
    graph = ((graph + graph.T) > 0).astype(float)
    degree = np.asarray(graph.sum(axis=1)).ravel()
    laplacian = identity(total, format='csr') - diags(1.0 / np.maximum(degree, 1)) @ graph
    operator = laplacian @ laplacian if len(ring) else laplacian   # no surrounding ring: membrane
    free = np.arange(count_fixed, total)
    held = np.arange(count_fixed)
    system = operator[free][:, free].tocsc()
    rhs = -(operator[free][:, held] @ vertices[fixed])
    try:
        solved = spsolve(system, rhs)
        solved = np.asarray(solved).reshape(count_new, 3)
        if np.isfinite(solved).all():
            return solved
    except Exception:
        pass
    return new_vertices


def mesh_adjacency(mesh):
    from scipy.sparse import coo_matrix
    triangles = np.asarray(mesh.triangles)
    n = len(mesh.vertices)
    rows = np.concatenate([triangles[:, 0], triangles[:, 1], triangles[:, 2]])
    cols = np.concatenate([triangles[:, 1], triangles[:, 2], triangles[:, 0]])
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)).tocsr()
    return ((graph + graph.T) > 0).tocsr()


def fill_loops(mesh, loops):
    """Patch the given boundary loops (lists of vertex indices) in place."""
    vertices = np.asarray(mesh.vertices)
    triangles = np.asarray(mesh.triangles)
    adjacency = mesh_adjacency(mesh) if len(loops) else None
    added_vertices, added_triangles = [], []
    count = len(vertices)
    for loop in loops:
        new_vertices, new_triangles = _patch_loop(vertices, list(loop), count, adjacency)
        added_vertices.append(new_vertices)
        added_triangles.append(new_triangles)
        count += len(new_vertices)
    if added_vertices:
        mesh.vertices = o3d.utility.Vector3dVector(np.vstack([vertices] + added_vertices))
        mesh.triangles = o3d.utility.Vector3iVector(np.vstack([triangles] + added_triangles).astype(np.int32))
    return mesh


def fill_small_holes(mesh, max_size):
    """Patch boundary loops whose span is <= max_size. Larger openings stay open: they are
    usually areas the scanner never saw (the hole patch tool can close them on request)."""
    vertices = np.asarray(mesh.vertices)
    loops = boundary_loops(np.asarray(mesh.triangles))
    small = [loop for loop in loops if hole_size(vertices, loop) <= max_size]
    return fill_loops(mesh, small), len(small), len(loops) - len(small)


def list_holes(mesh):
    """Every closed boundary loop with its centre, size and a few outline points for display."""
    vertices = np.asarray(mesh.vertices)
    holes = []
    for loop in boundary_loops(np.asarray(mesh.triangles)):
        ring = vertices[loop]
        outline = ring[np.linspace(0, len(loop) - 1, min(len(loop), 96)).astype(int)]
        holes.append(dict(size=round(hole_size(vertices, loop), 3), edges=len(loop),
                          centre=np.round(ring.mean(axis=0), 4).tolist(),
                          outline=np.round(outline, 3).tolist(), loop=[int(v) for v in loop]))
    holes.sort(key=lambda h: h['size'])
    for i, hole in enumerate(holes):
        hole['id'] = i
    return holes


def final_cleanup(mesh, opt, hole_size, log):
    r = {}
    mesh = _clean_mesh_triangles(mesh)
    mesh, r['small_parts_removed'] = _remove_small_components(mesh, opt.min_part, opt.main_only, opt.max_gap)
    if hole_size > 0:
        mesh, r['holes_filled'], r['holes_left_open'] = fill_small_holes(mesh, hole_size)
        log(f'  filled {r["holes_filled"]} hole(s) up to {hole_size:.3g}; {r["holes_left_open"]} larger opening(s) left')
    if opt.smooth > 0:
        mesh = mesh.filter_smooth_taubin(number_of_iterations=opt.smooth)
        r['taubin_iterations'] = opt.smooth
    if opt.max_triangles and len(mesh.triangles) > opt.max_triangles:
        log(f'  decimating {len(mesh.triangles):,} -> {opt.max_triangles:,} triangles')
        mesh = _clean_mesh_triangles(mesh.simplify_quadric_decimation(opt.max_triangles))
    mesh.compute_vertex_normals()
    mesh.compute_triangle_normals()
    clusters, sizes, _ = mesh.cluster_connected_triangles()
    extent = mesh.get_max_bound() - mesh.get_min_bound()
    r.update(triangles=len(mesh.triangles), vertices=len(mesh.vertices), parts=len(sizes),
             watertight=is_closed(mesh), edge_manifold=bool(mesh.is_edge_manifold()),
             dimensions=np.round(extent, 4).tolist())
    return mesh, r



# ----------------------------------------------------------------------------------- drivers

def _settings(opt, voxel, n_scans, first_is_mesh):
    detail = opt.detail or voxel / 2
    fuse = opt.fuse
    if fuse == 'auto':
        fuse = 'concat' if n_scans == 1 and first_is_mesh else 'poisson'
    return dict(detail=detail, trim=opt.trim or max(2 * detail, 1.5 * voxel), fuse=fuse,
                hole_size=5 * voxel if opt.fill_holes == 0 else opt.fill_holes)


def fuse_and_finish(scans, opt, voxel, output, log, start):
    """Fuse already aligned scans, clean the result, write mesh + report."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    s = _settings(opt, voxel, len(scans), scans[0].mesh is not None)
    if s['fuse'] == 'poisson':
        mesh, fusion = fuse_poisson(scans, s['detail'], opt.depth, s['trim'], log)
    else:
        mesh, fusion = fuse_concat(scans)
    log('Final cleanup')
    mesh, final = final_cleanup(mesh, opt, s['hole_size'], log)
    if not o3d.io.write_triangle_mesh(str(output), mesh):
        raise IOError(f'Could not write {output}')
    report = dict(output=str(output), seconds=round(time.time() - start, 1), units='scan units (Revo Scan: mm)',
                  voxel=voxel, detail=s['detail'], hole_fill_size=s['hole_size'],
                  options=dict(vars(opt)), scans=[sc.report for sc in scans], fusion=fusion, result=final,
                  poor_alignments=[sc.name for sc in scans if sc.report.get('alignment', {}).get('poor')])
    output.with_suffix('.report.json').write_text(json.dumps(report, indent=2))
    log(f'Wrote {output.name}  ({final["triangles"]:,} triangles, {final["parts"]} part(s), '
        f'watertight={final["watertight"]}) in {report["seconds"]} s')
    return mesh, report


def run(inputs, output, opt=None, log=print):
    """Command-line pipeline: everything in one go."""
    opt = opt or Options()
    start = time.time()
    output = Path(output)
    scans = []
    for path in inputs:
        log(f'Loading {Path(path).name}')
        scans.append(load_scan(path))
    for scan in scans:
        log(f'Cleaning {scan.name}')
        clean_scan(scan, opt, opt.voxel or diagonal(scan.pcd) / 400)
    voxel = alignment_voxel(scans, opt)
    log(f'Voxel {voxel:.4g} (scan units)')
    if len(scans) > 1:
        merge_scans(scans, opt, voxel, log)
    if opt.save_intermediate:
        output.parent.mkdir(parents=True, exist_ok=True)
        for i, scan in enumerate(scans):
            o3d.io.write_point_cloud(str(output.with_name(f'{output.stem}_aligned_{i}_{scan.name}.ply')), scan.pcd)
    if opt.view:
        shown = []
        for i, scan in enumerate(scans):
            cloud = scan.pcd.voxel_down_sample(voxel / 2)
            cloud.paint_uniform_color(PALETTE[i % len(PALETTE)])
            shown.append(cloud)
        o3d.visualization.draw_geometries(shown, window_name='Aligned scans (close to continue)')
    _, report = fuse_and_finish(scans, opt, voxel, output, log, start)
    if report['poor_alignments']:
        log('WARNING: poor alignment for ' + ', '.join(report['poor_alignments']) +
            ' - rerun with --view, --manual-fallback or --manual')
    return report


PALETTE = [(0.95, 0.55, 0.1), (0.2, 0.55, 0.95), (0.3, 0.8, 0.35), (0.85, 0.25, 0.6),
           (0.95, 0.85, 0.2), (0.45, 0.85, 0.9), (0.7, 0.45, 0.95), (0.6, 0.6, 0.6)]


# ------------------------------------------------- staged API for the web UI (scanprep_worker)
# Job folder: inputs/<files>, clean_<i>.ply (cleaned, original pose), preview_<i>.bin
# (float32 xyz, original pose), state.json (transforms etc.), out/merged.stl, out/preview.stl

def kabsch(source_points, target_points):
    """Rigid transform (4x4) that best maps source points onto matching target points."""
    src, dst = np.asarray(source_points, float), np.asarray(target_points, float)
    cs, cd = src.mean(axis=0), dst.mean(axis=0)
    u, _, vt = np.linalg.svd((src - cs).T @ (dst - cd))
    d = np.diag([1, 1, np.sign(np.linalg.det(vt.T @ u.T))])
    rotation = vt.T @ d @ u.T
    transform = np.eye(4)
    transform[:3, :3] = rotation
    transform[:3, 3] = cd - rotation @ cs
    return transform


def _save_clean(scan, path):
    ok = (o3d.io.write_triangle_mesh(str(path), scan.mesh) if scan.mesh is not None
          else o3d.io.write_point_cloud(str(path), scan.pcd))
    if not ok:
        raise IOError(f'Could not write {path}')


def _write_preview(pcd, path, voxel, limit=300_000):
    """float32 rows of x y z nx ny nz (original pose) for the browser viewer.
    Thinned only on a voxel grid, never by random sampling: every occupied cell keeps a point,
    so isolated specks always show up. The Cut tool deletes full-resolution points by their
    nearest preview point, so a speck missing from the preview could never be deleted."""
    size = voxel / 2
    down = pcd.voxel_down_sample(size)
    while len(down.points) > limit:
        size *= 1.25
        down = pcd.voxel_down_sample(size)
    if not down.has_normals():
        down.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=3 * voxel, max_nn=30))
    points, normals = np.asarray(down.points), np.asarray(down.normals)
    normals = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    np.hstack([points, normals]).astype('<f4').tofile(path)


def _load_clean(workdir, state):
    scans = []
    for i, item in enumerate(state['scans']):
        scan = load_scan(Path(workdir) / f'clean_{i}.ply')
        scan.name = item['name']
        scan.report = dict(item.get('report', {}))
        scans.append(scan)
    return scans


def _reference_without(scans, transforms, index, voxel):
    reference = o3d.geometry.PointCloud()
    for j, scan in enumerate(scans):
        if j != index:
            reference += o3d.geometry.PointCloud(scan.pcd).transform(np.asarray(transforms[j]))
    return reference.voxel_down_sample(voxel / 2)


def stage_prepare(workdir, state, log):
    """Load, clean and automatically align all scans."""
    workdir = Path(workdir)
    opt = Options(**state['options'])
    opt.manual = opt.manual_fallback = opt.view = False  # manual picking happens in the browser
    scans = []
    for item in state['scans']:
        log(f'Loading {item["name"]}')
        scans.append(load_scan(workdir / 'inputs' / item['file']))
    for i, scan in enumerate(scans):
        log(f'Cleaning {scan.name}')
        clean_scan(scan, opt, opt.voxel or diagonal(scan.pcd) / 400)
        _save_clean(scan, workdir / f'clean_{i}.ply')
        shutil.copyfile(workdir / f'clean_{i}.ply', workdir / f'clean_{i}.auto.ply')  # for "Reset"
    voxel = alignment_voxel(scans, opt)
    state['voxel'] = voxel
    log(f'Voxel {voxel:.4g} (scan units, from the cleaned part)')
    for i, scan in enumerate(scans):
        _write_preview(scan.pcd, workdir / f'preview_{i}.bin', voxel)
    if len(scans) > 1:
        transforms = merge_scans(scans, opt, voxel, log)
    else:
        scans[0].report['alignment'] = dict(method='reference', fitness=1.0, rmse=0.0)
        transforms = [np.eye(4)]
    for item, scan, transform in zip(state['scans'], scans, transforms):
        scan.report.pop('file', None)
        item['report'] = scan.report
        item['kind'] = scan.report['kind']
        item['transform'] = np.asarray(transform).tolist()
    return state


def stage_realign(workdir, state, index, log, source_points=None, reference_points=None):
    """Re-align one scan against all the others: automatically, or from picked point pairs."""
    voxel = state['voxel']
    opt = Options(**state['options'])
    scans = _load_clean(workdir, state)
    transforms = [item['transform'] for item in state['scans']]
    reference = _reference_without(scans, transforms, index, voxel)
    source = scans[index].pcd
    alignment = {}
    if source_points is not None:
        if len(source_points) < 3 or len(source_points) != len(reference_points):
            raise ValueError('Pick at least 3 matching point pairs')
        init = kabsch(source_points, reference_points)
        moved = (init[:3, :3] @ np.asarray(source_points, float).T).T + init[:3, 3]
        alignment['picked_pairs'] = len(source_points)
        alignment['picked_residual'] = round(float(np.sqrt(np.mean(np.sum((moved - reference_points) ** 2, 1)))), 4)
        log(f'Picked-point fit residual {alignment["picked_residual"]} - refining with ICP')
        transform, fitness, rmse = refine_icp(source, reference, voxel, init)
        method = 'manual'
    else:
        log('Automatic re-alignment')
        transform, fitness, rmse = align_auto(source, reference, voxel, opt.seed + 100, attempts=8)
        method = 'auto'
    alignment.update(method=method, fitness=round(fitness, 4), rmse=round(rmse, 5),
                     poor=fitness < opt.min_fitness, transformation=np.round(transform, 8).tolist())
    log(f'  overlap fitness {fitness:.2f}, RMS {rmse:.4f}')
    state['scans'][index]['report']['alignment'] = alignment
    state['scans'][index]['transform'] = np.asarray(transform).tolist()
    state['scans'][index].pop('needs_realign', None)
    return state


def stage_fuse(workdir, state, log, preview_triangles=300_000):
    workdir = Path(workdir)
    start = time.time()
    opt = Options(**state['options'])
    scans = _load_clean(workdir, state)
    for scan, item in zip(scans, state['scans']):
        transform = np.asarray(item['transform'])
        scan.pcd.transform(transform)
        if scan.mesh is not None:
            scan.mesh.transform(transform)
    mesh, report = fuse_and_finish(scans, opt, state['voxel'], workdir / 'out' / 'merged.stl', log, start)
    state['result'] = report['result']
    state['fusion'] = report['fusion']
    state['patched_holes'] = 0
    _clear_history(workdir, state)
    _save_result_extras(workdir, state, mesh, preview_triangles)
    return state


def _save_result_extras(workdir, state, mesh, preview_triangles=300_000):
    """Indexed working copy (for hole patching), browser preview and hole list."""
    out = Path(workdir) / 'out'
    o3d.io.write_triangle_mesh(str(out / 'merged_work.ply'), mesh)
    preview = mesh.simplify_quadric_decimation(preview_triangles) if len(mesh.triangles) > preview_triangles else mesh
    preview.compute_triangle_normals()
    o3d.io.write_triangle_mesh(str(out / 'preview.stl'), preview)
    state['mesh_version'] = state.get('mesh_version', 0) + 1
    holes = list_holes(mesh)
    (out / 'holes.json').write_text(json.dumps(dict(mesh_version=state['mesh_version'], holes=holes)))
    state['result']['holes_open'] = len(holes)


def stage_patch(workdir, state, hole_ids, version, log):
    """Patch the chosen holes of the merged mesh."""
    out = Path(workdir) / 'out'
    listing = json.loads((out / 'holes.json').read_text())
    if listing['mesh_version'] != version or state.get('mesh_version') != version:
        raise ValueError('The merged mesh changed since the holes were listed; reopen Patch holes')
    by_id = {h['id']: h for h in listing['holes']}
    loops = [by_id[i]['loop'] for i in hole_ids if i in by_id]
    if not loops:
        raise ValueError('No holes selected')
    mesh = o3d.io.read_triangle_mesh(str(out / 'merged_work.ply'))
    before = len(mesh.triangles)
    point = _history_point(state)
    log(f'Patching {len(loops)} hole(s), largest {max(by_id[i]["size"] for i in hole_ids if i in by_id):.1f} mm')
    mesh = fill_loops(mesh, loops)
    state['patched_holes'] = state.get('patched_holes', 0) + len(loops)
    _push_history(workdir, state, point, 'Fill holes')
    _store_edited_mesh(workdir, state, mesh)
    log(f'  added {len(mesh.triangles) - before:,} triangles; watertight={state["result"]["watertight"]}')
    return state


UNDO_STEPS = 10


def _history_point(state):
    """What an undo must bring back besides the mesh itself (taken before an edit changes it)."""
    return json.loads(json.dumps({k: state.get(k) for k in ('result', 'patched_holes', 'mesh_triangles_deleted')}))


def _push_history(workdir, state, point, label):
    """Keep the current merged mesh so the edit about to be stored can be undone."""
    history = Path(workdir) / 'out' / 'history'
    history.mkdir(exist_ok=True)
    steps = state.setdefault('mesh_history', [])
    name = f'{int(time.time() * 1000)}'
    shutil.copy2(Path(workdir) / 'out' / 'merged_work.ply', history / f'{name}.ply')
    (history / f'{name}.json').write_text(json.dumps(point))
    steps.append(dict(id=name, label=label))
    while len(steps) > UNDO_STEPS:
        old = steps.pop(0)
        for suffix in ('.ply', '.json'):
            (history / f'{old["id"]}{suffix}').unlink(missing_ok=True)


def _clear_history(workdir, state):
    shutil.rmtree(Path(workdir) / 'out' / 'history', ignore_errors=True)
    state['mesh_history'] = []


def stage_mesh_undo(workdir, state, log):
    """Put the merged mesh back as it was before the last edit (fill holes, delete, smooth, even)."""
    steps = state.get('mesh_history') or []
    if not steps:
        raise ValueError('Nothing to undo')
    step = steps[-1]
    history = Path(workdir) / 'out' / 'history'
    mesh = o3d.io.read_triangle_mesh(str(history / f'{step["id"]}.ply'))
    if not len(mesh.triangles):
        raise ValueError('The saved copy for this undo is missing')
    point = json.loads((history / f'{step["id"]}.json').read_text())
    state.update(point)
    _store_edited_mesh(workdir, state, mesh)
    steps.pop()
    for suffix in ('.ply', '.json'):
        (history / f'{step["id"]}{suffix}').unlink(missing_ok=True)
    log(f'Undid: {step["label"]}')
    return state


def _store_edited_mesh(workdir, state, mesh):
    """Write an edited merged mesh (STL, working copy, preview, hole list) and refresh the stats."""
    out = Path(workdir) / 'out'
    mesh.compute_vertex_normals()
    mesh.compute_triangle_normals()
    if not o3d.io.write_triangle_mesh(str(out / 'merged.stl'), mesh):
        raise IOError('Could not write merged.stl')
    clusters, sizes, _ = mesh.cluster_connected_triangles()
    extent = mesh.get_max_bound() - mesh.get_min_bound()
    state['result'].update(triangles=len(mesh.triangles), vertices=len(mesh.vertices), parts=len(sizes),
                           watertight=is_closed(mesh), edge_manifold=bool(mesh.is_edge_manifold()),
                           dimensions=np.round(extent, 4).tolist())
    _save_result_extras(workdir, state, mesh)
    report_path = out / 'merged.report.json'
    if report_path.is_file():
        report = json.loads(report_path.read_text())
        report['result'] = state['result']
        report['patched_holes'] = state.get('patched_holes', 0)
        report['mesh_triangles_deleted'] = state.get('mesh_triangles_deleted', 0)
        report_path.write_text(json.dumps(report, indent=2))


def _mesh_selection(out, mesh, packed):
    """Full-mesh triangles the user selected. The browser shows preview.stl (decimated when the
    mesh is large) and sends one bit per preview triangle; every triangle of the full mesh
    follows the nearest preview triangle, so exactly what was selected on screen is affected."""
    import base64
    preview = o3d.io.read_triangle_mesh(str(out / 'preview.stl'))
    preview_centres = np.asarray(preview.vertices)[np.asarray(preview.triangles)].mean(axis=1)
    flags = np.unpackbits(np.frombuffer(base64.b64decode(packed), np.uint8), bitorder='little')
    flags = flags[:len(preview_centres)].astype(bool)
    if len(flags) != len(preview_centres):
        raise ValueError('Selection does not match the mesh preview')
    if not flags.any():
        raise ValueError('Nothing selected')
    centres = np.asarray(mesh.vertices)[np.asarray(mesh.triangles)].mean(axis=1)
    _, nearest = cKDTree(preview_centres).query(centres, workers=-1)
    return flags[nearest]


def smooth_region(mesh, selected):
    """Replace the selected triangles' surface by the smoothest surface (biharmonic fairing)
    that joins the untouched mesh around it, carrying on its curvature. Vertices used only by
    selected triangles move; every other vertex stays put. Returns the number of moved vertices."""
    from scipy.sparse import diags, identity
    from scipy.sparse.linalg import spsolve
    triangles = np.asarray(mesh.triangles)
    vertices = np.asarray(mesh.vertices)
    touched_kept = np.zeros(len(vertices), bool)
    touched_kept[triangles[~selected].ravel()] = True
    free = np.setdiff1d(np.unique(triangles[selected].ravel()), np.flatnonzero(touched_kept))
    if not len(free):
        return 0
    adjacency = mesh_adjacency(mesh).astype(float)
    # Only the free vertices and two rings around them take part in the solve.
    region = np.zeros(len(vertices), bool)
    region[free] = True
    for _ in range(2):
        region |= np.asarray(adjacency[region].sum(axis=0)).ravel() > 0
    local = np.flatnonzero(region)
    graph = adjacency[local][:, local]
    degree = np.asarray(adjacency[local].sum(axis=1)).ravel()   # true degree, not the cropped one
    laplacian = identity(len(local), format='csr') - diags(1.0 / np.maximum(degree, 1)) @ graph
    operator = (laplacian @ laplacian).tocsr()
    is_free = np.isin(local, free)
    f, h = np.flatnonzero(is_free), np.flatnonzero(~is_free)
    rhs = -(operator[f][:, h] @ vertices[local[h]])
    solved = np.asarray(spsolve(operator[f][:, f].tocsc(), rhs)).reshape(len(f), 3)
    if not np.isfinite(solved).all():
        raise ValueError('Could not smooth that area; try a smaller selection')
    vertices = vertices.copy()
    vertices[local[f]] = solved
    mesh.vertices = o3d.utility.Vector3dVector(vertices)
    return len(f)


def even_region(mesh, selected, max_shift=0.3, sharpness=0.35, normal_passes=50, vertex_passes=100):
    """Even out bumps in the selected area without rounding its edges (bilateral normal
    filtering): each face's direction is averaged only with nearby faces that already point
    roughly the same way, so the two sides of a sharp edge never mix; the points are then moved
    to fit those calmer directions. No point moves more than max_shift (mm), so edges and rims
    stay where they were. Returns the number of vertices that may move."""
    from scipy.sparse import coo_matrix, csr_matrix
    triangles = np.asarray(mesh.triangles)
    original = np.asarray(mesh.vertices).copy()
    vertices = original.copy()
    touched_kept = np.zeros(len(vertices), bool)
    touched_kept[triangles[~selected].ravel()] = True
    free = np.zeros(len(vertices), bool)
    free[triangles[selected].ravel()] = True
    free &= ~touched_kept
    if not free.any():
        return 0
    incidence = csr_matrix((np.ones(triangles.size), (np.repeat(np.arange(len(triangles)), 3), triangles.ravel())),
                           shape=(len(triangles), len(vertices)))
    moving = np.flatnonzero(incidence[:, free].sum(axis=1).A1 > 0)        # faces that can change
    near = incidence[moving].sum(axis=0).A1 > 0
    faces = np.flatnonzero(incidence[:, near].sum(axis=1).A1 > 0)         # plus a ring for context
    tri = triangles[faces]
    local = incidence[faces]
    pairs = (local @ local.T).tocoo()                                     # faces sharing a vertex
    i, j = pairs.row, pairs.col

    def geometry(points):
        a, b, c = points[tri[:, 0]], points[tri[:, 1]], points[tri[:, 2]]
        cross = np.cross(b - a, c - a)
        area = np.linalg.norm(cross, axis=1)
        return cross / np.maximum(area, 1e-12)[:, None], (a + b + c) / 3, area / 2

    normals, _, areas = geometry(vertices)
    for _ in range(normal_passes):
        weight = areas[j] * np.exp(-np.sum((normals[i] - normals[j]) ** 2, axis=1) / (2 * sharpness ** 2))
        blended = coo_matrix((weight, (i, j)), shape=(len(faces), len(faces))).tocsr() @ normals
        normals = blended / np.maximum(np.linalg.norm(blended, axis=1, keepdims=True), 1e-12)
    corners = tri.ravel()
    count = np.bincount(corners, minlength=len(vertices)).astype(float)
    for _ in range(vertex_passes):
        centres = vertices[tri].mean(axis=1)
        pull = np.repeat(normals, 3, axis=0) * np.einsum(
            'ij,ij->i', np.repeat(normals, 3, axis=0), np.repeat(centres, 3, axis=0) - vertices[corners])[:, None]
        step = np.zeros_like(vertices)
        np.add.at(step, corners, pull)
        step[free] /= np.maximum(count[free], 1)[:, None]
        vertices[free] += step[free]
        shift = vertices - original
        length = np.linalg.norm(shift, axis=1)
        too_far = length > max_shift
        vertices[too_far] = original[too_far] + shift[too_far] * (max_shift / length[too_far])[:, None]
    mesh.vertices = o3d.utility.Vector3dVector(vertices)
    return int(free.sum())


def stage_mesh_smooth(workdir, state, packed, version, log, mode='smooth', max_shift=0.3):
    """Smooth the triangles the user selected on the merged mesh. mode 'smooth' rebuilds the area
    from its surroundings (rough patches); 'even' flattens bumps but keeps edges and their
    position (bumpy rims), moving no point more than max_shift mm."""
    out = Path(workdir) / 'out'
    if state.get('mesh_version') != version:
        raise ValueError('The merged mesh changed since editing started; open the selection tools again')
    mesh = o3d.io.read_triangle_mesh(str(out / 'merged_work.ply'))
    selected = _mesh_selection(out, mesh, packed)
    point = _history_point(state)
    if mode == 'even':
        log(f'Evening {int(selected.sum()):,} of {len(selected):,} triangles (edges kept, max move {max_shift:g} mm)')
        moved = even_region(mesh, selected, max_shift=max_shift)
    else:
        log(f'Smoothing {int(selected.sum()):,} of {len(selected):,} triangles')
        moved = smooth_region(mesh, selected)
    if not moved:
        raise ValueError('Select an area (not just a thin strip) to smooth')
    _push_history(workdir, state, point, 'Even' if mode == 'even' else 'Smooth')
    _store_edited_mesh(workdir, state, mesh)
    log(f'  reshaped {moved:,} vertices')
    return state


def stage_mesh_edit(workdir, state, packed, version, log):
    """Delete the triangles the user selected on the merged mesh."""
    out = Path(workdir) / 'out'
    if state.get('mesh_version') != version:
        raise ValueError('The merged mesh changed since editing started; open the selection tools again')
    mesh = o3d.io.read_triangle_mesh(str(out / 'merged_work.ply'))
    before = len(mesh.triangles)
    remove = _mesh_selection(out, mesh, packed)
    point = _history_point(state)
    if remove.all():
        raise ValueError('That would delete the whole mesh')
    log(f'Deleting {int(remove.sum()):,} of {before:,} triangles')
    mesh.remove_triangles_by_mask(remove)
    mesh.remove_unreferenced_vertices()
    # Tidy crumbs the cut left floating (tiny pieces only; the user decided what goes).
    opt = Options(**state['options'])
    mesh, crumbs = _remove_small_components(mesh, min(opt.min_part, 0.002))
    removed = before - len(mesh.triangles)
    state['mesh_triangles_deleted'] = state.get('mesh_triangles_deleted', 0) + removed
    _push_history(workdir, state, point, 'Delete')
    _store_edited_mesh(workdir, state, mesh)
    log(f'  removed {removed:,} triangles ({crumbs} loose piece(s) tidied); '
        f'{state["result"]["holes_open"]} opening(s) now - use Fill Holes to close them')
    return state


def cut_mask(points, cuts):
    """Points selected by screen-space lasso cuts. Each cut: matrix (row-major 4x4 that maps the
    scan's original coordinates to clip space, i.e. projection*view*scanTransform), polygon
    (lasso in normalised device coordinates) and mode: 'delete' (remove inside) or 'keep'
    (remove outside). Selection goes through the whole depth, like Revo Scan's lasso."""
    from matplotlib.path import Path as Polygon
    homogeneous = np.c_[points, np.ones(len(points))]
    remove = np.zeros(len(points), bool)
    for cut in cuts:
        clip = homogeneous @ np.asarray(cut['matrix'], float).reshape(4, 4).T
        w = clip[:, 3]
        front = w > 1e-9
        ndc = clip[:, :2] / np.where(front, w, 1.0)[:, None]
        inside = Polygon(np.asarray(cut['polygon'], float)).contains_points(ndc) & front
        remove |= ~inside if cut.get('mode') == 'keep' else inside
    return remove


def _refresh_scan_files(workdir, index, scan, voxel):
    _save_clean(scan, Path(workdir) / f'clean_{index}.ply')
    _write_preview(scan.pcd, Path(workdir) / f'preview_{index}.bin', voxel)


def deleted_from_preview(workdir, index, points, packed, version, expected_version):
    """Full-resolution points to delete, from the browser's per-preview-point delete flags
    (bit-packed, little bit order). Each point follows its nearest preview point, so the
    server removes exactly what the user saw disappear."""
    import base64
    if version != expected_version:
        raise ValueError('This scan changed since the cut view was opened; open ✂ Cut junk again')
    preview = np.fromfile(Path(workdir) / f'preview_{index}.bin', '<f4').reshape(-1, 6)[:, :3].astype(float)
    flags = np.unpackbits(np.frombuffer(base64.b64decode(packed), np.uint8), bitorder='little')[:len(preview)].astype(bool)
    if len(flags) != len(preview):
        raise ValueError('Cut data does not match the scan preview')
    _, nearest = cKDTree(preview).query(points, workers=-1)
    return flags[nearest]


def stage_edit(workdir, state, index, cuts, log, realign=False, deleted=None, version=None):
    """Delete hand-selected regions from one cleaned scan and tidy leftovers. The selection is
    either the browser's deleted-preview-point flags (deleted) or lasso cuts (cuts)."""
    opt = Options(**state['options'])
    item = state['scans'][index]
    scan = load_scan(Path(workdir) / f'clean_{index}.ply')
    if deleted is not None:
        remove = deleted_from_preview(workdir, index, np.asarray(scan.pcd.points), deleted, version,
                                      item.get('preview_version', 1))
    else:
        remove = cut_mask(np.asarray(scan.pcd.points), cuts)
    if remove.all():
        raise ValueError('That cut would delete the whole scan')
    log(f'Cutting {int(remove.sum()):,} points from {item["name"]}')
    # Only tidy tiny crumbs left by the cut. No distance rule here: the user decides by hand
    # what goes, and a cut through the part must not silently delete the far side.
    crumbs = Options(**{**state['options'], 'main_only': False, 'min_part': min(opt.min_part, 0.002)})
    if scan.mesh is not None:
        scan.mesh.remove_vertices_by_mask(remove)
        scan.mesh, _ = _remove_small_components(_clean_mesh_triangles(scan.mesh), crumbs.min_part)
        scan.mesh.compute_vertex_normals()
        scan.pcd = o3d.geometry.PointCloud(scan.mesh.vertices)
        scan.pcd.normals = scan.mesh.vertex_normals
    else:
        scan.pcd = scan.pcd.select_by_index(np.flatnonzero(~remove))
        debris = _small_cluster_mask(scan.pcd, state['voxel'], crumbs)
        scan.pcd = scan.pcd.select_by_index(np.flatnonzero(~debris))
    report = item.setdefault('report', {})
    removed = report.get('points_after_clean', len(remove)) - len(scan.pcd.points)
    report['manual_points_removed'] = report.get('manual_points_removed', 0) + removed
    item['preview_version'] = item.get('preview_version', 1) + 1
    report['points_after_clean'] = len(scan.pcd.points)
    _refresh_scan_files(workdir, index, scan, state['voxel'])
    return _after_change(workdir, state, index, log, realign)


def _after_change(workdir, state, index, log, realign):
    """A scan's points changed: re-align now, or flag what needs re-aligning (user's choice)."""
    if realign and index > 0:
        return stage_realign(workdir, state, index, log)
    if len(state['scans']) > 1:
        # Changing the reference moves the target the other scans were aligned to.
        for j, other in enumerate(state['scans']):
            if (index > 0 and j == index) or (index == 0 and j > 0):
                other['needs_realign'] = True
        log('Cuts saved. Press Auto realign when you have finished cutting.')
    return state


def stage_reset(workdir, state, index, log, realign=False):
    """Undo manual cuts: back to the automatically cleaned scan."""
    workdir = Path(workdir)
    shutil.copyfile(workdir / f'clean_{index}.auto.ply', workdir / f'clean_{index}.ply')
    scan = load_scan(workdir / f'clean_{index}.ply')
    _write_preview(scan.pcd, workdir / f'preview_{index}.bin', state['voxel'])
    report = state['scans'][index].setdefault('report', {})
    report.pop('manual_points_removed', None)
    report.pop('specks_removed', None)
    state['scans'][index]['preview_version'] = state['scans'][index].get('preview_version', 1) + 1
    report['points_after_clean'] = len(scan.pcd.points)
    log(f'Restored the automatic cleanup of {state["scans"][index]["name"]}')
    return _after_change(workdir, state, index, log, realign)


def remove_scan(workdir, state, index, log):
    """Drop one scan from the job: delete its files and shift the later scans' files down by one.
    All transforms are in one shared world frame, so the others stay aligned; if the reference
    is removed, the next scan becomes the reference. The merged mesh must be rebuilt."""
    workdir = Path(workdir)
    count = len(state['scans'])
    if count < 2:
        raise ValueError('A job needs at least one scan; delete the job instead')
    if not 0 <= index < count:
        raise ValueError('Unknown scan')
    item = state['scans'].pop(index)
    for name in (f'clean_{index}.ply', f'clean_{index}.auto.ply', f'preview_{index}.bin'):
        (workdir / name).unlink(missing_ok=True)
    if item.get('file'):
        (workdir / 'inputs' / item['file']).unlink(missing_ok=True)
    for j in range(index + 1, count):
        for pattern in ('clean_{}.ply', 'clean_{}.auto.ply', 'preview_{}.bin'):
            source = workdir / pattern.format(j)
            if source.is_file():
                os.replace(source, workdir / pattern.format(j - 1))
    if index == 0:
        reference = state['scans'][0]
        reference.pop('needs_realign', None)
        reference.setdefault('report', {})['alignment'] = dict(method='reference', fitness=1.0, rmse=0.0)
    state['scan_set'] = state.get('scan_set', 0) + 1   # tells the browser its cached previews are stale
    if state.get('status') == 'done':
        state['status'] = 'aligned'                     # merged mesh still contains the removed scan
    log(f'Removed scan {item["name"]}' + (f'; {state["scans"][0]["name"]} is now the reference' if index == 0 else '')
        + '. Rebuild the merged mesh to drop it from the result.')
    return state


def stage_specks(workdir, state, log, trim=0.8):
    """Remove scan-edge fuzz from every scan.
    1. Specks: small groups of points floating off the surface the other scans measured
       ('off' = farther than the measured scan-to-scan noise). Large off regions (surface only
       this scan saw, or supports) are left alone.
    2. Edge trim: the strip within `trim` mm of a scan's own border (where the scanner looked at
       a grazing angle and is noisiest), but only where another scan also measured the surface,
       so nothing only one scan saw is lost."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components, dijkstra
    workdir = Path(workdir)
    voxel = state['voxel']
    opt = Options(**state['options'])
    scans = _load_clean(workdir, state)
    if len(scans) < 2:
        raise ValueError('Edge speck removal compares scans with each other: it needs two or more scans')
    world, points_world = [], []
    for scan, item in zip(scans, state['scans']):
        t = np.asarray(item['transform'])
        points_world.append(np.asarray(scan.pcd.points) @ t[:3, :3].T + t[:3, 3])
        world.append(_thin(points_world[-1], voxel / 2))
    distances = []
    for i in range(len(scans)):
        others = cKDTree(np.vstack([w for j, w in enumerate(world) if j != i]))
        distances.append(others.query(points_world[i], distance_upper_bound=5.0, workers=-1)[0])
    noise = float(np.median(np.concatenate(distances)))     # typical scan-to-scan distance
    low = max(0.25, 4 * noise)
    # Another scan measured the SAME surface here (tight: on a thin wall the far face is close by
    # and must not count as coverage).
    covered = low
    log(f'Edge specks: off-surface = farther than {low:.2f} mm from the other scans '
        f'(measured noise {noise:.2f} mm); edge trim {trim:.2f} mm where covered')
    # Distance along each scan's surface to its own border (only needed up to `trim`).
    to_border = []
    for scan, points in zip(scans, points_world):
        result = np.full(len(points), np.inf)
        if trim > 0 and scan.mesh is not None:
            tri = np.asarray(scan.mesh.triangles)
            key = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
            unique_edges, counts = np.unique(key, axis=0, return_counts=True)
            border = np.unique(unique_edges[counts == 1])
            if len(border):
                length = np.linalg.norm(points[unique_edges[:, 0]] - points[unique_edges[:, 1]], axis=1)
                graph = coo_matrix((length, (unique_edges[:, 0], unique_edges[:, 1])), shape=(len(points),) * 2).tocsr()
                result = dijkstra(graph, directed=False, indices=border, min_only=True, limit=trim)
        to_border.append(result)
    # Coverage for trimming comes only from other scans' points that are NOT in their own border
    # strip; otherwise two scans ending at the same place would each trim theirs and leave a gap.
    interior = [_thin(p[b > trim], voxel / 2) for p, b in zip(points_world, to_border)]
    total = 0
    for i, (scan, item) in enumerate(zip(scans, state['scans'])):
        points, distance = points_world[i], distances[i]
        off = distance > low
        n = len(points)
        trimmed = np.zeros(n, bool)
        candidates = np.flatnonzero(to_border[i] <= trim)
        if len(candidates):
            cover = cKDTree(np.vstack([w for j, w in enumerate(interior) if j != i]))
            trimmed[candidates] = cover.query(points[candidates], distance_upper_bound=covered * 1.01,
                                              workers=-1)[0] <= covered
        if scan.mesh is not None:
            tri = np.asarray(scan.mesh.triangles)
            all_edges = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
            edges = all_edges[off[all_edges[:, 0]] & off[all_edges[:, 1]]]
            graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n))
        else:
            near = cKDTree(points[off]).query_pairs(1.5 * voxel, output_type='ndarray')
            index = np.flatnonzero(off)
            graph = coo_matrix((np.ones(len(near)), (index[near[:, 0]], index[near[:, 1]])), shape=(n, n))
        _, labels = connected_components(graph, directed=False)
        sizes = np.bincount(labels[off], minlength=labels.max() + 1)
        # Specks are tiny (a few points). A strip of thin-wall edge face that only this scan saw
        # is also 'off', but hundreds of points: keep it.
        small = (off & (sizes[labels] <= 30)) | trimmed
        removed = int(small.sum())
        if removed:
            if scan.mesh is not None:
                scan.mesh.remove_vertices_by_mask(small)
                scan.mesh, _ = _remove_small_components(_clean_mesh_triangles(scan.mesh), min(opt.min_part, 0.002))
                scan.mesh.compute_vertex_normals()
                scan.pcd = o3d.geometry.PointCloud(scan.mesh.vertices)
                scan.pcd.normals = scan.mesh.vertex_normals
            else:
                scan.pcd = scan.pcd.select_by_index(np.flatnonzero(~small))
            report = item.setdefault('report', {})
            report['specks_removed'] = report.get('specks_removed', 0) + removed
            report['points_after_clean'] = len(scan.pcd.points)
            item['preview_version'] = item.get('preview_version', 1) + 1
            _refresh_scan_files(workdir, i, scan, voxel)
        total += removed
        log(f'  {item["name"]}: removed {removed:,} points ({int(trimmed.sum()):,} edge trim)')
    state['specks_last_run'] = total
    return state
