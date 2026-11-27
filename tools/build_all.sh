#!/bin/sh
# Full build of the aa.ev.model NEMESIS 1.17 LivePatch deliverables:
#   1. patch the AA receiver library      -> dist/libautoreceiver_infobank.so + .lpr
#   2. build the energy-model template    -> dist/ev_batch.bin + EvModelTemplate.java
#   3. compile the GPM sender classes     -> gpm-ev/build/smali
#   4. patch GPM smali + build dex pack   -> build/gpm-smali + build/porter-pack
#   5. assemble full classes.dex check    -> dist/HKMC_GPM.classes.dex
#   6. build the NEMESIS LivePatch zip    -> dist/aa.ev.model.zip
set -e
cd "$(dirname "$0")/.."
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
export PY LPATCH
[ -f "$HOME/tools/env.sh" ] && . "$HOME/tools/env.sh"

echo "== 1. library patch =="
"$PY" tools/patch_library.py

echo "== 2. energy model template =="
"$PY" tools/build_ioniq5_model.py
if command -v protoc >/dev/null 2>&1; then
    protoc -I reference --decode=vem.VehicleEnergyModel vehicle_energy_model.proto \
        < dist/ev_model.bin > /dev/null
fi

echo "== 3. compile sender classes =="
sh gpm-ev/build.sh

echo "== 4. patch GPM smali + build LivePatch dex pack =="
"$PY" tools/patch_gpm_smali.py

echo "== 5. assemble classes.dex sanity check =="
if command -v smali >/dev/null 2>&1; then
    smali a -j 1 --api 18 -o dist/HKMC_GPM.classes.dex build/gpm-smali
else
    java -jar "$HOME/tools/dex-tools/smali-2.5.2.jar" a -j 1 -a 18 -o dist/HKMC_GPM.classes.dex build/gpm-smali
fi
rm -f dist/HKMC_GPM.apk

echo "== 6. NEMESIS 1.17 LivePatch package =="
sh packages/aa-ev-model/build.sh

echo
echo "built:"
md5sum dist/libautoreceiver_infobank.so dist/HKMC_GPM.classes.dex dist/aa.ev.model.zip
echo
echo "verify the package scripts: bash tools/test_package.sh"
