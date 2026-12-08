import unittest
from pathlib import Path

from sullairlink.core.config import AppConfig


class AppConfigTests(unittest.TestCase):
    def test_defaults_preserve_the_existing_runtime_configuration(self):
        config = AppConfig.from_environment({})

        self.assertEqual(config.compressor_ip, "169.254.1.3")
        self.assertEqual(config.modbus_port, 502)
        self.assertEqual(config.device_id, 1)
        self.assertEqual(config.compressor_name, "Sullair SN5509V")
        self.assertEqual(config.compressor_model, "SN5509V 75 AC")
        self.assertEqual(config.compressor_serial_number, "202202090013")
        self.assertEqual(config.web_host, "127.0.0.1")
        self.assertEqual(config.web_port, 8765)
        self.assertEqual(config.poll_seconds, 30)
        self.assertEqual(config.database_path, Path("data/sullairlink.sqlite3"))

    def test_environment_overrides_use_the_existing_variable_names(self):
        config = AppConfig.from_environment({
            "SULLAIRLINK_COMPRESSOR_IP": "192.0.2.10",
            "SULLAIRLINK_MODBUS_PORT": "1502",
            "SULLAIRLINK_DEVICE_ID": "7",
            "SULLAIRLINK_COMPRESSOR_NAME": "Compressor A",
            "SULLAIRLINK_COMPRESSOR_MODEL": "Model A",
            "SULLAIRLINK_COMPRESSOR_SERIAL_NUMBER": "SN-123",
            "SULLAIRLINK_WEB_HOST": "0.0.0.0",
            "SULLAIRLINK_WEB_PORT": "9000",
            "SULLAIRLINK_POLL_SECONDS": "45",
            "SULLAIRLINK_DATABASE": "var/history.sqlite3",
        })

        self.assertEqual(config.compressor_ip, "192.0.2.10")
        self.assertEqual(config.modbus_port, 1502)
        self.assertEqual(config.device_id, 7)
        self.assertEqual(config.compressor_name, "Compressor A")
        self.assertEqual(config.compressor_model, "Model A")
        self.assertEqual(config.compressor_serial_number, "SN-123")
        self.assertEqual(config.web_host, "0.0.0.0")
        self.assertEqual(config.web_port, 9000)
        self.assertEqual(config.poll_seconds, 45)
        self.assertEqual(config.database_path, Path("var/history.sqlite3"))


if __name__ == "__main__":
    unittest.main()
