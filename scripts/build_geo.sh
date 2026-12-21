#!/bin/sh
# Simplify the local party boundaries for the web, keeping shared edges shared, and draw the
# regional party boundaries from them. Run after build_parties.py.
#   sh scripts/build_geo.sh
# Needs mapshaper: npm install --prefix .cache/tools mapshaper
set -e
cd "$(dirname "$0")/.."
MS=.cache/tools/node_modules/.bin/mapshaper
[ -x "$MS" ] || MS="npx --yes mapshaper"
$MS -i .cache/parties-raw.geojson \
  -clean \
  -simplify 1.2% keep-shapes \
  -filter-fields slug,region \
  -o docs/data/parties.geojson precision=0.0003 \
  -dissolve region \
  -o docs/data/regions.geojson precision=0.0003
ls -l docs/data/parties.geojson docs/data/regions.geojson
