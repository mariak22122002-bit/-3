#!/bin/zsh
set -euo pipefail
nir_photo_project="${0:A:h}"
export QT_QPA_PLATFORM=offscreen
export PROJ_DATA=/Applications/QGIS.app/Contents/Resources/qgis/proj
export GDAL_DATA=/Applications/QGIS.app/Contents/Resources/qgis/gdal
/Applications/QGIS.app/Contents/MacOS/python "$nir_photo_project/rebuild_photo_coverage.py" --manifest "$nir_photo_project/материалы_фото/photo_manifest.json"
