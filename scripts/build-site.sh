#!/usr/bin/env sh
# Build the static Netlify site into dist/: landing page at /, dashboard at /app/, installer at /install.sh.
set -eu
cd "$(dirname "$0")/.."
rm -rf dist
mkdir -p dist/app dist/assets
cp site/* dist/
cp -r web/. dist/app/
cp web/favicon.svg dist/
cp web/assets/* dist/assets/
cp install.sh dist/
echo "built dist/"
