"""Structured, read-only catalog of Sullair controller register definitions.

The STS entries are reconciled against Sullair specification 02250236-348.
Separate WS Controller entries and scan-derived VSD entries are explicitly
marked by category and status; they are not evidence of STS support. The
catalog describes registers; it does not perform Modbus I/O and intentionally
exposes no write operation. ``function_code`` describes the documented read
function where the specification makes that clear. A value of ``None`` means
the register layout is documented but the function code still needs protocol
validation.

Documented register numbers are one-based. ``wire_address`` is normally the
zero-based address sent in a Modbus request; explicit per-entry overrides
preserve field-checked device offsets and are called out in the entry notes.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Iterator, Sequence


SPECIFICATION = "Sullair STS Modbus Specification 02250236-348"
SPECIFICATION_URL = (
    "https://ifixcompressors.com/controllers/Controller_Docs/"
    "104E1580-FCBE-4C13-86BF-94DFCE5F4F21.pdf"
)

READ_INPUT_REGISTERS = 4
READ_HOLDING_REGISTERS = 3
MODBUS_FUNCTION_DESCRIPTIONS = {
    3: "Read holding registers",
    4: "Read input registers",
    6: "Write single register",
    16: "Preset multiple registers",
}
FAULT_CODE_MIN = 256
FAULT_CODE_MAX = 4096


@dataclass(frozen=True, slots=True)
class RegisterValueLabel:
    """Documented text for one raw register value."""

    register_key: str
    raw_value: int
    label: str
    description: str = ""
    model_scope: str = ""
    source_document: str = SPECIFICATION
    source_page: str = ""
    verified: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "register_key": self.register_key,
            "raw_value": self.raw_value,
            "label": self.label,
            "description": self.description,
            "model_scope": self.model_scope,
            "source_document": self.source_document,
            "source_page": self.source_page,
            "verified": self.verified,
        }


@dataclass(frozen=True, slots=True)
class RegisterBitLabel:
    """Documented meaning for one set bit in a register bitfield."""

    register_key: str
    bit_index: int
    warning_number: int
    label: str
    model_scope: str
    source_document: str = SPECIFICATION
    source_page: str = "Appendix C"
    verified: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "register_key": self.register_key,
            "bit_index": self.bit_index,
            "warning_number": self.warning_number,
            "label": self.label,
            "model_scope": self.model_scope,
            "source_document": self.source_document,
            "source_page": self.source_page,
            "verified": self.verified,
        }


# The supplied revision lists these sections in its table of contents, but
# does not include their register rows in the body. Keep them explicit rather
# than guessing addresses.
DOCUMENTATION_GAPS = {
    "8.2.2 Modbus Analog Input": "Register rows are absent from the supplied revision.",
    "8.2.3 Modbus Digital Input": "Register rows are absent from the supplied revision.",
    "8.2.4 Timer for Machine Control": "Register rows are absent from the supplied revision.",
    "8.1.5.7 Last Status": "Register rows are absent from the supplied revision.",
}


@dataclass(frozen=True, slots=True)
class RegisterDefinition:
    """Metadata for one documented register or contiguous register pair."""

    key: str
    tag: str
    address: int
    description: str
    category: str
    function_code: int | None
    access: str
    width: int = 1
    metric: str | None = None
    unit: str | None = None
    scale: float = 1.0
    raw_type: str = "uint16"
    decoder: str | None = None
    minimum: int | float | None = None
    default: int | float | None = None
    maximum: int | float | None = None
    implementation_status: str = "catalog_only"
    documented_write_capable: bool = False
    notes: str = ""
    wire_address_override: int | None = None

    @property
    def wire_address(self) -> int:
        """Return the zero-based address used in the Modbus request."""

        return self.wire_address_override if self.wire_address_override is not None else self.address - 1

    @property
    def address_end(self) -> int:
        return self.address + self.width - 1

    @property
    def addresses(self) -> tuple[int, ...]:
        return tuple(range(self.address, self.address_end + 1))

    @property
    def read_only_for_application(self) -> bool:
        """The application policy is read-only, including holding registers."""

        return True

    def decode(self, raw_registers: Sequence[int]) -> int | float | dict[str, object]:
        """Decode raw register words using this entry's documented metadata.

        This helper is deliberately conservative: it applies only the scale,
        word ordering, and bit/enum labels represented in this catalog.  It
        does not guess undocumented conversions.
        """

        if len(raw_registers) != self.width:
            raise ValueError(
                f"{self.key} expects {self.width} register word(s), "
                f"received {len(raw_registers)}"
            )

        if self.width == 2:
            value = (raw_registers[0] << 16) | raw_registers[1]
        else:
            value = raw_registers[0]

        if self.decoder == "bitfield":
            return {
                "raw": value,
                "hex": f"0x{value:04X}",
                "active_bits": [bit for bit in range(16) if value & (1 << bit)],
            }

        if self.decoder == "mode_code":
            return {"raw": value, "label": MODE_CODES.get(value, "Unknown mode")}

        if self.decoder == "language":
            return {"raw": value, "label": LANGUAGE_CODES.get(value, "Unlisted language code")}

        if self.decoder == "pressure_units":
            return {
                "raw": value,
                "label": PRESSURE_UNIT_CODES.get(value, "Unlisted pressure unit code"),
            }

        if self.decoder == "temperature_units":
            return {
                "raw": value,
                "label": TEMPERATURE_UNIT_CODES.get(value, "Unlisted temperature unit code"),
            }

        if self.decoder == "mode_set":
            return {"raw": value, "label": MODE_SET_CODES.get(value, "Unlisted operating mode code")}

        if self.decoder == "state_code":
            return {"raw": value, "label": STATE_CODES.get(value, "Unknown state")}

        if self.decoder == "sts_state_code":
            return {"raw": value, "label": STS_STATE_CODES.get(value, "Unknown state")}

        if self.decoder == "fault_code":
            return {
                "raw": value,
                "is_current_fault": FAULT_CODE_MIN <= value <= FAULT_CODE_MAX,
                "label": (
                    "Fault code; consult Appendix A"
                    if FAULT_CODE_MIN <= value <= FAULT_CODE_MAX
                    else "No current fault indicated"
                ),
            }

        if self.decoder == "packed_ymd":
            year = 1980 + ((value >> 9) & 0x7F)
            month = (value >> 5) & 0x0F
            day = value & 0x1F
            return {
                "raw": value,
                "label": f"{year:04d}-{month:02d}-{day:02d}",
                "year": year,
                "month": month,
                "day": day,
            }

        # Decode the documented CLOCK_HM bit fields: five hour bits and six minute bits.
        if self.decoder == "packed_hm":
            hour = (value >> 6) & 0x1F
            minute = value & 0x3F
            return {
                "raw": value,
                "label": f"{hour:02d}:{minute:02d}",
                "hour": hour,
                "minute": minute,
            }

        # Keep the fractional subsecond bits raw; the manual does not specify their time base.
        if self.decoder == "packed_sf":
            second = (value >> 10) & 0x3F
            fraction = value & 0x03FF
            return {
                "raw": value,
                "label": f"{second:02d}",
                "second": second,
                "fraction_raw": fraction,
            }

        if self.decoder == "ascii_text":
            chars: list[int] = []
            for word in raw_registers:
                if word > 0xFF:
                    chars.extend((word >> 8, word & 0xFF))
                else:
                    chars.append(word & 0xFF)
            text = bytes(chars).decode("ascii", errors="replace").rstrip("\x00 ")
            return {"raw": list(raw_registers), "label": text, "text": text}

        if self.decoder == "sullair_part_number":
            if self.width != 2:
                raise ValueError("sullair_part_number requires two register words")
            part_number = f"02250{raw_registers[0]:03d}-{raw_registers[1]:03d}"
            return {"raw": list(raw_registers), "label": part_number, "part_number": part_number}

        if self.scale != 1.0:
            return round(value * self.scale, 6)
        return value

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "tag": self.tag,
            "documented_address": self.address,
            "documented_address_end": self.address_end,
            "wire_address": self.wire_address,
            "wire_address_override": self.wire_address_override,
            "width": self.width,
            "function_code": self.function_code,
            "function_description": (
                MODBUS_FUNCTION_DESCRIPTIONS.get(self.function_code)
                if self.function_code is not None
                else None
            ),
            "bit_labels": [
                label.to_dict() for label in WARNING_BIT_LABELS.get(self.key, ())
            ],
            "access": self.access,
            "description": self.description,
            "category": self.category,
            "metric": self.metric,
            "unit": self.unit,
            "scale": self.scale,
            "raw_type": self.raw_type,
            "decoder": self.decoder,
            "minimum": self.minimum,
            "default": self.default,
            "maximum": self.maximum,
            "implementation_status": self.implementation_status,
            "documented_write_capable": self.documented_write_capable,
            "application_read_only": True,
            "notes": self.notes,
        }


def _input(
    key: str,
    tag: str,
    address: int,
    description: str,
    metric: str,
    *,
    category: str,
    unit: str | None = None,
    scale: float = 1.0,
    raw_type: str = "uint16",
    decoder: str | None = None,
    width: int = 1,
    status: str = "catalog_only",
    notes: str = "",
) -> RegisterDefinition:
    return RegisterDefinition(
        key=key,
        tag=tag,
        address=address,
        description=description,
        category=category,
        function_code=READ_INPUT_REGISTERS,
        access="input_read_only",
        width=width,
        metric=metric,
        unit=unit,
        scale=scale,
        raw_type=raw_type,
        decoder=decoder,
        implementation_status=status,
        notes=notes,
    )


def _pair(
    key: str,
    tag: str,
    address: int,
    description: str,
    metric: str,
    *,
    category: str,
    unit: str | None = None,
    decoder: str = "u32_hi_lo",
    status: str = "catalog_only",
    notes: str = "High word first; combined as high * 65536 + low.",
) -> RegisterDefinition:
    return _input(
        key,
        tag,
        address,
        description,
        metric,
        category=category,
        unit=unit,
        raw_type="uint32",
        decoder=decoder,
        width=2,
        status=status,
        notes=notes,
    )


def _holding(
    key: str,
    tag: str,
    address: int,
    description: str,
    metric: str,
    *,
    category: str,
    unit: str | None = None,
    scale: float = 1.0,
    raw_type: str = "uint16",
    decoder: str | None = None,
    width: int = 1,
    minimum: int | float | None = None,
    default: int | float | None = None,
    maximum: int | float | None = None,
    notes: str = "",
    wire_address_override: int | None = None,
) -> RegisterDefinition:
    return RegisterDefinition(
        key=key,
        tag=tag,
        address=address,
        description=description,
        category=category,
        function_code=READ_HOLDING_REGISTERS,
        access="holding_documented_read_write",
        width=width,
        metric=metric,
        unit=unit,
        scale=scale,
        raw_type=raw_type,
        decoder=decoder,
        minimum=minimum,
        default=default,
        maximum=maximum,
        documented_write_capable=True,
        notes=notes,
        wire_address_override=wire_address_override,
    )


def _log_register(
    key: str,
    tag: str,
    address: int,
    description: str,
    metric: str,
    *,
    category: str,
    width: int = 1,
    raw_type: str = "uint16",
    decoder: str | None = None,
    notes: str = "Function code requires protocol validation before polling.",
) -> RegisterDefinition:
    return RegisterDefinition(
        key=key,
        tag=tag,
        address=address,
        description=description,
        category=category,
        function_code=None,
        access="documented_log_read_only",
        width=width,
        metric=metric,
        raw_type=raw_type,
        decoder=decoder,
        implementation_status="documented_not_implemented",
        notes=notes,
    )


MODE_CODES = {
    0: "Manually stopped",
    1: "Constant mode",
    2: "Automatic mode",
}

# The supplied language list includes codes 7 and 8 although its maximum field
# says 6. Treat that limit as a likely document typo and retain all listed codes.
# Code 2 remains unassigned because it is absent from the supplied mapping.
LANGUAGE_CODES = {
    0: "English",
    1: "Chinese",
    3: "French",
    4: "German",
    5: "Japanese",
    6: "Portuguese",
    7: "Russian",
    8: "Spanish",
}

PRESSURE_UNIT_CODES = {
    0: "psig",
    1: "bar",
    2: "kPa",
}

TEMPERATURE_UNIT_CODES = {
    0: "degF",
    1: "degC",
}

MODE_SET_CODES = {
    1: "Constant",
    2: "Auto",
}

# Appendix C assigns local bit indices 0-15 to warning meanings A-F. Blank
# cells are intentionally omitted; the excerpt supplies no meaning for them.
_WARNING_APPENDIX_C_COLUMNS = (
    ("warning_group_1", "Warning A"),
    ("warning_group_2", "Warning B"),
    ("warning_group_3", "Warning C"),
    ("warning_group_4", "Warning D"),
    ("warning_group_5", "Warning E"),
    ("warning_group_6", "Warning F"),
)
_WARNING_APPENDIX_C_ROWS: tuple[tuple[str | None, ...], ...] = (
    ("Fluid filter", "Fluid filter", "Dryer Fault", "Temp 4 high", "HI Temp PKG Out", "Spiral Valve System"),
    ("Separator", "Separator", "Dryer Overload Fault", "Temp 4 low", "LO Temp PKG Out", "Spiral Valve Operation"),
    ("Air filter", "Air filter", "Dryer High Temp Fault", "Temp 5 high", "HI Temp SOILLO", "Spiral Valve Comm."),
    ("Oil analysis", "High Temp Compressor", "Dryer Low Temp Fault", "Temp 5 low", "LO Temp SOILLO", None),
    ("Oil change", "Low Temp Compressor", "Dryer High Temp Warning", "Temp 6 high", "HI TEMP_13", None),
    ("Maintenance", "High Temp Separator", "Dryer Low Temp Warning", "Temp 6 low", "LO TEMP_13", None),
    (None, "Low Temp Separator", "Not Commissioned", "Temp 7 high", "HI TEMP_14", None),
    (None, "High Temp Interstate", "Brownout", "Temp 7 low", "LO TEMP_14", None),
    (None, "Low Temp Interstate", "Dryer high Moisture", "Temp 8 high", "HI TEMP_15", None),
    (None, "Power int", None, "Temp 8 low", "LO TEMP_15", None),
    (None, "Seq comm.", None, "Temp 9 high", "HI TEMP_16", None),
    (None, "User", None, "Temp 9 low", "LO TEMP_16", None),
    (None, "Battery", None, "Temp 0 high", None, None),
    (None, "Dryer", None, "Temp 0 low", None, None),
    (None, "VFD Overtemp", None, "DP2 High", None, None),
    (None, "Ethernet", None, "High Interstage Press", None, None),
)
WARNING_BIT_LABELS: dict[str, tuple[RegisterBitLabel, ...]] = {
    register_key: tuple(
        RegisterBitLabel(
            register_key=register_key,
            bit_index=bit_index,
            warning_number=group_index * 16 + bit_index + 1,
            label=label,
            model_scope=group_name,
        )
        for bit_index, row in enumerate(_WARNING_APPENDIX_C_ROWS)
        if (label := row[group_index]) is not None
    )
    for group_index, (register_key, group_name) in enumerate(_WARNING_APPENDIX_C_COLUMNS)
}

STATE_CODES = {
    1: "Power-up",
    2: "Faulted",
    3: "Ready",
    4: "Enabled",
    5: "Auto-enabled",
    6: "Waiting for blowdown",
    7: "Prestart",
    8: "Start",
    9: "Pause",
    10: "Unloaded",
    11: "Loading",
    12: "Full load",
    13: "Modulating",
    14: "Stopping",
    15: "Remote unload",
    16: "Remote stopping",
    17: "Faulting",
    18: "Unloading",
    19: "Remote unloading",
    20: "Pre-cool dryer",
    21: "Flush water",
    22: "Fill water",
    23: "Jog water pump",
    24: "Post-run fluid pump",
    25: "Pre-run fluid pump",
    26: "Post-run fluid pump - remote",
    27: "Post-run fluid pump - automatic",
    28: "Brownout",
}

# The installed STS controller reports raw state 5 while its operator display
# identifies the current condition as Standby. Preserve the generic
# Modbus-spec label in STATE_CODES for other controller profiles.
STS_STATE_CODES = {**STATE_CODES, 5: "Standby"}


VALUE_LABELS = tuple(
    [
        RegisterValueLabel(
            "language",
            raw,
            label,
            "Controller language selection code",
            "STS controller",
            source_document="02250236-348_STS_Modbus.pdf",
            source_page="25",
            verified=True,
        )
        for raw, label in LANGUAGE_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "pressure_units",
            raw,
            label,
            "Pressure unit selection code",
            "STS controller",
            source_document="02250236-348_STS_Modbus.pdf",
            source_page="25",
            verified=True,
        )
        for raw, label in PRESSURE_UNIT_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "temperature_units",
            raw,
            label,
            "Temperature unit selection code",
            "STS controller applicability not independently verified",
            source_document="Project-provided register-definition excerpt",
        )
        for raw, label in TEMPERATURE_UNIT_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "mode_set",
            raw,
            label,
            "Operating mode setting code",
            "STS controller applicability not independently verified",
            source_document="Project-provided register-definition excerpt",
        )
        for raw, label in MODE_SET_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "mode", raw, label, "STS operating mode", "STS controller", verified=True
        )
        for raw, label in MODE_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "state", raw, label, "STS compressor operating state", "STS controller", verified=True
        )
        for raw, label in STS_STATE_CODES.items()
    ]
    + [
        RegisterValueLabel(
            "ws_state",
            raw,
            label.upper().replace("-", ""),
            "WS Controller compressor operating state",
            "WS Controller",
            source_document="Modbus Specification for WS Controller.pdf",
            source_page="Compressor Operating State",
            verified=True,
        )
        for raw, label in STATE_CODES.items()
    ]
)


_CATALOG: list[RegisterDefinition] = []


# 8.1.1 Vital machine parameters.
_CATALOG.extend(
    [
        _input("param_count", "PARAM_COUNT", 53002, "Flash write count", "flash_write_count", category="controller_diagnostics", status="poc_extended"),
        _input("fault", "FAULT", 53003, "Active fault code", "active_fault_code", category="machine_status", decoder="fault_code", status="poc_live"),
        _input("mode", "MODE", 53004, "Operating mode of the machine", "operating_mode", category="machine_status", decoder="mode_code", status="poc_live"),
        _input("superseq_state", "SUPERSEQ_STATE", 53005, "ID compatible with supervisor sequencing", "supervisor_sequence_state", category="sequencing", status="poc_extended"),
        _input("state", "MSTATE", 53006, "Main state of the machine", "machine_state", category="machine_status", decoder="sts_state_code", status="poc_live", notes="Raw state 5 is displayed as Standby on the installed STS controller."),
        _input("clock_ymd", "CLOCK_YMD", 53007, "Packed controller date", "controller_date", category="controller_diagnostics", decoder="packed_ymd", status="poc_extended"),
        _input("clock_hm", "CLOCK_HM", 53008, "Packed controller hour and minute", "controller_time", category="controller_diagnostics", decoder="packed_hm", status="poc_extended"),
        _input("clock_sf", "CLOCK_SF", 53009, "Packed controller seconds and fractional seconds", "controller_subsecond", category="controller_diagnostics", decoder="packed_sf", status="poc_extended"),
        _input("system_ticks", "SYSTICKS", 53010, "Controller ticks", "system_ticks", category="controller_diagnostics", unit="ticks", status="poc_extended"),
        _input("loop_count", "LOOP_COUNT", 53011, "Controller loop count", "loop_count", category="controller_diagnostics", unit="counts", status="poc_extended"),
        _input("while_count", "WHILE_COUNT", 53012, "Main-loop trip count", "main_loop_count", category="controller_diagnostics", unit="counts", status="poc_extended"),
    ]
)


# WS Controller documented input registers from Modbus Specification
# 02250162-949 Rev. 07. These addresses are retained alongside the STS/530xx
# catalog because installed controller families expose different register
# layouts. All entries are read-only input registers.
_CATALOG.extend(
    [
        _input("ws_state", "STATE", 30007, "WS Controller compressor operating state", "ws_machine_state", category="ws_machine_status", decoder="state_code", status="documented_ws", notes="Documented WS Controller STATE register. Labels are sourced from the Compressor Operating State table."),
        _input("ws_vfd_power", "VFD_Y_POUT", 30026, "WS VSD output power", "ws_vfd_power", category="ws_vfd_measurements", unit="kW", scale=0.1, status="documented_ws"),
        _input("ws_vfd_actual_percentage", "VFD_ACTUAL_PCT", 30029, "WS VSD actual delivery percentage", "ws_vfd_actual_percentage", category="ws_vfd_measurements", unit="%", scale=0.01, status="documented_ws"),
        _input("ws_vfd_actual_frequency", "VFD_ACTUAL_FREQ", 30030, "WS VSD actual frequency", "ws_vfd_actual_frequency", category="ws_vfd_measurements", unit="Hz", scale=0.01, status="documented_ws"),
        _input("ws_vfd_actual_speed", "VFD_ACTUAL_SPEED", 30031, "WS VSD actual motor speed", "ws_vfd_actual_speed", category="ws_vfd_measurements", unit="rpm", status="documented_ws"),
        _input("ws_vfd_motor_current", "VFD_MOTOR_CURRENT", 30032, "WS VSD motor current", "ws_vfd_motor_current", category="ws_vfd_measurements", unit="A", scale=0.1, status="documented_ws"),
        _input("ws_vfd_unit_temperature", "VFD_UNIT_TEMP", 30033, "WS VSD unit temperature", "ws_vfd_unit_temperature", category="ws_vfd_measurements", unit="degF", scale=1 / 16, status="documented_ws"),
        _input("ws_vfd_motor_temperature", "VFD_MOTOR_TEMP", 30034, "WS VSD motor temperature protection", "ws_vfd_motor_temperature", category="ws_vfd_measurements", unit="%", scale=0.1, status="documented_ws"),
        _input("ws_vfd_dc_link_voltage", "VFD_DCLINK_VOLTAGE", 30036, "WS VSD DC-link voltage", "ws_vfd_dc_link_voltage", category="ws_vfd_measurements", unit="V", status="documented_ws"),
        _input("ws_controller_software_date", "SW_PNCE_DATE", 30063, "WS controller software release date", "ws_controller_software_date", category="ws_controller_identity", decoder="packed_ymd", status="documented_ws"),
        _input("ws_ui_software_part_number", "SW_PNCE_HIGH/LOW", 30061, "WS controller software part number", "ws_controller_software_part_number", category="ws_controller_identity", raw_type="uint32", decoder="sullair_part_number", width=2, status="documented_ws", notes="Two words form the suffix of 02250xxx-yyy."),
        _input("ws_ui_software_manufacturing_date", "SW_UIPN_DATE", 30525, "WS user-interface software date", "ws_ui_software_manufacturing_date", category="ws_controller_identity", decoder="packed_ymd", status="documented_ws"),
        _input("ws_commissioning_date", "COMMISS_DATE", 30528, "WS controller commissioning date", "ws_commissioning_date", category="ws_controller_identity", decoder="packed_ymd", status="documented_ws"),
        _input("ws_ui_board_manufacturing_date", "BOARD_UI_MFG_DATE", 30529, "WS user-interface board manufacturing date", "ws_ui_board_manufacturing_date", category="ws_controller_identity", decoder="packed_ymd", status="documented_ws"),
        _input("ws_ce_board_manufacturing_date", "BOARD_CE_MFG_DATE", 30530, "WS control-engine board manufacturing date", "ws_ce_board_manufacturing_date", category="ws_controller_identity", decoder="packed_ymd", status="documented_ws"),
        _input("ws_control_engine_serial", "BOARD_SNCE", 30711, "WS control-engine serial number", "ws_control_engine_serial", category="ws_controller_identity", decoder="ascii_text", width=10, raw_type="ascii10", status="documented_ws", notes="Ten ASCII characters at 30711-30720."),
        _input("ws_user_interface_serial", "BOARD_SNUI", 30721, "WS user-interface serial number", "ws_user_interface_serial", category="ws_controller_identity", decoder="ascii_text", width=10, raw_type="ascii10", status="documented_ws", notes="Ten ASCII characters at 30721-30730."),
        _input("ws_control_engine_hardware_part_number", "BOARD_PNCE_HIGH/LOW", 30741, "WS control-engine hardware part number", "ws_control_engine_hardware_part_number", category="ws_controller_identity", raw_type="uint32", decoder="sullair_part_number", width=2, status="documented_ws", notes="Two words form the suffix of 02250xxx-yyy."),
        _input("ws_user_interface_hardware_part_number", "BOARD_PNUI_HIGH/LOW", 30743, "WS user-interface hardware part number", "ws_user_interface_hardware_part_number", category="ws_controller_identity", raw_type="uint32", decoder="sullair_part_number", width=2, status="documented_ws", notes="Two words form the suffix of 02250xxx-yyy."),
    ]
)


# 8.1.2 Parameter change data.
for key, tag, address, description, metric in [
    ("parameter_change_date", "PARAM_DATE", 53013, "Parameter change requested date", "parameter_change_date"),
    ("parameter_change_time", "PARAM_TIME", 53014, "Parameter change requested time", "parameter_change_time"),
    ("parameter_change_error", "PARAM_ERROR", 53015, "Parameter change requested error", "parameter_change_error"),
    ("parameter_change_number", "PARAM_NUMB", 53016, "Parameter number changed", "parameter_change_number"),
    ("parameter_change_value", "PARAM_DATA", 53017, "Present value of changed parameter", "parameter_change_value"),
    ("parameter_change_port", "PARAM_PORT", 53018, "Port that requested the change", "parameter_change_port"),
]:
    _CATALOG.append(
        _input(key, tag, address, description, metric, category="parameter_change_diagnostics", status="poc_extended")
    )


# 8.1.3 Digital I/O.
for index, (tag, description) in enumerate(
    [
        ("LOGINA", "Logical inputs 1-16"),
        ("LOGINB", "Logical inputs 17-32"),
        ("LOGINC", "Logical inputs 33-48"),
        ("LOGIND", "Logical inputs 49-64"),
        ("LOGOUTA", "Logical outputs 1-16"),
        ("LOGOUTB", "Logical outputs 17-32"),
        ("LOGOUTC", "Logical outputs 33-48"),
        ("LOGOUTD", "Logical outputs 49-64"),
    ]
):
    is_output = index >= 4
    _CATALOG.append(
        _input(
            tag.lower(),
            tag,
            53019 + index,
            description,
            "logical_output_bits" if is_output else "logical_input_bits",
            category="digital_io",
            decoder="bitfield",
            status="poc_extended",
        )
    )


# 8.1.4 Analog input.  The specification defines volts as raw / 100,
# pressure as raw / 16, and temperature as raw / 16.
for key, tag, address, description, metric, unit, scale in [
    ("bui_board_voltage", "AND_VOLT_BUI", 53027, "BUI board voltage", "bui_board_voltage", "V", 0.01),
    ("clock_battery_voltage", "AND_VOLT_BATTERY", 53028, "Clock and memory battery voltage", "clock_battery_voltage", "V", 0.01),
    ("onboard_sensor_voltage", "AND_VOLT_CE", 53029, "On-board sensor voltage", "onboard_sensor_voltage", "V", 0.01),
    ("sump_pressure", "AND_PRES_SUMP", 53030, "Wet-side / sump pressure", "sump_pressure", "PSIG", 1 / 16),
    ("package_discharge_pressure", "AND_PRES_PKG", 53031, "Package discharge pressure", "package_discharge_pressure", "PSIG", 1 / 16),
    ("oil_pressure", "AND_PRES_OIL", 53032, "Oil pressure", "oil_pressure", "PSIG", 1 / 16),
    ("differential_high_pressure", "AND_PRES_HI", 53033, "Differential high pressure", "differential_high_pressure", "PSIG", 1 / 16),
    ("differential_low_pressure", "AND_PRES_LO", 53034, "Differential low pressure", "differential_low_pressure", "PSIG", 1 / 16),
    ("differential_phi_minus_plo", "AND_PRES_DP2", 53035, "High-minus-low differential pressure", "differential_phi_minus_plo", "PSIG", 1 / 16),
    ("oil_minus_limit_pressure", "AND_PRES_DP3", 53036, "Oil-minus-limit pressure", "oil_minus_limit_pressure", "PSIG", 1 / 16),
    ("oil_pressure_alternate", "AND_PRES_DP3_OIL", 53037, "Alternate oil pressure", "oil_pressure_alternate", "PSIG", 1 / 16),
    ("dry_side_pressure", "AND_PRES_DRY", 53038, "Dry-side pressure", "dry_side_pressure", "PSIG", 1 / 16),
    ("interstage_pressure", "AND_PRES_INT", 53039, "Interstage pressure", "interstage_pressure", "PSIG", 1 / 16),
    ("network_pressure", "AND_PRES_NET", 53040, "Plant network pressure", "network_pressure", "PSIG", 1 / 16),
    ("discharge_temperature", "AND_TMPR_COMPR", 53041, "Compressor discharge temperature", "discharge_temperature", "degF", 1 / 16),
    ("separator_temperature", "AND_TMPR_SEPARATOR", 53042, "Separator temperature", "separator_temperature", "degF", 1 / 16),
    ("first_stage_discharge_temperature", "AND_TMPR_INTERSTAGE", 53043, "First-stage discharge temperature", "first_stage_discharge_temperature", "degF", 1 / 16),
    ("second_stage_inlet_temperature", "AND_TMPR_INTERCOOLR", 53044, "Second-stage inlet temperature", "second_stage_inlet_temperature", "degF", 1 / 16),
    ("dryer_temperature", "AND_TMPR_DRYER", 53045, "Dryer temperature", "dryer_temperature", "degF", 1 / 16),
    ("oil_injection_temperature", "AND_TMPR_OIL_IN", 53046, "Oil injection temperature", "oil_injection_temperature", "degF", 1 / 16),
    ("package_power", "AND_KW_PKG", 53047, "Package power", "package_power", "kW", 1.0),
    ("package_current", "AND_AMP_PKG", 53048, "Package current", "package_current", "A", 1.0),
    ("delivery_percentage", "AND_PCT_CFM", 53049, "Air delivery percentage", "delivery_percentage", "%", 1.0),
    ("air_delivery", "AND_CFM", 53050, "Air delivery", "air_delivery", "CFM", 1.0),
]:
    _CATALOG.append(
        _input(
            key,
            tag,
            address,
            description,
            metric,
            category="analog_input",
            unit=unit,
            scale=scale,
            status="poc_live" if address in {53030, 53031, 53032, 53040, 53041, 53047, 53048, 53049, 53050} else "poc_extended",
            notes="Scaling is specified by the STS document." if scale != 1.0 else "Direct value; no additional scale is specified in the table.",
        )
    )


# Undocumented VSD status block discovered by the read-only register scan.
# These mappings are confirmed against both compressor HMIs; unconfirmed values
# in this scan block remain explicitly marked provisional below.
for key, tag, address, description, metric, unit, scale, notes in [
    ("vfd_dc_link_voltage", "VFD_STATUS_53092", 53092, "VSD DC-link voltage", "vfd_dc_link_voltage", "V", 1.0, "Undocumented VSD status register; raw values around 653-663 matched the HMI DC-link voltage range. Validate against a simultaneous HMI capture."),
    ("vfd_motor_speed", "VFD_STATUS_53089", 53089, "VSD main motor speed", "vfd_motor_speed", "rpm", 1.0, "Confirmed against the HMI motor-speed display by the operator; retain raw values for ongoing validation."),
    ("vfd_drive_temperature", "VFD_STATUS_53105", 53105, "VSD drive temperature", "vfd_drive_temperature", "degF", 1 / 16, "Provisional live-scan mapping. Raw register 53105 decoded at 138.4°F during the scan, close to the operator HMI reading of 139.8°F; adjacent 53106 returned the same raw value."),
    ("vfd_power", "VFD_STATUS_53096", 53096, "VSD power", "vfd_power", "kW", 1.0, "Undocumented VSD status register; raw values around 25-26 tracked the HMI power display. Validate exact rounding and source semantics."),
    ("vfd_status_53097", "VFD_STATUS_53097", 53097, "Undocumented VSD status value 53097", "vfd_status_53097", None, 1.0, "Raw value retained for correlation; meaning is not yet identified."),
    ("vfd_status_53098", "VFD_STATUS_53098", 53098, "Undocumented VSD status value 53098", "vfd_status_53098", None, 1.0, "Raw value retained for correlation; meaning is not yet identified."),
    ("vfd_motor_current", "VFD_MOTOR_CURRENT", 53099, "VSD main motor current", "vfd_motor_current", "A", 0.1, "Undocumented VSD status register. Raw values 831-834 decode to 83.1-83.4 A and match the HMI reading of 83.3 A. Provisional until confirmed against a simultaneous capture."),
    ("vfd_motor_temperature_protection", "VFD_STATUS_53100", 53100, "VSD motor temperature protection percentage", "vfd_motor_temperature_protection", "%", 0.1, "Undocumented VSD status register; raw value 780 correlated with the HMI 78.5% display. Provisional."),
    ("vfd_pressure", "VFD_STATUS_53102", 53102, "VSD status pressure", "vfd_pressure", "PSIG", 1 / 16, "Undocumented VSD status register; raw values around 1600 decode near 100 PSIG. Provisional duplicate/status value."),
    ("vfd_frequency", "VFD_STATUS_53103", 53103, "VSD output frequency", "vfd_frequency", "Hz", 0.01, "Confirmed against the HMI frequency display by the operator; raw values around 8093 decode to approximately 81.0 Hz."),
]:
    _CATALOG.append(
        _input(
            key,
            tag,
            address,
            description,
            metric,
            category="undocumented_vfd_status",
            unit=unit,
            scale=scale,
            status="confirmed_hmi" if key in {"vfd_dc_link_voltage", "vfd_motor_speed", "vfd_drive_temperature", "vfd_motor_current", "vfd_motor_temperature_protection", "vfd_frequency"} else "provisional_scan",
            notes=notes,
        )
    )

_CATALOG.append(
    _input(
        "user_interface_flags",
        "UIFLAGS",
        53151,
        "User-level setup flag bits",
        "user_interface_flags",
        category="controller_diagnostics",
        decoder="bitfield",
        status="poc_extended",
    )
)


# 8.1.5 Sequencing.
for index in range(16):
    _CATALOG.append(
        _input(
            f"sequence_capacity_{index + 1:02d}",
            f"SEQ_CAPACITY{index + 1:02d}",
            53153 + index,
            "Sequence capacity by machine",
            "sequence_capacity",
            category="sequencing",
            unit=None,
            status="poc_extended",
            notes="The specification names the value but does not define an additional scale.",
        )
    )

for index in range(17):
    _CATALOG.append(
        _input(
            f"sequence_hours_{index:02d}",
            f"SEQ_HOURS{index:02d}",
            53169 + index,
            "Sequence hours by machine",
            "sequence_hours",
            category="sequencing",
            unit="hours",
            status="poc_extended",
        )
    )
    _CATALOG.append(
        _input(
            f"sequence_mode_{index:02d}",
            f"SEQ_MODE{index:02d}",
            53186 + index,
            "Sequence mode by machine",
            "sequence_mode",
            category="sequencing",
            decoder=None,
            status="poc_extended",
        )
    )
    _CATALOG.append(
        _input(
            f"sequence_status_{index:02d}",
            f"SEQ_STATUS{index:02d}",
            53225 + index,
            "Sequence operating status by machine",
            "sequence_status",
            category="sequencing",
            decoder=None,
            status="documented_not_implemented",
        )
    )

for key, tag, address, description, metric in [
    ("sequence_next_to_load", "SEQ_NEXT2LOAD", 53203, "Next machine to load", "sequence_next_to_load"),
    ("sequence_next_to_start", "SEQ_NEXT2START", 53204, "Next machine to start", "sequence_next_to_start"),
    ("sequence_next_to_unload", "SEQ_NEXT2UNLOAD", 53205, "Next machine to unload", "sequence_next_to_unload"),
    ("sequence_number_running", "SEQ_NOMACHRUNNING", 53206, "Number of machines running", "sequence_number_running"),
    ("sequence_number_loaded", "SEQ_NUMBERLOADED", 53207, "Number of machines loaded", "sequence_number_loaded"),
    ("sequence_system_pressure", "SEQ_SYSTEMPRES", 53258, "Sequencing system pressure", "sequence_system_pressure"),
]:
    _CATALOG.append(
        _input(key, tag, address, description, metric, category="sequencing", status="poc_extended")
    )

for index in range(1, 17):
    _CATALOG.append(
        _input(
            f"sequence_pressure_{index:02d}",
            f"SEQ_PRESS{index:02d}",
            53208 + index,
            "Sequence pressure by machine",
            "sequence_pressure",
            category="sequencing",
            unit="PSIG",
            scale=1 / 16,
            status="documented_not_implemented",
            notes="Pressure interpretation follows the analog pressure convention; validate on this controller before polling.",
        )
    )


# 8.1.6 Minute meters and counters.
for key, tag, address, description, metric, unit in [
    ("motor_starts", "COUNT_STARTS", 50002, "Motor starts", "motor_starts", "count"),
    ("load_cycles", "COUNT_LOAD", 50004, "Load cycles", "load_cycles", "count"),
    ("machine_powered_time", "MIN_CONT", 50015, "Minutes controller has been energized", "machine_powered_time", "minutes"),
    ("compressor_enabled_time", "MIN_ENABLED", 50017, "Minutes package has been enabled", "compressor_enabled_time", "minutes"),
    ("motor_running_time", "MIN_RUN", 50019, "Minutes compressor has run", "motor_running_time", "minutes"),
    ("compressor_loaded_time", "MIN_LOADED", 50021, "Minutes compressor has delivered air", "compressor_loaded_time", "minutes"),
    ("full_load_time", "MIN_FULLLOAD", 50023, "Minutes compressor has been fully loaded", "full_load_time", "minutes"),
]:
    _CATALOG.append(
        _pair(
            key,
            f"{tag}_HI/LO",
            address,
            description,
            metric,
            category="minute_meters_and_counters",
            unit=unit,
            status="poc_live",
        )
    )


# 8.1.7 Warnings.
for index in range(8):
    _CATALOG.append(
        _input(
            f"warning_group_{index + 1}",
            f"WARN{chr(ord('A') + index)}",
            50006 + index,
            f"Warning bits {index * 16 + 1}-{(index + 1) * 16}",
            "active_warning_bits",
            category="warnings",
            decoder="bitfield",
            status="poc_extended",
            notes=(
                "Appendix C bit meanings are mapped for this warning group."
                if index < 6
                else "Appendix C warning meanings are not provided for this group; active bits are reported as unmapped."
            ),
        )
    )
_CATALOG.append(
    _input(
        "dryer_fault_code",
        "DRYER_CODEF",
        50014,
        "Dryer fault code",
        "dryer_fault_code",
        category="warnings",
        status="poc_extended",
    )
)


# 8.1.8 VFD recent and lifetime data.
for lifetime, base in [(False, 50025), (True, 50096)]:
    scope = "lifetime" if lifetime else "recent"
    status = "poc_extended"
    for index, percentage in enumerate(range(0, 101, 5)):
        _CATALOG.append(
            _pair(
                f"vfd_{scope}_capacity_{percentage:03d}",
                f"VFD_{'L' if lifetime else 'R'}_PCT_{percentage:02d}_HI/LO",
                base + (index * 2),
                f"VFD {scope} minutes at {percentage}% capacity",
                f"vfd_{scope}_capacity_minutes",
                category="vfd",
                unit="minutes",
                status=status,
            )
        )

for scope, base in [("recent", 50067), ("lifetime", 50138)]:
    entries = [
        ("total_cost", "Total cost", "cost", "pair"),
        ("added_cost_load_unload", "Total added cost for load/unload", "cost", "pair"),
        ("added_cost_inlet_modulation", "Total added cost for inlet modulation", "cost", "pair"),
        ("added_cost_variable_displacement", "Total added cost for variable displacement", "cost", "pair"),
        ("total_cubic_feet", "Total cubic feet", "cubic_feet", "single"),
        ("total_kw_minutes", "Total kW minutes", "kw_minutes", "single"),
        ("estimated_inlet_mod_kw_minutes", "Estimated inlet-modulation kW minutes", "kw_minutes", "single"),
        ("estimated_load_unload_kw_minutes", "Estimated load/unload kW minutes", "kw_minutes", "single"),
        ("estimated_variable_displacement_kw_minutes", "Estimated variable-displacement kW minutes", "kw_minutes", "single"),
        ("sample_minutes", "Sample period minutes", "sample_minutes", "pair"),
        ("average_cfm", "Average CFM", "average_cfm", "single"),
        ("average_cfm_percentage", "Average CFM percentage", "average_cfm_percentage", "single"),
        ("average_kw", "Average kW", "average_kw", "single"),
        ("average_kw_percentage", "Average kW percentage", "average_kw_percentage", "single"),
        ("total_thousand_cubic_feet", "Total thousands of cubic feet", "thousand_cubic_feet", "pair"),
        ("total_kwh", "Total kWh", "kwh", "pair"),
        ("estimated_load_unload_kwh", "Estimated load/unload kWh", "kwh", "pair"),
        ("estimated_inlet_modulation_kwh", "Estimated inlet-modulation kWh", "kwh", "pair"),
        ("estimated_variable_displacement_kwh", "Estimated variable-displacement kWh", "kwh", "pair"),
    ]
    address = base
    for key, description, metric, width_kind in entries:
        if width_kind == "pair":
            _CATALOG.append(
                _pair(
                    f"vfd_{scope}_{key}",
                    f"VFD_{'L' if scope == 'lifetime' else 'R'}_{key.upper()}_HI/LO",
                    address,
                    description,
                    metric,
                    category="vfd",
                    status="poc_extended" if scope == "recent" else "documented_not_implemented",
                )
            )
            address += 2
        else:
            _CATALOG.append(
                _input(
                    f"vfd_{scope}_{key}",
                    f"VFD_{'L' if scope == 'lifetime' else 'R'}_{key.upper()}",
                    address,
                    description,
                    metric,
                    category="vfd",
                    status="poc_extended" if scope == "recent" else "documented_not_implemented",
                )
            )
            address += 1


# 8.2 User read/write registers.  They are cataloged for documentation and
# read planning only.  Application policy remains read-only; no write helper
# exists in this module.
# The connected pilot's clock block is shifted one wire address earlier than
# the manual-based one-based-to-zero-based conversion. Seconds, minutes, day,
# and month were checked on the compressor; the adjacent millisecond, hour,
# and year positions are inferred and should be confirmed before relying on them.
_CLOCK_WIRE_NOTES = {
    "clock_millisecond": "Wire position is inferred from the adjacent clock fields and has not been checked on this compressor.",
    "clock_second": "Field-checked on the connected compressor: this wire address returns seconds and cycles 0-59.",
    "clock_minute": "Field-checked on the connected compressor: this wire address returns minutes.",
    "clock_hour": "Wire position is inferred between the field-checked minute and day registers; confirm before relying on it.",
    "clock_day": "Field-checked on the connected compressor: this wire address returns day of month.",
    "clock_month": "Field-checked on the connected compressor: this wire address returns month.",
    "clock_year": "Wire position is inferred after the field-checked month register; confirm before relying on it.",
}
for key, tag, address, description, metric, unit, scale, minimum, default, maximum, decoder in [
    ("clock_millisecond", "CLOCK_MSEC", 52516, "Real-time clock milliseconds", "clock_millisecond", "ms", 1.0, 0, 0, 999, None),
    ("clock_second", "CLOCK_SEC", 52517, "Real-time clock second", "clock_second", "s", 1.0, 0, 0, 59, None),
    ("clock_minute", "CLOCK_MIN", 52518, "Real-time clock minute", "clock_minute", "min", 1.0, 0, 0, 59, None),
    ("clock_hour", "CLOCK_HOUR", 52519, "Real-time clock hour", "clock_hour", "h", 1.0, 0, 0, 23, None),
    ("clock_day", "CLOCK_MDAY", 52520, "Real-time clock day of month", "clock_day", None, 1.0, 0, 0, 31, None),
    ("clock_month", "CLOCK_MONTH", 52521, "Real-time clock month", "clock_month", None, 1.0, 0, 0, 12, None),
    ("clock_year", "CLOCK_YEAR", 52522, "Real-time clock year", "clock_year", None, 1.0, 0, 0, 65535, None),
    ("unload_pressure_setpoint", "UNLOAD", 51015, "Unload pressure", "unload_pressure_setpoint", "PSIG", 1 / 16, 640, 1760, 16000, None),
    ("load_pressure_setpoint", "LOAD", 51016, "Load pressure", "load_pressure_setpoint", "PSIG", 1 / 16, 480, 1600, 15968, None),
    ("vfd_setpoint_pressure", "SETPOINT", 51017, "VFD setpoint pressure", "vfd_setpoint_pressure", "PSIG", 1 / 16, 480, 1600, 16000, None),
    ("system_target_pressure", "TARGET", 51018, "System target pressure", "system_target_pressure", "PSIG", 1 / 16, 480, 1600, 16000, None),
    ("unload_timer", "UNLOAD_TIME", 51019, "Automatic unload timer", "unload_timer", "s", 1.0, 0, 600, 1800, None),
    ("drain_interval", "DRAIN_INTERVAL", 51020, "Drain interval", "drain_interval", "s", 1.0, 0, 300, 3600, None),
    ("drain_time", "DRAIN_TIME", 51021, "Drain time", "drain_time", "s", 1.0, 0, 5, 60, None),
    ("restart_time", "RESTART_TIME", 51022, "Automatic restart delay", "restart_time", "s", 1.0, 0, 0, 120, None),
    ("wye_delta_time", "WYE_DELTA_TIME", 51023, "Wye start duration", "wye_delta_time", "s", 1.0, 0, 5, 30, None),
    ("modulate_mode", "MODULATE", 51024, "Modulation selection", "modulate_mode", None, 1.0, 0, 1, 1, "modulate_mode"),
    ("clear_recent", "CLEAR_RECENT", 51025, "Clear recent VFD data flag", "clear_recent", None, 1.0, 0, 0, 1, None),
    ("vfd_kwh_cost", "VFD_KWHCOST", 51026, "Cost per kWh", "vfd_kwh_cost", None, 1.0, 1, 70, 999, None),
    ("language", "LANGUAGE", 51027, "Controller language selection", "language", None, 1.0, 0, 1, 8, "language"),
    ("pressure_units", "UNITS_PRESS", 51028, "Pressure unit selection", "pressure_units", None, 1.0, 0, 0, 2, "pressure_units"),
    ("temperature_units", "TEMP_UNITS", 51029, "Temperature unit selection", "temperature_units", None, 1.0, 0, 0, 1, "temperature_units"),
    ("mode_set", "MODE_SET", 51030, "Operating mode setting", "mode_set", None, 1.0, 1, 1, 2, "mode_set"),
    ("spiral_valve_pressure_target", "SPRL_TRGT_PRS", 51066, "Spiral valve pressure target", "spiral_valve_pressure_target", "PSIG", 1 / 16, 800, 2000, 16000, None),
]:
    _CATALOG.append(
        _holding(
            key,
            tag,
            address,
            description,
            metric,
            category="configuration_and_control",
            unit=unit,
            scale=scale,
            decoder=decoder,
            minimum=minimum,
            default=default,
            maximum=maximum,
            notes=(
                "Documented as read/write; this catalog and application policy permit reads only. "
                + _CLOCK_WIRE_NOTES[key]
                if key in _CLOCK_WIRE_NOTES
                else "Documented as read/write; this catalog and application policy permit reads only."
            ),
            wire_address_override=address - 2 if key in _CLOCK_WIRE_NOTES else None,
        )
    )

for key, tag, address, description, metric, unit, scale, decoder in [
    ("sequence_mode_setting", "SEQ_MODE", 51031, "Sequence mode setting", "sequence_mode_setting", None, 1.0, None),
    ("sequence_minutes", "SEQ_MIN", 51032, "Sequence minutes", "sequence_minutes", "minutes", 1.0, "u32_hi_lo"),
    ("sequence_com_number", "SEQ_COM", 51034, "Sequence communication number", "sequence_com_number", None, 1.0, None),
    ("sequence_machine_count", "SEQ_MACHINES", 51035, "Number of sequence machines", "sequence_machine_count", "count", 1.0, None),
    ("sequence_low_pressure", "SEQ_LOWPRESS", 51036, "Sequence low pressure", "sequence_low_pressure", "PSIG", 1 / 16, None),
    ("sequence_recovery_time", "SEQ_RECOVERTIME", 51037, "Sequence recovery time", "sequence_recovery_time", "s", 1.0, None),
    ("sequence_rotate_minutes", "SEQ_ROTATEMINS", 51038, "Sequence rotate timer", "sequence_rotate_minutes", "minutes", 1.0, None),
    ("sequence_econnect_id", "SEQ_ECONNECTID", 51039, "Deprecated eConnect ID", "sequence_econnect_id", None, 1.0, None),
]:
    width = 2 if address == 51032 else 1
    _CATALOG.append(
        _holding(
            key,
            tag + ("_HI/LO" if width == 2 else ""),
            address,
            description,
            metric,
            category="sequencing_settings",
            unit=unit,
            scale=scale,
            decoder=decoder,
            width=width,
            notes="Documented as read/write; this catalog and application policy permit reads only.",
        )
    )

for index in range(1, 11):
    base = 51043 + ((index - 1) * 2)
    _CATALOG.append(
        _holding(
            f"schedule_{index:02d}_begin_time",
            f"TC_HM_{index}",
            base,
            f"Schedule {index} begin time",
            "schedule_begin_time",
            category="scheduling_settings",
            decoder="packed_hm",
            notes="Packed HH:MM schedule value; documented as read/write, application reads only.",
        )
    )
    _CATALOG.append(
        _holding(
            f"schedule_{index:02d}_control",
            f"TC_CTL_{index}",
            base + 1,
            f"Schedule {index} control bits",
            "schedule_control_bits",
            category="scheduling_settings",
            decoder="bitfield",
            notes="Bits encode remote unload, remote stop, offset selection, and day mask.",
        )
    )

for index, address in enumerate((51063, 51064, 51065), start=1):
    _CATALOG.append(
        _holding(
            f"schedule_offset_{index}",
            f"TC_OFF_{chr(ord('A') + index - 1)}",
            address,
            f"Schedule pressure offset {index}",
            "schedule_pressure_offset",
            category="scheduling_settings",
            unit="PSI",
            notes="The specification describes a pressure reduction; exact unit conversion should be validated.",
        )
    )


# 8.3 User Data Log: 200 records, five documented words per record.
for record in range(1, 201):
    base = 55001 + ((record - 1) * 5)
    prefix = f"user_event_{record:03d}"
    _CATALOG.extend(
        [
            _log_register(f"{prefix}_date", f"YMD_{record:02d}", base, "User log event date", "user_event_date", category="user_data_log", decoder="packed_ymd"),
            _log_register(f"{prefix}_time", f"HM_{record:02d}", base + 1, "User log event time", "user_event_time", category="user_data_log", decoder="packed_hm"),
            _log_register(f"{prefix}_minute_meter", f"MIN_{record:02d}_HI/LO", base + 2, "User log event minute meter", "user_event_minute_meter", category="user_data_log", width=2, raw_type="uint32", decoder="u32_hi_lo", notes="High word first; function code requires protocol validation before polling."),
            _log_register(f"{prefix}_code", f"CODE_{record:02d}", base + 4, "User log event code", "user_event_code", category="user_data_log"),
        ]
    )


# 8.4 Adjustment Change Log: 200 records, eight documented words per record.
for record in range(1, 201):
    base = 57001 + ((record - 1) * 8)
    prefix = f"adjustment_event_{record:03d}"
    fields = [
        ("count", "COUNT", "Adjustment-write count", "adjustment_write_count"),
        ("date", "DATE", "Parameter-change date", "adjustment_date"),
        ("time", "TIME", "Parameter-change time", "adjustment_time"),
        ("error", "ERROR", "Parameter-change error", "adjustment_error"),
        ("register_number", "REG_NUMB", "Changed parameter number", "adjustment_register_number"),
        ("old_value", "DATA_OLD", "Parameter old value", "adjustment_old_value"),
        ("new_value", "DATA_NEW", "Parameter new value", "adjustment_new_value"),
        ("port", "PORT", "Port that requested the change", "adjustment_port"),
    ]
    for offset, (field, tag, description, metric) in enumerate(fields):
        _CATALOG.append(
            _log_register(
                f"{prefix}_{field}",
                f"{tag}_{record:02d}",
                base + offset,
                description,
                metric,
                category="adjustment_change_log",
            )
        )


ALL_REGISTERS: tuple[RegisterDefinition, ...] = tuple(_CATALOG)
BY_KEY: dict[str, RegisterDefinition] = {item.key: item for item in ALL_REGISTERS}
BY_ADDRESS: dict[int, RegisterDefinition] = {}

for item in ALL_REGISTERS:
    if item.key in BY_KEY and BY_KEY[item.key] is not item:
        raise RuntimeError(f"Duplicate register key: {item.key}")
    for address in item.addresses:
        if address in BY_ADDRESS:
            raise RuntimeError(f"Overlapping documented address: {address}")
        BY_ADDRESS[address] = item


def iter_registers(category: str | None = None) -> Iterator[RegisterDefinition]:
    """Iterate the catalog, optionally restricted to one category."""

    for item in ALL_REGISTERS:
        if category is None or item.category == category:
            yield item


def get_register(identifier: str | int) -> RegisterDefinition:
    """Look up a definition by key or documented register address."""

    if isinstance(identifier, int):
        try:
            return BY_ADDRESS[identifier]
        except KeyError as exc:
            raise KeyError(f"No documented register at address {identifier}") from exc
    try:
        return BY_KEY[identifier]
    except KeyError as exc:
        raise KeyError(f"No documented register with key {identifier!r}") from exc


def read_request(identifier: str | int) -> dict[str, int]:
    """Return a safe read request description without performing I/O.

    Registers whose function code is not explicit in the specification are
    rejected instead of being guessed.
    """

    item = get_register(identifier)
    if item.function_code is None:
        raise ValueError(f"Function code is not validated for {item.key}")
    return {
        "function_code": item.function_code,
        "address": item.wire_address,
        "count": item.width,
    }


def catalog_summary() -> dict[str, object]:
    by_category: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for item in ALL_REGISTERS:
        by_category[item.category] = by_category.get(item.category, 0) + 1
        by_status[item.implementation_status] = by_status.get(item.implementation_status, 0) + 1
    return {
        "specification": SPECIFICATION,
        "definitions": len(ALL_REGISTERS),
        "physical_addresses": len(BY_ADDRESS),
        "categories": dict(sorted(by_category.items())),
        "implementation_status": dict(sorted(by_status.items())),
    }


def catalog_json(*, indent: int = 2) -> str:
    """Serialize the complete catalog as JSON for tooling or documentation."""

    return json.dumps(
        {
            "specification": SPECIFICATION,
            "specification_url": SPECIFICATION_URL,
            "documentation_gaps": DOCUMENTATION_GAPS,
            "summary": catalog_summary(),
            "registers": [item.to_dict() for item in ALL_REGISTERS],
        },
        indent=indent,
        sort_keys=False,
    )


def catalog_markdown() -> str:
    """Render the complete catalog as a Markdown table."""

    rows = [
        f"# Sullair STS register catalog\n\nSource: [{SPECIFICATION}]({SPECIFICATION_URL})\n",
        "| Key | Tag | Documented address | Wire address | Width | Function | Metric | Unit | Status |",
        "|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for item in ALL_REGISTERS:
        rows.append(
            f"| `{item.key}` | `{item.tag}` | {item.address} | {item.wire_address} | "
            f"{item.width} | {item.function_code or 'validate'} | {item.metric or ''} | "
            f"{item.unit or ''} | {item.implementation_status} |"
        )
    return "\n".join(rows) + "\n"


__all__ = [
    "ALL_REGISTERS",
    "BY_ADDRESS",
    "BY_KEY",
    "DOCUMENTATION_GAPS",
    "FAULT_CODE_MAX",
    "FAULT_CODE_MIN",
    "LANGUAGE_CODES",
    "MODBUS_FUNCTION_DESCRIPTIONS",
    "MODE_SET_CODES",
    "MODE_CODES",
    "PRESSURE_UNIT_CODES",
    "READ_HOLDING_REGISTERS",
    "READ_INPUT_REGISTERS",
    "RegisterDefinition",
    "RegisterBitLabel",
    "RegisterValueLabel",
    "SPECIFICATION",
    "SPECIFICATION_URL",
    "TEMPERATURE_UNIT_CODES",
    "STS_STATE_CODES",
    "STATE_CODES",
    "VALUE_LABELS",
    "WARNING_BIT_LABELS",
    "catalog_json",
    "catalog_markdown",
    "catalog_summary",
    "get_register",
    "iter_registers",
    "read_request",
]
