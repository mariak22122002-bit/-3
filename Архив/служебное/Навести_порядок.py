"""Наводит порядок в папке НИР3_тест: всё неактуальное переносится в папку «Архив».

Как запустить: закрой в VS Code старые ноутбуки (v2, v3, людность), открой этот файл и нажми ▶ (Run Python File)
в правом верхнем углу. Или в терминале: python3 Навести_порядок.py

Скрипт ничего не удаляет, только перекладывает. Список того, что куда перенесено, сохраняется в
«Архив/что_перенесено.txt». В конце скрипт сам уходит в архив.
"""
import shutil
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
ARCHIVE = BASE / "Архив"

# (что перенести, в какую папку архива)
MOVES = [
    # прежние версии алгоритма
    ("NIR3_visual_load_v2.ipynb", "ноутбуки прежних версий"),
    ("NIR3_visual_load_VSCode.ipynb", "ноутбуки прежних версий"),
    ("NIR3_visual_load_v3_до_весов.ipynb", "ноутбуки прежних версий"),
    ("NIR3_visual_load_v3.ipynb", "ноутбуки прежних версий"),
    ("NIR3_людность.ipynb", "ноутбуки прежних версий"),      # расчёт людности теперь внутри версии 4
    # этап подбора точек и фото (завершён 6 декабря)
    ("NIR3_подбор_точек.ipynb", "подбор точек и фото"),
    ("подбор_точек", "подбор точек и фото"),
    ("видимость_QGIS.py", "подбор точек и фото"),
    ("rebuild_photo_coverage.py", "подбор точек и фото"),
    ("Перестроить_карты_фото.command", "подбор точек и фото"),
    ("apply_review_decisions.py", "подбор точек и фото"),
    ("review_core.py", "подбор точек и фото"),
    ("архив фотос", "подбор точек и фото"),
    # прежние результаты (ответы нейросети из results_v3_reviewed/cache версия 4 найдёт и здесь)
    ("results", "результаты"),
    ("results.zip", "результаты"),
    ("results_v2", "результаты"),
    ("results_v2.zip", "результаты"),
    ("results_v3", "результаты"),
    ("results_v3_reviewed", "результаты"),
    ("results_v3_reviewed.zip", "результаты"),
    # служебное
    ("__pycache__", "служебное"),
    ("Claude outputs", "служебное"),   # копии файлов, которые приложение Claude сохранило при отправке в чат
]
KEEP = ["NIR3_visual_load_v4.ipynb", "photo_selection.py", "photos", "материалы_фото", "model", "osm_layers",
        "results_v4", "Что_где_лежит.txt", "Архив"]


def free_name(dest):
    """Если в архиве уже есть файл с таким именем — добавляем « (2)», « (3)»…"""
    if not dest.exists():
        return dest
    for i in range(2, 100):
        cand = dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if not cand.exists():
            return cand
    raise FileExistsError(dest)


def main():
    if not (BASE / "photos").is_dir() or not (BASE / "материалы_фото").is_dir():
        sys.exit(f"Похоже, скрипт лежит не в папке НИР3_тест ({BASE}). Ничего не перенесено.")
    log, missing = [], []
    for name, sub in MOVES:
        src = BASE / name
        if not src.exists():
            missing.append(name)
            continue
        dest = free_name(ARCHIVE / sub / name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        log.append(f"{name}  →  Архив/{sub}/{dest.name}")
        print("перенесено:", log[-1])
    ARCHIVE.mkdir(exist_ok=True)
    with open(ARCHIVE / "что_перенесено.txt", "a", encoding="utf-8") as f:
        f.write(f"\n{time.strftime('%Y-%m-%d %H:%M')}\n" + "\n".join(log) + "\n")
    print(f"\nГотово: перенесено {len(log)}." + (f" Уже не было на месте: {', '.join(missing)}." if missing else ""))
    other = sorted(p.name for p in BASE.iterdir()
                   if p.name not in KEEP and not p.name.startswith(".") and p.name != Path(__file__).name)
    if other:
        print("В корне остались ещё (не трогал, проверь сама):", ", ".join(other))
    me = Path(__file__).resolve()
    dest = free_name(ARCHIVE / "служебное" / me.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(me), str(dest))
    print("Сам скрипт перенесён в Архив/служебное.")


if __name__ == "__main__":
    main()
