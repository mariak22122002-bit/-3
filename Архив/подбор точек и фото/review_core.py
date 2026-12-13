"""Apply a revision-2 gallery export to a local, verified photo manifest."""
from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from photo_selection import SelectionError, read_manifest, validate_manifest, verify_photos, export_points_csv, selected_frames

CONFIRMED = {"confirmed"}
EXCLUDED = {"excluded", "removed", "remove_point"}
PENDING = {"pending", "unreviewed", "replace_point", "change_direction"}


def _verify_exported_frames(decisions, manifest):
    exported = decisions.get("frames")
    if exported is None and isinstance(decisions.get("manifest"), dict):
        exported = decisions["manifest"].get("frames")
    if exported is None:
        return
    if not isinstance(exported, list):
        raise SelectionError("frames экспорта должен быть списком")
    current = {f["frame_id"]: f for f in manifest["frames"]}
    seen = set()
    identity = ("point_id", "pair_id", "photo_number", "file", "sha256", "panorama_id", "latitude", "longitude", "azimuth")
    for f in exported:
        fid = f.get("frame_id")
        if fid not in current or fid in seen:
            raise SelectionError(f"Неизвестный или повторный frame_id в экспорте: {fid}")
        seen.add(fid)
        for k in identity:
            if k in f and f[k] != current[fid].get(k):
                raise SelectionError(f"{fid}: экспорт относится к другой версии кадра (поле {k})")


def apply_decisions(manifest, decisions, photos_dir):
    pairs = validate_manifest(manifest)
    if decisions.get("schema_version") != 2:
        raise SelectionError("Нужен экспорт новой HTML с schema_version=2")
    if decisions.get("dataset_id") != manifest["dataset_id"]:
        raise SelectionError("dataset_id экспорта не совпадает с установленным набором фото")
    points = decisions.get("points")
    if not isinstance(points, list):
        raise SelectionError("Экспорт не содержит список points")
    _verify_exported_frames(decisions, manifest)
    updated = copy.deepcopy(manifest)
    by_point = {}
    for f in updated["frames"]:
        by_point.setdefault(str(f["point_id"]), []).append(f)
    seen, summary = set(), []
    for p in points:
        point_id = str(p.get("point_id", ""))
        if point_id not in by_point or point_id in seen:
            raise SelectionError(f"Неизвестная или повторная точка в решениях: {point_id}")
        seen.add(point_id)
        status = p.get("status")
        selected_pair = p.get("selected_pair_id") or None
        if status not in CONFIRMED | EXCLUDED | PENDING:
            raise SelectionError(f"{point_id}: неизвестное решение {status}")
        if selected_pair is not None and (selected_pair not in pairs or pairs[selected_pair][0]["point_id"] != point_id):
            raise SelectionError(f"{point_id}: выбран неизвестный вариант пары {selected_pair}")
        if status in CONFIRMED and selected_pair is None:
            raise SelectionError(f"{point_id}: подтверждение требует selected_pair_id")
        for f in by_point[point_id]:
            chosen = status in CONFIRMED and f["pair_id"] == selected_pair
            f["selected_for_analysis"] = chosen
            if chosen:
                f["review_status"] = "confirmed"
            elif status in CONFIRMED | EXCLUDED:
                f["review_status"] = "rejected"
            elif f["review_status"] != "rejected":
                f["review_status"] = "pending"
            f["user_comment"] = str(p.get("comment", ""))
        summary.append({"point_id": point_id, "status": status, "selected_pair_id": selected_pair if status in CONFIRMED else None})
    validate_manifest(updated)
    chosen = selected_frames(updated)
    # Check every frame that would enter analysis before writing either file.
    verify_photos(chosen, photos_dir)
    updated["review_applied_at_utc"] = datetime.now(timezone.utc).isoformat()
    updated["review_exported_at_utc"] = decisions.get("exported_at_utc", "")
    previous = {p["point_id"]: p for p in updated.get("point_decisions", [])}
    previous.update({p["point_id"]: p for p in summary})
    updated["point_decisions"] = list(previous.values())
    return updated, {
        "dataset_id": updated["dataset_id"], "decisions_received": len(points),
        "selected_frames": len(chosen), "selected_pairs": len(chosen) // 2,
        "confirmed_points": [p["point_id"] for p in summary if p["status"] in CONFIRMED],
        "excluded_points": [p["point_id"] for p in summary if p["status"] in EXCLUDED],
        "pending_points": [p["point_id"] for p in summary if p["status"] in PENDING],
        "all_selected_photo_hashes_valid": True,
    }


def _atomic_write(path, data):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def main():
    parser = argparse.ArgumentParser(description="Применить решения по парам из новой HTML")
    parser.add_argument("--decisions", required=True)
    parser.add_argument("--photos-dir", default="photos")
    parser.add_argument("--manifest", help="По умолчанию <photos-dir>/photo_manifest.json")
    parser.add_argument("--csv", help="По умолчанию points_primorskaya.csv рядом с папкой photos")
    parser.add_argument("--dry-run", action="store_true", help="Проверить решения и фото без записи")
    args = parser.parse_args()
    photos_dir = Path(args.photos_dir)
    manifest_path = Path(args.manifest) if args.manifest else photos_dir / "photo_manifest.json"
    csv_path = Path(args.csv) if args.csv else photos_dir.parent / "points_primorskaya.csv"
    decisions = json.loads(Path(args.decisions).read_text(encoding="utf-8-sig"))
    updated, report = apply_decisions(read_manifest(manifest_path), decisions, photos_dir)
    report["dry_run"] = args.dry_run
    if not args.dry_run:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = manifest_path.with_name(manifest_path.stem + ".before_review_" + stamp + ".json")
        backup.write_bytes(manifest_path.read_bytes())
        if csv_path.exists():
            csv_path.with_name(csv_path.stem + ".before_review_" + stamp + csv_path.suffix).write_bytes(csv_path.read_bytes())
        # Stage the CSV before the manifest replacement so validation never
        # leaves an updated manifest paired with an old generated CSV.
        descriptor, temp_csv = tempfile.mkstemp(prefix=csv_path.name + ".", suffix=".tmp", dir=csv_path.parent)
        os.close(descriptor)
        try:
            export_points_csv(updated, temp_csv)
            _atomic_write(manifest_path, (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            os.replace(temp_csv, csv_path)
        finally:
            if os.path.exists(temp_csv):
                os.unlink(temp_csv)
        report.update(manifest=str(manifest_path), csv=str(csv_path), backup=str(backup))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
