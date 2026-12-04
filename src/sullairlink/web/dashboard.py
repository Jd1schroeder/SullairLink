"""SullairLink proof-of-concept: local, read-only Modbus TCP dashboard.

Run: python -u sullair_dashboard.py
Open: http://127.0.0.1:8765
Requires: pymodbus 3.16.1
"""

from datetime import datetime, timedelta, timezone
import gzip
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from pymodbus.client import ModbusTcpClient
from sullairlink.collection.collector import (
    CollectorConfig,
    PollingCollector,
    modbus_lock as read_lock,
)
from sullairlink.delivery import DeliveryWorker
from sullairlink.registers.catalog import (
    ALL_REGISTERS,
    DOCUMENTATION_GAPS,
    catalog_summary,
    get_register,
)
from sullairlink.storage.database import SullairDatabase
from sullairlink.web.templates import dashboard_html

def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return default if value is None else int(value)


# Sullair I/O module J19, previously confirmed reachable over Modbus TCP.
# Defaults preserve the original local Windows behavior; deployment can set
# these without changing the application source or controller configuration.
COMPRESSOR_IP = os.environ.get('SULLAIRLINK_COMPRESSOR_IP', '169.254.1.3')
MODBUS_PORT = _env_int('SULLAIRLINK_MODBUS_PORT', 502)
DEVICE_ID = _env_int('SULLAIRLINK_DEVICE_ID', 1)
COMPRESSOR_NAME = os.environ.get('SULLAIRLINK_COMPRESSOR_NAME', 'Sullair SN5509V')
COMPRESSOR_MODEL = os.environ.get('SULLAIRLINK_COMPRESSOR_MODEL', 'SN5509V 75 AC')
COMPRESSOR_SERIAL_NUMBER = os.environ.get('SULLAIRLINK_COMPRESSOR_SERIAL_NUMBER', '202202090013')
WEB_HOST = os.environ.get('SULLAIRLINK_WEB_HOST', '127.0.0.1')
WEB_PORT = _env_int('SULLAIRLINK_WEB_PORT', 8765)
POLL_SECONDS = _env_int('SULLAIRLINK_POLL_SECONDS', 30)

def _dashboard_kind(register):
    """Map catalog metadata to the dashboard's existing display types."""

    if register.decoder == 'bitfield':
        return 'bits'
    if register.unit == 'V':
        return 'volts'
    if register.unit == 'PSIG':
        return 'psig'
    if register.unit == 'degF':
        return 'fahrenheit'
    if register.width == 2:
        if register.unit == 'minutes' or register.metric == 'sample_minutes':
            return 'minutes32'
        return 'uint32'
    return 'raw'


# The dashboard's live and counter views now use the catalog as their source
# of truth.  The tuple shape is retained to keep the existing UI/API stable.
_LIVE_KEYS = [
    ('fault', 'fault'),
    ('mode', 'mode'),
    ('state', 'state'),
    ('sump', 'sump_pressure'),
    ('discharge', 'package_discharge_pressure'),
    ('oil', 'oil_pressure'),
    ('network', 'network_pressure'),
    ('temperature', 'discharge_temperature'),
    ('power', 'package_power'),
    ('current', 'package_current'),
    ('delivery', 'delivery_percentage'),
    ('airflow', 'air_delivery'),
]
REGISTERS = [
    (key, get_register(catalog_key).description, get_register(catalog_key).address,
     _dashboard_kind(get_register(catalog_key)))
    for key, catalog_key in _LIVE_KEYS
]

_COUNTER_KEYS = [
    ('machine_hours', 'machine_powered_time'),
    ('enabled_hours', 'compressor_enabled_time'),
    ('run_hours', 'motor_running_time'),
    ('loaded_hours', 'compressor_loaded_time'),
    ('full_load_hours', 'full_load_time'),
    ('starts', 'motor_starts'),
    ('cycles', 'load_cycles'),
]
COUNTERS = [
    (key, get_register(catalog_key).description, get_register(catalog_key).address,
     'minutes' if get_register(catalog_key).unit == 'minutes' else 'count')
    for key, catalog_key in _COUNTER_KEYS
]


def _extended_group(register):
    """Choose the existing dashboard section for a catalog entry."""

    if register.key == 'superseq_state' or register.category == 'controller_diagnostics':
        return 'Controller diagnostics'
    if register.category == 'parameter_change_diagnostics':
        return 'Parameter change diagnostics'
    if register.category == 'digital_io':
        return 'Digital inputs and outputs'
    if register.category == 'analog_input':
        return 'Additional analog sensors'
    if register.category == 'warnings':
        return 'Active warnings and dryer fault'
    if register.category == 'sequencing':
        if register.key.startswith('sequence_capacity_'):
            return 'Sequencing capacity'
        if register.key.startswith('sequence_hours_'):
            return 'Sequencing hours'
        if register.key.startswith('sequence_mode_'):
            return 'Sequencing mode'
        return 'Sequencing supervisor'
    if register.category == 'vfd':
        if register.key.startswith('vfd_recent_capacity_'):
            return 'VFD recent capacity histogram'
        if register.key.startswith('vfd_lifetime_capacity_'):
            return 'VFD lifetime capacity histogram'
        return 'VFD recent statistics'
    return None


# Optional features may return Modbus exception 02; those are not zero
# readings. Only entries already marked as implemented in the POC are included
# in this on-demand scan.
EXTENDED = {}
for register in ALL_REGISTERS:
    if register.implementation_status != 'poc_extended':
        continue
    group = _extended_group(register)
    if group is None:
        continue
    EXTENDED.setdefault(group, []).append(
        (register.description, register.address, _dashboard_kind(register))
    )
for entries in EXTENDED.values():
    entries.sort(key=lambda entry: entry[1])

# Holding-register configuration and historical log layouts need individual
# verification before enabling. No guessed addresses or write operations.
PENDING_CATEGORIES = {
    'Configuration and scheduling': 'Documented holding registers; mapping not yet implemented.',
    'User data log': 'Documented historical log; record structure not yet implemented.',
    'Adjustment change log': 'Documented change log; record structure not yet implemented.',
    'VFD lifetime totals': 'Lifetime histogram implemented; remaining totals need mapping.',
    'Additional sequencing status and pressure': 'Capacity, hours, mode and supervisor implemented; remaining fields need mapping.',
    'Specification documentation gaps': '; '.join(
        f'{name}: {description}' for name, description in DOCUMENTATION_GAPS.items()
    ),
}


def _read_input_registers(client, *, address: int, count: int):
    """Serialize one Modbus request so long scans yield to live polling."""

    with read_lock:
        return client.read_input_registers(
            address=address,
            count=count,
            device_id=DEVICE_ID,
        )


def _read_input_ranges(client, definitions):
    """Read input-register definitions in <=120-word batches with fallback."""

    ordered = sorted(definitions, key=lambda item: item[0])
    batches = []
    current = []
    start = end = None
    for documented_address, width in ordered:
        wire_start = documented_address - 1
        wire_end = wire_start + width - 1
        if current and wire_end - int(start) + 1 > 120:
            batches.append((int(start), int(end), current))
            current = []
            start = end = None
        if not current:
            start = wire_start
        current.append((documented_address, width))
        end = max(int(end or wire_end), wire_end)
    if current:
        batches.append((int(start), int(end), current))

    result = {}
    for batch_start, batch_end, batch in batches:
        count = batch_end - batch_start + 1
        try:
            response = _read_input_registers(
                client, address=batch_start, count=count
            )
            raw_words = list(response.registers) if not response.isError() else []
            if response.isError() or len(raw_words) < count:
                raise ValueError('batch read returned an error or short response')
            for documented_address, width in batch:
                offset = documented_address - 1 - batch_start
                result[documented_address] = (raw_words[offset:offset + width], None)
        except Exception:
            for documented_address, width in batch:
                try:
                    response = _read_input_registers(
                        client, address=documented_address - 1, count=width
                    )
                    if response.isError():
                        result[documented_address] = (None, str(response))
                    else:
                        words = list(response.registers)
                        if len(words) < width:
                            raise ValueError('short response')
                        result[documented_address] = (words, None)
                except Exception as exc:
                    result[documented_address] = (
                        None,
                        f'{type(exc).__name__}: {exc}',
                    )
    return result


def read_extended():
    """On-demand, batched, read-only scan of documented register inventory."""
    output = {'connected': False, 'time': datetime.now().isoformat(timespec='seconds'),
              'groups': {}, 'pending': PENDING_CATEGORIES}
    client = ModbusTcpClient(host=COMPRESSOR_IP, port=MODBUS_PORT,
                             timeout=2, retries=0)
    try:
        with read_lock:
            if not client.connect():
                output['error'] = 'TCP connection failed'
                return output
        output['connected'] = True
        raw_by_register = _read_input_ranges(
            client,
            [
                (register, get_register(register).width)
                for entries in EXTENDED.values()
                for _label, register, _kind in entries
            ],
        )
        for group, entries in EXTENDED.items():
            values = []
            for label, register, kind in entries:
                item = {'label': label, 'register': register, 'value': None,
                        'unit': '', 'kind': kind}
                raw, error = raw_by_register.get(register, (None, 'No read result'))
                if error:
                    item['error'] = error
                elif raw is not None:
                    item['raw'] = raw
                    count = len(raw)
                    if count == 2:
                        item['value'] = raw[0]*65536 + raw[1]
                        if kind == 'minutes32':
                            item['unit'] = 'minutes'
                    elif kind == 'volts':
                        item['value'] = round(raw[0]/100, 2)
                        item['unit'] = 'V'
                    elif kind in ('psig','fahrenheit'):
                        item['value'] = round(raw[0]/16, 2)
                        item['unit'] = 'PSIG' if kind == 'psig' else 'degF'
                    elif kind == 'bits':
                        item['value'] = f'0x{raw[0]:04X}'
                        item['active_bits'] = [i for i in range(16) if raw[0] & (1<<i)]
                    else:
                        item['value'] = raw[0]
                values.append(item)
            output['groups'][group] = values
    except Exception as exc:
        output['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        with read_lock:
            client.close()
    return output


def read_vfd_scan():
    """Read the undocumented VSD status range through this dashboard process."""

    start, end = 53001, 53258
    output = {
        'connected': False,
        'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
        'start': start,
        'end': end,
        'values': [],
    }
    client = ModbusTcpClient(host=COMPRESSOR_IP, port=MODBUS_PORT, timeout=2, retries=0)
    try:
        with read_lock:
            if not client.connect():
                output['error'] = 'TCP connection failed'
                return output
        output['connected'] = True
        raw_by_register = _read_input_ranges(
            client,
            [(documented_address, 1) for documented_address in range(start, end + 1)],
        )
        for documented_address in range(start, end + 1):
            item = {'documented_address': documented_address, 'wire_address': documented_address - 1, 'raw': None}
            raw, error = raw_by_register.get(documented_address, (None, 'No read result'))
            if error:
                item['error'] = error
            elif raw:
                item['raw'] = int(raw[0])
            output['values'].append(item)
    except Exception as exc:
        output['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        with read_lock:
            client.close()
    output['rpm_candidates'] = [
        item for item in output['values']
        if isinstance(item.get('raw'), int) and 2000 <= item['raw'] <= 2600
    ]
    output['temperature_candidates'] = [
        {
            **item,
            'possible_fahrenheit': (
                round(item['raw'] / 10, 1) if 1350 <= item['raw'] <= 1450
                else round(item['raw'] / 16, 1) if 2200 <= item['raw'] <= 2260
                else float(item['raw']) if 135 <= item['raw'] <= 145
                else None
            ),
        }
        for item in output['values']
        if isinstance(item.get('raw'), int) and (
            1350 <= item['raw'] <= 1450 or
            2200 <= item['raw'] <= 2260 or
            135 <= item['raw'] <= 145
        )
    ]
    return output


_SCAN_LOCK = threading.Lock()
_SCAN_JOBS: dict[str, dict[str, object]] = {}


def _run_scan_job(job_id: str, scan_function) -> None:
    with _SCAN_LOCK:
        job = _SCAN_JOBS[job_id]
        job['status'] = 'running'
    try:
        result = scan_function()
    except Exception as exc:
        with _SCAN_LOCK:
            job['status'] = 'failed'
            job['error'] = f'{type(exc).__name__}: {exc}'
        return
    with _SCAN_LOCK:
        job['status'] = 'completed'
        job['result'] = result


def _start_scan_job(kind: str, scan_function) -> dict[str, object]:
    with _SCAN_LOCK:
        for job in _SCAN_JOBS.values():
            if job.get('status') in {'pending', 'running'}:
                return dict(job)
        job_id = uuid.uuid4().hex
        job = {
            'job_id': job_id,
            'kind': kind,
            'status': 'pending',
            'started_at': datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
        }
        _SCAN_JOBS[job_id] = job
        for old_id in list(_SCAN_JOBS)[:-8]:
            if _SCAN_JOBS[old_id].get('status') in {'completed', 'failed'}:
                del _SCAN_JOBS[old_id]
    threading.Thread(
        target=_run_scan_job,
        args=(job_id, scan_function),
        name=f'sullairlink-scan-{kind}',
        daemon=True,
    ).start()
    return dict(job)


def scan_job_payload(kind: str, job_id: str | None = None) -> dict[str, object]:
    if not job_id:
        function = read_vfd_scan if kind == 'vfd' else read_extended
        return _start_scan_job(kind, function)
    with _SCAN_LOCK:
        job = _SCAN_JOBS.get(job_id)
        if job is None or job.get('kind') != kind:
            return {'job_id': job_id, 'kind': kind, 'status': 'not_found'}
        return dict(job)


HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SullairLink | Live Monitor</title>
<style>
:root{font-family:system-ui,Segoe UI,Arial,sans-serif;color:#e7edf6;background:#0b1220;color-scheme:dark}
*{box-sizing:border-box}body{margin:0 auto;padding:26px;max-width:1200px}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:27px;margin:0}.sub{color:#9aacc2;margin:7px 0 22px}
.pill{padding:8px 13px;border-radius:30px;background:#26364c;color:#d6e2ef;font-weight:700}
.pill.ok{background:#123d30;color:#91f2c4}.pill.bad{background:#4c2429;color:#ffb5bb}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}
.card{border:1px solid #29384d;border-radius:13px;padding:19px;background:#142034;min-height:145px}
.label{font-size:13px;color:#a7b8cc;min-height:35px}.value{font-size:31px;font-weight:750;letter-spacing:-1px;margin-top:9px}
.meta{font-size:12px;color:#8ca0b9;margin-top:12px}.note{color:#b4c4d8;line-height:1.5;margin-top:22px;font-size:13px}
 .footer{color:#8398b3;margin-top:16px;font-size:12px}h2{font-size:18px;margin:30px 0 14px;color:#e7edf6}.value{overflow-wrap:anywhere}.card.counter{min-height:125px}
 .toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0}.toolbar input{min-width:300px;padding:9px 11px;border:1px solid #394c65;border-radius:7px;background:#101a2a;color:#e7edf6}.toolbar button{padding:9px 12px;border:1px solid #49627e;border-radius:7px;background:#26364c;color:#e7edf6;cursor:pointer}.toolbar button:disabled{opacity:.6;cursor:wait}.table-wrap{overflow:auto;max-height:650px;border:1px solid #29384d;border-radius:10px;background:#101a2a}table{border-collapse:collapse;min-width:1350px;width:100%;font-size:12px}th,td{padding:9px 10px;border-bottom:1px solid #29384d;text-align:left;vertical-align:top}th{position:sticky;top:0;background:#1a2a40;color:#d6e2ef;z-index:1}td.addr,td.width,td.function{text-align:right;white-space:nowrap}td.code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;white-space:nowrap}.nav{color:#91c8ff;text-decoration:none;font-weight:700}.nav:hover{text-decoration:underline}
</style>
<style>
tbody tr{cursor:pointer}tbody tr:hover{background:#18273a}.modal{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;padding:24px;background:rgba(3,8,16,.78);z-index:10}.modal[hidden]{display:none}.modal-panel{position:relative;width:min(900px,100%);max-height:90vh;overflow:auto;padding:26px;border:1px solid #49627e;border-radius:14px;background:#142034;box-shadow:0 20px 70px rgba(0,0,0,.45)}.modal-close{position:absolute;right:18px;top:15px;border:0;background:transparent;color:#a7b8cc;font-size:26px;cursor:pointer}.modal-panel h2{margin:0 40px 6px 0}.detail-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:18px 0}.detail{padding:10px;border:1px solid #29384d;border-radius:8px;background:#101a2a}.detail-label{display:block;color:#8ca0b9;font-size:11px;text-transform:uppercase;letter-spacing:.05em}.detail-value{display:block;margin-top:4px;overflow-wrap:anywhere}.live-box{margin-top:18px;padding:16px;border:1px solid #396b61;border-radius:10px;background:#102b2b}.live-box h3{margin:0 0 8px;font-size:16px}.live-value{font-size:24px;font-weight:700;overflow-wrap:anywhere}.live-raw{color:#9aacc2;margin-top:8px;white-space:pre-wrap;overflow-wrap:anywhere}.modal-actions{display:flex;gap:10px;margin-top:14px}.modal-actions button{padding:9px 12px;border:1px solid #49627e;border-radius:7px;background:#26364c;color:#e7edf6;cursor:pointer}.modal-actions button:disabled{opacity:.6;cursor:wait}
</style>
</head>
<body>
<header>
  <button id="loggingToggle" type="button" class="pill" onclick="toggleLogging()">Database logging: ON</button>
  <a class="nav" href="/registers">Register Definitions</a>
  <div><h1>SullairLink</h1><div class="sub">Live compressor monitor · I/O module J19 · 169.254.1.3:502</div></div>
  <div id="status" class="pill">Connecting…</div>
</header>
<h2>Live Measurements</h2>
<main id="cards" class="grid"></main>
<h2>Operating Hours &amp; Cycles</h2>
<section id="counters" class="grid"></section>
<h2>Extended STS Register Inventory</h2>
<p class="sub">On-demand diagnostic scan. Optional registers may be unsupported on this machine. Scanning may take time; no writes are issued.</p>
<button id="scan" type="button" onclick="scanExtended()">Scan documented extended registers</button>
<div id="scanStatus" class="footer">Not scanned yet.</div>
<section id="extended"></section>
<script>
async function scanExtended() {
 const button=document.getElementById('scan');
 const status=document.getElementById('scanStatus');
 const root=document.getElementById('extended');
 button.disabled=true;status.textContent='Scanning extended registers…';
 try {
  const response=await fetch('/api/extended',{cache:'no-store'});
  if(!response.ok)throw Error('HTTP '+response.status);
   let data=await response.json();
   while(data.status==='pending'||data.status==='running') {
    await new Promise(resolve=>setTimeout(resolve,500));
    const poll=await fetch('/api/extended?job='+encodeURIComponent(data.job_id),{cache:'no-store'});
    if(!poll.ok)throw Error('HTTP '+poll.status);
    data=await poll.json();
   }
   if(data.status==='failed')throw Error(data.error||'Scan failed');
   if(data.status==='completed')data=data.result||{};
   root.replaceChildren();
  for(const [name,items] of Object.entries(data.groups||{})) {
   const h=document.createElement('h2');h.textContent=name;root.appendChild(h);
   const grid=document.createElement('section');grid.className='grid';root.appendChild(grid);
   for(const item of items) {
    const card=document.createElement('div');card.className='card counter';
    const label=document.createElement('div');label.className='label';label.textContent=item.label;
    const val=document.createElement('div');val.className='value';
    val.textContent=item.error?'Unsupported / error':String(item.value ?? '—')+(item.unit?' '+item.unit:'');
    const meta=document.createElement('div');meta.className='meta';
    meta.textContent='Input '+item.register+(item.error?' · '+item.error:' · raw '+JSON.stringify(item.raw));
    card.append(label,val,meta);grid.appendChild(card);
   }
  }
  const h=document.createElement('h2');h.textContent='Pending verification';root.appendChild(h);
  for(const [name,description] of Object.entries(data.pending||{})) {
   const p=document.createElement('p');p.className='note';p.textContent=name+' — '+description;root.appendChild(p);
  }
  status.textContent='Scan completed: '+data.time+(data.error?' · '+data.error:'');
 }catch(err){status.textContent='Scan error: '+err;}
 finally{button.disabled=false;}
}
</script>
<script>
let registerLibrary=[];
function renderRegisterLibrary() {
 const query=(document.getElementById('registerFilter').value||'').trim().toLowerCase();
 const rows=query ? registerLibrary.filter(item => [item.key,item.tag,item.description,item.category,item.metric,item.unit,item.implementation_status].join(' ').toLowerCase().includes(query)) : registerLibrary;
 const body=document.getElementById('registerRows');body.replaceChildren();
 const fragment=document.createDocumentFragment();
 for(const item of rows) {
  const tr=document.createElement('tr');
  const cells=[item.key,item.tag,item.description,item.documented_address,item.wire_address,item.width,item.function_code ?? 'Validate',item.metric||'',item.unit||'',item.access,item.implementation_status];
  cells.forEach((value,index)=>{const td=document.createElement('td');td.textContent=String(value);if(index===0||index===1)td.className='code';if(index>=3&&index<=6)td.classList.add(index===5?'width':index===6?'function':'addr');tr.appendChild(td);});
  fragment.appendChild(tr);
 }
 body.appendChild(fragment);
 const shown=rows.length===registerLibrary.length?`${rows.length} definitions`:`${rows.length} of ${registerLibrary.length} definitions`;
 document.getElementById('registerStatus').textContent=shown;
}
async function loadRegisterLibrary() {
 const button=document.getElementById('loadRegisters');const filter=document.getElementById('registerFilter');const status=document.getElementById('registerStatus');
 button.disabled=true;status.textContent='Loading register catalog…';
 try {
  const response=await fetch('/api/registers',{cache:'no-store'});if(!response.ok)throw Error('HTTP '+response.status);
  const data=await response.json();registerLibrary=data.registers||[];filter.disabled=false;document.getElementById('registerTable').hidden=false;renderRegisterLibrary();
 } catch(err) {status.textContent='Register catalog error: '+err;}
 finally {button.disabled=false;}
}
</script>
<div class="note">Read-only Modbus monitoring. Pressure and discharge-temperature scaling (raw ÷ 16) is supported by comparison with the controller HMI; values may differ slightly when sampled at different times. Other analog values and numeric state/mode/fault codes remain raw. Operating times are controller minute counters displayed as hours:minutes. Historical loaded percentage is derived from accumulated loaded and motor-running minutes, not current compressor capacity.</div>
<div id="updated" class="footer">Waiting for first reading…</div>
<script>
const defs = [
 ['discharge','Package discharge pressure'],['sump','Sump pressure'],['network','Network pressure'],
 ['oil','Oil pressure'],['temperature','Discharge temperature'],['power','Power'],
 ['current','Motor current'],['delivery','Delivery percentage'],['airflow','Air delivery'],
 ['state','Operating state'],['mode','Operating mode'],['fault','Fault information']
];
const counterDefs = [
 ['machine_hours','Machine powered'],['enabled_hours','Compressor enabled'],
 ['run_hours','Motor running'],['loaded_hours','Compressor loaded'],
 ['full_load_hours','Full-load time'],['starts','Motor starts'],
 ['cycles','Load cycles'],['loaded_ratio','Historical loaded percentage'],
 ['unloaded_hours','Running but unloaded']
];
function createCards(containerId, definitions, extraClass='') {
 const container = document.getElementById(containerId);
 for (const [key,label] of definitions) {
  const el = document.createElement('div');
  el.className = 'card ' + extraClass;
  el.dataset.key = key;
  el.innerHTML = '<div class="label"></div><div class="value">—</div><div class="meta">Awaiting register</div>';
  el.querySelector('.label').textContent = label;
  container.appendChild(el);
 }
}
createCards('cards', defs);
createCards('counters', counterDefs, 'counter');
const cards = document.getElementById('cards');
let polling = false;
let loggingRequest = false;
function updateLoggingButton(data) {
 const enabled = !!(data.collector && data.collector.recording_enabled);
 const button = document.getElementById('loggingToggle');
 button.textContent = 'Database logging: ' + (enabled ? 'ON' : 'OFF');
 button.className = 'pill ' + (enabled ? 'ok' : 'bad');
 button.title = enabled ? 'Live polls are being saved to SQLite' : 'Live polls are not being saved to SQLite';
}
async function toggleLogging() {
 if (loggingRequest) return;
 loggingRequest = true;
 const button = document.getElementById('loggingToggle');
 button.disabled = true;
 try {
  const enabled = button.textContent.endsWith('ON');
  const response = await fetch('/api/logging', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:!enabled}), cache:'no-store'});
  if (!response.ok) throw Error('HTTP ' + response.status);
  updateLoggingButton(await response.json());
 } catch (err) {
  button.title = 'Logging toggle error: ' + err;
 } finally {
  button.disabled = false;
  loggingRequest = false;
 }
}
async function update() {
 if (polling) return;
 polling = true;
 try {
  const response = await fetch('/api/read', {cache:'no-store'});
  if (!response.ok) throw Error('HTTP ' + response.status);
  const data = await response.json();
  updateLoggingButton(data);
  const status = document.getElementById('status');
  status.textContent = data.connected ? 'TCP CONNECTED' : 'OFFLINE';
  status.className = 'pill ' + (data.connected ? 'ok' : 'bad');
  for (const [key] of defs) {
   const card = cards.querySelector(`[data-key="${key}"]`);
   const item = data.values[key];
   card.querySelector('.value').textContent = item && item.value !== null
    ? String(item.value) + (item.unit ? ' ' + item.unit : '') : '—';
   card.querySelector('.meta').textContent = item
    ? (item.error || `Register ${item.register} · ${item.verified ? 'Scaled' : 'Raw / unverified'}`)
    : 'No data';
  }
  for (const [key] of counterDefs) {
   const card = document.querySelector(`#counters [data-key="${key}"]`);
   const item = data.counters && data.counters[key];
   card.querySelector('.value').textContent = item && item.value !== null ? String(item.value) + (item.unit ? ' ' + item.unit : '') : '—';
   card.querySelector('.meta').textContent = item ? (item.error || item.note || (item.register ? `Registers ${item.register}–${item.register+1} · HMI checked` : 'Calculated')) : 'No data';
  }
  document.getElementById('updated').textContent = 'Last poll: ' + data.time + (data.error ? ' · ' + data.error : '');
 } catch (err) {
  document.getElementById('status').textContent = 'DASHBOARD ERROR';
  document.getElementById('status').className = 'pill bad';
  document.getElementById('updated').textContent = String(err);
 } finally {
  polling = false;
 }
}
update();
setInterval(update, 5000);
</script>
</body>
</html>'''

REGISTER_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SullairLink | Register Definitions</title>
<style>
:root{font-family:system-ui,Segoe UI,Arial,sans-serif;color:#e7edf6;background:#0b1220;color-scheme:dark}
*{box-sizing:border-box}body{margin:0 auto;padding:26px;max-width:1500px}a{color:#91c8ff}h1{font-size:27px;margin:0}.sub{color:#9aacc2;margin:7px 0 22px}.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:16px 0}.toolbar input{min-width:420px;padding:10px 12px;border:1px solid #394c65;border-radius:7px;background:#101a2a;color:#e7edf6}.status{color:#9aacc2;font-size:13px;margin:12px 0}.table-wrap{overflow:auto;max-height:calc(100vh - 190px);border:1px solid #29384d;border-radius:10px;background:#101a2a}table{border-collapse:collapse;min-width:2350px;width:100%;font-size:12px}th,td{padding:9px 10px;border-bottom:1px solid #29384d;text-align:left;vertical-align:top}th{position:sticky;top:0;background:#1a2a40;color:#d6e2ef;z-index:1}td.addr,td.width,td.function{text-align:right;white-space:nowrap}td.code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;white-space:nowrap}.back{display:inline-block;margin-bottom:22px}.preview button{padding:5px 8px;border:1px solid #49627e;border-radius:6px;background:#26364c;color:#e7edf6;cursor:pointer}.preview button:disabled{opacity:.6;cursor:wait}.preview-output{display:block;color:#9aacc2;margin-top:5px;max-width:260px;white-space:normal;overflow-wrap:anywhere}
</style>
<style>
tbody tr{cursor:pointer}tbody tr:hover{background:#18273a}.modal{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;padding:24px;background:rgba(3,8,16,.78);z-index:10}.modal[hidden]{display:none}.modal-panel{position:relative;width:min(900px,100%);max-height:90vh;overflow:auto;padding:26px;border:1px solid #49627e;border-radius:14px;background:#142034;box-shadow:0 20px 70px rgba(0,0,0,.45)}.modal-close{position:absolute;right:18px;top:15px;border:0;background:transparent;color:#a7b8cc;font-size:26px;cursor:pointer}.modal-panel h2{margin:0 40px 6px 0}.detail-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:18px 0}.detail{padding:10px;border:1px solid #29384d;border-radius:8px;background:#101a2a}.detail-label{display:block;color:#8ca0b9;font-size:11px;text-transform:uppercase;letter-spacing:.05em}.detail-value{display:block;margin-top:4px;overflow-wrap:anywhere}.live-box{margin-top:18px;padding:16px;border:1px solid #396b61;border-radius:10px;background:#102b2b}.live-box h3{margin:0 0 8px;font-size:16px}.live-value{font-size:24px;font-weight:700;overflow-wrap:anywhere}.live-raw{color:#9aacc2;margin-top:8px;white-space:pre-wrap;overflow-wrap:anywhere}.modal-actions{display:flex;gap:10px;margin-top:14px}.modal-actions button{padding:9px 12px;border:1px solid #49627e;border-radius:7px;background:#26364c;color:#e7edf6;cursor:pointer}.modal-actions button:disabled{opacity:.6;cursor:wait}
</style>
</head>
<body>
<a class="back" href="/">&larr; Back to live monitor</a>
<h1>Register Definitions</h1>
<div class="sub">STS Modbus register reference. Use Live Preview on an individual entry to issue one read-only request for that register or register pair.</div>
<div class="toolbar"><input id="filter" type="search" placeholder="Filter by key, tag, category, metric, description, or address" oninput="render()"></div>
<div id="status" class="status">Loading register catalog...</div>
<div class="table-wrap"><table><thead><tr><th>Key</th><th>Tag</th><th>Description</th><th>Documented address</th><th>Wire address</th><th>Width</th><th>Function</th><th>Category</th><th>Metric</th><th>Unit</th><th>Scale</th><th>Raw type</th><th>Decoder</th><th>Access</th><th>Status</th><th>Live Preview</th><th>Notes</th></tr></thead><tbody id="rows"></tbody></table></div>
<div id="registerModal" class="modal" hidden>
 <div class="modal-panel" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
  <button id="modalClose" class="modal-close" type="button" aria-label="Close">&times;</button>
  <h2 id="modalTitle">Register details</h2>
  <div id="modalDescription" class="sub"></div>
  <div id="modalDetails" class="detail-grid"></div>
  <div class="live-box">
   <h3>Live data preview</h3>
   <div id="modalLiveValue" class="live-value">Not read</div>
   <div id="modalLiveRaw" class="live-raw"></div>
   <div id="modalLiveStatus" class="status"></div>
   <div class="modal-actions"><button id="modalRefresh" type="button">Refresh live value</button></div>
  </div>
 </div>
</div>
<script>
let catalog=[];
function render(){
 const q=document.getElementById('filter').value.trim().toLowerCase();
 const rows=q?catalog.filter(item=>Object.values(item).join(' ').toLowerCase().includes(q)):catalog;
 const body=document.getElementById('rows');body.replaceChildren();const fragment=document.createDocumentFragment();
 for(const item of rows){
   const tr=document.createElement('tr');tr.onclick=()=>openRegisterModal(item);
  const values=[item.key,item.tag,item.description,item.documented_address,item.wire_address,item.width,item.function_code??'Validate',item.category,item.metric||'',item.unit||'',item.scale,item.raw_type,item.decoder||'',item.access,item.implementation_status];
  values.forEach((value,index)=>{const td=document.createElement('td');td.textContent=String(value);if(index===0||index===1||index===11)td.className='code';if(index>=3&&index<=6)td.classList.add(index===5?'width':index===6?'function':'addr');tr.appendChild(td)});
  const preview=document.createElement('td');preview.className='preview';
  if(item.function_code===3||item.function_code===4){
    const button=document.createElement('button');button.type='button';button.textContent='Open details';
    button.onclick=(event)=>{event.stopPropagation();openRegisterModal(item)};preview.append(button);
  } else { preview.textContent='Function validation required'; }
  tr.appendChild(preview);
  const notes=document.createElement('td');notes.textContent=item.notes||'';tr.appendChild(notes);fragment.appendChild(tr);
 }
 body.appendChild(fragment);document.getElementById('status').textContent=rows.length===catalog.length?`${rows.length} definitions`:`${rows.length} of ${catalog.length} definitions`;
}
 let selectedRegister=null;
 function openRegisterModal(item){
  selectedRegister=item;
  document.getElementById('modalTitle').textContent=item.key+' | '+item.tag;
  document.getElementById('modalDescription').textContent=item.description;
  const fields=[['Documented address',item.documented_address],['Wire address',item.wire_address],['Width',item.width],['Function',item.function_code??'Validate'],['Category',item.category],['Metric',item.metric||''],['Unit',item.unit||''],['Scale',item.scale],['Raw type',item.raw_type],['Decoder',item.decoder||''],['Access',item.access],['Implementation status',item.implementation_status]];
  const details=document.getElementById('modalDetails');details.replaceChildren();
  for(const [label,value] of fields){const box=document.createElement('div');box.className='detail';const name=document.createElement('span');name.className='detail-label';name.textContent=label;const val=document.createElement('span');val.className='detail-value';val.textContent=String(value);box.append(name,val);details.appendChild(box)}
  const notes=document.createElement('div');notes.className='detail';const notesLabel=document.createElement('span');notesLabel.className='detail-label';notesLabel.textContent='Notes';const notesValue=document.createElement('span');notesValue.className='detail-value';notesValue.textContent=item.notes||'';notes.append(notesLabel,notesValue);details.appendChild(notes);
  document.getElementById('registerModal').hidden=false;
  refreshRegisterLive();
 }
 function closeRegisterModal(){document.getElementById('registerModal').hidden=true;selectedRegister=null}
 async function refreshRegisterLive(){
  if(!selectedRegister)return;
  const button=document.getElementById('modalRefresh');const value=document.getElementById('modalLiveValue');const raw=document.getElementById('modalLiveRaw');const status=document.getElementById('modalLiveStatus');
  if(selectedRegister.function_code!==3&&selectedRegister.function_code!==4){button.disabled=true;value.textContent='Unavailable';raw.textContent='';status.textContent='Function code requires validation before live preview.';return}
  button.disabled=true;value.textContent='Reading...';raw.textContent='';status.textContent='Read-only request in progress';
  try{
   const response=await fetch('/api/register-preview?key='+encodeURIComponent(selectedRegister.key),{cache:'no-store'});if(!response.ok)throw Error('HTTP '+response.status);
   const data=await response.json();
   if(data.error){value.textContent='Read error';status.textContent=data.error;return;}
   const formatted=typeof data.value==='object'?JSON.stringify(data.value,null,2):String(data.value);
   value.textContent=formatted+(data.unit?' '+data.unit:'');raw.textContent='Raw word(s): '+JSON.stringify(data.raw)+' | Function '+data.function_code+' | Wire address '+data.wire_address;status.textContent='Live read completed';
  }catch(error){value.textContent='Read error';status.textContent=String(error)}
  finally{button.disabled=false;}
 }
 document.getElementById('modalClose').onclick=closeRegisterModal;
 document.getElementById('modalRefresh').onclick=refreshRegisterLive;
 document.getElementById('registerModal').onclick=event=>{if(event.target.id==='registerModal')closeRegisterModal()};
 document.addEventListener('keydown',event=>{if(event.key==='Escape')closeRegisterModal()});
fetch('/api/registers',{cache:'no-store'}).then(response=>{if(!response.ok)throw Error('HTTP '+response.status);return response.json()}).then(data=>{catalog=data.registers||[];render()}).catch(error=>{document.getElementById('status').textContent='Catalog error: '+error});
</script>
</body>
</html>'''


# Avoid overlapping Modbus sessions when browser requests overlap. The lock
# is shared with the background collector and on-demand register reads.
DATABASE = SullairDatabase(
    os.environ.get('SULLAIRLINK_DATABASE', 'data/sullairlink.sqlite3')
)
DELIVERY = DeliveryWorker(DATABASE)
COLLECTOR = PollingCollector(
    DATABASE,
    config=CollectorConfig(
        host=COMPRESSOR_IP,
        port=MODBUS_PORT,
        device_id=DEVICE_ID,
        compressor_name=COMPRESSOR_NAME,
        compressor_model=COMPRESSOR_MODEL,
        compressor_serial_number=COMPRESSOR_SERIAL_NUMBER,
        fast_interval_seconds=POLL_SECONDS,
    ),
    export_enqueue=DELIVERY.enqueue_poll,
)
FRONTEND_INDEX = Path(__file__).with_name('dist') / 'index.html'
APP_HTML = FRONTEND_INDEX.read_text(encoding='utf-8') if FRONTEND_INDEX.exists() else dashboard_html()
FRONTEND_DIST = FRONTEND_INDEX.parent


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
def _legacy_read_compressor():
    """Legacy synchronous reader retained for compatibility during migration."""
    result = {
        'connected': False,
        'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'values': {},
        'counters': {},
    }
    with read_lock:
        client = ModbusTcpClient(
            host=COMPRESSOR_IP,
            port=MODBUS_PORT,
            timeout=2,
            retries=0,
        )
        try:
            if not client.connect():
                result['error'] = 'TCP connection failed'
                return result
            result['connected'] = True
            for key, label, register, kind in REGISTERS:
                definition = get_register(register)
                item = {
                    'register': register,
                    'value': None,
                    'unit': definition.unit or '',
                    'verified': False,
                }
                try:
                    response = client.read_input_registers(
                        address=definition.wire_address,
                        count=definition.width,
                        device_id=DEVICE_ID,
                    )
                    if response.isError():
                        item['error'] = str(response)
                    else:
                        raw = response.registers[0]
                        item['raw'] = raw
                        if kind in ('psig', 'fahrenheit'):
                            item.update(
                                value=definition.decode([raw]),
                                unit=definition.unit or '',
                                verified=True,
                            )
                        elif kind == 'fahrenheit':
                            item.update(value=round(raw / 16, 2), unit='°F', verified=True)
                        else:
                            item['value'] = raw
                except Exception as exc:
                    item['error'] = f'{type(exc).__name__}: {exc}'
                result['values'][key] = item
            # Read two consecutive input registers for each historical counter.
            for key, label, register, kind in COUNTERS:
                definition = get_register(register)
                item = {'register': register, 'value': None, 'unit': '', 'verified': True}
                try:
                    response = client.read_input_registers(
                        address=definition.wire_address,
                        count=definition.width,
                        device_id=DEVICE_ID,
                    )
                    if response.isError():
                        item['error'] = str(response)
                    else:
                        high, low = response.registers
                        total = high * 65536 + low
                        item['raw'] = total
                        if kind == 'minutes':
                            item['value'] = f'{total // 60:,}:{total % 60:02d}'
                            item['note'] = 'Hours:minutes · controller counter'
                        else:
                            item['value'] = f'{total:,}'
                            item['note'] = 'Controller counter'
                except Exception as exc:
                    item['error'] = f'{type(exc).__name__}: {exc}'
                result['counters'][key] = item

            # Derive utilization only when both source counters are readable.
            run = result['counters'].get('run_hours', {}).get('raw')
            loaded = result['counters'].get('loaded_hours', {}).get('raw')
            if run is not None and loaded is not None and run > 0:
                result['counters']['loaded_ratio'] = {
                    'value': round(loaded / run * 100, 1), 'unit': '%',
                    'note': 'Historical loaded ÷ running minutes',
                }
                if loaded <= run:
                    unloaded = run - loaded
                    result['counters']['unloaded_hours'] = {
                        'value': f'{unloaded // 60:,}:{unloaded % 60:02d}',
                        'unit': '', 'note': 'Derived hours:minutes',
                    }
        except Exception as exc:
            result['error'] = f'{type(exc).__name__}: {exc}'
        finally:
            client.close()
    return result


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


@lru_cache(maxsize=1)
def register_library_payload():
    """Return the complete local catalog without contacting the compressor."""

    fast_keys = {catalog_key for _, catalog_key in _LIVE_KEYS}
    counter_keys = {catalog_key for _, catalog_key in _COUNTER_KEYS}
    registers = []
    for register in ALL_REGISTERS:
        payload = register.to_dict()
        payload['pilot_tracking'] = (
            '30-second process/status' if register.key in fast_keys else
            '5-minute counter' if register.key in counter_keys else None
        )
        payload['value_labels'] = (
            DATABASE.value_labels_for_register(register_key=register.key)
            if register.decoder in ('mode_code', 'state_code')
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
            host=COMPRESSOR_IP,
            port=MODBUS_PORT,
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
                    device_id=DEVICE_ID,
                )
            else:
                response = client.read_holding_registers(
                    address=definition.wire_address,
                    count=definition.width,
                    device_id=DEVICE_ID,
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


def history_payload(register_key=None):
    """Return recorded SQLite observations for a trend view."""

    if COLLECTOR.compressor_id is None:
        return {'register_key': register_key, 'observations': [],
                'error': 'Collector has not initialized a compressor record'}
    return {
        'register_key': register_key,
        'observations': DATABASE.history_observations(
            compressor_id=COLLECTOR.compressor_id,
            register_key=register_key or None,
            limit=500,
        ),
    }


def history_available_payload():
    """Return only registers that have numeric samples available for charts."""

    if COLLECTOR.compressor_id is None:
        return {'registers': {}}
    return {'registers': DATABASE.history_counts(compressor_id=COLLECTOR.compressor_id)}


def diagnostics_payload():
    """Return collector, database, catalog, and connection diagnostics."""

    return {
        'snapshot': COLLECTOR.snapshot(),
        'database': DATABASE.table_counts(),
        'catalog': catalog_summary(),
        'delivery': DELIVERY.status(),
        'connection': {
            'host': COMPRESSOR_IP,
            'port': MODBUS_PORT,
            'device_id': DEVICE_ID,
            'compressor_name': COMPRESSOR_NAME,
            'compressor_model': COMPRESSOR_MODEL,
            'compressor_serial_number': COMPRESSOR_SERIAL_NUMBER,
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

    secrets = {
        'bearer_token': body.get('bearer_token', DELIVERY.config.bearer_token),
        'api_key': body.get('api_key', DELIVERY.config.api_key),
    }
    if not isinstance(secrets['bearer_token'], str) or not isinstance(secrets['api_key'], str):
        raise ValueError('credentials must be strings')
    return DELIVERY.configure(settings, secrets)


def settings_payload():
    """Return editable runtime settings and read-only connection/database facts."""

    database_path = Path(DATABASE.path)
    return {
        'collection': COLLECTOR.collection_settings(),
        'connection': {
            'host': COMPRESSOR_IP,
            'port': MODBUS_PORT,
            'device_id': DEVICE_ID,
            'mode': 'read-only Modbus TCP',
            'compressor_name': COMPRESSOR_NAME,
            'compressor_model': COMPRESSOR_MODEL,
            'compressor_serial_number': COMPRESSOR_SERIAL_NUMBER,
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


class Handler(BaseHTTPRequestHandler):
    """Serve dashboard HTML and the read-only JSON measurement endpoint."""

    protocol_version = 'HTTP/1.1'

    def _send_payload(self, payload: bytes, content_type: str, *, cache_control: str = 'no-store') -> None:
        encoded = payload
        compressed = False
        if (
            len(payload) >= 512
            and ('gzip' in self.headers.get('Accept-Encoding', '').lower())
            and (content_type.startswith('application/json') or content_type.startswith('text/'))
        ):
            encoded = gzip.compress(payload, compresslevel=6, mtime=0)
            compressed = True
        self.send_response(200)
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
            if path in ('/', '/overview', '/alarms', '/trends', '/registers', '/diagnostics', '/identity', '/settings', '/delivery'):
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
            elif path == '/api/extended':
                job = parse_qs(parsed.query).get('job', [''])[0] or None
                payload = json.dumps(scan_job_payload('extended', job)).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/vfd-scan':
                job = parse_qs(parsed.query).get('job', [''])[0] or None
                payload = json.dumps(scan_job_payload('vfd', job)).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/registers':
                payload = json.dumps(register_library_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/register-preview':
                key = parse_qs(parsed.query).get('key', [''])[0]
                payload = json.dumps(register_preview_payload(key)).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/history':
                key = parse_qs(parsed.query).get('key', [''])[0] or None
                payload = json.dumps(history_payload(key)).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/history-available':
                payload = json.dumps(history_available_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/diagnostics':
                payload = json.dumps(diagnostics_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/delivery':
                payload = json.dumps(delivery_payload()).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif path == '/api/settings':
                payload = json.dumps(settings_payload()).encode('utf-8')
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
            length = int(self.headers.get('Content-Length', '0'))
            body = json.loads(self.rfile.read(length) or b'{}')
            if parsed.path == '/api/vfd-scan':
                payload = json.dumps(scan_job_payload('vfd')).encode('utf-8')
            elif parsed.path == '/api/extended':
                payload = json.dumps(scan_job_payload('extended')).encode('utf-8')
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
                if isinstance(settings.get('recording_enabled'), bool):
                    COLLECTOR.set_recording_enabled(settings['recording_enabled'])
                payload = json.dumps(settings_payload()).encode('utf-8')
            elif parsed.path == '/api/operator-labels':
                labels = body.get('labels')
                if not isinstance(labels, dict):
                    self.send_error(400, 'labels must be an object')
                    return
                payload = json.dumps({'labels': DATABASE.save_operator_labels(labels)}).encode('utf-8')
            elif parsed.path == '/api/database-maintenance':
                if body.get('action') != 'purge':
                    self.send_error(400, 'Unsupported database action')
                    return
                payload = json.dumps(purge_history_payload(body.get('retention_days', 365))).encode('utf-8')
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


def run() -> None:
    """Start the local dashboard and background collector."""
    print(f'SullairLink dashboard: http://{WEB_HOST}:{WEB_PORT}', flush=True)
    print(f'Read-only Modbus TCP: {COMPRESSOR_IP}:{MODBUS_PORT} (device {DEVICE_ID})', flush=True)
    print(f'SQLite history: {DATABASE.path}', flush=True)
    print('Press Ctrl+C to stop.', flush=True)
    COLLECTOR.start()
    DELIVERY.load_persisted()
    DELIVERY.start()
    try:
        ThreadingHTTPServer((WEB_HOST, WEB_PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
    finally:
        DELIVERY.stop()
        COLLECTOR.stop()


if __name__ == '__main__':
    run()
