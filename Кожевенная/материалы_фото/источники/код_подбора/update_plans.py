"""Refresh actual-camera geometry while retaining explicit photographic heading corrections."""
from pathlib import Path
import subprocess, json
ROOT = Path(__file__).resolve().parent
read = lambda p: json.loads(p.read_text())
subprocess.run(['python3', str(ROOT/'build_selection.py')], check=True)
matches=read(ROOT/'matches_selected.json')
old={r['point_id']:r for r in read(ROOT/'plans.json')} if (ROOT/'plans.json').exists() else {}
needed=[m for m in matches if m.get('panorama_id') and (m['point_id'] not in old or old[m['point_id']]['panorama_id']!=m['panorama_id'])]
if needed:
    subset=ROOT/'geometry/matches_needing_heading_update.json'
    subset.write_text(json.dumps(needed,ensure_ascii=False,indent=2)+'\n')
    subprocess.run(['/Applications/QGIS.app/Contents/MacOS/python', str(ROOT/'geometry/camera_heading_recommendations.py'), '--matches', str(subset)], check=True, capture_output=True, text=True)
    old.update({r['point_id']:r for r in read(ROOT/'geometry/camera_heading_recommendations.json')['recommendations']})
overrides = read(ROOT/'heading_overrides.json') if (ROOT/'heading_overrides.json').exists() else {}
rows = [old[m['point_id']] for m in matches if m['point_id'] in old and old[m['point_id']]['panorama_id']==m.get('panorama_id')]
for row in rows:
    if row.get('selection_note'):
        row['reason'] = row['selection_note']
    correction = overrides.get(row['point_id'])
    if correction and correction['panorama_id'] == row['panorama_id']:
        row['headings'] = correction['headings']
        row['heading_status'] = 'visually_adjusted_to_actual_path'
        row['visual_heading_note'] = correction['reason']
        if not row['reason'].endswith(correction['reason']):row['reason'] += ' ' + correction['reason']
(ROOT/'plans.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
(ROOT/'geometry/camera_heading_recommendations.json').write_text(json.dumps({'camera_count':len(rows),'source_matches_file':'matches_selected.json','recommendations':rows},ensure_ascii=False,indent=2)+'\n')
print('PLANS', len(rows), 'OVERRIDES', [r['point_id'] for r in rows if r.get('heading_status')=='visually_adjusted_to_actual_path'])
