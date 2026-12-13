"""Combine cached source matches and explicitly selected, verified camera replacements."""
from pathlib import Path
from datetime import datetime, timezone
import json, math

ROOT = Path(__file__).resolve().parent
read = lambda p: json.loads(p.read_text())
dump = lambda p, value: p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')

def distance(a, b):
    dx = math.radians(a[0] - b[0]) * math.cos(math.radians((a[1]+b[1])/2))
    dy = math.radians(a[1] - b[1])
    return 6371008.8 * math.hypot(dx, dy)

def main():
    initial = {r['point_id']: r for r in read(ROOT/'matches_initial.json')}
    assignments = read(ROOT/'selected_assignments.json') if (ROOT/'selected_assignments.json').exists() else {}
    selected, changes = [], []
    for target in read(ROOT/'original_points.json'):
        key = target['point_id']
        match = initial.get(key)
        assignment = assignments.get(key, {})
        oid = assignment.get('panorama_id') or (match or {}).get('panorama_id') or target.get('known_panorama_id')
        if not oid:
            if match: selected.append(match)
            continue
        source = ROOT/'network/metadata'/f'{oid}.json'
        if not source.exists():
            if match: selected.append(match)
            continue
        raw = read(source)
        actual = raw['data']['Data']
        assert oid == actual['panoramaId']
        lon, lat = actual['Point']['coordinates'][:2]
        row = dict(target, panorama_id=oid, longitude=lon, latitude=lat,
                   metadata_file=str(source.relative_to(ROOT)),
                   pano_date_month=datetime.fromtimestamp(actual['timestamp'], timezone.utc).strftime('%Y-%m'),
                   shift_m_approx=round(distance([lon, lat], [target['original_longitude'], target['original_latitude']]), 2))
        if match:
            row['initial_nearest_panorama_id'] = match.get('panorama_id')
            row['initial_nearest_shift_m'] = match.get('shift_m_approx')
        if assignment:
            row['selection_note'] = assignment['reason']
            changes.append(dict(point_id=key, initial_nearest_panorama_id=(match or {}).get('panorama_id'),
                                proposed_panorama_id=oid, reason=assignment['reason']))
        elif target.get('source') == 'assistant_added_courtyard_candidate':
            row['selection_note'] = 'Новая предложенная позиция внутри пользовательской границы жилого двора. Координаты реальной камеры получены из Data.Point.'
        selected.append(row)
    dump(ROOT/'matches_selected.json', selected)
    dump(ROOT/'camera_selection_changes.json', changes)
    groups = {}
    for r in selected:
        if r.get('panorama_id'): groups.setdefault(r['panorama_id'], []).append(r['point_id'])
    print('MATCHES', len(selected), 'UNIQUE', len(groups), 'DUPLICATES', {k:v for k,v in groups.items() if len(v)>1})

if __name__ == '__main__': main()
