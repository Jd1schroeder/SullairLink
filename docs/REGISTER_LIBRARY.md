# Register map

See [Compressor Modbus data map](COMPRESSOR_DATA_MAP.md) for the readable
catalog inventory, current scheduled collection list, evidence labels, and
known documentation gaps. The STS catalog comparison is recorded in the
[Registry Explorer STS audit](REGISTER_EXPLORER_STS_AUDIT.md).

The map is a snapshot of the current code catalog, not the application source
of truth. The STS audit validates the catalog against one supplied manual;
WS Controller definitions and live protocol behavior still need their own
source-specific verification. The longer-term target is to make a reviewed
Markdown map canonical and have the runtime catalog consume it.
