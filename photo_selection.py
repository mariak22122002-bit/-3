"""Select approved photograph pairs for NIR-3 without loading analysis models.

The manifest is the only source of input membership and photo metadata. Image
files left in the directory, including earlier trials, are never auto-enrolled.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path


class SelectionError(ValueError):
    pass


STATUSES = {"confirmed", "pending", "rejected", "excluded"}


def photo_figure_filename(frame_id):
    """A flat, unique figure name even when the input photo is in a subfolder."""
    raw = str(frame_id)
    safe = re.sub(r"[^\w.-]+", "_", raw, flags=re.UNICODE).strip(".") or "frame"
    if safe != raw:
        safe += "_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return safe + ".png"


def image_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def photo_path(photos_dir, filename):
    base = Path(photos_dir).resolve()
    raw = Path(str(filename))
    if raw.is_absolute() or ".." in raw.parts or "\\" in str(filename):
        raise SelectionError(f"Недопустимый относительный путь фото: {filename}")
    resolved = (base / raw).resolve()
    if not resolved.is_relative_to(base):
        raise SelectionError(f"Фото находится вне папки photos: {filename}")
    return resolved


def _number(value, field, frame_id):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise SelectionError(f"{frame_id}: нет численного поля {field}") from None
    if not math.isfinite(n):
        raise SelectionError(f"{frame_id}: нечисловое поле {field}")
    return n


def validated_point_exceptions(manifest, point_ids):
    raw = manifest.get('point_exceptions', {})
    if not isinstance(raw, dict):
        raise SelectionError('point_exceptions должен быть объектом')
    out = {}
    for pid, item in raw.items():
        if pid not in point_ids or not isinstance(item, dict):
            raise SelectionError(f'{pid}: неизвестная точка исключения')
        if item.get('allowed_photo_numbers') != [1] or any(type(n) is not int for n in item['allowed_photo_numbers']):
            raise SelectionError(f'{pid}: требуется allowed_photo_numbers=[1]')
        if not isinstance(item.get('reason'), str) or not item['reason'].strip():
            raise SelectionError(f'{pid}: исключение требует непустого reason')
        auth = item.get('authorization')
        if not isinstance(auth, dict) or auth.get('origin') != 'explicit_user_review':
            raise SelectionError(f'{pid}: одиночный кадр требует explicit_user_review')
        out[pid] = item
    return out


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 2:
        raise SelectionError("Нужен photo_manifest.json schema_version=2")
    if not isinstance(manifest.get("dataset_id"), str) or not manifest["dataset_id"]:
        raise SelectionError("В реестре отсутствует dataset_id")
    frames = manifest.get("frames")
    if not isinstance(frames, list) or not frames:
        raise SelectionError("Реестр не содержит frames")
    exceptions = validated_point_exceptions(manifest, {f.get('point_id') for f in frames})
    pairs, ids, files = defaultdict(list), set(), set()
    for f in frames:
        fid = str(f.get("frame_id", ""))
        if not fid or fid in ids:
            raise SelectionError(f"Пустой или повторный frame_id: {fid}")
        ids.add(fid)
        if not f.get("point_id") or not f.get("pair_id"):
            raise SelectionError(f"{fid}: нужны point_id и pair_id")
        if type(f.get("photo_number")) is not int or f["photo_number"] not in (1, 2):
            raise SelectionError(f"{fid}: photo_number должен быть 1 или 2")
        filename = f.get("file")
        if not isinstance(filename, str) or not filename or filename in files:
            raise SelectionError(f"{fid}: пустое или повторное имя фото {filename}")
        files.add(filename)
        # Check the relative syntax before accessing any file.
        photo_path(Path.cwd(), filename)
        if f.get("review_status") not in STATUSES:
            raise SelectionError(f"{fid}: неизвестный review_status")
        if not isinstance(f.get("selected_for_analysis"), bool):
            raise SelectionError(f"{fid}: selected_for_analysis должен быть true/false")
        if f["selected_for_analysis"] and f["review_status"] != "confirmed":
            raise SelectionError(f"{fid}: выбран неподтверждённый кадр")
        sha = str(f.get("sha256", ""))
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise SelectionError(f"{fid}: отсутствует SHA-256 исходного файла")
        lat = _number(f.get("latitude"), "latitude", fid)
        lon = _number(f.get("longitude"), "longitude", fid)
        az = _number(f.get("azimuth"), "azimuth", fid)
        if not -90 <= lat <= 90 or not -180 <= lon <= 180 or not 0 <= az < 360:
            raise SelectionError(f"{fid}: неверные координаты или азимут")
        hfov = _number(f.get("hfov", 90), "hfov", fid)
        if not 0 < hfov < 180:
            raise SelectionError(f"{fid}: неверный угол кадра")
        pairs[str(f["pair_id"])].append(f)
    active_by_point = defaultdict(list)
    for pair_id, pair in pairs.items():
        a = pair[0]
        expected = exceptions.get(a['point_id'], {}).get('allowed_photo_numbers', [1, 2])
        if len(pair) != len(expected) or sorted(f['photo_number'] for f in pair) != expected:
            raise SelectionError(f"{pair_id}: требуется точный набор кадров {expected}; одиночный кадр только по явному исключению")
        if any(a["point_id"] != b["point_id"] for b in pair[1:]):
            raise SelectionError(f"{pair_id}: кадры относятся к разным точкам")
        if any(abs(float(a[k]) - float(b[k])) > 1e-8 for b in pair[1:] for k in ("latitude", "longitude")):
            raise SelectionError(f"{pair_id}: координаты двух кадров не совпадают")
        if any(a.get("panorama_id") != b.get("panorama_id") for b in pair[1:]):
            raise SelectionError(f"{pair_id}: два кадра сняты из разных панорам")
        if any(a["selected_for_analysis"] != b["selected_for_analysis"] for b in pair[1:]):
            raise SelectionError(f"{pair_id}: выбран только один кадр из пары")
        if a["selected_for_analysis"]:
            active_by_point[str(a["point_id"])].append(pair_id)
            for f in pair:
                for field in ("territory", "space", "function"):
                    if not str(f.get(field, "")).strip():
                        raise SelectionError(f"{f['frame_id']}: отсутствует {field}")
    duplicated = {p: v for p, v in active_by_point.items() if len(v) > 1}
    if duplicated:
        raise SelectionError(f"Для одной точки выбрано несколько вариантов: {duplicated}")
    return pairs


def read_manifest(path):
    p = Path(path)
    try:
        manifest = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SelectionError(f"Не удалось прочитать {p}: {exc}") from exc
    validate_manifest(manifest)
    return manifest


def verify_photos(frames, photos_dir):
    checked = []
    for f in frames:
        path = photo_path(photos_dir, f["file"])
        if not path.is_file():
            raise SelectionError(f"Нет фотографии: {path}")
        if image_sha256(path) != f["sha256"]:
            raise SelectionError(f"Файл изменился после просмотра: {f['file']}. Нужна проверка новой версии фото.")
        checked.append(str(path))
    return checked


def selected_frames(manifest):
    validate_manifest(manifest)
    def key(f):
        p = str(f["point_id"])
        digits = "".join(c for c in p if c.isdigit())
        return (int(digits) if digits else 10**9, p, str(f["pair_id"]), f["photo_number"])
    return sorted((f for f in manifest["frames"] if f["selected_for_analysis"]), key=key)


def selection_metadata(frame, source, exception=None):
    return {
        "Территория": frame["territory"], "Пространство": frame["space"],
        "Функция": frame["function"], "Точка": str(frame["point_id"]),
        "Направление": str(frame["photo_number"]), "Широта": float(frame["latitude"]),
        "Долгота": float(frame["longitude"]), "Координаты из": str(source),
        "Кадр": frame["frame_id"], "Вариант пары": frame["pair_id"],
        "Азимут, °": float(frame["azimuth"]), "Дата панорамы": frame.get("pano_date_month", ""),
        "Ссылка на панораму": frame.get("source_url", ""),
        "Статус подтверждения": frame["review_status"], "SHA-256 фото": frame["sha256"],
        "Формат набора": "Одиночный кадр" if exception else "Пара",
        "Причина исключения": exception['reason'] if exception else "",
    }


def load_photo_selection(manifest_path, photos_dir, verify_hashes=True):
    manifest = read_manifest(manifest_path)
    chosen = selected_frames(manifest)
    if not chosen:
        raise SelectionError("Нет подтверждённых выбранных пар. Сначала выгрузи решения из HTML и примени их.")
    if verify_hashes:
        verify_photos(chosen, photos_dir)
    photos = [f["file"] for f in chosen]
    meta = {f["file"]: selection_metadata(f, manifest_path, manifest.get('point_exceptions', {}).get(f['point_id'])) for f in chosen}
    pairs = validate_manifest(manifest)
    report = {
        "dataset_id": manifest["dataset_id"],
        "manifest_sha256": image_sha256(manifest_path),
        "selected_frames": len(chosen),
        "confirmed_pairs": sum(len(p) == 2 and all(f['selected_for_analysis'] for f in p) for p in pairs.values()),
        "confirmed_single_frames": sum(len(p) == 1 and p[0]['selected_for_analysis'] for p in pairs.values()),
        "confirmed_points": sum(all(f['selected_for_analysis'] for f in p) for p in pairs.values()),
        "total_pairs_in_registry": sum(len(p) == 2 for p in pairs.values()),
        "total_single_frames_in_registry": sum(len(p) == 1 for p in pairs.values()),
        "total_points_in_registry": len(pairs),
        "pending_pairs": sum(len(p) == 2 and any(f["review_status"] == "pending" for f in p) for p in pairs.values()),
        "pending_single_frames": sum(len(p) == 1 and p[0]['review_status'] == 'pending' for p in pairs.values()),
        "inactive_frames": len(manifest["frames"]) - len(chosen),
        "review_status_counts": dict(Counter(f["review_status"] for f in manifest["frames"])),
        "selected_files": photos,
    }
    return photos, meta, report


def export_points_csv(manifest, output_path):
    fields = ["Файл", "Координаты", "Территория", "Пространство", "Функция", "Точка", "Направление",
              "Широта", "Долгота", "Азимут, °", "Дата панорамы", "Кадр", "Вариант пары",
              "Статус подтверждения", "SHA-256 фото", "Формат набора", "Причина исключения"]
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
        writer.writeheader()
        for f in selected_frames(manifest):
            meta = selection_metadata(f, "photo_manifest.json", manifest.get('point_exceptions', {}).get(f['point_id']))
            row = {k: meta.get(k, "") for k in fields}
            row.update({"Файл": f["file"], "Координаты": f.get("source_url") or f"{f['latitude']}, {f['longitude']}"})
            writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description="Проверка выбора пар фотографий без запуска моделей")
    parser.add_argument("--manifest", default="photos/photo_manifest.json")
    parser.add_argument("--photos-dir", default="photos")
    parser.add_argument("--export-csv", help="Выгрузить согласованную таблицу выбранных фото")
    args = parser.parse_args()
    _, _, report = load_photo_selection(args.manifest, args.photos_dir)
    if args.export_csv:
        export_points_csv(read_manifest(args.manifest), args.export_csv)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
