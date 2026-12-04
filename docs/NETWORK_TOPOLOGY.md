# SullairLink Network Topology

This document records the network path for the first SullairLink deployment:
one selected compressor, its confirmed controller endpoint(s), the Raspberry
Pi, and dashboard clients. Values marked **TBD** must be confirmed on the
compressor network before production use. Monitoring additional compressors
is outside the current scope.

The selected compressor's nameplate identifies model `SN5509V 75 AC`, serial
`202202090013` (75 hp, 125 psi, 341 CFM). Published Sullair model information
indicates the 75-100 hp SN series uses the STS touchscreen controller. The
project's configured endpoint must be associated with this serial during
deployment.

## Intended topology

```text
                    Management / plant Wi-Fi
                    (dashboard clients and/or database)
                               |
                         wlan0 - TBD
                               |
                         +-----+-----+
                         | Raspberry |
                         | Pi 3 B+   |
                         | SullairLink|
                         +-----+-----+
                               |
                         eth0 - TBD
                               |
                    Compressor Ethernet switch
                               |
                    Selected compressor asset
                    STS controller endpoint
                         IP: 169.254.1.3
                            TCP 502
```

The Pi may use both interfaces at the same time. The wired compressor
interface must have a route to the selected compressor's confirmed endpoint.
The wireless interface is for dashboard access and optional data delivery to
a separate system. If the selected compressor has multiple controller
modules, include only endpoints confirmed to belong to that same asset.

## Address inventory

| Device/interface                | Address            | Network/purpose                             | Status                                                      |
|---------------------------------|--------------------|---------------------------------------------|-------------------------------------------------------------|
| Pi `eth0` during deployment     | `192.168.68.67/22` | Temporary setup network                     | Verified; not the final compressor-network address          |
| Pi `wlan0`                      | TBD                | Management/plant Wi-Fi                      | Wi-Fi capability present; final association not configured  |
| Pi previous direct-link address | `169.254.23.56`    | Historical direct Ethernet setup            | Historical only; do not assume current                      |
| Selected compressor endpoint    | `169.254.1.3`      | Previously verified STS Modbus TCP endpoint | Known address; reachability from the Pi is not yet verified |

The address `169.254.1.3` is the only compressor address currently recorded in
the project and deployment brief. `169.254.23.56` was a Raspberry Pi address,
not a compressor address.

## Service endpoints

| Service    | Endpoint                 | Purpose                           | Access policy                            |
|------------|--------------------------|-----------------------------------|------------------------------------------|
| Modbus TCP | Controller IP, TCP `502` | Read compressor registers         | SullairLink reads only; no Modbus writes |
| Dashboard  | Pi IP, TCP `8765`        | Browser dashboard and diagnostics | Binds to configured Pi interfaces        |
| SSH        | Pi IP, TCP `22`          | Administration and deployment     | Administrative access only               |

## Controller login credentials

The third-party controller reference lists the STS Technician password as
`tech` ([reference](https://ifixcompressors.com/controllers/14/index.html)).
This is not confirmed by Sullair documentation as valid for this specific
compressor. Verify it against site commissioning records or Sullair service.
The Distributor account password provided by the site owner is `dist`. Because
this is a privileged controller credential, do not commit or push this value;
keep the authoritative copy in the site's approved password manager. Do not
include credentials in telemetry or exported records.

SullairLink stores local history in SQLite on the Pi at
`/home/pi/sullairlink/data/sullairlink.sqlite3`. Wi-Fi does not currently
replicate that database to another host.

## Current deployment configuration

- Application: `/home/pi/sullairlink`
- Virtual environment: `/home/pi/sullairlink/.venv`
- Service: `sullairlink.service`
- Environment file: `/home/pi/sullairlink/sullairlink.env`
- Dashboard bind: `0.0.0.0:8765`
- Current configured controller: `169.254.1.3:502`, device ID `1`
- Compressor identity defaults: `SN5509V 75 AC`, serial `202202090013`
- Automatic startup: enabled
- Reboot validation: not performed

The controller address is separate from the Pi's own address. If the
controller address changes, update `SULLAIRLINK_COMPRESSOR_IP` in the service
environment file and restart the service.

## Validation checklist

Before declaring production communication healthy:

1. Record the final Pi `eth0` and `wlan0` addresses, masks, and gateways.
2. Confirm the selected compressor asset and identify the controller endpoint
   or endpoints that belong to it.
3. Confirm a route from the Pi to those endpoint(s) on the wired interface and
   test TCP port `502`.
4. Confirm actual read-only Modbus responses through SullairLink.
5. Confirm dashboard access from the intended Wi-Fi client network.
6. Confirm SQLite observations are increasing for the selected compressor.
7. Keep the controller configuration unchanged and verify that no write
   function is used.

## Change control notes

- Do not bridge the management Wi-Fi and compressor network without an
  approved network design.
- Do not modify controller IP addresses or network settings as part of
  SullairLink deployment.
- Keep other compressors outside this deployment's polling configuration. A
  future multi-compressor scope would require a separate design review.
