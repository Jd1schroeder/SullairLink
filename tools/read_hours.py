
"""Manual operating-hours read; safe to import during test discovery."""

from pymodbus.client import ModbusTcpClient

IP = "169.254.1.3"
PORT = 502
DEVICE_ID = 1

COUNTERS = [
    ("Controller powered hours", 50015, True),
    ("Compressor enabled hours", 50017, True),
    ("Motor running hours", 50019, True),
    ("Compressor loaded hours", 50021, True),
    ("Full-load hours", 50023, True),
    ("Motor starts", 50002, False),
    ("Load cycles", 50004, False),
]


def main():
    client = ModbusTcpClient(
        host=IP,
        port=PORT,
        timeout=3,
        retries=0,
    )

    try:
        if not client.connect():
            print("Connection failed.")
        else:
            print("\nSULLAIRLINK - OPERATING HOURS AND COUNTERS")
            print("-" * 60)

            for name, register, is_hours in COUNTERS:
                try:
                    # Read two consecutive input registers.
                    response = client.read_input_registers(
                        address=register - 1,
                        count=2,
                        device_id=DEVICE_ID,
                    )

                    if response.isError():
                        print(f"{name:<28} ERROR: {response}")
                        continue

                    high, low = response.registers

                    # STS specification: high word * 65536 + low word.
                    combined = high * 65536 + low

                    # Operating-time counters are stored in minutes.
                    value = combined / 60 if is_hours else combined

                    if is_hours:
                        print(f"{name:<28} {value:,.1f} hours")
                    else:
                        print(f"{name:<28} {value:,}")

                except Exception as error:
                    print(f"{name:<28} ERROR: {error}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
