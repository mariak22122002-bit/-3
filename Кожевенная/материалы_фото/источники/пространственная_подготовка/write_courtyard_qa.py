from pathlib import Path
import json,hashlib,urllib.parse
from datetime import datetime,timezone
W=Path(__file__).resolve().parent.parent
rendered={p['point_id']:p for p in json.load((W/'rendered.json').open())};OUT=W/'qa_review_courtyard.json'
def base(key):
 p=rendered[key];photos=[]
 for ph in p['photos']:
  f=W/'staging/Кожевенная/photos'/ph['file'];sha=hashlib.sha256(f.read_bytes()).hexdigest();assert sha==ph['sha256'],(key,ph['file'])
  photos.append({k:ph[k] for k in ('photo_number','file','sha256','azimuth')})
 return {'point_id':key,'panorama_id':p['panorama_id'],'camera_coordinates_lon_lat':[p['longitude'],p['latitude']],'reviewed_photo_sha256':{str(ph['photo_number']):ph['sha256'] for ph in photos},'reviewed_photos':photos,'reviewed_qa_contact':f'qa/{key}.jpg','full_jpgs_inspected':True,'needs_rerender':False,'needs_new_camera':False,'needs_position_replacement':False,'needs_technical_replacement':False,'user_approval_granted':False,'confirmed_by_user':False,'technical_flags':{'file_sha_matches_rendered':True,'image_resolution_1280x720':True,'projection_artifact_seen':False,'fixed_HFOV_90':True},'recommendations':[]}
raw=json.load((W/'network/K23.json').open())['data'];arrows=raw['Annotation']['Thoroughfares']
def rec(az,reason,priority):
 t=min(arrows,key=lambda t:abs((t['Direction'][0]-az+180)%360-180));u=t['Connection']['href'];oid=urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)['oid'][0]
 return {'kind':'fetch_and_visually_check_neighbor','priority':priority,'source_arrow_azimuth':round(t['Direction'][0]%360,4),'neighbor_panorama_id':oid,'source_connection_url':u,'image_verified':False,'proposed_headings':None,'candidate_coordinates':None,'reason':reason}
k23=base('K23');k23.update(review_result='replace_camera_required',needs_new_camera=True,needs_position_replacement=True,notes=[
 'Кадр1 (77.2097°) показывает парковочную часть двора: справа близкий серебристый автомобиль закрывает часть среды, в середине свободная асфальтовая площадка, вдали хозяйственный корпус и деревья.',
 'Кадр2 (257.2097°) почти целиком занят закрытой дверью, стеной и металлическим козырьком на расстоянии нескольких шагов. Сквозной арки или прохода в центре этого кадра не видно.',
 'Следовательно, это позиция вплотную к входной двери, а не проходная пара «вперёд/назад». Поворот на другую ось не подтверждён изображениями; для новой полноценной пары предпочтительна соседняя камера дальше от фасада внутри двора.',
 'Data.Point пересекает OSM-контур здания136791761. Фото при этом показывает наружную дверь и двор, поэтому положение нельзя интерпретировать как интерьер или придумывать область видимости внутри здания. Нужна новая реальная позиция с повторной проверкой обеих фотографий.',
 'Оба полных JPG и контактный лист просмотрены; SHA256 совпадают с rendered.json. Ошибок проекции или декодирования не обнаружено.'
],point_review_warning='Обратный кадр почти целиком занят близкой входной дверью и стеной; текущая пара не раскрывает внутренний проход двора. Требуется соседняя камера дальше от фасада.',quality_warning='Обратный кадр почти целиком занят входной дверью и стеной.',recommendations=[
 rec(97.2449307,'Сосед в направлении открытой части двора: отходит от близкой входной двери и может дать обзор вдоль прохода. По ссылке направление известно, координаты и фото не проверены; после Data.Point пересчитать сдвиг и исключить попадание в корпус.',1),
 rec(131.7688549,'Сосед к юго-востоку, в сторону поворота внутреннего проезда вдоль жилого фасада. Возможны близкие припаркованные машины; проверить пару, не назначать автоматически.',2)
])
k26=base('K26');k26.update(review_result='compare_nearby_historical_camera_due_vehicle_occlusion',needs_new_camera=True,needs_position_replacement=False,notes=[
 'Обе фотографии действительно направлены в противоположные стороны вдоль внутреннего дворового проезда. Жилой фасад расположен с одной стороны, деревья и парковка — с другой. Это не съёмка из середины внешней улицы.',
 'Кадр1 (114.4623°): большой близкий синий грузовик перекрывает нижнюю часть фасада и правый передний план; слева близкий легковой автомобиль и ряд парковки. Дальняя часть проезда видна.',
 'Кадр2 (294.4623°): близкий тёмный внедорожник занимает значительную часть правого переднего плана; за ним читается ряд парковки и длинный внутренний проход. Пешеходная ось кадра выбрана осмысленно.',
 'Пара геометрически соответствует задаче, но крупные машины закрывают существенную часть среды. Исключение транспорта из расчёта не восстановит скрытые поверхности, поэтому оправдано сравнение с известным ближайшим августовским2023кандидатом. Смена нужна из-за перекрытий, не ради одинакового года.',
 'Камера2023 из history расположена приблизительно в4.69м от выбранной2025камеры и в11.77м от исходной целиK26. Её фото пока не получены и не просмотрены; улучшение не утверждается.',
 'Оба полных JPG и контактный лист просмотрены; SHA256 совпадают с rendered.json. Ошибок проекции или декодирования не обнаружено. Тип носителя камеры по одному году съёмки не устанавливался.'
],point_review_warning='В обоих ракурсах близко припаркованные машины закрывают часть среды: в первом крупный синий грузовик, во втором внедорожник. Желательно сравнить с ближайшей камерой августа2023; если она хуже, текущую пару можно предложить с этой оговоркой.',quality_warning='Близкий грузовик в прямом кадре и внедорожник в обратном перекрывают часть дворовой среды.',recommendations=[{
 'kind':'compare_historical_candidate','priority':1,'neighbor_panorama_id':'1254217314_626542184_23_1692967592','source':'K26.Annotation.HistoricalPanoramas.Point','candidate_coordinates':[30.25456189,59.921917640000004],'candidate_date':'2023-08','coordinate_status':'Annotation candidate, not independently fetched Data.Point','distance_from_selected_camera_m':4.69,'shift_from_original_target_m':11.77,'image_verified':False,'proposed_headings':[114.4623,294.4623],'reason':'Сравнить ту же часть внутреннего проезда в летней съёмке; принять только если пара действительно уменьшает перекрытия близкими машинами и не упирается в стену.'
}])
# Keep reviewer text readable without altering identifiers or numeric evidence.
import re
def clean(x):
 if isinstance(x,str):return re.sub(r'(?<=[А-Яа-яЁё])(?=\d)|(?<=\d)(?=[А-Яа-яЁё])',' ',x)
 if isinstance(x,list):return [clean(y) for y in x]
 if isinstance(x,dict):return {k:clean(v) for k,v in x.items()}
 return x
out=clean({'schema_version':1,'territory':'Кожевенная','review_scope':'visual_photo_QA_not_user_approval','reviewed_at_utc':datetime.now(timezone.utc).isoformat(),'source_plans':'plans.json','source_rendered':'rendered.json','point_reviews':[k23,k26]})
OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n');print(OUT)
for p in out['point_reviews']:print(p['point_id'],p['review_result'],p['reviewed_photo_sha256'])
