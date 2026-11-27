#!/bin/sh
# Host tests: the preconditioning logic (NavProto + PrecondCore with a fake
# vehicle and journal, plain JVM), the EV log row (EvDriveLog, SenderRowTest;
# android.jar plus small Log/SystemClock shims in test/shim), the EV log
# aggregation, folder cap and buffered writer (EvLogTest), and the 4.1/8.1
# capacity scaling (ScaleTest).
#   sh gpm-ev/test/run.sh          (VERBOSE=1 to see the EvPrecond log lines)
set -e
cd "$(dirname "$0")/.."
PKG=com/google/android/projection/protocol
OUT=build/test-classes
rm -rf "$OUT"
mkdir -p "$OUT"
javac -nowarn -d "$OUT" \
    src/$PKG/NavProto.java src/$PKG/PrecondCore.java test/PrecondTest.java
java -cp "$OUT" com.google.android.projection.protocol.PrecondTest

# EvDriveLog rows on the JVM (car services absent -> all unknown), EvRowAgg
# and EvLogger, and the charge curve/table capacity scaling (scaleTemplate)
if [ -z "$ANDROID_HOME" ] && [ -f "$HOME/tools/env.sh" ]; then
    . "$HOME/tools/env.sh"
fi
if [ -n "$ANDROID_HOME" ] && [ -f "$ANDROID_HOME/platforms/android-19/android.jar" ]; then
    ANDROID_JAR="$ANDROID_HOME/platforms/android-19/android.jar"
elif [ -f "$HOME/tools/android-sdk/usr/share/java/com.android.android-23.jar" ]; then
    ANDROID_JAR="$HOME/tools/android-sdk/usr/share/java/com.android.android-23.jar"
else
    echo "android.jar not found" >&2
    exit 1
fi
SOUT=build/test-sender
rm -rf "$SOUT"
mkdir -p "$SOUT"
javac -nowarn -d "$SOUT" -cp "$ANDROID_JAR" \
    test/shim/android/util/Log.java test/shim/android/os/SystemClock.java \
    src/$PKG/EvModelSender.java src/$PKG/EvModelTemplate.java src/$PKG/EvLogger.java \
    src/$PKG/EvCar.java src/$PKG/EvDriveLog.java src/$PKG/EvRowAgg.java \
    src/$PKG/NavProto.java src/$PKG/PrecondCore.java src/$PKG/Precond.java \
    stubs/$PKG/SensorSource.java stubs/com/hkmc/cluster/NavigationCluster.java \
    stubs/com/hkmc/cluster/NavigationClusterListener.java test/SenderRowTest.java \
    test/ScaleTest.java test/EvLogTest.java
java -cp "$SOUT:$ANDROID_JAR" \
    com.google.android.projection.protocol.SenderRowTest
java -cp "$SOUT:$ANDROID_JAR" \
    com.google.android.projection.protocol.EvLogTest
java -cp "$SOUT:$ANDROID_JAR" \
    com.google.android.projection.protocol.ScaleTest
