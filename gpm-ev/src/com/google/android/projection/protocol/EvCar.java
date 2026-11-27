package com.google.android.projection.protocol;

import android.content.Context;
import android.location.Location;
import android.location.LocationManager;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.SystemClock;
import android.util.Log;

import com.hkmc.cluster.NavigationCluster;
import com.hkmc.cluster.NavigationClusterListener;

/**
 * Read-only car access shared by EvModelSender (AA sessions) and EvDriveLog
 * (always on), so the two never read the same signal twice in a row.
 *
 * Every call is a getter (docs/DATA-SOURCES.md); nothing here writes to the
 * car. Every method catches everything and returns "unknown" (-1 / NaN /
 * null): this runs inside GPM, where an uncaught exception kills Android
 * Auto. Any thread.
 *
 * Sources:
 *  - HEV getHEVStatus(flag) (com.hkmc.micom.hev txn 3), cached per flag so a
 *    second caller within maxAgeMs gets the same value without a binder call
 *  - hscan (tm_hscan_service): speed 0x0b, SOH 0xd6, VIN 0x2f
 *  - the nav battery packet via NavigationCluster.requestBatteryInfoReq()
 *    (pack min temp, outside temp, EV_AVLBL_ENRG, DTE), requested at most
 *    every NAV_POLL_MS whoever asks; the listener stays registered for the
 *    life of the process
 *  - DATC IDATCService.getVRClimateStatus(flag) (txn 0x29), a pure getter
 *    over the service's caches, and isUnitCelsius(unit) (txn 6)
 *  - BCM drive mode: a passive IBCMListener (registerBCMListener txn 1). The
 *    service pushes the cached mode on registration and every change. We
 *    never call getDriveMode() (txn 0xc): that sends a MICOM request and the
 *    reply can show the drive-mode pop-up.
 *  - GPS altitude: LocationManager.getLastKnownLocation("gps"); only the
 *    altitude leaves this class, never position or time.
 */
final class EvCar {
    private static final String TAG = "EvCar";

    private static float sZeroF;
    /** Runtime Float.NaN without a 0x7fc00000 literal (Porter treats 0x7fxxxxxx as R.*). */
    static final float FLOAT_NAN = sZeroF / sZeroF;

    static final int HEV_INVALID16 = 0xffff;

    private static final String HEV_SERVICE = "com.hkmc.micom.hev";
    private static final String HEV_TOKEN = "com.hkmc.hev.IHEVService";
    private static final int HEV_TX_GET_HEV_STATUS = 3;

    private static final String HCAN_SERVICE = "tm_hscan_service";
    private static final String HCAN_TOKEN =
            "com.hkmc.telematics.hscan.tm_interface.ITM_HSCANService";
    private static final int HCAN_TX_GET_CAR_SPEED = 0x0b;       // getCarSpeed(B)F
    private static final int HCAN_TX_GET_VIN = 0x2f;             // getVIN()String
    private static final int HCAN_TX_REMAIN_BATT_PCT = 0x4a;     // remainBatteryPercentage()F
    private static final int HCAN_TX_GET_SOH = 0xd6;             // getXEV_Bms_GDS_SOH()I

    private static final String DATC_SERVICE = "com.hkmc.micom.datc";
    private static final String DATC_TOKEN = "com.hkmc.datc.IDATCService";
    private static final int DATC_TX_IS_UNIT_CELSIUS = 0x06;
    private static final int DATC_TX_GET_VR_CLIMATE_STATUS = 0x29;
    // DATCFlag values getVRClimateStatus answers (DATCService.smali)
    static final int DATC_TEMP = 0x2;         // driver set temp, display unit
    static final int DATC_BLOWER_LEVEL = 0x5; // MainBlowerDisp
    static final int DATC_BLOWER_MODE = 0x6;  // ModeDisp (vent/floor/def...)
    static final int DATC_AUTO = 0x8;         // AutoDisp
    static final int DATC_AC = 0x9;           // AcDisp
    static final int DATC_OP_STATE = 0xc;     // OpSts
    static final int DATC_TEMP_UNIT = 0xd;    // TempUnit raw

    private static final String BCM_SERVICE = "com.hkmc.micom.bcm";
    private static final String BCM_TOKEN = "com.hkmc.bcm.IBCMService";
    private static final String BCM_LISTENER = "com.hkmc.bcm.IBCMListener";
    private static final int BCM_TX_REGISTER_LISTENER = 1;
    private static final int BCM_LTX_ON_DRIVE_MODE_CHANGED = 0x11;

    // Navigation.BATTERY_INFO_RX packet indices (see
    // com.hkmc.micom.protocol.Navigation$BATTERY_INFO_RX).
    private static final int IDX_SOCDIS = 0;          // XEV_SOCDIS, 0.5% steps
    private static final int IDX_MIN_BATT_TEMP = 1;   // XEV_MIN_BATT_TEMP, C
    private static final int IDX_EV_AVLBL_ENRG = 2;   // EV_AVLBL_ENRG, 2 Wh steps
    private static final int IDX_OUT_TEMP = 4;        // DATC_OUT_TEMP_SNSR raw
    private static final int IDX_DTE_BASE = 6;        // VCU_DTE_BASE, km
    private static final int IDX_DTE_ADD = 7;         // VCU_DTE_ADD, km
    private static final long NAV_FRESH_MS = 30000;
    private static final long NAV_POLL_MS = 4000;
    private static final long GPS_FRESH_NS = 10000L * 1000000L;
    private static final long SOH_RETRY_MS = 10000L;

    private static volatile IBinder sHev;
    private static volatile IBinder sHcan;
    private static volatile IBinder sDatc;

    private static final Object CACHE_LOCK = new Object();
    private static final int[] sHevVal = new int[256];
    private static final long[] sHevAt = new long[256];  // 0 = never read

    private static volatile int sSohRaw = Integer.MIN_VALUE;         // 50..100 once valid
    private static volatile int sSohLastLogged = Integer.MIN_VALUE;
    private static volatile long sSohTriedAt;
    private static volatile boolean sSohTried;
    private static volatile String sVinModel;                 // null = not read

    private EvCar() {}

    static long now() {
        return SystemClock.elapsedRealtime();
    }

    // ---- HEV -------------------------------------------------------------------

    /**
     * getHEVStatus(flag), reusing a value read less than maxAgeMs ago (by any
     * caller). -1 on failure (failures are not cached).
     */
    static int hev(int flag, long maxAgeMs) {
        if (flag >= 0 && flag < sHevVal.length && maxAgeMs > 0) {
            synchronized (CACHE_LOCK) {
                long at = sHevAt[flag];
                if (at != 0 && now() - at < maxAgeMs) {
                    return sHevVal[flag];
                }
            }
        }
        int v = hevRead(flag);
        if (v >= 0 && flag >= 0 && flag < sHevVal.length) {
            synchronized (CACHE_LOCK) {
                sHevVal[flag] = v;
                sHevAt[flag] = now();
            }
        }
        return v;
    }

    /** IHEVService.getHEVStatus(flag) via binder transaction 3, -1 on failure. */
    private static int hevRead(int flag) {
        try {
            IBinder b = sHev;
            if (b == null) {
                b = service(HEV_SERVICE);
                if (b == null) {
                    return -1;
                }
                sHev = b;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(HEV_TOKEN);
                data.writeInt(flag);
                if (!b.transact(HEV_TX_GET_HEV_STATUS, data, reply, 0)) {
                    return -1;
                }
                reply.readException();
                return reply.readInt();
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sHev = null;
            return -1;
        }
    }

    // ---- hscan -----------------------------------------------------------------

    /** Display speed in km/h (hscan getCarSpeed unit 0), NaN if unknown. */
    static float speedKph() {
        float v = hscanFloat(HCAN_TX_GET_CAR_SPEED, 0);
        return Float.isNaN(v) || v < 0 || v > 400 ? FLOAT_NAN : v;
    }

    /**
     * BMS SOH % (50..100), or -1 if unknown/invalid (0 at boot, 255 sentinel in
     * OEM EVServiceBody). Retries at most every SOH_RETRY_MS until valid, then
     * caches for the process lifetime.
     */
    static int sohRaw() {
        int s = sSohRaw;
        if (s >= 50 && s <= 100) {
            return s;
        }
        long now = SystemClock.elapsedRealtime();
        if (sSohTried && now - sSohTriedAt < SOH_RETRY_MS) {
            return -1;
        }
        sSohTriedAt = now;
        sSohTried = true;
        return recordSohReading(hscanInt(HCAN_TX_GET_SOH));
    }

    /** Package-private for host tests: latch 50..100 only, log state changes. */
    static int recordSohReading(int v) {
        int s = sSohRaw;
        if (s >= 50 && s <= 100) {
            return s;
        }
        if (v != sSohLastLogged) {
            Log.i(TAG, "BMS SOH raw: " + v);
            sSohLastLogged = v;
        }
        if (v >= 50 && v <= 100) {
            sSohRaw = v;
            return v;
        }
        return -1;
    }

    /** Package-private for host tests. */
    static void resetSohCacheForTest() {
        sSohRaw = Integer.MIN_VALUE;
        sSohLastLogged = Integer.MIN_VALUE;
        sSohTriedAt = 0;
        sSohTried = false;
    }

    /** Raw BMS SOC in % (hscan remainBatteryPercentage txn 0x4a), NaN if unknown. */
    static float bmsSocPct() {
        float v = hscanFloat(HCAN_TX_REMAIN_BATT_PCT);
        return Float.isNaN(v) || v <= 0f || v > 100f ? FLOAT_NAN : v;
    }

    /**
     * VIN characters 1-8 and 10 (make, model, body, motor, model year) for
     * the log header; never the check digit, plant or serial. "" if unknown
     * (retried next time).
     */
    static String vinModel() {
        String m = sVinModel;
        if (m == null || m.length() == 0) {
            String vin = hscanString(HCAN_TX_GET_VIN);
            m = vin != null && vin.matches("[A-HJ-NPR-Z0-9]{17}")
                    ? vin.substring(0, 8) + vin.charAt(9) : "";
            sVinModel = m;
        }
        return m;
    }

    private static IBinder hscan() throws Exception {
        IBinder b = sHcan;
        if (b == null) {
            b = service(HCAN_SERVICE);
            sHcan = b;
        }
        return b;
    }

    /** hscan float getter without arguments, NaN on failure. */
    private static float hscanFloat(int txn) {
        try {
            IBinder b = hscan();
            if (b == null) {
                return FLOAT_NAN;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(HCAN_TOKEN);
                if (!b.transact(txn, data, reply, 0)) {
                    return FLOAT_NAN;
                }
                reply.readException();
                return reply.readFloat();
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sHcan = null;
            return FLOAT_NAN;
        }
    }

    /** hscan float getter with one byte argument, NaN on failure. */
    private static float hscanFloat(int txn, int arg) {
        try {
            IBinder b = hscan();
            if (b == null) {
                return FLOAT_NAN;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(HCAN_TOKEN);
                data.writeByte((byte) arg);
                if (!b.transact(txn, data, reply, 0)) {
                    return FLOAT_NAN;
                }
                reply.readException();
                return reply.readFloat();
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sHcan = null;
            return FLOAT_NAN;
        }
    }

    /** hscan int getter without arguments, -1 on failure. */
    private static int hscanInt(int txn) {
        try {
            IBinder b = hscan();
            if (b == null) {
                return -1;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(HCAN_TOKEN);
                if (!b.transact(txn, data, reply, 0)) {
                    return -1;
                }
                reply.readException();
                return reply.readInt();
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sHcan = null;
            return -1;
        }
    }

    /** hscan String getter, null on failure. */
    private static String hscanString(int txn) {
        try {
            IBinder b = hscan();
            if (b == null) {
                return null;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(HCAN_TOKEN);
                if (!b.transact(txn, data, reply, 0)) {
                    return null;
                }
                reply.readException();
                return reply.readString();
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sHcan = null;
            return null;
        }
    }

    // ---- nav battery packet ----------------------------------------------------

    private static final Object NAV_LOCK = new Object();
    private static NavigationCluster sNavCluster;
    private static long sNavPolledAt;
    private static volatile long sNavPacketAt;
    private static volatile int sSocDis = -1;
    private static volatile int sPackTempC = Integer.MIN_VALUE;
    private static volatile int sOutTempRaw = Integer.MIN_VALUE;
    private static volatile int sAvlblEnrg = -1;
    private static volatile int sDteBase = -1;
    private static volatile int sDteAdd = -1;

    private static final NavigationClusterListener sNavListener =
            new NavigationClusterListener() {
                @Override
                public void onHandleBatteryInfoResp(int[] d) {
                    try {
                        if (d == null || d.length <= IDX_DTE_ADD) {
                            return;
                        }
                        int soc = d[IDX_SOCDIS] & 0xff;
                        sSocDis = soc <= 200 ? soc : -1;
                        sPackTempC = (byte) d[IDX_MIN_BATT_TEMP];
                        sOutTempRaw = d[IDX_OUT_TEMP] & 0xff;
                        sAvlblEnrg = d[IDX_EV_AVLBL_ENRG];
                        sDteBase = d[IDX_DTE_BASE];
                        sDteAdd = d[IDX_DTE_ADD];
                        sNavPacketAt = now();
                    } catch (Throwable t) {
                        // never disturb GPM
                    }
                }
            };

    /** Ask for a fresh nav battery packet unless one was asked for recently. */
    static void pollNav() {
        try {
            synchronized (NAV_LOCK) {
                long n = now();
                if (sNavPolledAt != 0 && n - sNavPolledAt < NAV_POLL_MS) {
                    return;
                }
                sNavPolledAt = n;
                if (sNavCluster == null) {
                    Context ctx = appContext();
                    if (ctx == null) {
                        return;
                    }
                    NavigationCluster nc = new NavigationCluster(ctx);
                    nc.addListener(sNavListener);
                    sNavCluster = nc;
                    Log.i(TAG, "nav cluster listener registered");
                }
                try {
                    sNavCluster.requestBatteryInfoReq();
                } catch (Throwable t) {
                    // keep the listener; retry next poll
                    Log.w(TAG, "nav battery request failed: " + t);
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "nav cluster unavailable: " + t);
        }
    }

    static boolean navFresh() {
        long at = sNavPacketAt;
        return at != 0 && now() - at < NAV_FRESH_MS;
    }

    /** XEV_MIN_BATT_TEMP from a fresh packet, Integer.MIN_VALUE if unknown. */
    static int packMinC() {
        return navFresh() ? sPackTempC : Integer.MIN_VALUE;
    }

    /** DATC_OUT_TEMP_SNSR raw from a fresh packet, -1 if unknown. */
    static int outTempRaw() {
        int raw = sOutTempRaw;
        return navFresh() && raw >= 0 ? raw : -1;
    }

    /** Outside temp in C (raw x 0.5 - 40), NaN if unknown/invalid. */
    static float outsideTempC() {
        int raw = outTempRaw();
        if (raw < 0 || raw >= 0xfe) {
            return FLOAT_NAN;
        }
        return raw * 0.5f - 40f;
    }

    /** XEV_SOCDIS from a fresh packet (0.5% steps, 0..200), -1 if unknown. */
    static int navSocHalfPct() {
        int s = sSocDis;
        return navFresh() && s >= 0 && s <= 200 ? s : -1;
    }

    /** EV_AVLBL_ENRG from a fresh packet, -1 if unknown. */
    static int navAvlblEnrg() {
        return navFresh() ? sAvlblEnrg : -1;
    }

    /** VCU_DTE_BASE + VCU_DTE_ADD (km) from a fresh packet, -1 if unknown. */
    static int dteRaw() {
        int b = sDteBase;
        return navFresh() && b >= 0 ? b + sDteAdd : -1;
    }

    static String navSummary() {
        return "pack=" + (navFresh() ? String.valueOf(sPackTempC) : "?")
                + "C, out raw " + sOutTempRaw + ", dte=" + sDteBase + "+" + sDteAdd + "km";
    }

    // ---- energy / SOC ----------------------------------------------------------

    /**
     * Display SOC in 0.5% steps (0..200; HEV 0x19 DISPLAY_SOC, falling back
     * to a fresh nav packet's XEV_SOCDIS). -1 if neither is valid.
     */
    static int socHalfPct(long maxAgeMs) {
        int half = hev(0x19, maxAgeMs);
        if (half < 0 || half > 200) {
            half = navSocHalfPct();
        }
        return half >= 0 && half <= 200 ? half : -1;
    }

    /**
     * BMS remaining usable energy raw (HEV 0x31 ENERGYMAP_1000MS, 2 Wh steps;
     * falls back to a fresh nav packet's EV_AVLBL_ENRG, the same signal).
     * -1 if neither is valid.
     */
    static int energyRaw(long maxAgeMs, int maxRaw) {
        int raw = hev(0x31, maxAgeMs);
        if (raw <= 0 || raw >= HEV_INVALID16) {
            raw = navAvlblEnrg();
        }
        if (raw <= 0 || raw >= HEV_INVALID16 || raw > maxRaw) {
            return -1;
        }
        return raw;
    }

    // ---- DATC (climate) --------------------------------------------------------

    private static IBinder datc() throws Exception {
        IBinder b = sDatc;
        if (b == null) {
            b = service(DATC_SERVICE);
            sDatc = b;
        }
        return b;
    }

    /** IDATCService.getVRClimateStatus(flag); NaN on failure or invalid (< 0). */
    /**
     * Climate getter results are cached for CLIMATE_CACHE_MS: each call makes
     * the DATC service write a debug line to logcat, and at ~7 calls per row
     * that would flush the head unit's ~1 min log buffer. Settings change
     * rarely, so 30 s resolution is plenty.
     */
    private static final long CLIMATE_CACHE_MS = 30000;
    private static final java.util.HashMap<Integer, Float> sClimate =
            new java.util.HashMap<Integer, Float>();
    private static final java.util.HashMap<Integer, Long> sClimateAt =
            new java.util.HashMap<Integer, Long>();

    static synchronized float climate(int flag) {
        long now = android.os.SystemClock.uptimeMillis();
        Integer k = Integer.valueOf(flag);
        Long at = sClimateAt.get(k);
        if (at != null && now - at.longValue() < CLIMATE_CACHE_MS) {
            return sClimate.get(k).floatValue();
        }
        float v = climateUncached(flag);
        sClimate.put(k, Float.valueOf(v));
        sClimateAt.put(k, Long.valueOf(now));
        return v;
    }

    private static float climateUncached(int flag) {
        try {
            IBinder b = datc();
            if (b == null) {
                return FLOAT_NAN;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(DATC_TOKEN);
                data.writeInt(flag);
                if (!b.transact(DATC_TX_GET_VR_CLIMATE_STATUS, data, reply, 0)) {
                    return FLOAT_NAN;
                }
                reply.readException();
                float v = reply.readFloat();
                return v < 0 || Float.isNaN(v) || Float.isInfinite(v) ? FLOAT_NAN : v;
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sDatc = null;
            return FLOAT_NAN;
        }
    }

    /** IDATCService.isUnitCelsius(unit): 1 yes, 0 no, -1 unknown. */
    static int climateUnitIsCelsius(int unitRaw) {
        try {
            IBinder b = datc();
            if (b == null) {
                return -1;
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(DATC_TOKEN);
                data.writeInt(unitRaw);
                if (!b.transact(DATC_TX_IS_UNIT_CELSIUS, data, reply, 0)) {
                    return -1;
                }
                reply.readException();
                return reply.readInt() != 0 ? 1 : 0;
            } finally {
                data.recycle();
                reply.recycle();
            }
        } catch (Throwable t) {
            sDatc = null;
            return -1;
        }
    }

    // ---- BCM drive mode (passive listener) --------------------------------------

    private static volatile int sDriveMode = -1;
    private static volatile IBinder sBcmRegisteredWith;
    private static Binder sBcmListener;
    private static long sBcmTriedAt;

    /**
     * Last drive mode the BCM service pushed (BCMConstants.DriveMode: 0
     * default, 1 normal, 2 sport, 3 eco, 4 snow), -1 unknown. Registers the
     * listener on first use and again if the BCM service restarted (tried at
     * most once a minute).
     */
    static int driveMode() {
        try {
            IBinder reg = sBcmRegisteredWith;
            if (reg == null || !reg.isBinderAlive()) {
                long n = now();
                if (sBcmTriedAt == 0 || n - sBcmTriedAt >= 60000) {
                    sBcmTriedAt = n;
                    registerBcm();
                }
            }
        } catch (Throwable t) {
            // unknown
        }
        return sDriveMode;
    }

    private static void registerBcm() {
        try {
            sDriveMode = -1;
            IBinder bcm = service(BCM_SERVICE);
            if (bcm == null || !BCM_TOKEN.equals(bcm.getInterfaceDescriptor())) {
                return;
            }
            if (sBcmListener == null) {
                sBcmListener = new BcmListener();
            }
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(BCM_TOKEN);
                data.writeStrongBinder(sBcmListener);
                data.writeStrongBinder(new Binder());
                if (!bcm.transact(BCM_TX_REGISTER_LISTENER, data, reply, 0)) {
                    return;
                }
                reply.readException();
            } finally {
                data.recycle();
                reply.recycle();
            }
            sBcmRegisteredWith = bcm;
            Log.i(TAG, "BCM listener registered (drive mode " + sDriveMode + ")");
        } catch (Throwable t) {
            Log.w(TAG, "BCM listener not registered: " + t);
        }
    }

    /**
     * IBCMListener on the wire: only onDriveModeChanged(int) is read; every
     * other callback (all void) is acknowledged and ignored. Runs on binder
     * threads and only stores an int.
     */
    private static final class BcmListener extends Binder {
        @Override
        protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
            try {
                if (code >= FIRST_CALL_TRANSACTION && code <= LAST_CALL_TRANSACTION) {
                    if (code == BCM_LTX_ON_DRIVE_MODE_CHANGED) {
                        data.enforceInterface(BCM_LISTENER);
                        int m = data.readInt();
                        sDriveMode = m >= 0 && m <= 0xff ? m : -1;
                    }
                    if (reply != null) {
                        reply.writeNoException();
                    }
                    return true;
                }
                return super.onTransact(code, data, reply, flags);
            } catch (Throwable t) {
                return false;
            }
        }
    }

    // ---- GPS altitude ----------------------------------------------------------

    /**
     * Altitude (m) of the last GPS fix if it is under 10 s old and has one,
     * NaN otherwise. Only the altitude is used; the position and time of the
     * fix never leave this method.
     */
    static double gpsAltitudeM() {
        try {
            Context ctx = appContext();
            if (ctx == null) {
                return Double.NaN;
            }
            LocationManager lm = (LocationManager) ctx.getSystemService(
                    Context.LOCATION_SERVICE);
            if (lm == null) {
                return Double.NaN;
            }
            Location l = lm.getLastKnownLocation(LocationManager.GPS_PROVIDER);
            if (l == null || !l.hasAltitude()) {
                return Double.NaN;
            }
            long age = SystemClock.elapsedRealtimeNanos() - l.getElapsedRealtimeNanos();
            if (age < 0 || age > GPS_FRESH_NS) {
                return Double.NaN;
            }
            return l.getAltitude();
        } catch (Throwable t) {
            return Double.NaN;
        }
    }

    // ---- helpers ---------------------------------------------------------------

    private static IBinder service(String name) throws Exception {
        return (IBinder) Class.forName("android.os.ServiceManager")
                .getMethod("getService", String.class)
                .invoke(null, name);
    }

    static Context appContext() {
        try {
            return (Context) Class.forName("android.app.ActivityThread")
                    .getMethod("currentApplication")
                    .invoke(null);
        } catch (Throwable t) {
            return null;
        }
    }

    /**
     * Read an Android SystemProperty (e.g. persist.gpm.ev.*), falling back to
     * JVM System.getProperty for host tests. Never throws.
     */
    static String prop(String key) {
        try {
            String v = (String) Class.forName("android.os.SystemProperties")
                    .getMethod("get", String.class, String.class)
                    .invoke(null, key, "");
            if (v != null && v.length() > 0) {
                return v.trim();
            }
        } catch (Throwable ignored) {
        }
        try {
            String v = System.getProperty(key, "");
            return v != null ? v.trim() : "";
        } catch (Throwable ignored) {
            return "";
        }
    }

    static int propInt(String key, int def, int min, int max) {
        String s = prop(key);
        if (s.length() == 0) {
            return def;
        }
        try {
            int v = Integer.parseInt(s);
            return v < min ? min : (v > max ? max : v);
        } catch (Throwable ignored) {
            return def;
        }
    }

    static float propFloat(String key, float def, float min, float max) {
        String s = prop(key);
        if (s.length() == 0) {
            return def;
        }
        try {
            float v = Float.parseFloat(s);
            if (Float.isNaN(v) || Float.isInfinite(v)) {
                return def;
            }
            return v < min ? min : (v > max ? max : v);
        } catch (Throwable ignored) {
            return def;
        }
    }
}
