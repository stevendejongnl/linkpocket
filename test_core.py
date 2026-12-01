# SPDX-License-Identifier: AGPL-3.0-only
import unittest

import core


class ParseTests(unittest.TestCase):
    def test_ping(self):
        text = ("20 packets transmitted, 19 received, 5% packet loss, time 3805ms\n"
                "rtt min/avg/max/mdev = 0.301/0.452/0.901/0.120 ms\n")
        self.assertEqual(core.parse_ping(text),
                         {"loss": 5.0, "avg": 0.452, "max": 0.901, "jitter": 0.12})

    def test_ping_total_loss(self):
        result = core.parse_ping("3 packets transmitted, 0 received, 100% packet loss, time 2s\n")
        self.assertEqual((result["loss"], result["avg"]), (100.0, None))

    def test_iperf(self):
        text = ("[  5]   0.00-10.00  sec  1.10 GBytes   942 Mbits/sec    7             sender\n"
                "[  5]   0.00-10.04  sec  1.09 GBytes   936 Mbits/sec                  receiver\n")
        self.assertEqual(core.parse_iperf(text), {"mbits": 936.0, "retries": 7})

    def test_iperf_failure(self):
        self.assertIsNone(core.parse_iperf("iperf3: error - unable to connect to server\n"))

    def test_wifi_link(self):
        text = ("Connected to aa:bb:cc:dd:ee:ff (on wlan0)\n\tSSID: Home Net\n\tfreq: 5500.0\n"
                "\tsignal: -38 dBm\n\trx bitrate: 1200.9 MBit/s 80MHz\n"
                "\ttx bitrate: 866.7 MBit/s\n")
        result = core.parse_wifi_link(text)
        self.assertEqual((result["ssid"], result["freq"], result["signal"], result["tx_rate"]),
                         ("Home Net", 5500, -38, "866.7"))
        self.assertIsNone(core.parse_wifi_link("Not connected.\n"))

    def test_wifi_list(self):
        text = " :Weak:1:2412 MHz:40:WPA2\n*:My\\:Net:100:5500 MHz:83:\n"
        networks = core.parse_wifi_list(text)
        self.assertEqual([n["ssid"] for n in networks], ["My:Net", "Weak"])
        self.assertEqual((networks[0]["in_use"], networks[0]["security"]), (True, "open"))

    def test_channel(self):
        self.assertEqual([core.channel(f) for f in (2412, 5500, 5955, 2484)], [1, 100, 1, 14])

    def test_dropped_packets_are_not_a_fault(self):
        before = {"rx_errors": 1, "rx_dropped": 100, "link_changes": 2}
        self.assertEqual(core.counter_increase(before, before | {"rx_dropped": 124}), ({}, 24))
        self.assertEqual(core.counter_increase(before, before | {"rx_errors": 4}), ({"rx_errors": 3}, 0))

    def test_default_port_prefers_link_and_gateway(self):
        def port(name, up, gateway=None):
            return {"name": name, "up": up, "gateway": gateway}

        ports = [port("built-in", False), port("no-route", True), port("dock", True, "10.0.0.1")]
        self.assertEqual(core.default_port(ports), "dock")
        self.assertEqual(core.default_port(ports[:2]), "no-route")
        self.assertEqual(core.default_port([port("a", False), port("b", False)]), "a")
        self.assertIsNone(core.default_port([]))

    def test_scan_hosts_limits_to_slash_24(self):
        hosts = core.scan_hosts("10.1.2.3/16")
        self.assertEqual((len(hosts), hosts[0]), (253, "10.1.2.1"))
        self.assertNotIn("10.1.2.3", hosts)


if __name__ == "__main__":
    unittest.main()
