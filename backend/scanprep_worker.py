"""Runs one scan-prep stage for a job folder in its own process (Open3D crashes cannot take the
web server down).  Usage: python -m backend.scanprep_worker <job_dir> <stage> [args.json]"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

STAGES = {'prepare': 'aligned', 'realign': 'aligned', 'edit': 'aligned', 'reset': 'aligned', 'fuse': 'done',
          'patch': 'done', 'specks': 'aligned', 'meshedit': 'done', 'meshsmooth': 'done', 'meshundo': 'done'}


def read_state(job):
    return json.loads((Path(job) / 'state.json').read_text(encoding='utf-8'))


def write_state(job, state):
    state['updated'] = time.time()
    temporary = Path(job) / 'state.json.tmp'
    temporary.write_text(json.dumps(state, indent=1), encoding='utf-8')
    os.replace(temporary, Path(job) / 'state.json')


def main(job, stage, args_path=None):
    from backend import scanprep
    job = Path(job)
    args = json.loads(Path(args_path).read_text(encoding='utf-8')) if args_path else {}

    def log(message):
        with (job / 'log.txt').open('a', encoding='utf-8') as stream:
            stream.write(time.strftime('%H:%M:%S ') + message + '\n')
        state = read_state(job)
        state['progress'] = message
        write_state(job, state)

    try:
        log(f'--- {stage} started')
        state = read_state(job)
        if stage == 'prepare':
            state = scanprep.stage_prepare(job, state, log)
        elif stage == 'realign':
            state = scanprep.stage_realign(job, state, args['index'], log,
                                           args.get('source_points'), args.get('reference_points'))
        elif stage == 'edit':
            state = scanprep.stage_edit(job, state, args['index'], args.get('cuts'), log,
                                        deleted=args.get('deleted'), version=args.get('preview_version'))
        elif stage == 'specks':
            state = scanprep.stage_specks(job, state, log, trim=args.get('trim', 0.8))
        elif stage == 'patch':
            state = scanprep.stage_patch(job, state, args['holes'], args['mesh_version'], log)
        elif stage == 'meshedit':
            state = scanprep.stage_mesh_edit(job, state, args['deleted'], args['mesh_version'], log)
        elif stage == 'meshundo':
            state = scanprep.stage_mesh_undo(job, state, log)
        elif stage == 'meshsmooth':
            state = scanprep.stage_mesh_smooth(job, state, args['selected'], args['mesh_version'], log,
                                               args.get('mode', 'smooth'), args.get('max_shift', 0.3))
        elif stage == 'reset':
            state = scanprep.stage_reset(job, state, args['index'], log)
        elif stage == 'fuse':
            state['options'].update(args.get('options', {}))
            state.pop('result', None)
            state = scanprep.stage_fuse(job, state, log)
        else:
            raise ValueError(f'Unknown stage {stage}')
        state.update(status=STAGES[stage], error=None, progress=f'{stage} finished')
        write_state(job, state)
        log(f'--- {stage} finished')
    except Exception as error:
        with (job / 'log.txt').open('a', encoding='utf-8') as stream:
            stream.write(traceback.format_exc())
        state = read_state(job)
        # A failed re-align/fuse leaves the earlier alignment usable.
        # A failed patch or mesh edit keeps the merged mesh it started from.
        failed_status = 'done' if stage in ('patch', 'meshedit', 'meshsmooth', 'meshundo') and state.get('result') else 'aligned'
        state.update(status=failed_status if stage != 'prepare' and state.get('voxel') else 'error',
                     error=f'{stage}: {error}')
        write_state(job, state)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
