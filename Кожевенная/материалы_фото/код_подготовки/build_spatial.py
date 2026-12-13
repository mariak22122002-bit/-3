#!/usr/bin/env python3
"""Build the Kozhevennaya territory's portable photo/QGIS bundle from current state.

Run with QGIS Python and --project-dir /.../Кожевенная.
Only project-dir/материалы_фото/{карты,QGIS} are written. Coordinates, photo
membership, review decisions and headings come from the current manifest.
Source K01..K22 positions remain hidden references; added courtyard and waterfront cameras have no fabricated source point. Site IDs are selected from
review_context.json, and source boundaries come from the bundled territory GPKG.
User boundaries for sites 15, 16, 17 and 18 are preserved. An explicitly supplied --boundary SITE_ID=FILE can
override one selected polygon. --validate-only checks inputs without writing maps.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('GDAL_PAM_ENABLED', 'NO')
os.environ.setdefault('MPLCONFIGDIR', str(Path(tempfile.gettempdir())/'kozhevennaya_matplotlib'))
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')

from shapely import wkb, make_valid
from shapely.geometry import shape, mapping, Point, LineString, Polygon, MultiPolygon, MultiLineString, box
from shapely.ops import transform, nearest_points
from shapely.strtree import STRtree
from pyproj import Transformer, Geod
from qgis.core import (
    QgsApplication,QgsProject,QgsCoordinateReferenceSystem,QgsVectorLayer,QgsField,
    QgsFeature,QgsGeometry,QgsVectorFileWriter,QgsMarkerSymbol,QgsFillSymbol,
    QgsLineSymbol,QgsSingleSymbolRenderer,QgsCategorizedSymbolRenderer,QgsRendererCategory,
    QgsPalLayerSettings,QgsTextFormat,QgsTextBufferSettings,QgsVectorLayerSimpleLabeling,
    QgsArrowSymbolLayer,QgsReferencedRectangle,QgsRectangle,QgsAction,Qgis,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor,QFont

CRS='EPSG:32636'
GEOD=Geod(ellps='WGS84')
TO_METRIC=Transformer.from_crs(4326,32636,always_xy=True).transform
TO_WGS=Transformer.from_crs(32636,4326,always_xy=True).transform
CAP=100.0
RAY_STEP=0.5
COLORS={}
TYPES={}
SITE_NAMES={}
TYPE_COLORS={'Набережная':'#228a99','Двор':'#a07b35','Бульвар':'#6f67a0',
             'Парк':'#48835a','Транзитный узел':'#596b8b'}
QGIS_APP=None
MODEL_NOTE=('Условная 2D-модель: непрозрачные контуры зданий, горизонтальный угол 90°, '
            'базовый предел 100 м. Высоты, деревья, рельеф и реальная глубина фото не учтены. '
            'Секторы не обрезаются водой или границами территорий. Статус каждого кадра хранится отдельно.')


def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def unpack_gpkg(blob):
    envelope=(blob[3]>>1)&7
    return wkb.loads(blob[8+{0:0,1:32,2:48,3:48,4:64}[envelope]:])

def polygon_parts(g):
    if g.geom_type=='Polygon':return [g]
    return [part for child in getattr(g,'geoms',[]) for part in polygon_parts(child)]

def line_parts(g):
    if g.geom_type=='LineString':return [g]
    return [part for child in getattr(g,'geoms',[]) for part in line_parts(child)]

class Visibility:
    def __init__(self,buildings):
        self.geometries=[p for f in buildings for p in polygon_parts(f['geometry'])]
        self.tree=STRtree(self.geometries)
    def inside(self,camera):
        return any(self.geometries[int(i)].covers(camera) for i in self.tree.query(camera))
    def ray(self,lon,lat,camera,azimuth):
        lo,la,_=GEOD.fwd(lon,lat,azimuth,CAP);end=Point(*TO_METRIC(lo,la))
        ray=LineString([camera.coords[0],end.coords[0]])
        best=CAP;endpoint=end;hit=False
        for idx in self.tree.query(ray,predicate='intersects'):
            intersection=ray.intersection(self.geometries[int(idx)])
            if intersection.is_empty:continue
            q=nearest_points(camera,intersection)[1]
            qlon,qlat=TO_WGS(q.x,q.y);distance=GEOD.inv(lon,lat,qlon,qlat)[2]
            if distance<best:best,endpoint,hit=distance,q,True
        return endpoint,best,int(not hit)
    def frame(self,f):
        lon,lat=f['longitude'],f['latitude'];camera=Point(*TO_METRIC(lon,lat));az=f['azimuth'];hf=f['hfov']
        if self.inside(camera):return {'geometry':None,'model_valid':0,'invalid_reason':'camera_inside_building','axis_m':None,'capped':None,'area_m2':None,'max_ray_m':None,'min_ray_m':None}
        offsets=[-hf/2+i*RAY_STEP for i in range(round(hf/RAY_STEP)+1)]
        # Building-vertex rays ±epsilon preserve narrow openings and occlusion edges.
        for idx in self.tree.query(camera.buffer(CAP*1.003)):
            poly=self.geometries[int(idx)]
            for ring in [poly.exterior,*poly.interiors]:
                for x,y in ring.coords:
                    lo,la=TO_WGS(x,y);a,_,d=GEOD.inv(lon,lat,lo,la)
                    off=(a-az+180)%360-180
                    if 0.00001<d<CAP and -hf/2<=off<=hf/2:
                        offsets.extend(v for v in [off-.001,off,off+.001] if -hf/2<=v<=hf/2)
        rays=[self.ray(lon,lat,camera,(az+off)%360) for off in sorted(set(offsets))]
        geom=Polygon([camera.coords[0],*[r[0].coords[0] for r in rays],camera.coords[0]])
        if not geom.is_valid:geom=make_valid(geom)
        parts=polygon_parts(geom)
        geom=MultiPolygon(parts) if parts else None
        _,axis,capped=self.ray(lon,lat,camera,az)
        return {'geometry':geom,'model_valid':int(geom is not None),'invalid_reason':'' if geom else 'empty_model',
                'axis_m':round(axis,3),'capped':capped,'area_m2':round(geom.area,3) if geom else None,
                'max_ray_m':round(max(r[1] for r in rays),3),'min_ray_m':round(min(r[1] for r in rays),3)}


def qgis_geometry(g):return QgsGeometry.fromWkt(g.wkt) if g is not None else None


def point_sort(pid):
    digits=''.join(c for c in str(pid) if c.isdigit())
    return (int(digits) if digits else 10**9,str(pid))


def source_inputs(source_dir,context):
    """Select only the Kozhevennaya sites referenced by current point contexts."""
    def read_geometries(path,with_function=False):
        with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True) as con:
            table,column,srid=con.execute('SELECT table_name,column_name,srs_id FROM gpkg_geometry_columns').fetchone()
            if srid!=4326:raise ValueError(f'{path}: требуется EPSG:4326')
            if with_function:
                return {int(fid):(make_valid(unpack_gpkg(blob)),function) for fid,blob,function in con.execute(f'SELECT fid,"{column}","Функция" FROM "{table}"')}
            return {int(fid):make_valid(unpack_gpkg(blob)) for fid,blob in con.execute(f'SELECT fid,"{column}" FROM "{table}"')}
    points=context.get('points',[])
    if not points:raise ValueError('В review_context.json отсутствуют точки')
    by_point={p['point_id']:p for p in points}
    if len(by_point)!=len(points):raise ValueError('Повтор point_id в контексте')
    selected_ids={int(p['site_id']) for p in points}
    all_sites=read_geometries(source_dir/'Территории для апробации.gpkg',True)
    if not selected_ids<=set(all_sites):raise ValueError('В исходном слое отсутствуют границы '+str(selected_ids-set(all_sites)))
    TYPES.clear();COLORS.clear();SITE_NAMES.clear()
    for sid in sorted(selected_ids):
        geom,function=all_sites[sid]
        if not isinstance(function,str) or not function.strip():raise ValueError(f'Территория {sid}: нет функции')
        names={str(p['space']) for p in points if int(p['site_id'])==sid}
        functions={str(p['function']) for p in points if int(p['site_id'])==sid}
        if len(names)!=1 or functions!={function}:raise ValueError(f'Территория {sid}: противоречивые название/тип в контексте')
        TYPES[sid]=function;SITE_NAMES[sid]=next(iter(names))
        COLORS[sid]=TYPE_COLORS.get(function,['#228a99','#a07b35','#6f67a0','#48835a','#596b8b'][len(COLORS)%5])
    sites={sid:transform(TO_METRIC,all_sites[sid][0]) for sid in selected_ids}
    originals=read_geometries(source_dir/'Точки съемки_Кожевенная.gpkg')
    original={}
    for fid,g in originals.items():
        pid=f'K{fid:02}'
        if g.geom_type!='Point':raise ValueError(f'{pid}: исходная геометрия не Point')
        if pid not in by_point:raise ValueError(f'{pid}: отсутствует контекст исходной точки')
        gm=transform(TO_METRIC,g);hits=[sid for sid,site in sites.items() if site.covers(gm)]
        sid=int(by_point[pid]['site_id'])
        if hits!=[sid]:raise ValueError(f'{pid}: исходная территория {hits} не соответствует контексту {sid}')
        original[pid]={'fid':fid,'lon':g.x,'lat':g.y,'geometry':gm,'site_id':sid}
    return original,sites


def load_boundary(path,sid):
    data=read_json(path)
    features=data.get('features',[]) if data.get('type')=='FeatureCollection' else [data] if data.get('type')=='Feature' else [{'geometry':data,'properties':{}}]
    selected=[f for f in features if f.get('properties',{}).get('boundary_id')=='completed_territory_candidate']
    if not selected:selected=[f for f in features if str(f.get('properties',{}).get('site_id',''))==str(sid)]
    if not selected:
        if len(features)!=1:raise ValueError(f'{path}: неоднозначный выбор границы для {sid}')
        selected=features
    crs=data.get('coordinate_reference_system','EPSG:4326')
    if isinstance(data.get('crs'),dict):crs=data['crs'].get('properties',{}).get('name',crs)
    convert=Transformer.from_crs(crs,CRS,always_xy=True).transform
    parts=[part for f in selected for part in polygon_parts(make_valid(transform(convert,shape(f['geometry']))))]
    if not parts:raise ValueError(f'{path}: нет полигональной границы')
    result=make_valid(MultiPolygon(parts))
    if result.is_empty:raise ValueError(f'{path}: пустая граница')
    return result


def frame_status(frame,context,decision,manifest=None):
    if (manifest or {}).get('review_mode')=='per_photo':
        value=frame.get('review_status','pending')
        if value not in {'confirmed','pending','rejected'}:raise ValueError('Неизвестный review_status кадра')
        return value
    # Applied manifest decisions are authoritative after another review round.
    # Context defaults are authoritative for a newly prepared snapshot.
    if decision:
        status=decision.get('status');selected=decision.get('selected_pair_id')
    elif 'default_status' in context:
        status=context['default_status'];selected=context.get('default_pair_id')
    else:
        value=frame.get('review_status','pending')
        if value not in {'confirmed','pending','rejected'}:raise ValueError('Неизвестный review_status')
        return value
    if status not in {'confirmed','pending','replace_point','change_direction','excluded'}:raise ValueError('Неизвестный статус решения точки')
    if status=='excluded':return 'rejected'
    if status=='confirmed':return 'confirmed' if selected==frame.get('pair_id') else 'rejected'
    return 'pending'


def photo_number_contract(manifest,contexts):
    """One frame is allowed only by an explicit, attributable user exception."""
    exceptions=manifest.get('point_exceptions',{})
    if not isinstance(exceptions,dict):raise ValueError('point_exceptions должен быть объектом')
    allowed={}
    for pid,spec in exceptions.items():
        if pid not in contexts or not isinstance(spec,dict):raise ValueError(f'{pid}: неизвестное или неверное исключение')
        numbers=spec.get('allowed_photo_numbers')
        if not isinstance(numbers,list) or numbers!=[1] or any(type(n) is not int for n in numbers):raise ValueError(f'{pid}: разрешено только явное одиночное исключение [1]')
        if not isinstance(spec.get('reason'),str) or not spec['reason'].strip():raise ValueError(f'{pid}: нужна причина одиночного кадра')
        auth=spec.get('authorization')
        if not isinstance(auth,dict) or not isinstance(auth.get('origin'),str) or not auth['origin'].strip():raise ValueError(f'{pid}: нужен источник явного разрешения одиночного кадра')
        allowed[pid]=numbers
    return allowed


def validate_manifest(project_dir,original):
    """Validate all rows, then retain every active, nonrejected photo pair."""
    materials=project_dir/'материалы_фото'
    manifest=read_json(materials/'photo_manifest.json');context=read_json(materials/'review_context.json')
    if manifest.get('schema_version')!=2:raise ValueError('Требуется manifest schema_version=2')
    if not isinstance(manifest.get('dataset_id'),str) or not manifest['dataset_id'] or context.get('dataset_id')!=manifest['dataset_id']:raise ValueError('dataset_id реестра и контекста не совпадают')
    contexts={}
    for p in context.get('points',[]):
        pid=p.get('point_id')
        if not isinstance(pid,str) or not pid or pid in contexts:raise ValueError('Пустой или повторный point_id в контексте')
        contexts[pid]=p
    decisions={}
    for d in manifest.get('point_decisions',[]):
        pid=d.get('point_id')
        if pid not in contexts or pid in decisions:raise ValueError(f'{pid}: неверное решение точки')
        decisions[pid]=d
    if decisions and set(decisions)!=set(contexts):raise ValueError('point_decisions должен содержать все точки контекста')
    allowed_numbers=photo_number_contract(manifest,contexts)
    all_ids=set();files=set();groups=defaultdict(list);excluded=[]
    for source_frame in manifest.get('frames',[]):
        f=dict(source_frame);pid=f.get('point_id');fid=f.get('frame_id')
        if pid not in contexts:raise ValueError(f'{fid}: point_id отсутствует в контексте')
        if not isinstance(fid,str) or not fid or fid in all_ids:raise ValueError('frame_id должны быть непустыми и уникальными')
        all_ids.add(fid);ctx=contexts[pid];decision=decisions.get(pid,{})
        if f.get('review_status')=='rejected' and manifest.get('review_mode')!='per_photo':excluded.append(fid);continue
        status=frame_status(f,ctx,decision,manifest)
        point_status=decision.get('status',ctx.get('default_status','pending'))
        if (status=='rejected' or point_status=='excluded') and manifest.get('review_mode')!='per_photo':excluded.append(fid);continue
        if f.get('active') is False or f.get('role') in {'rejected','archive','archived'}:excluded.append(fid);continue
        if type(f.get('photo_number')) is not int or f['photo_number'] not in {1,2}:raise ValueError(f'{fid}: photo_number должен быть 1 или 2')
        for key in ['longitude','latitude','azimuth','hfov']:
            value=f.get(key)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):raise ValueError(f'{fid}: некорректный {key}')
        if not(-180<=f['longitude']<=180 and -90<=f['latitude']<=90 and 0<=f['azimuth']<360):raise ValueError(f'{fid}: координаты/азимут вне диапазона')
        if abs(f['hfov']-90)>1e-6:raise ValueError(f'{fid}: требуется угол 90°')
        sid=int(f.get('site_id',ctx.get('site_id',0)))
        if sid not in TYPES or (ctx.get('site_id') is not None and int(ctx['site_id'])!=sid):raise ValueError(f'{fid}: неверный site_id')
        if pid in original and sid!=original[pid]['site_id']:raise ValueError(f'{pid}: site_id расходится с исходной позицией')
        for field,key in [('original_longitude','lon'),('original_latitude','lat')]:
            if pid in original and f.get(field) is not None and abs(f[field]-original[pid][key])>1e-8:raise ValueError(f'{fid}: {field} расходится с исходником')
        name=f.get('file')
        if not isinstance(name,str) or not name or Path(name).name!=name or '\\' in name or Path(name).suffix.lower() not in {'.jpg','.jpeg'} or name in files:raise ValueError(f'{fid}: требуется уникальный JPG basename')
        files.add(name);photo=project_dir/'photos'/name
        if not f.get('file') or photo.resolve().parent!=(project_dir/'photos').resolve() or not photo.is_file():raise ValueError(f'{fid}: фото отсутствует или выходит из photos')
        digest=f.get('sha256')
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise ValueError(f'{fid}: отсутствует корректный SHA256 JPG')
        if hashlib.sha256(photo.read_bytes()).hexdigest()!=digest:raise ValueError(f'{fid}: SHA256 фото расходится с реестром')
        if not isinstance(f.get('pair_id'),str) or not f['pair_id']:raise ValueError(f'{fid}: отсутствует pair_id')
        f['site_id']=sid;f['_status']=status;f['_selected']=bool(f.get('selected_for_analysis')) if manifest.get('review_mode')=='per_photo' else status=='confirmed'
        if f['_selected'] and status!='confirmed':raise ValueError(f'{fid}: выбран неподтверждённый кадр')
        groups[(pid,f['pair_id'])].append(f)
    if not groups:raise ValueError('В реестре нет активных фотопар')
    pairs={}
    for (pid,pair_id),fs in sorted(groups.items(),key=lambda kv:(point_sort(kv[0][0]),kv[0][1])):
        fs.sort(key=lambda f:f.get('photo_number',0))
        expected_numbers=allowed_numbers.get(pid,[1,2])
        if [f.get('photo_number') for f in fs]!=expected_numbers:raise ValueError(f'{pair_id}: нужны кадры {expected_numbers}; одиночный кадр разрешён только явным исключением')
        for key in ['longitude','latitude','panorama_id','site_id']:
            if any(fs[0].get(key)!=f.get(key) for f in fs[1:]):raise ValueError(f'{pair_id}: кадры расходятся по {key}')
        if pair_id in pairs:raise ValueError(f'pair_id повторяется у разных точек: {pair_id}')
        if any(f['_selected'] and f['_status']!='confirmed' for f in fs):raise ValueError(f'{pair_id}: в анализ выбран неподтверждённый кадр')
        pairs[pair_id]=fs
    by_point=defaultdict(list)
    for pair_id,fs in pairs.items():by_point[fs[0]['point_id']].append(pair_id)
    for pid,ctx in contexts.items():
        active=by_point.get(pid,[])
        if len(active)>1:raise ValueError(f'{pid}: разрешена одна активная фотопара')
        # An excluded point can retain historical context until the next gallery
        # preparation; the active GPKG still excludes all its frames.
        if (ctx.get('default_status')=='excluded' or decisions.get(pid,{}).get('status')=='excluded') and manifest.get('review_mode')!='per_photo':continue
        if 'available_pair_ids' in ctx and ctx['available_pair_ids']!=active:raise ValueError(f'{pid}: available_pair_ids расходится с активным реестром')
        if 'default_pair_id' in ctx and ctx['default_pair_id']!=(active[0] if active else None):raise ValueError(f'{pid}: default_pair_id расходится с активным реестром')
    manifest['_excluded_frame_ids']=excluded;manifest['_decisions']=decisions
    return manifest,contexts,pairs


def load_context(source_dir,roi):
    result={k:[] for k in ['buildings','roads','water','green','coastlines']}
    for kind in ['buildings','roads','water','green']:
        for f in read_json(source_dir/f'vasileostrovsky_{kind}.geojson')['features']:
            if not f.get('geometry'):continue
            g=make_valid(transform(TO_METRIC,shape(f['geometry'])))
            if g.is_empty or not g.intersects(roi):continue
            g=g.intersection(roi);props=f.get('properties',{})
            target='coastlines' if kind=='water' and line_parts(g) else kind
            parts=line_parts(g) if target in {'roads','coastlines'} else polygon_parts(g)
            if not parts:continue
            result[target].append({'geometry':MultiLineString(parts) if target in {'roads','coastlines'} else MultiPolygon(parts),'name':str(props.get('name','')),'osm_id':str(props.get('osm_id','')),'highway':str(props.get('highway','')),'surface':str(props.get('surface',''))})
    return result


def pair_status(fs):
    return 'confirmed' if all(f['_status']=='confirmed' for f in fs) else 'rejected' if all(f['_status']=='rejected' for f in fs) else 'pending'


def status_counts(pairs):
    result={'active_points':len(pairs),'active_pairs':0,'active_single_frames':0,'active_frames':sum(len(fs) for fs in pairs.values()),'confirmed_points':0,'pending_points':0,'rejected_points':0,'confirmed_pairs':0,'pending_pairs':0,'rejected_pairs':0,'confirmed_single_frames':0,'pending_single_frames':0,'rejected_single_frames':0,'confirmed_frames':0,'pending_frames':0,'rejected_frames':0,'selected_frames':0}
    for fs in pairs.values():
        status=pair_status(fs);kind='pairs' if len(fs)==2 else 'single_frames'
        result['active_'+kind]+=1;result[status+'_'+kind]+=1;result[status+'_points']+=1
        for f in fs:result[f['_status']+'_frames']+=1;result['selected_frames']+=int(f['_selected'])
    return result


def status_summary(counts):
    if counts['active_single_frames']:
        return f"подтверждено точек: {counts['confirmed_points']} (пар: {counts['confirmed_pairs']}; одиночных: {counts['confirmed_single_frames']}) · предложено точек: {counts['pending_points']}"
    return f"подтверждено пар: {counts['confirmed_pairs']} · предложений: {counts['pending_pairs']}"+(f" · отклонено: {counts['rejected_pairs']}" if counts['rejected_pairs'] else '')


def build_qgis(materials,original,sites,pairs,contexts,context,models,manifest,roi,boundary_notes):
    folder=materials/'QGIS';folder.mkdir(parents=True,exist_ok=True)
    gpkg=folder/'Кожевенная_точки_для_проверки.gpkg';qgz=folder/'Кожевенная_точки_для_проверки.qgz'
    for path in [gpkg,Path(str(gpkg)+'-wal'),Path(str(gpkg)+'-shm')]:
        if path.exists():path.unlink()
    global QGIS_APP
    if QGIS_APP is None:QGIS_APP=QgsApplication([],False);QGIS_APP.initQgis()
    project=QgsProject.instance();project.clear();project.setCrs(QgsCoordinateReferenceSystem(CRS));project.setFilePathStorage(Qgis.FilePathType.Relative)
    counts=status_counts(pairs);state=status_summary(counts)
    project.setTitle(f"Кожевенная — {len(pairs)} камер / {counts['active_frames']} кадров · {state}")
    S,I,D=QVariant.String,QVariant.Int,QVariant.Double;layers={}
    def layer(geometry,name,fields):
        v=QgsVectorLayer(f'{geometry}?crs={CRS}',name,'memory');v.dataProvider().addAttributes([QgsField(k,t) for k,t in fields]);v.updateFields();return v
    def add(v,g,attrs):
        f=QgsFeature(v.fields())
        if g is not None:f.setGeometry(qgis_geometry(g))
        f.setAttributes(attrs)
        if not v.dataProvider().addFeatures([f])[0]:raise RuntimeError('Не удалось записать '+v.name())
    def persist(v,name,title):
        v.updateExtents();opt=QgsVectorFileWriter.SaveVectorOptions();opt.driverName='GPKG';opt.layerName=name;opt.fileEncoding='UTF-8'
        opt.actionOnExistingFile=QgsVectorFileWriter.CreateOrOverwriteLayer if gpkg.exists() else QgsVectorFileWriter.CreateOrOverwriteFile
        result=QgsVectorFileWriter.writeAsVectorFormatV3(v,str(gpkg),project.transformContext(),opt)
        if result[0]!=QgsVectorFileWriter.NoError:raise RuntimeError(str(result))
        saved=QgsVectorLayer(str(gpkg)+'|layername='+name,title,'ogr')
        if not saved.isValid() or saved.featureCount()!=v.featureCount():raise RuntimeError('Ошибка сохранённого слоя '+name)
        layers[name]=saved
    source=layer('Point','original',[('point_id',S),('source_fid',I),('site_id',I),('function',S),('longitude',D),('latitude',D),('status',S),('camera_unavailable',I)])
    camera=layer('Point','cameras',[('point_id',S),('pair_id',S),('site_id',I),('function',S),('status',S),('style_key',S),('selected_frames',I),('longitude',D),('latitude',D),('has_source_point',I),('shift_m',D),('warn_shift',I),('inside_site',I),('label',S),('quality_warning',S),('previous_comment',S),('azimuth_1',D),('azimuth_2',D),('photo_1',S),('photo_2',S),('panorama_1',S),('panorama_2',S)])
    links=layer('LineString','shifts',[('point_id',S),('pair_id',S),('shift_m',D),('status',S)])
    ffields=[('frame_id',S),('point_id',S),('pair_id',S),('photo_no',I),('site_id',I),('azimuth',D),('hfov',D),('status',S),('style_key',S),('selected',I),('photo',S),('panorama',S),('date',S)]
    directions=layer('LineString','directions',ffields);framepoints=layer('Point','frames',ffields)
    visfields=ffields+[('cap_m',D),('model_valid',I),('invalid_reason',S),('axis_m',D),('capped',I),('area_m2',D),('max_ray_m',D),('min_ray_m',D),('model_note',S)]
    visibility=layer('MultiPolygon','visibility',visfields);audits=[]
    for pid,orig in sorted(original.items(),key=lambda item:point_sort(item[0])):
        ctx=contexts.get(pid,{});decision=manifest['_decisions'].get(pid,{})
        add(source,orig['geometry'],[pid,orig['fid'],orig['site_id'],TYPES[orig['site_id']],orig['lon'],orig['lat'],decision.get('status',ctx.get('default_status','reference')),int(ctx.get('camera_unavailable',False))])
    frequencies=defaultdict(int)
    for fs in pairs.values():frequencies[fs[0]['point_id']]+=1
    for pair_id,fs in pairs.items():
        a=fs[0];b=fs[1] if len(fs)>1 else None;pid=a['point_id'];ctx=contexts[pid];sid=a['site_id'];cp=Point(*TO_METRIC(a['longitude'],a['latitude']));status=pair_status(fs)
        orig=original.get(pid);shift=GEOD.inv(orig['lon'],orig['lat'],a['longitude'],a['latitude'])[2] if orig else None
        label=pid if frequencies[pid]==1 else pid+' / '+pair_id.rsplit('_',1)[-1]
        quality='; '.join(dict.fromkeys(str(s) for s in [ctx.get('quality_warning','')]+[f.get('quality_warning','') for f in fs] if s))
        if len(fs)==1:
            reason=manifest['point_exceptions'][pid]['reason']
            quality=(quality+'; ' if quality else '')+'Одиночный кадр по явному решению пользователя: '+reason
        rel=lambda f:'../../photos/'+f['file']
        add(camera,cp,[pid,pair_id,sid,TYPES[sid],status,f'{sid}:{status}',sum(f['_selected'] for f in fs),a['longitude'],a['latitude'],int(orig is not None),round(shift,2) if shift is not None else None,int(shift is not None and shift>20),int(sites[sid].covers(cp)),label,quality,ctx.get('previous_comment',''),a['azimuth'],b['azimuth'] if b else None,rel(a),rel(b) if b else None,a.get('source_url',''),b.get('source_url','') if b else None])
        if orig is not None and shift>.001:add(links,LineString([orig['geometry'].coords[0],cp.coords[0]]),[pid,pair_id,round(shift,2),status])
        for f in fs:
            attrs=[f['frame_id'],pid,pair_id,f['photo_number'],sid,f['azimuth'],f['hfov'],f['_status'],f"{sid}:{f['_status']}",int(f['_selected']),rel(f),f.get('source_url',''),f.get('pano_date_month','')]
            lo,la,_=GEOD.fwd(f['longitude'],f['latitude'],f['azimuth'],24)
            add(directions,LineString([cp.coords[0],TO_METRIC(lo,la)]),attrs);add(framepoints,cp,attrs)
            m=models[f['frame_id']]
            add(visibility,m['geometry'],attrs+[CAP,m['model_valid'],m['invalid_reason'],m['axis_m'],m['capped'],m['area_m2'],m['max_ray_m'],m['min_ray_m'],MODEL_NOTE])
            audits.append({'frame_id':f['frame_id'],'point_id':pid,'pair_id':pair_id,'site_id':sid,'status':f['_status'],'selected_for_analysis':f['_selected'],'longitude':f['longitude'],'latitude':f['latitude'],'azimuth':f['azimuth'],'hfov':f['hfov'],**{k:v for k,v in m.items() if k!='geometry'}})
    for v,name,title in [(source,'original_points',f'Исходные позиции — {len(original)} · справочно'),(camera,'proposed_cameras',f'Камеры — {len(pairs)} · {state}'),(links,'camera_shifts','Смещения от исходных позиций · справочно'),(directions,'photo_directions',f"Направления — {counts['active_frames']} ракурсов"),(framepoints,'photo_frames',f"Кадры — {counts['active_frames']} записей"),(visibility,'visibility_100m','Условные секторы 2D — только здания / 100 м')]:persist(v,name,title)
    territories=layer('MultiPolygon','sites',[('site_id',I),('source_fid',I),('function',S),('boundary_note',S)])
    for sid,g in sites.items():add(territories,MultiPolygon(polygon_parts(g)),[sid,sid,TYPES[sid],boundary_notes[sid]])
    persist(territories,'territories',f'{len(sites)} пространств — актуальные границы')
    for kind in ['buildings','roads','water','green','coastlines']:
        v=layer('MultiLineString' if kind in {'roads','coastlines'} else 'MultiPolygon',kind,[('name',S),('osm_id',S),('highway',S),('surface',S)])
        for item in context[kind]:add(v,item['geometry'],[item['name'],item['osm_id'],item['highway'],item['surface']])
        persist(v,kind,{'buildings':'Здания','roads':'Дороги и проходы','water':'Вода — полигоны','green':'Зелёные территории','coastlines':'Береговая линия'}[kind])
    def state_renderer(v,kind):
        categories=[]
        for sid,color in COLORS.items():
            for status in ['confirmed','pending','rejected']:
                state_color='#929b9f' if status=='rejected' else color
                line='solid' if status=='confirmed' else 'dash'
                if kind=='point':sym=QgsMarkerSymbol.createSimple({'name':'circle','color':state_color,'outline_color':'#243e4b' if status=='confirmed' else 'white','outline_style':line,'outline_width':'.5','size':'2.7'})
                else:sym=QgsFillSymbol.createSimple({'color':state_color,'outline_color':state_color,'outline_style':line,'outline_width':'.23' if status=='confirmed' else '.15'});sym.setOpacity(.2 if status=='confirmed' else .12)
                categories.append(QgsRendererCategory(f'{sid}:{status}',sym,TYPES[sid]+' · '+('подтверждено' if status=='confirmed' else 'отклонено' if status=='rejected' else 'предложение')))
        v.setRenderer(QgsCategorizedSymbolRenderer('style_key',categories))
    for key in ['proposed_cameras','photo_frames']:state_renderer(layers[key],'point')
    state_renderer(layers['visibility_100m'],'sector')
    categories=[]
    for sid,color in COLORS.items():
        sym=QgsFillSymbol.createSimple({'color':color,'outline_color':color,'outline_width':'.45','outline_style':'dash'});sym.setOpacity(.16);categories.append(QgsRendererCategory(sid,sym,TYPES[sid]))
    layers['territories'].setRenderer(QgsCategorizedSymbolRenderer('site_id',categories))
    layers['original_points'].setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({'name':'circle','color':'255,255,255,0','outline_color':'#7d8588','outline_width':'.4','size':'3'})))
    layers['camera_shifts'].setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({'line_color':'#7d8588','line_width':'.2','line_style':'dash'})))
    direction_symbol=QgsLineSymbol.createSimple({'line_color':'#355a74','line_width':'.25'})
    arrow_layer=QgsArrowSymbolLayer.create({'arrow_width':'0.18','head_length':'1.3','head_thickness':'0.8','is_curved':'0','arrow_start_width':'0.18'})
    arrow_layer.setSubSymbol(QgsFillSymbol.createSimple({'color':'#355a74','outline_style':'no'}))
    direction_symbol.changeSymbolLayer(0,arrow_layer)
    layers['photo_directions'].setRenderer(QgsSingleSymbolRenderer(direction_symbol))
    props={'buildings':{'color':'#d7dbdd','outline_color':'#adb6ba','outline_width':'.12'},'green':{'color':'#e0ebdc','outline_style':'no'},'water':{'color':'#d9edf4','outline_color':'#bed9e5','outline_width':'.12'}}
    for kind,p in props.items():layers[kind].setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(p)))
    for key,color in [('roads','#aeb7bb'),('coastlines','#83b9cb')]:layers[key].setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({'line_color':color,'line_width':'.25'})))
    label=QgsPalLayerSettings();label.fieldName='label';label.placement=Qgis.LabelPlacement.OrderedPositionsAroundPoint;label.dist=1;label.priority=10
    fmt=QgsTextFormat();font_size=8 if len(pairs)>40 else 9;fmt.setFont(QFont('Arial',font_size,QFont.Bold));fmt.setSize(font_size);fmt.setColor(QColor('#243e4b'))
    buf=QgsTextBufferSettings();buf.setEnabled(True);buf.setSize(.7);buf.setColor(QColor('white'));fmt.setBuffer(buf);label.setFormat(fmt)
    layers['proposed_cameras'].setLabeling(QgsVectorLayerSimpleLabeling(label));layers['proposed_cameras'].setLabelsEnabled(True)
    layers['proposed_cameras'].setDisplayExpression('"point_id" || \' — \' || "function" || \' · \' || "status"')
    for i in [1,2]:
        layers['proposed_cameras'].actions().addAction(QgsAction(QgsAction.OpenUrl,f'Открыть фото {i} (если есть)',f"[% CASE WHEN \"photo_{i}\" IS NOT NULL AND \"photo_{i}\" != '' THEN 'file://' || @project_folder || '/' || \"photo_{i}\" ELSE '' END %]",'',False,'',{'Feature'}))
        layers['proposed_cameras'].actions().addAction(QgsAction(QgsAction.OpenUrl,f'Открыть ракурс в Яндекс {i} (если есть)',f"[% coalesce(\"panorama_{i}\", '') %]",'',False,'',{'Feature'}))
    order=['proposed_cameras','photo_directions','photo_frames','visibility_100m','territories','original_points','camera_shifts','buildings','roads','green','water','coastlines'];root=project.layerTreeRoot()
    for key in order:
        v=layers[key];metadata=v.metadata();metadata.setTitle(v.name());metadata.setAbstract(MODEL_NOTE+' Набор: '+manifest['dataset_id']+'. '+state+'. Содержит текущие кандидаты; индивидуальные статусы и выбор для анализа сохранены в атрибутах.');v.setMetadata(metadata)
        error=v.saveStyleToDatabase('kozhevennaya_review','Кожевенная: текущие статусы фотопар',True,'')
        if error:raise RuntimeError('Ошибка сохранения стиля '+error)
        project.addMapLayer(v,False);node=root.addLayer(v);node.setExpanded(False);node.setItemVisibilityChecked(key not in {'original_points','camera_shifts','photo_frames'})
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(QgsRectangle(*roi.bounds),project.crs()));project.setBackgroundColor(QColor('white'))
    if not project.write(str(qgz)):raise RuntimeError('Не удалось сохранить QGIS')
    expected={'original_points':len(original),'proposed_cameras':len(pairs),'photo_frames':counts['active_frames'],'photo_directions':counts['active_frames'],'visibility_100m':counts['active_frames'],'territories':len(sites)}
    for key,count in expected.items():
        if layers[key].featureCount()!=count:raise RuntimeError(f'{key}: неверное число объектов')
    for f in layers['visibility_100m'].getFeatures():
        if int(f['model_valid'])==0 and not f.geometry().isEmpty():raise RuntimeError('Недопустимая фиктивная геометрия сектора')
    return audits,project


def draw_maps(materials,sites,pairs,context,models,roi,manifest):
    import matplotlib
    matplotlib.use('Agg');matplotlib.rcParams['svg.fonttype']='none'
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath
    from matplotlib.lines import Line2D
    from shapely.geometry.polygon import orient
    folder=materials/'карты';folder.mkdir(parents=True,exist_ok=True)
    for pattern in ['Карта_Кожевенной.png','Карта_Кожевенной.svg','Кожевенная_границы_пространств.png','Кожевенная_границы_пространств.svg','Кожевенная_пространство_*.png','Кожевенная_пространство_*.svg']:
        for old_output in folder.glob(pattern):old_output.unlink()
    counts=status_counts(pairs);frequency=defaultdict(int)
    for fs in pairs.values():frequency[fs[0]['point_id']]+=1
    label_audit=[]
    def draw(path_stem,extent,chosen,title,detail=False,show_cameras=True):
        fig=plt.figure(figsize=(15,10.6),dpi=180,facecolor='white');ax=fig.add_axes([.04,.17,.92,.73]);ax.set_aspect('equal');ax.axis('off');ax.set_facecolor('#f7f8f8')
        xmin,ymin,xmax,ymax=extent.bounds;ax.set_xlim(xmin,xmax);ax.set_ylim(ymin,ymax)
        def fills(g,color,alpha=1,edge='none',width=.3,z=1,style='-'):
            for p in polygon_parts(g):
                if not p.intersects(extent):continue
                p=orient(p,sign=1);vertices=[];codes=[]
                for ring in [p.exterior,*p.interiors]:
                    coords=list(ring.coords);vertices.extend(coords);codes.extend([MPath.MOVETO]+[MPath.LINETO]*(len(coords)-2)+[MPath.CLOSEPOLY])
                ax.add_patch(PathPatch(MPath(vertices,codes),facecolor=color,edgecolor=edge,linewidth=width,alpha=alpha,zorder=z,linestyle=style))
        for kind,color in [('water','#d9edf4'),('green','#e0ebdc'),('buildings','#d7dbdd')]:
            for item in context[kind]:fills(item['geometry'],color,edge='#b5bec2' if kind=='buildings' else 'none',width=.3,z=1)
        for kind,color,width in [('roads','#aeb7bb',.65),('coastlines','#83b9cb',.8)]:
            for item in context[kind]:
                for g in line_parts(item['geometry']):
                    if g.intersects(extent):ax.plot(*g.xy,color=color,lw=width,zorder=2)
        for sid,g in sites.items():
            fills(g,COLORS[sid],alpha=.06,z=3)
            for p in polygon_parts(g):
                for ring in [p.exterior,*p.interiors]:ax.plot(*ring.xy,color=COLORS[sid],alpha=.8,lw=.85,ls='--',zorder=3)
        site_label_records=[]
        if not show_cameras:
            for sid,g in sites.items():
                if not g.intersects(extent):continue
                p=g.intersection(extent).representative_point()
                label=f'{TYPES[sid]} · {sid}'
                ax.annotate(label,(p.x,p.y),ha='center',va='center',fontsize=12,weight='bold',color=COLORS[sid],zorder=10,bbox={'facecolor':'white','edgecolor':COLORS[sid],'alpha':.92,'pad':3,'linewidth':.6})
                site_label_records.append({'site_id':sid,'type':TYPES[sid],'label':label})
        for fs in chosen.values():
            for f in fs:
                m=models[f['frame_id']]
                if m['geometry'] is not None:fills(m['geometry'],'#929b9f' if f['_status']=='rejected' else COLORS[f['site_id']],alpha=.16 if f['_status']=='confirmed' else .09,edge='#929b9f' if f['_status']=='rejected' else COLORS[f['site_id']],width=.5 if f['_status']=='confirmed' else .4,z=4,style='-' if f['_status']=='confirmed' else '--')
        positions={pair_id:TO_METRIC(fs[0]['longitude'],fs[0]['latitude']) for pair_id,fs in chosen.items()}
        for pair_id,fs in chosen.items():
            f=fs[0];x,y=positions[pair_id];confirmed=pair_status(fs)=='confirmed'
            for frame in fs:
                # Use true-geodetic azimuths, as in the QGIS direction layer.
                # Arrow length is a cartographic symbol, never a distance estimate.
                lon,lat,_=GEOD.fwd(frame['longitude'],frame['latitude'],frame['azimuth'],16)
                end=TO_METRIC(lon,lat)
                arrow=ax.annotate('',xy=end,xytext=(x,y),arrowprops={'arrowstyle':'-|>','lw':.95,'color':'#355a74','mutation_scale':9 if detail else 8,'shrinkA':0,'shrinkB':0},zorder=7)
                arrow.set_gid('direction_'+frame['frame_id'])
                arrow.arrow_patch.set_gid('direction_'+frame['frame_id'])
            ax.scatter([x],[y],s=25 if len(chosen)>35 else 35,color='#929b9f' if pair_status(fs)=='rejected' else COLORS[f['site_id']],edgecolor='#243e4b' if confirmed else 'white',linewidth=.9,zorder=8)
        # Work in renderer pixels, so label spacing remains stable in all zooms.
        fig.canvas.draw();renderer=fig.canvas.get_renderer();placed=[];collisions=0;labels=[]
        font=8.5 if detail else 6.5 if len(chosen)>40 else 8
        offsets=[(6,7),(6,-12),(-28,7),(-28,-12),(8,18),(-30,18),(8,-24),(-30,-24),(20,2),(-44,2),(22,17),(-46,17),(22,-22),(-46,-22),(5,30),(-30,30),(5,-36),(-30,-36)]
        for pair_id,fs in chosen.items():
            f=fs[0];pid=f['point_id'];text=pid if frequency[pid]==1 else pid+'/'+pair_id.rsplit('_',1)[-1];x,y=positions[pair_id]
            best=None
            for dx,dy in offsets:
                trial=ax.annotate(text,(x,y),xytext=(dx,dy),textcoords='offset points',fontsize=font,weight='bold',color='#233d4b',zorder=10,bbox={'facecolor':'white','edgecolor':'none','alpha':.85,'pad':.65})
                rect=trial.get_window_extent(renderer).expanded(1.04,1.1);outside=not ax.bbox.contains(rect.x0,rect.y0) or not ax.bbox.contains(rect.x1,rect.y1)
                overlap=int(sum(rect.overlaps(other) for other in placed));score=overlap+10*int(outside)
                if best is None or score<best[0]:best=(score,dx,dy,rect,overlap)
                trial.remove()
                if score==0:break
            score,dx,dy,rect,overlap=best;placed.append(rect);collisions+=int(overlap>0)
            ax.annotate(text,(x,y),xytext=(dx,dy),textcoords='offset points',fontsize=font,weight='bold',color='#233d4b',zorder=10,bbox={'facecolor':'white','edgecolor':'none','alpha':.88,'pad':.65})
            labels.append({'pair_id':pair_id,'point_id':pid,'font_size_pt':font,'label_overlap_count':overlap})
        width=xmax-xmin;scale=next((v for v in [200,100,50,20,10] if v<width*.28),10);sx=xmin+width*.05;sy=ymin+(ymax-ymin)*.045
        ax.plot([sx,sx+scale],[sy,sy],color='#36505e',lw=2,zorder=11);ax.annotate(f'{scale} м',(sx+scale/2,sy),xytext=(0,7),textcoords='offset points',ha='center',fontsize=9,color='#36505e')
        north_base=(xmax-width*.04,ymax-(ymax-ymin)*.16)
        north_lon,north_lat=TO_WGS(*north_base)
        end_lon,end_lat,_=GEOD.fwd(north_lon,north_lat,0,(ymax-ymin)*.13)
        north_end=TO_METRIC(end_lon,end_lat)
        ax.annotate('С',xy=north_end,xytext=north_base,ha='center',fontsize=10,color='#36505e',arrowprops={'arrowstyle':'-|>','color':'#36505e','lw':1.2})
        fig.text(.055,.955,title,fontsize=21,weight='bold',color='#243e4b')
        if show_cameras:
            fig.text(.055,.924,f"{len(pairs)} активных камер · {counts['active_frames']} кадров · "+status_summary(counts)+ (f' · на листе: {len(chosen)}' if detail else ''),fontsize=9 if counts['active_single_frames'] else 10,color='#60737b')
            legend=[Line2D([],[],marker='o',color='none',markerfacecolor='#228a99',markeredgecolor='#243e4b',label='Подтверждённая точка' if counts['active_single_frames'] else 'Подтверждённая пара'),Line2D([],[],marker='o',color='none',markerfacecolor='#228a99',markeredgecolor='white',label='Предложенная точка' if counts['active_single_frames'] else 'Предложенная пара'),Line2D([],[],color='#228a99',lw=.8,label='Подтверждённый сектор'),Line2D([],[],color='#228a99',ls='--',lw=.8,label='Предложенный сектор')]
            if counts['rejected_frames']:legend.append(Line2D([],[],color='#929b9f',ls='--',lw=.8,label='Отклонённый текущий ракурс'))
            fig.legend(handles=legend,ncol=4,loc='lower left',bbox_to_anchor=(.055,.105),frameon=False,fontsize=9)
            fig.text(.055,.084,'Цвета пространств: '+ '; '.join(f'{sid} — {TYPES[sid].lower()}' for sid in sorted(sites)),fontsize=9,color='#425d6b')
            fig.text(.055,.063,'Секторы: условная 2D-модель до первого здания; угол 90°, предел 100 м. Высоты и деревья не учтены.',fontsize=9,color='#425d6b')
            fig.text(.055,.044,'Глубина фото не измерена. Вода и границы не обрезают секторы. Стрелки показывают направление; длина условна.',fontsize=8.7,color='#60737b')
            fig.text(.055,.025,'Текущие ракурсы; исходные справочные позиции скрыты. Набор: '+manifest['dataset_id'],fontsize=8.3,color='#60737b')
        else:
            fig.text(.055,.924,f'{len(sites)} территории общественных пространств · исходные пользовательские границы',fontsize=10,color='#60737b')
            legend=[Line2D([],[],color=COLORS[sid],ls='--',lw=1.4,label=f'{sid} — {TYPES[sid]}') for sid in sorted(sites)]
            fig.legend(handles=legend,ncol=min(4,len(legend)),loc='lower left',bbox_to_anchor=(.055,.105),frameon=False,fontsize=10)
            fig.text(.055,.063,'Пунктиром показаны границы пространств из пользовательского слоя «Территории для апробации».',fontsize=10,color='#425d6b')
            fig.text(.055,.044,'Камеры, направления и условные секторы на этом листе скрыты.',fontsize=9,color='#60737b')
            fig.text(.055,.025,'Подложка — исходные слои OSM. Набор: '+manifest['dataset_id'],fontsize=8.3,color='#60737b')
        invalid_points=sorted({f['point_id'] for fs in chosen.values() for f in fs if not models[f['frame_id']]['model_valid']},key=point_sort)
        if invalid_points:
            fig.text(.055,.008,'Сектор не рассчитан: '+', '.join(invalid_points)+' — фактическая камера попала в исходный контур здания; координаты не подгонялись.',fontsize=8.2,color='#51616b')
        for ext in ['png','svg']:fig.savefig(folder/f'{path_stem}.{ext}',dpi=180,facecolor='white')
        plt.close(fig);label_audit.append({'file':path_stem+'.png','detail':detail,'map_kind':'cameras' if show_cameras else 'territories','site_labels':site_label_records,'camera_count':len(chosen),'direction_arrow_count':sum(len(fs) for fs in chosen.values()),'direction_arrow_symbol_length_m':16,'direction_reference':'GEOD.fwd true azimuth then EPSG:32636 projection','label_collision_count':collisions,'labels':labels})
    draw('Карта_Кожевенной',roi,pairs,'Кожевенная · камеры и условные секторы')
    draw('Кожевенная_границы_пространств',roi,{},'Кожевенная · типы и границы пространств',show_cameras=False)
    for sid in sorted(sites):
        selected={k:fs for k,fs in pairs.items() if fs[0]['site_id']==sid}
        if not selected:continue
        ps=[Point(*TO_METRIC(fs[0]['longitude'],fs[0]['latitude'])) for fs in selected.values()]
        bounds=sites[sid].bounds
        xmin=min(bounds[0],min(p.x for p in ps));xmax=max(bounds[2],max(p.x for p in ps))
        ymin=min(bounds[1],min(p.y for p in ps));ymax=max(bounds[3],max(p.y for p in ps))
        extent=box(xmin-85,ymin-85,xmax+85,ymax+85)
        draw(f'Кожевенная_пространство_{sid:02}',extent,selected,f'Кожевенная · {TYPES[sid].lower()} · пространство {sid}',True)
        # Additional close-ups are based on source coordinates, not visibility or
        # arbitrary removal of similar photographs. The full-site map stays above.
        long_axis=max(xmax-xmin,ymax-ymin)
        if len(selected)>12 or long_axis>850:
            vertical=(ymax-ymin)>=(xmax-xmin)
            ordered=sorted(selected.items(),key=lambda item:TO_METRIC(item[1][0]['longitude'],item[1][0]['latitude'])[int(vertical)])
            chunks=[ordered[i:i+10] for i in range(0,len(ordered),10)]
            for index,items in enumerate(chunks,1):
                chosen=dict(items)
                points=[Point(*TO_METRIC(fs[0]['longitude'],fs[0]['latitude'])) for fs in chosen.values()]
                detail_extent=box(min(p.x for p in points)-100,min(p.y for p in points)-100,max(p.x for p in points)+100,max(p.y for p in points)+100)
                draw(f'Кожевенная_пространство_{sid:02}_лист_{index:02}',detail_extent,chosen,f'Кожевенная · {TYPES[sid].lower()} · {sid} / лист {index}',True)
    detailed={r['pair_id'] for m in label_audit if m['detail'] for r in m['labels']}
    if detailed!=set(pairs):raise RuntimeError('Не все камеры подписаны на крупных планах: '+str(set(pairs)-detailed))
    return label_audit


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-dir',type=Path,required=True)
    local_source=Path(__file__).resolve().parent.parent/'источники'/'исходные_слои'
    parser.add_argument('--source-dir',type=Path,default=local_source,help='Локальные исходные GPKG и OSM GeoJSON; можно указать другой каталог')
    parser.add_argument('--boundary',action='append',default=[],metavar='SITE_ID=FILE',help='Явное переопределение выбранной границы, можно повторить')
    parser.add_argument('--validate-only',action='store_true',help='Проверить реестр и границы без создания карт и QGIS')
    args=parser.parse_args();project_dir=args.project_dir.resolve();materials=project_dir/'материалы_фото'
    raw_context=read_json(materials/'review_context.json')
    original,sites=source_inputs(args.source_dir,raw_context)
    boundary_notes={sid:'Исходная граница полигона; не выведена из секторов видимости' for sid in TYPES}
    boundary_sources={sid:str(args.source_dir/'Территории для апробации.gpkg') for sid in TYPES};modified=[]
    for item in args.boundary:
        try:sid_text,path_text=item.split('=',1);sid=int(sid_text)
        except ValueError:raise ValueError('--boundary должен иметь вид SITE_ID=FILE')
        if sid not in sites:raise ValueError(f'Граница {sid} не относится к текущей территории')
        if sid in modified:raise ValueError(f'Повторное переопределение границы {sid}')
        path=Path(path_text).expanduser().resolve()
        if not path.is_file():raise ValueError(f'Не найдена граница территории {sid}: {path}')
        sites[sid]=load_boundary(path,sid);boundary_sources[sid]=str(path);modified.append(sid)
        boundary_notes[sid]='Явно переданная уточнённая граница '+path.name+'; не выведена из секторов видимости'
    manifest,contexts,pairs=validate_manifest(project_dir,original);counts=status_counts(pairs)
    boundary_checks=[]
    for pair_id,fs in pairs.items():
        f=fs[0];cp=Point(*TO_METRIC(f['longitude'],f['latitude']));sid=f['site_id'];inside=sites[sid].covers(cp)
        boundary_checks.append({'point_id':f['point_id'],'pair_id':pair_id,'site_id':sid,'inside_declared_territory':inside,'outside_distance_m':round(cp.distance(sites[sid]),3),'longitude':f['longitude'],'latitude':f['latitude']})
    boundary_warnings=[dict(item,warning='camera_outside_declared_territory',action='Сохранены реальные координаты камеры и согласованная граница; камера не сдвигалась, территория не расширялась.') for item in boundary_checks if not item['inside_declared_territory']]
    preview={'dataset_id':manifest['dataset_id'],'source_point_count':len(original),'context_point_count':len(contexts),'active_camera_count':len(pairs),'active_frame_count':counts['active_frames'],'excluded_frame_count':len(manifest['_excluded_frame_ids']),'boundary_overrides':modified,**counts}
    if args.validate_only:print(json.dumps(preview,ensure_ascii=False,indent=2));return
    cps=[Point(*TO_METRIC(fs[0]['longitude'],fs[0]['latitude'])) for fs in pairs.values()]
    xmin=min([g.bounds[0] for g in sites.values()]+[p.x for p in cps]);xmax=max([g.bounds[2] for g in sites.values()]+[p.x for p in cps]);ymin=min([g.bounds[1] for g in sites.values()]+[p.y for p in cps]);ymax=max([g.bounds[3] for g in sites.values()]+[p.y for p in cps]);roi=box(xmin-120,ymin-120,xmax+120,ymax+120)
    context=load_context(args.source_dir,roi);model=Visibility(context['buildings']);models={f['frame_id']:model.frame(f) for fs in pairs.values() for f in fs}
    audits,project=build_qgis(materials,original,sites,pairs,contexts,context,models,manifest,roi,boundary_notes)
    try:
        maps=draw_maps(materials,sites,pairs,context,models,roi,manifest)
        invalid=[a for a in audits if not a['model_valid']]
        unavailable=[pid for pid,p in contexts.items() if p.get('camera_unavailable') and not any(fs[0]['point_id']==pid for fs in pairs.values())]
        excluded=[pid for pid,p in contexts.items() if manifest['_decisions'].get(pid,{}).get('status',p.get('default_status'))=='excluded']
        audit={**preview,'manifest_sha256':hashlib.sha256((materials/'photo_manifest.json').read_bytes()).hexdigest(),'context_sha256':hashlib.sha256((materials/'review_context.json').read_bytes()).hexdigest(),'sector_record_count':len(audits),'valid_sector_count':len(audits)-len(invalid),'camera_unavailable_points':unavailable,'excluded_points':excluded,'excluded_frame_ids':manifest['_excluded_frame_ids'],'invalid_sectors':invalid,'site_ids':sorted(sites),'boundary_sources':boundary_sources,'boundaries_modified':modified,'camera_boundary_checks':boundary_checks,'camera_boundary_warnings':boundary_warnings,'crs':CRS,'azimuth_reference':'true north clockwise','base_cap_m':CAP,'hfov_deg':90,'ray_step_deg':RAY_STEP,'clip_to_water':False,'clip_to_territories':False,'status':'mixed_review_state' if counts['confirmed_points'] and counts['pending_points'] else 'confirmed' if counts['confirmed_points'] else 'pending','model_note':MODEL_NOTE,'context_counts':{k:len(v) for k,v in context.items()},'active_gpkg_excludes_rejected_frames':manifest.get('review_mode')!='per_photo','review_mode':manifest.get('review_mode','per_pair'),'original_reference_points_hidden':True,'photo_paths_relative':True,'svg_text_editable':True,'frames':audits,'maps':maps}
        (materials/'QGIS'/'spatial_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
        (materials/'QGIS'/'Как_открыть.txt').write_text(f"Откройте Кожевенная_точки_для_проверки.qgz в QGIS. Все 12 слоёв сохранены в соседнем GPKG. Для переноса сохраняйте структуру папок проекта и photos.\n\n{MODEL_NOTE}\n\nАктивных камер: {len(pairs)}; кадров: {len(audits)}. {status_summary(counts)}. Точный статус и selected хранятся для каждого кадра. Сплошные границы секторов обозначают подтверждённые кадры; пунктир — предложения.\n\nИсходные позиции ({len(original)}) и линии смещения — отдельные скрытые справочные слои. Новые камеры двора и набережной не получают фиктивных исходных точек. В режиме per_photo текущие отклонённые кадры показаны серым, selected=0; архивные и неактивные кадры отсутствуют.\n\nПри model_valid=0 камера попала внутрь здания или модель пуста: геометрия сектора отсутствует, причина указана в invalid_reason.\n\nФото и панорамы открываются действиями слоя камер; пути к фото относительные. PNG и SVG лежат в соседней папке карты. Каждый ID подписан на общем и/или крупном плане; текст SVG остаётся редактируемым.\n",encoding='utf-8')
        print(json.dumps(preview|{'valid_sector_count':len(audits)-len(invalid),'map_count':len(maps)},ensure_ascii=False,indent=2))
        print('Written:',materials/'QGIS'/'Кожевенная_точки_для_проверки.qgz')
    finally:project.clear()


if __name__=='__main__':main()


