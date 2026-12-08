"""Clean, merge and clean up Revopoint (or any) 3D scans.

Examples
  scanprep top.ply bottom.ply side.ply -o merged.stl
  scanprep top.ply bottom.ply --remove-plane --view --manual-fallback
  scanprep single_scan.ply -o cleaned.stl            (cleanup only)
Lengths are in scan units (Revo Scan exports millimetres).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend.scanprep import Options, run  # noqa: E402


def main(argv=None):
    p = argparse.ArgumentParser(prog='scanprep', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('inputs', nargs='+', help='scan files (PLY, OBJ, STL); the first is the reference position')
    p.add_argument('-o', '--output', help='output mesh (.stl, .ply, .obj); default <first>_merged.stl')
    g = p.add_argument_group('cleanup of each scan')
    g.add_argument('--remove-plane', action='store_true', help='remove turntable/table surface under the part')
    g.add_argument('--outlier-std', type=float, default=2.0, help='outlier strictness for point clouds (lower = stricter, 0 = off)')
    g.add_argument('--min-part', type=float, default=0.005, help='drop pieces smaller than this fraction of the largest (default 0.005)')
    g.add_argument('--keep-all-pieces', action='store_true', help='keep pieces far from the main object (default: drop them)')
    g.add_argument('--max-gap', type=float, default=0, help='pieces within this many mm of the part are kept (default auto)')
    g = p.add_argument_group('alignment')
    g.add_argument('--voxel', type=float, default=0, help='alignment resolution in mm (default: size/400)')
    g.add_argument('--manual', action='store_true', help='align every scan by picking 3+ matching points')
    g.add_argument('--manual-fallback', action='store_true', help='pick points only when automatic alignment is poor')
    g.add_argument('--min-fitness', type=float, default=0.3, help='overlap fitness below this is reported as poor')
    g.add_argument('--view', action='store_true', help='show aligned scans in colour before merging')
    g = p.add_argument_group('merge and final cleanup')
    g.add_argument('--fuse', choices=['auto', 'poisson', 'concat'], default='auto',
                   help='poisson = one blended surface (default for 2+ scans); concat = keep original triangles')
    g.add_argument('--detail', type=float, default=0, help='point spacing for the merged surface in mm (default voxel/2)')
    g.add_argument('--depth', type=int, default=0, help='Poisson depth (default auto, 7-11)')
    g.add_argument('--trim', type=float, default=0, help='remove invented surface farther than this from scan data (default 2*detail)')
    g.add_argument('--fill-holes', type=float, default=0, help='fill holes up to this size in mm (default 5*voxel, -1 = off)')
    g.add_argument('--smooth', type=int, default=0, help='Taubin smoothing iterations (default 0)')
    g.add_argument('--max-triangles', type=int, default=1_500_000, help='decimate above this (0 = never)')
    g.add_argument('--save-intermediate', action='store_true', help='also save each cleaned, aligned scan')
    a = p.parse_args(argv)

    output = a.output or str(Path(a.inputs[0]).with_name(Path(a.inputs[0]).stem + '_merged.stl'))
    opt = Options(voxel=a.voxel, detail=a.detail, remove_plane=a.remove_plane, outlier_std=a.outlier_std,
                  min_part=a.min_part, main_only=not a.keep_all_pieces, max_gap=a.max_gap, manual=a.manual, manual_fallback=a.manual_fallback,
                  min_fitness=a.min_fitness, fuse=a.fuse, depth=a.depth, trim=a.trim, fill_holes=a.fill_holes,
                  smooth=a.smooth, max_triangles=a.max_triangles, view=a.view, save_intermediate=a.save_intermediate)
    report = run(a.inputs, output, opt)
    return 1 if report['poor_alignments'] else 0


if __name__ == '__main__':
    sys.exit(main())
