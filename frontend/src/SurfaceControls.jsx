import React,{useEffect,useState} from 'react';

export default function SurfaceControls({job,locked,action}){
 const [units,setUnits]=useState(''),[tolerance,setTolerance]=useState('0.3');
 useEffect(()=>{setUnits(job.payload.confirmed_units||job.payload.plan?.scan_units||
  (job.payload.plan?.operation==='measured_surface_patches'?({1:'mm',10:'cm',1000:'m',25.4:'inch'}[job.payload.plan.scan_scale]):'')||'');},[job.id,job.payload.confirmed_units,job.payload.plan?.operation,job.payload.plan?.scan_scale]);
 const report=job.payload.cad?.model_type==='surface_candidate'?job.payload.cad:null;
 return <div className="surface-controls"><h3>03 / Reconstruct curved scans</h3>
 <p>Fit measured CAD surfaces across the scan, including captured back surfaces and disconnected components. Openings remain open. Unscanned geometry and mounting functions are not inferred.</p>
 <label>Confirm scan units for reconstruction<select aria-label="Reconstruction units" value={units} onChange={e=>setUnits(e.target.value)}><option value="">Select units…</option>{['mm','cm','m','inch'].map(u=><option key={u}>{u}</option>)}</select></label>
 <label>Initial surface fit threshold (mm)<input aria-label="Surface fit threshold" type="number" min="0.05" max="2" step="0.05" value={tolerance} onChange={e=>setTolerance(e.target.value)}/></label>
 <p>This threshold controls local fitting, not guaranteed final accuracy. Failed regions retain labelled scan facets. Patch seams require inspection and stitching in Geomagic.</p>
 <button className="primary" disabled={locked||!units||Number(tolerance)<.05||Number(tolerance)>2||!Number.isFinite(Number(tolerance))} onClick={()=>action('reconstruct',{units,scope:'all_scanned_surfaces',tolerance_mm:Number(tolerance),patch_size_mm:15})}>Reconstruct all scanned surfaces</button>
 <p>Automatic geometric fitting · no external AI model connected</p>
 {job.payload.progress&&<div className="notice" role="status">{job.payload.progress}</div>}
 {report&&<><h3>Surface reconstruction candidate</h3><p><b>{report.fitted_patches.toLocaleString()} fitted patches</b> · {report.fitted_area_percent.toFixed(2)}% of scan area fitted<br/>{report.unresolved_facets.toLocaleString()} retained source facets · {report.degenerate_faces_excluded} degenerate faces excluded</p>
 <div className="notice">This is a surface compound, not a stitched solid or certified complete cover. Back surfaces and mounting geometry are included only where captured in the scan.</div>
 {report.step_validation?.valid&&<p>STEP transfer: independently re-imported and valid · {report.step_validation.faces.toLocaleString()} CAD faces{report.step_validation.trim_subdivision?' · trim domains subdivided on their original curved surfaces to preserve holes':''}.</p>}
 <details><summary>Reconstruction limitations</summary>{report.warnings.map(w=><p key={w}>{w}</p>)}</details>
 <div className="log-links"><a target="_blank" href={`/api/jobs/${job.id}/files/reconstruction_report.json`}>Fit report</a><a href={`/api/jobs/${job.id}/files/surface_patches.json`}>Surface controls JSON</a></div>
 {job.payload.deviation?.cad_to_scan&&<p>CAD → scan RMS: {job.payload.deviation.cad_to_scan.rms.toFixed(3)} mm · P95: {job.payload.deviation.cad_to_scan.p95.toFixed(3)} mm · Max: {job.payload.deviation.cad_to_scan.maximum.toFixed(3)} mm</p>}
 </>}
 </div>;
}
