"""Assemble the requested *new* southern Golovnina boulevard, only in staging.

The Desktop source is read-only. First run --prepare-only to capture its current
metadata and the six retiring JPGs, and copy its working files into staging.
Run --plans candidate_rendered.json only after genuine views were rendered and
visually checked. No network, new approval, synthetic camera, or source rewrite.

Rendered input contract (same row/photo layout as namyv_revision):
  dict keyed by NEW point IDs N24+; alternatively list of rows with point_id.
  row: panorama_id, longitude, latitude, metadata_file, pano_date_month,
       headings [azimuth1, azimuth2], photos [photo1, photo2].
  photo: photo_number (1/2), file (JPG basename), azimuth, sha256,
         source_image_id, source_zoom, source_width, source_height,
         width, height, hfov, pitch, vfov.
  metadata_file resolves relative to the JSON's directory (or is absolute).
  JPG files resolve from --photos-dir; default JSON.parent/candidate_render/photos.
  Optional row previous_point_id is retained in frames, context and provenance.
  Archived site14 cameras may recur under new IDs; their prior point/pair IDs
  are attached automatically. Cameras active outside site14 cannot be reused.
  Optional row reason/quality_warning describe actual sources. Extra render
  fields are retained in the provenance copy, not interpreted as user approval.

Examples:
  python3 assemble_change.py --prepare-only
  python3 assemble_change.py --plans candidate_rendered.json

An existing snapshot is verified, never silently replaced. The only active
frames removed are the former site14 N12_R2/N13_R2/N14_R2 pairs. All other
current records and JPG bytes remain identical, including the six confirmed
pairs and ten pending pairs. New IDs start pending with null original position.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import shutil
import csv
from collections import Counter, defaultdict
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = Path('/Users/mariak/Desktop/Для НИР-3/НИР3_тест/Намыв')
SNAPSHOT = ROOT / 'snapshot/current_Намыв'
STAGING = ROOT / 'staging/Намыв'
MATERIALS = 'материалы_фото'
SITE_ID = 14
SPACE = 'Бульвар Головнина — южный пешеходный участок'
FUNCTION = 'Бульвар'
REASON = 'прежний участок заменен по выбору пользователя'
OLD_IDS = {'N12', 'N13', 'N14'}
ARCHIVE_NAME = 'до_замены_участка_бульвара'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               allow_nan=False) + '\n', encoding='utf-8')


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stable_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def is_site14(record):
    return str(record.get('site_id')) == str(SITE_ID)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def outside_records(manifest, context):
    points = {p['point_id'] for p in context['points'] if not is_site14(p)}
    return {'frames': [f for f in manifest['frames'] if not is_site14(f)],
            'points': [p for p in context['points'] if p['point_id'] in points],
            'point_decisions': [d for d in manifest['point_decisions'] if d['point_id'] in points]}


def load_source(source):
    materials = source / MATERIALS
    manifest = read_json(materials / 'photo_manifest.json')
    context = read_json(materials / 'review_context.json')
    check(manifest['dataset_id'] == context['dataset_id'], 'Parent dataset mismatch')
    old = [f for f in manifest['frames'] if is_site14(f)]
    other = outside_records(manifest, context)
    check(len(manifest['frames']) == 38 and len(old) == 6,
          'Expected the inspected 38-frame source, including six former boulevard frames')
    check({f['point_id'] for f in old} == OLD_IDS,
          'Former site14 point IDs changed; inspect current source before proceeding')
    check({f['pair_id'] for f in old} == {'N12_R2', 'N13_R2', 'N14_R2'},
          'Former site14 pair IDs changed')
    check(all(f['review_status'] == 'pending' and f['selected_for_analysis'] is False for f in old),
          'Former boulevard now has changed decisions; inspect before retiring it')
    check(len(other['frames']) == 32 and len({f['pair_id'] for f in other['frames']}) == 16,
          'Expected 16 unchanged pairs outside site14')
    statuses = Counter(d['status'] for d in other['point_decisions'])
    check(statuses['confirmed'] == 6 and statuses['pending'] == 10,
          'Expected six confirmed and ten pending pairs outside site14')
    for f in manifest['frames']:
        check(sha256(source / 'photos' / f['file']) == f['sha256'],
              f"Source JPG hash mismatch: {f['file']}")
    return manifest, context


def ignored_working_files(directory, names):
    # Historical archive remains on Desktop; obsolete packaged copies are not
    # allowed to masquerade as the new active dataset inside staging.
    return {name for name in names if name == 'архив фотос'
            or name == '__pycache__' or name.lower().endswith('.zip')}


def prepare(source):
    source = source.resolve()
    check(source != STAGING.resolve(), 'Source cannot be staging')
    manifest, context = load_source(source)
    materials = source / MATERIALS
    contract = {
        'source_project': str(source), 'dataset_id': manifest['dataset_id'],
        'manifest_sha256': sha256(materials / 'photo_manifest.json'),
        'context_sha256': sha256(materials / 'review_context.json'),
        'outside_site14_records_sha256': stable_hash(outside_records(manifest, context)),
        'active_photo_sha256': {f['file']: f['sha256'] for f in manifest['frames']},
        'retired_point_ids': sorted(OLD_IDS), 'retired_pair_ids': ['N12_R2', 'N13_R2', 'N14_R2'],
        'snapshot_scope': 'Current primary metadata plus six retiring site14 JPGs; Desktop historical archives remain untouched.',
    }
    contract_file = SNAPSHOT / 'source_contract.json'
    if contract_file.exists():
        check(read_json(contract_file) == contract,
              'Desktop current source differs from immutable snapshot; do not overwrite it')
        for name in ('photo_manifest.json', 'review_context.json'):
            check(sha256(SNAPSHOT / MATERIALS / name) == sha256(materials / name),
                  f'Snapshot metadata damaged: {name}')
        for f in manifest['frames']:
            if is_site14(f):
                check(sha256(SNAPSHOT / 'photos' / f['file']) == f['sha256'],
                      f"Snapshot JPG damaged: {f['file']}")
    else:
        check(not SNAPSHOT.exists(), 'Partial snapshot exists; inspect before continuing')
        (SNAPSHOT / MATERIALS).mkdir(parents=True)
        (SNAPSHOT / 'photos').mkdir()
        for name in ('photo_manifest.json', 'review_context.json', 'Готовность_Намыв.json',
                     'Точки_Намыв.csv', 'Фотографии_Намыв.csv', 'Решения_пользователя_исходные.json'):
            if (materials / name).is_file():
                shutil.copy2(materials / name, SNAPSHOT / MATERIALS / name)
        if (source / 'НАЧАТЬ_ЗДЕСЬ.txt').is_file():
            shutil.copy2(source / 'НАЧАТЬ_ЗДЕСЬ.txt', SNAPSHOT / 'НАЧАТЬ_ЗДЕСЬ.txt')
        for f in manifest['frames']:
            if is_site14(f):
                shutil.copy2(source / 'photos' / f['file'], SNAPSHOT / 'photos' / f['file'])
        write_json(contract_file, contract)
    if not STAGING.exists():
        shutil.copytree(source, STAGING, ignore=ignored_working_files)
    archive = STAGING / 'архив фотос' / ARCHIVE_NAME
    if not archive.exists():
        shutil.copytree(SNAPSHOT, archive)
    write_json(ROOT / 'preparation_report.json', {
        'source': str(source), 'source_dataset_id': manifest['dataset_id'],
        'snapshot': str(SNAPSHOT), 'staging': str(STAGING),
        'snapshot_scope': contract['snapshot_scope'],
        'source_modified': False, 'new_dataset_assembled': False,
        'outside_site14_frames': 32, 'outside_site14_pairs': 16,
        'outside_site14_confirmed_pairs': 6, 'outside_site14_pending_pairs': 10,
        'retiring_site14_frames': 6,
    })
    return manifest, context


def numeric(value, name, low=None, high=None):
    check(not isinstance(value, bool) and isinstance(value, (int, float))
          and math.isfinite(value), f'{name}: expected a finite number')
    check(low is None or value >= low, f'{name}: below allowed range')
    check(high is None or value <= high, f'{name}: above allowed range')
    return value


def load_plans(path, photos_dir, parent):
    path = path.resolve()
    raw = read_json(path)
    if isinstance(raw, list):
        plans = {r['point_id']: r for r in raw}
        check(len(plans) == len(raw), 'Duplicate point IDs in rendered input')
    else:
        check(isinstance(raw, dict), 'Rendered JSON must be an object or list')
        plans = raw
    check(bool(plans), 'No rendered cameras supplied; prepare-only leaves current dataset intact')
    photos_dir = (photos_dir or path.parent / 'candidate_render/photos').resolve()
    parent_ids = {p['point_id'] for p in parent['points']}
    parent_frames = read_json(SNAPSHOT / MATERIALS / 'photo_manifest.json')['frames']
    outside_panos = {f['panorama_id'] for f in parent_frames if not is_site14(f)}
    retired_camera_points = {f['panorama_id']: f['point_id'] for f in parent_frames if is_site14(f)}
    pano_ids = set()
    normalized = {}
    for pid, item in plans.items():
        check(re.fullmatch(r'N\d{2,}', pid) is not None and int(pid[1:]) >= 24,
              f'{pid}: a NEW point ID N24+ is required')
        check(pid not in parent_ids, f'{pid}: point ID was already used')
        check(isinstance(item, dict), f'{pid}: expected camera row object')
        r = copy.deepcopy(item)
        check(r.get('point_id', pid) == pid, f'{pid}: point_id disagrees with JSON key')
        r['point_id'] = pid
        pano_id = r.get('panorama_id')
        check(isinstance(pano_id, str) and pano_id and '/' not in pano_id and '\\' not in pano_id,
              f'{pid}: invalid panorama_id')
        check(pano_id not in pano_ids, f'{pid}: duplicated camera')
        check(pano_id not in outside_panos,
              f'{pid}: camera is already active outside site14 and cannot be duplicated')
        if pano_id in retired_camera_points:
            previous_pid = retired_camera_points[pano_id]
            check(r.get('previous_point_id', previous_pid) == previous_pid,
                  f'{pid}: previous_point_id disagrees with the archived source camera')
            r['previous_point_id'] = previous_pid
            r['previous_pair_ids'] = sorted({f['pair_id'] for f in parent_frames
                                            if f['panorama_id'] == pano_id and is_site14(f)})
        elif 'previous_point_id' in r:
            check(r['previous_point_id'] in OLD_IDS,
                  f'{pid}: previous_point_id must identify an archived site14 point')
        pano_ids.add(pano_id)
        numeric(r.get('longitude'), f'{pid}.longitude', -180, 180)
        numeric(r.get('latitude'), f'{pid}.latitude', -90, 90)
        check(isinstance(r.get('pano_date_month'), str) and
              re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', r['pano_date_month']) is not None,
              f'{pid}: genuine source pano_date_month YYYY-MM required')
        check(isinstance(r.get('headings'), list) and len(r['headings']) == 2,
              f'{pid}: exactly two rendered headings required')
        for h in r['headings']:
            numeric(h, f'{pid}.heading', 0, 359.999999999)
        check(isinstance(r.get('metadata_file'), str) and r['metadata_file'],
              f'{pid}: source metadata_file required')
        metadata = Path(r['metadata_file'])
        if not metadata.is_absolute():
            metadata = path.parent / metadata
        check(metadata.is_file(), f'{pid}: missing source metadata {metadata}')
        check(isinstance(r.get('photos'), list) and len(r['photos']) == 2,
              f'{pid}: exactly two JPG frames required')
        check({f.get('photo_number') for f in r['photos']} == {1, 2},
              f'{pid}: photo_number must be 1 and 2')
        for photo in r['photos']:
            number = photo['photo_number']
            check(type(number) is int, f'{pid}: photo_number must be an integer')
            name = photo.get('file')
            check(isinstance(name, str) and Path(name).name == name
                  and '/' not in name and '\\' not in name
                  and Path(name).suffix.lower() in {'.jpg', '.jpeg'},
                  f'{pid}: photo file must be a JPG basename')
            photo_file = photos_dir / name
            check(photo_file.is_file(), f'{pid}: missing rendered JPG {photo_file}')
            check(re.fullmatch(r'[a-f0-9]{64}', str(photo.get('sha256', ''))) is not None
                  and sha256(photo_file) == photo['sha256'], f'{pid}: rendered JPG hash mismatch')
            numeric(photo.get('azimuth'), f'{pid}.azimuth', 0, 359.999999999)
            check(abs(photo['azimuth'] - r['headings'][number - 1]) < 1e-8,
                  f'{pid}: headings disagree with rendered frame azimuths')
            for key in ('source_zoom', 'source_width', 'source_height', 'width', 'height',
                        'hfov', 'pitch', 'vfov'):
                numeric(photo.get(key), f'{pid}.{key}')
            check(0 < photo['hfov'] < 180 and photo['width'] > 0 and photo['height'] > 0,
                  f'{pid}: invalid rendered frame dimensions or field of view')
            check(isinstance(photo.get('source_image_id'), str) and photo['source_image_id'],
                  f'{pid}: source_image_id required')
        r['_metadata_path'] = metadata.resolve()
        normalized[pid] = r
    return normalized, photos_dir


def source_url(row, photo):
    lon, lat = row['longitude'], row['latitude']
    return 'https://yandex.com/maps/2/saint-petersburg/?' + urlencode({
        'l': 'stv,sta', 'll': f'{lon:.12f},{lat:.12f}', 'z': 19,
        'panorama[point]': f'{lon:.12f},{lat:.12f}', 'panorama[id]': row['panorama_id'],
        'panorama[full]': 'true', 'panorama[direction]': f"{photo['azimuth']:.6f},{photo['pitch']:.6f}",
        'panorama[span]': f"{photo['hfov']:.6f},{photo['vfov']:.6f}"})


def csv_file(path, records, columns):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, columns, delimiter=';', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)


def assemble(source, plan_file, photos_dir):
    parent, parent_context = prepare(source)
    plans, photos_dir = load_plans(plan_file, photos_dir, parent_context)
    frames = copy.deepcopy([f for f in parent['frames'] if not is_site14(f)])
    contexts = copy.deepcopy(parent_context['points'])
    old_decisions = {d['point_id']: d for d in parent['point_decisions']}
    decisions = copy.deepcopy(parent['point_decisions'])
    decisions_by_id = {d['point_id']: d for d in decisions}
    for context in contexts:
        if not is_site14(context):
            continue
        pid = context['point_id']
        old_context = copy.deepcopy(context)
        old_decision = old_decisions[pid]
        history = copy.deepcopy(context.get('decision_history', []))
        history.append({'dataset_id': parent['dataset_id'], 'context': old_context,
                        'point_decision': copy.deepcopy(old_decision)})
        context.update(
            space=SPACE, historical_space=old_context['space'],
            default_status='excluded', previous_status=old_decision['status'],
            previous_comment=old_decision['comment'], decision_history=history,
            available_pair_ids=[], default_pair_id=None, reason=REASON,
            retired_pair_ids=copy.deepcopy(old_context['available_pair_ids']),
            retired_from_dataset_id=parent['dataset_id'], quality_warning='',
        )
        decisions_by_id[pid].update(selected_pair_id=None, status='excluded', comment=REASON)
    materials = STAGING / MATERIALS
    provenance = materials / 'источники/южный_бульвар_метаданные'
    provenance.mkdir(parents=True, exist_ok=True)
    new_ids = sorted(plans, key=lambda pid: int(pid[1:]))
    new_reason = 'Новая камера южного пешеходного участка бульвара, выбранного пользователем; требуется отдельное подтверждение фотопары.'
    for pid in new_ids:
        row, pair_id = plans[pid], pid + '_R1'
        reason = row.get('reason') or new_reason
        warning = row.get('quality_warning') or 'Новая пара ожидает подтверждения пользователя. Исходная панорама не ретушировалась.'
        metadata_relative = Path('источники/южный_бульвар_метаданные') / (row['panorama_id'] + '.json')
        shutil.copy2(row['_metadata_path'], materials / metadata_relative)
        context = dict(point_id=pid, site_id=SITE_ID, space=SPACE, function=FUNCTION,
                       original_longitude=None, original_latitude=None, shift_m=None,
                       longitude=row['longitude'], latitude=row['latitude'],
                       previous_status='unreviewed', previous_comment='', quality_warning=warning,
                       default_status='pending', camera_unavailable=False,
                       available_pair_ids=[pair_id], default_pair_id=pair_id, reason=reason)
        for key in ('previous_point_id', 'previous_pair_ids'):
            if key in row:
                context[key] = copy.deepcopy(row[key])
        contexts.append(context)
        decisions.append(dict(point_id=pid, selected_pair_id=pair_id, status='pending', comment=''))
        for photo in sorted(row['photos'], key=lambda p: p['photo_number']):
            number, name = photo['photo_number'], f"Намыв_{pid}_{photo['photo_number']}.jpg"
            shutil.copy2(photos_dir / photo['file'], STAGING / 'photos' / name)
            frame = dict(copy.deepcopy(photo), file=name,
                frame_id=f'{pair_id}_{number}', pair_id=pair_id, point_id=pid,
                review_status='pending', selected_for_analysis=False,
                latitude=row['latitude'], longitude=row['longitude'], territory='Намыв',
                space=SPACE, site_id=SITE_ID, function=FUNCTION,
                source_url=source_url(row, photo), panorama_id=row['panorama_id'],
                pano_date_month=row['pano_date_month'], original_longitude=None,
                original_latitude=None, shift_m=None, kind='new_site_camera', role='candidate',
                user_comment='', reason=reason, quality_warning=warning,
                source_attribution='Яндекс Панорамы', source_metadata_file=metadata_relative.as_posix(),
                projection_method='Rectilinear perspective from original photographic panorama tiles; bilinear resampling; no retouching or generated pixels')
            for key in ('previous_point_id', 'previous_pair_ids'):
                if key in row:
                    frame[key] = copy.deepcopy(row[key])
            frames.append(frame)
    # The parent list's relative ordering, and all its surviving records, stay exact.
    identity = {'parent_dataset_id': parent['dataset_id'], 'frames': frames,
                'points': contexts, 'point_decisions': decisions}
    dataset_id = 'namyv_v3_' + stable_hash(identity)[:16]
    manifest = copy.deepcopy(parent)
    manifest.update(dataset_id=dataset_id, frames=frames, point_decisions=decisions,
                    prepared_at_utc=datetime.now(timezone.utc).isoformat(),
                    parent_dataset_id=parent['dataset_id'],
                    change_reason=REASON, changed_site_id=SITE_ID,
                    rendered_plan_sha256=sha256(plan_file))
    context = copy.deepcopy(parent_context)
    context.update(dataset_id=dataset_id, points=contexts)
    check(outside_records(manifest, context) == outside_records(parent, parent_context),
          'Records outside site14 changed')
    active_files = {f['file'] for f in frames}
    for file in (STAGING / 'photos').iterdir():
        if file.is_file() and file.suffix.lower() in {'.jpg', '.jpeg', '.png'} and file.name not in active_files:
            file.unlink()  # Only the staging copy; exact retired JPGs already in snapshot and archive.
    check({p.name for p in (STAGING / 'photos').iterdir() if p.is_file()} == active_files,
          'Unexpected files in active staging photos')
    for f in frames:
        check(sha256(STAGING / 'photos' / f['file']) == f['sha256'], f"Final JPG hash mismatch: {f['file']}")
    check({f['space'] for f in frames if is_site14(f)} == {SPACE}, 'Inconsistent new site14 canonical name')
    # Reuse the installed gallery's existing strict validation without changing it.
    spec = importlib.util.spec_from_file_location('namyv_gallery_input_validation', materials / 'build_gallery.py')
    gallery = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gallery)
    gallery.validate_inputs(manifest, context, STAGING / 'photos')
    write_json(materials / 'photo_manifest.json', manifest)
    write_json(materials / 'review_context.json', context)
    csv_file(materials / 'Точки_Намыв.csv', contexts, [
        'point_id', 'site_id', 'function', 'space', 'default_status', 'original_longitude',
        'original_latitude', 'longitude', 'latitude', 'shift_m', 'previous_status',
        'previous_comment', 'reason', 'quality_warning'])
    csv_file(materials / 'Фотографии_Намыв.csv', frames, [
        'frame_id', 'pair_id', 'point_id', 'photo_number', 'file', 'longitude', 'latitude',
        'azimuth', 'hfov', 'pano_date_month', 'shift_m', 'site_id', 'review_status',
        'selected_for_analysis', 'source_url', 'sha256', 'quality_warning'])
    pairs = defaultdict(list)
    for f in frames:
        pairs[f['pair_id']].append(f)
    counts = Counter(d['status'] for d in decisions if d['selected_pair_id'] is not None)
    old_readiness = read_json(SNAPSHOT / MATERIALS / 'Готовность_Намыв.json')
    report = {k: copy.deepcopy(v) for k, v in old_readiness.items() if k.startswith('waterfront_')}
    report.update(
        dataset_id=dataset_id, parent_dataset_id=parent['dataset_id'],
        contexts=len(contexts), active_points=len(pairs), frames=len(frames),
        confirmed_pairs=counts['confirmed'], pending_pairs=counts['pending'],
        selected_frames=sum(f['selected_for_analysis'] for f in frames),
        excluded_points=[d['point_id'] for d in decisions if d['status'] == 'excluded'],
        replaced_points=['N10'], retired_points=sorted(OLD_IDS),
        additional_points=[p['point_id'] for p in contexts if int(p['point_id'][1:]) >= 15],
        new_boulevard_points=new_ids, new_boulevard_cameras=len(new_ids),
        active_canonical_spaces={str(sid): sorted({f['space'] for f in frames if str(f['site_id']) == str(sid)})
                                 for sid in sorted({f['site_id'] for f in frames})},
        outside_site14_records_preserved=True, confirmed_parent_records_preserved=True,
        all_photo_sha256_verified=True, all_canonical_space_keys_consistent=True,
        ready_for_review=False, ready_for_full_analysis=False,
        gallery_smoke_passed=False, qgis_project_reopened=False,
        remaining_checks=['Rebuild current-dataset HTML gallery and verify it.',
                          'Rebuild the site14 boundary, maps, visibility sectors and QGIS project; inspect them.'],
        source_modified=False,
        note='Новый южный участок site14: все новые пары pending. Вне site14 сохранены точные текущие записи и JPG. Готовность производных файлов необходимо проверить после пересборки.',
    )
    check(counts['confirmed'] == 6 and counts['pending'] == 10 + len(plans),
          'Unexpected confirmation/pending count')
    write_json(materials / 'Готовность_Намыв.json', report)
    serializable_plans = {pid: {key: value for key, value in row.items() if not key.startswith('_')}
                          for pid, row in plans.items()}
    write_json(materials / 'источники/южный_бульвар_rendered_plans.json', serializable_plans)
    write_json(ROOT / 'assembly_report.json', {
        **report, 'source': str(source.resolve()), 'staging': str(STAGING),
        'retired_snapshot': str(SNAPSHOT), 'rendered_input': str(plan_file.resolve()),
        'outside_site14_frames': 32, 'outside_site14_pairs': 16,
        'old_site14_jpgs_archived': 6, 'source_photos_changed': 0,
    })
    # Revalidate the live Desktop again, proving that assembly was read-only.
    load_source(source)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--plans', type=Path)
    parser.add_argument('--photos-dir', type=Path)
    args = parser.parse_args()
    check(args.prepare_only != bool(args.plans), 'Choose exactly one: --prepare-only or --plans JSON')
    if args.prepare_only:
        prepare(args.source)
        report = read_json(ROOT / 'preparation_report.json')
    else:
        report = assemble(args.source, args.plans, args.photos_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
