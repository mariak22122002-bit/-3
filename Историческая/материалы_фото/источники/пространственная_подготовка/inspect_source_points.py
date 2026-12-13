"""Read-only inspection of source historic shooting positions and local OSM paths."""
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import sqlite3, json, hashlib, math
import numpy as np
from shapely import from_wkb
from shapely.geometry import shape, Point, LineString, mapping, box
from shapely.ops import transform, nearest_points
from pyproj import Transformer, Geod
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MPolygon
plt.rcParams['svg.fonttype'] = 'none'

BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
OUT=Path(__file__).resolve().parent
TO=Transformer.from_crs(4326,32636,always_xy=True).transform
BACK=Transformer.from_crs(32636,4326,always_xy=True).transform
GEOD=Geod(ellps='WGS84')
SPACE={6:'Транзитный узел у станции Василеостровская',
       7:'Пешеходные 6–7-я линии Васильевского острова',
       8:'Двор в исторической застройке Васильевского острова',
       9:'Румянцевский сад',10:'Набережная Лейтенанта Шмидта'}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def gpkg_geometry(blob):
    envelope={0:0,1:32,2:48,3:48,4:64}[(blob[3]>>1)&7]
    return from_wkb(blob[8+envelope:])
def gpkg_rows(path,table):
    with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        return [dict(row) for row in db.execute('select * from "'+table+'" order by fid')]
raw_points=gpkg_rows(BASE/'Точки съемки_историческая.gpkg','__')
raw_sites=gpkg_rows(BASE/'Территории для апробации.gpkg','_')
sites={r['fid']:{'geom4326':gpkg_geometry(r['geom']),'geom':transform(TO,gpkg_geometry(r['geom'])),'function':r['Функция']} for r in raw_sites}
points=[]
for row in raw_points:
    g=gpkg_geometry(row['geom']); p=transform(TO,g)
    covered=[sid for sid,d in sites.items() if d['geom'].covers(p)]
    assert len(covered)==1,(row['fid'],covered)
    sid=covered[0]
    assert sid in SPACE
    points.append({'point_id':f"H{row['fid']:02d}",'source_fid':row['fid'],
        'site_id':sid,'function':sites[sid]['function'],'space':SPACE[sid],
        'original_longitude':g.x,'original_latitude':g.y,'_geom':p,
        'inside_source_boundary':True,'source_boundary_distance_m':round(p.distance(sites[sid]['geom'].boundary),3)})
roi=box(min(p['_geom'].x for p in points)-150,min(p['_geom'].y for p in points)-150,
        max(p['_geom'].x for p in points)+150,max(p['_geom'].y for p in points)+150)
geo_roi=transform(BACK,roi).envelope
roads=[]; buildings=[]; green=[]
for name,out in [('roads',roads),('buildings',buildings),('green',green)]:
    data=json.loads((BASE/f'vasileostrovsky_{name}.geojson').read_text())
    for i,feature in enumerate(data['features']):
        g=shape(feature['geometry'])
        if not g.intersects(geo_roi):continue
        gm=transform(TO,g)
        if not gm.intersects(roi):continue
        out.append({'geometry':gm,'properties':feature['properties'],'source_index':i})

WALK={'footway','pedestrian','path','steps'}
def lines_of(g):
    if g.geom_type=='LineString':return [g]
    if g.geom_type=='MultiLineString':return list(g.geoms)
    return []
def line_bearing(line,p):
    d=line.project(p); a=line.interpolate(max(0,d-6));b=line.interpolate(min(line.length,d+6))
    lon1,lat1=BACK(a.x,a.y);lon2,lat2=BACK(b.x,b.y)
    bearing=GEOD.inv(lon1,lat1,lon2,lat2)[0]%360
    q=line.interpolate(d)
    return bearing,q,d
for p in points:
    candidates=[]
    for road in roads:
        prop=road['properties'];h=prop.get('highway','')
        if prop.get('foot')=='no' or h in {'motorway','motorway_link','trunk','trunk_link'}:continue
        for line in lines_of(road['geometry']):
            distance=line.distance(p['_geom'])
            if distance>65:continue
            bearing,q,position=line_bearing(line,p['_geom'])
            penalty=0 if h in WALK else 4 if h=='living_street' else 8 if h=='service' else 20 if h=='residential' else 35
            # An mapped tunnel is not a surface shooting position.
            if prop.get('tunnel') in ('yes','building_passage') and prop.get('layer') in ('-1',-1):penalty+=30
            candidates.append({'osm_id':prop.get('osm_id'),'highway':h,'name':prop.get('name',''),
                'foot':prop.get('foot',''),'access':prop.get('access',''),'footway':prop.get('footway',''),
                'surface':prop.get('surface',''),'distance_m':round(distance,3),'score':round(distance+penalty,3),
                'azimuth':round(bearing,4),'headings':[round(bearing,4),round((bearing+180)%360,4)],
                'projected_longitude':BACK(q.x,q.y)[0],'projected_latitude':BACK(q.x,q.y)[1],
                'distance_along_line_m':round(position,3),'line_length_m':round(line.length,3),
                'local_line4326':mapping(transform(BACK,line)), '_geom':line})
    assert candidates,p['point_id']
    candidates.sort(key=lambda c:(c['score'],c['distance_m']))
    best=candidates[0]
    # Give the linear boulevard/waterfront a consistent progression through source IDs.
    if p['site_id'] in (7,10):
        group=[q for q in points if q['site_id']==p['site_id']]
        start,end=group[0],group[-1]
        along=GEOD.inv(start['original_longitude'],start['original_latitude'],end['original_longitude'],end['original_latitude'])[0]%360
        if abs((best['azimuth']-along+180)%360-180)>90:
            best['headings']=list(reversed(best['headings']))
    warnings=[]
    close=[c for c in candidates[1:] if c['distance_m']<8 and abs((c['azimuth']-best['azimuth']+90)%180-90)>25]
    if close:warnings.append('Несколько пересекающихся осей прохода рядом; итоговые два направления проверить по панораме.')
    if best['distance_m']>8:warnings.append(f"Ближайший подходящий OSM-проход на {best['distance_m']:.1f} м от исходной точки; не сдвигать исходник, положение реальной камеры проверить отдельно.")
    if best['highway'] not in WALK:warnings.append('Ближайшая нанесённая ось не является отдельной пешеходной дорожкой; по фото проверить сторону и возможность пешеходного восприятия.')
    if best.get('access') in ('private','no'):warnings.append('OSM отмечает ограничение доступа; наличие открытой панорамы не доказывает общедоступность двора.')
    inside_buildings=[b['properties'].get('osm_id') for b in buildings if b['geometry'].covers(p['_geom'])]
    if inside_buildings:warnings.append('Исходная точка пересекает контур здания; проверить точность исходной позиции и OSM.')
    if p['source_boundary_distance_m']<3:warnings.append('Исходная точка ближе 3 м к пользовательской границе; реальная камера может оказаться снаружи.')
    # Detect a mapped building intersecting the literal look axis; useful for initial QC only.
    axis_stats=[]
    for head in best['headings']:
        lon,lat,_=GEOD.fwd(p['original_longitude'],p['original_latitude'],head,100)
        endpoint=Point(*TO(lon,lat)); ray=LineString([p['_geom'],endpoint]);
        hits=[]
        for b in buildings:
            inter=ray.intersection(b['geometry'])
            if not inter.is_empty:hits.append(p['_geom'].distance(inter))
        axis_stats.append(round(min(hits),2) if hits else 100.0)
    p.update({'preferred_road_segment':{k:v for k,v in best.items() if not k.startswith('_')},
        'headings':best['headings'],'candidate_road_segments':[{k:v for k,v in c.items() if not k.startswith('_')} for c in candidates[:6]],
        'building_footprint_contains_source_point':inside_buildings,
        'initial_axis_building_distance_m':axis_stats,'spatial_warnings':warnings,
        'heading_status':'initial_geometry_recommendation_requires_panorama_visual_QA'})

used=sorted({p['site_id'] for p in points})
local_names={}
for sid in used:
    matching=[]
    for f in roads+green:
        if f['properties'].get('name') and f['geometry'].intersects(sites[sid]['geom']):
            matching.append({k:f['properties'].get(k) for k in ('osm_id','name','highway','leisure','kind') if f['properties'].get(k) is not None})
    local_names[sid]=matching
audit={'source_point_file':str(BASE/'Точки съемки_историческая.gpkg'),
    'source_point_file_sha256':sha(BASE/'Точки съемки_историческая.gpkg'),
    'source_territory_file':str(BASE/'Территории для апробации.gpkg'),
    'source_territory_file_sha256':sha(BASE/'Территории для апробации.gpkg'),
    'read_only_source':True,'point_count':len(points),'point_ids_match_source_fid':True,
    'all_points_inside_exactly_one_user_boundary':True,'outside_or_ambiguous_points':[],
    'site_point_counts':dict(Counter(p['site_id'] for p in points)),
    'site_ids':used,'canonical_spaces':SPACE,'local_named_features_by_site':local_names,
    'model_assumptions':'Distances in EPSG:32636; true azimuth by WGS84 geodesic; nearest mapped route only. No panorama geometry, heights or tree visibility inferred.',
    'points':[{k:v for k,v in p.items() if not k.startswith('_')} for p in points]}
(OUT/'point_plan.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
features=[]
for p in points:
    props={k:v for k,v in p.items() if not k.startswith('_') and k not in ('candidate_road_segments','preferred_road_segment')}
    props['preferred_road_osm_id']=p['preferred_road_segment']['osm_id']
    props['preferred_road_name']=p['preferred_road_segment']['name']
    props['preferred_road_distance_m']=p['preferred_road_segment']['distance_m']
    features.append({'type':'Feature','properties':props,'geometry':{'type':'Point','coordinates':[p['original_longitude'],p['original_latitude']]}})
(OUT/'point_plan.geojson').write_text(json.dumps({'type':'FeatureCollection','features':features},ensure_ascii=False,indent=2)+'\n')
boundary_features=[{'type':'Feature','properties':{'site_id':sid,'source_fid':sid,'function':sites[sid]['function'],'space':SPACE[sid]},'geometry':mapping(sites[sid]['geom4326'])} for sid in used]
(OUT/'user_boundaries_historic.geojson').write_text(json.dumps({'type':'FeatureCollection','features':boundary_features},ensure_ascii=False,indent=2)+'\n')

COLORS={6:'#816A9D',7:'#C78C4C',8:'#6685AD',9:'#668F72',10:'#3B8C9D'}
def draw_polygon(ax,g,**kwargs):
    if g.geom_type=='Polygon':
        ax.add_patch(MPolygon(np.array(g.exterior.coords),closed=True,**kwargs))
        for ring in g.interiors:ax.add_patch(MPolygon(np.array(ring.coords),closed=True,facecolor='white',edgecolor='none',zorder=kwargs.get('zorder',1)+.1))
    elif hasattr(g,'geoms'):
        for part in g.geoms:draw_polygon(ax,part,**kwargs)
def draw(ax,site_ids,heading=True):
    subset=[p for p in points if p['site_id'] in site_ids]
    bounds=[sites[sid]['geom'].bounds for sid in site_ids]
    xs=[b[0] for b in bounds]+[b[2] for b in bounds];ys=[b[1] for b in bounds]+[b[3] for b in bounds]
    x0,x1=min(xs)-35,max(xs)+35;y0,y1=min(ys)-35,max(ys)+35
    view=box(x0,y0,x1,y1)
    for b in buildings:
        if b['geometry'].intersects(view):draw_polygon(ax,b['geometry'],facecolor='#DBDEE0',edgecolor='#BDC3C7',linewidth=.35,zorder=1)
    for greenf in green:
        if greenf['geometry'].intersects(view):draw_polygon(ax,greenf['geometry'],facecolor='#E8EEDF',edgecolor='none',zorder=.5)
    for road in roads:
        if road['geometry'].intersects(view):
            for line in lines_of(road['geometry']):
                x,y=line.xy;ax.plot(x,y,color='#C5CDD0',linewidth=.45,zorder=2)
    for sid in site_ids:draw_polygon(ax,sites[sid]['geom'],facecolor=COLORS[sid]+'18',edgecolor=COLORS[sid],linewidth=1,zorder=3)
    for p in subset:
        x,y=p['_geom'].xy;ax.scatter(x,y,s=28,facecolor=COLORS[p['site_id']],edgecolor='white',linewidth=.8,zorder=7)
        ax.annotate(p['point_id'],(x[0],y[0]),xytext=(4,4),textcoords='offset points',fontsize=7.5,fontweight='bold',color='#213E48',bbox={'boxstyle':'square,pad=.1','fc':'white','ec':'none','alpha':.9},zorder=8)
        if heading:
            for head in p['headings']:
                lon,lat,_=GEOD.fwd(p['original_longitude'],p['original_latitude'],head,13)
                ex,ey=TO(lon,lat);ax.annotate('',(ex,ey),(x[0],y[0]),arrowprops={'arrowstyle':'->','lw':.8,'color':COLORS[p['site_id']]},zorder=6)
    ax.set_xlim(x0,x1);ax.set_ylim(y0,y1);ax.set_aspect('equal');ax.axis('off')
    length=100 if max(x1-x0,y1-y0)>500 else 25
    sx=x0+(x1-x0)*.04;sy=y0+(y1-y0)*.035
    ax.plot([sx,sx+length],[sy,sy],lw=1.4,color='#3D5761');ax.text(sx+length/2,sy+(y1-y0)*.015,f'{length} м',fontsize=7,ha='center',color='#3D5761')
    ax.annotate('С',xy=(.95,.94),xytext=(.95,.86),xycoords='axes fraction',ha='center',fontsize=8,arrowprops={'arrowstyle':'->','color':'#3D5761'})

fig,ax=plt.subplots(figsize=(13.5,11));draw(ax,used)
fig.suptitle('Историческая территория · 31 исходная точка',fontsize=17,fontweight='bold',x=.08,ha='left',y=.96)
fig.text(.08,.925,'H01–H31 = исходные FID; стрелки — начальная рекомендация вдоль OSM-проходов',fontsize=10,color='#64767E')
fig.text(.08,.04,'Границы — пользовательский слой, без изменения. Азимуты требуют проверки по реальным панорамам.\nЭто не карта видимости; фото и реальные камеры на этом этапе ещё не назначены.',fontsize=9,color='#64767E')
plt.subplots_adjust(top=.9,bottom=.1);fig.savefig(OUT/'Исходные_точки_исторической_территории.png',dpi=190);fig.savefig(OUT/'Исходные_точки_исторической_территории.svg');plt.close(fig)
fig,axes=plt.subplots(2,2,figsize=(16,13))
for ax,ids,title in zip(axes.ravel(),[(6,7,8),(9,),(10,),()],['Транзитный узел, пешеходные линии и двор','Румянцевский сад','Набережная Лейтенанта Шмидта','Распределение исходных точек']):
    if ids:draw(ax,ids);ax.set_title(title,fontsize=13,pad=12)
    else:
        ax.axis('off');ax.text(.05,.85,'Исходные точки и рабочие пространства',fontsize=15,fontweight='bold')
        y=.72
        for sid in used:
            group=[p for p in points if p['site_id']==sid]
            ax.text(.05,y,f"{group[0]['point_id']}–{group[-1]['point_id']} · {len(group)} точек\n{SPACE[sid]}",fontsize=12,color=COLORS[sid]);y-=.13
        ax.text(.05,.04,'Все 31 точки находятся в одной пользовательской границе.\nПунктир/пересечения видимости здесь не рассчитываются.\nРеальные позиции камер и ракурсы надо проверить по фото.',fontsize=10,color='#64767E')
fig.tight_layout();fig.savefig(OUT/'Исходные_точки_крупные_планы.png',dpi=180);plt.close(fig)
print(json.dumps({'points':31,'site_counts':audit['site_point_counts'],'points_inside_building':[p['point_id'] for p in points if p['building_footprint_contains_source_point']], 'warnings':{p['point_id']:p['spatial_warnings'] for p in points if p['spatial_warnings']},'local_names':local_names},ensure_ascii=False,indent=2))
