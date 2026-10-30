
"""
SullairLink - Modbus TCP Connectivity Test

Purpose:
    Test TCP connectivity between a computer and the Sullair
    compressor's IO (Input/Output) module.

    This test does not read or write Modbus registers.

Requirements:
    Python 3.15+
    PyModbus 3.16.1

Note:
    The IO IP address was obtained from the controller
    configuration screen.

    Port 502 is the standard Modbus TCP port, but its availability
    on this particular Sullair controller is not yet verified.
"""

from pymodbus.client import ModbusTcpClient


# ============================================================
# CONFIGURATION
# ============================================================

# IP address assigned to the Sullair IO module.
SULLAIR_IO_IP_ADDRESS = "169.254.1.3"

# Standard TCP port used for Modbus TCP communication.
MODBUS_TCP_PORT = 502

# Maximum time, in seconds, to wait for a connection.
CONNECTION_TIMEOUT_SECONDS = 3


# ============================================================
# TERMINAL FORMATTING
# ============================================================

# Formatting characters used to separate terminal sections.
SEPARATOR = "=" * 60
DIVIDER = "-" * 60


# ============================================================
# FAILURE MODE DISPLAY
# ============================================================

def display_failure_modes():
    """
    Display possible reasons for a failed TCP connection.

    These messages are troubleshooting suggestions only.
    They do not identify the actual cause of a failure.
    """

    # Each entry contains a failure category and its description.
    failure_modes = [
        (
            "NETWORK CONNECTION",
            "Ethernet cable disconnected or incorrect port."
        ),
        (
            "IP CONFIGURATION",
            "Incorrect compressor IP or laptop subnet."
        ),
        (
            "CONTROLLER AVAILABILITY",
            "Sullair IO is offline or unreachable."
        ),
        (
            "MODBUS TCP SERVICE",
            "Port 502 may not be enabled or supported."
        ),
        (
            "NETWORK SECURITY",
            "Firewall or network restrictions may block access."
        ),
        (
            "CONNECTION INTERFACE",
            "Selected Ethernet port may not support Modbus TCP."
        ),
    ]

    # Display the troubleshooting section heading.
    print(f"\n{DIVIDER}")
    print("POSSIBLE FAILURE MODES")
    print(DIVIDER)

    # Automatically number and display each possible failure.
    for number, (title, description) in enumerate(failure_modes, 1):
        print(f"  {number}. {title}")
        print(f"     {description}\n")

    # Clarify that no actual fault diagnosis has been performed.
    print(DIVIDER)
    print("These are possible causes, not confirmed faults.")


# ============================================================
# MAIN APPLICATION
# ============================================================

def main():
    """
    Execute the Sullair Modbus TCP connectivity test.

    Steps:
        1. Display the connection configuration.
        2. Initialize the Modbus TCP client.
        3. Attempt a TCP connection.
        4. Report success or failure.
        5. Close the connection and exit.
    """

    # --------------------------------------------------------
    # Display application header and connection settings.
    # --------------------------------------------------------

    print(f"\n{SEPARATOR}")
    print("SULLAIRLINK | MODBUS TCP CONNECTIVITY TEST")
    print(SEPARATOR)

    # Left-align labels to keep the configuration readable.
    print(f"{'Controller:':<18} Sullair IO")
    print(f"{'IP Address:':<18} {SULLAIR_IO_IP_ADDRESS}")
    print(f"{'TCP Port:':<18} {MODBUS_TCP_PORT}")
    print(f"{'Timeout:':<18} {CONNECTION_TIMEOUT_SECONDS} seconds")

    print(DIVIDER)
    print("Attempting connection...\n")

    # --------------------------------------------------------
    # Initialize the Modbus TCP client.
    # --------------------------------------------------------

    # Creating the client does not establish a connection.
    # The connection attempt occurs when connect() is called.
    client = ModbusTcpClient(
        host=SULLAIR_IO_IP_ADDRESS,
        port=MODBUS_TCP_PORT,
        timeout=CONNECTION_TIMEOUT_SECONDS,
    )

    # --------------------------------------------------------
    # Attempt TCP connection.
    # --------------------------------------------------------

    try:
        # connect() returns True when a TCP connection succeeds.
        if client.connect():

            print("[PASS] TCP connection established.")

            # A successful TCP connection does not guarantee
            # that Modbus requests will receive valid responses.
            print("[INFO] Modbus register access not yet verified.")

        else:
            # Connection was unsuccessful.
            print("[FAIL] TCP connection could not be established.")

            # Display possible causes for troubleshooting.
            display_failure_modes()

    # --------------------------------------------------------
    # Handle unexpected connection errors.
    # --------------------------------------------------------

    except Exception as error:

        # Report the exception without terminating abruptly.
        print(f"[ERROR] {error}")

        # Display troubleshooting information.
        display_failure_modes()

    # --------------------------------------------------------
    # Close connection and finish.
    # --------------------------------------------------------

    finally:
        # Always release the network connection and resources,
        # regardless of whether the connection succeeded.
        client.close()

        # Display the final application footer.
        print(f"\n{SEPARATOR}")
        print("TEST COMPLETE")
        print(f"{SEPARATOR}\n")


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

# Run main() only when this file is executed directly.
# This prevents automatic execution if another Python
# module imports functions from this file.

if __name__ == "__main__":
    main()
