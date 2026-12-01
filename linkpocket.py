#!/usr/bin/python
# SPDX-License-Identifier: AGPL-3.0-only
"""LinkPocket: a floating handheld-style network tester with a log terminal."""

import argparse
import html
import json
import os
import signal
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QProcess, QProcessEnvironment, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut, QTextCursor
from PyQt6.QtWidgets import (QApplication, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QSpinBox,
                             QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

import core

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "linkpocket/config.json"
LOG = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "linkpocket/log.jsonl"
DEFAULTS = {"iperf_server": "", "ping_target": "1.1.1.1", "speed_seconds": 10, "ping_count": 20}

COLORS = {"ok": "#5dff8f", "warn": "#ffd23f", "bad": "#ff5d5d", "dim": "#7b8c99", "": "#e8f1f5"}


def load_config() -> dict:
    try:
        return DEFAULTS | json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return dict(DEFAULTS)


class LogPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(560, 740)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(14)
        title = QLabel(f"● ● ●   log — {LOG}".replace(str(Path.home()), "~"))
        title.setStyleSheet("color:#7b8c99; font:11px monospace; padding-left:4px;")
        self.view = QPlainTextEdit(readOnly=True)
        self.view.setMaximumBlockCount(5000)
        self.view.setStyleSheet(
            "background:#05090a; color:#9fe8b0; border:0; font:11px 'JetBrains Mono', monospace;")
        layout.addWidget(title)
        layout.addWidget(self.view)
        self.port = None  # the selected port, recorded with each line in the file
        LOG.parent.mkdir(parents=True, exist_ok=True)

    def write(self, kind: str, text: str):
        stamp = time.strftime("%H:%M:%S")
        prefix = {"cmd": "$ ", "result": "» ", "detail": "· "}.get(kind, "")
        self.view.appendPlainText(f"{stamp}  {prefix}{text}")
        self.view.moveCursor(QTextCursor.MoveOperation.End)
        with LOG.open("a") as handle:
            record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": kind, "port": self.port,
                      "text": text}
            handle.write(json.dumps(record) + "\n")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#2b3a40"))
        painter.setBrush(QColor("#05090a"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)


class Tester(QWidget):
    def __init__(self, log: LogPanel, iface: str | None):
        super().__init__()
        self.setFixedSize(400, 740)
        self.log = log
        self.config = load_config()
        self.fixed = iface  # --iface: this is the only port
        self.iface = core.default_port(core.ports(self.available()))
        self.listed: list[dict] = []  # the ports that the PORT page shows
        self.process = None
        self.generation = 0  # increments on STOP, so that old callbacks do nothing
        self.rows: list[tuple[str, str, str]] = []
        self.title = "READY"
        self.verdicts: list[str] = []
        self.last_up = None
        self.baseline = core.counters(self.iface) if self.iface else {}
        self.started = None  # time and counters at the start of the current test
        self.log.port = self.iface
        self._build()
        self.timer = QTimer(self, interval=1000, timeout=self.refresh_status)
        self.timer.start()
        self.refresh_status()
        self.log.write("result", f"ready. port: {self.iface or 'none'}")
        self.log_details()
        self.show_rows("READY",[("Press a key", "", "dim"), ("1-5", "single test", "dim"),
                                 ("6", "autotest", "dim"), ("7", "Wi-Fi nearby", "dim"),
                                 ("PORT", "choose a port", "dim")])

    def available(self) -> list[str]:
        """Read the list each time: a dock or a dongle can come and go."""
        return [self.fixed] if self.fixed else core.wired_interfaces() + core.wireless_interfaces()

    # ---- layout ---------------------------------------------------------

    def _build(self):
        grid = QGridLayout(self)
        grid.setContentsMargins(34, 22, 34, 30)
        grid.setSpacing(10)

        brand = QLabel("LINK<span style='color:#ffd23f'>POCKET</span>")
        brand.setStyleSheet("color:#f4f4f4; font:900 20px sans-serif; letter-spacing:3px;")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(brand, 0, 0, 1, 6)
        power = QPushButton("⏻")
        power.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        power.setAutoDefault(False)
        power.setFixedSize(26, 26)
        power.setStyleSheet("background:#d9463e; color:#11161a; font:bold 14px; border:0;"
                            " border-radius:13px;")
        power.clicked.connect(QApplication.quit)
        grid.addWidget(power, 0, 4, 1, 2, Qt.AlignmentFlag.AlignRight)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=power.animateClick)

        bezel = QFrame()
        bezel.setObjectName("bezel")
        bezel.setStyleSheet("QFrame#bezel { background:#11161a; border-radius:8px; }")
        inside = QVBoxLayout(bezel)
        inside.setContentsMargins(6, 6, 6, 6)
        inside.setSpacing(0)
        self.status = QLabel()
        # 11 px: the same left edge as the screen text (document margin 8 + cell padding 3).
        self.status.setStyleSheet(
            "background:#17313f; color:#e8f1f5; font:11px monospace; padding:6px 11px;")
        self.screen = QTextBrowser()
        self.screen.setFrameShape(QFrame.Shape.NoFrame)
        self.screen.document().setDocumentMargin(8)
        self.screen.setStyleSheet(
            "QTextBrowser { background:#0a1a24; font:13px monospace; }"
            "QScrollBar:vertical { background:#0a1a24; width:6px; }"
            "QScrollBar::handle:vertical { background:#2f5266; border-radius:3px; min-height:30px; }"
            "QScrollBar::add-line, QScrollBar::sub-line { height:0; }"
            "QScrollBar::add-page, QScrollBar::sub-page { background:none; }")
        self.screen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        inside.addWidget(self.status)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.screen)
        self.pages.addWidget(self._settings_page())
        self.pages.addWidget(self._ports_page())
        inside.addWidget(self.pages)
        grid.addWidget(bezel, 1, 0, 1, 6)
        grid.setRowStretch(1, 1)
        # Six columns: a normal key uses two, an arrow key uses one.
        for column in range(6):
            grid.setColumnStretch(column, 1)

        keys = [("1 LINK", self.test_link), ("2 PING", self.test_ping), ("3 SPEED", self.test_speed),
                ("4 ERRORS", self.test_errors), ("5 SCAN", self.test_scan), ("6 AUTO", self.autotest),
                ("7 WIFI", self.test_wifi), ("PORT", self.show_ports), ("SETTINGS", self.show_settings),
                ("STOP", self.stop), ("CLEAR", self.clear), ("▲", lambda: self.scroll(-1)), ("▼", lambda: self.scroll(1))]
        shortcuts = ["1", "2", "3", "4", "5", "6", "7", "P", "S", "Esc", "C", "Up", "Down"]
        for number, ((text, action), shortcut) in enumerate(zip(keys, shortcuts)):
            button = QPushButton(text)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAutoDefault(False)
            face = {"6 AUTO": "#ffd23f", "STOP": "#d9463e"}.get(text, "#cfd6da")
            button.setStyleSheet(
                f"QPushButton {{ background:{face}; color:#11161a; font:bold 13px sans-serif;"
                " border:0; border-bottom:4px solid #4a5258; border-radius:9px; }"
                "QPushButton:pressed { border-bottom-width:1px; margin-top:3px; }")
            button.setFixedHeight(42)
            button.clicked.connect(action)
            if text in ("▲", "▼"):
                grid.addWidget(button, 5, 4 if text == "▲" else 5)
            else:
                grid.addWidget(button, 2 + number // 3, number % 3 * 2, 1, 2)
            # WindowShortcut context: the key also works when the log has the focus.
            QShortcut(QKeySequence(shortcut), self, activated=button.animateClick)

    def _settings_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("settings")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        page.setStyleSheet(
            "QWidget#settings { background:#0a1a24; }"
            "QLabel { color:#7b8c99; font:12px monospace; }"
            "QLabel#heading { color:#ffd23f; font:bold 13px monospace; }"
            "QLineEdit, QSpinBox { background:#17313f; color:#e8f1f5; font:13px monospace;"
            " border:1px solid #2f5266; border-radius:4px; padding:5px; }"
            "QLineEdit:focus, QSpinBox:focus { border-color:#ffd23f; }"
            "QPushButton { background:#cfd6da; color:#11161a; font:bold 12px sans-serif;"
            " border:0; border-radius:6px; padding:8px; }"
            "QPushButton#save { background:#ffd23f; }")
        form = QGridLayout(page)
        form.setContentsMargins(11, 11, 11, 11)
        form.setSpacing(6)
        heading = QLabel("SETTINGS", objectName="heading")
        form.addWidget(heading, 0, 0, 1, 2)
        self.fields = {
            "iperf_server": QLineEdit(placeholderText="host or IP"),
            "ping_target": QLineEdit(placeholderText="host or IP"),
            "speed_seconds": QSpinBox(minimum=1, maximum=600, suffix=" s"),
            "ping_count": QSpinBox(minimum=1, maximum=1000, suffix=" pings"),
        }
        labels = ("iperf3 server", "Extra ping target", "Speed test time", "Ping count")
        for row, (label, field) in enumerate(zip(labels, self.fields.values())):
            if isinstance(field, QSpinBox):  # type a value, or use the mouse wheel
                field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            form.addWidget(QLabel(label), 1 + row * 2, 0, 1, 2)
            form.addWidget(field, 2 + row * 2, 0, 1, 2)
        hint = QLabel("The speed test needs 'iperf3 -s' on the server.")
        hint.setWordWrap(True)
        form.addWidget(hint, 9, 0, 1, 2)
        form.setRowStretch(10, 1)
        cancel = QPushButton("CANCEL", autoDefault=False)
        cancel.clicked.connect(self.close_settings)
        save = QPushButton("SAVE", autoDefault=False, objectName="save")
        save.clicked.connect(self.save_settings)
        form.addWidget(cancel, 11, 0)
        form.addWidget(save, 11, 1)
        return page

    def _ports_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("ports")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        page.setStyleSheet(
            "QWidget#ports { background:#0a1a24; }"
            "QLabel { color:#ffd23f; font:bold 13px monospace; }"
            "QPushButton { background:#17313f; color:#e8f1f5; font:12px monospace; text-align:left;"
            " border:1px solid #2f5266; border-radius:6px; padding:8px; }"
            "QPushButton:checked { border:2px solid #ffd23f; }")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.setSpacing(6)
        layout.addWidget(QLabel("SELECT PORT"))
        self.port_buttons = QVBoxLayout()
        self.port_buttons.setSpacing(6)
        layout.addLayout(self.port_buttons)
        layout.addStretch()
        return page

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        area = QRectF(self.rect())
        painter.setBrush(QColor("#f2b705"))  # rubber bumper
        painter.drawRoundedRect(area, 46, 46)
        painter.setBrush(QColor("#262d33"))  # body
        painter.drawRoundedRect(area.adjusted(14, 10, -14, -14), 32, 32)
        painter.setBrush(QColor("#11161a"))  # grip ridges
        for y in range(260, 480, 18):
            painter.drawRoundedRect(QRectF(3, y, 7, 9), 3, 3)
            painter.drawRoundedRect(QRectF(self.width() - 10, y, 7, 9), 3, 3)

    # ---- screen ---------------------------------------------------------

    def refresh_status(self):
        names = self.available()
        if not self.fixed and self.iface not in names:
            if self.iface:
                self.log.write("result", f"{self.iface}: port removed")
            if new := core.default_port(core.ports(names)):
                self.select(new)
                return
            self.stop()
            self.iface = self.log.port = None
        if self.pages.currentIndex() == 2:
            self.list_ports()
        if not self.iface:
            self.status.setText("NO NETWORK PORT FOUND")
            return
        info = core.link_info(self.iface)
        led = COLORS["ok"] if info["up"] else COLORS["bad"]
        speed = f"{info['speed']}M" if info["up"] and info["speed"] else ""
        if info["up"] and core.is_wireless(self.iface):
            wifi = core.wifi_info(self.iface)
            speed = f"{wifi['signal']} dBm" if wifi else ""
        state = "LINK" if info["up"] else "NO LINK"
        busy = "  ⏳" if self.process else ""
        self.status.setText(f"<span style='color:{led}'>●</span> {self.iface}  {state} {speed}{busy}")
        if self.last_up is not None and info["up"] != self.last_up:
            self.log.write("result", f"{self.iface}: link {'UP ' + speed if info['up'] else 'DOWN'}")
            self.log_details()
        self.last_up = info["up"]

    def show_rows(self, title: str, rows=None):
        self.close_settings()
        self.title, self.rows = title, list(rows or [])
        self.render_screen()

    def add_row(self, label: str, value: str, state: str = ""):
        self.rows.append((label, value, state))
        self.render_screen()
        self.log.write("result", f"{label}: {value}")
        if state in ("ok", "warn", "bad"):
            self.verdicts.append(state)

    def render_screen(self):
        body = "".join(
            f"<tr><td style='color:{COLORS['dim']}'>{html.escape(label)}</td>"
            f"<td align='right' style='color:{COLORS[state]}'>{html.escape(value)}</td></tr>"
            for label, value, state in self.rows)
        self.screen.setHtml(
            "<table width='100%' cellpadding='3' cellspacing='0'>"
            f"<tr><td colspan='2' style='color:#ffd23f'><b>{html.escape(self.title)}</b></td></tr>"
            f"{body}</table>")
        bar = self.screen.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear(self):
        """Stop the current test and empty the screen and the log view. The log file stays."""
        self.stop()
        self.show_rows("READY")
        self.log.view.clear()

    def scroll(self, direction: int):
        bar = self.screen.verticalScrollBar()
        bar.setValue(bar.value() + direction * 80)

    # ---- log ------------------------------------------------------------

    def log_details(self):
        if self.iface and (core.SYS_NET / self.iface).exists():
            for line in core.details(self.iface):
                self.log.write("detail", line)

    def snapshot(self) -> dict:
        return core.counters(self.iface) | core.traffic(self.iface)

    def finish(self):
        """Log the duration of the test and each counter, with the increase during the test."""
        if not self.started:
            return
        (start, before), self.started = self.started, None
        self.log.write("detail", f"duration: {time.monotonic() - start:.1f} s")
        if not (core.SYS_NET / self.iface).exists():
            return
        for name, value in self.snapshot().items():
            self.log.write("detail", f"{name}: {value} ({value - before.get(name, 0):+d})")

    # ---- processes ------------------------------------------------------

    def run(self, argv: list[str], done, stdin: str | None = None, echo: bool = True):
        """Start a command. Call done(output) after it stops, unless STOP was pressed."""
        generation = self.generation
        process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("LC_ALL", "C")
        process.setProcessEnvironment(environment)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        output: list[str] = []

        def read():
            chunk = bytes(process.readAll()).decode(errors="replace")
            output.append(chunk)
            if echo:
                for line in chunk.splitlines():
                    self.log.write("output", line)

        def finish(*_):
            read()
            process.deleteLater()
            if generation == self.generation:
                self.process = None
                done("".join(output))

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                self.log.write("output", f"cannot start {argv[0]}")
                finish()

        process.readyRead.connect(read)
        process.finished.connect(finish)
        process.errorOccurred.connect(failed)
        self.process = process
        self.log.write("cmd", " ".join(argv))
        process.start(argv[0], argv[1:])
        if stdin is not None:
            process.write(stdin.encode())
        process.closeWriteChannel()

    def stop(self):
        self.close_settings()
        self.generation += 1
        if self.process:
            self.process.kill()
            self.process = None
            self.add_row("STOPPED", "", "dim")
        self.finish()

    def begin(self, title: str) -> dict | None:
        """Stop the current test, clear the screen, and return link data if the link is up."""
        self.stop()
        self.verdicts = []
        self.show_rows(title)
        self.log.write("result", f"=== {title} on {self.iface} ===")
        if not self.iface:
            self.add_row("Port", "none found", "bad")
            return None
        self.log_details()
        self.log.write("detail", "settings: " + ", ".join(f"{k}={v}" for k, v in self.config.items()))
        info = core.link_info(self.iface)
        if not info["up"]:
            self.add_row("Link", "NO LINK", "bad")
            hint = "Wi-Fi connection" if core.is_wireless(self.iface) else "cable and far end"
            self.add_row("Check", hint, "dim")
            return None
        self.started = (time.monotonic(), self.snapshot())
        return info

    # ---- tests ----------------------------------------------------------

    def wifi_rows(self):
        wifi = core.wifi_info(self.iface)
        if not wifi:
            self.add_row("Wi-Fi", "not connected", "bad")
            return
        self.add_row("SSID", wifi["ssid"])
        self.add_row("AP", wifi["bssid"] or "?", "dim")
        if (level := wifi["signal"]) is not None:
            state = "ok" if level >= -60 else "warn" if level >= -70 else "bad"
            self.add_row("Signal", f"{level} dBm", state)
        if freq := wifi["freq"]:
            self.add_row("Channel", f"{core.channel(freq) or '?'} ({freq} MHz)")
        for label, key in (("Rate down", "rx_rate"), ("Rate up", "tx_rate")):
            if wifi[key]:
                self.add_row(label, f"{wifi[key]} Mb/s")

    def link_rows(self, info: dict):
        speed = info["speed"]
        if core.is_wireless(self.iface):
            self.wifi_rows()
        elif speed:
            self.add_row("Speed", f"{speed} Mb/s", "ok" if speed >= 1000 else "warn")
            self.add_row("Duplex", info["duplex"], "ok" if info["duplex"] == "full" else "warn")
        else:
            self.add_row("Speed", "not reported", "dim")
        self.add_row("IP", info["ip"] or "no address", "" if info["ip"] else "bad")
        self.add_row("Gateway", info["gateway"] or "none", "" if info["gateway"] else "warn")
        self.add_row("MAC", info["mac"], "dim")

    def ping_steps(self, info: dict, then):
        targets = [t for t in (info["gateway"], self.config["ping_target"])
                   if t and not t.startswith("-")]

        def step(remaining):
            if not remaining:
                then()
                return
            target = remaining[0]

            def done(text):
                result = core.parse_ping(text)
                if result is None or result["avg"] is None:
                    self.add_row(target, "no reply", "bad")
                else:
                    state = "ok" if result["loss"] == 0 else "bad"
                    self.add_row(target, f"{result['avg']:.1f} ms", state)
                    self.add_row("  loss / max", f"{result['loss']:g}% / {result['max']:.1f} ms",
                                 "" if state == "ok" else "bad")
                step(remaining[1:])

            self.run(["ping", "-I", self.iface, "-c", str(int(self.config["ping_count"])), "-i", "0.2", "-W", "1", target], done)

        if not targets:
            self.add_row("Ping", "no target", "warn")
        step(targets)

    def speed_steps(self, then):
        server = self.config["iperf_server"]
        if not server or server.startswith("-"):
            self.add_row("Speed test", "skipped", "dim")
            self.add_row("Set server", "press SETTINGS", "dim")
            then()
            return
        link = core.link_info(self.iface)["speed"]
        before = core.counters(self.iface)
        retries = core.tx_retries(self.iface) if core.is_wireless(self.iface) else None

        def step(remaining):
            if not remaining:
                self.new_error_rows("New errors", before)
                if retries is not None:
                    self.add_row("Radio retries", str(core.tx_retries(self.iface) - retries))
                then()
                return
            label, extra = remaining[0]

            def done(text):
                result = core.parse_iperf(text)
                if result is None:
                    self.add_row(label, "failed, see log", "bad")
                else:
                    slow = link and result["mbits"] < 0.8 * link
                    self.add_row(label, f"{result['mbits']:.0f} Mb/s", "warn" if slow else "ok")
                    if result["retries"] is not None:
                        self.add_row("  retransmits", str(result["retries"]))
                step(remaining[1:])

            self.run(["iperf3", "-c", server, "--bind-dev", self.iface, "-f", "m", "--forceflush",
                      "--connect-timeout", "3000", "-t", str(int(self.config["speed_seconds"])),
                      *extra], done)

        step([("Upload", []), ("Download", ["-R"])])

    def new_error_rows(self, label: str, before: dict):
        faults, dropped = core.counter_increase(before, core.counters(self.iface))
        total = sum(faults.values())
        self.add_row(label, str(total), "bad" if total else "ok")
        for name, new in faults.items():
            self.add_row("  " + name.replace("_", " "), f"+{new}", "bad")
        if dropped:
            self.add_row("  rx dropped", f"+{dropped}  (ignored)", "dim")

    def error_rows(self):
        now = core.counters(self.iface)
        for name, value in now.items():
            new = value - self.baseline.get(name, 0)
            state = "dim" if name == "rx_dropped" else "ok" if new == 0 else "bad"
            self.add_row(name.replace("_", " "), f"{value}  (+{new})", state)
        if core.is_wireless(self.iface):
            self.add_row("tx retries", f"{core.tx_retries(self.iface)}  (normal)", "dim")
        self.add_row("(+n)", "since start/PORT", "dim")

    def done(self):
        self.add_row("Done", "", "dim")
        self.finish()

    def test_link(self):
        if info := self.begin("LINK"):
            self.link_rows(info)
            self.finish()

    def test_ping(self):
        if info := self.begin("PING"):
            self.ping_steps(info, self.done)

    def test_speed(self):
        if self.begin("THROUGHPUT"):
            self.speed_steps(self.done)

    def test_errors(self):
        self.stop()
        self.show_rows("ERROR COUNTERS")
        if self.iface:
            self.error_rows()

    def test_scan(self):
        info = self.begin("IP SCAN")
        if not info:
            return
        if not info["ip"]:
            self.add_row("Scan", "no IP address", "bad")
            self.finish()
            return
        hosts = core.scan_hosts(info["ip"])
        iface = self.iface
        self.add_row("Pinging", f"{len(hosts)} addresses", "dim")

        def done(text):
            found = sorted(text.split(), key=lambda a: tuple(map(int, a.split("."))))
            for address in found:
                self.add_row(address, "up")
            self.add_row("Hosts found", str(len(found)), "ok" if found else "warn")
            for line in core.neighbours(iface):
                self.log.write("detail", line)
            self.finish()

        # $0 is the interface name. The shell does not parse it as code.
        self.run(["xargs", "-P", "64", "-n", "1", "sh", "-c",
                  'ping -I "$0" -c 1 -W 1 "$1" >/dev/null 2>&1 && echo "$1"; true', iface],
                 done, stdin="\n".join(hosts), echo=False)

    def test_wifi(self):
        self.stop()
        self.show_rows("WI-FI NEARBY")
        radios = [i for i in [self.iface, *core.wireless_interfaces()] if i and core.is_wireless(i)]
        if not radios:
            self.add_row("Wi-Fi", "no adapter", "bad")
            return
        self.log.write("result", f"=== WI-FI NEARBY on {radios[0]} ===")
        self.add_row("Scanning", radios[0], "dim")

        def done(text):
            networks = core.parse_wifi_list(text)
            self.show_rows("WI-FI NEARBY")
            if not networks:
                self.add_row("No networks", "see log", "warn")
                for line in text.splitlines():
                    self.log.write("output", line)
                return
            # The summary comes first, so that it is visible without scrolling.
            self.add_row("Networks", str(len(networks)), "dim")
            if own := next((n for n in networks if n["in_use"]), None):
                others = sum(n["freq"] == own["freq"] for n in networks) - 1
                self.add_row(f"Also on ch{own['channel']}", str(others), "dim")
            for net in networks:
                mark = "▶ " if net["in_use"] else ""
                self.add_row(mark + net["ssid"][:20], f"ch{net['channel']}  {net['signal']}%",
                             "ok" if net["in_use"] else "")
                used = ", connected" if net["in_use"] else ""
                self.log.write("detail", f"{net['ssid']}: channel {net['channel']}, {net['freq']} MHz, "
                                         f"signal {net['signal']}%, {net['security']}{used}")
            self.screen.verticalScrollBar().setValue(0)

        self.run(["nmcli", "-t", "-f", "IN-USE,SSID,CHAN,FREQ,SIGNAL,SECURITY", "device", "wifi",
                  "list", "ifname", radios[0], "--rescan", "yes"], done, echo=False)

    def autotest(self):
        info = self.begin("AUTOTEST")
        if not info:
            self.add_row("RESULT", "FAIL", "bad")
            return
        start = core.counters(self.iface)

        def verdict():
            self.new_error_rows("Errors in test", start)
            if "bad" in self.verdicts:
                self.add_row("RESULT", "FAIL", "bad")
            elif "warn" in self.verdicts:
                self.add_row("RESULT", "CHECK", "warn")
            else:
                self.add_row("RESULT", "PASS", "ok")
            self.finish()

        self.link_rows(info)
        self.ping_steps(info, lambda: self.speed_steps(verdict))

    def show_ports(self):
        """Show the list of ports. Press PORT again to close it."""
        if self.pages.currentIndex() == 2:
            self.close_settings()
            return
        self.listed = []
        self.pages.setCurrentIndex(2)
        self.list_ports()

    def list_ports(self):
        ports = core.ports(self.available())
        if ports == self.listed:
            return
        self.listed = ports
        while item := self.port_buttons.takeAt(0):
            item.widget().hide()
            item.widget().deleteLater()
        for port in ports:
            if not port["up"]:
                state = "no link"
            else:
                speed = f"{port['speed']}M" if port["speed"] else "link"
                state = f"{speed} · {port['ip'] or 'no address'}"
            button = QPushButton(f"{port['name']}\n{port['kind']} · {state}", autoDefault=False)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCheckable(True)
            button.setChecked(port["name"] == self.iface)
            button.clicked.connect(lambda _, name=port["name"]: self.select(name))
            self.port_buttons.addWidget(button)
        if not ports:
            self.port_buttons.addWidget(QLabel("none found"))

    def select(self, name: str):
        self.stop()
        self.iface = self.log.port = name
        self.baseline = core.counters(self.iface)
        self.last_up = None
        self.refresh_status()
        self.show_rows("PORT", [("Selected", self.iface, "")])
        self.log.write("result", f"port: {self.iface}")
        self.log_details()

    # ---- settings -------------------------------------------------------

    def show_settings(self):
        for key, field in self.fields.items():
            if isinstance(field, QSpinBox):
                field.setValue(int(self.config[key]))
            else:
                field.setText(self.config[key])
        self.pages.setCurrentIndex(1)
        self.fields["iperf_server"].setFocus()

    def close_settings(self):
        self.pages.setCurrentIndex(0)
        self.setFocus()

    def save_settings(self):
        for key, field in self.fields.items():
            self.config[key] = field.value() if isinstance(field, QSpinBox) else field.text().strip()
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(self.config, indent=2) + "\n")
        self.log.write("result", f"saved {CONFIG}")
        self.close_settings()


class Window(QDialog):
    """One frameless window for the tester and the log. dwm floats dialog windows."""

    def __init__(self, iface: str | None):
        super().__init__()
        self.setWindowTitle("LinkPocket")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        log = LogPanel()
        layout.addWidget(Tester(log, iface))
        layout.addWidget(log)
        self.setFixedSize(layout.sizeHint())
        self._grab = None

    def mousePressEvent(self, event):
        self._grab = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            self.move(event.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, event):
        self._grab = None

    def keyPressEvent(self, event):
        # Esc stops a test. It must not close the window, which is the QDialog default.
        if event.key() != Qt.Key.Key_Escape:
            super().keyPressEvent(event)


def main():
    parser = argparse.ArgumentParser(description="Handheld-style network tester.")
    parser.add_argument("--iface", help="test only this interface")
    args = parser.parse_args()
    if args.iface and not (core.SYS_NET / args.iface).exists():
        parser.error(f"interface {args.iface} does not exist")

    app = QApplication(sys.argv[:1])
    app.setApplicationName("linkpocket")
    app.setFont(QFont("sans-serif"))
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    window = Window(args.iface)
    area = QApplication.primaryScreen().availableGeometry()
    left = area.x() + (area.width() - window.width()) // 2
    top = area.y() + (area.height() - window.height()) // 2
    window.show()
    # Move after the window manager mapped the window. Otherwise it overrides the position.
    QTimer.singleShot(150, lambda: window.move(max(left, area.x()), max(top, area.y())))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
