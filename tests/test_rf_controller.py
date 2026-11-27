"""Unit tests for rf_controller and icon_gen."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from icon_gen import write_ico
from rf_controller import GateCommand, GateController, GateState, RFConfig, RFTransmitter


class _FakeSerial:
    def __init__(self, port: str, baudrate: int, timeout: float = 1.0):
        self.port = port
        self.baudrate = baudrate
        self.written: list[bytes] = []
        self.flushed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        self.flushed = True

    def readline(self) -> bytes:
        return b"OK:0xA7F3C21\n"


class _FakeHTTPResponse:
    def __init__(self, status: int = 200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class RFControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmpdir.name) / "config.json"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_fixed_and_rolling_payloads(self) -> None:
        tx = RFTransmitter()
        cfg = RFConfig(device_code="a7f3c2", protocol="HT6P20B (Código Fixo)")
        self.assertEqual(tx.build_payload(cfg, GateCommand.OPEN), "0xA7F3C21")
        self.assertEqual(tx.build_payload(cfg, GateCommand.CLOSE), "0xA7F3C22")

        cfg.protocol = "HCS301 (Rolling Code)"
        cfg.rolling_counter = 5
        res1 = tx.transmit(cfg, GateCommand.PULSE)
        res2 = tx.transmit(cfg, GateCommand.PULSE)
        self.assertTrue(res1.success)
        self.assertNotEqual(res1.payload_hex, res2.payload_hex)
        self.assertEqual(cfg.rolling_counter, 7)

    def test_gate_state_machine_and_pulse_cycle(self) -> None:
        ctrl = GateController(config_path=self.cfg_path)
        ctrl.config.travel_time_sec = 4.0

        self.assertEqual(ctrl.state, GateState.CLOSED)
        ctrl.send_command(GateCommand.PULSE)
        self.assertEqual(ctrl.state, GateState.OPENING)

        ctrl.tick(2.0)
        self.assertAlmostEqual(ctrl.position, 0.5, places=3)

        # Pulse while moving stops gate
        ctrl.send_command(GateCommand.PULSE)
        self.assertEqual(ctrl.state, GateState.STOPPED)

        # Next pulse reverses direction (closing)
        ctrl.send_command(GateCommand.PULSE)
        self.assertEqual(ctrl.state, GateState.CLOSING)

        ctrl.tick(3.0)
        self.assertEqual(ctrl.position, 0.0)
        self.assertEqual(ctrl.state, GateState.CLOSED)

    def test_open_and_close_commands(self) -> None:
        ctrl = GateController(config_path=self.cfg_path)
        ctrl.config.travel_time_sec = 2.0
        ctrl.send_command(GateCommand.OPEN)
        ctrl.tick(2.5)
        self.assertEqual(ctrl.state, GateState.OPEN)
        self.assertEqual(ctrl.position, 1.0)

        ctrl.send_command(GateCommand.CLOSE)
        self.assertEqual(ctrl.state, GateState.CLOSING)
        ctrl.tick(2.5)
        self.assertEqual(ctrl.state, GateState.CLOSED)
        self.assertEqual(ctrl.position, 0.0)

    def test_serial_and_http_transmitters(self) -> None:
        created_serials: list[_FakeSerial] = []

        def open_serial(port, baud, timeout=1.0):
            s = _FakeSerial(port, baud, timeout)
            created_serials.append(s)
            return s

        tx = RFTransmitter(serial_opener=open_serial, http_opener=lambda req, timeout=2.5: _FakeHTTPResponse(200))
        cfg = RFConfig(tx_mode="serial", serial_port="COM7", baud_rate=115200)
        res = tx.transmit(cfg, GateCommand.OPEN)
        self.assertTrue(res.success)
        self.assertIn("COM7 OK", res.detail)
        self.assertIn(b"TX;FREQ=433.92;", created_serials[0].written[0])

        cfg.tx_mode = "http"
        res_http = tx.transmit(cfg, GateCommand.CLOSE)
        self.assertTrue(res_http.success)
        self.assertIn("HTTP 200", res_http.detail)

    def test_shelly_gen3_transmitter(self) -> None:
        captured_urls: list[tuple[str, str]] = []

        def fake_http(req, timeout=2.5):
            captured_urls.append((req.full_url, req.get_method()))
            return _FakeHTTPResponse(200)

        tx = RFTransmitter(http_opener=fake_http)
        cfg = RFConfig(tx_mode="shelly", shelly_host="http://192.168.1.77/")
        res = tx.transmit(cfg, GateCommand.PULSE)
        self.assertTrue(res.success)
        self.assertEqual(captured_urls[0], ("http://192.168.1.77/rpc/Switch.Set?id=0&on=true", "GET"))
        self.assertIn("Shelly 1 Gen3", res.detail)

    def test_config_persistence_and_icon_generation(self) -> None:
        ctrl = GateController(config_path=self.cfg_path)
        ctrl.config.frequency_mhz = "315.00"
        ctrl.send_command(GateCommand.OPEN)

        reloaded = GateController(config_path=self.cfg_path)
        self.assertEqual(reloaded.config.frequency_mhz, "315.00")
        self.assertEqual(len(reloaded.history), 1)
        self.assertEqual(reloaded.history[0].command, "ABRIR")

        ico = Path(self.tmpdir.name) / "app.ico"
        write_ico(ico, sizes=(16, 32))
        self.assertTrue(ico.exists())
        self.assertGreater(ico.stat().st_size, 200)


if __name__ == "__main__":
    unittest.main()
