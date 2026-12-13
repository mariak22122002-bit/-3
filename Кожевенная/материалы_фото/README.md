# Перенос решений Кожевенной в смешанную подборку

`transfer_review.py` обрабатывает именно полученное решение: 24 подтверждённые пары, K22 исключена, K26 требует поворота с комментарием «нужно развернуть камеру больше на двор». Старый установленный проект только читается. Скрипт создаёт новую папку результата, существующую не затирает.

Входы:

- `--old-project` — исходная установленная `Кожевенная`, с `photos` и `материалы_фото`.
- `--review` — реальный `Решения_Кожевенная.json` пользователя.
- `--new-pairs` — нормализованный JSON ниже; обязательна K26 с новым pair_id, дополнительные точки — K27 и далее.
- `--candidate-photos` — папка реальных новых JPG; имена совпадают с `frames[].file`.
- `--output-project` — ещё не существующая папка результата.
- `--copy-source-materials` — дополнительно копирует `материалы_фото/источники` из v1. Новые `metadata_path` копируются и без этого флага.
- `--dataset-id` — необязательный новый ID. По умолчанию формируется `kozhevennaya_v2_<digest>`.

```json
{
  "pairs": [
    {
      "point": {
        "point_id": "K26",
        "source_fid": null,
        "point_origin": "assistant_added_courtyard_candidate",
        "site_id": 18,
        "space": "Жилой двор Кожевенная линия, 25 / Косая линия, 24",
        "function": "Двор",
        "original_longitude": 30.25475,
        "original_latitude": 59.921965,
        "reason": "Новые ракурсы по замечанию пользователя",
        "quality_warning": ""
      },
      "frames": ["два полных frame-объекта прежнего schema_version=2"],
      "metadata_path": "/абсолютный/путь/к/реальным_метаданным_панорамы.json"
    }
  ],
  "source_files": [
    {
      "source": "/необязательный/дополнительный/файл",
      "relative_path": "источники/путь_внутри_материалов.json"
    }
  ]
}
```

`frames` — настоящие объекты, как в исходном manifest: `frame_id`, `pair_id`, `point_id`, `photo_number`, JPG basename, SHA-256, размеры1280×720, hfov90, pitch0, координаты исходной позиции и реальной камеры, смещение, источник, panorama_id, дата и остальные метаданные. Для K26 — например `pair_id=K26_R2`, `frame_id=K26_R2_1/2`. Имена файлов можно повторить относительно старой K26, потому что прежние фото этой точки архивируются. Имена подтверждённых фото повторять нельзя.

У новых точек K27+ должны быть `source_fid=null`, `point_origin=assistant_added_waterfront_candidate`, полные исходные координаты предложенной позиции, site_id, space и function. В HTML они подписываются «Добавленная точка набережной» и «Предложенная позиция».

Если передан `metadata_path`, скрипт сверяет panorama_id, фактические координаты Data.Point и source_image_id с кадрами. Оба кадра должны иметь одинаковое относительное `source_metadata_file` — туда метаданные копируются. Абсолютный metadata_path предпочтителен; относительный ищется от папки JSON, текущей директории и папки над candidate_photos.

Пример команды из корня workspace:

```sh
python3 output/kozhevennaya_revision/gallery/transfer_review.py \
  --old-project '/Users/mariak/Desktop/Для НИР-3/НИР3_тест/Кожевенная' \
  --review '/Users/mariak/Downloads/Решения_Кожевенная.json' \
  --new-pairs output/kozhevennaya_revision/candidates_rendered.json \
  --candidate-photos output/kozhevennaya_revision/candidate_photos \
  --output-project output/kozhevennaya_revision/gallery/staging/Кожевенная \
  --copy-source-materials
```

Чистая функция для собственного сборщика root:

```python
manifest, context, report, archive = merge_data(
    base_manifest, base_context, review, old_photos_dir, new_pairs,
    review_file=review_path,
)
```

Она проверяет старый экспорт по fingerprint и исходным SHA-256, но не проверяет новые файлы до их сборки. После собственной сборки обязательно запустить `build_gallery.validate_inputs(manifest, context, photos_dir)`, `photo_selection.verify_photos(manifest['frames'], photos_dir)` и smoke по готовому HTML.

Результат сохраняет 48 утверждённых кадров целиком, включая идентификаторы, файлы, все метаданные, хэши, индивидуальные отзывы и selected_for_analysis=true. K22 остаётся в context со статусом excluded, selected_pair_id=null и без активных кадров. Старые K22/K26 JPG и точные старые метаданные/решения уходят в `архив фотос/до_замечаний_v1`.

У K26 старое замечание показывается в истории, новая пара начинается с pending и пустым новым комментарием. K27+ тоже pending. Новый dataset_id и fingerprint изолируют старый localStorage/JSON; первое открытие и следующий экспорт уже содержат все сохранённые подтверждения, повторно импортировать старый JSON в новый HTML не нужно. Один подтверждённый кадр новой пары сохраняется как индивидуальное решение, но для анализа выбираются оба только после подтверждения всей пары.

Проверки:

```sh
python3 output/kozhevennaya_revision/gallery/check_mixed_transfer.py \
  --old-project '/Users/mariak/Desktop/Для НИР-3/НИР3_тест/Кожевенная' \
  --review '/Users/mariak/Downloads/Решения_Кожевенная.json' \
  --audit output/kozhevennaya_revision/gallery/mixed_transfer_smoke_audit.json

python3 output/kozhevennaya_revision/gallery/smoke_review.py \
  --html '<новый проект>/материалы_фото/Кожевенная_фото_для_одобрения.html'
```

Тест смешанного состояния использует только временные копии реальных v1 JPG, чтобы проверить перенос и второй экспорт. Эти тестовые фотографии не являются новыми кандидатами и удаляются вместе с временной папкой. Код не запускает анализ и не меняет Desktop.
