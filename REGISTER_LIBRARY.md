# SullairLink register library

`register_library.py` is the single structured catalog for the Sullair STS
Modbus specification 02250236-348.

Each `RegisterDefinition` includes:

- documented one-based register number;
- zero-based Modbus wire address;
- register width and high-word/low-word pairing;
- documented read function where known;
- read-only versus documented read/write classification;
- metric, unit, raw type, scale, and decoder metadata;
- implementation status and notes.

The catalog includes the documented input registers, counters, warnings, VFD
recent/lifetime data, sequencing data, holding-register configuration and
scheduling definitions, the 200-record user data log, and the 200-record
adjustment change log.

The supplied specification revision lists several additional sections in its
table of contents but does not include their register rows: Modbus analog
input, Modbus digital input, timer-for-machine-control, and sequencing
last-status. They are exposed as `DOCUMENTATION_GAPS`; no addresses are
guessed for them.

The application policy remains strictly read-only. Holding registers are
cataloged because the specification describes them, but the library contains
no write function. Log function codes are left unset until protocol behavior
is validated against the controller.

The catalog also includes a provisional undocumented VSD status block discovered
by the read-only scan. Register `53099` (wire address `53098`) decodes raw
values with a `0.1` scale and matches the HMI motor-current reading. These
entries are marked `provisional_scan` and should be validated against
simultaneous HMI captures before being treated as manufacturer-confirmed.

The WS Controller specification `02250162-949 Rev. 07` is also represented.
It documents the VSD measurement block at input registers `30026-30039`, the
controller software identity at `30061-30063`, module manufacturing dates at
`30525` and `30528-30530`, serial numbers at `30711-30730`, and hardware part
numbers at `30741-30744`.

## Examples

```python
from register_library import get_register, read_request

pressure = get_register("package_discharge_pressure")
assert pressure.address == 53031
assert pressure.wire_address == 53030
assert pressure.decode([1607]) == 100.4375

request = read_request(53031)
# {"function_code": 4, "address": 53030, "count": 1}
```

Useful exports:

- `ALL_REGISTERS` — complete catalog entries;
- `BY_KEY` — lookup by stable library key;
- `BY_ADDRESS` — lookup by documented address, including the low word of pairs;
- `catalog_summary()` — counts by category and implementation status;
- `catalog_json()` / `catalog_markdown()` — export the catalog for tooling.
