# НИР-3: апробация метода оценки визуальной среды общественных пространств

Резервная копия рабочей папки `НИР3_тест` (Васильевский остров, Санкт-Петербург).
Что где лежит — в файле `Что_где_лежит.txt`.

## Чего нет в репозитории

GitHub не принимает файлы больше 100 МБ, поэтому сюда не загружены:

- `model/model.safetensors` (866 МБ) — веса нейросети сегментации Mask2Former (Swin-L, Mapillary Vistas, panoptic).
  Конфигурация модели в `model/` совпадает с моделью
  [facebook/mask2former-swin-large-mapillary-vistas-panoptic](https://huggingface.co/facebook/mask2former-swin-large-mapillary-vistas-panoptic):
  скачать оттуда файл `model.safetensors` и положить в папку `model/`.
- `Архив/результаты/results_v3_reviewed.zip` (119 МБ) — архив старых результатов версии 3; хранится только на компьютере.
