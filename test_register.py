
"""
SullairLink - Package Discharge Pressure Test

Reference:
    Sullair STS Modbus Specification
    Document 02250236-348

Purpose:
    Read package discharge pressure from the I/O module.

Safety:
    Read-only Modbus function 04.
    No compressor commands or register writes.
"""

from pymodbus.client import ModbusTcpClient


# ============================================================
# CONNECTION CONFIGURATION
# ============================================================

SULLAIR_IO_IP_ADDRESS = "169.254.1.3"
MODBUS_TCP_PORT = 502
MODBUS_DEVICE_ID = 1
CONNECTION_TIMEOUT_SECONDS = 3


# ============================================================
# REGISTER CONFIGURATION
# ============================================================

# Sullair STS documented register:
# 53031 = Package discharge pressure
SULLAIR_PRESSURE_REGISTER = 53031

# Sullair specification uses register number minus one.
MODBUS_REGISTER_ADDRESS = SULLAIR_PRESSURE_REGISTER - 1

# Raw pressure is stored in sixteenths of a PSI.
PRESSURE_SCALE_FACTOR = 16


# ============================================================
# MAIN TEST
# ============================================================

def main():
    separator = "=" * 60

    print(f"\n{separator}")
    print("SULLAIRLINK | PACKAGE DISCHARGE PRESSURE")
    print(separator)

    print(f"Controller IP:      {SULLAIR_IO_IP_ADDRESS}")
    print(f"Modbus TCP Port:    {MODBUS_TCP_PORT}")
    print(f"Device ID:          {MODBUS_DEVICE_ID}")
    print(f"Sullair Register:   {SULLAIR_PRESSURE_REGISTER}")
    print(f"Modbus Address:     {MODBUS_REGISTER_ADDRESS}")
    print("Function Code:      04 - Read Input Registers")
    print("-" * 60)

    # Initialize the Modbus TCP client.
    client = ModbusTcpClient(
        host=SULLAIR_IO_IP_ADDRESS,
        port=MODBUS_TCP_PORT,
        timeout=CONNECTION_TIMEOUT_SECONDS,
        retries=0,
    )

    try:
        # Establish TCP connection.
        if not client.connect():
            print("[FAIL] TCP connection could not be established.")
            return

        print("[PASS] TCP connection established.")

        # Request one read-only input register.
        response = client.read_input_registers(
            address=MODBUS_REGISTER_ADDRESS,
            count=1,
            device_id=MODBUS_DEVICE_ID,
        )

        # Check for a Modbus exception response.
        if response.isError():
            print(f"[FAIL] Modbus response: {response}")
            return

        # Retrieve and scale the pressure measurement.
        raw_value = response.registers[0]
        pressure_psi = raw_value / PRESSURE_SCALE_FACTOR

        print("[PASS] Modbus register read successful.")
        print("-" * 60)
        print(f"Raw Register Value: {raw_value}")
        print(f"Discharge Pressure: {pressure_psi:.2f} PSIG")

        print("\n[VERIFY] Compare pressure with the compressor HMI.")

    except Exception as error:
        print(f"[ERROR] {type(error).__name__}: {error}")

    finally:
        # Always close the TCP connection.
        client.close()

        print(f"\n{separator}")
        print("TEST COMPLETE")
        print(f"{separator}\n")


if __name__ == "__main__":
    main()
