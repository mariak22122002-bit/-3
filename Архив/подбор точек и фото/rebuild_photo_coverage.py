"""Rebuild flat, building-only photo coverage from the current photo manifest.

Uses GIS geometry only: it does not import or run NIR image/ML models. Run with
QGIS Python (shapely, pyproj, GDAL, Qt) and point --manifest to photos/photo_manifest.json.
"""
from pathlib import Path
import argparse,datetime,hashlib,json,math,os,shutil,html
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from osgeo import ogr,osr
from shapely.geometry import shape,Point,LineString,Polygon,MultiPolygon,MultiLineString,box,mapping
from shapely.ops import transform,unary_union,nearest_points
from shapely.strtree import STRtree
from shapely import make_valid
from pyproj import Transformer,Geod
ogr.UseExceptions()
FWD=Transformer.from_crs(4326,32636,always_xy=True);INV=Transformer.from_crs(32636,4326,always_xy=True);GEOD=Geod(ellps='WGS84')
CAP=100.;STEP=.5;NAMES={1:'Площадь у метро «Приморская»',2:'Бульвар на Железноводской улице',3:'Сад Декабристов',4:'Двор на Железноводской улице',5:'Новосмоленская набережная'}
GREEN='#278568';ORANGE='#d98a24';RED='#d13d4e';GRAY='#7b878c'

def parts(g,kind):
    if g.is_empty:return []
    if g.geom_type==kind:return [g]
    return [p for a in getattr(g,'geoms',[]) for p in parts(a,kind)]

def poly(g):return MultiPolygon(parts(make_valid(g) if not g.is_valid else g,'Polygon'))
def lines(g):return MultiLineString(parts(g,'LineString'))
def read_geo(path):
    out=[]
    for f in json.loads(Path(path).read_text(encoding='utf-8'))['features']:
        if not f.get('geometry'):continue
        g=transform(FWD.transform,shape(f['geometry']));g=make_valid(g) if not g.is_valid else g
        if not g.is_empty:out.append((g,f.get('properties',{})))
    return out

def choose_frames(manifest,context):
    bypair={}
    for f in manifest['frames']:bypair.setdefault(f['pair_id'],[]).append(f)
    for pair,fs in bypair.items():
        if len(fs)!=2 or {f['photo_number'] for f in fs}!={1,2}:raise ValueError('Неполная пара: '+pair)
    confirmed=[];pending=[];notes=[];used_points=set()
    for pair,fs in bypair.items():
        chosen=[f for f in fs if f.get('selected_for_analysis')]
        if not chosen:continue
        if len(chosen)!=2 or any(f['review_status']!='confirmed' for f in fs):raise ValueError('Неподтверждённая/неполная выбранная пара '+pair)
        if fs[0]['point_id'] in used_points:raise ValueError('Выбрано несколько пар точки '+fs[0]['point_id'])
        used_points.add(fs[0]['point_id']);confirmed.extend(fs)
    decisions={p['point_id']:p for p in manifest.get('point_decisions',[])}
    ctx={p['point_id']:p for p in context.get('points',[])}
    for pid in sorted({f['point_id'] for f in manifest['frames']}):
        if pid in used_points:continue
        decision=decisions.get(pid,{});status=decision.get('status','pending')
        if status in ['excluded','exclude','rejected','reject']:continue
        pair=decision.get('selected_pair_id') or ctx.get(pid,{}).get('default_pair_id')
        eligible=[p for p,fs in bypair.items() if fs[0]['point_id']==pid and all(f['review_status']=='pending' for f in fs)]
        if pair not in eligible:
            pair=eligible[0] if len(eligible)==1 else None
        if pair is not None:pending.extend(bypair[pair])
        elif eligible:notes.append(f'{pid}: несколько неподтверждённых вариантов; геометрия предложения не выбрана.')
    confirmed.sort(key=lambda f:(int(f['point_id'][1:]),f['photo_number']));pending.sort(key=lambda f:(int(f['point_id'][1:]),f['photo_number']))
    return confirmed,pending,notes

def geo_endpoint(f,bearing,distance):
    lo,la,_=GEOD.fwd(float(f['longitude']),float(f['latitude']),bearing,distance)
    return FWD.transform(lo,la)

def fan(f):
    hf=float(f.get('hfov',90));half=hf/2
    return Polygon([FWD.transform(f['longitude'],f['latitude'])]+[geo_endpoint(f,f['azimuth']-half+i*hf/180,CAP) for i in range(181)])

class Visibility:
    def __init__(self,buildings,signature,cache):
        self.gs=[p for g,_ in buildings for p in parts(g,'Polygon')];self.tree=STRtree(self.gs);self.signature=signature;self.cache=cache;cache.mkdir(exist_ok=True)
        self.computed=0;self.cached=0
    def calculate(self,f):
        identity=dict(version=1,lon=f['longitude'],lat=f['latitude'],azimuth=f['azimuth'],hfov=f.get('hfov',90),cap=CAP,step=STEP,building_sha256=self.signature)
        key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest();path=self.cache/(key+'.json')
        if path.exists():
            self.cached+=1;out=json.loads(path.read_text())
            if out.get('camera_inside_building'):
                out['center']['distance_m']=None;out['center']['censored']=False
            return out
        cam=Point(FWD.transform(f['longitude'],f['latitude']));half=float(f.get('hfov',90))/2;az=float(f['azimuth'])
        offsets={round(-half+i*STEP,8) for i in range(int(round(2*half/STEP))+1)};offsets.add(0.)
        for idx in self.tree.query(cam.buffer(CAP+1)):
            g=self.gs[int(idx)]
            for ring in [g.exterior,*g.interiors]:
                for x,y in ring.coords:
                    lo,la=INV.transform(x,y);bearing,_,distance=GEOD.inv(f['longitude'],f['latitude'],lo,la)
                    if not 0<distance<=CAP+1:continue
                    for eps in [-.001,0,.001]:
                        off=(bearing+eps-az+180)%360-180
                        if -half<=off<=half:offsets.add(round(off,8))
        endpoints=[];distances=[];center=None
        for off in sorted(offsets):
            endpoint=geo_endpoint(f,az+off,CAP);line=LineString([cam.coords[0],endpoint]);best=CAP;hit=False
            for idx in self.tree.query(line,predicate='intersects'):
                inter=line.intersection(self.gs[int(idx)])
                if inter.is_empty:continue
                near=nearest_points(cam,inter)[1];lo,la=INV.transform(near.x,near.y);distance=GEOD.inv(f['longitude'],f['latitude'],lo,la)[2]
                if distance<best:best=max(0.,distance);hit=True
            end=geo_endpoint(f,az+off,best);endpoints.append(end);distances.append(best)
            if abs(off)<1e-9:center=dict(distance_m=best,censored=not hit or best>=CAP-1e-6,endpoint_utm=list(end))
        g=poly(Polygon([cam.coords[0],*endpoints,cam.coords[0]]))
        out=dict(polygon_utm=mapping(g),center=center,min_ray_m=min(distances),max_ray_m=max(distances),ray_count=len(distances),camera_inside_building=any(self.gs[int(i)].contains(cam) for i in self.tree.query(cam)))
        if out['camera_inside_building']:
            out['center']['distance_m']=None;out['center']['censored']=False
        path.write_text(json.dumps(out));self.computed+=1;return out

def write_gpkg(path,sites,frames,models,confirmed_ids,pending_ids,excluded):
    if path.exists():path.unlink()
    ds=ogr.GetDriverByName('GPKG').CreateDataSource(str(path));srs=osr.SpatialReference();srs.ImportFromEPSG(32636);srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    def layer(name,typ,fields):
        l=ds.CreateLayer(name,srs,typ)
        for key,ft in fields.items():l.CreateField(ogr.FieldDefn(key,ft))
        return l
    def add(l,g,props):
        if g.is_empty:return
        f=ogr.Feature(l.GetLayerDefn())
        for k,v in props.items():
            if v is not None:f.SetField(k,int(v) if isinstance(v,bool) else v)
        f.SetGeometry(ogr.CreateGeometryFromJson(json.dumps(mapping(g))));l.CreateFeature(f)
    common={'frame_id':ogr.OFTString,'pair_id':ogr.OFTString,'point_id':ogr.OFTString,'site_id':ogr.OFTInteger,'state':ogr.OFTString,'azimuth':ogr.OFTReal,'hfov':ogr.OFTReal,'axis_m':ogr.OFTReal,'censored':ogr.OFTInteger,'cap_m':ogr.OFTReal,'source_url':ogr.OFTString,'photo_file':ogr.OFTString,'model_valid':ogr.OFTInteger}
    vis=layer('frame_visibility_100m',ogr.wkbMultiPolygon,common);axes=layer('photo_axes_100m',ogr.wkbLineString,common);theory=layer('theoretical_sectors_100m',ogr.wkbMultiPolygon,common)
    camera=layer('cameras',ogr.wkbPoint,{'point_id':ogr.OFTString,'pair_id':ogr.OFTString,'site_id':ogr.OFTInteger,'state':ogr.OFTString,'longitude':ogr.OFTReal,'latitude':ogr.OFTReal})
    for f in frames:
        m=models[f['frame_id']];state='confirmed' if f['frame_id'] in confirmed_ids else 'pending';c=Point(FWD.transform(f['longitude'],f['latitude']))
        props={k:f.get(k) for k in ['frame_id','pair_id','point_id','site_id','azimuth','source_url']};props.update(state=state,hfov=f.get('hfov',90),axis_m=m['center']['distance_m'],censored=m['center']['censored'],cap_m=CAP,photo_file=f['file'],model_valid=not m['camera_inside_building'])
        if not m['camera_inside_building']:
            add(vis,poly(shape(m['polygon_utm'])),props);add(axes,LineString([c.coords[0],m['center']['endpoint_utm']]),props)
        add(theory,poly(fan(f)),props)
        if f['photo_number']==1:add(camera,c,{k:props[k] for k in ['point_id','pair_id','site_id','state']}|{'longitude':f['longitude'],'latitude':f['latitude']})
    fields={'site_id':ogr.OFTInteger,'name':ogr.OFTString,'length_m':ogr.OFTReal}
    territories=layer('territories',ogr.wkbMultiPolygon,fields);paths=layer('pedestrian_paths',ogr.wkbMultiLineString,fields);confirmed=layer('coverage_confirmed',ogr.wkbMultiPolygon,fields);proposed=layer('coverage_with_proposals',ogr.wkbMultiPolygon,fields);g1=layer('gaps_confirmed',ogr.wkbMultiLineString,fields);g2=layer('gaps_after_proposals',ogr.wkbMultiLineString,fields)
    for sid,s in sites.items():
        props=dict(site_id=sid,name=NAMES[sid])
        add(territories,poly(s['t']),props);add(paths,lines(s['paths']),props|{'length_m':s['paths'].length});add(confirmed,poly(s['confirmed'].intersection(s['t'])),props);add(proposed,poly(s['proposed'].intersection(s['t'])),props)
        add(g1,lines(s['gaps_confirmed']),props|{'length_m':s['gaps_confirmed'].length});add(g2,lines(s['gaps_proposed']),props|{'length_m':s['gaps_proposed'].length})
    ex=layer('previous_no_pedestrian_replacement',ogr.wkbPoint,{'point_id':ogr.OFTString,'site_id':ogr.OFTInteger,'state':ogr.OFTString})
    for f in excluded:add(ex,Point(FWD.transform(f['longitude'],f['latitude'])),dict(point_id=f['point_id'],site_id=f['site_id'],state='proposed_exclusion_no_pedestrian_panorama'))
    for sid,s in sites.items():
        for bank_name,bank in s.get('banks',{}).items():
            p=layer(bank_name+'_bank_paths',ogr.wkbMultiLineString,fields);a=layer(bank_name+'_bank_gaps_confirmed',ogr.wkbMultiLineString,fields);b=layer(bank_name+'_bank_gaps_proposed',ogr.wkbMultiLineString,fields)
            props=dict(site_id=sid,name=bank_name+' bank')
            add(p,lines(bank['paths']),props|{'length_m':bank['paths'].length});add(a,lines(bank['gaps_confirmed']),props|{'length_m':bank['gaps_confirmed'].length});add(b,lines(bank['gaps_proposed']),props|{'length_m':bank['gaps_proposed'].length})
    ds.SetMetadataItem('SCENARIO','Flat ground; opaque building footprints; 90 degree photo sectors; 100m analyst cap; no vegetation or height model. Pending sectors are proposals, not approved data.')
    ds=None

def tx(x,y,s,size=18,color='#263238',weight='normal',anchor='start'):
    return f'<text x="{x:.2f}" y="{y:.2f}" font-family="Arial" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{html.escape(str(s))}</text>'
def path(g,xy):
    if g.is_empty:return ''
    if g.geom_type=='Polygon':return ' '.join('M'+' L'.join(f'{x:.2f},{y:.2f}' for x,y in [xy(*p[:2]) for p in ring.coords])+' Z' for ring in [g.exterior,*g.interiors])
    if g.geom_type=='LineString':return 'M'+' L'.join(f'{x:.2f},{y:.2f}' for x,y in [xy(*p[:2]) for p in g.coords])
    return ' '.join(path(p,xy) for p in getattr(g,'geoms',[]))
def draw(g,xy,fill='none',stroke='none',width=1,opacity=1,dash=None):
    return f'<path d="{path(g,xy)}" fill="{fill}" fill-rule="evenodd" stroke="{stroke}" stroke-width="{width}" opacity="{opacity}"'+(f' stroke-dasharray="{dash}"' if dash else '')+'/>'
def arrow(cx,cy,ex,ey,color,width=2.5):
    dx,dy=ex-cx,ey-cy;n=math.hypot(dx,dy)
    if n<1e-8:return ''
    dx,dy=dx/n,dy/n;head=7
    return f'<path d="M{cx:.2f},{cy:.2f} L{ex:.2f},{ey:.2f}" stroke="{color}" stroke-width="{width}"/><polygon points="{ex:.2f},{ey:.2f} {ex-dx*head-dy*head*.45:.2f},{ey-dy*head+dx*head*.45:.2f} {ex-dx*head+dy*head*.45:.2f},{ey-dy*head-dx*head*.45:.2f}" fill="{color}"/>'

def map_svg(sid,s,frames,models,confirmed_ids,excluded,context,mode):
    W,H=1800,1170;rect=(50,145,1700,840);x,y,w,h=rect
    minx,miny,maxx,maxy=unary_union([s['t'],*[fan(f) for f in frames]]).envelope.buffer(18).bounds
    if (maxx-minx)/(maxy-miny)<w/h:
        extra=((maxy-miny)*w/h-(maxx-minx))/2;minx-=extra;maxx+=extra
    else:
        extra=((maxx-minx)*h/w-(maxy-miny))/2;miny-=extra;maxy+=extra
    scale=w/(maxx-minx);xy=lambda a,b:(x+(a-minx)*scale,y+(maxy-b)*scale);bounds=box(minx,miny,maxx,maxy)
    label='подтверждённые точки' if mode==0 else f'кадры _{mode}'
    out=f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"><rect width="1800" height="1170" fill="white"/>'+tx(50,49,NAMES[sid]+' · '+label,29,weight='bold')
    total=s['paths'].length;pc1=1-s['gaps_confirmed'].length/total if total else 0;pc2=1-s['gaps_proposed'].length/total if total else 0
    out+=tx(50,86,f'Охват размеченных наружных пешеходных линий подтверждёнными кадрами: {pc1:.0%}.',19)
    out+=tx(50,116,'Зелёное — подтверждённые кадры · красные линии — пешеходные пути вне расчётных секторов.',18,'#566970')
    for g,p in context['water']:
        if g.intersects(bounds):out+=draw(g.intersection(bounds),xy,fill='#e4f1f5',stroke='#bad3dd',width=.6)
    for g,p in context['green']:
        if g.intersects(bounds):out+=draw(g.intersection(bounds),xy,fill='#f0f4e9',stroke='#e2e8da',width=.4)
    for g,p in context['roads']:
        if g.intersects(bounds):out+=draw(g.intersection(bounds),xy,stroke='#ccd1d1',width=1)
    if mode==0:
        out+=draw(s['proposed'].difference(s['confirmed']).intersection(s['t']),xy,fill=ORANGE,opacity=.24)
        out+=draw(s['confirmed'].intersection(s['t']),xy,fill=GREEN,opacity=.22)
        show=frames
    else:
        show=[f for f in frames if f['photo_number']==mode]
        for f in show:
            color=GREEN if f['frame_id'] in confirmed_ids else ORANGE;m=models[f['frame_id']]
            out+=draw(shape(m['polygon_utm']),xy,fill=color,stroke=color,width=.9,opacity=.20)
            out+=draw(fan(f),xy,stroke=color,width=.7,dash='4 4',opacity=.5)
            a=xy(*FWD.transform(f['longitude'],f['latitude']));b=xy(*m['center']['endpoint_utm'])
            out+=f'<path d="M{a[0]:.2f},{a[1]:.2f} L{b[0]:.2f},{b[1]:.2f}" stroke="{color}" stroke-width="1.2"'+(' stroke-dasharray="5 4"' if m['center']['censored'] else '')+'/>'
    for g,p in context['buildings']:
        if g.intersects(bounds):out+=draw(g.intersection(bounds),xy,fill='#d1d5d5',stroke='#adb5b7',width=.5)
    out+=draw(s['t'],xy,stroke='#4b5b62',width=1.2,dash='7 5')
    out+=draw(s['gaps_proposed'],xy,stroke=RED,width=2.3)
    marker_frames=[f for f in show if mode!=0 or f['photo_number']==1];points=[xy(*FWD.transform(f['longitude'],f['latitude'])) for f in marker_frames];occupied=[];arrows=[]
    for f,(cx,cy) in zip(marker_frames,points):
        views=[v for v in show if v['point_id']==f['point_id']] if mode==0 else [f]
        for view in views:
            ex,ey=xy(*geo_endpoint(view,view['azimuth'],20));dx,dy=ex-cx,ey-cy;n=math.hypot(dx,dy);arrows.append(LineString([(cx,cy),(cx+dx/n*29,cy+dy/n*29)]).buffer(4))
    for f,(cx,cy) in zip(marker_frames,points):
        color=GREEN if f['frame_id'] in confirmed_ids else ORANGE;pending=f['frame_id'] not in confirmed_ids
        views=[v for v in show if v['point_id']==f['point_id']] if mode==0 else [f]
        for view in views:
            ex,ey=xy(*geo_endpoint(view,view['azimuth'],20));dx,dy=ex-cx,ey-cy;n=math.hypot(dx,dy);out+=arrow(cx,cy,cx+dx/n*25,cy+dy/n*25,color)
        out+=f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="5" fill="{color}" stroke="white" stroke-width="1.5"/>'
        label=(f['point_id'] if mode==0 else f['frame_id'])+('*' if pending else '')
        m=models[f['frame_id']]
        sub=None if mode==0 else ('н/д: контур' if m['camera_inside_building'] else ('≥100 м' if m['center']['censored'] else f"{m['center']['distance_m']:.0f} м"))
        bw,bh=(104,46) if sub else (80,27);best=None
        for ox,oy in [(12,9),(12,-49),(-bw-12,9),(-bw-12,-49),(0,37),(-bw,-80),(12,-82)]:
            lx=min(max(cx+ox,x+4),x+w-bw-4);ly=min(max(cy+oy,y+4),y+h-bh-4);b=(lx,ly,lx+bw,ly+bh)
            overlap=sum(max(0,min(b[2],q[2])-max(b[0],q[0]))*max(0,min(b[3],q[3])-max(b[1],q[1])) for q in occupied)
            score=overlap*100+sum(a.intersects(box(*b)) for a in arrows)*10000+sum(b[0]-5<px<b[2]+5 and b[1]-5<py<b[3]+5 for px,py in points)*1000+abs(ox)*.1+abs(oy)*.1
            if best is None or score<best[0]:best=(score,b)
        _,b=best;occupied.append(b);lx,ly=b[:2]
        out+=f'<path d="M{cx:.2f},{cy:.2f} L{lx+bw/2:.2f},{ly+bh/2:.2f}" stroke="{color}" stroke-width=".6"/><rect x="{lx:.2f}" y="{ly:.2f}" width="{bw}" height="{bh}" rx="3" fill="white" opacity=".95"/>'+tx(lx+5,ly+19,label,17,color,'bold')
        if sub:out+=tx(lx+5,ly+39,sub,15)
    for f in excluded:
        cx,cy=xy(*FWD.transform(f['longitude'],f['latitude']));out+=f'<path d="M{cx-5:.1f},{cy-5:.1f} l10,10 m-10,0 l10,-10" stroke="{GRAY}" stroke-width="2"/>'+tx(cx+8,cy-8,f['point_id']+' ×',15,GRAY)
    out+=f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="#788388"/>'
    d=100 if scale*100<w*.25 else 50;px=d*scale;out+=f'<rect x="65" y="925" width="{px+35:.1f}" height="46" fill="white" opacity=".95"/>'+tx(75,943,f'{d} м',16)+f'<path d="M75,954 h{px:.1f} m{-px:.1f},-4 v8 m{px:.1f},-8 v8" stroke="#263238" fill="none" stroke-width="2"/>'
    lo,la=INV.transform((minx+maxx)/2,(miny+maxy)/2);lo2,la2,_=GEOD.fwd(lo,la,0,100);a=xy(*FWD.transform(lo,la));b=xy(*FWD.transform(lo2,la2));dx,dy=b[0]-a[0],b[1]-a[1];n=math.hypot(dx,dy)
    out+='<rect x="1689" y="155" width="48" height="70" fill="white" opacity=".95"/>'+tx(1713,179,'С',17,anchor='middle')+arrow(1713,215,1713+dx/n*26,215+dy/n*26,'#263238',2)
    out+=tx(50,1028,'Модель: плоская поверхность, непрозрачные контуры зданий, угол кадра 90°, предел анализа 100 м.',18)
    out+=tx(50,1059,'≥100 м означает достижение границы расчёта. Деревья, ограды и машины не являются преградами в этой модели.',17)
    out+=tx(50,1090,'На карте только утверждённые пары. P26–P28 исключены пользователем.',17)
    out+=tx(50,1130,'Фактические камеры и азимуты текущего photo_manifest.json · EPSG:32636 · пробел модели не доказывает невидимость на фото.',15,'#687a81')+'</svg>'
    return out

def main():
    parser=argparse.ArgumentParser(description='Карты подтверждённых фото и кандидатов без запуска моделей НИР.')
    parser.add_argument('--manifest',type=Path,default=Path(__file__).resolve().parent/'материалы_фото'/'photo_manifest.json')
    parser.add_argument('--source-dir',type=Path,default=Path('/Users/mariak/Desktop/Для НИР-3/Кугис '))
    parser.add_argument('--output-dir',type=Path);parser.add_argument('--no-png',action='store_true');args=parser.parse_args()
    manifest_raw=args.manifest.read_bytes();manifest=json.loads(manifest_raw.decode('utf-8-sig'));context_path=args.manifest.parent/'review_context.json';review=json.loads(context_path.read_text()) if context_path.exists() else {}
    confirmed,pending,notes=choose_frames(manifest,review);frames=confirmed+pending;confirmed_ids={f['frame_id'] for f in confirmed};pending_ids={f['frame_id'] for f in pending}
    if not frames:raise ValueError('Нет подтверждённых или предложенных пар для карт.')
    output=args.output_dir or args.manifest.parent/'карты';output.mkdir(parents=True,exist_ok=True)
    old=[p for p in output.iterdir() if p.is_file() and p.suffix in ['.svg','.png','.json','.gpkg','.txt']]
    if old:
        backup=output/'архив_карт'/datetime.datetime.now().strftime('%Y%m%d_%H%M%S');backup.mkdir(parents=True)
        for p in old:shutil.copy2(p,backup/p.name)
    source=args.source_dir;context={'buildings':read_geo(source/'vasileostrovsky_buildings.geojson'),'roads':read_geo(source/'vasileostrovsky_roads.geojson'),'water':read_geo(source/'vasileostrovsky_water.geojson'),'green':read_geo(source/'vasileostrovsky_green.geojson')}
    signature=hashlib.sha256((source/'vasileostrovsky_buildings.geojson').read_bytes()).hexdigest();v=Visibility(context['buildings'],signature,output/'.cache_видимости')
    models={};original=frames;geometry_frames=list({f['frame_id']:f for f in frames+original}.values())
    for i,f in enumerate(geometry_frames):models[f['frame_id']]=v.calculate(f);print(f'Geometry {i+1}/{len(geometry_frames)} {f["frame_id"]}',flush=True)
    ds=ogr.Open(str(source/'Территории для апробации.gpkg'));territories={f.GetFID():transform(FWD.transform,shape(json.loads(f.GetGeometryRef().ExportToJson()))) for f in ds.GetLayer(0) if f.GetFID() in NAMES};ds=None
    pedestrian=[g for g,p in context['roads'] if p.get('highway') in ['footway','path','pedestrian','steps'] and p.get('foot')!='no'];sites={};metrics=[]
    for sid,t in territories.items():
        local=[f for f in frames if f['site_id']==sid];cov=unary_union([shape(models[f['frame_id']]['polygon_utm']) for f in local if f['frame_id'] in confirmed_ids]);prop=unary_union([shape(models[f['frame_id']]['polygon_utm']) for f in local]);build=unary_union([g for g,p in context['buildings'] if g.intersects(t)]);paths=unary_union([g.intersection(t) for g in pedestrian if g.intersects(t)]).difference(build)
        gaps1=paths.difference(cov.buffer(.15));gaps2=paths.difference(prop.buffer(.15));baseline=unary_union([shape(models[f['frame_id']]['polygon_utm']) for f in original if f['site_id']==sid]);old_gaps=paths.difference(baseline.buffer(.15));sites[sid]=dict(t=t,paths=paths,confirmed=cov,proposed=prop,baseline=baseline,gaps_confirmed=gaps1,gaps_proposed=gaps2)
        if sid==5:
            water=unary_union([g.intersection(t) for g,p in context['water'] if g.intersects(t)]);canal=max(parts(water,'Polygon'),key=lambda p:p.area);corners=list(canal.minimum_rotated_rectangle.exterior.coords);edge=max(zip(corners,corners[1:]),key=lambda a:Point(a[0]).distance(Point(a[1])));dx,dy=edge[1][0]-edge[0][0],edge[1][1]-edge[0][1];n=math.hypot(dx,dy);dx,dy=dx/n,dy/n;nx,ny=-dy,dx
            if ny<0:nx,ny=-nx,-ny
            cx,cy=canal.centroid.x,canal.centroid.y;L=5000.;banks={};bank_report={}
            for bank_name,sign in [('north',1),('south',-1)]:
                land=t.intersection(Polygon([(cx-dx*L,cy-dy*L),(cx+dx*L,cy+dy*L),(cx+dx*L+nx*L*sign,cy+dy*L+ny*L*sign),(cx-dx*L+nx*L*sign,cy-dy*L+ny*L*sign)])).difference(water)
                bank_paths=paths.intersection(land);bc=bank_paths.difference(cov.buffer(.15));bp=bank_paths.difference(prop.buffer(.15));bo=bank_paths.difference(baseline.buffer(.15));banks[bank_name]=dict(paths=bank_paths,gaps_confirmed=bc,gaps_proposed=bp)
                cameras=[f for f in local if f['photo_number']==1 and land.buffer(.5).covers(Point(FWD.transform(f['longitude'],f['latitude'])))];confirmed_camera_pids=[f['point_id'] for f in cameras if f['frame_id'] in confirmed_ids];pending_camera_pids=[f['point_id'] for f in cameras if f['frame_id'] in pending_ids]
                bank_report[bank_name]=dict(pedestrian_network_m=bank_paths.length,before_original_uncovered_m=bo.length,confirmed_uncovered_m=bc.length,with_proposals_uncovered_m=bp.length,confirmed_camera_points=confirmed_camera_pids,pending_camera_points=pending_camera_pids,no_camera_on_this_bank=not cameras,note='Полигон банка выделен по продольной оси водного полигона; мостовые участки над водой не включены. Сектор с другого берега не заменяет точку съёмки на этом берегу.')
            sites[sid]['banks']=banks;sites[sid]['bank_report']=bank_report
        metrics.append(dict(site_id=sid,space=NAMES[sid],pedestrian_network_m=paths.length,before_original_uncovered_m=old_gaps.length,before_original_covered_fraction=1-old_gaps.length/paths.length if paths.length else None,confirmed_uncovered_m=gaps1.length,with_proposals_uncovered_m=gaps2.length,confirmed_covered_fraction=1-gaps1.length/paths.length if paths.length else None,with_proposals_covered_fraction=1-gaps2.length/paths.length if paths.length else None,confirmed_points=len({f['point_id'] for f in local if f['frame_id'] in confirmed_ids}),pending_points=len({f['point_id'] for f in local if f['frame_id'] in pending_ids})))
    overview_site=dict(t=unary_union([s['t'] for s in sites.values()]),paths=unary_union([s['paths'] for s in sites.values()]),confirmed=unary_union([s['confirmed'] for s in sites.values()]),proposed=unary_union([s['confirmed'] for s in sites.values()]),gaps_confirmed=unary_union([s['gaps_confirmed'] for s in sites.values()]),gaps_proposed=unary_union([s['gaps_confirmed'] for s in sites.values()]))
    NAMES[0]=f"Голодай · точки: {len({f['point_id'] for f in frames})} / кадры: {len(frames)}"
    (output/'00_Общая_карта.svg').write_text(map_svg(0,overview_site,frames,models,confirmed_ids,[],context,0),encoding='utf-8')
    excluded_pids={p['point_id'] for p in review.get('points',[]) if p.get('kind')=='proposed_exclusion'};excluded=[f for f in manifest['frames'] if f['point_id'] in excluded_pids and f['photo_number']==1 and f.get('kind')=='original' and f['point_id'] not in {x['point_id'] for x in frames}]
    gpkg=output/'Видимость_фототочек.gpkg';write_gpkg(gpkg,sites,frames,models,confirmed_ids,pending_ids,excluded)
    index=[]
    for sid in [1,2,4,3,5]:
        local=[f for f in frames if f['site_id']==sid];old=[f for f in excluded if f['site_id']==sid]
        for mode in [0,1,2]:
            name=f'{sid:02}_'+('Покрытие' if mode==0 else f'Кадры_{mode}')+'.svg';p=output/name;p.write_text(map_svg(sid,sites[sid],local,models,confirmed_ids,old,context,mode),encoding='utf-8');index.append(dict(site_id=sid,space=NAMES[sid],mode=mode,svg=name,png=p.with_suffix('.png').name))
    if not args.no_png:
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.PyQt.QtSvg import QSvgRenderer
        from qgis.PyQt.QtGui import QImage,QPainter
        from qgis.PyQt.QtCore import Qt,QRectF
        app=QApplication.instance() or QApplication([])
        for item in index:
            renderer=QSvgRenderer(str(output/item['svg']));assert renderer.isValid();im=QImage(1800,1170,QImage.Format_ARGB32_Premultiplied);im.fill(Qt.white);painter=QPainter(im);painter.setRenderHint(QPainter.Antialiasing);renderer.render(painter,QRectF(0,0,1800,1170));painter.end();assert im.save(str(output/item['png']))
    audit=dict(manifest_path=str(args.manifest.resolve()),dataset_id=manifest.get('dataset_id'),manifest_sha256=hashlib.sha256(manifest_raw).hexdigest(),building_sha256=signature,confirmed_pairs=len(confirmed)//2,pending_pairs=len(pending)//2,confirmed_frames=len(confirmed),proposed_total_frames=len(frames),computed_frames=v.computed,cached_frames=v.cached,model='flat ground, opaque building footprints only; not real photographic depth',analysis_cap_m=CAP,crs='EPSG:32636',camera_inside_building_frames=[f['frame_id'] for f in frames if models[f['frame_id']]['camera_inside_building']],selection_notes=notes)
    (output/'Сводка_покрытия.json').write_text(json.dumps(dict(audit=audit,sites=metrics),ensure_ascii=False,indent=2));(output/'Сравнение_до_после.json').write_text(json.dumps(dict(dataset_id=manifest.get('dataset_id'),before_original_pairs=len(original)//2,confirmed_pairs=len(confirmed)//2,with_proposals_pairs=len(frames)//2,sites=metrics,waterfront_banks=sites.get(5,{}).get('bank_report',{}),note='Сравнение геометрических секторов. Показан только актуальный подтверждённый набор. Неутверждённые и исключённые пары в покрытие не входят. Ни один показатель не является реальной видимостью с учётом деревьев.'),ensure_ascii=False,indent=2));(output/'map_index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2))
    (output/'Дальности_текущих_кадров.json').write_text(json.dumps([{k:f[k] for k in ['frame_id','pair_id','point_id','site_id','latitude','longitude','azimuth']}|dict(state='confirmed' if f['frame_id'] in confirmed_ids else 'pending',model_axis_m=models[f['frame_id']]['center']['distance_m'],axis_censored=models[f['frame_id']]['center']['censored'],analysis_cap_m=CAP,observed_distance_m=None) for f in frames],ensure_ascii=False,indent=2))
    (output/'Как_читать_карты.txt').write_text('Карты построены из текущего photo_manifest.json. Зелёные сектора и точки подтверждены пользователем; оранжевые со звёздочкой требуют решения. Их включение в предложенное покрытие не включает эти фото в анализ НИР. Красные линии показывают наружные пешеходные пути OSM, остающиеся вне секторов даже с предложениями. Удалённые/отклонённые пары в покрытие не входят.\n\nРасчёт: плоская поверхность, непрозрачные контуры зданий, фактические координаты камер, азимуты, 90° и единый предел100м. Деревья, высоты, ограды, транспорт не рассчитаны. н/д: камера попала в контур здания, поэтому её осевая дальность не назначена, а сектор не участвует в охвате. Это конфликт исходной геометрии с фактической позицией камеры, а не реальная нулевая видимость. ≥100м — граница расчёта, не конец видимого на фото пространства. Доля покрытия считается по длине размеченной наружной пешеходной сети внутри территорий после вычитания зданий; это не доля реально видимой площади. Два берега и параллельные пути входят в сеть отдельно.\n\nПовторное построение: запустить rebuild_photo_coverage.py с --manifest photos/photo_manifest.json и при необходимости --source-dir к исходным слоям. Используется только GIS-геометрия, модели анализа изображений не запускаются. Прежняя версия файлов сохраняется в архив_карт; кэш геометрии учитывает координаты, азимуты и контрольную сумму зданий. SVG содержат редактируемые тексты.\n',encoding='utf-8')
    print(json.dumps(audit,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
