"""Assemble the Kozhevennaya-territory review dataset from real source photographs."""
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter,defaultdict
from urllib.parse import urlencode
import hashlib,json,shutil,csv
ROOT=Path(__file__).resolve().parent
PROJECT=ROOT/'staging/Кожевенная'
MAT=PROJECT/'материалы_фото';SOURCES=MAT/'источники'
BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n')
def csv_write(path,rows,fields):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fields,delimiter=';',extrasaction='ignore');w.writeheader();w.writerows(rows)
def main():
    point_plan=read(ROOT/'geometry/point_plan.json');points=point_plan['points']
    matches={r['point_id']:r for r in read(ROOT/'matches_selected.json')}
    assert len(matches)==26,'Complete all original-coordinate queries before final assembly'
    plans={r['point_id']:r for r in read(ROOT/'plans.json')}
    rendered={r['point_id']:r for r in read(ROOT/'rendered.json')}
    qa=read(ROOT/'qa_review.json');reviews=qa['point_reviews']
    MAT.mkdir(parents=True,exist_ok=True)
    original_sources=SOURCES/'исходные_слои';original_sources.mkdir(parents=True,exist_ok=True)
    for name in ['Точки съемки_Кожевенная.gpkg','Территории для апробации.gpkg',
                 'vasileostrovsky_buildings.geojson','vasileostrovsky_roads.geojson','vasileostrovsky_green.geojson','vasileostrovsky_water.geojson']:
        shutil.copy2(BASE/name,original_sources/name)
    for name in ['build_gallery.py','apply_kozhevennaya_review.py','smoke_review.py','README.md','photo_selection.py']:
        shutil.copy2(ROOT/'tools'/name,MAT/name)
    code=MAT/'код_подготовки';code.mkdir(exist_ok=True)
    shutil.copy2(ROOT/'tools_spatial/build_spatial.py',code/'build_spatial.py')
    shutil.copy2(ROOT/'tools_spatial/Как_пересобрать_карту.txt',code/'Как_пересобрать_карту.txt')
    shutil.copytree(ROOT/'geometry',SOURCES/'пространственная_подготовка',dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store'))
    (SOURCES/'панорамы').mkdir(exist_ok=True)
    (SOURCES/'проверка_ракурсов').mkdir(exist_ok=True)
    frames=[];contexts=[];decisions=[];camera_groups=defaultdict(list)
    for p in points:
        pid=p['point_id'];m=matches[pid];pair_id=pid+'_R1' if pid in rendered else None
        context={k:p[k] for k in ['point_id','source_fid','site_id','space','function','original_longitude','original_latitude']}
        context.update(point_origin=p.get('source','user_point_layer'),position_name=p.get('position_name'),default_status='pending',previous_status='',previous_comment='',available_pair_ids=[pair_id] if pair_id else [],default_pair_id=pair_id,camera_unavailable=not bool(pair_id))
        if pair_id:
            plan=plans[pid];r=rendered[pid];review=reviews[pid]
            assert r['panorama_id']==plan['panorama_id'] and r['headings']==plan['headings']
            assert review.get('needs_rerender') is False,pid
            assert not any(review.get(k) for k in ('needs_position_replacement','needs_new_camera','needs_technical_replacement')),pid+' unresolved camera/technical replacement'
            assert review['reviewed_photo_sha256']=={str(f['photo_number']):f['sha256'] for f in r['photos']},pid+' QA is not current'
            notes=[review.get('point_review_warning','')]
            # Final photos supersede the preliminary directions. Keep those flags in the source plans.
            notes=[str(n) for n in notes if n]
            if not plan['inside_source_boundary']:notes.append(f"Камера находится в {plan['outside_boundary_distance_m']:.2f} м за границей пространства.")
            warning=' '.join(dict.fromkeys(notes))
            context.update(latitude=plan['latitude'],longitude=plan['longitude'],shift_m=plan['shift_m'],quality_warning=warning,reason=plan['reason'])
            raw=read(ROOT/plan['metadata_file']);data=raw['data']['Data']
            assert data['panoramaId']==plan['panorama_id']
            assert data['Point']['coordinates'][:2]==[plan['longitude'],plan['latitude']]
            metadata_rel='источники/панорамы/'+plan['panorama_id']+'.json'
            dump(MAT/metadata_rel,raw)
            camera_groups[plan['panorama_id']].append(pid)
            for photo in r['photos']:
                image=PROJECT/'photos'/photo['file'];assert sha(image)==photo['sha256']
                source_url='https://yandex.com/maps/2/saint-petersburg/?'+urlencode({'l':'stv,sta','ll':f"{plan['longitude']:.12f},{plan['latitude']:.12f}",'z':19,'panorama[point]':f"{plan['longitude']:.12f},{plan['latitude']:.12f}",'panorama[id]':plan['panorama_id'],'panorama[full]':'true','panorama[direction]':f"{photo['azimuth']:.6f},0",'panorama[span]':'90,58.715507'})
                frames.append(dict(photo,frame_id=f"{pair_id}_{photo['photo_number']}",pair_id=pair_id,point_id=pid,
                    latitude=plan['latitude'],longitude=plan['longitude'],original_latitude=p['original_latitude'],original_longitude=p['original_longitude'],shift_m=plan['shift_m'],
                    territory='Кожевенная',point_origin=p.get('source','user_point_layer'),source_fid=p['source_fid'],site_id=p['site_id'],space=p['space'],function=p['function'],
                    panorama_id=plan['panorama_id'],pano_date_month=plan['pano_date_month'],source_url=source_url,
                    review_status='pending',selected_for_analysis=False,user_comment='',kind='proposal',role='candidate',reason=plan['reason'],quality_warning=warning,
                    source_attribution='Яндекс Панорамы',source_metadata_file=metadata_rel,
                    projection_method='Rectilinear perspective from original photographic panorama tiles; bilinear resampling; no retouching or generated pixels'))
            shutil.copy2(ROOT/'qa'/f'{pid}.jpg',SOURCES/'проверка_ракурсов'/f'{pid}.jpg')
        else:
            context.update(reason='По исходной точке подходящая панорама не получена. Активной фотопары нет; необходима отдельная замена или исключение.',quality_warning='Камера для этой исходной точки требует уточнения.')
        contexts.append(context);decisions.append(dict(point_id=pid,selected_pair_id=pair_id,status='pending',comment=''))
    duplicate={p:ids for p,ids in camera_groups.items() if len(ids)>1}
    assert not duplicate,'Resolve duplicate physical cameras before delivering a distinct-camera dataset: '+str(duplicate)
    expected={f['file'] for f in frames};actual={p.name for p in (PROJECT/'photos').iterdir()}
    assert actual==expected,'Only current full-resolution JPGs may be kept in photos'
    fingerprint=hashlib.sha256(json.dumps(frames,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    dataset='kozhevennaya_v1_'+fingerprint[:16]
    manifest={'schema_version':2,'review_mode':'per_photo','review_scope':'photos_only','dataset_id':dataset,'prepared_at_utc':datetime.now(timezone.utc).isoformat(),'source_points_file':'источники/исходные_слои/Точки съемки_Кожевенная.gpkg','source_points_sha256':sha(BASE/'Точки съемки_Кожевенная.gpkg'),'frames':frames,'point_decisions':decisions}
    dump(MAT/'photo_manifest.json',manifest);dump(MAT/'review_context.json',dict(dataset_id=dataset,points=contexts))
    csv_write(MAT/'Точки_Кожевенная.csv',contexts,['point_id','source_fid','site_id','function','space','default_status','original_longitude','original_latitude','longitude','latitude','shift_m','reason','quality_warning'])
    csv_write(MAT/'Фотографии_Кожевенная.csv',frames,['frame_id','pair_id','point_id','photo_number','file','longitude','latitude','original_longitude','original_latitude','shift_m','azimuth','hfov','pano_date_month','site_id','space','function','review_status','selected_for_analysis','source_url','sha256','quality_warning'])
    dump(SOURCES/'проверка_ракурсов/qa_review.json',qa)
    dump(SOURCES/'matches_selected.json',list(matches.values()));dump(SOURCES/'plans.json',list(plans.values()))
    shutil.copy2(ROOT/'matches_initial.json',SOURCES/'matches_initial.json')
    for name in ['matches_selected.json','camera_selection_changes.json','park_targets_to_fetch.json','park_alternative_query_targets.json','candidate_metadata_index.json','H30_targets_to_fetch.json']:
        if (ROOT/name).exists():shutil.copy2(ROOT/name,SOURCES/name)
    shutil.copytree(ROOT/'network/metadata',SOURCES/'проверка_подбора/метаданные_кандидатов',dirs_exist_ok=True)
    dump(MAT/'Готовность_Кожевенная.json',dict(dataset_id=dataset,original_points=22,added_courtyard_points=4,spaces=point_plan['spaces'],
        active_cameras=len(camera_groups),active_pairs=len(frames)//2,frames=len(frames),confirmed_pairs=0,pending_pairs=len(frames)//2,selected_frames=0,
        all_source_photos_sha256_verified=True,all_active_pairs_visually_reviewed=True,camera_duplicates=duplicate,
        photo_dates=dict(Counter(f['pano_date_month'] for f in frames)),
        ready_for_review=False,ready_for_full_analysis=False,readiness_scope='photo_materials_only',
        note='Новая территория: все пары предлагаются на подтверждение. Геометрические секторы — только2Dздания,90°,100м; деревья/реальная глубина фото не измерены.'))
    print(json.dumps(dict(dataset_id=dataset,contexts=len(contexts),pairs=len(frames)//2,frames=len(frames),unique_cameras=len(camera_groups)),ensure_ascii=False))
if __name__=='__main__':main()
