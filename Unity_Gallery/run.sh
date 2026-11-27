#!/bin/sh
set -eu
GALLERY_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$GALLERY_ROOT"
exec /usr/bin/python3 -m unity_gallery "$@"
