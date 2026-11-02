import unittest

from sullairlink.registers.catalog import (
    ALL_REGISTERS,
    BY_ADDRESS,
    BY_KEY,
    catalog_summary,
    get_register,
    read_request,
)
from sullairlink.web import dashboard


class RegisterLibraryTests(unittest.TestCase):
    def test_catalog_has_unique_keys_and_addresses(self):
        self.assertEqual(len(ALL_REGISTERS), len(BY_KEY))
        self.assertGreater(len(BY_ADDRESS), 2000)

    def test_documented_to_wire_address_conversion(self):
        register = get_register(53031)
        self.assertEqual(register.wire_address, 53030)
        self.assertEqual(read_request(53031), {
            "function_code": 4,
            "address": 53030,
            "count": 1,
        })

    def test_pressure_and_counter_metadata(self):
        pressure = get_register("package_discharge_pressure")
        self.assertEqual(pressure.unit, "PSIG")
        self.assertAlmostEqual(pressure.scale, 1 / 16)
        self.assertEqual(pressure.decode([1607]), 100.4375)

        counter = get_register(50015)
        self.assertEqual(counter.address_end, 50016)
        self.assertEqual(counter.decode([1, 2]), 65538)
        self.assertIs(get_register(50016), counter)

    def test_holding_registers_are_described_but_application_remains_read_only(self):
        register = get_register(51015)
        self.assertEqual(register.function_code, 3)
        self.assertTrue(register.documented_write_capable)
        self.assertTrue(register.read_only_for_application)

    def test_unvalidated_log_function_code_is_not_guessed(self):
        self.assertIsNone(get_register(55001).function_code)
        with self.assertRaises(ValueError):
            read_request(55001)

    def test_summary_is_nonempty(self):
        summary = catalog_summary()
        self.assertGreater(summary["definitions"], 2000)
        self.assertIn("analog_input", summary["categories"])
        self.assertIn("documented_not_implemented", summary["implementation_status"])

    def test_ws_controller_vfd_and_identity_metadata(self):
        state = get_register("ws_state")
        self.assertEqual(state.address, 30007)
        self.assertEqual(state.decode([5])["label"], "Auto-enabled")
        current = get_register("ws_vfd_motor_current")
        self.assertEqual(current.address, 30032)
        self.assertEqual(current.wire_address, 30031)
        self.assertAlmostEqual(current.scale, 0.1)
        self.assertEqual(current.decode([833]), 83.3)

        part_number = get_register("ws_control_engine_hardware_part_number")
        self.assertEqual(part_number.decode([225, 289])["label"], "02250225-289")
        serial = get_register("ws_control_engine_serial")
        self.assertEqual(serial.width, 10)
        self.assertEqual(serial.decoder, "ascii_text")

    def test_dashboard_uses_catalog_for_live_and_extended_registers(self):
        live_by_key = {key: register for key, _, register, _ in dashboard.REGISTERS}
        self.assertEqual(live_by_key["oil"], get_register("oil_pressure").address)
        self.assertEqual(
            next(item[3] for item in dashboard.REGISTERS if item[0] == "oil"),
            "psig",
        )
        self.assertEqual(
            sum(len(entries) for entries in dashboard.EXTENDED.values()),
            164,
        )
        payload = dashboard.register_library_payload()
        self.assertEqual(payload["summary"]["definitions"], len(payload["registers"]))
        self.assertEqual(payload["registers"][0]["wire_address"], payload["registers"][0]["documented_address"] - 1)

    def test_register_preview_is_read_only_and_decodes_catalog_metadata(self):
        calls = []

        class Response:
            registers = [1607]

            @staticmethod
            def isError():
                return False

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            def connect(self):
                return True

            def read_input_registers(self, address, count, device_id):
                calls.append(("input", address, count, device_id))
                return Response()

            def read_holding_registers(self, address, count, device_id):
                raise AssertionError("preview must not write or use the wrong function")

            def close(self):
                pass

        original_client = dashboard.ModbusTcpClient
        dashboard.ModbusTcpClient = FakeClient
        try:
            preview = dashboard.register_preview_payload("package_discharge_pressure")
        finally:
            dashboard.ModbusTcpClient = original_client

        self.assertEqual(calls, [("input", 53030, 1, 1)])
        self.assertEqual(preview["value"], 100.4375)
        self.assertEqual(preview["raw"], 1607)
        self.assertIn("Live Preview", dashboard.REGISTER_HTML)


if __name__ == "__main__":
    unittest.main()
