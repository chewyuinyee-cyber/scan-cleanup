"""Measured, bounded local surface fitting. No inferred thickness or hole filling.

Quadratic charts are fitted to scan vertices AND face centroids. Trims are the
union of projected source triangles, not their bounding rectangle/convex hull.
Regions that cannot meet the requested fit threshold remain explicit facets.
This produces a surface candidate, not a feature-based or certified solid model.
"""
import json
import numpy as np
import trimesh


def basis(xy):
    x,y=xy.T
    return np.column_stack((np.ones(len(x)),x,y,x*x,x*y,y*y))


def _face(surface, polygon):
    import cadquery as cq
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace
    from OCP.BRepLib import BRepLib
    from OCP.Geom2d import Geom2d_BezierCurve
    from OCP.TColgp import TColgp_Array1OfPnt2d
    from OCP.gp import gp_Pnt2d
    from shapely.geometry.polygon import orient
    polygon=orient(polygon,sign=1)
    def wire(ring):
        points=np.asarray(ring.coords)
        builder=BRepBuilderAPI_MakeWire()
        for a,b in zip(points[:-1],points[1:]):
            if np.linalg.norm(a-b)<1e-10: continue
            poles=TColgp_Array1OfPnt2d(1,2)
            poles.SetValue(1,gp_Pnt2d(*a));poles.SetValue(2,gp_Pnt2d(*b))
            edge=BRepBuilderAPI_MakeEdge(Geom2d_BezierCurve(poles),surface).Edge()
            BRepLib.BuildCurves3d_s(edge)
            builder.Add(edge)
        if not builder.IsDone(): raise ValueError('Invalid boundary wire')
        return builder.Wire()
    builder=BRepBuilderAPI_MakeFace(surface,wire(polygon.exterior),True)
    for hole in polygon.interiors: builder.Add(wire(hole))
    if not builder.IsDone(): raise ValueError('Surface trim failed')
    face=cq.Shape.cast(builder.Face())
    if not face.isValid(): raise ValueError('Invalid trimmed CAD face')
    return face


def _surface(poles):
    from OCP.Geom import Geom_BezierSurface
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.gp import gp_Pnt
    array=TColgp_Array2OfPnt(1,3,1,3)
    for i in range(3):
        for j in range(3): array.SetValue(i+1,j+1,gp_Pnt(*poles[i,j]))
    return Geom_BezierSurface(array)


def fit_chart(mesh, ids, tolerance):
    import shapely
    from shapely.geometry.polygon import orient
    faces=mesh.faces[ids]
    unique=np.unique(faces)
    vertices=mesh.vertices[unique]
    centers=mesh.triangles_center[ids]
    weights=mesh.area_faces[ids]
    origin=np.average(centers,axis=0,weights=weights)
    n=np.sum(mesh.face_normals[ids]*weights[:,None],axis=0);n/=np.linalg.norm(n)
    axis=np.eye(3)[np.argmin(np.abs(n))]
    u=np.cross(n,axis);u/=np.linalg.norm(u);v=np.cross(n,u)
    frame=np.column_stack((u,v,n))
    local=(np.vstack((vertices,centers))-origin)@frame
    lo=local[:,:2].min(0);span=np.ptp(local[:,:2],axis=0)
    if span.min()<1e-7: raise ValueError('Narrow chart')
    xy=(local[:,:2]-lo)/span
    coefficients=np.linalg.lstsq(basis(xy),local[:,2],rcond=None)[0]
    residual=np.abs(basis(xy)@coefficients-local[:,2])
    maximum=float(residual.max())
    if maximum>tolerance: raise ValueError('Fit exceeds threshold')
    # Project original triangles: preserve disconnected outlines and interior holes.
    uv=((mesh.triangles[ids]-origin)@frame[:,:2]-lo)/span
    polygons=shapely.polygons(uv)
    domain=shapely.union_all(polygons)
    if not domain.is_valid: raise ValueError('Invalid projected domain')
    # Folded charts would project more than one source layer onto the same domain.
    summed=float(shapely.area(polygons).sum())
    if domain.area < summed*.98: raise ValueError('Chart projection overlaps')
    # Simplify within a separately disclosed physical boundary tolerance.
    boundary_tolerance=min(tolerance*.1,.025)
    domain=domain.simplify(boundary_tolerance/float(span.max()),preserve_topology=True)
    domains=list(domain.geoms) if domain.geom_type=='MultiPolygon' else [domain]
    if any(p.geom_type!='Polygon' for p in domains): raise ValueError('Nonpolygon trim')
    grid=np.array([[i/2,j/2] for i in range(3) for j in range(3)])
    values=(basis(grid)@coefficients).reshape(3,3)
    inverse=np.linalg.inv(np.array([[1,0,0],[.25,.5,.25],[0,0,1.]]))
    heights=inverse@values@inverse.T
    poles=np.array([[origin+u*(lo[0]+i/2*span[0])+v*(lo[1]+j/2*span[1])+n*heights[i,j]
        for j in range(3)] for i in range(3)])
    surface=_surface(poles)
    shapes=[];trims=[]
    for domain in domains:
        if domain.area<1e-12: continue
        domain=orient(domain,sign=1)
        shapes.append(_face(surface,domain))
        trims.append({'outer':list(domain.exterior.coords),'holes':[list(r.coords) for r in domain.interiors]})
    if not shapes: raise ValueError('Empty chart')
    return shapes,dict(kind='biquadratic_bezier',control_points=poles.tolist(),trims=trims,
        source_faces=len(ids),source_area_mm2=float(weights.sum()),fit_max_mm=maximum,
        fit_rms_mm=float(np.sqrt(np.mean(residual**2))),boundary_simplification_mm=boundary_tolerance)


def reconstruct(mesh, directory, tolerance=.3, patch_size=15., log=lambda message:None):
    import cadquery as cq
    from pathlib import Path
    mesh=mesh.copy();mesh.merge_vertices()
    area=mesh.area_faces
    valid=np.flatnonzero(area>1e-12)
    normals=mesh.face_normals
    # A local chart cannot combine opposite sides of a thin cover.
    dominant=np.argmax(np.abs(normals),axis=1)
    direction=dominant*2+(normals[np.arange(len(normals)),dominant]<0)
    cell=np.floor(mesh.triangles_center/patch_size).astype(np.int64)
    _,labels=np.unique(np.column_stack((cell,direction)),axis=0,return_inverse=True)
    adjacent=mesh.face_adjacency
    keep=(labels[adjacent[:,0]]==labels[adjacent[:,1]]) & (np.einsum('ij,ij->i',normals[adjacent[:,0]],normals[adjacent[:,1]])>.82)
    keep &= (area[adjacent[:,0]]>1e-12)&(area[adjacent[:,1]]>1e-12)
    groups=trimesh.graph.connected_components(adjacent[keep],nodes=valid,min_len=1,engine='scipy')
    groups=sorted(groups,key=lambda g:float(area[g].sum()),reverse=True)
    log(f'Segmented {len(groups)} connected local charts from {len(valid)} nondegenerate faces')
    shapes=[];patches=[];fallback=[];failures={}
    def fit(ids,depth=0):
        ids=np.asarray(ids,dtype=np.int64)
        if len(ids)<8 or float(area[ids].sum())<.03:
            fallback.extend(ids.tolist());return
        try:
            fitted,metadata=fit_chart(mesh,ids,tolerance)
            metadata['id']=len(patches)
            patches.append(metadata);shapes.extend(fitted)
        except Exception as error:
            reason=str(error)[:160];failures[reason]=failures.get(reason,0)+1
            if depth>=8 or len(ids)<20:
                fallback.extend(ids.tolist());return
            centers=mesh.triangles_center[ids]
            axis=np.argmax(np.ptp(centers,axis=0));order=np.argsort(centers[:,axis]);middle=len(ids)//2
            fit(ids[order[:middle]],depth+1);fit(ids[order[middle:]],depth+1)
    for i,ids in enumerate(groups):
        fit(ids)
        if i%100==0: log(f'Charts {i+1}/{len(groups)}: {len(patches)} fitted patches, {len(fallback)} retained source facets')
        if len(fallback)>50000: raise ValueError('Too many unresolved facets (>50000). Surface fitting needs manual segmentation; no complete CAD claimed.')
    log('Building explicitly labelled unresolved source facets')
    for index in fallback:
        triangle=mesh.triangles[index]
        wire=cq.Wire.makePolygon([cq.Vector(*p) for p in triangle],close=True)
        face=cq.Face.makeFromWires(wire)
        if not face.isValid(): raise ValueError('Invalid source facet during CAD export')
        shapes.append(face)
    compound=cq.Compound.makeCompound(shapes)
    if not compound.isValid(): raise ValueError('Invalid CAD surface compound')
    directory=Path(directory)
    log(f'Exporting {len(shapes)} CAD faces to STEP and preview')
    cq.exporters.export(compound,str(directory/'model.step'))
    cq.exporters.export(compound,str(directory/'cad.stl'),tolerance=.05,angularTolerance=.2)
    fitted_area=sum(p['source_area_mm2'] for p in patches)
    result=dict(valid=True,engine='CadQuery / OpenCascade',model_type='surface_candidate',solid=False,
        complete_cover_certified=False,fitted_patches=len(patches),cad_faces=len(shapes),
        unresolved_facets=len(fallback),source_nondegenerate_faces=len(valid),
        fitted_source_faces=sum(p['source_faces'] for p in patches),
        fitted_area_percent=100*fitted_area/float(area.sum()),
        retained_source_area_percent=100*float(area[fallback].sum())/float(area.sum()) if fallback else 0.,
        degenerate_faces_excluded=int(len(area)-len(valid)),
        fit_threshold_mm=tolerance,patch_size_mm=patch_size,fit_failures=failures,
        warnings=['Surface compound, not a stitched watertight CAD solid.',
            'All nondegenerate scanned triangles are represented by fitted patches or labelled source facets.',
            'Disconnected components retained; mounting functions are not automatically identified.',
            'Independent patches may have gaps or overlaps at their seams. Stitch and inspect in Geomagic.',
            'Unscanned geometry, design intent, wall thickness and native feature history are not inferred.'])
    (directory/'surface_patches.json').write_text(json.dumps({'schema_version':1,'units':'mm','patches':patches},indent=2))
    (directory/'reconstruction_report.json').write_text(json.dumps(result,indent=2))
    return result
