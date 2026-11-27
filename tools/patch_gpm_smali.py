#!/usr/bin/env python3
"""Apply EV smali edits onto stock HKMC_GPM ref smali and emit a NEMESIS 1.17 LivePatch dex pack.

Extracts private/car-current-ep30/porter-ref/HKMC_GPM.zip into build/gpm-smali,
installs the compiled gpm-ev classes, applies zero-conflict hooks (never
touching any method modified by Enhanced Phone Projection 3.x), and writes
build/porter-pack/{ref,patched/HKMC_GPM} for NEMESIS LivePatch engine=dex:

  SensorSource.smali (untouched by EP 3.x):
    1. init(): force fuelTypes={10 (ELECTRIC)} and evConnectors={4 (COMBO_1), 1 (J1772)}
       unless persist.gpm.ev.off=1.
    2. init(): register sensor 23 and start EvModelSender unless persist.gpm.ev.off=1.
    3. shutdown(): stop EvModelSender before nativeShutdown().
    4. sendRawMessage([B)I: raw AA message send via nativeReportDiagnosticsData.
    5. shutdown(): stop Precond before nativeShutdown().

  GalConnectionSession$4.smali (EP 3.x edits only onNextTurnDistance):
    6. onNextTurn(String, int, int, byte[], int, int): intercept p3 == 0x21
       (NAVDUMP from our libautoreceiver_infobank.so pre-hook), forward p1 to
       Precond.onNavDump(p1) + log NAVDUMP, and return before GpmNaviTBTManager.
    7. onStatus(I): call Precond.onNavStatus(p1) after d.ao(p1) validation.

  GalConnectionSession.smali (EP 3.x edits only <init>):
    8. clearSession(): call Precond.stop() on AA session teardown.

  GalReceiverService.smali (EP 3.x edits only setOemNaviGuidance):
    9. onCreate(): call EvDriveLog.start() and Precond.onSessionStart(this).
   10. onDestroy(): call EvDriveLog.flush().

  StartReceiver.smali (untouched by EP 3.x):
   11. onReceive(Context, Intent): call EvDriveLog.start().

Idempotent: rebuilds build/gpm-smali and build/porter-pack from scratch and
fails loudly if any anchor is not found exactly once.
"""

import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF_DIR = ROOT / "private/car-current-ep30/porter-ref"
REF_ZIP = REF_DIR / "HKMC_GPM.zip"
REF_RES = REF_DIR / "HKMC_GPM.res"
NEW_SMALI = ROOT / "gpm-ev/build/smali"
BUILD_TREE = ROOT / "build/gpm-smali"
PACK_DIR = ROOT / "build/porter-pack"

SENSOR_SOURCE = "com/google/android/projection/protocol/SensorSource.smali"
SESSION_LISTENER = "com/google/android/projection/service/GalConnectionSession$4.smali"
SESSION = "com/google/android/projection/service/GalConnectionSession.smali"
START_RECEIVER = "com/google/android/projection/service/StartReceiver.smali"
GAL_SERVICE = "com/google/android/projection/service/GalReceiverService.smali"

EVLOG = "Lcom/google/android/projection/protocol/EvDriveLog;"
PRECOND = "Lcom/google/android/projection/protocol/Precond;"
MARK = "EV patch"

# --- Edit 1: replace the UNKNOWN fuel/connector arrays in init() -----------
INIT_ARRAYS_OLD = """\
    :cond_5
    move-object v0, p0

    move v1, p1

    move-wide v2, p2

    move v4, p5

    move-object v5, p6

    move-object v6, p7

    invoke-direct/range {v0 .. v6}, Lcom/google/android/projection/protocol/SensorSource;->nativeInit(IJI[I[I)I
"""
INIT_ARRAYS_NEW = """\
    :cond_5
    # EV patch off switch: persist.gpm.ev.off=1 restores stock behaviour
    const-string v0, "persist.gpm.ev.off"

    const-string v1, "0"

    invoke-static {v0, v1}, Landroid/os/SystemProperties;->get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v0

    const-string v1, "1"

    invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-nez v0, :cond_ev_off

    # EV patch: fuelTypes = {10 (ELECTRIC)}, evConnectors = {4 (COMBO_1), 1 (J1772)}
    const/4 v0, 0x1

    new-array v5, v0, [I

    const/16 v0, 0xa

    const/4 v1, 0x0

    aput v0, v5, v1

    const/4 v0, 0x2

    new-array v6, v0, [I

    const/16 v0, 0x4

    aput v0, v6, v1

    const/4 v0, 0x1

    const/4 v1, 0x1

    aput v0, v6, v1

    goto :goto_ev_arrays

    :cond_ev_off
    move-object v5, p6

    move-object v6, p7

    :goto_ev_arrays
    move-object v0, p0

    move v1, p1

    move-wide v2, p2

    move v4, p5

    invoke-direct/range {v0 .. v6}, Lcom/google/android/projection/protocol/SensorSource;->nativeInit(IJI[I[I)I
"""

# --- Edit 2: register sensor 23 and start the sender ------------------------
REGISTER_OLD = """\
    :cond_1c
    iget-object v0, p0, Lcom/google/android/projection/protocol/SensorSource;->mGalReceiver:Lcom/google/android/projection/protocol/GalReceiver;
"""
REGISTER_NEW = """\
    :cond_1c
    # EV patch: register sensor 23 and start the sender (skipped when off)
    const-string v0, "persist.gpm.ev.off"

    const-string v1, "0"

    invoke-static {v0, v1}, Landroid/os/SystemProperties;->get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v0

    const-string v1, "1"

    invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-nez v0, :cond_ev_skip

    const/16 v1, 0x17

    invoke-direct {p0, v1}, Lcom/google/android/projection/protocol/SensorSource;->nativeRegisterSensor(I)V

    invoke-static {p0}, Lcom/google/android/projection/protocol/EvModelSender;->start(Lcom/google/android/projection/protocol/SensorSource;)V

    :cond_ev_skip
    iget-object v0, p0, Lcom/google/android/projection/protocol/SensorSource;->mGalReceiver:Lcom/google/android/projection/protocol/GalReceiver;
"""

# --- Edit 3: stop the sender before nativeShutdown() ------------------------
SHUTDOWN_OLD = """\
.method public shutdown()V
    .registers 2

    invoke-direct {p0}, Lcom/google/android/projection/protocol/SensorSource;->nativeShutdown()V
"""
SHUTDOWN_NEW = """\
.method public shutdown()V
    .registers 2

    # EV patch: stop the energy-model sender before the native object is freed
    invoke-static {}, Lcom/google/android/projection/protocol/EvModelSender;->stop()V

    invoke-direct {p0}, Lcom/google/android/projection/protocol/SensorSource;->nativeShutdown()V
"""

# --- Edit 4: raw send path for the batch ------------------------------------
SENDRAW_ANCHOR = """\
.method public shutdown()V
"""
SENDRAW_METHOD = """\
# EV patch: raw AA message send path (message type header included in arg)
.method public sendRawMessage([B)I
    .registers 3

    invoke-direct {p0, p1}, Lcom/google/android/projection/protocol/SensorSource;->nativeReportDiagnosticsData([B)I

    move-result v0

    return v0
.end method

.method public shutdown()V
"""


def guarded_call(label: str, invoke: str,
                 note: str = "automatic preconditioning hook") -> str:
    """A static call wrapped in a catch-all that swallows Throwable."""
    return f"""\
    # EV patch: {note}
    :try_start_{label}
    {invoke}
    :try_end_{label}
    .catchall {{:try_start_{label} .. :try_end_{label}}} :catchall_{label}

    goto :goto_{label}

    :catchall_{label}
    move-exception v0

    :goto_{label}
"""


# --- Edit 5: stop Precond on GAL teardown too ------------------------------
SHUTDOWN_PRECOND_OLD = """\
    invoke-static {}, Lcom/google/android/projection/protocol/EvModelSender;->stop()V
"""
SHUTDOWN_PRECOND_NEW = SHUTDOWN_PRECOND_OLD + "\n" + guarded_call(
    "precond_shutdown", f"invoke-static {{}}, {PRECOND}->stop()V")

SENSOR_EDITS = [
    ("init() fuel/connector arrays", INIT_ARRAYS_OLD, INIT_ARRAYS_NEW),
    ("init() register sensor 23 + start", REGISTER_OLD, REGISTER_NEW),
    ("shutdown() stop sender", SHUTDOWN_OLD, SHUTDOWN_NEW),
    ("sendRawMessage", SENDRAW_ANCHOR, SENDRAW_METHOD),
    ("shutdown() stop precond", SHUTDOWN_PRECOND_OLD, SHUTDOWN_PRECOND_NEW),
]

# --- GalConnectionSession$4: zero-conflict preconditioning hooks -----------
LISTENER_NEXT_TURN_OLD = """\
.method public onNextTurn(Ljava/lang/String;II[BII)V
    .registers 13

"""
LISTENER_NEXT_TURN_NEW = """\
.method public onNextTurn(Ljava/lang/String;II[BII)V
    .registers 13

    const/16 v0, 0x21

    if-ne p3, v0, :cond_not_navdump

""" + guarded_call(
    "precond_dump",
    f"invoke-static {{p1}}, {PRECOND}->onNavDump(Ljava/lang/String;)V") + """
    const-string v0, "NAVDUMP"

    invoke-static {v0, p1}, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I

    return-void

    :cond_not_navdump
"""

LISTENER_STATUS_OLD = """\
    :cond_c
    iget-object v0, p0, Lcom/google/android/projection/service/GalConnectionSession$4;->this$0:Lcom/google/android/projection/service/GalConnectionSession;
"""
LISTENER_STATUS_NEW = """\
    :cond_c
""" + guarded_call(
    "precond_status",
    f"invoke-static {{p1}}, {PRECOND}->onNavStatus(I)V") + """
    iget-object v0, p0, Lcom/google/android/projection/service/GalConnectionSession$4;->this$0:Lcom/google/android/projection/service/GalConnectionSession;
"""

LISTENER_EDITS = [
    ("onNextTurn NAVDUMP -> precond", LISTENER_NEXT_TURN_OLD, LISTENER_NEXT_TURN_NEW),
    ("onStatus -> precond", LISTENER_STATUS_OLD, LISTENER_STATUS_NEW),
]

# --- GalConnectionSession.clearSession(): AA session teardown --------------
CLEAR_SESSION_OLD = """\
.method private clearSession()V
    .registers 5

    const/4 v3, 0x0
"""
CLEAR_SESSION_NEW = """\
.method private clearSession()V
    .registers 5

""" + guarded_call(
    "precond_stop",
    f"invoke-static {{}}, {PRECOND}->stop()V") + """
    const/4 v3, 0x0
"""

SESSION_EDITS = [
    ("clearSession -> precond stop", CLEAR_SESSION_OLD, CLEAR_SESSION_NEW),
]

# --- Always-on EV log + Precond session init -------------------------------
RECV_OLD = """\
.method public onReceive(Landroid/content/Context;Landroid/content/Intent;)V
    .registers 10

"""
RECV_NEW = RECV_OLD + guarded_call(
    "evlog_recv", f"invoke-static {{}}, {EVLOG}->start()V",
    "always-on EV log") + "\n"

GAL_CREATE_OLD = """\
    const/4 v4, 0x0

    invoke-super {p0}, Lcom/hkmc/app/HKMCService;->onCreate()V

"""
GAL_CREATE_NEW = (
    GAL_CREATE_OLD
    + guarded_call("evlog_create", f"invoke-static {{}}, {EVLOG}->start()V", "always-on EV log")
    + "\n"
    + guarded_call("precond_init", f"invoke-static {{p0}}, {PRECOND}->onSessionStart(Landroid/content/Context;)V")
    + "\n"
)

GAL_DESTROY_OLD = """\
.method public final onDestroy()V
    .registers 3

"""
GAL_DESTROY_NEW = GAL_DESTROY_OLD + guarded_call(
    "evlog_flush", f"invoke-static {{}}, {EVLOG}->flush()V",
    "always-on EV log") + "\n"

RECV_EDITS = [
    ("onReceive -> EvDriveLog.start", RECV_OLD, RECV_NEW),
]
GAL_EDITS = [
    ("onCreate -> EvDriveLog.start + Precond.onSessionStart", GAL_CREATE_OLD, GAL_CREATE_NEW),
    ("onDestroy -> EvDriveLog.flush", GAL_DESTROY_OLD, GAL_DESTROY_NEW),
]

FILE_EDITS = [
    (SENSOR_SOURCE, SENSOR_EDITS),
    (SESSION_LISTENER, LISTENER_EDITS),
    (SESSION, SESSION_EDITS),
    (START_RECEIVER, RECV_EDITS),
    (GAL_SERVICE, GAL_EDITS),
]


def main() -> int:
    for req in (REF_ZIP, REF_RES):
        if not req.is_file():
            print(f"FATAL: missing {req}")
            return 1

    if BUILD_TREE.exists():
        shutil.rmtree(BUILD_TREE)
    BUILD_TREE.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(REF_ZIP, "r") as zf:
        zf.extractall(BUILD_TREE)

    installed = []
    for smali in sorted(NEW_SMALI.rglob("*.smali")):
        rel = smali.relative_to(NEW_SMALI)
        dst = BUILD_TREE / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(smali, dst)
        installed.append(str(rel))
    print(f"installed {len(installed)} new classes: {installed}")

    patched_rels = []
    for rel, edits in FILE_EDITS:
        path = BUILD_TREE / rel
        text = path.read_text()
        assert MARK not in text, f"{rel} already patched?"
        for name, old, new in edits:
            count = text.count(old)
            if count != 1:
                print(f"FATAL: anchor for '{name}' in {rel} found {count} times (want 1)")
                return 1
            text = text.replace(old, new)
        path.write_text(text)
        patched_rels.append(rel)
        print(f"patched {rel}: " + ", ".join(name for name, _, _ in edits))

    # Build NEMESIS LivePatch porter pack (only ref + modified/added smali).
    if PACK_DIR.exists():
        shutil.rmtree(PACK_DIR)
    (PACK_DIR / "ref").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REF_ZIP, PACK_DIR / "ref/HKMC_GPM.zip")
    shutil.copy2(REF_RES, PACK_DIR / "ref/HKMC_GPM.res")
    pack_patched = PACK_DIR / "patched/HKMC_GPM"
    for rel in sorted(set(installed) | set(patched_rels)):
        src = BUILD_TREE / rel
        dst = pack_patched / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    print(f"wrote LivePatch dex pack to {PACK_DIR} ({len(installed)} added + {len(patched_rels)} modified classes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
