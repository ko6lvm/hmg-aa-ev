#!/system/bin/sh
# Early refusal for legacy direct-/system mods; LivePatch validates targets
# and chains when building outputs on /data.
for _old in aa.ev.model projection.tbt enhanced.projection enhanced.projection.universal; do
    if [ -d "/data/nemesis/backup/$_old" ]; then
        echo "uninstall legacy direct-edit package ($_old) first"
        exit 1
    fi
done
for _f in /system/app/HKMC_GPM.odex /system/lib/libautoreceiver_infobank.so; do
    if [ ! -s "$_f" ]; then
        echo "missing $_f"
        exit 1
    fi
done
exit 0
