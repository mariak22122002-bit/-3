"""Apply explicitly reviewed Kozhevennaya-territory decisions to its existing manifest only.

No JPG is removed or changed, no gallery is rebuilt, and no analysis is started.
Use --dry-run to validate the entire proposed application without writing files.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile

from build_gallery import manifest_fingerprint, read_json, sha256, validate_inputs

POINT_STATUSES = {'pending', 'confirmed', 'replace_point', 'change_direction', 'excluded'}
MUTABLE_FRAME_FIELDS = {'review_status', 'selected_for_analysis', 'user_comment'}


def same_metadata(a, b):
    """JSON numbers may round-trip as int/float; booleans are never numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_metadata(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_metadata(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def validated_update(manifest, context, review, photos_dir):
    """Return an update derived solely from trusted current manifest metadata."""
    frames, points = validate_inputs(manifest, context, photos_dir)
    point_ids = [p['point_id'] for p in points]
    fingerprint = manifest_fingerprint(manifest, context)
    if not isinstance(review, dict) or review.get('schema_version') != 2:
        raise ValueError('Нужен экспорт решений HTML, schema_version=2')
    if review.get('dataset_id') != manifest['dataset_id']:
        raise ValueError('dataset_id решений не совпадает с текущим реестром')
    if review.get('manifest_fingerprint') != fingerprint:
        raise ValueError('manifest_fingerprint решений не совпадает с текущим реестром и контекстом')
    if review.get('review_mode') != 'per_photo' or review.get('review_scope') != 'photos_only':
        raise ValueError('Нужен экспорт Кожевенной с индивидуальными решениями по кадрам (review_mode=per_photo)')
    incoming_points = review.get('points')
    if not isinstance(incoming_points, list) or len(incoming_points) != len(point_ids):
        raise ValueError('Экспорт должен содержать все точки текущего контекста')
    point_map = {p['point_id']: p for p in points}
    decisions = {}
    for item in incoming_points:
        if not isinstance(item, dict):
            raise ValueError('Решение точки должно быть объектом')
        pid = item.get('point_id')
        if pid not in point_map or pid in decisions:
            raise ValueError(f'Неизвестная или повторная точка: {pid}')
        point = point_map[pid]
        allowed = {'pending', 'replace_point', 'excluded'} if point['no_active_pair'] else POINT_STATUSES
        status, pair_id, comment = item.get('status'), item.get('selected_pair_id'), item.get('comment')
        if not isinstance(status, str) or status not in allowed:
            raise ValueError(f'{pid}: неизвестный или недоступный статус; без фотопары подтверждение запрещено')
        if not isinstance(comment, str):
            raise ValueError(f'{pid}: комментарий должен быть строкой')
        if pair_id is not None and (not isinstance(pair_id, str) or pair_id not in point['available_pair_ids']):
            raise ValueError(f'{pid}: неизвестная пара или пара другой точки')
        if status == 'confirmed' and pair_id is None:
            raise ValueError(f'{pid}: подтверждение без пары запрещено')
        decisions[pid] = {'point_id': pid, 'selected_pair_id': pair_id, 'status': status, 'comment': comment}
    if set(decisions) != set(point_ids):
        raise ValueError('Набор точек решений не совпадает с текущим контекстом')

    incoming_frames = review.get('frames')
    if not isinstance(incoming_frames, list) or len(incoming_frames) != len(frames):
        raise ValueError('Кадры экспорта не совпадают с текущим реестром')
    exported_frames = {}
    current_ids = {f['frame_id'] for f in frames}
    for incoming in incoming_frames:
        if not isinstance(incoming, dict):
            raise ValueError('Кадр экспорта должен быть объектом')
        fid = incoming.get('frame_id')
        if fid not in current_ids or fid in exported_frames:
            raise ValueError(f'Неизвестный или повторный кадр экспорта: {fid}')
        exported_frames[fid] = incoming
    updated = copy.deepcopy(manifest)
    # Preserve manifest ordering and every immutable metadata field verbatim.
    for frame in updated['frames']:
        fid = frame['frame_id']
        incoming = exported_frames[fid]
        for key, value in frame.items():
            if key not in MUTABLE_FRAME_FIELDS and (key not in incoming or not same_metadata(incoming[key], value)):
                raise ValueError(f'{fid}: в экспорте изменено или отсутствует поле {key}')
        decision = decisions[frame['point_id']]
        status = incoming.get('review_status')
        comment = incoming.get('user_comment')
        if status not in {'pending', 'confirmed', 'rejected'} or not isinstance(comment, str):
            raise ValueError(f'{fid}: неверный статус или комментарий кадра')
        selected = decision['status'] == 'confirmed' and decision['selected_pair_id'] == frame['pair_id']
        if selected and status != 'confirmed':
            raise ValueError(f'{fid}: подтверждение пары требует подтверждения каждого кадра')
        if decision['status'] == 'excluded' and status != 'rejected':
            raise ValueError(f'{fid}: исключённая точка должна исключать каждый кадр')
        if type(incoming.get('selected_for_analysis')) is not bool or incoming['selected_for_analysis'] != selected:
            raise ValueError(f'{fid}: selected_for_analysis противоречит решению точки')
        frame.update(review_status=status, selected_for_analysis=selected, user_comment=comment)
    updated['review_mode'] = 'per_photo'
    updated['review_scope'] = 'photos_only'
    updated['point_decisions'] = [decisions[pid] for pid in point_ids]
    updated['prior_point_decisions'] = [{'point_id': p['point_id'], 'status': p['previous_status'], 'comment': p['previous_comment']} for p in points if p['previous_status'] or p['previous_comment']]
    todos = []
    for point in points:
        decision = decisions[point['point_id']]
        if decision['status'] == 'replace_point':
            action = 'Найти и отдельно проверить другую точку; новая пара автоматически не выбирается.'
        elif decision['status'] == 'change_direction':
            action = 'Уточнить направления и отдельно проверить новую пару кадров.'
        elif point['no_active_pair'] and decision['status'] == 'pending':
            action = 'Разрешить пробел: активной фотопары для подтверждения нет.'
        else:
            continue
        todos.append({'point_id': point['point_id'], 'status': decision['status'], 'todo': action})
    return updated, {
        'dataset_id': manifest['dataset_id'], 'input_manifest_fingerprint': fingerprint,
        'updated_manifest_fingerprint': manifest_fingerprint(updated, context),
        'points': len(points), 'photo_frames': len(frames), 'photo_hashes_verified': len(frames),
        'confirmed_pairs': sum(d['status'] == 'confirmed' and point_map[pid]['photo_count'] == 2 for pid, d in decisions.items()),
        'confirmed_single_frames': sum(d['status'] == 'confirmed' and point_map[pid]['photo_count'] == 1 for pid, d in decisions.items()),
        'confirmed_points': sum(d['status'] == 'confirmed' for d in decisions.values()),
        'pending_pairs': sum(d['status'] in {'pending', 'replace_point', 'change_direction'} and point_map[pid]['photo_count'] == 2 for pid, d in decisions.items()),
        'pending_single_frames': sum(d['status'] in {'pending', 'replace_point', 'change_direction'} and point_map[pid]['photo_count'] == 1 for pid, d in decisions.items()),
        'selected_frames': sum(f['selected_for_analysis'] for f in updated['frames']),
        'excluded_points': [d['point_id'] for d in decisions.values() if d['status'] == 'excluded'],
        'camera_unavailable_points': [p['point_id'] for p in points if p['camera_unavailable']],
        'no_active_pair_points': [p['point_id'] for p in points if p['no_active_pair']],
        'frame_review_status_counts': {s: sum(f['review_status']==s for f in updated['frames']) for s in ('pending','confirmed','rejected')},
        'frame_comments': {f['frame_id']:f['user_comment'] for f in updated['frames'] if f['user_comment']},
        'todos': todos, 'photos_deleted': 0, 'photos_changed': 0,
        'gallery_rebuilt': False, 'analysis_started': False,
    }


def atomic_json(path, value):
    path = Path(path)
    handle, temporary = tempfile.mkstemp(prefix='.'+path.name+'.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


def apply_review(project_dir, decisions_path, dry_run=False):
    project, decisions_path = Path(project_dir).resolve(), Path(decisions_path).resolve()
    materials, photos = project/'материалы_фото', project/'photos'
    if not materials.resolve().is_relative_to(project):
        raise ValueError('Папка материалов должна находиться внутри выбранного проекта')
    manifest_path, context_path = materials/'photo_manifest.json', materials/'review_context.json'
    manifest, context, review = read_json(manifest_path), read_json(context_path), read_json(decisions_path)
    updated, report = validated_update(manifest, context, review, photos)
    report.update({
        'mode': 'dry_run' if dry_run else 'applied',
        'processed_at_utc': datetime.now(timezone.utc).isoformat(),
        'project_dir': str(project), 'decisions_file': str(decisions_path),
        'decisions_sha256': sha256(decisions_path),
        'report_path': str(materials/'applied_review_report.json'),
        'note': 'HTML не пересобрана. Её исходный отпечаток относится к состоянию до применения решений; повторное применение старого экспорта к изменённому реестру отклоняется.',
    })
    if dry_run:
        report['written_files'] = []
        return report
    archive_root = project/'архив фотос'
    if not archive_root.resolve().is_relative_to(project):
        raise ValueError('Архив должен находиться внутри выбранного проекта')
    archive = archive_root/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    archive.mkdir(parents=True, exist_ok=False)
    # Metadata and the exact review only. Original JPGs stay in photos unchanged.
    for source in (manifest_path, context_path):
        shutil.copy2(source, archive/source.name)
    shutil.copy2(decisions_path, archive/'Решения_Кожевенная.json')
    prior_report = materials/'applied_review_report.json'
    if prior_report.is_file():
        shutil.copy2(prior_report, archive/'previous_applied_review_report.json')
    report['archive_dir'] = str(archive)
    report['written_files'] = [str(manifest_path), str(prior_report)]
    # All validation and backup complete before updating the single source of truth.
    atomic_json(manifest_path, updated)
    atomic_json(prior_report, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-dir', required=True, type=Path)
    parser.add_argument('--decisions', required=True, type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        report = apply_review(args.project_dir, args.decisions, args.dry_run)
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(2, f'Не удалось применить решения: {exc}\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
