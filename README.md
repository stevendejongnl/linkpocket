# LinkPocket

A floating network tester that looks like a handheld device. A log terminal is attached at the right side.

![Autotest result with the log terminal](docs/screenshots/autotest.png)

![List of nearby Wi-Fi networks](docs/screenshots/wifi.png)

The screenshots show example data.

```bash
./linkpocket.py                 # test the wired and Wi-Fi ports
./linkpocket.py --iface wlp3s0  # test only this interface
python -m unittest              # run the parser tests
```

To add LinkPocket to your application menu, run `./install.sh`. The menu entry uses the full path to the command.
If you move this directory, run the script again.

Requirements: Python 3, PyQt6, iproute2, iputils, iperf3, iw, NetworkManager (nmcli). Root is not necessary.

| Key | Test |
|-----|------|
| 1 LINK | Speed, duplex, IP address, gateway, MAC. On Wi-Fi: SSID, signal, channel, rates |
| 2 PING | Pings to the gateway and to one more target |
| 3 SPEED | iperf3 upload and download, and new interface errors |
| 4 ERRORS | Interface error counters and link changes |
| 5 SCAN | Ping sweep of the local network (maximum one /24) |
| 6 AUTO | LINK, PING and SPEED, then PASS, CHECK or FAIL |
| 7 WIFI | Nearby networks with channel and signal |
| P PORT | Show the available ports and select one |
| S SETTINGS | iperf3 server, extra ping target, speed test time, ping count |
| Esc STOP | Stop the current test |
| C CLEAR | Empty the screen and the log view. The log file stays |

The SPEED test needs `iperf3 -s` on a different machine.

The log also records the port details and settings at the start of a test, the duration, and each counter at the end.
A Wi-Fi scan records the channel, signal and security of each network. An IP scan records the MAC address of each neighbour, also of hosts that did not answer the ping.

Dropped packets (`rx dropped`) do not cause a FAIL. Linux also counts frames that it ignores on purpose.

This tool cannot find the distance to a cable fault, and it cannot measure PoE or crosstalk.
These need hardware.

- Settings: `~/.config/linkpocket/config.json`
- Log: `~/.local/state/linkpocket/log.jsonl`

## License

AGPL-3.0-only. See `LICENSE`.
