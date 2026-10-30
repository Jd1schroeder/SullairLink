from contextlib import contextmanager
import shutil
import unittest
from pathlib import Path
import uuid

from sullairlink.registers.catalog import get_register
from tools.scan_registers import RegisterScanner, ScanConfig, scan_definitions
from sullairlink.storage.database import SullairDatabase


class FakeResponse:
    def __init__(self, registers):
        self.registers = registers

    def isError(self):
        return False


class FakeClient:
    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def connect(self):
        return True

    def read_input_registers(self, address, count, device_id):
        self.calls.append(('input', address, count, device_id))
        return FakeResponse([24] if count == 1 else [0, 24])

    def read_holding_registers(self, address, count, device_id):
        self.calls.append(('holding', address, count, device_id))
        return FakeResponse([2] if count == 1 else [0, 2])

    def close(self):
        pass


class RegisterScannerTests(unittest.TestCase):
    @contextmanager
    def database_fixture(self):
        root = Path('.tmp')
        root.mkdir(exist_ok=True)
        directory = root / f'scan-test-{uuid.uuid4().hex}'
        directory.mkdir()
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_scan_filters_unknown_functions_by_default(self):
        definitions = scan_definitions()
        self.assertTrue(definitions)
        self.assertTrue(all(definition.function_code == 4 for definition in definitions))

    def test_scan_can_record_input_and_holding_reads(self):
        with self.database_fixture() as directory:
            FakeClient.calls = []
            definitions = (
                get_register('package_power'),
                get_register('mode_set'),
            )
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            scanner = RegisterScanner(
                database,
                config=ScanConfig(
                    duration_seconds=0,
                    pause_seconds=0,
                    include_holding=True,
                ),
                client_factory=FakeClient,
                definitions=definitions,
            )
            scanner.prepare_storage()
            result = scanner.scan_once()

            self.assertTrue(result['connected'])
            self.assertEqual(result['success_count'], 2)
            self.assertEqual(database.table_counts()['register_observations'], 2)
            self.assertEqual(FakeClient.calls, [
                ('input', 53046, 1, 1),
                ('holding', 51029, 1, 1),
            ])


if __name__ == '__main__':
    unittest.main()
