# hmg-aa-ev

Real EV routing in Google Maps on Android Auto for the Hyundai Ioniq 5's Gen5W head unit: arrival SOC %, charging stops, realistic charge times, automatic DC battery preconditioning, and always-on EV drive logging.

This repository is a fork of [`willemcvu/egmp-aa-ev-feat`](https://github.com/willemcvu/egmp-aa-ev-feat) adapted to stack cleanly on **Enhanced Phone Projection 3.x** (`enhanced.projection >= 3.0`, tested alongside `wireless.projection` `2.0.0`) via **NEMESIS 1.17+ LivePatch** (`version=1.2`), with **zero `/system` writes**.

> [!WARNING]
> This modifies infotainment app behavior at runtime via NEMESIS LivePatch (patched outputs are built on `/data` and bind-mounted; stock `/system` files remain untouched). Use at your own risk. Not affiliated with Hyundai, Kia, or Google.

## Requirements

- Hyundai Ioniq 5 (US), Gen5W software matching `NEEV*.USA.*.V015.012.260507` (verified in-car on `NEEV23.USA.0000.V015.012.260507`, `models=neev*_us`)
- [NEMESIS](https://github.com/xwtk/hmg_nemesis) `>= 1.17` (`usb-handler@>=1.17`)
- **Enhanced Phone Projection `>= 3.0`** (`enhanced.projection@>=3.0`, declared in [NEMESIS.data](packages/aa-ev-model/NEMESIS.data); conflicts with `wireless.carplay.aa` / Leafia Plus)

## Features

- **NEMESIS 1.17 LivePatch stacking:**
  - `[patch.1]` (`engine=dex` on `/system/app/HKMC_GPM.odex`): Porter dex pack with zero-conflict hooks ([`tools/patch_gpm_smali.py`](tools/patch_gpm_smali.py)) that leave Enhanced Projection 3.x's TBT/HUD methods untouched.
  - `[patch.2]` (`engine=exec` via [`lp-recv`](packages/aa-ev-model/bin/lp-recv) on `/system/lib/libautoreceiver_infobank.so`): stacks our 268 B Cortex-A9 Thumb-2 NAVDUMP pre-hook on top of EP 3.x's patched library while preserving EP 3.x's literal pool.
- **EV routing in Google Maps:** streams a `SensorBatch(23)` `VehicleEnergyModel` over Android Auto with live pack energy, predicted arrival %, charging stops, and charge times.
- **BMS SOH capacity scaling:** defaults to `soh` mode using `tm_hscan_service` Tx `0xd6` and `DISPLAY_SOC` (nominal `77400` Wh scaled by live BMS SOH, rounded to `100` Wh), with optional `learned` EMA mode from BMS `EV_AVLBL_ENRG / DISPLAY_SOC`.
- **Cold-weather model:** adjusts rolling/heating road-load `A` from `10 °C` down to `-35 °C` using live outside temperature.
- **Calibrated DC charge curves:** calibrated on real DC sessions and the vehicle's own estimates, including high-SOC taper.
- **Automatic DC preconditioning:** activates battery conditioning when the next stop is a charger `> 50` kW within `60` minutes (`3600` s), gated by the car's *battery conditioning* setting (`HEV 0x5e == 2`) and `READY` state (`HEV 0x2c == 1`).
- **Always-on EV logs:** records driving and charging CSVs whenever the head unit is on (`1 s` sampling, `5 s` rows, 1-minute flush, 100 MB rolling cap) with automatic USB offload.

## Runtime Tuning (`persist.gpm.ev.*`)

All tuning properties can be changed via `setprop` without rebuilding the package:

| Property | Default | Range / Values | Notes |
|---|---|---|---|
| `persist.gpm.ev.cap_mode` | `soh` | `soh` \| `learned` | `soh` scales `nominal_wh` by BMS SOH (Tx `0xd6`); `learned` uses BMS `EV_AVLBL_ENRG / DISPLAY_SOC` EMA |
| `persist.gpm.ev.nominal_wh` | `77400` | Wh | Nominal usable pack capacity before SOH scaling |
| `persist.gpm.ev.soh_override` | *(unset)* | `50`–`100` % | Overrides live BMS SOH when set |
| `persist.gpm.ev.use_energymap` | *(unset)* | `1` to enable | Uses BMS `EV_AVLBL_ENRG` instead of `DISPLAY_SOC × capacity` while in `soh` mode |
| `persist.gpm.ev.reserve_wh` | `2400` | `0`–`30000` Wh | Target arrival reserve energy (takes precedence over `reserve_pct`) |
| `persist.gpm.ev.reserve_pct` | *(unset)* | `0`–`50` % | Percentage reserve of `capacityWh` (clamped `0`–`30000` Wh; used if `reserve_wh` is unset) |
| `persist.gpm.ev.road_a` | `196.0` | `50`–`600` N | Base road-load coefficient `A` |
| `persist.gpm.ev.road_b` | `0.0` | `-5`–`10` N/(m/s) | Road-load coefficient `B` |
| `persist.gpm.ev.road_c` | `0.493` | `0.1`–`2.0` N/(m/s²) | Road-load aerodynamic coefficient `C` |
| `persist.gpm.ev.precond_min_kw` | `50` | `1`–`500` kW | Minimum charger power to trigger preconditioning |
| `persist.gpm.ev.precond_window_s` | `3600` | `60`–`7200` s | Look-ahead window to next qualifying charger stop |
| `persist.gpm.ev.off` | *(unset)* | `1` to disable | Restores stock `HKMC_GPM` sensor/nav hook behavior |

## Install, Status & Uninstall

1. Copy the **contents** of the `-usb.zip` archive (`NEMESIS.data` and `packages/aa.ev.model.zip`) to the top level of an empty FAT32/exFAT USB drive.
2. With the car on, plug the drive into the USB data port and tap **Yes** when NEMESIS prompts.
3. **Check status:** Open NEMESIS Manager (press `NAV` three times) → `aa.ev.model` ([`status.sh`](packages/aa-ev-model/bin/status.sh)) to inspect live MD5s, verify `receiver lib status: APPLIED (aa.ev.model)`, view `nemesis livepatch status`, check active `persist.gpm.ev.*` properties, and read recent offload log entries.
4. **Uninstall:** Open NEMESIS Manager → `aa.ev.model` → uninstall, then reboot. Stock `/system` files remain untouched.

`dist/aa.ev.model.zip` ships no Hyundai or Google binaries—only the Porter dex pack, the offset-verified `.lpr` recipe applied with [`lpatch`](third_party/lpatch), `lp-recv`, and package scripts.

## Pulling EV Logs

The head unit records EV driving and charging CSVs continuously into `/data/data/com.google.android.projection.sink/files/evlog/` (up to **100 MB**, oldest deleted first; buffered rows flush once per minute and on clean shutdown). No GPS coordinates, addresses, full VIN, wall-clock time-of-day, or absolute odometer are logged.

1. Create an empty folder named **`egmp-aa-ev-logs`** at the root of any FAT32/exFAT USB drive (drives without this folder are never written to).
2. With the car on, plug the drive into the USB data port. Within ~20 seconds, `evlog-offload` ([`evlog-offload.sh`](packages/aa-ev-model/svc/evlog-offload.sh)) copies new or grown `egmp-*.csv` logs to `<usb>/egmp-aa-ev-logs/` and pops a toast (*"… Safe to remove"* or *"already up to date"*). Copying does not delete logs from the head unit.
3. Validate or merge logs on your computer with [`tools/evlog.py`](tools/evlog.py):

```sh
python3 tools/evlog.py check path/to/egmp-*.csv
python3 tools/evlog.py merge path/to/egmp-aa-ev-logs merged.csv
```

See [`docs/LOGGING.md`](docs/LOGGING.md) for the full schema and column definitions.

## Building & Testing

Building `dist/aa.ev.model.zip` expects base head-unit / EP 3.x files under `private/` (not stored in Git).

```sh
sh tools/build_all.sh                 # patch lib, build model/dex pack, assemble dist/aa.ev.model.zip
sh gpm-ev/test/run.sh                 # Java host unit tests
bash tools/test_package.sh            # LivePatch package sandbox, KitKat mksh & 0x7f literal guards
sh tools/test_evlog.sh                # EV log schema & tool tests
sh tools/build_release.sh <version>   # USB installer zip from a clean tree
```

## Docs

> [!NOTE]
> Most files under `docs/` come from upstream [`willemcvu/egmp-aa-ev-feat`](https://github.com/willemcvu/egmp-aa-ev-feat) and still reference Leafia Plus / `v0.2.x` `/system` scripts where this fork uses NEMESIS 1.17 LivePatch + Enhanced Phone Projection 3.x.

| | |
|---|---|
| [ENERGY-MODEL](docs/ENERGY-MODEL.md) | Energy model and calibration |
| [PRECONDITIONING](docs/PRECONDITIONING.md) | Automatic preconditioning logic |
| [LOGGING](docs/LOGGING.md) | EV log format v2 and `tools/evlog.py` |
| [DATA-SOURCES](docs/DATA-SOURCES.md) | Head-unit binder/CAN telemetry sources |
| [RESEARCH](docs/RESEARCH.md) | Head-unit internals and patch design |
| [HANDOFF](docs/HANDOFF.md) | Upstream developer guide |
| [ROADMAP](docs/ROADMAP.md) | Upstream roadmap |

## Credits

[`willemcvu/egmp-aa-ev-feat`](https://github.com/willemcvu/egmp-aa-ev-feat) (upstream project), [NEMESIS](https://github.com/xwtk/hmg_nemesis) (`xwtk`), [HMG Leafia Plus](https://github.com/VysseCodes/HMG-Leafia-Plus) (including `lpatch`, GPL-3.0), [aa-proxy-rs](https://github.com/aa-proxy/aa-proxy-rs), [open-android-auto](https://github.com/mrmees/open-android-auto), and [gen5w-preconditioning](https://github.com/paytondevs/gen5w-preconditioning).
