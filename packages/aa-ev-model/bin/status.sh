#!/system/bin/sh
# aa.ev.model status, for the NEMESIS manager.
export PATH=/data/nemesis/bin:/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
export LD_LIBRARY_PATH=/vendor/lib:/system/lib

PKG_DIR=/data/nemesis/apps/aa.ev.model
FILES=$PKG_DIR/files
LPATCH=$FILES/lpatch
LPR=$FILES/libautoreceiver_infobank.so.lpr
LIB_LIVE=/system/lib/libautoreceiver_infobank.so
GPM_APK=/system/app/HKMC_GPM.apk
GPM_ODEX=/system/app/HKMC_GPM.odex
OFF_PROP=persist.gpm.ev.off
OFFLOAD_LOG=/data/nemesis/aa.ev.model.offload.log

file_md5() {
    local _line
    [ -s "$1" ] || { echo "missing"; return 1; }
    _line=$(md5 "$1" 2>/dev/null) || { echo "err"; return 1; }
    set -- $_line
    [ -n "$1" ] || { echo "err"; return 1; }
    echo "$1"
}

lib_is_ours() {
    local _out
    [ -s "$1" ] && [ -x "$LPATCH" ] && [ -s "$LPR" ] || return 1
    _out=$("$LPATCH" check "$LPR" "$1" 2>/dev/null) || return 1
    case "$_out" in
        *"status=APPLIED"*) return 0 ;;
        *) return 1 ;;
    esac
}

lib_is_base() {
    local _tmp="/data/nemesis/lib_status.$$.tmp"
    local _out
    local _rc=1
    [ -s "$1" ] && [ -x "$LPATCH" ] && [ -s "$LPR" ] || return 1
    trap 'rm -f /data/nemesis/lib_status.$$.tmp 2>/dev/null || true' EXIT
    rm -f "$_tmp" 2>/dev/null || true
    if cp -f "$1" "$_tmp" 2>/dev/null && dd if=/dev/zero bs=270 count=1 >> "$_tmp" 2>/dev/null; then
        _out=$("$LPATCH" check "$LPR" "$_tmp" 2>/dev/null) && {
            case "$_out" in
                *"status=PATCHABLE"*) _rc=0 ;;
            esac
        }
    fi
    rm -f "$_tmp" 2>/dev/null || true
    return "$_rc"
}

echo "== aa.ev.model =="
echo "id=aa.ev.model"
echo "off switch ($OFF_PROP): $(getprop $OFF_PROP 2>/dev/null)"
echo "live HKMC_GPM.apk:    $(file_md5 "$GPM_APK")"
echo "live HKMC_GPM.odex:   $(file_md5 "$GPM_ODEX")"
echo "live receiver lib:    $(file_md5 "$LIB_LIVE")"
if lib_is_ours "$LIB_LIVE"; then
    echo "receiver lib status:  APPLIED (aa.ev.model)"
elif lib_is_base "$LIB_LIVE"; then
    echo "receiver lib status:  PATCHABLE (Enhanced Phone Projection 3.x)"
else
    echo "receiver lib status:  OTHER"
fi

if [ -x /system/xbin/nemesis ]; then
    echo "-- livepatch status --"
    /system/xbin/nemesis livepatch status 2>&1 || true
fi

echo "-- tuning (persist.gpm.ev.*) --"
for _p in cap_mode nominal_wh soh_override use_energymap reserve_wh reserve_pct road_a road_b road_c precond_min_kw precond_window_s; do
    _v=$(getprop "persist.gpm.ev.$_p" 2>/dev/null)
    [ -n "$_v" ] && echo "  persist.gpm.ev.$_p=$_v"
done

echo "-- log copying --"
if [ -f "$OFFLOAD_LOG" ]; then
    _n=0
    while IFS= read -r _l || [ -n "$_l" ]; do
        eval "_r$((_n % 5))=\$_l"
        _n=$((_n + 1))
    done < "$OFFLOAD_LOG"
    _i=$((_n > 5 ? _n - 5 : 0))
    while [ "$_i" -lt "$_n" ]; do
        eval "echo \"\$_r$((_i % 5))\""
        _i=$((_i + 1))
    done
else
    echo "(no offload log)"
fi
