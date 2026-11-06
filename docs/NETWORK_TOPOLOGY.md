# SullairLink Network Topology

This document records the network path between the Raspberry Pi, the
Sullair STS controllers, and dashboard clients. Values marked **TBD** must be
confirmed on the compressor network before production use.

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
                       /          |          \
                      /           |           \
             STS controller 1  STS controller 2  STS controller 3
                IP: TBD           IP: TBD           IP: TBD
              TCP 502          TCP 502          TCP 502
```

The Pi may use both interfaces at the same time. The wired compressor
interface must have a route to each controller. The wireless interface is for
dashboard access and optional data delivery to a separate system.

## Address inventory

| Device/interface                | Address            | Network/purpose                             | Status                                                      |
|---------------------------------|--------------------|---------------------------------------------|-------------------------------------------------------------|
| Pi `eth0` during deployment     | `192.168.68.67/22` | Temporary setup network                     | Verified; not the final compressor-network address          |
| Pi `wlan0`                      | TBD                | Management/plant Wi-Fi                      | Wi-Fi capability present; final association not configured  |
| Pi previous direct-link address | `169.254.23.56`    | Historical direct Ethernet setup            | Historical only; do not assume current                      |
| Compressor/controller 1         | `169.254.1.3`      | Previously verified STS Modbus TCP endpoint | Known address; reachability from the Pi is not yet verified |
| Compressor/controller 2         | TBD                | STS Modbus TCP                              | Requires confirmation                                       |
| Compressor/controller 3         | TBD                | STS Modbus TCP                              | Requires confirmation                                       |

The address `169.254.1.3` is the only compressor address currently recorded in
the project and deployment brief. `169.254.23.56` was a Raspberry Pi address,
not a compressor address.

## Service endpoints

| Service    | Endpoint                 | Purpose                           | Access policy                            |
|------------|--------------------------|-----------------------------------|------------------------------------------|
| Modbus TCP | Controller IP, TCP `502` | Read compressor registers         | SullairLink reads only; no Modbus writes |
| Dashboard  | Pi IP, TCP `8765`        | Browser dashboard and diagnostics | Binds to configured Pi interfaces        |
| SSH        | Pi IP, TCP `22`          | Administration and deployment     | Administrative access only               |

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
- Automatic startup: enabled
- Reboot validation: not performed

The controller address is separate from the Pi's own address. If the
controller address changes, update `SULLAIRLINK_COMPRESSOR_IP` in the service
environment file and restart the service.

## Validation checklist

Before declaring production communication healthy:

1. Record the final Pi `eth0` and `wlan0` addresses, masks, and gateways.
2. Record all three controller IP addresses and confirm whether they share a
   subnet or require routes.
3. Confirm a route from the Pi to each controller on the wired interface.
4. Test TCP port `502` for each controller.
5. Confirm actual Modbus read responses through SullairLink.
6. Confirm dashboard access from the intended Wi-Fi client network.
7. Confirm SQLite observations are increasing.
8. Keep the controllers unchanged and verify that no write function is used.

## Change control notes

- Do not bridge the management Wi-Fi and compressor network without an
  approved network design.
- Do not modify controller IP addresses or network settings as part of
  SullairLink deployment.
- If controllers are isolated from one another, use approved routing,
  additional network interfaces, or a managed switch/VLAN design.
