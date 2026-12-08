import json
import os
import traceback
from .store import DATA, ROOT, get, update
from .geometry import load_mesh, inspect, detect_planes, make_plan, deviation
from .cad import generate,validate_step_transfer
from .surfaces import reconstruct


def execute(job_id, action, options=None):
    directory = DATA/job_id
    def log(message):
        with (directory/'job.log').open('a',encoding='utf-8') as stream:
            stream.write(message+'\n')
    try:
        log('Starting '+action)
        job = get(job_id)
        payload = job['payload']
        mesh = load_mesh(directory/payload['source'])
        if action == 'analyze':
            payload.update(analysis=inspect(mesh), planes=detect_planes(mesh))
            # Browser representation; source bytes are never rewritten.
            mesh.export(directory/'preview.stl')
            update(job_id,'review',payload)
        elif action in ('build','reconstruct'):
            if action=='build':
                plane = next(p for p in payload['planes'] if p['id']==options['plane_id'])
                plan = make_plan(plane,options['units'],options['thickness_mm'])
            else:
                scale={'mm':1.,'cm':10.,'m':1000.,'inch':25.4}[options['units']]
                plan=dict(schema_version=1,operation='measured_surface_patches',units='mm',
                    scan_scale=scale,scan_units=options['units'],source_sha256=payload['sha256'],scope='all_scanned_surfaces',
                    requested_target='complete_cover',fit_threshold_mm=options['tolerance_mm'],
                    patch_size_mm=options['patch_size_mm'],
                    disclosure='Experimental surface compound. No missing geometry inferred. Unfitted regions retain explicitly labelled source facets. Not a certified solid or native Geomagic feature tree.')
            (directory/'plan.json').write_text(json.dumps(plan,indent=2))
            payload['plan'] = plan
            if action=='build': payload['cad'] = generate(plan,directory)
            else:
                physical=mesh.copy();physical.apply_scale(plan['scan_scale'])
                def progress(message):
                    log(message);payload['progress']=message;update(job_id,'building',payload)
                payload['cad']=reconstruct(physical,directory,options['tolerance_mm'],options['patch_size_mm'],progress)
                payload['cad']['step_validation']=validate_step_transfer(directory,progress)
                payload['cad']['cad_faces']=payload['cad']['step_validation']['faces']
                progress('Measuring bidirectional scan-to-CAD deviation')
            payload['deviation'] = deviation(mesh,directory/'cad.stl',plan['scan_scale'])
            if action=='reconstruct':
                from .geometry import reverse_deviation
                payload['deviation']['cad_to_scan']=reverse_deviation(mesh,directory/'cad.stl',plan['scan_scale'])
                payload['cad']['deviation_summary']={
                    'scan_to_cad':{key:payload['deviation'][key] for key in ('rms','p95','maximum','units','method')},
                    'cad_to_scan':payload['deviation']['cad_to_scan']}
                (directory/'reconstruction_report.json').write_text(json.dumps(payload['cad'],indent=2))
                payload['progress']='Surface candidate ready for review; complete cover not certified'
            update(job_id,'cad_review',payload)
        log('Completed '+action)
    except Exception as error:
        log(traceback.format_exc())
        update(job_id,'error',error=str(error))
