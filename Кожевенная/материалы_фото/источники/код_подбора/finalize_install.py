"""Verify and install a new, pending photo-review territory without modifying existing datasets."""
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
import argparse, hashlib, json, shutil, sqlite3, zipfile
from PIL import Image

ROOT=Path(__file__).resolve().parent
STAGE=ROOT/'staging/Кожевенная'
PARENT=Path('/Users/mariak/Desktop/Для НИР-3/НИР3_тест')
TARGET=PARENT/'Кожевенная'
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')

def protected():
    contract=read(ROOT/'source_contract.json')
    for path,h in {**contract['source_files'],**contract['protected_files']}.items():
        assert sha(Path(path))==h,'Protected input changed: '+path
    for name,record in contract['protected_datasets'].items():
        base=Path(record['folder'])
        assert sha(base/'материалы_фото/photo_manifest.json')==record['manifest_sha256'],name+' manifest changed'
        assert sha(base/'материалы_фото/review_context.json')==record['context_sha256'],name+' context changed'
        assert {p.name:sha(p) for p in (base/'photos').iterdir() if p.is_file()}==record['photos'],name+' photos changed'

def verify(project):
    mat=project/'материалы_фото'
    manifest=read(mat/'photo_manifest.json');contexts=read(mat/'review_context.json')
    frames=manifest['frames'];points=contexts['points']
    assert len(points)==26 and len(frames)==52
    assert len({f['panorama_id'] for f in frames})==26
    assert all(f['review_status']=='pending' and f['selected_for_analysis'] is False for f in frames)
    assert all(p['status']=='pending' for p in manifest['point_decisions'])
    assert len([p for p in points if p.get('source_fid') is not None])==22
    assert len([p for p in points if p.get('source_fid') is None])==4
    actual={p.name:sha(p) for p in (project/'photos').iterdir() if p.is_file()}
    assert actual=={f['file']:f['sha256'] for f in frames}
    assert len(list((project/'photos').iterdir()))==52,'photos must contain only active JPG'
    for f in frames:
        with Image.open(project/'photos'/f['file']) as im:
            assert im.size==(1280,720) and im.format=='JPEG'
        assert f['hfov']==90 and f['pitch']==0
        raw=read(mat/f['source_metadata_file'])['data']['Data']
        assert raw['panoramaId']==f['panorama_id']
        assert raw['Point']['coordinates'][:2]==[f['longitude'],f['latitude']]
    visual=read(mat/'источники/проверка_ракурсов/qa_review.json')
    assert not visual['missing_reviews'] and not visual['unresolved_reviews']
    for f in frames:
        assert visual['point_reviews'][f['point_id']]['reviewed_photo_sha256'][str(f['photo_number'])]==f['sha256']
    html=mat/'Кожевенная_фото_для_одобрения.html'
    smoke=read(mat/'gallery_smoke_audit.json')
    assert smoke['html_sha256']==sha(html) and smoke['dom_event_checks_passed']
    spatial=read(mat/'QGIS/actual_spatial_qa.json')
    assert spatial['passed'] and spatial['qgis_project_reopened']
    assert spatial['visual_maps_reviewed']
    assert spatial['valid_sector_count'] + spatial['invalid_sector_count']==len(frames)
    gpkg=mat/'QGIS/Кожевенная_точки_для_проверки.gpkg'
    with sqlite3.connect('file:'+str(gpkg)+'?mode=ro',uri=True) as db:
        assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
        assert db.execute('select count(*) from proposed_cameras').fetchone()[0]==26
        assert db.execute('select count(*) from photo_frames').fetchone()[0]==52
        assert db.execute('select count(*) from photo_frames where selected!=0 or status!="pending"').fetchone()[0]==0
        for photo, in db.execute('select photo from photo_frames'):
            assert (gpkg.parent/photo).resolve().is_file()
    return manifest,contexts

def prepare():
    manifest,context=verify(STAGE)
    mat=STAGE/'материалы_фото'
    ready=read(mat/'Готовность_Кожевенная.json')
    spatial=read(mat/'QGIS/actual_spatial_qa.json')
    ready.update(ready_for_review=True,ready_for_full_analysis=False,readiness_scope='photo_materials_only',
        original_points=22,added_courtyard_points=4,active_cameras=26,active_pairs=26,frames=52,
        pending_pairs=26,confirmed_pairs=0,selected_frames=0,all_active_pairs_visually_reviewed=True,
        gallery_smoke_passed=True,original_gis_files_unchanged=True,notebook_unchanged=True,
        valid_visibility_sectors=spatial['valid_sector_count'],
        invalid_visibility_sectors=spatial['invalid_sectors'],
        photo_dates=dict(Counter(f['pano_date_month'] for f in manifest['frames'])),
        current_gallery='Кожевенная_фото_для_одобрения.html',
        remaining_checks=['Пользователю подтвердить фотографии или оставить замечания в HTML и скачать JSON решений.'],
        note='Все52кадра предлагаются на одобрение. Секторы на карте — условная2Dмодель по зданиям с пределом100м, не измеренная глубина фото; деревья не моделировались.')
    dump(mat/'Готовность_Кожевенная.json',ready)
    code=mat/'источники/код_подбора';code.mkdir(parents=True,exist_ok=True)
    for name in ['fetch_metadata.py','fetch_candidates.py','resume_acquisition.py','build_selection.py','update_plans.py','render_pairs.py','assemble.py','merge_qa.py','finalize_install.py']:
        shutil.copy2(ROOT/name,code/name)
    shutil.copy2(ROOT/'tools/render_projector.py',code/'render_projector.py')
    (code/'О_коде.txt').write_text('Журнал первичного подбора и фотографической проекции. Эти скрипты используют структуру рабочего каталога '+str(ROOT)+' с network, geometry, tools, staging и кэшем исходных тайлов. Это не автономная папка запуска. Переносимые скрипты актуальной HTML и применения решений лежат в материалы_фото; переносимая сборка карты — в материалы_фото/код_подготовки. В комплекте сохранены реальные JPG, источники метаданных, ссылки, параметры проекции, азимуты и SHA256; большой рабочий кэш фототайлов не дублируется в архиве.\n')
    shutil.copy2(ROOT/'tools_spatial/verify_spatial.py',mat/'код_подготовки/verify_spatial.py')
    for name in ['selected_assignments.json','heading_overrides.json','source_contract.json','camera_selection_changes.json','additional_targets.json']:
        if (ROOT/name).exists():shutil.copy2(ROOT/name,code/name)
    (STAGE/'НАЧАТЬ_ЗДЕСЬ.txt').write_text('''Кожевенная — фотографии для одобрения

Открой материалы_фото/Кожевенная_фото_для_одобрения.html.
26точек, по2кадра:52фотографии. K01–K22 соответствуют исходным FID1–22. K23–K26 — предложенные точки двора Кожевенная линия25 / Косая линия24 внутри уже существующей пользовательской границы18.

Все новые кадры pending, выбранных для расчёта0. Подтверждай фото по отдельности или кнопкой пары, оставляй комментарии. В расчёт попадает полностью подтверждённая пара. Скачай Решения_Кожевенная.json и передай его для внесения исправлений. При необходимости единственного кадра опиши исключение в комментарии.

В photos лежат только52актуальныхJPG. Все JSON, CSV,HTML, карты иGIS — в материалы_фото, предыдущие ракурсы и камеры — в «архив фотос». Не перемещай служебные файлы в photos.

В карточках различаются исходная/предложенная позиция и реальная камера, указан сдвиг, месяц съёмки, направления и ссылка на Яндекс Панорамы. В саду несколько камер заменены соседними внутренними позициями; у метро заменены перекрытые транспортом и автомобильные ракурсы. Замены являются предложениями, подтверждения не переносились с других территорий.

Пара направлений следует проходу. На поворотах это могут быть разные ветви маршрута, поэтому угол не всегда180°. Снимки1280×720, горизонтальный угол90°, наклон0°. Это перспективные виды исходных фотографических панорам без ретуши и сгенерированных участков. Даты различаются; смотри месяц в карточке.

Карты PNG/SVG — материалы_фото/карты. ПроектQGIS иGeoPackage — материалы_фото/QGIS. Исходные22позиции сохранены отдельно от реальных26камер. Пользовательские границы15–18 сохранены. Красные линии смещений скрыты. ТекстSVG редактируемый.

Секторы показывают условную видимость в плоскости до первого здания при угле 90° и пределе 100 м. Модель учитывает контуры зданий. Для двух кадров K17 сектор отсутствует: координаты камеры попадают внутрь контура здания OSM, а на снимках виден открытый проход. Фотографии K17 доступны для одобрения.

Для проверки решений: python3 материалы_фото/apply_kozhevennaya_review.py --project-dir . --decisions /полный/путь/Решения_Кожевенная.json --dry-run. После проверки отчёта повторить без --dry-run и пересобрать HTML/карты по инструкциям рядом с кодом. Запуск метода и изменение ноутбука этим комплектом не выполнялись.
''')
    for folder in STAGE.rglob('__pycache__'):shutil.rmtree(folder)
    return manifest

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--install',action='store_true');args=parser.parse_args()
    protected();manifest=prepare()
    if not args.install:
        print('PREPARED',manifest['dataset_id']);return
    assert not TARGET.exists(),'New territory target already exists; no overwrite performed'
    temp=PARENT/('Кожевенная_подготовленная_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    shutil.copytree(STAGE,temp,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store','*-wal','*-shm','*.zip'))
    verify(temp);protected();temp.rename(TARGET)
    verify(TARGET);protected()
    bundle=TARGET/'материалы_фото/Кожевенная_для_одобрения.zip'
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for path in sorted(TARGET.rglob('*')):
            rel=path.relative_to(TARGET)
            if not path.is_file() or path==bundle or 'архив фотос' in rel.parts or '__pycache__' in rel.parts:continue
            if path.name=='.DS_Store' or path.name.endswith(('-wal','-shm')):continue
            archive.write(path,Path('Кожевенная')/rel)
    with zipfile.ZipFile(bundle) as archive:
        assert archive.testzip() is None
        assert len([n for n in archive.namelist() if n.startswith('Кожевенная/photos/')])==52
    report=dict(installed=True,dataset_id=manifest['dataset_id'],project=str(TARGET),gallery=str(TARGET/'материалы_фото/Кожевенная_фото_для_одобрения.html'),
        original_points=22,added_courtyard_points=4,cameras=26,pairs=26,frames=52,confirmed_pairs=0,selected_frames=0,
        all_installed_photo_sha256_verified=True,ready_for_review=True,ready_for_full_analysis=False,
        other_territories_notebook_and_source_layers_unchanged=True,zip=str(bundle),zip_sha256=sha(bundle))
    dump(TARGET/'материалы_фото/Установка_проверка.json',report);dump(ROOT/'installation_result.json',report)
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
