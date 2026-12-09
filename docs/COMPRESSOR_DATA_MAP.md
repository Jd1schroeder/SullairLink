# Compressor Modbus data map (first pass)

> **Scope note:** The STS entries have now been audited against Sullair specification 02250236-348; see [Registry Explorer STS audit](REGISTER_EXPLORER_STS_AUDIT.md). This remains a snapshot of the code catalog, not a canonical runtime source. WS Controller entries and scan-derived VSD entries are outside that manual audit. Existing `confirmed_hmi` and `provisional_scan` labels are project evidence, not vendor documentation or independent verification. Do not poll entries whose function code is marked `validate`.

## Purpose and address conventions

This map describes compressor data addresses known to SullairLink, current scheduled collection, and documented or exploratory points. The first deployment scope is one selected compressor asset; controller modules should be included only when confirmed to belong to that machine. Intended downstream use is telemetry delivery to an AI analysis endpoint. Application policy is read-only, including holding registers documented as read/write.

Modbus function codes describe the request operation: 03 = Read holding registers, 04 = Read input registers, 06 = Write single register, and 16 = Preset multiple registers. The dashboard uses only the read functions; the write codes are documented protocol definitions, not available application actions.

The implemented pilot's selection and cadence rationale are in [Telemetry tracking rules](TELEMETRY_TRACKING_RULES.md). The runtime list is declared once in `src/sullairlink/collection/collector.py`; this table documents the selected register addresses and does not define a second selection.

## Pilot asset

The in-scope nameplate is model `SN5509V 75 AC`, serial `202202090013`, rated 75 hp, 125 psi, and 341 CFM. Sullair's [SN Series brochure](https://america.sullair.com/sites/default/files/2019-04/LIT%20Sullair%20SN%20Series%2055-75%20Brochure_SAPSNSeries201903-1_EN.pdf) identifies the 7-inch STS controller as standard for 75-100 hp models; the [SN5509V AC data sheet](https://www.sullairinfo.com/Downloads/CAGI-000679_02_SN5509V%20AC.pdf) identifies the model as VSD. The initial register profile is therefore STS. This mapping selection is from model documentation; the configured endpoint still needs to be associated with this compressor during deployment.

Documented register numbers are one-based; wire addresses sent in Modbus requests are zero-based. Function code matters because address alone is ambiguous. Width is in 16-bit words; paired values are high word first where specified.

## Current catalog size

- 2,719 definitions over 3,010 physical word addresses.
- The 2,400 repeated user-data and adjustment-log entries are represented below as record layouts; all other definitions are listed individually.
- These counts describe the code catalog, not proof that each register exists or works on every compressor.

## Current scheduled collection

Current collector defaults: tracked status and process points every 30 seconds; accumulated-use counters every 5 minutes. These are input-register reads (FC 4). The selected pilot profile is STS; undocumented VFD and WS Controller points are excluded. The table documents the runtime `PILOT_TELEMETRY` list; the collector owns the selection.

| Group | Key | Register (documented) | Wire address | Width | Meaning | Unit; scale |
|---|---|---:|---:|---:|---|---|
| Process / status | `fault` | 53003 | 53002 | 1 | Active fault code | unspecified; scale x1 |
| Process / status | `mode` | 53004 | 53003 | 1 | Operating mode of the machine | unspecified; scale x1 |
| Process / status | `state` | 53006 | 53005 | 1 | Main state of the machine | unspecified; scale x1 |
| Process / status | `sump_pressure` | 53030 | 53029 | 1 | Wet-side / sump pressure | PSIG; scale x0.0625 |
| Process / status | `package_discharge_pressure` | 53031 | 53030 | 1 | Package discharge pressure | PSIG; scale x0.0625 |
| Process / status | `oil_pressure` | 53032 | 53031 | 1 | Oil pressure | PSIG; scale x0.0625 |
| Process / status | `network_pressure` | 53040 | 53039 | 1 | Plant network pressure | PSIG; scale x0.0625 |
| Process / status | `discharge_temperature` | 53041 | 53040 | 1 | Compressor discharge temperature | degF; scale x0.0625 |
| Process / status | `package_power` | 53047 | 53046 | 1 | Package power | kW; scale x1 |
| Process / status | `package_current` | 53048 | 53047 | 1 | Package current | A; scale x1 |
| Process / status | `delivery_percentage` | 53049 | 53048 | 1 | Air delivery percentage | %; scale x1 |
| Process / status | `air_delivery` | 53050 | 53049 | 1 | Air delivery | CFM; scale x1 |
| Counters | `machine_powered_time` | 50015-50016 | 50014-50015 | 2 | Minutes controller has been energized | minutes; scale x1 |
| Counters | `compressor_enabled_time` | 50017-50018 | 50016-50017 | 2 | Minutes package has been enabled | minutes; scale x1 |
| Counters | `motor_running_time` | 50019-50020 | 50018-50019 | 2 | Minutes compressor has run | minutes; scale x1 |
| Counters | `compressor_loaded_time` | 50021-50022 | 50020-50021 | 2 | Minutes compressor has delivered air | minutes; scale x1 |
| Counters | `full_load_time` | 50023-50024 | 50022-50023 | 2 | Minutes compressor has been fully loaded | minutes; scale x1 |
| Counters | `motor_starts` | 50002-50003 | 50001-50002 | 2 | Motor starts | count; scale x1 |
| Counters | `load_cycles` | 50004-50005 | 50003-50004 | 2 | Load cycles | count; scale x1 |

This is the runtime selection for the single in-scope compressor. The complete inventory below remains broader and contains other controller families, exploratory points, and documented but unimplemented points. The dashboard Registry Explorer labels these 19 rows with their pilot cadence; other rows remain catalog references and are not part of the pilot feed. Identity separates configured compressor nameplate data from controller-register definitions, and does not treat WS Controller entries as applicable to this STS-profile compressor.

## Catalog status labels

| Current code label | Interpretation for this draft |
|---|---|
| `poc_live` | Marked as a live/currently collected point in code; not by itself proof of vendor documentation or cross-model validity. |
| `poc_extended` | Cataloged for reference; excluded from the one-compressor pilot runtime. Offline engineering tools may inspect these definitions separately. |
| `confirmed_hmi` | Code says compared with an HMI; inspect row notes because some still describe provisional evidence. |
| `provisional_scan` | Scan-derived/correlated; meaning or scale needs confirmation. |
| `documented_ws` | Cataloged from supplied WS Controller manual; applicability to installed hardware still needs confirmation. |
| `documented_not_implemented` | Catalog definition exists but normal collection does not implement it. |
| `catalog_only` | Cataloged, commonly holding-register configuration; not normal scheduled collection. Application remains read-only. |

## Full register inventory

Tables reflect the current code catalog. Scale/decoder are application metadata; the catalog does not consistently separate manual-specified conversion from inferred or HMI-matched conversion. `validate` means function code is unknown and must not be guessed.

### `analog_input`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `bui_board_voltage` / `AND_VOLT_BUI` | 53027 | 53026 | 1 | 4 | BUI board voltage | bui_board_voltage - V - x0.01 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `clock_battery_voltage` / `AND_VOLT_BATTERY` | 53028 | 53027 | 1 | 4 | Clock and memory battery voltage | clock_battery_voltage - V - x0.01 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `onboard_sensor_voltage` / `AND_VOLT_CE` | 53029 | 53028 | 1 | 4 | On-board sensor voltage | onboard_sensor_voltage - V - x0.01 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `sump_pressure` / `AND_PRES_SUMP` | 53030 | 53029 | 1 | 4 | Wet-side / sump pressure | sump_pressure - PSIG - x0.0625 | `raw` - `poc_live` | Scaling is specified by the STS document. |
| `package_discharge_pressure` / `AND_PRES_PKG` | 53031 | 53030 | 1 | 4 | Package discharge pressure | package_discharge_pressure - PSIG - x0.0625 | `raw` - `poc_live` | Scaling is specified by the STS document. |
| `oil_pressure` / `AND_PRES_OIL` | 53032 | 53031 | 1 | 4 | Oil pressure | oil_pressure - PSIG - x0.0625 | `raw` - `poc_live` | Scaling is specified by the STS document. |
| `differential_high_pressure` / `AND_PRES_HI` | 53033 | 53032 | 1 | 4 | Differential high pressure | differential_high_pressure - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `differential_low_pressure` / `AND_PRES_LO` | 53034 | 53033 | 1 | 4 | Differential low pressure | differential_low_pressure - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `differential_phi_minus_plo` / `AND_PRES_DP2` | 53035 | 53034 | 1 | 4 | High-minus-low differential pressure | differential_phi_minus_plo - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `oil_minus_limit_pressure` / `AND_PRES_DP3` | 53036 | 53035 | 1 | 4 | Oil-minus-limit pressure | oil_minus_limit_pressure - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `oil_pressure_alternate` / `AND_PRES_DP3_OIL` | 53037 | 53036 | 1 | 4 | Alternate oil pressure | oil_pressure_alternate - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `dry_side_pressure` / `AND_PRES_DRY` | 53038 | 53037 | 1 | 4 | Dry-side pressure | dry_side_pressure - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `interstage_pressure` / `AND_PRES_INT` | 53039 | 53038 | 1 | 4 | Interstage pressure | interstage_pressure - PSIG - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `network_pressure` / `AND_PRES_NET` | 53040 | 53039 | 1 | 4 | Plant network pressure | network_pressure - PSIG - x0.0625 | `raw` - `poc_live` | Scaling is specified by the STS document. |
| `discharge_temperature` / `AND_TMPR_COMPR` | 53041 | 53040 | 1 | 4 | Compressor discharge temperature | discharge_temperature - degF - x0.0625 | `raw` - `poc_live` | Scaling is specified by the STS document. |
| `separator_temperature` / `AND_TMPR_SEPARATOR` | 53042 | 53041 | 1 | 4 | Separator temperature | separator_temperature - degF - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `first_stage_discharge_temperature` / `AND_TMPR_INTERSTAGE` | 53043 | 53042 | 1 | 4 | First-stage discharge temperature | first_stage_discharge_temperature - degF - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `second_stage_inlet_temperature` / `AND_TMPR_INTERCOOLR` | 53044 | 53043 | 1 | 4 | Second-stage inlet temperature | second_stage_inlet_temperature - degF - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `dryer_temperature` / `AND_TMPR_DRYER` | 53045 | 53044 | 1 | 4 | Dryer temperature | dryer_temperature - degF - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `oil_injection_temperature` / `AND_TMPR_OIL_IN` | 53046 | 53045 | 1 | 4 | Oil injection temperature | oil_injection_temperature - degF - x0.0625 | `raw` - `poc_extended` | Scaling is specified by the STS document. |
| `package_power` / `AND_KW_PKG` | 53047 | 53046 | 1 | 4 | Package power | package_power - kW - x1 | `raw` - `poc_live` | Direct value; no additional scale is specified in the table. |
| `package_current` / `AND_AMP_PKG` | 53048 | 53047 | 1 | 4 | Package current | package_current - A - x1 | `raw` - `poc_live` | Direct value; no additional scale is specified in the table. |
| `delivery_percentage` / `AND_PCT_CFM` | 53049 | 53048 | 1 | 4 | Air delivery percentage | delivery_percentage - % - x1 | `raw` - `poc_live` | Direct value; no additional scale is specified in the table. |
| `air_delivery` / `AND_CFM` | 53050 | 53049 | 1 | 4 | Air delivery | air_delivery - CFM - x1 | `raw` - `poc_live` | Direct value; no additional scale is specified in the table. |

### `configuration_and_control`

The Sullair specification lists the clock tags at documented addresses 52516-52522. On the installed compressor, live read-only checks confirmed seconds at wire address 52515, minutes at 52516, day-of-month at 52518, and month at 52519. The clock block therefore uses a wire offset of two from the documented tag address on this unit, rather than the usual one-address offset. Milliseconds, hour, and year positions follow the adjacent sequence but have not yet been checked live.

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `clock_millisecond` / `CLOCK_MSEC` | 52516 | 52514 | 1 | 3 | Real-time clock milliseconds | clock_millisecond - ms - x1 | `raw` - `catalog_only` | Wire position inferred from adjacent fields; not live-verified. Read only in the application. |
| `clock_second` / `CLOCK_SEC` | 52517 | 52515 | 1 | 3 | Real-time clock second | clock_second - s - x1 | `raw` - `catalog_only` | Live-verified on the connected compressor; value cycles 0-59. Read only in the application. |
| `clock_minute` / `CLOCK_MIN` | 52518 | 52516 | 1 | 3 | Real-time clock minute | clock_minute - min - x1 | `raw` - `catalog_only` | Live-verified on the connected compressor. Read only in the application. |
| `clock_hour` / `CLOCK_HOUR` | 52519 | 52517 | 1 | 3 | Real-time clock hour | clock_hour - h - x1 | `raw` - `catalog_only` | Wire position inferred between live-verified fields; not yet live-verified. Read only in the application. |
| `clock_day` / `CLOCK_MDAY` | 52520 | 52518 | 1 | 3 | Real-time clock day of month | clock_day - - - x1 | `raw` - `catalog_only` | Live-verified on the connected compressor. Read only in the application. |
| `clock_month` / `CLOCK_MONTH` | 52521 | 52519 | 1 | 3 | Real-time clock month | clock_month - - - x1 | `raw` - `catalog_only` | Live-verified on the connected compressor. Read only in the application. |
| `clock_year` / `CLOCK_YEAR` | 52522 | 52520 | 1 | 3 | Real-time clock year | clock_year - - - x1 | `raw` - `catalog_only` | Wire position inferred after live-verified month; not yet live-verified. Read only in the application. |
| `unload_pressure_setpoint` / `UNLOAD` | 51015 | 51014 | 1 | 3 | Unload pressure | unload_pressure_setpoint - PSIG - x0.0625 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `load_pressure_setpoint` / `LOAD` | 51016 | 51015 | 1 | 3 | Load pressure | load_pressure_setpoint - PSIG - x0.0625 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `vfd_setpoint_pressure` / `SETPOINT` | 51017 | 51016 | 1 | 3 | VFD setpoint pressure | vfd_setpoint_pressure - PSIG - x0.0625 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `system_target_pressure` / `TARGET` | 51018 | 51017 | 1 | 3 | System target pressure | system_target_pressure - PSIG - x0.0625 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `unload_timer` / `UNLOAD_TIME` | 51019 | 51018 | 1 | 3 | Automatic unload timer | unload_timer - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `drain_interval` / `DRAIN_INTERVAL` | 51020 | 51019 | 1 | 3 | Drain interval | drain_interval - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `drain_time` / `DRAIN_TIME` | 51021 | 51020 | 1 | 3 | Drain time | drain_time - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `restart_time` / `RESTART_TIME` | 51022 | 51021 | 1 | 3 | Automatic restart delay | restart_time - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `wye_delta_time` / `WYE_DELTA_TIME` | 51023 | 51022 | 1 | 3 | Wye start duration | wye_delta_time - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `modulate_mode` / `MODULATE` | 51024 | 51023 | 1 | 3 | Modulation selection | modulate_mode - - - x1 | `modulate_mode` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `clear_recent` / `CLEAR_RECENT` | 51025 | 51024 | 1 | 3 | Clear recent VFD data flag | clear_recent - - - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `vfd_kwh_cost` / `VFD_KWHCOST` | 51026 | 51025 | 1 | 3 | Cost per kWh | vfd_kwh_cost - - - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `language` / `LANGUAGE` | 51027 | 51026 | 1 | 3 | Controller language selection | language - - - x1 | `language` - `catalog_only` | The specification's maximum field says 6, but its language list includes codes 7 and 8; treated as a likely typo, so catalog raw-value bounds are 0-8. Register is documented as read/write; application policy permits reads only. |
| `pressure_units` / `UNITS_PRESS` | 51028 | 51027 | 1 | 3 | Pressure unit selection | pressure_units - - - x1 | `pressure_units` - `catalog_only` | Codes are cataloged below from the project-provided list (0-2). Register is documented as read/write; application policy permits reads only. |
| `temperature_units` / `TEMP_UNITS` | 51029 | 51028 | 1 | 3 | Temperature unit selection | temperature_units - - - x1 | `temperature_units` - `catalog_only` | Values from the supplied register-definition excerpt; application policy permits reads only. |
| `mode_set` / `MODE_SET` | 51030 | 51029 | 1 | 3 | Operating mode setting | mode_set - - - x1 | `mode_set` - `catalog_only` | Values from the supplied register-definition excerpt; further detail references a `UM_...` entry not fully visible in the excerpt. Application policy permits reads only. |
| `spiral_valve_pressure_target` / `SPRL_TRGT_PRS` | 51066 | 51065 | 1 | 3 | Spiral valve pressure target | spiral_valve_pressure_target - PSIG - x0.0625 | `raw` - `catalog_only` | Raw minimum 800, default 2000, maximum 16000 per supplied excerpt. Documented as read/write; application policy permits reads only. |

### `controller_diagnostics`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `param_count` / `PARAM_COUNT` | 53002 | 53001 | 1 | 4 | Flash write count | flash_write_count - - - x1 | `raw` - `poc_extended` |  |
| `clock_ymd` / `CLOCK_YMD` | 53007 | 53006 | 1 | 4 | Packed controller date | controller_date - - - x1 | `packed_ymd` - `poc_extended` |  |
| `clock_hm` / `CLOCK_HM` | 53008 | 53007 | 1 | 4 | Packed controller hour and minute | controller_time - - - x1 | `packed_hm` - `poc_extended` |  |
| `clock_sf` / `CLOCK_SF` | 53009 | 53008 | 1 | 4 | Packed controller seconds and fractional seconds | controller_subsecond - - - x1 | `packed_sf` - `poc_extended` |  |
| `system_ticks` / `SYSTICKS` | 53010 | 53009 | 1 | 4 | Controller ticks | system_ticks - ticks - x1 | `raw` - `poc_extended` |  |
| `loop_count` / `LOOP_COUNT` | 53011 | 53010 | 1 | 4 | Controller loop count | loop_count - counts - x1 | `raw` - `poc_extended` |  |
| `while_count` / `WHILE_COUNT` | 53012 | 53011 | 1 | 4 | Main-loop trip count | main_loop_count - counts - x1 | `raw` - `poc_extended` |  |
| `user_interface_flags` / `UIFLAGS` | 53151 | 53150 | 1 | 4 | User-level setup flag bits | user_interface_flags - - - x1 | `bitfield` - `poc_extended` |  |

### `digital_io`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `logina` / `LOGINA` | 53019 | 53018 | 1 | 4 | Logical inputs 1-16 | logical_input_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `loginb` / `LOGINB` | 53020 | 53019 | 1 | 4 | Logical inputs 17-32 | logical_input_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `loginc` / `LOGINC` | 53021 | 53020 | 1 | 4 | Logical inputs 33-48 | logical_input_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `logind` / `LOGIND` | 53022 | 53021 | 1 | 4 | Logical inputs 49-64 | logical_input_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `logouta` / `LOGOUTA` | 53023 | 53022 | 1 | 4 | Logical outputs 1-16 | logical_output_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `logoutb` / `LOGOUTB` | 53024 | 53023 | 1 | 4 | Logical outputs 17-32 | logical_output_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `logoutc` / `LOGOUTC` | 53025 | 53024 | 1 | 4 | Logical outputs 33-48 | logical_output_bits - - - x1 | `bitfield` - `poc_extended` |  |
| `logoutd` / `LOGOUTD` | 53026 | 53025 | 1 | 4 | Logical outputs 49-64 | logical_output_bits - - - x1 | `bitfield` - `poc_extended` |  |

### `machine_status`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `fault` / `FAULT` | 53003 | 53002 | 1 | 4 | Active fault code | active_fault_code - - - x1 | `fault_code` - `poc_live` |  |
| `mode` / `MODE` | 53004 | 53003 | 1 | 4 | Operating mode of the machine | operating_mode - - - x1 | `mode_code` - `poc_live` |  |
| `state` / `MSTATE` | 53006 | 53005 | 1 | 4 | Main state of the machine | machine_state - - - x1 | `sts_state_code` - `poc_live` | Raw value 5 is shown as Standby on the installed STS controller; the Modbus specification labels it AUTOENABLED. |

### `minute_meters_and_counters`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `motor_starts` / `COUNT_STARTS_HI/LO` | 50002-50003 | 50001-50002 | 2 | 4 | Motor starts | motor_starts - count - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `load_cycles` / `COUNT_LOAD_HI/LO` | 50004-50005 | 50003-50004 | 2 | 4 | Load cycles | load_cycles - count - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `machine_powered_time` / `MIN_CONT_HI/LO` | 50015-50016 | 50014-50015 | 2 | 4 | Minutes controller has been energized | machine_powered_time - minutes - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `compressor_enabled_time` / `MIN_ENABLED_HI/LO` | 50017-50018 | 50016-50017 | 2 | 4 | Minutes package has been enabled | compressor_enabled_time - minutes - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `motor_running_time` / `MIN_RUN_HI/LO` | 50019-50020 | 50018-50019 | 2 | 4 | Minutes compressor has run | motor_running_time - minutes - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `compressor_loaded_time` / `MIN_LOADED_HI/LO` | 50021-50022 | 50020-50021 | 2 | 4 | Minutes compressor has delivered air | compressor_loaded_time - minutes - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |
| `full_load_time` / `MIN_FULLLOAD_HI/LO` | 50023-50024 | 50022-50023 | 2 | 4 | Minutes compressor has been fully loaded | full_load_time - minutes - x1 | `u32_hi_lo` - `poc_live` | High word first; combined as high * 65536 + low. |

All seven tracked counters are unsigned 32-bit values decoded high-word first:
`value = high * 65536 + low`, with range `[0, 2^32 - 1]` and rollover
modulus `M = 2^32`. The five minute meters count minutes; `motor_starts` and
`load_cycles` count events. A likely rollover is recorded only when
`previous >= 0.90 * (M - 1)` and `current <= 0.10 * (M - 1)`, with corrected
forward delta `M - previous + current`. Any other decrease is a reset
candidate and its negative raw delta is not consumption. If at least 75% of at
least five valid tracked counters decrease in one counter poll, each affected
counter is marked as a possible controller reset or replacement. The
controller identity is not available from these counter values, so replacement
cannot be confirmed. Invalid reads are recorded as one event per continuous
failure streak and a recovery event when a valid read returns. Counter samples
are kept raw through total retention; new numeric rollups exclude them.

### `parameter_change_diagnostics`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `parameter_change_date` / `PARAM_DATE` | 53013 | 53012 | 1 | 4 | Parameter change requested date | parameter_change_date - - - x1 | `raw` - `poc_extended` |  |
| `parameter_change_time` / `PARAM_TIME` | 53014 | 53013 | 1 | 4 | Parameter change requested time | parameter_change_time - - - x1 | `raw` - `poc_extended` |  |
| `parameter_change_error` / `PARAM_ERROR` | 53015 | 53014 | 1 | 4 | Parameter change requested error | parameter_change_error - - - x1 | `raw` - `poc_extended` |  |
| `parameter_change_number` / `PARAM_NUMB` | 53016 | 53015 | 1 | 4 | Parameter number changed | parameter_change_number - - - x1 | `raw` - `poc_extended` |  |
| `parameter_change_value` / `PARAM_DATA` | 53017 | 53016 | 1 | 4 | Present value of changed parameter | parameter_change_value - - - x1 | `raw` - `poc_extended` |  |
| `parameter_change_port` / `PARAM_PORT` | 53018 | 53017 | 1 | 4 | Port that requested the change | parameter_change_port - - - x1 | `raw` - `poc_extended` |  |

### `scheduling_settings`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `schedule_01_begin_time` / `TC_HM_1` | 51043 | 51042 | 1 | 3 | Schedule 1 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_01_control` / `TC_CTL_1` | 51044 | 51043 | 1 | 3 | Schedule 1 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_02_begin_time` / `TC_HM_2` | 51045 | 51044 | 1 | 3 | Schedule 2 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_02_control` / `TC_CTL_2` | 51046 | 51045 | 1 | 3 | Schedule 2 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_03_begin_time` / `TC_HM_3` | 51047 | 51046 | 1 | 3 | Schedule 3 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_03_control` / `TC_CTL_3` | 51048 | 51047 | 1 | 3 | Schedule 3 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_04_begin_time` / `TC_HM_4` | 51049 | 51048 | 1 | 3 | Schedule 4 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_04_control` / `TC_CTL_4` | 51050 | 51049 | 1 | 3 | Schedule 4 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_05_begin_time` / `TC_HM_5` | 51051 | 51050 | 1 | 3 | Schedule 5 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_05_control` / `TC_CTL_5` | 51052 | 51051 | 1 | 3 | Schedule 5 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_06_begin_time` / `TC_HM_6` | 51053 | 51052 | 1 | 3 | Schedule 6 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_06_control` / `TC_CTL_6` | 51054 | 51053 | 1 | 3 | Schedule 6 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_07_begin_time` / `TC_HM_7` | 51055 | 51054 | 1 | 3 | Schedule 7 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_07_control` / `TC_CTL_7` | 51056 | 51055 | 1 | 3 | Schedule 7 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_08_begin_time` / `TC_HM_8` | 51057 | 51056 | 1 | 3 | Schedule 8 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_08_control` / `TC_CTL_8` | 51058 | 51057 | 1 | 3 | Schedule 8 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_09_begin_time` / `TC_HM_9` | 51059 | 51058 | 1 | 3 | Schedule 9 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_09_control` / `TC_CTL_9` | 51060 | 51059 | 1 | 3 | Schedule 9 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_10_begin_time` / `TC_HM_10` | 51061 | 51060 | 1 | 3 | Schedule 10 begin time | schedule_begin_time - - - x1 | `packed_hm` - `catalog_only` | Packed HH:MM schedule value; documented as read/write, application reads only. |
| `schedule_10_control` / `TC_CTL_10` | 51062 | 51061 | 1 | 3 | Schedule 10 control bits | schedule_control_bits - - - x1 | `bitfield` - `catalog_only` | Bits encode remote unload, remote stop, offset selection, and day mask. |
| `schedule_offset_1` / `TC_OFF_A` | 51063 | 51062 | 1 | 3 | Schedule pressure offset 1 | schedule_pressure_offset - PSI - x1 | `raw` - `catalog_only` | The specification describes a pressure reduction; exact unit conversion should be validated. |
| `schedule_offset_2` / `TC_OFF_B` | 51064 | 51063 | 1 | 3 | Schedule pressure offset 2 | schedule_pressure_offset - PSI - x1 | `raw` - `catalog_only` | The specification describes a pressure reduction; exact unit conversion should be validated. |
| `schedule_offset_3` / `TC_OFF_C` | 51065 | 51064 | 1 | 3 | Schedule pressure offset 3 | schedule_pressure_offset - PSI - x1 | `raw` - `catalog_only` | The specification describes a pressure reduction; exact unit conversion should be validated. |

### `sequencing`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `superseq_state` / `SUPERSEQ_STATE` | 53005 | 53004 | 1 | 4 | ID compatible with supervisor sequencing | supervisor_sequence_state - - - x1 | `raw` - `poc_extended` |  |
| `sequence_capacity_01` / `SEQ_CAPACITY01` | 53153 | 53152 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_02` / `SEQ_CAPACITY02` | 53154 | 53153 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_03` / `SEQ_CAPACITY03` | 53155 | 53154 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_04` / `SEQ_CAPACITY04` | 53156 | 53155 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_05` / `SEQ_CAPACITY05` | 53157 | 53156 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_06` / `SEQ_CAPACITY06` | 53158 | 53157 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_07` / `SEQ_CAPACITY07` | 53159 | 53158 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_08` / `SEQ_CAPACITY08` | 53160 | 53159 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_09` / `SEQ_CAPACITY09` | 53161 | 53160 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_10` / `SEQ_CAPACITY10` | 53162 | 53161 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_11` / `SEQ_CAPACITY11` | 53163 | 53162 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_12` / `SEQ_CAPACITY12` | 53164 | 53163 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_13` / `SEQ_CAPACITY13` | 53165 | 53164 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_14` / `SEQ_CAPACITY14` | 53166 | 53165 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_15` / `SEQ_CAPACITY15` | 53167 | 53166 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_capacity_16` / `SEQ_CAPACITY16` | 53168 | 53167 | 1 | 4 | Sequence capacity by machine | sequence_capacity - - - x1 | `raw` - `poc_extended` | The specification names the value but does not define an additional scale. |
| `sequence_hours_00` / `SEQ_HOURS00` | 53169 | 53168 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_00` / `SEQ_MODE00` | 53186 | 53185 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_00` / `SEQ_STATUS00` | 53225 | 53224 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_01` / `SEQ_HOURS01` | 53170 | 53169 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_01` / `SEQ_MODE01` | 53187 | 53186 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_01` / `SEQ_STATUS01` | 53226 | 53225 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_02` / `SEQ_HOURS02` | 53171 | 53170 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_02` / `SEQ_MODE02` | 53188 | 53187 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_02` / `SEQ_STATUS02` | 53227 | 53226 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_03` / `SEQ_HOURS03` | 53172 | 53171 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_03` / `SEQ_MODE03` | 53189 | 53188 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_03` / `SEQ_STATUS03` | 53228 | 53227 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_04` / `SEQ_HOURS04` | 53173 | 53172 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_04` / `SEQ_MODE04` | 53190 | 53189 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_04` / `SEQ_STATUS04` | 53229 | 53228 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_05` / `SEQ_HOURS05` | 53174 | 53173 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_05` / `SEQ_MODE05` | 53191 | 53190 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_05` / `SEQ_STATUS05` | 53230 | 53229 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_06` / `SEQ_HOURS06` | 53175 | 53174 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_06` / `SEQ_MODE06` | 53192 | 53191 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_06` / `SEQ_STATUS06` | 53231 | 53230 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_07` / `SEQ_HOURS07` | 53176 | 53175 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_07` / `SEQ_MODE07` | 53193 | 53192 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_07` / `SEQ_STATUS07` | 53232 | 53231 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_08` / `SEQ_HOURS08` | 53177 | 53176 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_08` / `SEQ_MODE08` | 53194 | 53193 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_08` / `SEQ_STATUS08` | 53233 | 53232 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_09` / `SEQ_HOURS09` | 53178 | 53177 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_09` / `SEQ_MODE09` | 53195 | 53194 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_09` / `SEQ_STATUS09` | 53234 | 53233 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_10` / `SEQ_HOURS10` | 53179 | 53178 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_10` / `SEQ_MODE10` | 53196 | 53195 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_10` / `SEQ_STATUS10` | 53235 | 53234 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_11` / `SEQ_HOURS11` | 53180 | 53179 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_11` / `SEQ_MODE11` | 53197 | 53196 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_11` / `SEQ_STATUS11` | 53236 | 53235 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_12` / `SEQ_HOURS12` | 53181 | 53180 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_12` / `SEQ_MODE12` | 53198 | 53197 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_12` / `SEQ_STATUS12` | 53237 | 53236 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_13` / `SEQ_HOURS13` | 53182 | 53181 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_13` / `SEQ_MODE13` | 53199 | 53198 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_13` / `SEQ_STATUS13` | 53238 | 53237 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_14` / `SEQ_HOURS14` | 53183 | 53182 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_14` / `SEQ_MODE14` | 53200 | 53199 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_14` / `SEQ_STATUS14` | 53239 | 53238 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_15` / `SEQ_HOURS15` | 53184 | 53183 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_15` / `SEQ_MODE15` | 53201 | 53200 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_15` / `SEQ_STATUS15` | 53240 | 53239 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_hours_16` / `SEQ_HOURS16` | 53185 | 53184 | 1 | 4 | Sequence hours by machine | sequence_hours - hours - x1 | `raw` - `poc_extended` |  |
| `sequence_mode_16` / `SEQ_MODE16` | 53202 | 53201 | 1 | 4 | Sequence mode by machine | sequence_mode - - - x1 | `raw` - `poc_extended` |  |
| `sequence_status_16` / `SEQ_STATUS16` | 53241 | 53240 | 1 | 4 | Sequence operating status by machine | sequence_status - - - x1 | `raw` - `documented_not_implemented` |  |
| `sequence_next_to_load` / `SEQ_NEXT2LOAD` | 53203 | 53202 | 1 | 4 | Next machine to load | sequence_next_to_load - - - x1 | `raw` - `poc_extended` |  |
| `sequence_next_to_start` / `SEQ_NEXT2START` | 53204 | 53203 | 1 | 4 | Next machine to start | sequence_next_to_start - - - x1 | `raw` - `poc_extended` |  |
| `sequence_next_to_unload` / `SEQ_NEXT2UNLOAD` | 53205 | 53204 | 1 | 4 | Next machine to unload | sequence_next_to_unload - - - x1 | `raw` - `poc_extended` |  |
| `sequence_number_running` / `SEQ_NOMACHRUNNING` | 53206 | 53205 | 1 | 4 | Number of machines running | sequence_number_running - - - x1 | `raw` - `poc_extended` |  |
| `sequence_number_loaded` / `SEQ_NUMBERLOADED` | 53207 | 53206 | 1 | 4 | Number of machines loaded | sequence_number_loaded - - - x1 | `raw` - `poc_extended` |  |
| `sequence_system_pressure` / `SEQ_SYSTEMPRES` | 53258 | 53257 | 1 | 4 | Sequencing system pressure | sequence_system_pressure - - - x1 | `raw` - `poc_extended` |  |
| `sequence_pressure_01` / `SEQ_PRESS01` | 53209 | 53208 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_02` / `SEQ_PRESS02` | 53210 | 53209 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_03` / `SEQ_PRESS03` | 53211 | 53210 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_04` / `SEQ_PRESS04` | 53212 | 53211 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_05` / `SEQ_PRESS05` | 53213 | 53212 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_06` / `SEQ_PRESS06` | 53214 | 53213 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_07` / `SEQ_PRESS07` | 53215 | 53214 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_08` / `SEQ_PRESS08` | 53216 | 53215 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_09` / `SEQ_PRESS09` | 53217 | 53216 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_10` / `SEQ_PRESS10` | 53218 | 53217 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_11` / `SEQ_PRESS11` | 53219 | 53218 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_12` / `SEQ_PRESS12` | 53220 | 53219 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_13` / `SEQ_PRESS13` | 53221 | 53220 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_14` / `SEQ_PRESS14` | 53222 | 53221 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_15` / `SEQ_PRESS15` | 53223 | 53222 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |
| `sequence_pressure_16` / `SEQ_PRESS16` | 53224 | 53223 | 1 | 4 | Sequence pressure by machine | sequence_pressure - PSIG - x0.0625 | `raw` - `documented_not_implemented` | Pressure interpretation follows the analog pressure convention; validate on this controller before polling. |

### `sequencing_settings`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `sequence_mode_setting` / `SEQ_MODE` | 51031 | 51030 | 1 | 3 | Sequence mode setting | sequence_mode_setting - - - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_minutes` / `SEQ_MIN_HI/LO` | 51032-51033 | 51031-51032 | 2 | 3 | Sequence minutes | sequence_minutes - minutes - x1 | `u32_hi_lo` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_com_number` / `SEQ_COM` | 51034 | 51033 | 1 | 3 | Sequence communication number | sequence_com_number - - - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_machine_count` / `SEQ_MACHINES` | 51035 | 51034 | 1 | 3 | Number of sequence machines | sequence_machine_count - count - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_low_pressure` / `SEQ_LOWPRESS` | 51036 | 51035 | 1 | 3 | Sequence low pressure | sequence_low_pressure - PSIG - x0.0625 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_recovery_time` / `SEQ_RECOVERTIME` | 51037 | 51036 | 1 | 3 | Sequence recovery time | sequence_recovery_time - s - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_rotate_minutes` / `SEQ_ROTATEMINS` | 51038 | 51037 | 1 | 3 | Sequence rotate timer | sequence_rotate_minutes - minutes - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |
| `sequence_econnect_id` / `SEQ_ECONNECTID` | 51039 | 51038 | 1 | 3 | Deprecated eConnect ID | sequence_econnect_id - - - x1 | `raw` - `catalog_only` | Documented as read/write; this catalog and application policy permit reads only. |

### `undocumented_vfd_status`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `vfd_dc_link_voltage` / `VFD_STATUS_53092` | 53092 | 53091 | 1 | 4 | VSD DC-link voltage | vfd_dc_link_voltage - V - x1 | `raw` - `confirmed_hmi` | Undocumented VSD status register; raw values around 653-663 matched the HMI DC-link voltage range. Validate against a simultaneous HMI capture. |
| `vfd_motor_speed` / `VFD_STATUS_53089` | 53089 | 53088 | 1 | 4 | VSD main motor speed | vfd_motor_speed - rpm - x1 | `raw` - `confirmed_hmi` | Confirmed against the HMI motor-speed display by the operator; retain raw values for ongoing validation. |
| `vfd_drive_temperature` / `VFD_STATUS_53105` | 53105 | 53104 | 1 | 4 | VSD drive temperature | vfd_drive_temperature - degF - x0.0625 | `raw` - `confirmed_hmi` | Provisional live-scan mapping. Raw register 53105 decoded at 138.4°F during the scan, close to the operator HMI reading of 139.8°F; adjacent 53106 returned the same raw value. |
| `vfd_power` / `VFD_STATUS_53096` | 53096 | 53095 | 1 | 4 | VSD power | vfd_power - kW - x1 | `raw` - `provisional_scan` | Undocumented VSD status register; raw values around 25-26 tracked the HMI power display. Validate exact rounding and source semantics. |
| `vfd_status_53097` / `VFD_STATUS_53097` | 53097 | 53096 | 1 | 4 | Undocumented VSD status value 53097 | vfd_status_53097 - - - x1 | `raw` - `provisional_scan` | Raw value retained for correlation; meaning is not yet identified. |
| `vfd_status_53098` / `VFD_STATUS_53098` | 53098 | 53097 | 1 | 4 | Undocumented VSD status value 53098 | vfd_status_53098 - - - x1 | `raw` - `provisional_scan` | Raw value retained for correlation; meaning is not yet identified. |
| `vfd_motor_current` / `VFD_MOTOR_CURRENT` | 53099 | 53098 | 1 | 4 | VSD main motor current | vfd_motor_current - A - x0.1 | `raw` - `confirmed_hmi` | Undocumented VSD status register. Raw values 831-834 decode to 83.1-83.4 A and match the HMI reading of 83.3 A. Provisional until confirmed against a simultaneous capture. |
| `vfd_motor_temperature_protection` / `VFD_STATUS_53100` | 53100 | 53099 | 1 | 4 | VSD motor temperature protection percentage | vfd_motor_temperature_protection - % - x0.1 | `raw` - `confirmed_hmi` | Undocumented VSD status register; raw value 780 correlated with the HMI 78.5% display. Provisional. |
| `vfd_pressure` / `VFD_STATUS_53102` | 53102 | 53101 | 1 | 4 | VSD status pressure | vfd_pressure - PSIG - x0.0625 | `raw` - `provisional_scan` | Undocumented VSD status register; raw values around 1600 decode near 100 PSIG. Provisional duplicate/status value. |
| `vfd_frequency` / `VFD_STATUS_53103` | 53103 | 53102 | 1 | 4 | VSD output frequency | vfd_frequency - Hz - x0.01 | `raw` - `confirmed_hmi` | Confirmed against the HMI frequency display by the operator; raw values around 8093 decode to approximately 81.0 Hz. |

### `vfd`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `vfd_recent_capacity_000` / `VFD_R_PCT_00_HI/LO` | 50025-50026 | 50024-50025 | 2 | 4 | VFD recent minutes at 0% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_005` / `VFD_R_PCT_05_HI/LO` | 50027-50028 | 50026-50027 | 2 | 4 | VFD recent minutes at 5% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_010` / `VFD_R_PCT_10_HI/LO` | 50029-50030 | 50028-50029 | 2 | 4 | VFD recent minutes at 10% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_015` / `VFD_R_PCT_15_HI/LO` | 50031-50032 | 50030-50031 | 2 | 4 | VFD recent minutes at 15% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_020` / `VFD_R_PCT_20_HI/LO` | 50033-50034 | 50032-50033 | 2 | 4 | VFD recent minutes at 20% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_025` / `VFD_R_PCT_25_HI/LO` | 50035-50036 | 50034-50035 | 2 | 4 | VFD recent minutes at 25% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_030` / `VFD_R_PCT_30_HI/LO` | 50037-50038 | 50036-50037 | 2 | 4 | VFD recent minutes at 30% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_035` / `VFD_R_PCT_35_HI/LO` | 50039-50040 | 50038-50039 | 2 | 4 | VFD recent minutes at 35% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_040` / `VFD_R_PCT_40_HI/LO` | 50041-50042 | 50040-50041 | 2 | 4 | VFD recent minutes at 40% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_045` / `VFD_R_PCT_45_HI/LO` | 50043-50044 | 50042-50043 | 2 | 4 | VFD recent minutes at 45% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_050` / `VFD_R_PCT_50_HI/LO` | 50045-50046 | 50044-50045 | 2 | 4 | VFD recent minutes at 50% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_055` / `VFD_R_PCT_55_HI/LO` | 50047-50048 | 50046-50047 | 2 | 4 | VFD recent minutes at 55% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_060` / `VFD_R_PCT_60_HI/LO` | 50049-50050 | 50048-50049 | 2 | 4 | VFD recent minutes at 60% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_065` / `VFD_R_PCT_65_HI/LO` | 50051-50052 | 50050-50051 | 2 | 4 | VFD recent minutes at 65% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_070` / `VFD_R_PCT_70_HI/LO` | 50053-50054 | 50052-50053 | 2 | 4 | VFD recent minutes at 70% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_075` / `VFD_R_PCT_75_HI/LO` | 50055-50056 | 50054-50055 | 2 | 4 | VFD recent minutes at 75% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_080` / `VFD_R_PCT_80_HI/LO` | 50057-50058 | 50056-50057 | 2 | 4 | VFD recent minutes at 80% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_085` / `VFD_R_PCT_85_HI/LO` | 50059-50060 | 50058-50059 | 2 | 4 | VFD recent minutes at 85% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_090` / `VFD_R_PCT_90_HI/LO` | 50061-50062 | 50060-50061 | 2 | 4 | VFD recent minutes at 90% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_095` / `VFD_R_PCT_95_HI/LO` | 50063-50064 | 50062-50063 | 2 | 4 | VFD recent minutes at 95% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_capacity_100` / `VFD_R_PCT_100_HI/LO` | 50065-50066 | 50064-50065 | 2 | 4 | VFD recent minutes at 100% capacity | vfd_recent_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_000` / `VFD_L_PCT_00_HI/LO` | 50096-50097 | 50095-50096 | 2 | 4 | VFD lifetime minutes at 0% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_005` / `VFD_L_PCT_05_HI/LO` | 50098-50099 | 50097-50098 | 2 | 4 | VFD lifetime minutes at 5% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_010` / `VFD_L_PCT_10_HI/LO` | 50100-50101 | 50099-50100 | 2 | 4 | VFD lifetime minutes at 10% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_015` / `VFD_L_PCT_15_HI/LO` | 50102-50103 | 50101-50102 | 2 | 4 | VFD lifetime minutes at 15% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_020` / `VFD_L_PCT_20_HI/LO` | 50104-50105 | 50103-50104 | 2 | 4 | VFD lifetime minutes at 20% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_025` / `VFD_L_PCT_25_HI/LO` | 50106-50107 | 50105-50106 | 2 | 4 | VFD lifetime minutes at 25% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_030` / `VFD_L_PCT_30_HI/LO` | 50108-50109 | 50107-50108 | 2 | 4 | VFD lifetime minutes at 30% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_035` / `VFD_L_PCT_35_HI/LO` | 50110-50111 | 50109-50110 | 2 | 4 | VFD lifetime minutes at 35% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_040` / `VFD_L_PCT_40_HI/LO` | 50112-50113 | 50111-50112 | 2 | 4 | VFD lifetime minutes at 40% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_045` / `VFD_L_PCT_45_HI/LO` | 50114-50115 | 50113-50114 | 2 | 4 | VFD lifetime minutes at 45% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_050` / `VFD_L_PCT_50_HI/LO` | 50116-50117 | 50115-50116 | 2 | 4 | VFD lifetime minutes at 50% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_055` / `VFD_L_PCT_55_HI/LO` | 50118-50119 | 50117-50118 | 2 | 4 | VFD lifetime minutes at 55% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_060` / `VFD_L_PCT_60_HI/LO` | 50120-50121 | 50119-50120 | 2 | 4 | VFD lifetime minutes at 60% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_065` / `VFD_L_PCT_65_HI/LO` | 50122-50123 | 50121-50122 | 2 | 4 | VFD lifetime minutes at 65% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_070` / `VFD_L_PCT_70_HI/LO` | 50124-50125 | 50123-50124 | 2 | 4 | VFD lifetime minutes at 70% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_075` / `VFD_L_PCT_75_HI/LO` | 50126-50127 | 50125-50126 | 2 | 4 | VFD lifetime minutes at 75% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_080` / `VFD_L_PCT_80_HI/LO` | 50128-50129 | 50127-50128 | 2 | 4 | VFD lifetime minutes at 80% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_085` / `VFD_L_PCT_85_HI/LO` | 50130-50131 | 50129-50130 | 2 | 4 | VFD lifetime minutes at 85% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_090` / `VFD_L_PCT_90_HI/LO` | 50132-50133 | 50131-50132 | 2 | 4 | VFD lifetime minutes at 90% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_095` / `VFD_L_PCT_95_HI/LO` | 50134-50135 | 50133-50134 | 2 | 4 | VFD lifetime minutes at 95% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_capacity_100` / `VFD_L_PCT_100_HI/LO` | 50136-50137 | 50135-50136 | 2 | 4 | VFD lifetime minutes at 100% capacity | vfd_lifetime_capacity_minutes - minutes - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_total_cost` / `VFD_R_TOTAL_COST_HI/LO` | 50067-50068 | 50066-50067 | 2 | 4 | Total cost | cost - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_added_cost_load_unload` / `VFD_R_ADDED_COST_LOAD_UNLOAD_HI/LO` | 50069-50070 | 50068-50069 | 2 | 4 | Total added cost for load/unload | cost - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_added_cost_inlet_modulation` / `VFD_R_ADDED_COST_INLET_MODULATION_HI/LO` | 50071-50072 | 50070-50071 | 2 | 4 | Total added cost for inlet modulation | cost - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_added_cost_variable_displacement` / `VFD_R_ADDED_COST_VARIABLE_DISPLACEMENT_HI/LO` | 50073-50074 | 50072-50073 | 2 | 4 | Total added cost for variable displacement | cost - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_total_cubic_feet` / `VFD_R_TOTAL_CUBIC_FEET` | 50075 | 50074 | 1 | 4 | Total cubic feet | cubic_feet - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_total_kw_minutes` / `VFD_R_TOTAL_KW_MINUTES` | 50076 | 50075 | 1 | 4 | Total kW minutes | kw_minutes - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_estimated_inlet_mod_kw_minutes` / `VFD_R_ESTIMATED_INLET_MOD_KW_MINUTES` | 50077 | 50076 | 1 | 4 | Estimated inlet-modulation kW minutes | kw_minutes - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_estimated_load_unload_kw_minutes` / `VFD_R_ESTIMATED_LOAD_UNLOAD_KW_MINUTES` | 50078 | 50077 | 1 | 4 | Estimated load/unload kW minutes | kw_minutes - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_estimated_variable_displacement_kw_minutes` / `VFD_R_ESTIMATED_VARIABLE_DISPLACEMENT_KW_MINUTES` | 50079 | 50078 | 1 | 4 | Estimated variable-displacement kW minutes | kw_minutes - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_sample_minutes` / `VFD_R_SAMPLE_MINUTES_HI/LO` | 50080-50081 | 50079-50080 | 2 | 4 | Sample period minutes | sample_minutes - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_average_cfm` / `VFD_R_AVERAGE_CFM` | 50082 | 50081 | 1 | 4 | Average CFM | average_cfm - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_average_cfm_percentage` / `VFD_R_AVERAGE_CFM_PERCENTAGE` | 50083 | 50082 | 1 | 4 | Average CFM percentage | average_cfm_percentage - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_average_kw` / `VFD_R_AVERAGE_KW` | 50084 | 50083 | 1 | 4 | Average kW | average_kw - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_average_kw_percentage` / `VFD_R_AVERAGE_KW_PERCENTAGE` | 50085 | 50084 | 1 | 4 | Average kW percentage | average_kw_percentage - - - x1 | `raw` - `poc_extended` |  |
| `vfd_recent_total_thousand_cubic_feet` / `VFD_R_TOTAL_THOUSAND_CUBIC_FEET_HI/LO` | 50086-50087 | 50085-50086 | 2 | 4 | Total thousands of cubic feet | thousand_cubic_feet - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_total_kwh` / `VFD_R_TOTAL_KWH_HI/LO` | 50088-50089 | 50087-50088 | 2 | 4 | Total kWh | kwh - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_estimated_load_unload_kwh` / `VFD_R_ESTIMATED_LOAD_UNLOAD_KWH_HI/LO` | 50090-50091 | 50089-50090 | 2 | 4 | Estimated load/unload kWh | kwh - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_estimated_inlet_modulation_kwh` / `VFD_R_ESTIMATED_INLET_MODULATION_KWH_HI/LO` | 50092-50093 | 50091-50092 | 2 | 4 | Estimated inlet-modulation kWh | kwh - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_recent_estimated_variable_displacement_kwh` / `VFD_R_ESTIMATED_VARIABLE_DISPLACEMENT_KWH_HI/LO` | 50094-50095 | 50093-50094 | 2 | 4 | Estimated variable-displacement kWh | kwh - - - x1 | `u32_hi_lo` - `poc_extended` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_total_cost` / `VFD_L_TOTAL_COST_HI/LO` | 50138-50139 | 50137-50138 | 2 | 4 | Total cost | cost - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_added_cost_load_unload` / `VFD_L_ADDED_COST_LOAD_UNLOAD_HI/LO` | 50140-50141 | 50139-50140 | 2 | 4 | Total added cost for load/unload | cost - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_added_cost_inlet_modulation` / `VFD_L_ADDED_COST_INLET_MODULATION_HI/LO` | 50142-50143 | 50141-50142 | 2 | 4 | Total added cost for inlet modulation | cost - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_added_cost_variable_displacement` / `VFD_L_ADDED_COST_VARIABLE_DISPLACEMENT_HI/LO` | 50144-50145 | 50143-50144 | 2 | 4 | Total added cost for variable displacement | cost - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_total_cubic_feet` / `VFD_L_TOTAL_CUBIC_FEET` | 50146 | 50145 | 1 | 4 | Total cubic feet | cubic_feet - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_total_kw_minutes` / `VFD_L_TOTAL_KW_MINUTES` | 50147 | 50146 | 1 | 4 | Total kW minutes | kw_minutes - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_estimated_inlet_mod_kw_minutes` / `VFD_L_ESTIMATED_INLET_MOD_KW_MINUTES` | 50148 | 50147 | 1 | 4 | Estimated inlet-modulation kW minutes | kw_minutes - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_estimated_load_unload_kw_minutes` / `VFD_L_ESTIMATED_LOAD_UNLOAD_KW_MINUTES` | 50149 | 50148 | 1 | 4 | Estimated load/unload kW minutes | kw_minutes - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_estimated_variable_displacement_kw_minutes` / `VFD_L_ESTIMATED_VARIABLE_DISPLACEMENT_KW_MINUTES` | 50150 | 50149 | 1 | 4 | Estimated variable-displacement kW minutes | kw_minutes - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_sample_minutes` / `VFD_L_SAMPLE_MINUTES_HI/LO` | 50151-50152 | 50150-50151 | 2 | 4 | Sample period minutes | sample_minutes - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_average_cfm` / `VFD_L_AVERAGE_CFM` | 50153 | 50152 | 1 | 4 | Average CFM | average_cfm - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_average_cfm_percentage` / `VFD_L_AVERAGE_CFM_PERCENTAGE` | 50154 | 50153 | 1 | 4 | Average CFM percentage | average_cfm_percentage - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_average_kw` / `VFD_L_AVERAGE_KW` | 50155 | 50154 | 1 | 4 | Average kW | average_kw - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_average_kw_percentage` / `VFD_L_AVERAGE_KW_PERCENTAGE` | 50156 | 50155 | 1 | 4 | Average kW percentage | average_kw_percentage - - - x1 | `raw` - `documented_not_implemented` |  |
| `vfd_lifetime_total_thousand_cubic_feet` / `VFD_L_TOTAL_THOUSAND_CUBIC_FEET_HI/LO` | 50157-50158 | 50156-50157 | 2 | 4 | Total thousands of cubic feet | thousand_cubic_feet - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_total_kwh` / `VFD_L_TOTAL_KWH_HI/LO` | 50159-50160 | 50158-50159 | 2 | 4 | Total kWh | kwh - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_estimated_load_unload_kwh` / `VFD_L_ESTIMATED_LOAD_UNLOAD_KWH_HI/LO` | 50161-50162 | 50160-50161 | 2 | 4 | Estimated load/unload kWh | kwh - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_estimated_inlet_modulation_kwh` / `VFD_L_ESTIMATED_INLET_MODULATION_KWH_HI/LO` | 50163-50164 | 50162-50163 | 2 | 4 | Estimated inlet-modulation kWh | kwh - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |
| `vfd_lifetime_estimated_variable_displacement_kwh` / `VFD_L_ESTIMATED_VARIABLE_DISPLACEMENT_KWH_HI/LO` | 50165-50166 | 50164-50165 | 2 | 4 | Estimated variable-displacement kWh | kwh - - - x1 | `u32_hi_lo` - `documented_not_implemented` | High word first; combined as high * 65536 + low. |

### `warnings`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `warning_group_1` / `WARNA` | 50006 | 50005 | 1 | 4 | Warning bits 1-16 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_2` / `WARNB` | 50007 | 50006 | 1 | 4 | Warning bits 17-32 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_3` / `WARNC` | 50008 | 50007 | 1 | 4 | Warning bits 33-48 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_4` / `WARND` | 50009 | 50008 | 1 | 4 | Warning bits 49-64 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_5` / `WARNE` | 50010 | 50009 | 1 | 4 | Warning bits 65-80 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_6` / `WARNF` | 50011 | 50010 | 1 | 4 | Warning bits 81-96 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings mapped; active bits appear in the alarm summary. |
| `warning_group_7` / `WARNG` | 50012 | 50011 | 1 | 4 | Warning bits 97-112 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings are absent from the supplied excerpt; active bits remain unmapped. |
| `warning_group_8` / `WARNH` | 50013 | 50012 | 1 | 4 | Warning bits 113-128 | active_warning_bits - - - x1 | `bitfield` - `poc_extended` | Appendix C meanings are absent from the supplied excerpt; active bits remain unmapped. |
| `dryer_fault_code` / `DRYER_CODEF` | 50014 | 50013 | 1 | 4 | Dryer fault code | dryer_fault_code - - - x1 | `raw` - `poc_extended` |  |

### Appendix C warning bit meanings

Bit indices are zero-based within each 16-bit warning register. Warning numbers are the one-based positions across groups A-H. Empty cells are not defined in the supplied appendix. Groups G and H are absent from this excerpt; their active bits are shown as unmapped. `DRYER_CODEF` is a separate numeric code and is not decoded by this bit table. Warning words are read live with the normal process poll and are not written to trend history or telemetry exports.

| Bit index | Warning A | Warning B | Warning C | Warning D | Warning E | Warning F |
|---:|---|---|---|---|---|---|
| 0 | Fluid filter | Fluid filter | Dryer Fault | Temp 4 high | HI Temp PKG Out | Spiral Valve System |
| 1 | Separator | Separator | Dryer Overload Fault | Temp 4 low | LO Temp PKG Out | Spiral Valve Operation |
| 2 | Air filter | Air filter | Dryer High Temp Fault | Temp 5 high | HI Temp SOILLO | Spiral Valve Comm. |
| 3 | Oil analysis | High Temp Compressor | Dryer Low Temp Fault | Temp 5 low | LO Temp SOILLO |  |
| 4 | Oil change | Low Temp Compressor | Dryer High Temp Warning | Temp 6 high | HI TEMP_13 |  |
| 5 | Maintenance | High Temp Separator | Dryer Low Temp Warning | Temp 6 low | LO TEMP_13 |  |
| 6 |  | Low Temp Separator | Not Commissioned | Temp 7 high | HI TEMP_14 |  |
| 7 |  | High Temp Interstate | Brownout | Temp 7 low | LO TEMP_14 |  |
| 8 |  | Low Temp Interstate | Dryer high Moisture | Temp 8 high | HI TEMP_15 |  |
| 9 |  | Power int |  | Temp 8 low | LO TEMP_15 |  |
| 10 |  | Seq comm. |  | Temp 9 high | HI TEMP_16 |  |
| 11 |  | User |  | Temp 9 low | LO TEMP_16 |  |
| 12 |  | Battery |  | Temp 0 high |  |  |
| 13 |  | Dryer |  | Temp 0 low |  |  |
| 14 |  | VFD Overtemp |  | DP2 High |  |  |
| 15 |  | Ethernet |  | High Interstage Press |  |  |


### `ws_controller_identity`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `ws_controller_software_date` / `SW_PNCE_DATE` | 30063 | 30062 | 1 | 4 | WS controller software release date | ws_controller_software_date - - - x1 | `packed_ymd` - `documented_ws` |  |
| `ws_ui_software_part_number` / `SW_PNCE_HIGH/LOW` | 30061-30062 | 30060-30061 | 2 | 4 | WS controller software part number | ws_controller_software_part_number - - - x1 | `sullair_part_number` - `documented_ws` | Two words form the suffix of 02250xxx-yyy. |
| `ws_ui_software_manufacturing_date` / `SW_UIPN_DATE` | 30525 | 30524 | 1 | 4 | WS user-interface software date | ws_ui_software_manufacturing_date - - - x1 | `packed_ymd` - `documented_ws` |  |
| `ws_commissioning_date` / `COMMISS_DATE` | 30528 | 30527 | 1 | 4 | WS controller commissioning date | ws_commissioning_date - - - x1 | `packed_ymd` - `documented_ws` |  |
| `ws_ui_board_manufacturing_date` / `BOARD_UI_MFG_DATE` | 30529 | 30528 | 1 | 4 | WS user-interface board manufacturing date | ws_ui_board_manufacturing_date - - - x1 | `packed_ymd` - `documented_ws` |  |
| `ws_ce_board_manufacturing_date` / `BOARD_CE_MFG_DATE` | 30530 | 30529 | 1 | 4 | WS control-engine board manufacturing date | ws_ce_board_manufacturing_date - - - x1 | `packed_ymd` - `documented_ws` |  |
| `ws_control_engine_serial` / `BOARD_SNCE` | 30711-30720 | 30710-30719 | 10 | 4 | WS control-engine serial number | ws_control_engine_serial - - - x1 | `ascii_text` - `documented_ws` | Ten ASCII characters at 30711-30720. |
| `ws_user_interface_serial` / `BOARD_SNUI` | 30721-30730 | 30720-30729 | 10 | 4 | WS user-interface serial number | ws_user_interface_serial - - - x1 | `ascii_text` - `documented_ws` | Ten ASCII characters at 30721-30730. |
| `ws_control_engine_hardware_part_number` / `BOARD_PNCE_HIGH/LOW` | 30741-30742 | 30740-30741 | 2 | 4 | WS control-engine hardware part number | ws_control_engine_hardware_part_number - - - x1 | `sullair_part_number` - `documented_ws` | Two words form the suffix of 02250xxx-yyy. |
| `ws_user_interface_hardware_part_number` / `BOARD_PNUI_HIGH/LOW` | 30743-30744 | 30742-30743 | 2 | 4 | WS user-interface hardware part number | ws_user_interface_hardware_part_number - - - x1 | `sullair_part_number` - `documented_ws` | Two words form the suffix of 02250xxx-yyy. |

### `ws_machine_status`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `ws_state` / `STATE` | 30007 | 30006 | 1 | 4 | WS Controller compressor operating state | ws_machine_state - - - x1 | `state_code` - `documented_ws` | Documented WS Controller STATE register. Labels are sourced from the Compressor Operating State table. |

### `ws_vfd_measurements`

| Key / tag | Register | Wire | Width | FC | Meaning | Metric - unit - scale | Decoder - status | Notes |
|---|---:|---:|---:|---:|---|---|---|---|
| `ws_vfd_power` / `VFD_Y_POUT` | 30026 | 30025 | 1 | 4 | WS VSD output power | ws_vfd_power - kW - x0.1 | `raw` - `documented_ws` |  |
| `ws_vfd_actual_percentage` / `VFD_ACTUAL_PCT` | 30029 | 30028 | 1 | 4 | WS VSD actual delivery percentage | ws_vfd_actual_percentage - % - x0.01 | `raw` - `documented_ws` |  |
| `ws_vfd_actual_frequency` / `VFD_ACTUAL_FREQ` | 30030 | 30029 | 1 | 4 | WS VSD actual frequency | ws_vfd_actual_frequency - Hz - x0.01 | `raw` - `documented_ws` |  |
| `ws_vfd_actual_speed` / `VFD_ACTUAL_SPEED` | 30031 | 30030 | 1 | 4 | WS VSD actual motor speed | ws_vfd_actual_speed - rpm - x1 | `raw` - `documented_ws` |  |
| `ws_vfd_motor_current` / `VFD_MOTOR_CURRENT` | 30032 | 30031 | 1 | 4 | WS VSD motor current | ws_vfd_motor_current - A - x0.1 | `raw` - `documented_ws` |  |
| `ws_vfd_unit_temperature` / `VFD_UNIT_TEMP` | 30033 | 30032 | 1 | 4 | WS VSD unit temperature | ws_vfd_unit_temperature - degF - x0.0625 | `raw` - `documented_ws` |  |
| `ws_vfd_motor_temperature` / `VFD_MOTOR_TEMP` | 30034 | 30033 | 1 | 4 | WS VSD motor temperature protection | ws_vfd_motor_temperature - % - x0.1 | `raw` - `documented_ws` |  |
| `ws_vfd_dc_link_voltage` / `VFD_DCLINK_VOLTAGE` | 30036 | 30035 | 1 | 4 | WS VSD DC-link voltage | ws_vfd_dc_link_voltage - V - x1 | `raw` - `documented_ws` |  |

### `user_data_log` - repeated record layout

The code expands 200 records. Layout spans documented registers 55001–56000; each record is 5 words. For record number `n` (1–200), add `(n - 1) × 5` to each field's record 001 address. Function code is not validated; do not poll until protocol behavior is confirmed.

| Field | Record 001 address | Width | FC | Meaning | Metric / decoder |
|---|---:|---:|---:|---|---|
| `date` | 55001 | 1 | validate | User log event date | user_event_date / `packed_ymd` |
| `time` | 55002 | 1 | validate | User log event time | user_event_time / `packed_hm` |
| `minute_meter` | 55003 | 2 | validate | User log event minute meter | user_event_minute_meter / `u32_hi_lo` |
| `code` | 55005 | 1 | validate | User log event code | user_event_code / `raw` |

### `adjustment_change_log` - repeated record layout

The code expands 200 records. Layout spans documented registers 57001–58600; each record is 8 words. For record number `n` (1–200), add `(n - 1) × 8` to each field's record 001 address. Function code is not validated; do not poll until protocol behavior is confirmed.

| Field | Record 001 address | Width | FC | Meaning | Metric / decoder |
|---|---:|---:|---:|---|---|
| `count` | 57001 | 1 | validate | Adjustment-write count | adjustment_write_count / `raw` |
| `date` | 57002 | 1 | validate | Parameter-change date | adjustment_date / `raw` |
| `time` | 57003 | 1 | validate | Parameter-change time | adjustment_time / `raw` |
| `error` | 57004 | 1 | validate | Parameter-change error | adjustment_error / `raw` |
| `register_number` | 57005 | 1 | validate | Changed parameter number | adjustment_register_number / `raw` |
| `old_value` | 57006 | 1 | validate | Parameter old value | adjustment_old_value / `raw` |
| `new_value` | 57007 | 1 | validate | Parameter new value | adjustment_new_value / `raw` |
| `port` | 57008 | 1 | validate | Port that requested the change | adjustment_port / `raw` |

## Known gaps and review points

- **8.2.2 Modbus Analog Input:** Register rows are absent from the supplied revision.
- **8.2.3 Modbus Digital Input:** Register rows are absent from the supplied revision.
- **8.2.4 Timer for Machine Control:** Register rows are absent from the supplied revision.
- **8.1.5.7 Last Status:** Register rows are absent from the supplied revision.
- Some sections appear in the supplied STS contents but have no register rows; do not infer addresses.
- Undocumented VSD points are scan/HMI-derived. Reconcile meaning, model scope, units, scale, and evidence against simultaneous captures.
- The catalog combines STS and WS Controller address spaces. Identify the installed controller/model for each compressor before treating entries as interchangeable.
- Not every register has a source page citation, and scale provenance is not consistently recorded.
- `docs/SCAN_REGISTERS.md` reports 235 input and 55 holding definitions for its scan path; reconcile those figures with the wider catalog and document precisely which subset they count.

## Supplied manuals

| File | Use / caveat |
|---|---|
| `specifications/02250236-348_STS_Modbus.pdf` | STS Modbus register source; add page/section citations per range during reconciliation. |
| `specifications/Modbus Specification for WS Controller.pdf` | WS Controller measurements and identity; confirm installed hardware applicability. |
| `specifications/Supervisor+WS+STS_Seq+Prtcl_02250161-162(r04).pdf` | Sequencing/protocol source in repository; reconcile coverage with catalog. |

## Reconciliation checklist

1. Verify each range and field against the PDFs; record page/section and model scope.
2. Separate vendor facts, application decoding, and scan-derived observations.
3. Confirm AI-useful points, sampling intervals, and payload requirements.
4. Resolve gaps, address overlaps, scales, word order, bit/enum meanings, and protocol validation.
5. Make this Markdown canonical and have runtime catalog and scheduled point lists consume it, removing duplicated definitions.

## Enum labels currently in code

The language and pressure-unit mappings below are verified against page 25 of `02250236-348_STS_Modbus.pdf`. Other enum groups retain their existing verification status.

**STS modes:** 0 = Manually stopped; 1 = Constant mode; 2 = Automatic mode

**Controller language selection (register 51027):** 0 = English; 1 = Chinese; 3 = French; 4 = German; 5 = Japanese; 6 = Portuguese; 7 = Russian; 8 = Spanish. Code 2 is not listed on page 25 and remains unlabeled. The specification's separate maximum field says 6 despite listing codes 7 and 8; this is treated as a likely documentation typo pending vendor clarification.

**Pressure unit selection (register 51028):** 0 = psig; 1 = bar; 2 = kPa.

**Temperature unit selection (register 51029):** 0 = degF; 1 = degC.

**Mode setting (register 51030):** 1 = Constant; 2 = Auto. The supplied excerpt refers to a `UM_...` entry for additional details; its full identifier is not visible in the excerpt.

**STS states:** 1 = Power-up; 2 = Faulted; 3 = Ready; 4 = Enabled; 5 = Standby on the installed controller (Modbus specification label: Auto-enabled); 6 = Waiting for blowdown; 7 = Prestart; 8 = Start; 9 = Pause; 10 = Unloaded; 11 = Loading; 12 = Full load; 13 = Modulating; 14 = Stopping; 15 = Remote unload; 16 = Remote stopping; 17 = Faulting; 18 = Unloading; 19 = Remote unloading; 20 = Pre-cool dryer; 21 = Flush water; 22 = Fill water; 23 = Jog water pump; 24 = Post-run fluid pump; 25 = Pre-run fluid pump; 26 = Post-run fluid pump - remote; 27 = Post-run fluid pump - automatic; 28 = Brownout

---

First-pass rendering from the current application catalog. **This Markdown is not yet the application source of truth.**
