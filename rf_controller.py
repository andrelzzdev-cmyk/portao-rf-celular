"""Core RF gate controller, protocol encoder, and hardware bridge."""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional


class GateState(str, Enum):
    """Operational states for the motorized RF gate."""

    CLOSED = "FECHADO"
    OPENING = "ABRINDO..."
    OPEN = "ABERTO"
    CLOSING = "FECHANDO..."
    STOPPED = "PARADO"


class GateCommand(str, Enum):
    """RF remote commands supported by the gate controller."""

    OPEN = "ABRIR"
    CLOSE = "FECHAR"
    STOP = "PARAR"
    PULSE = "PULSO"


COMMAND_NIBBLES = {
    GateCommand.OPEN: 0x1,
    GateCommand.CLOSE: 0x2,
    GateCommand.STOP: 0x4,
    GateCommand.PULSE: 0x8,
}

FREQUENCIES_MHZ = ["433.92", "299.00", "315.00", "868.35"]
PROTOCOLS = ["HT6P20B (Código Fixo)", "HCS301 (Rolling Code)"]
TX_MODES = ["simulation", "shelly", "serial", "http"]

ARDUINO_RF_BRIDGE_SKETCH = """// Ponte USB Serial -> Transmissor RF 433MHz (Arduino / ESP32 + FS1000A)
// Biblioteca recomendada: rc-switch (https://github.com/sui77/rc-switch)
#include <RCSwitch.h>

RCSwitch mySwitch = RCSwitch();
const int RF_TX_PIN = 10; // GPIO 10 (Arduino) ou GPIO 4 (ESP32)

void setup() {
  Serial.begin(115200);
  mySwitch.enableTransmit(RF_TX_PIN);
  mySwitch.setPulseLength(320);
  mySwitch.setRepeatTransmit(8);
  Serial.println("READY:RF_GATE_BRIDGE");
}

void loop() {
  if (Serial.available()) {
    String line = Serial.readStringUntil('\\n');
    line.trim();
    // Formato recebido: TX;FREQ=433.92;PROTO=HT6P20B;CMD=ABRIR;CODE=0xA7F3C21
    if (line.startsWith("TX;")) {
      int codeIdx = line.indexOf("CODE=");
      if (codeIdx >= 0) {
        String hexStr = line.substring(codeIdx + 5);
        unsigned long code = strtoul(hexStr.c_str(), NULL, 16);
        mySwitch.send(code, 28);
        Serial.println("OK:" + hexStr);
        return;
      }
      Serial.println("ERR:NO_CODE");
    }
  }
}
"""


def default_config_path() -> Path:
    """Return the default persistent config file path."""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RFGatePhone"
    return base / "config.json"


@dataclass
class RFConfig:
    """User-configurable RF and hardware bridge settings."""

    frequency_mhz: str = "433.92"
    protocol: str = "HT6P20B (Código Fixo)"
    device_code: str = "A7F3C2"
    rolling_counter: int = 1
    tx_mode: str = "simulation"
    shelly_host: str = "192.168.1.50"
    serial_port: str = "COM3"
    baud_rate: int = 115200
    http_endpoint: str = "http://192.168.1.50/cm?cmnd=RfSend"
    sound_enabled: bool = True
    travel_time_sec: float = 5.0

    def normalized_device_code(self) -> str:
        """Sanitize device_code into an uppercase 6-hex-char string."""
        cleaned = "".join(c for c in self.device_code.upper() if c in "0123456789ABCDEF")
        if not cleaned:
            cleaned = "A7F3C2"
        return cleaned[:6].zfill(6)


@dataclass
class TransmissionRecord:
    """Single RF transmission event stored in history."""

    timestamp: str
    command: str
    frequency_mhz: str
    protocol: str
    payload_hex: str
    mode: str
    success: bool
    detail: str


@dataclass
class TransmitResult:
    """Result of an RF transmission attempt."""

    success: bool
    payload_hex: str
    detail: str
    mode: str


def list_serial_ports() -> List[str]:
    """Return available COM/serial ports on this machine."""
    try:
        from serial.tools import list_ports

        ports = [port.device for port in list_ports.comports()]
        return ports if ports else ["COM3"]
    except Exception:
        return ["COM3"]


class RFTransmitter:
    """Builds RF payloads and transmits via simulation, Serial USB, or HTTP bridge."""

    def __init__(self, serial_opener: Optional[Callable] = None, http_opener: Optional[Callable] = None):
        self._serial_opener = serial_opener
        self._http_opener = http_opener

    def build_payload(self, config: RFConfig, command: GateCommand) -> str:
        """Encode a 28-bit or 32-bit RF hex payload based on protocol and command."""
        base_hex = config.normalized_device_code()
        base_val = int(base_hex, 16)
        nibble = COMMAND_NIBBLES[command]

        if "Rolling" in config.protocol:
            counter = config.rolling_counter & 0xFF
            # Mix device code, rolling counter, and command nibble (KeeLoq-inspired format)
            mixed = ((base_val ^ (counter * 0x9E37)) & 0xFFFFFF)
            frame = (mixed << 8) | ((counter & 0x0F) << 4) | nibble
            return f"0x{frame:08X}"

        # HT6P20B-inspired 28-bit frame: 24-bit ID + 4-bit button/command
        frame = (base_val << 4) | nibble
        return f"0x{frame:07X}"

    def transmit(self, config: RFConfig, command: GateCommand) -> TransmitResult:
        """Send an RF command using the configured transmission mode."""
        payload_hex = self.build_payload(config, command)
        if "Rolling" in config.protocol:
            config.rolling_counter = (config.rolling_counter + 1) % 65536

        mode = config.tx_mode
        if mode == "simulation":
            return TransmitResult(
                success=True,
                payload_hex=payload_hex,
                detail=f"Sinal RF {config.frequency_mhz} MHz simulado ({payload_hex})",
                mode="simulation",
            )

        if mode == "shelly":
            return self._send_shelly(config, payload_hex)

        if mode == "serial":
            return self._send_serial(config, command, payload_hex)

        if mode == "http":
            return self._send_http(config, command, payload_hex)

        return TransmitResult(
            success=False,
            payload_hex=payload_hex,
            detail=f"Modo desconhecido: {mode}",
            mode=mode,
        )

    def _send_serial(self, config: RFConfig, command: GateCommand, payload_hex: str) -> TransmitResult:
        proto_short = "HCS301" if "Rolling" in config.protocol else "HT6P20B"
        wire_msg = (
            f"TX;FREQ={config.frequency_mhz};PROTO={proto_short};"
            f"CMD={command.value};CODE={payload_hex}\n"
        ).encode("utf-8")

        try:
            if self._serial_opener is not None:
                ser = self._serial_opener(config.serial_port, config.baud_rate, timeout=1.0)
            else:
                import serial

                ser = serial.Serial(config.serial_port, config.baud_rate, timeout=1.0)

            with ser:
                ser.write(wire_msg)
                ser.flush()
                reply = ""
                if hasattr(ser, "readline"):
                    raw = ser.readline()
                    if raw:
                        reply = raw.decode("utf-8", errors="ignore").strip()

            detail = f"{config.serial_port} OK ({reply or 'enviado'})"
            return TransmitResult(success=True, payload_hex=payload_hex, detail=detail, mode="serial")
        except Exception as exc:
            return TransmitResult(
                success=False,
                payload_hex=payload_hex,
                detail=f"Falha Serial ({config.serial_port}): {exc}",
                mode="serial",
            )

    @staticmethod
    def build_shelly_url(host: str) -> str:
        """Normalize a Shelly IP/hostname and build its Gen2/Gen3 RPC Switch.Set URL."""
        cleaned = (host or "").strip().removeprefix("http://").removeprefix("https://").split("/")[0]
        cleaned = cleaned or "192.168.1.50"
        return f"http://{cleaned}/rpc/Switch.Set?id=0&on=true"

    def _dispatch_http(self, req: urllib.request.Request, payload_hex: str, mode: str, ok_msg: str) -> TransmitResult:
        try:
            opener = self._http_opener or urllib.request.urlopen
            with opener(req, timeout=2.5) as resp:
                status = getattr(resp, "status", 200)
                return TransmitResult(
                    success=200 <= status < 300,
                    payload_hex=payload_hex,
                    detail=ok_msg if (200 <= status < 300) else f"HTTP {status}",
                    mode=mode,
                )
        except (urllib.error.URLError, Exception) as exc:
            return TransmitResult(
                success=False,
                payload_hex=payload_hex,
                detail=f"Falha HTTP: {exc}",
                mode=mode,
            )

    def _send_shelly(self, config: RFConfig, payload_hex: str) -> TransmitResult:
        url = self.build_shelly_url(config.shelly_host)
        req = urllib.request.Request(url, method="GET")
        return self._dispatch_http(
            req,
            payload_hex,
            "shelly",
            f"Pulso enviado ao Shelly 1 Gen3 ({config.shelly_host})",
        )

    def _send_http(self, config: RFConfig, command: GateCommand, payload_hex: str) -> TransmitResult:
        body = json.dumps(
            {
                "frequency_mhz": config.frequency_mhz,
                "protocol": config.protocol,
                "command": command.value,
                "code": payload_hex,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            config.http_endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        return self._dispatch_http(
            req,
            payload_hex,
            "http",
            f"HTTP 200 para {config.http_endpoint}",
        )


class GateController:
    """State machine and persistence manager for the RF Gate Phone app."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        transmitter: Optional[RFTransmitter] = None,
    ):
        self.config_path = Path(config_path) if config_path else default_config_path()
        self.transmitter = transmitter or RFTransmitter()
        self.config = RFConfig()
        self.history: List[TransmissionRecord] = []
        self.state: GateState = GateState.CLOSED
        self.position: float = 0.0  # 0.0 = closed, 1.0 = open
        self._last_direction: int = -1  # 1 = opening, -1 = closing
        self.last_tx_time: float = 0.0
        self.last_result: Optional[TransmitResult] = None
        self.load()

    def load(self) -> None:
        """Load configuration and recent history from disk if present."""
        if not self.config_path.exists():
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            cfg_data = data.get("config", {})
            for key, val in cfg_data.items():
                if hasattr(self.config, key):
                    setattr(self.config, key, val)
            hist_data = data.get("history", [])
            self.history = [TransmissionRecord(**item) for item in hist_data[:50]]
        except Exception:
            # Keep safe defaults if config is corrupted
            pass

    def save(self) -> None:
        """Persist configuration and history to disk."""
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "config": asdict(self.config),
                "history": [asdict(item) for item in self.history[:50]],
            }
            self.config_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def generate_random_code(self) -> str:
        """Generate a new 24-bit hex remote ID."""
        code = f"{random.randint(0x100000, 0xFFFFFF):06X}"
        self.config.device_code = code
        self.save()
        return code

    def send_command(self, command: GateCommand) -> TransmitResult:
        """Transmit RF command and update the motorized gate state machine."""
        result = self.transmitter.transmit(self.config, command)
        self.last_tx_time = time.monotonic()
        self.last_result = result

        record = TransmissionRecord(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            command=command.value,
            frequency_mhz=self.config.frequency_mhz,
            protocol="Rolling" if "Rolling" in self.config.protocol else "Fixo",
            payload_hex=result.payload_hex,
            mode=result.mode,
            success=result.success,
            detail=result.detail,
        )
        self.history.insert(0, record)
        self.history = self.history[:50]

        if result.success or self.config.tx_mode == "simulation":
            self._apply_gate_transition(command)

        self.save()
        return result

    def _apply_gate_transition(self, command: GateCommand) -> None:
        if command == GateCommand.OPEN:
            if self.position < 1.0:
                self.state = GateState.OPENING
                self._last_direction = 1
            else:
                self.state = GateState.OPEN

        elif command == GateCommand.CLOSE:
            if self.position > 0.0:
                self.state = GateState.CLOSING
                self._last_direction = -1
            else:
                self.state = GateState.CLOSED

        elif command == GateCommand.STOP:
            if self.state in (GateState.OPENING, GateState.CLOSING):
                self.state = GateState.STOPPED

        elif command == GateCommand.PULSE:
            # Classic single-button RF remote cycle:
            # Closed -> Opening -> Stopped -> Closing -> Stopped -> Opening
            if self.state == GateState.CLOSED:
                self.state = GateState.OPENING
                self._last_direction = 1
            elif self.state == GateState.OPEN:
                self.state = GateState.CLOSING
                self._last_direction = -1
            elif self.state in (GateState.OPENING, GateState.CLOSING):
                self.state = GateState.STOPPED
            elif self.state == GateState.STOPPED:
                if self._last_direction >= 0:
                    self.state = GateState.CLOSING
                    self._last_direction = -1
                else:
                    self.state = GateState.OPENING
                    self._last_direction = 1

    def tick(self, dt_seconds: float) -> None:
        """Advance gate travel animation by dt_seconds."""
        if dt_seconds <= 0:
            return
        travel = max(1.0, float(self.config.travel_time_sec))
        step = dt_seconds / travel

        if self.state == GateState.OPENING:
            self.position = min(1.0, self.position + step)
            if self.position >= 1.0:
                self.state = GateState.OPEN
        elif self.state == GateState.CLOSING:
            self.position = max(0.0, self.position - step)
            if self.position <= 0.0:
                self.state = GateState.CLOSED

    def clear_history(self) -> None:
        """Remove all transmission history entries."""
        self.history.clear()
        self.save()
