#!/bin/bash
# Host-side sandbox test of the aa.ev.model NEMESIS 1.17 LivePatch package.
#
# Runs scripts/pre.sh, bin/lp-recv, bin/status.sh, and svc/evlog-offload.sh
# under literal KitKat mksh R47 (~/tools/mksh-r47/mksh) against a fake head-unit
# filesystem:
#   1. pre.sh accepts clean stock/LivePatch targets
#   2. pre.sh refuses legacy direct-/system backups or missing targets
#   3. bin/lp-recv patches EP 3.x libautoreceiver_infobank.so -> exact payload
#   4. bin/lp-recv returns exit 10 (pass-through) when already APPLIED
#   5. bin/lp-recv refuses stock/unknown library without leaving partial output
#   6. bin/lp-recv accepts EP 3.x lib with varied per-build 0x1c4160..0x1c4173
#   7. bin/status.sh reports APPLIED, PATCHABLE, and OTHER cleanly
#   8. package contents, NEMESIS.data 1.2 limits, and untouched ARM lpatch
#   9. EV-log offload to an opted-in USB drive
#
# Run from the repo root after packages/aa-ev-model/build.sh.

set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
T=/tmp/opencode/pkgtest
rm -rf "$T"
mkdir -p "$T"

PRIV=private/car-current-ep30
STOCK_LIB=private/car-neev-260507/libautoreceiver_infobank.so
SUM_BASE_LIB=73cd4845c594b7853a322f4af8c3f5f1
SUM_PAY_LIB=$(md5sum dist/libautoreceiver_infobank.so | cut -d' ' -f1)
SUM_ARM_LPATCH=be4a186a1c92d0d82e50040a496b753f

if [ -x "$HOME/tools/mksh-r47/mksh" ]; then
    SH_BIN="$HOME/tools/mksh-r47/mksh"
elif [ -x /tmp/mksh_root/usr/bin/mksh ]; then
    SH_BIN=/tmp/mksh_root/usr/bin/mksh
else
    SH_BIN=/bin/bash
fi

mkdir -p build
if [ ! -x build/lpatch_host ]; then
    gcc -O2 -DHOST -o build/lpatch_host third_party/lpatch/lpatch.c
fi

md5_of() { md5sum "$1" | cut -d' ' -f1; }

setup_sandbox() {
    local S="$1"
    rm -rf "$S"
    mkdir -p "$S/system/app" "$S/system/lib" "$S/system/xbin" "$S/system/bin" \
             "$S/data/nemesis/apps/aa.ev.model" "$S/data/nemesis/bin" \
             "$S/storage/usb0"
    cp "private/car-neev-260507/HKMC_GPM.apk" "$S/system/app/HKMC_GPM.apk"
    echo "MOCK_STOCK_ODEX" > "$S/system/app/HKMC_GPM.odex"
    cp "$PRIV/libautoreceiver_infobank.so" "$S/system/lib/libautoreceiver_infobank.so"
    cp release/NEMESIS.data "$S/storage/usb0/NEMESIS.data"

    # Copy package into sandbox, rewriting /system, /data, /storage, /mnt in text scripts.
    ( cd packages/aa-ev-model && find . -type f -print0 ) | while IFS= read -r -d '' f; do
        mkdir -p "$S/data/nemesis/apps/aa.ev.model/$(dirname "$f")"
        case "$f" in
            ./files/*) cp "packages/aa-ev-model/$f" "$S/data/nemesis/apps/aa.ev.model/$f" ;;
            *) sed "s|/system/|$S/system/|g; s|/data/|$S/data/|g; s|/storage/|$S/storage/|g; s|/mnt/|$S/mnt/|g" \
                "packages/aa-ev-model/$f" > "$S/data/nemesis/apps/aa.ev.model/$f" ;;
        esac
    done
    chmod 755 "$S/data/nemesis/apps/aa.ev.model/bin/lp-recv" \
              "$S/data/nemesis/apps/aa.ev.model/bin/status.sh" \
              "$S/data/nemesis/apps/aa.ev.model/scripts/pre.sh" \
              "$S/data/nemesis/apps/aa.ev.model/svc/evlog-offload.sh"
    if ! command -v qemu-arm-static >/dev/null 2>&1; then
        cp -f build/lpatch_host "$S/data/nemesis/apps/aa.ev.model/files/lpatch"
        chmod 755 "$S/data/nemesis/apps/aa.ev.model/files/lpatch"
    fi

    cat > "$S/system/xbin/nemesis" <<'EOF'
#!/bin/bash
if [ "$1" = livepatch ] && [ "$2" = status ]; then
    echo "wrapper=1 safe=0"
    echo "/system/app/HKMC_GPM.odex mounted"
    echo "/system/lib/libautoreceiver_infobank.so mounted"
fi
exit 0
EOF
    cat > "$S/data/nemesis/bin/md5" <<'EOF'
#!/bin/bash
md5sum "$1"
EOF
    cat > "$S/system/bin/getprop" <<'EOF'
#!/bin/bash
[ "$1" = persist.gpm.ev.cap_mode ] && echo soh
exit 0
EOF
    cat > "$S/system/bin/am" <<'EOF'
#!/bin/bash
echo "$*" >> "$(dirname "$0")/../../toast.log"
exit 0
EOF
    cat > "$S/system/bin/sleep" <<'EOF'
#!/bin/bash
exit 0
EOF
    cat > "$S/system/bin/ls" <<'EOF'
#!/bin/bash
if [ "$1" = -l ] && [ -f "$2" ]; then
    echo "-rw-r--r-- root root $(/usr/bin/stat -c %s "$2") 2026-10-29 00:00 ${2##*/}"
    exit 0
fi
[ "$1" = -l ] && exit 1
exec /bin/ls "$@"
EOF
    chmod +x "$S/system/xbin/nemesis" "$S/data/nemesis/bin/md5" "$S/system/bin/getprop" \
             "$S/system/bin/am" "$S/system/bin/sleep" "$S/system/bin/ls"

    local _t
    for _t in cp mv rm rmdir mkdir chmod chown cmp grep touch cat sync md5sum dirname date dd; do
        ln -sf "$(command -v "$_t")" "$S/system/bin/$_t"
    done
}

run_pkg() {
    local S="$1"; shift
    ( cd "$S/data/nemesis/apps/aa.ev.model" && \
        PATH="$S/system/xbin:$S/system/bin:$S/data/nemesis/bin:$PATH" \
        "$SH_BIN" "$@" 2>&1 )
}

pass=0 fail=0
check() {
    if [ "$2" = 0 ]; then pass=$((pass+1)); echo "ok: $1";
    else fail=$((fail+1)); echo "FAIL: $1"; fi
}

echo "=== 1. pre.sh accepts clean stock/LivePatch targets ==="
S=$T/s1
setup_sandbox "$S"
run_pkg "$S" scripts/pre.sh > "$T/s1.pre.log" 2>&1
check "pre.sh succeeds on clean targets" $?

echo "=== 2. pre.sh refuses legacy direct-/system backups and missing targets ==="
for _old in aa.ev.model projection.tbt enhanced.projection enhanced.projection.universal; do
    S=$T/s2_$_old
    setup_sandbox "$S"
    mkdir -p "$S/data/nemesis/backup/$_old"
    run_pkg "$S" scripts/pre.sh > "$T/s2_$_old.log" 2>&1
    [ $? -ne 0 ]
    check "pre.sh refuses leftover backup/$_old" $?
done
S=$T/s2_missing
setup_sandbox "$S"
rm -f "$S/system/app/HKMC_GPM.odex"
run_pkg "$S" scripts/pre.sh > "$T/s2_missing.log" 2>&1
[ $? -ne 0 ]
check "pre.sh refuses missing HKMC_GPM.odex" $?

echo "=== 3. bin/lp-recv patches EP 3.x lib -> exact payload ==="
S=$T/s3
setup_sandbox "$S"
run_pkg "$S" bin/lp-recv "$S/system/lib/libautoreceiver_infobank.so" "$T/s3.out.so" > "$T/s3.log" 2>&1
check "lp-recv exits 0 on EP 3.x base" $?
[ "$(md5_of "$T/s3.out.so")" = "$SUM_PAY_LIB" ]
check "lp-recv output matches dist/libautoreceiver_infobank.so" $?

echo "=== 4. bin/lp-recv returns exit 10 when already APPLIED ==="
run_pkg "$S" bin/lp-recv "$T/s3.out.so" "$T/s4.out.so" > "$T/s4.log" 2>&1
[ $? -eq 10 ]
check "lp-recv exits 10 (pass-through) on already-applied lib" $?
[ ! -e "$T/s4.out.so" ]
check "lp-recv does not write output on pass-through" $?

echo "=== 5. bin/lp-recv refuses stock or unknown library ==="
cp "$STOCK_LIB" "$T/s5.stock.so"
run_pkg "$S" bin/lp-recv "$T/s5.stock.so" "$T/s5.out.so" > "$T/s5.log" 2>&1
[ $? -eq 1 ]
check "lp-recv refuses unpatched stock lib (rc=1)" $?
[ ! -e "$T/s5.out.so" ]
check "lp-recv leaves no partial output on refusal" $?

echo "=== 6. bin/lp-recv handles varied per-build 0x1c4160..0x1c4173 ==="
cp "$PRIV/libautoreceiver_infobank.so" "$T/s6.in.so"
python3 -c '
p = "'"$T"'/s6.in.so"
b = bytearray(open(p, "rb").read())
b[0x1c4160:0x1c4174] = b"\x11\x22\x33\x44" * 5
open(p, "wb").write(b)
'
run_pkg "$S" bin/lp-recv "$T/s6.in.so" "$T/s6.out.so" > "$T/s6.log" 2>&1
check "lp-recv exits 0 on varied per-build literal pool" $?
python3 -c '
a = open("'"$T"'/s6.in.so", "rb").read()
b = open("'"$T"'/s6.out.so", "rb").read()
assert len(b) == len(a) + 270
assert b[0x1c4160:0x1c4174] == a[0x1c4160:0x1c4174]
'
check "lp-recv preserves per-build 0x1c4160..0x1c4173 bytes" $?

echo "=== 7. bin/status.sh in PATCHABLE, APPLIED, and OTHER states ==="
S=$T/s7
setup_sandbox "$S"
run_pkg "$S" bin/status.sh > "$T/s7.base.log" 2>&1
grep -q "PATCHABLE (Enhanced Phone Projection 3.x)" "$T/s7.base.log" && grep -q "persist.gpm.ev.cap_mode=soh" "$T/s7.base.log"
check "status.sh reports PATCHABLE + tuning props" $?
cp "$T/s3.out.so" "$S/system/lib/libautoreceiver_infobank.so"
run_pkg "$S" bin/status.sh > "$T/s7.applied.log" 2>&1
grep -q "APPLIED (aa.ev.model)" "$T/s7.applied.log" && grep -q "wrapper=1 safe=0" "$T/s7.applied.log"
check "status.sh reports APPLIED + livepatch status" $?
cp "$STOCK_LIB" "$S/system/lib/libautoreceiver_infobank.so"
run_pkg "$S" bin/status.sh > "$T/s7.other.log" 2>&1
grep -q "receiver lib status:  OTHER" "$T/s7.other.log"
check "status.sh reports OTHER on stock lib" $?

echo "=== 8. package contents & NEMESIS 1.2 descriptor checks ==="
[ "$(md5_of packages/aa-ev-model/files/lpatch)" = "$SUM_ARM_LPATCH" ]
check "files/lpatch is the untouched freestanding ARM binary" $?
! python3 -m zipfile -l dist/aa.ev.model.zip | grep -E '\.(apk|so|odex|dex)([[:space:]]|$)' >/dev/null
check "package zip ships no APK/so/odex/dex" $?
python3 - <<'EOF'
import re, zipfile
z = zipfile.ZipFile("dist/aa.ev.model.zip")
names = set(z.namelist())
for req in [
    "NEMESIS.data", "bin/lp-recv", "bin/status.sh", "scripts/pre.sh",
    "svc/evlog-offload.sh", "files/lpatch", "files/libautoreceiver_infobank.so.lpr",
    "files/porter/ref/HKMC_GPM.zip", "files/porter/ref/HKMC_GPM.res",
    "files/porter/patched/HKMC_GPM/com/google/android/projection/protocol/SensorSource.smali",
    "files/porter/patched/HKMC_GPM/com/google/android/projection/service/GalConnectionSession$4.smali",
    "files/porter/patched/HKMC_GPM/com/google/android/projection/service/GalConnectionSession.smali",
    "files/porter/patched/HKMC_GPM/com/google/android/projection/service/GalReceiverService.smali",
    "files/porter/patched/HKMC_GPM/com/google/android/projection/service/StartReceiver.smali",
]:
    assert req in names, f"missing {req}"
assert not any("GpmNaviTBTManager.smali" in n for n in names), "must not touch GpmNaviTBTManager"
nd = z.read("NEMESIS.data").decode("utf-8")
assert "version=1.2\n" in nd
assert "os=NEEV*.USA.*.V015.012.260507\n" in nd
assert "depends=usb-handler@>=1.17,enhanced.projection@>=3.0,!wireless.carplay.aa\n" in nd
for line in nd.splitlines():
    if line.startswith("short-desc="):
        v = line.split("=", 1)[1].strip('"')
        assert len(v) <= 64, f"short-desc too long: {len(v)}"
    if line.startswith("detailed-desc="):
        v = line.split("=", 1)[1].strip('"')
        assert len(v) <= 256, f"detailed-desc too long: {len(v)}"

# Porter Names.TOK treats any bare 0x7fxxxxxx literal as an R.* resource ID when res is non-empty.
import io
res_ids = {
    line.split()[1].lower()
    for line in z.read("files/porter/ref/HKMC_GPM.res").decode("utf-8").splitlines()
    if len(line.split()) >= 2
}
ref_zip = zipfile.ZipFile(io.BytesIO(z.read("files/porter/ref/HKMC_GPM.zip")))
ref_names = set(ref_zip.namelist())
tok_re = re.compile(r"(?<![A-Za-z0-9_])(0x7f[0-9a-fA-F]{6})(?![A-Za-z0-9_])")
prefix = "files/porter/patched/HKMC_GPM/"
for n in sorted(names):
    if not (n.startswith(prefix) and n.endswith(".smali")):
        continue
    rel = n[len(prefix):]
    txt = z.read(n).decode("utf-8")
    if rel not in ref_names:
        hits = [m.group(1) for m in tok_re.finditer(txt) if m.group(1).lower() not in res_ids]
        assert not hits, f"unmapped 0x7fxxxxxx literal in added class {rel}: {hits}"
    else:
        ref_lines = set(ref_zip.read(rel).decode("utf-8").splitlines())
        for line in txt.splitlines():
            if line not in ref_lines:
                hits = [m.group(1) for m in tok_re.finditer(line) if m.group(1).lower() not in res_ids]
                assert not hits, f"unmapped 0x7fxxxxxx literal in modified {rel}: {hits}"
EOF
check "package zip structure, LivePatch 1.2 descriptor, and length limits ok" $?

echo "=== 9. EV-log offload ==="
S=$T/s9
setup_sandbox "$S"
EV="$S/data/data/com.google.android.projection.sink/files/evlog"
mkdir -p "$EV" "$S/storage/usb1/egmp-aa-ev-logs"
printf '# egmp-aa-ev-log v1\nt_s,soc_half_pct\n0,92\n5,92\n' > "$EV/egmp-NEEV-20261029-001.csv"
run_offload() {
    ( cd "$S/data/nemesis/apps/aa.ev.model" && EVLOG_PASSES=${PASSES:-1} \
        PATH="$S/system/xbin:$S/system/bin:$S/data/nemesis/bin:$PATH" \
        "$SH_BIN" svc/evlog-offload.sh 2>&1 )
}
run_offload > "$T/s9.1.log"
cmp "$EV/egmp-NEEV-20261029-001.csv" "$S/storage/usb1/egmp-aa-ev-logs/egmp-NEEV-20261029-001.csv" >/dev/null 2>&1
check "log copied to the opted-in drive" $?
[ ! -e "$S/storage/usb0/egmp-aa-ev-logs" ] && [ "$(ls "$S/storage/usb0")" = NEMESIS.data ]
check "drive without egmp-aa-ev-logs/ untouched" $?
! ls -a "$S/storage/usb1/egmp-aa-ev-logs" | grep -q '\.tmp$'
check "no temp file left" $?
run_offload > "$T/s9.2.log"
[ "$(grep -c 'copied ' "$S/data/nemesis/aa.ev.model.offload.log")" = 1 ]
check "unchanged log not copied again" $?
echo "10,91" >> "$EV/egmp-NEEV-20261029-001.csv"
run_offload > "$T/s9.3.log"
cmp "$EV/egmp-NEEV-20261029-001.csv" "$S/storage/usb1/egmp-aa-ev-logs/egmp-NEEV-20261029-001.csv" >/dev/null 2>&1
check "grown log copied again" $?
grep -q "1 copied to the USB drive" "$S/toast.log" 2>/dev/null
check "pop-up after copying" $?
rm -f "$S/toast.log"
echo "15,91" >> "$EV/egmp-NEEV-20261029-001.csv"
PASSES=3 run_offload > /dev/null
[ "$(grep -c TOAST "$S/toast.log" 2>/dev/null)" = 1 ]
check "one pop-up per insertion across passes" $?

echo
echo "passed: $pass, failed: $fail"
[ "$fail" = 0 ]
