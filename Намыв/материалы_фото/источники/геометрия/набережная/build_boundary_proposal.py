#!/usr/bin/env python3
"""Read-only source audit and provisional completed-promenade geometry.

Run with QGIS Python and PROJ_DATA=/Applications/QGIS.app/Contents/Resources/qgis/proj.
Writes only next to this script. No photo availability or exact visibility is inferred.
"""
import hashlib
import json
import math
import sqlite3
from pathlib import Path

from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform, unary_union

ROOT = Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
OUT = Path(__file__).resolve().parent
TO_M = Transformer.from_crs(4326, 32636, always_xy=True).transform
TO_W = Transformer.from_crs(32636, 4326, always_xy=True).transform
PARK_ID = 1389294341
CORE_IDS = [1419130434, 1420724633, 1420724632, 1540847449, 1540847450]
MARGIN = 3.0


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def unpack(blob):
    return wkb.loads(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(blob[3] >> 1) & 7]:])


def gpkg(path):
    with sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True) as con:
        table, column, srid = con.execute('SELECT table_name,column_name,srs_id FROM gpkg_geometry_columns').fetchone()
        assert srid == 4326
        return {fid: transform(TO_M, unpack(blob)) for fid, blob in con.execute(f'SELECT fid,"{column}" FROM "{table}"')}


def export(path, features, metric=False):
    fc = {'type': 'FeatureCollection', 'name': path.stem, 'coordinate_reference_system': 'EPSG:32636' if metric else 'EPSG:4326', 'features': []}
    if metric:
        fc['crs'] = {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::32636'}}
    for props, geom in features:
        fc['features'].append({'type': 'Feature', 'properties': props, 'geometry': mapping(geom if metric else transform(TO_W, geom))})
    write(path, fc)


def main():
    original = gpkg(ROOT / 'Территории для апробации.gpkg')[12]
    points = gpkg(ROOT / 'Точки съемки_Намыв.gpkg')
    green = read(ROOT / 'vasileostrovsky_green.geojson')['features']
    park = next(transform(TO_M, shape(f['geometry'])) for f in green if f['properties'].get('osm_id') == PARK_ID)
    roads = read(ROOT / 'vasileostrovsky_roads.geojson')['features']
    by_id = {f['properties']['osm_id']: f for f in roads}
    core = []
    for osm_id in CORE_IDS:
        f = by_id[osm_id]
        coords = f['geometry']['coordinates']
        if osm_id == 1419130434:
            # North endpoint is the meeting of the upper and lower promenade.
            # South endpoint is the explicit park edge node, before the extension.
            coords = coords[2:16]
        geom = transform(TO_M, LineString(coords))
        role = 'upper_longitudinal' if osm_id == 1419130434 else 'lower_longitudinal' if osm_id == 1420724633 else 'cross_connection'
        props = {**f['properties'], 'segment_id': str(osm_id) + '_core', 'role': role,
                 'eligible_completed_network': True, 'length_m': round(geom.length, 3),
                 'node_count': len(coords), 'completion_evidence': 'mapped_paved_footway_in_or_along_mapped_park',
                 'photo_verification': 'pending_root_photo_comparison'}
        core.append((props, geom))
    main_coords = by_id[1419130434]['geometry']['coordinates']
    contextual = [
        ({'segment_id': '1419130434_south_pending', 'osm_id': 1419130434, 'highway': 'footway', 'surface': 'asphalt', 'role': 'south_continuation_pending', 'eligible_completed_network': False, 'reason': 'mapped footway continues beyond mapped park; completed landscaping requires photo evidence'}, transform(TO_M, LineString(main_coords[:3]))),
        ({'segment_id': '1419130434_north_access', 'osm_id': 1419130434, 'highway': 'footway', 'surface': 'asphalt', 'role': 'north_inland_access', 'eligible_completed_network': False, 'reason': 'turns inland from promenade toward boulevard; not waterfront longitudinal path'}, transform(TO_M, LineString(main_coords[15:]))),
    ]
    for osm_id in [1419130429, 1419130408]:
        f = by_id[osm_id]
        contextual.append(({**f['properties'], 'segment_id': str(osm_id) + '_landward', 'role': 'landward_sidewalk_or_access', 'eligible_completed_network': False, 'reason': 'landward side of carriageway/access branch, outside mapped park; preserve separately for camera classification'}, transform(TO_M, shape(f['geometry']))))
    for props, geom in contextual:
        props['length_m'] = round(geom.length, 3)
        props['node_count'] = len(geom.coords)
    network = unary_union([g for _, g in core])
    vehicle_roads = []
    for f in roads:
        props = f['properties']
        g = transform(TO_M, shape(f['geometry']))
        if props.get('highway') not in ['footway', 'path', 'pedestrian', 'steps', 'cycleway', 'corridor', 'bridleway'] and g.intersects(original.buffer(60)):
            vehicle_roads.append((props, g.intersection(original.buffer(60))))
    # A mapping-tolerance envelope is distinct from a surveyed pavement boundary.
    envelope = unary_union([park, network.buffer(MARGIN, cap_style=2, join_style=2)]).intersection(original)
    assert park.difference(original).area < .01
    assert envelope.is_valid and not envelope.is_empty
    exported = [
        ({'boundary_id': 'original_fid12', 'role': 'source_reference', 'source_fid': 12, 'area_m2': round(original.area, 3)}, original),
        ({'boundary_id': 'completed_park_core', 'role': 'mapped_landuse_core', 'osm_id': PARK_ID, 'source_fid': 12, 'area_m2': round(park.area, 3), 'status': 'proposal_pending_photo_crosscheck'}, park),
        ({'boundary_id': 'completed_territory_candidate', 'role': 'proposed_completed_extent', 'osm_id': PARK_ID, 'source_fid': 12, 'area_m2': round(envelope.area, 3), 'path_mapping_margin_m': MARGIN, 'status': 'proposal_pending_photo_crosscheck', 'note': 'Mapped park plus mapped promenade footways with 3 m technical margin, clipped to original polygon; no visibility sectors used.'}, envelope),
        ({'boundary_id': 'original_area_outside_candidate', 'role': 'archive_outside_proposed_extent', 'source_fid': 12, 'area_m2': round(original.difference(envelope).area, 3), 'note': 'Exclusion from the study extent does not label every square metre construction.'}, original.difference(envelope)),
    ]
    for metric, suffix in [(False, 'EPSG4326'), (True, 'EPSG32636')]:
        export(OUT / f'completed_pedestrian_network_{suffix}.geojson', core, metric)
        export(OUT / f'contextual_network_{suffix}.geojson', contextual, metric)
        export(OUT / f'boundary_proposal_{suffix}.geojson', exported, metric)
        export(OUT / f'completed_territory_candidate_{suffix}.geojson', [exported[2]], metric)
        export(OUT / f'vehicle_roads_reference_{suffix}.geojson', vehicle_roads, metric)
    routes, queries = [], []
    for props, g in core + contextual[:1]:
        route = {**props, 'coordinates': list(transform(TO_W, g).coords), 'start': list(transform(TO_W, Point(g.coords[0])).coords)[0], 'end': list(transform(TO_W, Point(g.coords[-1])).coords)[0]}
        routes.append(route)
        count = math.ceil(g.length / 25)
        for j in range(count + 1):
            d = min(j * 25, g.length)
            lon, lat = TO_W(*g.interpolate(d).coords[0])
            queries.append({'query_id': props['segment_id'] + '_%02d' % j, 'segment_id': props['segment_id'], 'eligible_completed_network': props['eligible_completed_network'], 'longitude': lon, 'latitude': lat, 'distance_along_m': round(d, 3), 'role': 'seed_for_exhaustive_camera_graph_search'})
    write(OUT / 'completed_network_queries.json', {'status': 'query_seeds_only_not_a_sample_of_photos', 'step_m': 25, 'method': 'Use these seeds to enter panorama coverage; then traverse all walking graph connections, deduplicate panorama ids and examine every camera in the network. Fixed query spacing cannot prove exhaustive panorama coverage.', 'routes': routes, 'queries': queries})
    source_files = [ROOT / 'Территории для апробации.gpkg', ROOT / 'Точки съемки_Намыв.gpkg', *[ROOT / f'vasileostrovsky_{k}.geojson' for k in ['roads', 'green', 'water', 'buildings']]]
    cameras = {'N09': Point(*TO_M(30.1935103, 59.9319147)), 'N11': Point(*TO_M(30.19155934, 59.93300044))}
    audit = {
        'status': 'analytical_proposal_pending_photo_comparison',
        'coordinate_reference_system': 'EPSG:4326', 'measurement_crs': 'EPSG:32636',
        'source_fid': 12, 'source_hashes': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files},
        'source_area_m2': round(original.area, 3), 'mapped_park_osm_id': PARK_ID,
        'mapped_park_area_m2': round(park.area, 3), 'park_outside_source_area_m2': round(park.difference(original).area, 6),
        'proposed_area_m2': round(envelope.area, 3), 'outside_proposed_area_m2': round(original.difference(envelope).area, 3),
        'core_network_feature_count': len(core), 'core_network_length_m': round(sum(g.length for _, g in core), 3),
        'core_network_noded_part_count': len(network.geoms) if hasattr(network, 'geoms') else 1,
        'routes': [{k: v for k, v in p.items()} for p, _ in core + contextual],
        'original_point_in_candidate': {f'N{i:02d}': envelope.covers(g) for i, g in points.items() if 5 <= i <= 11},
        'confirmed_camera_check': {pid: {'within_mapped_park': park.covers(g), 'distance_to_park_m': round(g.distance(park), 3), 'within_candidate': envelope.covers(g), 'distance_to_core_network_m': round(g.distance(network), 3)} for pid, g in cameras.items()},
        'vehicle_road_reference_count': len(vehicle_roads),
        'vehicle_road_centerline_length_inside_candidate_m': round(sum(g.intersection(envelope).length for _, g in vehicle_roads), 6),
        'camera_road_contrast': {pid: {'distance_to_core_network_m': round(g.distance(network), 3), 'distance_to_nearest_vehicle_road_m': round(min(g.distance(v) for _, v in vehicle_roads), 3)} for pid, g in {**cameras, 'N08_original': points[8], 'N10_original': points[10]}.items()},
        'north_transition_evidence': {'park_cap_coordinates': [[30.1900118, 59.9338555], [30.1905407, 59.9336992]], 'upper_lower_paths_junction': [30.190655, 59.9336367], 'northern_original_points': 'N05,N06,N07 are outside mapped park and candidate; nearby service 1548272586 is tagged sand, so not added to completed network.'},
        'south_continuation': {'length_m': round(contextual[0][1].length, 3), 'length_outside_source_m': round(contextual[0][1].difference(original).length, 3), 'status': 'requires_photo_verification_before_adding_to_territory', 'coordinates': list(transform(TO_W, contextual[0][1]).coords)},
        'classification_guidance': {'distance_m': 'Distances are to mapped path centerlines. Export both strict five-route core and excluded contextual branches.', 'technical_candidate_distance_m': 6, 'high_confidence_near_path_m': 3, 'limitations': 'Distance threshold alone cannot distinguish a sidewalk camera from a carriageway camera. Confirm walking metadata and images; do not mark vehicle-only graph cameras eligible merely because they fall inside polygon.', 'panorama_exhaustiveness': 'Traverse every available walking graph connection inside/near core network. Query seeds do not establish that every camera has been found.'},
        'boundary_basis': ['Mapped park polygon, not visibility or photo direction sectors.', 'Mapped paved pedestrian routes and three cross connections inside/along that park.', '3 m path margin is provisional cartographic tolerance, not surveyed pavement width.', 'No expansion is needed to include the mapped lower longitudinal walkway: entire mapped park is within original polygon.', 'Southern footway continuation is exported separately; OSM footway tag alone does not prove completed landscaping.'],
        'files_written_scope': str(OUT),
    }
    write(OUT / 'boundary_audit.json', audit)
    print(json.dumps({k: audit[k] for k in ['status', 'source_area_m2', 'mapped_park_area_m2', 'proposed_area_m2', 'core_network_feature_count', 'core_network_length_m', 'core_network_noded_part_count', 'confirmed_camera_check', 'south_continuation']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
