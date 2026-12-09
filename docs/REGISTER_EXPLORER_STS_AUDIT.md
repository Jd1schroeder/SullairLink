# Registry Explorer audit against the STS Modbus specification

## Scope and result

This audit compares the STS-related definitions exposed by Registry Explorer
with Sullair's *Modbus Specification for STS Controller*, part
`02250236-348`, revision 00, dated 2017-11-08. The reference is the
[specification PDF](https://ifixcompressors.com/controllers/Controller_Docs/104E1580-FCBE-4C13-86BF-94DFCE5F4F21.pdf).

The catalog contains 2,719 definitions spanning 3,010 16-bit words. Of these,
2,690 are definitions in the STS manual's register tables. Their documented
tags, documented addresses, widths, and repeated-record layouts match the
listed tables, with the exceptions and evidence gaps below. The 19 WS
Controller definitions and 10 scan-derived VSD status definitions do not
belong to the STS table set and are classified separately. No duplicate
address-and-function-code collisions were found in the catalog.

This is a catalog-to-document comparison. It does not prove that every
documented point is implemented by every STS controller, that a live device
responds at the listed wire address, or that a value's engineering
interpretation is correct on every machine.

## Audit method and classifications

The comparison used each catalog definition's documented address, width,
tag, function code, scale, category, implementation status, and notes. The
manual's tabular ranges were checked by family, including the generated
200-record layouts. A two-word catalog definition was checked against both
word addresses and the manual's high-word-first formula where specified.

| Classification                      | Meaning                                                                                                                |
|-------------------------------------|------------------------------------------------------------------------------------------------------------------------|
| **Match**                           | Tag/address/width agrees with an STS manual register row or a clearly documented repeated-row pattern.                 |
| **Match with interpretation limit** | The address and tag match, but the manual does not establish a conversion, function code, or machine-specific meaning. |
| **Conflict**                        | Catalog metadata disagrees with the manual or the manual is internally inconsistent.                                   |
| **Manual gap**                      | The table of contents names a section, but the supplied PDF body does not provide its register rows.                   |
| **Other controller/source**         | Catalog definition is identified for a WS Controller or comes from a live scan rather than the STS manual.             |

## Reconciled STS families

| Registry Explorer family                                  | Documented register range/layout                                                                                                             | Manual evidence                                                                            | Result                                                                                                                                                                                             |
|-----------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Machine status, diagnostics, parameter-change diagnostics | 53002–53018, with FAULT 53003, MODE 53004, SUPERSEQ_STATE 53005, MSTATE 53006                                                                | §8.1.1–8.1.2, printed pp. 12–13                                                            | Match. Mode and state meanings are cross-referenced to Appendices A and B.                                                                                                                         |
| Digital I/O                                               | LOGINA–LOGIND 53019–53022; LOGOUTA–LOGOUTD 53023–53026                                                                                       | §8.1.3, printed p. 13                                                                      | Match.                                                                                                                                                                                             |
| Analog inputs                                             | 53027–53050, plus UIFLAGS 53151                                                                                                              | §8.1.4, printed pp. 13–14                                                                  | Match. Voltage is raw/100; pressure and Fahrenheit temperature are raw/16. Other values are listed without a further scale.                                                                        |
| Sequencing status and values                              | Capacity 53153–53168; hours 53169–53185; mode 53186–53202; supervisor fields 53203–53207 and 53258; pressure 53209–53224; status 53225–53241 | §8.1.5.1–8.1.5.6, printed pp. 14–18                                                        | Match. The catalog's 1/16 scale for per-machine sequence pressure follows the general pressure convention but is not stated specifically for this table; see unresolved items.                     |
| Minute meters and counters                                | 50002–50005 and 50015–50024; seven two-word values                                                                                           | §8.1.6, printed p. 19                                                                      | Match. The manual specifies `HI * 65536 + LO`.                                                                                                                                                     |
| Warnings and dryer fault                                  | WARNA–WARNH 50006–50013; DRYER_CODEF 50014                                                                                                   | §8.1.7, printed p. 20; warning meanings in Appendix C, printed p. 40                       | Match. Appendix C defines warning bits for groups A–F only; G/H remain unmapped.                                                                                                                   |
| VFD recent and lifetime data                              | Recent 50025–50095; lifetime 50096–50166                                                                                                     | §8.1.8.1–8.1.8.2, printed pp. 20–23                                                        | Match. Paired values are modeled as high word then low word; catalog definitions cover the documented word ranges.                                                                                 |
| Clock and control parameters                              | Clock 52516–52522; control/language/units/mode 51015–51030; spiral valve target 51066                                                        | §8.2 body, printed pp. 23–25                                                               | Documented addresses and ranges match, subject to the clock wire-address conflict and LANGUAGE range conflict below. These are documented holding registers; application policy remains read-only. |
| Sequencing settings                                       | 51031–51039                                                                                                                                  | §8.2.3 in the body, printed p. 25 (the table of contents uses different section numbering) | Match. The 32-bit sequence-minutes value spans 51032–51033.                                                                                                                                        |
| Scheduling settings                                       | TC_HM/TC_CTL pairs 51043–51062 and offsets 51063–51065                                                                                       | §8.2.4 in the body, printed pp. 25–26                                                      | Match. Exact unit conversion for pressure offsets is not specified.                                                                                                                                |
| User Data Log                                             | 200 five-word records, 55001–56000; date, time, high/low minute meter, event code                                                            | §8.3, printed p. 27                                                                        | Match. Record `n` begins at `55001 + 5 × (n − 1)`; endpoint record 200 ends at 56000. The manual gives the high/low combination formula.                                                           |
| Adjustment Change Log                                     | 200 eight-word records, 57001–58600; count, date, time, error, parameter number, old/new value, port                                         | §8.4, printed pp. 28–29                                                                    | Match. Record `n` begins at `57001 + 8 × (n − 1)`; endpoint record 200 ends at 58600.                                                                                                              |

Catalog totals by implementation label are inventory metadata, not a measure
of manual verification: 2,452 `documented_not_implemented`, 164
`poc_extended`, 19 `poc_live`, 55 `catalog_only`, 19 `documented_ws`, 6
`confirmed_hmi`, and 4 `provisional_scan` definitions.

## Conflicts and unresolved evidence

1. **Clock wire addresses differ from the manual's rule.** The manual lists
   CLOCK_MSEC–CLOCK_YEAR at documented addresses 52516–52522 and says wire
   message addresses are one less than register numbers (§5, printed p. 6).
   Normal conversion therefore yields wire addresses 52515–52521. The catalog
   applies an explicit `address - 2` override, yielding 52514–52520, based on
   field checks recorded in `catalog.py` for seconds, minutes, day, and month.
   This is an evidence-backed live-device conflict with the manual's address
   convention, not a confirmed catalog typo. The four field-checked fields
   and three inferred fields should remain clearly distinguished; confirm
   with Sullair/controller model documentation before changing the override.
2. **LANGUAGE maximum is internally inconsistent in the PDF.** The row for
   51027 gives minimum 0, default 1, maximum 6, but the adjacent value list
   includes 7=Russian and 8=Spanish (§8.2 body, printed p. 25). The catalog
   retains the listed values and maximum 8. The manual's maximum is likely a
   typo, but only Sullair can confirm that. Do not use the table maximum to
   reject values 7 or 8 without that confirmation.
3. **Function codes for log records are not explicit in their tables.** The
   catalog leaves function code unset for User Data Log and Adjustment Change
   Log definitions. Their layout is documented, but the applicable read
   function and polling behavior need protocol validation before polling.
4. **Some unit semantics are not fully specified.** The manual names sequence
   pressure at 53209–53224 but does not explicitly repeat the 1/16 pressure
   conversion for those rows; schedule offsets 51063–51065 say only “pressure
   reduction in 1”. The catalog appropriately flags these conversions for
   validation. The spiral target description says “osi” in the PDF, which
   appears to be a document typo for “psi”; catalog uses PSIG and scale 1/16
   based on the row's 800–16000 raw range and adjacent controller conventions.
   Confirm that scale for the applicable machine before relying on it.

## Manual sections with no register rows

The PDF table of contents lists §8.2.2 “Modbus Analog Input”, §8.2.3 “Modbus
Digital Input”, §8.2.4 “Timer for Machine Control”, and §8.1.5.7 “Last Status”.
The corresponding register rows are absent from the body in the supplied
revision. The body instead labels clock and control parameters §8.2.1–8.2.2,
sequencing settings §8.2.3, and scheduling §8.2.4. This numbering mismatch
is present in the source document. The catalog records these four sections
in `DOCUMENTATION_GAPS` and does not invent addresses for them. These are
gaps in the manual, not missing catalog entries for listed register rows.

## Entries outside this STS manual

| Catalog entries                                                                   | Classification                                            | Audit disposition                                                                                                                                                                                                                                                     |
|-----------------------------------------------------------------------------------|-----------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 19 `ws_*` definitions, including state, VFD measurements, and controller identity | Other controller/source; addresses are in the 30000 range | Not compared as STS points. Verify against the matching WS Controller manual and model before enabling them for an asset.                                                                                                                                             |
| 10 `undocumented_vfd_status` definitions, including addresses 53089–53105         | No corresponding STS register rows                        | These are scan/HMI-derived project observations, not vendor-documented STS definitions. Keep provisional and separate from the STS-supported set. The `confirmed_hmi` label means an HMI correlation was reported; it does not establish a vendor address definition. |

## Confirmed corrections made

- Clarified the `catalog.py` module documentation: the catalog also contains
  explicitly separated WS Controller and scan-derived VSD entries, which are
  not evidence of STS support.
- Updated the register-library and data-map introductions to link this audit
  and state the remaining source-specific limits.
- No STS address or scale was changed because the reviewed differences are
  unresolved source contradictions or require live/controller confirmation.

## Follow-up evidence needed

- Ask Sullair to resolve the LANGUAGE maximum and the clock-block address
  offset for the installed controller/model.
- Obtain the missing pages/tables or a corrected revision covering the four
  missing sections in the table of contents.
- Validate log-record function codes, sequence pressure scale, schedule
  offset units, and spiral-valve target scaling on the supported model.
- Audit WS Controller entries against their own manual and keep the separate
  VSD scan findings linked to timestamped simultaneous HMI/register evidence.
