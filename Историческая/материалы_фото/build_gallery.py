"""Build the offline historical-territory photo review; no models, retouching or automatic approval.

Usage: python3 build_gallery.py /path/to/project
Input: project/photos/*.jpg; project/материалы_фото/{photo_manifest,review_context}.json
Output: project/материалы_фото/Историческая_подтверждённые_фото.html and gallery_build_audit.json
Only active manifest members are read. Prior confirmed/excluded decisions are preserved.
New pairs start pending; historical comments are shown separately from new comments.
"""
from __future__ import annotations

import argparse
import base64
from collections import defaultdict
import hashlib
import io
import json
import math
from pathlib import Path
import re
from urllib.parse import quote, urlparse

from PIL import Image, ImageOps

POINT_ID_PATTERN = r'[A-Z][0-9]{2,}'
PHOTO_SIZE = (1280, 720)
METHOD_HFOV = 90.0
METHOD_PITCH = 0.0

POINT_STATUSES = {'pending', 'confirmed', 'replace_point', 'change_direction', 'excluded'}
OUTPUT_NAME = 'Историческая_подтверждённые_фото.html'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def manifest_fingerprint(manifest, context):
    """The exact same binding is used by HTML, import and application."""
    canonical = json.dumps({'manifest': manifest, 'context': context}, ensure_ascii=False,
                           sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def number(value, field, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{label}: требуется конечное число {field}')
    return value


def point_order(point_id):
    """Order identifiers numerically while keeping the territory prefix visible."""
    if not isinstance(point_id, str) or not re.fullmatch(POINT_ID_PATTERN, point_id):
        raise ValueError(f'Неверный point_id: {point_id}')
    return int(point_id[1:]), point_id


def validated_point_exceptions(manifest, point_ids):
    """A missing reverse view is valid only as an explicit user-approved exception."""
    raw = manifest.get('point_exceptions', {})
    if not isinstance(raw, dict):
        raise ValueError('point_exceptions должен быть объектом')
    out = {}
    for pid, item in raw.items():
        if pid not in point_ids or not isinstance(item, dict):
            raise ValueError(f'{pid}: неизвестная точка исключения')
        if item.get('allowed_photo_numbers') != [1] or any(type(n) is not int for n in item['allowed_photo_numbers']):
            raise ValueError(f'{pid}: разрешено только явное исключение allowed_photo_numbers=[1]')
        authorization = item.get('authorization')
        if not isinstance(item.get('reason'), str) or not item['reason'].strip():
            raise ValueError(f'{pid}: исключение требует непустого reason')
        if not isinstance(authorization, dict) or authorization.get('origin') != 'explicit_user_review':
            raise ValueError(f'{pid}: одиночный кадр требует explicit_user_review')
        out[pid] = item
    return out


def validate_inputs(manifest, context, photos_dir):
    """Validate dynamic points, one active pair per point and every source hash."""
    if not isinstance(manifest, dict) or manifest.get('schema_version') != 2:
        raise ValueError('photo_manifest.json: требуется schema_version=2')
    if not isinstance(manifest.get('dataset_id'), str) or not manifest['dataset_id'].strip():
        raise ValueError('photo_manifest.json: отсутствует dataset_id')
    if not isinstance(context, dict) or context.get('dataset_id') != manifest['dataset_id']:
        raise ValueError('review_context.json: dataset_id не совпадает с реестром')
    frames, points = manifest.get('frames'), context.get('points')
    if not isinstance(frames, list):
        raise ValueError('Реестр должен содержать список кадров')
    if not isinstance(points, list) or not points:
        raise ValueError('В контексте нужен непустой список точек')
    point_map = {}
    for p in points:
        if not isinstance(p, dict):
            raise ValueError('Точка контекста должна быть объектом')
        pid = p.get('point_id')
        if not isinstance(pid, str) or not re.fullmatch(POINT_ID_PATTERN, pid) or pid in point_map:
            raise ValueError(f'Неверный или повторный point_id: {pid}')
        point_map[pid] = p
    exceptions = validated_point_exceptions(manifest, set(point_map))
    current_decisions = {}
    raw_decisions = manifest.get('point_decisions', [])
    if not isinstance(raw_decisions, list):
        raise ValueError('point_decisions должен быть списком')
    for decision in raw_decisions:
        if not isinstance(decision, dict):
            raise ValueError('Решение manifest.point_decisions должно быть объектом')
        pid = decision.get('point_id')
        if pid not in point_map or pid in current_decisions:
            raise ValueError(f'{pid}: неизвестная или повторная точка в point_decisions')
        if decision.get('status') not in POINT_STATUSES or not isinstance(decision.get('comment'), str):
            raise ValueError(f'{pid}: неверный статус или комментарий в point_decisions')
        current_decisions[pid] = decision
    if current_decisions and set(current_decisions) != set(point_map):
        raise ValueError('point_decisions должен содержать все точки текущего контекста')
    pairs, ids, files = defaultdict(list), set(), set()
    base = Path(photos_dir).resolve()
    if not base.is_dir():
        raise ValueError('Отсутствует папка photos')
    for f in frames:
        if not isinstance(f, dict):
            raise ValueError('Кадр должен быть объектом')
        fid, pid, pair_id = f.get('frame_id'), f.get('point_id'), f.get('pair_id')
        if not isinstance(fid, str) or not fid.strip() or fid in ids:
            raise ValueError(f'Пустой или повторный frame_id: {fid}')
        ids.add(fid)
        if pid not in point_map or not isinstance(pair_id, str) or not pair_id.strip():
            raise ValueError(f'{fid}: неизвестная точка или пустой pair_id')
        if point_map[pid].get('camera_unavailable') is True:
            raise ValueError(f'{fid}: для camera_unavailable нельзя добавлять активные кадры')
        if type(f.get('photo_number')) is not int or f['photo_number'] not in (1, 2):
            raise ValueError(f'{fid}: photo_number должен быть 1 или 2')
        name = f.get('file')
        if (not isinstance(name, str) or not name or Path(name).name != name
                or '/' in name or '\\' in name or Path(name).suffix.lower() not in {'.jpg', '.jpeg'} or name in files):
            raise ValueError(f'{fid}: требуется уникальный JPG basename в поле file')
        files.add(name)
        path = (base / name).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise ValueError(f'{fid}: нет исходного JPG внутри photos: {name}')
        digest = f.get('sha256', '')
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError(f'{fid}: отсутствует SHA-256 исходного JPG')
        if sha256(path) != digest:
            raise ValueError(f'{fid}: SHA-256 JPG не совпадает с реестром')
        with Image.open(path) as original:
            if original.size != PHOTO_SIZE:
                raise ValueError(f'{fid}: нужен полный кадр {PHOTO_SIZE[0]}×{PHOTO_SIZE[1]}')
        if f.get('width') != PHOTO_SIZE[0] or f.get('height') != PHOTO_SIZE[1]:
            raise ValueError(f'{fid}: width/height в реестре не совпадают с форматом кадра')
        lat, lon = number(f.get('latitude'), 'latitude', fid), number(f.get('longitude'), 'longitude', fid)
        az, hfov = number(f.get('azimuth'), 'azimuth', fid), number(f.get('hfov'), 'hfov', fid)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 <= az < 360 and 0 < hfov < 180):
            raise ValueError(f'{fid}: неверные координаты, азимут или угол кадра')
        pitch = number(f.get('pitch'), 'pitch', fid)
        if not math.isclose(hfov, METHOD_HFOV, abs_tol=1e-7) or not math.isclose(pitch, METHOD_PITCH, abs_tol=1e-7):
            raise ValueError(f'{fid}: для этой апробации нужны угол 90° и наклон 0°')
        for field in ('original_latitude', 'original_longitude', 'shift_m'):
            if f.get(field) is not None:
                value = number(f[field], field, fid)
                if field == 'shift_m' and value < 0:
                    raise ValueError(f'{fid}: shift_m не может быть отрицательным')
        for field in ('space', 'function', 'territory', 'panorama_id'):
            if not isinstance(f.get(field), str) or not f[field].strip():
                raise ValueError(f'{fid}: отсутствует {field}')
        if f.get('site_id') is None or isinstance(f.get('site_id'), (dict, list, bool)):
            raise ValueError(f'{fid}: отсутствует site_id')
        if str(point_map[pid].get('site_id')) != str(f['site_id']):
            raise ValueError(f'{fid}: site_id не совпадает с контекстом точки')
        parsed = urlparse(f.get('source_url', ''))
        if parsed.scheme not in ('https', 'http') or not parsed.netloc:
            raise ValueError(f'{fid}: нужна ссылка source_url на источник')
        date = f.get('pano_date_month', '')
        if date and (not isinstance(date, str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', date)):
            raise ValueError(f'{fid}: pano_date_month должен иметь вид YYYY-MM или быть пустым')
        pairs[pair_id].append(f)
    actual_photos = {p.name for p in base.iterdir() if p.is_file() and p.suffix.lower() in {'.jpg', '.jpeg', '.png'}}
    if actual_photos != files:
        raise ValueError('photos содержит неактивные или отсутствующие изображения: ' + ', '.join(sorted(actual_photos ^ files)))
    by_point = defaultdict(list)
    for pair_id, pair in pairs.items():
        a = pair[0]
        expected_numbers = exceptions.get(a['point_id'], {}).get('allowed_photo_numbers', [1, 2])
        if len(pair) != len(expected_numbers) or sorted(f['photo_number'] for f in pair) != expected_numbers:
            raise ValueError(f'{pair_id}: требуется точный набор кадров {expected_numbers}; одиночный кадр разрешён только явным исключением')
        for field in ('point_id', 'latitude', 'longitude', 'panorama_id', 'site_id', 'space', 'function', 'pano_date_month'):
            if any(a.get(field) != b.get(field) for b in pair[1:]):
                raise ValueError(f'{pair_id}: у кадров различается {field}')
        by_point[a['point_id']].append(pair_id)
    if any(len(v) != 1 for v in by_point.values()):
        raise ValueError('Для каждой точки разрешена только одна активная пара')
    normalized_points = []
    for pid in sorted(point_map, key=point_order):
        p = point_map[pid]
        active = by_point.get(pid, [])
        if p.get('available_pair_ids') != active:
            raise ValueError(f'{pid}: available_pair_ids не соответствует активной паре в реестре')
        expected_pair = active[0] if active else None
        if p.get('default_pair_id') != expected_pair:
            raise ValueError(f'{pid}: default_pair_id не соответствует активной паре')
        decision = current_decisions.get(pid)
        status = decision['status'] if decision else p.get('default_status', 'pending')
        selected_pair = decision.get('selected_pair_id') if decision else expected_pair
        if selected_pair is not None and (not isinstance(selected_pair, str) or selected_pair not in active):
            raise ValueError(f'{pid}: неизвестная пара в point_decisions')
        if (status not in POINT_STATUSES or (not active and status in {'confirmed', 'change_direction'})
                or (status == 'confirmed' and selected_pair is None)):
            raise ValueError(f'{pid}: неверный default_status или выбранная пара')
        for field in ('previous_status', 'previous_comment'):
            if not isinstance(p.get(field, ''), str):
                raise ValueError(f'{pid}: {field} должен быть строкой')
        if p.get('previous_status', '') not in POINT_STATUSES | {'', 'unreviewed'}:
            raise ValueError(f'{pid}: неизвестный previous_status')
        if not active:
            lat = number(p.get('original_latitude'), 'original_latitude', pid)
            lon = number(p.get('original_longitude'), 'original_longitude', pid)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError(f'{pid}: неверные исходные координаты')
            if not str(p.get('reason', '')).strip():
                raise ValueError(f'{pid}: нужно объяснение отсутствия активной фотопары')
            for field in ('space', 'function'):
                if not isinstance(p.get(field), str) or not p[field].strip():
                    raise ValueError(f'{pid}: отсутствует {field} в контексте точки без кадров')
            if p.get('site_id') is None or isinstance(p.get('site_id'), (dict, list, bool)):
                raise ValueError(f'{pid}: отсутствует site_id')
            if p.get('nearest_panorama_url'):
                nearest = urlparse(p['nearest_panorama_url'])
                if nearest.scheme not in ('https', 'http') or not nearest.netloc:
                    raise ValueError(f'{pid}: неверная ссылка nearest_panorama_url')
            if p.get('nearest_camera_shift_m') is not None and number(p['nearest_camera_shift_m'], 'nearest_camera_shift_m', pid) < 0:
                raise ValueError(f'{pid}: отрицательное смещение ближайшей камеры')
        else:
            f = pairs[expected_pair][0]
            # Context may rename a territory while confirmed frame metadata stays intact.
            for field in ('function',):
                if p.get(field) != f[field]:
                    raise ValueError(f'{pid}: {field} не совпадает с кадрами')
        normalized_points.append({
            **p, 'available_pair_ids': active, 'default_pair_id': expected_pair,
            'expected_photo_numbers': exceptions.get(pid, {}).get('allowed_photo_numbers', [1, 2]),
            'photo_count': len(pairs[expected_pair]) if active else 0,
            'single_frame_exception': exceptions.get(pid),
            'default_status': status, 'initial_selected_pair_id': selected_pair, 'initial_comment': decision['comment'] if decision else '', 'no_active_pair': not bool(active),
            'camera_unavailable': p.get('camera_unavailable') is True,
            'previous_status': p.get('previous_status', ''),
            'previous_comment': p.get('previous_comment', ''),
        })
    return sorted(frames, key=lambda f: (point_order(f['point_id']), f['photo_number'])), normalized_points


STYLE = r'''
:root{color-scheme:light;--ink:#26383f;--muted:#65777e;--blue:#1c668e;--paper:#f5f4ef;--line:#d8e0df}*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Arial,sans-serif}main{max-width:1370px;margin:auto;padding:28px 26px 55px}h1{margin:0 0 9px;font-size:31px;letter-spacing:-.5px}h2{margin:0;font-size:24px}h2 span{font-size:16px;font-weight:500;color:var(--muted);margin-left:8px}p{margin:8px 0}a{color:var(--blue);text-underline-offset:2px}button,input,select,textarea{font:inherit}button{cursor:pointer;border:0;border-radius:7px;padding:10px 14px;color:white;background:var(--blue);font-weight:600}button.secondary{border:1px solid #aabcc4;background:white;color:var(--blue)}input,select,textarea{border:1px solid #b6c4c8;border-radius:6px;padding:9px 10px;background:white;color:var(--ink)}select{max-width:100%}textarea{width:100%;min-height:72px;resize:vertical}.muted,.caption{color:var(--muted)}.caption{font-size:12px}.intro{max-width:1140px}.note,.reason{border-radius:7px;padding:12px 15px}.note{background:white;border:1px solid var(--line);margin-top:17px}.reason{background:#fff4dc;border-left:3px solid #cda155;font-size:13px;margin-top:12px}.toolbar{display:flex;align-items:end;gap:12px;flex-wrap:wrap;position:sticky;top:0;z-index:10;background:var(--paper);padding:13px 0 15px;border-bottom:1px solid #d6dfdc;margin-top:12px}.toolbar label{display:flex;flex-direction:column;font-size:12px;font-weight:600;gap:4px}.toolbar .actions{display:flex;gap:8px;flex-wrap:wrap;margin-left:auto}.toolbar input{width:170px}.toolbar select{font-size:14px}.message{padding:11px 14px;border-radius:7px;background:#e7f0f7;font-size:14px;margin:12px 0;white-space:pre-wrap}.message:empty{display:none}#progress{margin:13px 0;color:var(--muted);font-size:13px}.point{background:white;border:1px solid var(--line);border-left:5px solid #d19a3e;border-radius:11px;padding:20px;margin:0 0 24px;scroll-margin-top:125px}.point.confirmed{border-left-color:#428363}.point.excluded{border-left-color:#9aa4a6}.point.replace_point,.point.change_direction{border-left-color:#be7047}.card-head{display:flex;justify-content:space-between;align-items:start;gap:20px}.badge{display:inline-block;font-size:12px;background:#edf2f4;border-radius:20px;padding:3px 10px;margin-bottom:8px}.point-meta{font-size:13px;color:var(--muted)}.photo-pair.single{grid-template-columns:minmax(0,1fr);max-width:900px}.photo-pair{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:17px 0 0}figure{margin:0;min-width:0}.photo-label{display:flex;justify-content:space-between;gap:8px;font-size:14px;margin-bottom:7px}.photo-label span{font-variant-numeric:tabular-nums;color:var(--muted)}.photo{display:block;aspect-ratio:16/9;background:#e8edec;border-radius:6px;overflow:hidden}.photo img{width:100%;height:auto;display:block;aspect-ratio:16/9;object-fit:contain}figcaption{font-size:12px;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:7px}.metadata{font-size:12px;color:var(--muted);margin-top:9px;overflow-wrap:anywhere}.metadata p{margin:3px 0}.decision{display:grid;grid-template-columns:minmax(220px,.34fr) minmax(0,1fr);gap:20px;margin-top:19px;padding-top:17px;border-top:1px solid #e2e8e5}.decision label{font-size:13px;display:flex;flex-direction:column;gap:6px}.decision select{width:100%}.empty{background:white;border:1px solid var(--line);border-radius:9px;padding:28px;text-align:center}.plan{background:white;border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin-top:16px}.plan summary{cursor:pointer;font-weight:600}.plan svg{width:100%;height:auto;max-height:400px;margin-top:12px;display:block}.plan-legend{display:flex;gap:18px;flex-wrap:wrap;font-size:12px;color:var(--muted)}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px}.footer{font-size:12px;color:var(--muted);margin-top:30px}.status-note{font-size:12px;color:var(--muted);margin:5px 0}.point[hidden]{display:none!important}.skip-link{position:absolute;left:-9999px}.skip-link:focus{left:10px;top:10px;background:white;z-index:100;padding:10px}@media(max-width:780px){main{padding:18px 13px}h1{font-size:26px}.toolbar{position:static}.toolbar .actions{margin-left:0}.toolbar label{max-width:100%}.point{padding:15px}.photo-pair{grid-template-columns:1fr}.decision{grid-template-columns:1fr;gap:12px}.card-head{display:block}.toolbar input{width:135px}.plan svg{max-height:none}}@media print{.toolbar,.decision,.plan,.note,.message,.footer{display:none}.point{break-inside:avoid;border-left:0}.photo-pair{grid-template-columns:1fr 1fr}body{background:white}}
'''

HTML = r'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Историческая территория · проверка фотографий</title><style>__STYLE__</style></head><body>
<a class="skip-link" href="#cards">Перейти к фотографиям</a><main>
<h1>Историческая территория · фотографии для апробации</h1>
<p class="intro muted">__POINT_SUMMARY__ __REVIEW_SUMMARY__</p>
<div class="note"><strong>Как проверить:</strong> открой полные JPG и источники при необходимости, выбери решение по каждой точке, добавь комментарий и скачай JSON. Текущие статусы и комментарии загружены из актуального реестра. История прежних решений показана отдельно. Решение можно изменить в карточке точки. Сохранённые в этом браузере решения и импортированный JSON могут восстановить твой выбор.</div>
<details class="plan"><summary>Схема координат камер и решений</summary><div id="plan"></div><div class="plan-legend"><span><i class="dot" style="background:#428363"></i>Подтверждено</span><span><i class="dot" style="background:#ce9639"></i>Нужно решение</span><span><i class="dot" style="background:#929fa3"></i>Исключено</span><span><i class="dot" style="background:transparent;border:2px solid #ce9639"></i>Точка без активной фотопары</span></div><p class="caption">Схема без картографической подложки построена по координатам камер; пустой кружок — точка без активной фотопары (исключённая или без доступной камеры). Север сверху; расстояния приблизительные. Она не показывает видимость, покрытие территории или границы пространств. Нажми на номер для перехода к карточке.</p></details>
<div class="toolbar"><label>Пространство<select id="site"><option value="">Все пространства</option></select></label><label>Решение<select id="status-filter"><option value="needs" selected>Требуют решения</option><option value="all">Все точки</option><option value="confirmed">Подтверждено</option><option value="pending">Пока не подтверждено</option><option value="replace_point">Нужна другая точка</option><option value="change_direction">Уточнить направление</option><option value="excluded">Исключено</option></select></label><label>Поиск<input id="search" type="search" placeholder="H03 или название"></label><button class="secondary" id="show-all">Показать все</button><div class="actions"><button class="secondary" id="confirm-visible" disabled>Подтвердить видимые наборы (0)</button><button id="export">Скачать решения JSON</button><button class="secondary" id="import">Загрузить решения</button><input id="import-file" type="file" accept="application/json,.json" hidden></div></div>
<p id="progress"></p><div id="message" class="message" role="status" aria-live="polite"></div><div id="cards"></div><div class="empty" id="empty" hidden>По текущему фильтру точек нет. Измени фильтр или покажи все точки.</div>
<p class="footer">Превью 640 × 360 встроены в HTML и работают без интернета. Полные JPG открываются из папки photos; источники панорам требуют интернета. Превью уменьшены и вписаны без обрезки. Решения сохраняются в этом браузере; для передачи используй JSON. В анализ попадают только явно подтверждённые кадры.</p></main>
<script id="review-data" type="application/json">__DATA__</script><script>
'use strict';
const DATA=JSON.parse(document.getElementById('review-data').textContent),frames=DATA.frames,contexts=DATA.points;
const pairs=new Map(),pointById=new Map(contexts.map(p=>[p.point_id,p]));
for(const f of frames){if(!pairs.has(f.pair_id))pairs.set(f.pair_id,[]);pairs.get(f.pair_id).push(f)}for(const pair of pairs.values())pair.sort((a,b)=>a.photo_number-b.photo_number);
const statusNames={pending:'Пока не подтверждено',confirmed:'Подтвердить выбранную пару',replace_point:'Нужна другая точка',change_direction:'Уточнить направление',excluded:'Исключить точку'};
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const noteText=v=>Array.isArray(v)?v.filter(Boolean).join(' '):v&&typeof v==='object'?Object.values(v).filter(Boolean).join(' '):String(v||'');
const storageKey='nir3-historic-photo-review-'+DATA.dataset_id+'-'+DATA.manifest_fingerprint;
const eligible=p=>p.available_pair_ids.filter(id=>{const pair=pairs.get(id),expected=p.expected_photo_numbers||[1,2];return pair&&pair.length===expected.length&&pair.every((f,i)=>f.point_id===p.point_id&&f.photo_number===expected[i])});
function defaultState(p){return {selected_pair_id:p.initial_selected_pair_id,status:p.default_status,comment:p.initial_comment||''}}
function allowedStatuses(p){return p.no_active_pair?['pending','replace_point','excluded']:Object.keys(statusNames)}
function checkState(p,d){if(!d||!allowedStatuses(p).includes(d.status))throw Error(p.point_id+': неизвестное решение');if(typeof d.comment!=='string')throw Error(p.point_id+': комментарий должен быть строкой');const pick=d.selected_pair_id??null;if(pick!==null&&!eligible(p).includes(pick))throw Error(p.point_id+': чужой или неизвестный вариант пары');if(d.status==='confirmed'&&!pick)throw Error(p.point_id+': сначала выбери пару');return {selected_pair_id:pick,status:d.status,comment:d.comment}}
function sameMetadata(a,b){if(typeof a!==typeof b||a===null||b===null)return a===b;if(Array.isArray(a)||Array.isArray(b))return Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>sameMetadata(v,b[i]));if(typeof a==='object'){const ka=Object.keys(a),kb=Object.keys(b);return ka.length===kb.length&&ka.every(k=>Object.hasOwn(b,k)&&sameMetadata(a[k],b[k]))}return a===b}
function validateImport(raw,requireFrames=false){if(!raw||raw.schema_version!==2||raw.dataset_id!==DATA.dataset_id||raw.manifest_fingerprint!==DATA.manifest_fingerprint||!Array.isArray(raw.points)||raw.points.length!==contexts.length)throw Error('Нужен JSON решений именно для этой версии набора со всеми '+contexts.length+' точками.');const staged={},seen=new Set();for(const incoming of raw.points){const p=pointById.get(incoming?.point_id);if(!p||seen.has(p.point_id))throw Error('Неизвестная или повторная точка: '+incoming?.point_id);seen.add(p.point_id);staged[p.point_id]=checkState(p,incoming)}if(requireFrames||raw.frames!==undefined){if(!Array.isArray(raw.frames)||raw.frames.length!==frames.length)throw Error('Кадры экспорта не совпадают с активным реестром');const received=new Map();for(const incoming of raw.frames){if(!incoming||received.has(incoming.frame_id))throw Error('Повторный или неверный кадр');received.set(incoming.frame_id,incoming)}for(const f of frames){const incoming=received.get(f.frame_id);if(!incoming)throw Error('Отсутствует кадр '+f.frame_id);for(const [key,value] of Object.entries(f)){if(!['preview','fullres_href','review_status','selected_for_analysis','user_comment'].includes(key)&&(!Object.hasOwn(incoming,key)||!sameMetadata(value,incoming[key])))throw Error(f.frame_id+': изменено поле '+key)}const d=staged[f.point_id],selected=d.status==='confirmed'&&d.selected_pair_id===f.pair_id,rs=selected?'confirmed':['confirmed','excluded'].includes(d.status)?'rejected':'pending';if(incoming.selected_for_analysis!==selected||incoming.review_status!==rs||incoming.user_comment!==d.comment)throw Error(f.frame_id+': кадр противоречит решению точки')}}return staged}
let decisions=Object.fromEntries(contexts.map(p=>[p.point_id,defaultState(p)]));
function message(text){document.getElementById('message').textContent=text}
try{const stored=JSON.parse(localStorage.getItem(storageKey)||'null');if(stored)decisions=validateImport(stored)}catch(e){message('Сохранённые решения не загружены: '+e.message)}
function makeExport(){return {schema_version:2,dataset_id:DATA.dataset_id,manifest_fingerprint:DATA.manifest_fingerprint,exported_at_utc:new Date().toISOString(),points:contexts.map(p=>({point_id:p.point_id,...checkState(p,decisions[p.point_id])})),frames:frames.map(f=>{const d=decisions[f.point_id],out={...f};delete out.preview;delete out.fullres_href;const selected=d.status==='confirmed'&&d.selected_pair_id===f.pair_id;out.selected_for_analysis=selected;out.review_status=selected?'confirmed':d.status==='excluded'||d.status==='confirmed'?'rejected':'pending';out.user_comment=d.comment;return out})}}
function save(){try{const out=makeExport();delete out.frames;localStorage.setItem(storageKey,JSON.stringify(out))}catch(e){message('Браузер не сохранил решения локально. Скачай JSON перед закрытием страницы.')}}
function shownPair(p){return decisions[p.point_id].selected_pair_id||p.default_pair_id}
function metadata(f,p){const olat=f.original_latitude??p.original_latitude,olon=f.original_longitude??p.original_longitude,shift=f.shift_m??p.shift_m;return `<div class="metadata"><p>Камера (WGS 84): ${esc(f.latitude)}, ${esc(f.longitude)}</p><p>Исходная точка: ${olat!=null&&olon!=null?esc(olat)+', '+esc(olon):'не указана'} · Смещение: ${shift!=null?esc(shift)+' м':'не указано'}</p><p>Дата панорамы: ${esc(f.pano_date_month||'не указана')} · Азимут: ${esc(f.azimuth)}° · Угол по горизонтали: ${esc(f.hfov)}° · Наклон: ${esc(f.pitch??'не указан')}${f.pitch!=null?'°':''}</p><p>Панорама: ${esc(f.panorama_id)} · ${esc(f.frame_id)}</p></div>`}
function missingPreview(p){const archived=p.default_status==='excluded';return `<div class="note"><strong>${archived?'В активном наборе фотопары нет: точка исключена.':'В активном наборе фотопары нет.'}</strong><p>Исходная точка (WGS 84): ${esc(p.original_latitude)}, ${esc(p.original_longitude)}</p>${p.nearest_camera_shift_m!=null?`<p>Ближайшая найденная камера: ${esc(p.nearest_camera_shift_m)} м от исходной точки${p.nearest_point_id?' · совпадает с камерой '+esc(p.nearest_point_id):''}. Её кадры не подставлены вместо этой точки.</p>`:''}${p.nearest_panorama_url?`<p><a href="${esc(p.nearest_panorama_url)}" target="_blank" rel="noopener">Ближайшая панорама · только для справки ↗</a></p>`:''}</div>`}
function history(p){if(!p.previous_status&&!p.previous_comment)return '';return `<div class="note history"><strong>Предыдущее решение:</strong> ${esc(p.previous_status==='unreviewed'?'Ранее не проверялось':statusNames[p.previous_status]||p.previous_status||'не указано')}${p.previous_comment?`<p><strong>Прежний комментарий:</strong> ${esc(p.previous_comment)}</p>`:''}<p class="caption">Это история проверки. Новый комментарий вводится отдельно ниже.</p></div>`}
function preview(p){const pair=pairs.get(shownPair(p));if(!pair)return missingPreview(p);return '<div class="photo-pair'+(pair.length===1?' single':'')+'">'+pair.map(f=>`<figure><div class="photo-label"><strong>Кадр ${esc(f.photo_number)}</strong><span>${esc(f.azimuth)}°</span></div><a class="photo" href="${esc(f.fullres_href)}" target="_blank" rel="noopener"><img src="${f.preview}" alt="${esc(f.frame_id+' · '+f.space)}" width="640" height="360" loading="lazy"></a><figcaption><a href="${esc(f.fullres_href)}" target="_blank" rel="noopener">Полный JPG ↗</a><a href="${esc(f.source_url)}" target="_blank" rel="noopener">Этот ракурс в источнике ↗</a></figcaption>${metadata(f,p)}${noteText(f.photo_notes||f.visual_qa_note)?`<p class="caption">По фото: ${esc(noteText(f.photo_notes||f.visual_qa_note))}</p>`:''}</figure>`).join('')+'</div>'}
function cardHtml(p){const d=decisions[p.point_id],pair=pairs.get(shownPair(p))||[],shift=pair[0]?.shift_m??p.shift_m,shiftWarning=shift>=15?`${shift>=50?'Сильное смещение камеры':'Смещение камеры'} от исходной точки: ${shift} м. Проверь соответствие этой позиции задаче точки.`:'',warnings=[...new Set([p.quality_warning,...pair.map(f=>f.quality_warning),shiftWarning].map(noteText).filter(Boolean))],allowed=allowedStatuses(p);return `<article class="point ${esc(d.status)}" id="card-${esc(p.point_id)}" data-id="${esc(p.point_id)}" data-site="${esc(p.site_id)}"><div class="card-head"><div><span class="badge">${p.default_status==='confirmed'?'Подтверждено ранее':p.default_status==='excluded'?'Исключено ранее':(p.photo_count===1?'Одиночный кадр на проверку':'Новая пара на проверку')} · ${esc(p.space)}</span><h2>${esc(p.point_id)} <span>${esc(p.function)}</span></h2><p class="point-meta">${p.no_active_pair?'Без активной фотопары':(p.photo_count===1?'Одиночный кадр: ':'Пара: ')+esc(shownPair(p))} · Пространство ${esc(p.site_id)}</p></div></div>${p.photo_count===1?`<p class="reason"><strong>Одиночный кадр — подтверждённое исключение.</strong> ${esc(p.single_frame_exception.reason)}</p>`:''}${p.reason?`<p class="reason">${esc(noteText(p.reason))}</p>`:''}${warnings.map(w=>`<p class="reason">${esc(w)}</p>`).join('')}${history(p)}${preview(p)}<div class="decision"><label>Решение по ${esc(p.point_id)}<select class="status" aria-label="Решение по ${esc(p.point_id)}">${Object.keys(statusNames).filter(s=>!p.no_active_pair||s!=='change_direction').map(s=>`<option value="${s}"${s===d.status?' selected':''}${allowed.includes(s)?'':' disabled'}>${esc(statusNames[s])}</option>`).join('')}</select><span class="status-note">${p.no_active_pair?'Без фотопары подтверждение недоступно. Можно запросить другую точку или исключить эту.':(p.photo_count===1?'Подтверждается один кадр 1. Обратный ракурс исключён по твоему решению.':'Подтверждается вся пара: кадры 1 и 2.')}</span></label><label>Новый комментарий<textarea class="comment" aria-label="Комментарий по ${esc(p.point_id)}" placeholder="Замечание к фотографиям или точке">${esc(d.comment)}</textarea></label></div></article>`}
function renderCards(){document.getElementById('cards').innerHTML=contexts.map(cardHtml).join('');for(const card of document.querySelectorAll('.point')){const id=card.dataset.id,p=pointById.get(id);card.querySelector('.status').addEventListener('change',e=>{try{decisions[id]=checkState(p,{...decisions[id],status:e.target.value});save();refresh()}catch(err){e.target.value=decisions[id].status;message(err.message)}});card.querySelector('.comment').addEventListener('input',e=>{decisions[id].comment=e.target.value;save();refresh(false)})}refresh()}
function refresh(updatePlan=true){const site=document.getElementById('site').value,filter=document.getElementById('status-filter').value,q=document.getElementById('search').value.trim().toLocaleLowerCase('ru');let visible=0;for(const card of document.querySelectorAll('.point')){const p=pointById.get(card.dataset.id),d=decisions[p.point_id],hay=[p.point_id,p.space,p.function,p.reason,p.previous_comment,p.previous_status,d.comment,shownPair(p)].join(' ').toLocaleLowerCase('ru'),needs=!['confirmed','excluded'].includes(d.status),ok=(!site||String(p.site_id)===site)&&(filter==='all'||(filter==='needs'?needs:filter===d.status))&&(!q||hay.includes(q));card.hidden=!ok;for(const s of Object.keys(statusNames))card.classList.toggle(s,d.status===s);if(ok)visible++}const counts={confirmed:0,pending:0,excluded:0,replace_point:0,change_direction:0};for(const d of Object.values(decisions))counts[d.status]++;document.getElementById('progress').textContent=`Показано ${visible} из ${contexts.length} · Подтверждено ${counts.confirmed} · Требуют решения ${counts.pending+counts.replace_point+counts.change_direction} · Исключено ${counts.excluded}`;document.getElementById('empty').hidden=visible!==0;const bulk=visibleUnconfirmed();document.getElementById('confirm-visible').textContent='Подтвердить видимые наборы ('+bulk.length+')';document.getElementById('confirm-visible').disabled=bulk.length===0;if(updatePlan)renderPlan()}
function renderPlan(){const locations=contexts.map(p=>({p,f:(pairs.get(shownPair(p))||[])[0]||{latitude:p.original_latitude,longitude:p.original_longitude},d:decisions[p.point_id]})),lat0=locations.reduce((s,r)=>s+Number(r.f.latitude),0)/locations.length,k=111319.49,cos=Math.cos(lat0*Math.PI/180),coords=locations.map(r=>({...r,x:Number(r.f.longitude)*k*cos,y:Number(r.f.latitude)*k})),xs=coords.map(r=>r.x),ys=coords.map(r=>r.y),minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys),scale=Math.min(1030/Math.max(100,maxX-minX),300/Math.max(100,maxY-minY)),ox=65+(1030-(maxX-minX)*scale)/2,oy=32+(300-(maxY-minY)*scale)/2,placed=[];const marks=coords.map(r=>{const x=ox+(r.x-minX)*scale,y=oy+(maxY-r.y)*scale,color=r.d.status==='confirmed'?'#428363':r.d.status==='excluded'?'#929fa3':'#ce9639';let best=null;for(const [dx,dy] of [[9,-10],[9,17],[-40,-10],[-40,17],[10,-25],[-40,-25],[0,32]]){const rect=[x+dx,y+dy-11,x+dx+38,y+dy+4],over=placed.filter(a=>rect[0]<a[2]&&rect[2]>a[0]&&rect[1]<a[3]&&rect[3]>a[1]).length;if(!best||over<best.over)best={dx,dy,rect,over};if(!over)break}placed.push(best.rect);return `<g class="plan-point" data-point="${esc(r.p.point_id)}" role="button" tabindex="0" aria-label="Открыть ${esc(r.p.point_id)}" style="cursor:pointer"><title>${esc(r.p.point_id+' · '+(r.p.no_active_pair?'без активной фотопары · ':'')+statusNames[r.d.status])}</title><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r.p.no_active_pair?6:5}" fill="${r.p.no_active_pair?'none':color}" stroke="${r.p.no_active_pair?color:'white'}" stroke-width="${r.p.no_active_pair?2:1.5}"/><path d="M${x.toFixed(1)},${y.toFixed(1)} L${(x+best.dx+15).toFixed(1)},${(y+best.dy-4).toFixed(1)}" stroke="${color}" stroke-width=".6"/><rect x="${(x+best.dx-2).toFixed(1)}" y="${(y+best.dy-13).toFixed(1)}" width="39" height="17" rx="2" fill="white" opacity=".93"/><text x="${(x+best.dx).toFixed(1)}" y="${(y+best.dy).toFixed(1)}" font-family="Arial,sans-serif" font-size="13" font-weight="bold" fill="${color}">${esc(r.p.point_id)}</text></g>`}).join('');document.getElementById('plan').innerHTML=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1160 385"><rect x="1" y="1" width="1158" height="383" rx="6" fill="#fafbf8" stroke="#dce3df"/>${marks}<path d="M1115,60 V26 M1110,34 L1115,24 L1120,34" fill="none" stroke="#465c65" stroke-width="2"/><text x="1115" y="17" text-anchor="middle" font-family="Arial" font-size="13">С</text><path d="M40,355 h${(100*scale).toFixed(1)}" stroke="#465c65" stroke-width="2"/><text x="40" y="347" font-family="Arial" font-size="12" fill="#465c65">≈100 м</text></svg>`;for(const el of document.querySelectorAll('.plan-point')){const go=()=>focusPoint(el.dataset.point);el.addEventListener('click',go);el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();go()}})}}
function focusPoint(id){document.getElementById('site').value='';document.getElementById('status-filter').value='all';document.getElementById('search').value=id;refresh();document.getElementById('card-'+id)?.scrollIntoView({behavior:'smooth',block:'start'})}
function visibleUnconfirmed(){return [...document.querySelectorAll('.point')].filter(card=>!card.hidden).map(card=>pointById.get(card.dataset.id)).filter(p=>!['confirmed','excluded'].includes(decisions[p.point_id].status)&&eligible(p).length===1)}
document.getElementById('confirm-visible').addEventListener('click',()=>{const selected=visibleUnconfirmed();for(const p of selected)decisions[p.point_id]=checkState(p,{...decisions[p.point_id],selected_pair_id:p.default_pair_id,status:'confirmed'});save();renderCards();message('Подтверждены видимые наборы: '+selected.map(p=>p.point_id).join(', ')+'. Ранее подтверждённые и исключённые решения сохранены. Отменить решение можно в карточке точки.')});
document.getElementById('export').addEventListener('click',()=>{try{const result=makeExport(),url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download='Решения_Историческая.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);message('JSON решений подготовлен к скачиванию. Сохранены все точки, ID пар и комментарии. В анализ включены только подтверждённые кадры.')}catch(e){message('Не удалось выгрузить решения: '+e.message)}});
document.getElementById('import').addEventListener('click',()=>document.getElementById('import-file').click());
document.getElementById('import-file').addEventListener('change',async e=>{const file=e.target.files[0];if(!file)return;try{const staged=validateImport(JSON.parse(await file.text()),true);decisions=staged;save();renderCards();message('Решения загружены для всех '+contexts.length+' точек.')}catch(err){message('Не удалось загрузить решения: '+err.message)}e.target.value=''});
for(const id of ['site','status-filter','search'])document.getElementById(id).addEventListener('input',()=>refresh(false));
document.getElementById('show-all').addEventListener('click',()=>{document.getElementById('site').value='';document.getElementById('status-filter').value='all';document.getElementById('search').value='';refresh()});
const sites=new Map();for(const p of contexts)if(!sites.has(String(p.site_id)))sites.set(String(p.site_id),p.space);document.getElementById('site').innerHTML='<option value="">Все пространства</option>'+[...sites.entries()].map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('');
const needsReview=contexts.some(p=>!['confirmed','excluded'].includes(p.default_status));
document.getElementById('site').value='';
document.getElementById('status-filter').value=needsReview?'needs':'confirmed';
renderCards();
</script></body></html>'''


def build(project_dir):
    project = Path(project_dir).resolve()
    materials, photos = project / 'материалы_фото', project / 'photos'
    manifest_path, context_path = materials / 'photo_manifest.json', materials / 'review_context.json'
    manifest, context = read_json(manifest_path), read_json(context_path)
    frames, points = validate_inputs(manifest, context, photos)
    # Bind imports and local state to photo membership, exact metadata AND current context.
    fingerprint = manifest_fingerprint(manifest, context)
    rows = []
    for f in frames:
        with Image.open(photos / f['file']) as original:
            original_size = original.size
            image = ImageOps.exif_transpose(original).convert('RGB')
            # Pad rather than crop; preserve the entire photographic frame.
            image.thumbnail((640, 360), Image.Resampling.LANCZOS)
            preview = Image.new('RGB', (640, 360), '#e8edec')
            preview.paste(image, ((640-image.width)//2, (360-image.height)//2))
            buf = io.BytesIO()
            preview.save(buf, format='JPEG', quality=83, optimize=True)
        p = next(p for p in points if p['point_id'] == f['point_id'])
        selected = p['default_status'] == 'confirmed' and p['initial_selected_pair_id'] == f['pair_id']
        rows.append({**f, 'review_status': 'confirmed' if selected else 'rejected' if p['default_status'] == 'excluded' else 'pending', 'selected_for_analysis': selected,
                     'user_comment': p['initial_comment'], 'original_dimensions_px': list(original_size),
                     'preview': 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode(),
                     'fullres_href': '../photos/' + quote(f['file'], safe='')})
    payload = {'schema_version': 2, 'dataset_id': manifest['dataset_id'],
               'manifest_fingerprint': fingerprint, 'frames': rows, 'points': points}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    encoded = encoded.replace('<', r'\u003c').replace('&', r'\u0026')
    unavailable = [p['point_id'] for p in points if p['no_active_pair']]
    pair_count = sum(p['photo_count'] == 2 for p in points)
    single_count = sum(p['photo_count'] == 1 for p in points)
    summary = f"{len(points)} точек · {len(rows)} кадров ({pair_count} пар" + (f" и {single_count} одиночный кадр" if single_count else '') + ').'
    if unavailable:
        summary += f" Без фотопары: {', '.join(unavailable)}."
    confirmed_count = sum(p['default_status'] == 'confirmed' for p in points)
    pending_count = sum(p['default_status'] not in {'confirmed', 'excluded'} for p in points)
    confirmed_pairs = sum(p['default_status'] == 'confirmed' and p['photo_count'] == 2 for p in points)
    confirmed_singles = sum(p['default_status'] == 'confirmed' and p['photo_count'] == 1 for p in points)
    review_summary = (f'Подтверждено точек: {confirmed_count} (пар: {confirmed_pairs}, одиночных кадров: {confirmed_singles}). ' if single_count else f'Подтверждено пар: {confirmed_count}. ') + f'Требуют решения: {pending_count}.'
    rendered = HTML.replace('__STYLE__', STYLE).replace('__DATA__', encoded).replace('__POINT_SUMMARY__', summary).replace('__REVIEW_SUMMARY__', review_summary)
    target = materials / OUTPUT_NAME
    target.write_text(rendered, encoding='utf-8')
    audit = {'output': str(target), 'dataset_id': manifest['dataset_id'],
             'manifest_fingerprint': fingerprint, 'points': len(points), 'photo_frames': len(rows), 'photo_pairs': pair_count, 'single_frames': single_count,
             'photographed_points': len(points)-len(unavailable), 'camera_unavailable_points': unavailable,
             'preview_dimensions': [640, 360], 'all_photo_hashes_verified': True,
             'all_previews_embedded': True, 'default_status_counts': {s: sum(p['default_status'] == s for p in points) for s in sorted(POINT_STATUSES)},
             'selected_for_analysis_by_default': sum(f['selected_for_analysis'] for f in rows), 'html_sha256': sha256(target)}
    (materials / 'gallery_build_audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('projectdir', type=Path, help='Папка проекта с photos/ и материалы_фото/')
    args = parser.parse_args()
    print(json.dumps(build(args.projectdir), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
