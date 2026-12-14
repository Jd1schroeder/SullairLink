"""SullairLink proof-of-concept: local, read-only Modbus TCP dashboard.

Run: python -u sullair_dashboard.py
Open: http://127.0.0.1:8765
Requires: pymodbus 3.16.1
"""

from datetime import datetime, timedelta, timezone
import gzip
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from pymodbus.client import ModbusTcpClient
from sullairlink.collection.collector import (
    CollectorConfig,
    PILOT_TELEMETRY,
    PollingCollector,
    is_collection_eligible,
    modbus_lock as read_lock,
)
from sullairlink.core.config import AppConfig
from sullairlink.delivery import DeliveryWorker
from sullairlink.registers.catalog import (
    ALL_REGISTERS,
    DOCUMENTATION_GAPS,
    catalog_summary,
    get_register,
)
from sullairlink.storage.database import SullairDatabase, normalize_utc_timestamp
from sullairlink.web.updater import SoftwareUpdater

CONFIG = AppConfig.from_environment()
DATABASE = SullairDatabase(CONFIG.database_path)
DELIVERY = DeliveryWorker(DATABASE)
SOFTWARE_UPDATER = SoftwareUpdater()
COLLECTOR = PollingCollector(
    DATABASE,
    config=CollectorConfig(
        host=CONFIG.compressor_ip,
        port=CONFIG.modbus_port,
        device_id=CONFIG.device_id,
        compressor_name=CONFIG.compressor_name,
        compressor_model=CONFIG.compressor_model,
        compressor_serial_number=CONFIG.compressor_serial_number,
        fast_interval_seconds=CONFIG.poll_seconds,
    ),
    export_enqueue=DELIVERY.enqueue_poll,
)
FRONTEND_INDEX = Path(__file__).with_name('dist') / 'index.html'
if not FRONTEND_INDEX.is_file():
    raise RuntimeError('Built Vue dashboard is missing; run npm.cmd run build in frontend.')
APP_HTML = FRONTEND_INDEX.read_text(encoding='utf-8')
FRONTEND_DIST = FRONTEND_INDEX.parent
MAX_REQUEST_BODY_BYTES = 1_048_576


def frontend_asset(path):
    """Return a built Vue asset without allowing path traversal."""

    relative = path.removeprefix('/')
    asset_root = (FRONTEND_DIST / 'assets').resolve()
    candidate = (FRONTEND_DIST / relative).resolve()
    if asset_root not in candidate.parents or not candidate.is_file():
        return None
    content_types = {
        '.js': 'text/javascript; charset=utf-8',
        '.css': 'text/css; charset=utf-8',
        '.map': 'application/json; charset=utf-8',
        '.svg': 'image/svg+xml',
        '.ico': 'image/x-icon',
    }
    return candidate.read_bytes(), content_types.get(candidate.suffix, 'application/octet-stream')
@lru_cache(maxsize=3)
def _value_labels(register_key: str) -> dict[int, dict]:
    return {
        int(label['raw_value']): label
        for label in DATABASE.value_labels_for_register(register_key=register_key)
    }


def _value_label(register_key: str, raw_value: int):
    return _value_labels(register_key).get(int(raw_value))


def read_compressor():
    """Return the background collector snapshot for the HTTP API."""

    snapshot = COLLECTOR.snapshot()
    for register_key in ('mode', 'state', 'ws_state'):
        item = snapshot.get('values', {}).get(register_key)
        if not item or item.get('raw') is None:
            continue
        label = _value_label(register_key, int(item['raw']))
        if label:
            decoded = dict(item.get('decoded') or {})
            decoded['label'] = label['label']
            decoded['label_source'] = label['source_document']
            decoded['label_verified'] = bool(label['verified'])
            item['decoded'] = decoded
    return snapshot


def register_library_payload():
    """Return the complete local catalog without contacting the compressor."""

    pilot_points = {point.register_key: point for point in PILOT_TELEMETRY}
    collection_policies = COLLECTOR.register_collection_settings()
    registers = []
    for register in ALL_REGISTERS:
        payload = register.to_dict()
        point = pilot_points.get(register.key)
        payload['pilot_tracking'] = point.poll_group if point else None
        payload['pilot_dashboard_key'] = point.dashboard_key if point else None
        payload['pilot_display_group'] = point.display_group if point else None
        payload['pilot_display_label'] = point.display_label if point else None
        payload['collection_settings'] = collection_policies.get(
            register.key,
            {
                'enabled': False,
                'use_baseline': True,
                'poll_interval_seconds': None,
                'save_mode': 'timer',
                'save_interval_seconds': None,
                'change_threshold': 0.0,
                'trigger_operator': 'above',
                'trigger_value': 0.0,
            },
        )
        payload['collection_eligible'] = is_collection_eligible(register)
        payload['value_labels'] = (
            DATABASE.value_labels_for_register(register_key=register.key)
            if register.decoder in (
                'language',
                'mode_set',
                'mode_code',
                'pressure_units',
                'state_code',
                'sts_state_code',
                'temperature_units',
            )
            else []
        )
        registers.append(payload)
    return {
        'time': datetime.now().isoformat(timespec='seconds'),
        'summary': catalog_summary(),
        'documentation_gaps': DOCUMENTATION_GAPS,
        'registers': registers,
    }


def register_preview_payload(identifier):
    """Read one catalog entry on demand using a read-only Modbus function."""

    if not identifier:
        return {'error': 'Missing register key'}
    try:
        definition = get_register(identifier)
    except KeyError as exc:
        return {'error': str(exc)}
    if definition.function_code not in (3, 4):
        return {'error': f'Function code is not validated for {definition.key}'}

    output = {
        'key': definition.key,
        'documented_address': definition.address,
        'wire_address': definition.wire_address,
        'function_code': definition.function_code,
        'count': definition.width,
        'unit': definition.unit or '',
        'raw': None,
        'value': None,
        'connected': False,
    }
    with read_lock:
        client = ModbusTcpClient(
            host=CONFIG.compressor_ip,
            port=CONFIG.modbus_port,
            timeout=2,
            retries=0,
        )
        try:
            if not client.connect():
                output['error'] = 'TCP connection failed'
                return output
            output['connected'] = True
            if definition.function_code == 4:
                response = client.read_input_registers(
                    address=definition.wire_address,
                    count=definition.width,
                    device_id=CONFIG.device_id,
                )
            else:
                response = client.read_holding_registers(
                    address=definition.wire_address,
                    count=definition.width,
                    device_id=CONFIG.device_id,
                )
            if response.isError():
                output['error'] = str(response)
                return output
            raw = list(response.registers)
            output['raw'] = raw[0] if definition.width == 1 else raw
            output['value'] = definition.decode(raw)
            label = DATABASE.lookup_value_label(
                register_key=definition.key,
                raw_value=int(raw[0]),
            ) if definition.width == 1 else None
            if label and isinstance(output['value'], dict):
                output['value']['label'] = label['label']
                output['value']['label_source'] = label['source_document']
            return output
        except Exception as exc:
            output['error'] = f'{type(exc).__name__}: {exc}'
            return output
        finally:
            client.close()


def controller_clock_payload():
    """Read documented packed STS clock input registers without recording telemetry."""

    # Use the documented CLOCK_YMD/HM/SF input block instead of the inferred holding-clock layout.
    field_keys = ('clock_ymd', 'clock_hm', 'clock_sf')
    definitions = [get_register(key) for key in field_keys]
    first = definitions[0]
    if (
        first.function_code != 4
        or any(item.function_code != 4 or item.width != 1 for item in definitions)
        or [item.wire_address for item in definitions]
        != list(range(first.wire_address, first.wire_address + len(definitions)))
    ):
        return {'connected': False, 'error': 'Documented clock input registers are not a contiguous read.'}

    output = {
        'connected': False,
        'controller_time': None,
        'captured_at_utc': None,
    }
    with read_lock:
        client = ModbusTcpClient(
            host=CONFIG.compressor_ip,
            port=CONFIG.modbus_port,
            timeout=2,
            retries=0,
        )
        try:
            if not client.connect():
                output['error'] = 'TCP connection failed'
                return output
            response = client.read_input_registers(
                address=first.wire_address,
                count=len(definitions),
                device_id=CONFIG.device_id,
            )
            if response.isError() or len(response.registers) != len(definitions):
                output['connected'] = True
                output['error'] = 'Clock input-register read returned an error or short response.'
                return output

            raw_values = {item.key: int(raw) for item, raw in zip(definitions, response.registers)}
            values = {
                item.key: item.decode([raw_values[item.key]])
                for item in definitions
            }
            captured_at = datetime.now(timezone.utc)
            output.update({
                'connected': True,
                'captured_at_utc': captured_at.isoformat(timespec='seconds'),
                'raw_registers': raw_values,
                'decoded_registers': values,
            })

            # The catalog decoders unpack the documented year/month/day and hour/minute/second bit fields.
            date_fields = values['clock_ymd']
            time_fields = values['clock_hm']
            second_fields = values['clock_sf']
            if (
                not isinstance(date_fields, dict)
                or not isinstance(time_fields, dict)
                or not isinstance(second_fields, dict)
            ):
                output['error'] = 'Clock registers did not decode to structured date/time fields.'
                return output
            try:
                controller_time = datetime(
                    int(date_fields['year']),
                    int(date_fields['month']),
                    int(date_fields['day']),
                    int(time_fields['hour']),
                    int(time_fields['minute']),
                    int(second_fields['second']),
                )
            except (KeyError, TypeError, ValueError):
                output['error'] = 'Clock fields do not form a valid date and time.'
            else:
                output['controller_time'] = controller_time.isoformat(sep=' ')
            return output
        except Exception as exc:
            output['error'] = f'{type(exc).__name__}: {exc}'
            return output
        finally:
            client.close()


def drive_diagnostics_payload():
    """Read the scan-derived VSD points once for the Drive diagnostics page.

    These points are intentionally excluded from scheduled collection. A single
    short-lived request keeps verification on demand and reuses one Modbus
    connection, while the shared lock prevents overlap with the collector.
    """

    definitions = sorted(
        (
            register
            for register in ALL_REGISTERS
            if register.category == 'undocumented_vfd_status'
        ),
        key=lambda register: register.address,
    )
    rows = [
        {
            'key': register.key,
            'tag': register.tag,
            'description': register.description,
            'documented_address': register.address,
            'wire_address': register.wire_address,
            'function_code': register.function_code,
            'count': register.width,
            'unit': register.unit or '',
            'implementation_status': register.implementation_status,
            'notes': register.notes,
            'raw': None,
            'value': None,
            'connected': False,
            'read_at_utc': None,
            'error': None,
        }
        for register in definitions
    ]
    if not rows:
        return {'connected': False, 'registers': rows, 'error': 'No VSD diagnostic registers are cataloged.'}
    if any(row['function_code'] != 4 for row in rows):
        for row in rows:
            if row['function_code'] != 4:
                row['error'] = f"Function code is not validated for {row['key']}"
        rows = [row for row in rows if row['function_code'] == 4 or row['error']]

    client = None
    with read_lock:
        try:
            client = ModbusTcpClient(
                host=CONFIG.compressor_ip,
                port=CONFIG.modbus_port,
                timeout=2,
                retries=0,
            )
            if not client.connect():
                for row in rows:
                    row['error'] = 'TCP connection failed'
                return {'connected': False, 'registers': rows}

            for row in rows:
                if row['function_code'] != 4:
                    continue
                try:
                    response = client.read_input_registers(
                        address=row['wire_address'],
                        count=row['count'],
                        device_id=CONFIG.device_id,
                    )
                    if response.isError():
                        row['error'] = str(response)
                        continue
                    raw = list(response.registers)
                    definition = get_register(row['key'])
                    row['raw'] = raw[0] if row['count'] == 1 else raw
                    row['value'] = definition.decode(raw)
                    row['connected'] = True
                    row['read_at_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
                except Exception as exc:
                    row['error'] = f'{type(exc).__name__}: {exc}'
            return {'connected': True, 'registers': rows}
        except Exception as exc:
            for row in rows:
                if row['error'] is None:
                    row['error'] = f'{type(exc).__name__}: {exc}'
            return {'connected': False, 'registers': rows}
        finally:
            if client is not None:
                client.close()


def sequence_diagnostics_payload():
    """Read sequence status and settings on demand without recording them.

    Consecutive catalog addresses are read as contiguous blocks to keep one
    page refresh to a small number of Modbus transactions. If a block read is
    rejected, retry its points individually so one unsupported address does
    not hide valid neighboring values. Holding-register settings are read
    only; this endpoint never issues a write function.
    """

    definitions = sorted(
        (
            register
            for register in ALL_REGISTERS
            if register.category in ('sequencing', 'sequencing_settings')
        ),
        key=lambda register: (register.function_code or 0, register.address),
    )
    rows = {
        register.key: {
            'key': register.key,
            'tag': register.tag,
            'description': register.description,
            'category': register.category,
            'documented_address': register.address,
            'documented_address_end': register.address_end,
            'wire_address': register.wire_address,
            'function_code': register.function_code,
            'count': register.width,
            'unit': register.unit or '',
            'scale': register.scale,
            'implementation_status': register.implementation_status,
            'minimum': register.minimum,
            'default': register.default,
            'maximum': register.maximum,
            'notes': register.notes,
            'raw': None,
            'value': None,
            'connected': False,
            'read_at_utc': None,
            'error': None,
        }
        for register in definitions
    }
    if not definitions:
        return {'connected': False, 'registers': [], 'error': 'No sequence points are cataloged.'}

    # Build blocks only across documented adjacent words using the same
    # Modbus function. Never include undocumented holes to save requests.
    groups = []
    for register in definitions:
        if (
            groups
            and groups[-1][-1].function_code == register.function_code
            and groups[-1][-1].address_end + 1 == register.address
        ):
            groups[-1].append(register)
        else:
            groups.append([register])

    def read_group(client, group):
        first = group[0]
        count = sum(register.width for register in group)
        if first.function_code == 4:
            return client.read_input_registers(
                address=first.wire_address,
                count=count,
                device_id=CONFIG.device_id,
            )
        if first.function_code == 3:
            return client.read_holding_registers(
                address=first.wire_address,
                count=count,
                device_id=CONFIG.device_id,
            )
        raise ValueError(f'Function code is not validated for {first.key}')

    def store_value(client, register, row):
        if register.function_code == 4:
            response = client.read_input_registers(
                address=register.wire_address,
                count=register.width,
                device_id=CONFIG.device_id,
            )
        elif register.function_code == 3:
            response = client.read_holding_registers(
                address=register.wire_address,
                count=register.width,
                device_id=CONFIG.device_id,
            )
        else:
            row['error'] = f'Function code is not validated for {register.key}'
            return
        if response.isError():
            row['error'] = str(response)
            return
        words = list(response.registers)
        row['raw'] = words[0] if register.width == 1 else words
        row['value'] = register.decode(words)
        row['connected'] = True
        row['read_at_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')

    client = None
    with read_lock:
        try:
            client = ModbusTcpClient(
                host=CONFIG.compressor_ip,
                port=CONFIG.modbus_port,
                timeout=2,
                retries=0,
            )
            if not client.connect():
                for row in rows.values():
                    row['error'] = 'TCP connection failed'
                return {'connected': False, 'registers': list(rows.values())}

            for group in groups:
                try:
                    response = read_group(client, group)
                except Exception as exc:
                    # A timeout should not trigger dozens of slower retries.
                    for register in group:
                        rows[register.key]['error'] = f'{type(exc).__name__}: {exc}'
                    continue

                if response.isError():
                    # An explicit Modbus exception is a quick, definitive
                    # response. Isolate the unsupported point(s) individually.
                    for register in group:
                        row = rows[register.key]
                        try:
                            store_value(client, register, row)
                        except Exception as exc:
                            row['error'] = f'{type(exc).__name__}: {exc}'
                    continue

                words = list(response.registers)
                expected_count = sum(register.width for register in group)
                if len(words) != expected_count:
                    error = f'Incomplete block response: expected {expected_count} words, received {len(words)}'
                    for register in group:
                        rows[register.key]['error'] = error
                    continue

                offset = 0
                read_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
                for register in group:
                    register_words = words[offset:offset + register.width]
                    row = rows[register.key]
                    try:
                        row['raw'] = register_words[0] if register.width == 1 else register_words
                        row['value'] = register.decode(register_words)
                        row['connected'] = True
                        row['read_at_utc'] = read_at
                    except Exception as exc:
                        row['error'] = f'{type(exc).__name__}: {exc}'
                    offset += register.width
            return {'connected': True, 'registers': list(rows.values())}
        except Exception as exc:
            for row in rows.values():
                if row['error'] is None and row['raw'] is None:
                    row['error'] = f'{type(exc).__name__}: {exc}'
            return {'connected': False, 'registers': list(rows.values())}
        finally:
            if client is not None:
                client.close()


def _add_history_gap_markers(
    observations, offline_intervals, *, gap_threshold_seconds, counter_events=()
):
    """Add null chart points where a line would otherwise span missing data."""

    if len(observations) < 2:
        return list(observations)

    def parse_time(value):
        return datetime.fromisoformat(str(value).replace('Z', '+00:00'))

    points = sorted(observations, key=lambda row: parse_time(row['captured_at_utc']))
    intervals = [
        (parse_time(row['started_at_utc']), parse_time(row['finished_at_utc']))
        for row in offline_intervals
    ]
    counter_events = sorted(
        counter_events, key=lambda row: parse_time(row['captured_at_utc'])
    )
    event_index = 0
    result = []
    for previous, current in zip(points, points[1:]):
        result.append(previous)
        previous_time = parse_time(previous['captured_at_utc'])
        current_time = parse_time(current['captured_at_utc'])
        while event_index < len(counter_events):
            event = counter_events[event_index]
            event_time = parse_time(event['captured_at_utc'])
            if event_time <= previous_time:
                event_index += 1
                continue
            if event_time > current_time:
                break
            result.append({
                'captured_at_utc': event['captured_at_utc'],
                'decoded_numeric': None,
                'status': 'gap',
                'source': 'counter_event_marker',
                'gap_reason': 'counter_discontinuity',
                'counter_event_type': event['event_type'],
            })
            event_index += 1
        gap_seconds = (current_time - previous_time).total_seconds()
        overlapping_outage = any(
            outage_start < current_time and outage_end > previous_time
            for outage_start, outage_end in intervals
        )
        if gap_seconds > gap_threshold_seconds or overlapping_outage:
            midpoint = previous_time + (current_time - previous_time) / 2
            result.append({
                'captured_at_utc': normalize_utc_timestamp(midpoint),
                'decoded_numeric': None,
                'status': 'gap',
                'source': 'gap_marker',
                'gap_reason': 'offline_poll' if overlapping_outage else 'sampling_gap',
                'gap_seconds': gap_seconds,
            })
    result.append(points[-1])
    return result


def history_payload(register_key=None, start_utc=None, end_utc=None):
    """Return bounded, time-bucketed SQLite history for a trend range."""

    if (start_utc is None) != (end_utc is None):
        raise ValueError('Both start_utc and end_utc are required for history')

    if start_utc is None and end_utc is None:
        end = datetime.now(timezone.utc)
        start_utc = normalize_utc_timestamp(end - timedelta(
            days=int(COLLECTOR.collection_settings()['history_retention_days'])
        ))
        end_utc = normalize_utc_timestamp(end)

    if start_utc is None or end_utc is None:
        raise ValueError('Both start_utc and end_utc are required for history')
    range_start_utc: str = normalize_utc_timestamp(start_utc, field_name='start_utc')
    range_end_utc: str = normalize_utc_timestamp(end_utc, field_name='end_utc')
    if COLLECTOR.compressor_id is None:
        return {'register_key': register_key, 'observations': [],
                'error': 'Collector has not initialized a compressor record'}
    observations = DATABASE.history_observations(
        compressor_id=COLLECTOR.compressor_id,
        register_key=register_key or None,
        limit=2000,
        start_utc=range_start_utc,
        end_utc=range_end_utc,
    )
    collection_settings = COLLECTOR.collection_settings()
    expected_interval_seconds = (
        COLLECTOR.effective_poll_interval(register_key)
        if register_key else float(collection_settings['fast_interval_seconds'])
    )
    resolution_seconds = (
        int(observations[0]['bucket_seconds']) if observations else None
    )
    gap_threshold_seconds = max(
        expected_interval_seconds * 2.5,
        (resolution_seconds or 0) * 2,
    )
    offline_intervals = (
        DATABASE.history_offline_intervals(
            compressor_id=COLLECTOR.compressor_id,
            register_key=register_key,
            start_utc=range_start_utc,
            end_utc=range_end_utc,
        )
        if register_key else []
    )
    counter_events = (
        DATABASE.counter_history_events(
            compressor_id=COLLECTOR.compressor_id,
            register_key=register_key,
            start_utc=range_start_utc,
            end_utc=range_end_utc,
        )
        if register_key else []
    )
    counter_events_truncated = len(counter_events) > 5_000
    counter_events = counter_events[:5_000]
    represented_sample_count = sum(
        int(observation.get('sample_count', 1))
        for observation in observations
    )
    chart_observations = _add_history_gap_markers(
        observations,
        offline_intervals,
        gap_threshold_seconds=gap_threshold_seconds,
        counter_events=counter_events,
    )
    return {
        'register_key': register_key,
        'observations': chart_observations,
        'range': {'start_utc': range_start_utc, 'end_utc': range_end_utc},
        'point_count': len(chart_observations),
        'represented_sample_count': represented_sample_count,
        'resolution_seconds': resolution_seconds,
        'expected_interval_seconds': expected_interval_seconds,
        'gap_threshold_seconds': gap_threshold_seconds,
        'offline_intervals': offline_intervals,
        'counter_events': counter_events,
        'counter_events_truncated': counter_events_truncated,
        'downsampled': any(
            int(observation.get('source_point_count', 1)) > 1
            or int(observation.get('sample_count', 1)) > 1
            or bool(observation.get('contains_rollup'))
            for observation in observations
        ),
    }


def discrete_history_payload(start_utc=None, end_utc=None, *, limit=5000):
    """Return retained structured-register transitions for a UTC range."""

    limit = max(1, min(int(limit), 5_000))

    if start_utc is None and end_utc is None:
        end = datetime.now(timezone.utc)
        start_utc = normalize_utc_timestamp(end - timedelta(
            days=int(COLLECTOR.collection_settings()['history_retention_days'])
        ))
        end_utc = normalize_utc_timestamp(end)
    if start_utc is None or end_utc is None:
        raise ValueError('Both start and end are required for discrete history')
    start_utc = normalize_utc_timestamp(start_utc, field_name='start_utc')
    end_utc = normalize_utc_timestamp(end_utc, field_name='end_utc')
    if COLLECTOR.compressor_id is None:
        return {'events': [], 'error': 'Collector has not initialized a compressor record'}

    events = DATABASE.discrete_history_events(
        compressor_id=COLLECTOR.compressor_id,
        start_utc=start_utc,
        end_utc=end_utc,
        limit=limit,
    )
    truncated = len(events) > limit
    if truncated:
        events = events[-limit:]
    return {
        'events': events,
        'range': {'start_utc': start_utc, 'end_utc': end_utc},
        'event_count': len(events),
        'truncated': truncated,
        'limit': limit,
    }


def history_available_payload():
    """Return only registers that have numeric samples available for charts."""

    if COLLECTOR.compressor_id is None:
        return {'registers': {}}
    return {'registers': DATABASE.history_counts(compressor_id=COLLECTOR.compressor_id)}


def configured_compressor_identity() -> dict[str, Any]:
    """Return persisted asset identity, falling back to startup defaults."""

    if COLLECTOR.compressor_id is None:
        return {
            'id': None,
            'name': CONFIG.compressor_name,
            'model': CONFIG.compressor_model,
            'serial_number': CONFIG.compressor_serial_number,
        }
    return DATABASE.compressor_identity(COLLECTOR.compressor_id)


def update_compressor_identity_payload(body: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist user-entered compressor identity."""

    if COLLECTOR.compressor_id is None:
        raise ValueError('Collector has not initialized a compressor record')
    fields = {}
    for key, limit in (('name', 120), ('model', 120), ('serial_number', 80)):
        value = body.get(key, '')
        if not isinstance(value, str):
            raise ValueError(f'{key} must be text')
        value = value.strip()
        if len(value) > limit:
            raise ValueError(f'{key} must be {limit} characters or fewer')
        if key == 'name' and not value:
            raise ValueError('Compressor name is required')
        fields[key] = value or None
    identity = DATABASE.update_compressor_identity(
        COLLECTOR.compressor_id,
        name=fields['name'],
        model=fields['model'],
        serial_number=fields['serial_number'],
    )
    return {'identity': identity}


def diagnostics_payload():
    """Return collector, database, catalog, and connection diagnostics."""

    identity = configured_compressor_identity()
    return {
        'snapshot': COLLECTOR.snapshot(),
        'database': DATABASE.table_counts(),
        'catalog': catalog_summary(),
        'delivery': DELIVERY.status(),
        'connection': {
            'host': CONFIG.compressor_ip,
            'port': CONFIG.modbus_port,
            'device_id': CONFIG.device_id,
            'compressor_name': identity['name'],
            'compressor_model': identity['model'],
            'compressor_serial_number': identity['serial_number'],
            'mode': 'read-only Modbus TCP',
        },
    }


def delivery_payload() -> dict[str, Any]:
    """Return safe remote-delivery configuration and queue health."""

    return DELIVERY.status()


def configure_delivery_payload(body: dict[str, Any]) -> dict[str, Any]:
    """Validate and apply dashboard-entered delivery settings."""

    current = DELIVERY.config.persisted()
    settings = dict(current)
    for key in (
        'enabled', 'url', 'http_method', 'auth_mode', 'api_key_header', 'timeout_seconds',
        'interval_seconds', 'batch_size', 'verify_tls',
    ):
        if key in body:
            settings[key] = body[key]

    if not isinstance(settings['enabled'], bool):
        raise ValueError('enabled must be boolean')
    if not isinstance(settings['url'], str):
        raise ValueError('url must be a string')
    if settings['http_method'] not in {'POST', 'PUT', 'PATCH'}:
        raise ValueError('http_method must be POST, PUT, or PATCH')
    if settings['auth_mode'] not in {'none', 'bearer', 'api_key'}:
        raise ValueError('auth_mode must be none, bearer, or api_key')
    if not isinstance(settings['api_key_header'], str):
        raise ValueError('api_key_header must be a string')
    for key in ('timeout_seconds', 'interval_seconds', 'batch_size'):
        if isinstance(settings[key], bool) or not isinstance(settings[key], (int, float)):
            raise ValueError(f'{key} must be numeric')
    if not isinstance(settings['verify_tls'], bool):
        raise ValueError('verify_tls must be boolean')

    secrets = {}
    for key in ('bearer_token', 'api_key'):
        submitted = body.get(key)
        secrets[key] = (
            getattr(DELIVERY.config, key)
            if submitted is None or submitted == ''
            else submitted
        )
    if not isinstance(secrets['bearer_token'], str) or not isinstance(secrets['api_key'], str):
        raise ValueError('credentials must be strings')
    return DELIVERY.configure(settings, secrets)


def settings_payload():
    """Return editable runtime settings and read-only connection/database facts."""

    database_path = Path(DATABASE.path)
    identity = configured_compressor_identity()
    return {
        'collection': COLLECTOR.collection_settings(),
        # Expose both active conditions and eligible inputs for the Settings page.
        'ingestion_pause': COLLECTOR.ingestion_pause_policy(),
        'ingestion_pause_registers': [
            {
                'key': register.key,
                'label': register.description,
                'unit': register.unit,
            }
            for register in ALL_REGISTERS
            if is_collection_eligible(register)
            and register.function_code == 4
            and register.category in {'analog_input', 'machine_status'}
        ],
        'register_collection': COLLECTOR.register_collection_settings(),
        'connection': {
            'host': CONFIG.compressor_ip,
            'port': CONFIG.modbus_port,
            'device_id': CONFIG.device_id,
            'mode': 'read-only Modbus TCP',
            'compressor_name': identity['name'],
            'compressor_model': identity['model'],
            'compressor_serial_number': identity['serial_number'],
            'compressor_id': identity['id'],
            'register_profile': 'STS',
        },
        'database': {
            'path': str(database_path),
            'size_bytes': database_path.stat().st_size if database_path.exists() else 0,
            'tables': DATABASE.table_counts(),
        },
        'retention_days': int(COLLECTOR.collection_settings()['history_retention_days']),
        'limits': {
            'fast_interval_seconds': {'min': 1, 'max': 60},
            'counter_interval_seconds': {'min': 10, 'max': 3600},
            'timeout_seconds': {'min': 0.5, 'max': 10},
            'history_interval_seconds': {'min': 10, 'max': 3600},
            'history_raw_days': {'min': 1, 'max': 3650},
            'history_retention_days': {'min': 1, 'max': 3650},
        },
    }


def operator_labels_payload() -> dict[str, dict[str, str]]:
    """Return shared operator terminology stored in SQLite."""

    return {'labels': DATABASE.operator_labels()}


def purge_history_payload(retention_days: int) -> dict:
    """Purge old local history only; never writes to the compressor."""

    if COLLECTOR.compressor_id is None:
        return {'deleted': 0, 'error': 'Collector has not initialized a compressor record'}
    days = max(1, min(int(retention_days), 3650))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    deleted = DATABASE.purge_history_before(compressor_id=COLLECTOR.compressor_id, before_utc=cutoff)
    return {'deleted': deleted, 'retention_days': days, 'cutoff_utc': cutoff}


def purge_all_history_payload() -> dict:
    """Purge all local telemetry history and queued exports."""

    if COLLECTOR.compressor_id is None:
        return {'deleted': 0, 'error': 'Collector has not initialized a compressor record'}
    deleted = DATABASE.purge_all_history(compressor_id=COLLECTOR.compressor_id)
    return {'deleted': deleted}


class Handler(BaseHTTPRequestHandler):
    """Serve dashboard HTML and the read-only JSON measurement endpoint."""

    protocol_version = 'HTTP/1.1'
    server_version = 'SullairLink'
    sys_version = ''

    def end_headers(self) -> None:
        """Apply browser-side protections to API, asset, and error responses."""

        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
        )
        super().end_headers()

    def _send_payload(
        self,
        payload: bytes,
        content_type: str,
        *,
        cache_control: str = 'no-store',
        status_code: int = 200,
    ) -> None:
        encoded = payload
        compressed = False
        if (
            len(payload) >= 512
            and ('gzip' in self.headers.get('Accept-Encoding', '').lower())
            and (content_type.startswith('application/json') or content_type.startswith('text/'))
        ):
            encoded = gzip.compress(payload, compresslevel=6, mtime=0)
            compressed = True
        self.send_response(status_code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(encoded)))
        self.send_header('Cache-Control', cache_control)
        if compressed:
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Vary', 'Accept-Encoding')
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ('/', '/overview', '/alarms', '/trends', '/events', '/drive', '/registers', '/diagnostics', '/identity', '/settings', '/delivery', '/updates'):
                payload = APP_HTML.encode('utf-8')
                content_type = 'text/html; charset=utf-8'
            elif path.startswith('/assets/'):
                asset = frontend_asset(path)
                if asset is None:
                    self.send_error(404, 'Asset Not Found')
                    return
                payload, content_type = asset
            elif path == '/api/read':
                payload = json.dumps(read_compressor()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/controller-clock':
                payload = json.dumps(controller_clock_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/registers':
                payload = json.dumps(register_library_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/register-preview':
                key = parse_qs(parsed.query).get('key', [''])[0]
                payload = json.dumps(register_preview_payload(key)).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/drive-diagnostics':
                payload = json.dumps(drive_diagnostics_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/sequence-diagnostics':
                payload = json.dumps(sequence_diagnostics_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/history':
                query = parse_qs(parsed.query)
                key = query.get('key', [''])[0] or None
                try:
                    history = history_payload(
                        key,
                        query.get('start', [None])[0],
                        query.get('end', [None])[0],
                    )
                except ValueError as error:
                    self.send_error(400, str(error))
                    return
                payload = json.dumps(history).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/history-available':
                payload = json.dumps(history_available_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/discrete-history':
                query = parse_qs(parsed.query)
                try:
                    result = discrete_history_payload(
                        query.get('start', [None])[0],
                        query.get('end', [None])[0],
                    )
                except ValueError as error:
                    self.send_error(400, str(error))
                    return
                payload = json.dumps(result).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/diagnostics':
                payload = json.dumps(diagnostics_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/delivery':
                payload = json.dumps(delivery_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/update':
                status = SOFTWARE_UPDATER.snapshot()
                if status['supported'] and not self._is_loopback_client():
                    status['supported'] = False
                    status['reason'] = 'Open the dashboard in Chromium on the Pi to start an update.'
                payload = json.dumps(status).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/settings':
                payload = json.dumps(settings_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/identity':
                payload = json.dumps({'identity': configured_compressor_identity()}).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/operator-labels':
                payload = json.dumps(operator_labels_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            else:
                self.send_error(404, 'Not Found')
                return

            self._send_payload(
                payload,
                content_type,
                cache_control='public, max-age=31536000, immutable'
                if path.startswith('/assets/') else 'no-store',
            )
        except Exception as error:
            print(f'[HTTP ERROR] {type(error).__name__}: {error}', flush=True)
            try:
                self.send_error(500, 'Internal Server Error')
            except Exception:
                pass

    def do_POST(self):
        try:
            parsed = urlparse(self.path)
            if not self._is_same_origin_request():
                self.send_error(403, 'Cross-origin requests are not allowed.')
                return
            if self.headers.get_content_type() != 'application/json':
                self.send_error(415, 'Requests must use application/json.')
                return
            if parsed.path == '/api/update' and not self._is_local_update_request():
                self.send_error(403, 'Software updates can only be started from the Pi itself.')
                return
            if self.headers.get('Transfer-Encoding'):
                self.send_error(400, 'Transfer-Encoding is not supported.')
                self.close_connection = True
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                self.send_error(400, 'Invalid Content-Length.')
                self.close_connection = True
                return
            if length < 0:
                self.send_error(400, 'Invalid Content-Length.')
                self.close_connection = True
                return
            if length > MAX_REQUEST_BODY_BYTES:
                self.send_error(413, 'Request body is too large.')
                self.close_connection = True
                return
            body = json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(body, dict):
                self.send_error(400, 'JSON request body must be an object.')
                return
            if parsed.path == '/api/update':
                if 'auto_install_enabled' in body:
                    enabled = body.get('auto_install_enabled')
                    if not isinstance(enabled, bool):
                        self.send_error(400, 'auto_install_enabled must be boolean')
                        return
                    payload = json.dumps(
                        SOFTWARE_UPDATER.set_auto_install(enabled)
                    ).encode('utf-8')
                    self._send_payload(payload, 'application/json; charset=utf-8')
                    return
                if 'check_interval_minutes' in body:
                    minutes = body.get('check_interval_minutes')
                    if isinstance(minutes, bool) or not isinstance(minutes, int):
                        self.send_error(400, 'check_interval_minutes must be a whole number')
                        return
                    payload = json.dumps(
                        SOFTWARE_UPDATER.set_check_interval_minutes(minutes)
                    ).encode('utf-8')
                    self._send_payload(payload, 'application/json; charset=utf-8')
                    return
                action = body.get('action', 'check')
                if action not in {'check', 'install'}:
                    self.send_error(400, "action must be 'check' or 'install'")
                    return
                payload = json.dumps(SOFTWARE_UPDATER.start(action)).encode('utf-8')
                self._send_payload(payload, 'application/json; charset=utf-8', status_code=202)
                return
            elif parsed.path == '/api/logging':
                enabled = body.get('enabled')
                if not isinstance(enabled, bool):
                    self.send_error(400, 'enabled must be boolean')
                    return
                COLLECTOR.set_recording_enabled(enabled)
                payload = json.dumps(COLLECTOR.snapshot()).encode('utf-8')
            elif parsed.path == '/api/delivery':
                payload = json.dumps(configure_delivery_payload(body)).encode('utf-8')
            elif parsed.path == '/api/settings':
                settings = body.get('collection') or {}
                COLLECTOR.set_collection_settings(
                    fast_interval_seconds=settings.get('fast_interval_seconds'),
                    counter_interval_seconds=settings.get('counter_interval_seconds'),
                    timeout_seconds=settings.get('timeout_seconds'),
                    history_interval_seconds=settings.get('history_interval_seconds'),
                    history_raw_days=settings.get('history_raw_days'),
                    history_retention_days=settings.get('history_retention_days'),
                )
                collection = COLLECTOR.collection_settings()
                DATABASE.save_collection_settings({
                    key: value for key, value in collection.items()
                    if key != 'recording_enabled'
                })
                if isinstance(settings.get('recording_enabled'), bool):
                    COLLECTOR.set_recording_enabled(settings['recording_enabled'])
                payload = json.dumps(settings_payload()).encode('utf-8')
            elif parsed.path == '/api/ingestion-pause-policy':
                # Keep policy validation and durable persistence inside the collector.
                submitted_policy = body.get('policy')
                if not isinstance(submitted_policy, dict):
                    self.send_error(400, 'policy must be an object')
                    return
                try:
                    policy = COLLECTOR.set_ingestion_pause_policy(submitted_policy)
                except (KeyError, ValueError) as error:
                    self.send_error(400, str(error))
                    return
                payload = json.dumps({'policy': policy}).encode('utf-8')
            elif parsed.path == '/api/register-collection-settings':
                register_key = body.get('register_key')
                register_settings = body.get('settings')
                if not isinstance(register_key, str) or not isinstance(register_settings, dict):
                    self.send_error(400, 'register_key and settings are required')
                    return
                try:
                    policy = COLLECTOR.set_register_collection_settings(register_key, register_settings)
                except (KeyError, ValueError) as error:
                    self.send_error(400, str(error))
                    return
                payload = json.dumps({'register_key': register_key, 'settings': policy}).encode('utf-8')
            elif parsed.path == '/api/identity':
                payload = json.dumps(update_compressor_identity_payload(body)).encode('utf-8')
            elif parsed.path == '/api/operator-labels':
                labels = body.get('labels')
                if not isinstance(labels, dict):
                    self.send_error(400, 'labels must be an object')
                    return
                payload = json.dumps({'labels': DATABASE.save_operator_labels(labels)}).encode('utf-8')
            elif parsed.path == '/api/database-maintenance':
                action = body.get('action')
                if action == 'purge':
                    payload = json.dumps(purge_history_payload(body.get('retention_days', 365))).encode('utf-8')
                elif action == 'purge_all':
                    payload = json.dumps(purge_all_history_payload()).encode('utf-8')
                else:
                    self.send_error(400, 'Unsupported database action')
                    return
            else:
                self.send_error(404, 'Not Found')
                return
            self._send_payload(payload, 'application/json; charset=utf-8')
        except ValueError as error:
            self.send_error(400, str(error))
        except Exception as error:
            print(f'[HTTP ERROR] {type(error).__name__}: {error}', flush=True)
            try:
                self.send_error(500, 'Internal Server Error')
            except Exception:
                pass

    def _is_local_update_request(self) -> bool:
        if not self._is_loopback_client():
            return False
        origin = self.headers.get('Origin')
        if not origin:
            return True
        return urlparse(origin).hostname in {'127.0.0.1', 'localhost', '::1'}

    def _is_same_origin_request(self) -> bool:
        """Reject browser cross-site writes while allowing non-browser clients."""

        fetch_site = self.headers.get('Sec-Fetch-Site', '').strip().lower()
        if fetch_site in {'cross-site', 'none'}:
            return False
        origin = self.headers.get('Origin')
        if origin is None:
            return True
        try:
            origin_parts = urlparse(origin)
            request_host = urlparse(f'//{self.headers.get("Host", "")}')
            if (
                origin_parts.scheme not in {'http', 'https'}
                or not origin_parts.hostname
                or not request_host.hostname
                or origin_parts.path not in {'', '/'}
                or origin_parts.query
                or origin_parts.fragment
            ):
                return False
            default_port = 443 if origin_parts.scheme == 'https' else 80
            origin_port = origin_parts.port or default_port
            request_port = request_host.port or default_port
            return (
                origin_parts.hostname.casefold() == request_host.hostname.casefold()
                and origin_port == request_port
            )
        except ValueError:
            return False

    def _is_loopback_client(self) -> bool:
        try:
            return ipaddress.ip_address(self.client_address[0]).is_loopback
        except ValueError:
            return False


def run() -> None:
    """Start the local dashboard and background collector."""
    print(f'SullairLink dashboard: http://{CONFIG.web_host}:{CONFIG.web_port}', flush=True)
    print(f'Read-only Modbus TCP: {CONFIG.compressor_ip}:{CONFIG.modbus_port} (device {CONFIG.device_id})', flush=True)
    print(f'SQLite history: {DATABASE.path}', flush=True)
    print('Press Ctrl+C to stop.', flush=True)
    COLLECTOR.start()
    DELIVERY.load_persisted()
    DELIVERY.start()
    server = ThreadingHTTPServer((CONFIG.web_host, CONFIG.web_port), Handler)
    SOFTWARE_UPDATER.set_restart_callback(server.shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
    finally:
        server.server_close()
        DELIVERY.stop()
        COLLECTOR.stop()
    if SOFTWARE_UPDATER.restart_requested:
        print('Update complete; restarting SullairLink through systemd.', flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    run()
