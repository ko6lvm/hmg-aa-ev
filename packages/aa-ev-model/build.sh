#!/bin/sh
# Build dist/aa.ev.model.zip (NEMESIS 1.17 LivePatch package).
#
# The package carries no Hyundai/Google APKs, ODEXes, or shared libraries:
#   files/porter/                          NEMESIS LivePatch dex pack (HKMC_GPM)
#   files/libautoreceiver_infobank.so.lpr  offset-verified lpatch recipe (EP 3.x -> ours)
#   files/lpatch                           prebuilt ARM lpatch (GPL-3.0; third_party/lpatch)
#   bin/lp-recv                            LivePatch exec tool applying the .lpr
# The .lpr recipe is verified here against EP 3.x's libautoreceiver_infobank.so.
set -e
cd "$(dirname "$0")/../.."
PY="${PY:-python3}"
if [ -z "${LPATCH:-}" ]; then
    if command -v qemu-arm-static >/dev/null 2>&1; then
        LPATCH="qemu-arm-static third_party/lpatch/lpatch"
    else
        mkdir -p build
        gcc -O2 -DHOST -o build/lpatch_host third_party/lpatch/lpatch.c
        LPATCH="build/lpatch_host"
    fi
fi
BASE=private/car-current-ep30
PACK_SRC=build/porter-pack
F=packages/aa-ev-model/files

for f in dist/libautoreceiver_infobank.so "$BASE/libautoreceiver_infobank.so" \
         "$PACK_SRC/ref/HKMC_GPM.zip" "$PACK_SRC/ref/HKMC_GPM.res" \
         third_party/lpatch/lpatch packages/aa-ev-model/bin/lp-recv; do
    [ -s "$f" ] || { echo "missing $f" >&2; exit 1; }
done

rm -rf "$F"
mkdir -p "$F"
"$PY" tools/patch_library.py "$BASE/libautoreceiver_infobank.so" dist/libautoreceiver_infobank.so "$F/libautoreceiver_infobank.so.lpr" >/dev/null

rm -f "$F/lib.pad" "$F/lib.check"
cp -f "$BASE/libautoreceiver_infobank.so" "$F/lib.pad"
dd if=/dev/zero bs=270 count=1 >> "$F/lib.pad" 2>/dev/null
$LPATCH apply "$F/libautoreceiver_infobank.so.lpr" "$F/lib.pad" "$F/lib.check" >/dev/null
cmp "$F/lib.check" "dist/libautoreceiver_infobank.so" || { echo "recipe for libautoreceiver_infobank.so does not rebuild it" >&2; exit 1; }
rm -f "$F/lib.pad" "$F/lib.check"

cp -f third_party/lpatch/lpatch "$F/lpatch"
chmod 755 "$F/lpatch" packages/aa-ev-model/bin/lp-recv packages/aa-ev-model/bin/status.sh packages/aa-ev-model/scripts/pre.sh packages/aa-ev-model/svc/evlog-offload.sh
cp -R "$PACK_SRC" "$F/porter"

out=dist/aa.ev.model.zip
rm -f "$out"
"$PY" -c '
import os, stat, zipfile
out = "dist/aa.ev.model.zip"
root = "packages/aa-ev-model"
items = ["NEMESIS.data", "bin", "files", "scripts", "svc"]
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for item in items:
        p = os.path.join(root, item)
        if os.path.isfile(p):
            paths = [p]
        else:
            paths = []
            for dp, _, fns in os.walk(p):
                for fn in sorted(fns):
                    paths.append(os.path.join(dp, fn))
            paths.sort()
        for fp in paths:
            rel = os.path.relpath(fp, root)
            st = os.stat(fp)
            zi = zipfile.ZipInfo(rel, (2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (stat.S_IMODE(st.st_mode) | stat.S_IFREG) << 16
            with open(fp, "rb") as f:
                zf.writestr(zi, f.read())
'
echo "built $out"
md5sum "$out"
