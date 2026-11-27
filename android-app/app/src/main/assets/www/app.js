(() => {
  "use strict";

  const STORAGE_KEY = "rf_gate_phone_pwa_v1";

  const GateState = {
    CLOSED: "FECHADO",
    OPENING: "ABRINDO...",
    OPEN: "ABERTO",
    CLOSING: "FECHANDO...",
    STOPPED: "PARADO",
  };

  const COMMAND_NIBBLES = {
    ABRIR: 0x1,
    FECHAR: 0x2,
    PARAR: 0x4,
    PULSO: 0x8,
  };

  const ESP32_WIFI_RF_SKETCH = `// ESP32 Ponte Wi-Fi HTTP -> Transmissor RF 433MHz / Relé Botoeira
// Instale a biblioteca rc-switch se usar módulo transmissor FS1000A
#include <WiFi.h>
#include <WebServer.h>
#include <RCSwitch.h>

const char* SSID = "SUA_REDE_WIFI";
const char* PASSWORD = "SUA_SENHA_WIFI";

const int RF_TX_PIN = 4;    // Pino DATA do transmissor 433MHz (FS1000A)
const int RELAY_PIN = 23;   // Opcional: Relé na botoeira do motor

WebServer server(80);
RCSwitch mySwitch = RCSwitch();

void sendCorsHeaders() {
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.sendHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  server.sendHeader("Access-Control-Allow-Headers", "Content-Type");
}

void handleGateCommand() {
  sendCorsHeaders();
  if (server.method() == HTTP_OPTIONS) {
    server.send(204);
    return;
  }

  String cmd = server.arg("command");
  String codeStr = server.arg("code");
  String body = server.arg("plain");

  // Pulso no relé da botoeira (funciona até em portões Rolling Code!)
  digitalWrite(RELAY_PIN, HIGH);
  delay(250);
  digitalWrite(RELAY_PIN, LOW);

  // Envia código RF 28-bit se informado
  if (codeStr.startsWith("0x")) {
    unsigned long code = strtoul(codeStr.c_str(), NULL, 16);
    mySwitch.send(code, 28);
  }

  server.send(200, "application/json", "{\\"ok\\":true,\\"status\\":\\"tx_sent\\"}");
}

void setup() {
  Serial.begin(115200);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, LOW);

  mySwitch.enableTransmit(RF_TX_PIN);
  mySwitch.setPulseLength(320);
  mySwitch.setRepeatTransmit(8);

  WiFi.begin(SSID, PASSWORD);
  while (WiFi.status() != WL_CONNECTED) delay(300);
  Serial.println(WiFi.localIP());

  server.on("/gate", HTTP_ANY, handleGateCommand);
  server.begin();
}

void loop() {
  server.handleClient();
}`;

  const defaultConfig = {
    frequencyMhz: "433.92",
    protocol: "HT6P20B (Código Fixo)",
    deviceCode: "A7F3C2",
    rollingCounter: 1,
    txMode: "simulation",
    shellyHost: "192.168.1.50",
    httpEndpoint: "http://192.168.1.50/gate",
    httpMethod: "POST",
    soundEnabled: true,
    travelTimeSec: 5,
  };

  let config = { ...defaultConfig };
  let history = [];
  let gateState = GateState.CLOSED;
  let position = 0.0; // 0 = closed, 1 = open
  let lastDirection = -1;
  let lastFrameTime = performance.now();
  let deferredInstallPrompt = null;
  let audioCtx = null;

  // DOM refs
  const $ = (id) => document.getElementById(id);

  function loadStorage() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (parsed.config) config = { ...defaultConfig, ...parsed.config };
      if (Array.isArray(parsed.history)) history = parsed.history.slice(0, 50);
    } catch (_) {}
  }

  function saveStorage() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ config, history: history.slice(0, 50) }));
    } catch (_) {}
  }

  function normalizeDeviceCode(val) {
    const cleaned = String(val || "").toUpperCase().replace(/[^0-9A-F]/g, "");
    return (cleaned || "A7F3C2").slice(0, 6).padStart(6, "0");
  }

  function buildPayload(command) {
    const baseHex = normalizeDeviceCode(config.deviceCode);
    const baseVal = parseInt(baseHex, 16);
    const nibble = COMMAND_NIBBLES[command] || 0x8;

    if (config.protocol.includes("Rolling")) {
      const counter = config.rollingCounter & 0xff;
      const mixed = (baseVal ^ ((counter * 0x9e37) & 0xffffff)) >>> 0;
      const frame = (((mixed << 8) | ((counter & 0x0f) << 4) | nibble) >>> 0);
      config.rollingCounter = (config.rollingCounter + 1) % 65536;
      return "0x" + frame.toString(16).toUpperCase().padStart(8, "0");
    }

    const frame = (((baseVal << 4) | nibble) >>> 0);
    return "0x" + frame.toString(16).toUpperCase().padStart(7, "0");
  }

  function playFeedback(success) {
    if (navigator.vibrate) {
      navigator.vibrate(success ? 35 : [40, 40, 80]);
    }
    if (!config.soundEnabled) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.value = success ? 1480 : 420;
      gain.gain.setValueAtTime(0.06, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + (success ? 0.06 : 0.14));
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + (success ? 0.065 : 0.15));
    } catch (_) {}
  }

  function applyGateTransition(command) {
    if (command === "ABRIR") {
      if (position < 1.0) {
        gateState = GateState.OPENING;
        lastDirection = 1;
      } else {
        gateState = GateState.OPEN;
      }
    } else if (command === "FECHAR") {
      if (position > 0.0) {
        gateState = GateState.CLOSING;
        lastDirection = -1;
      } else {
        gateState = GateState.CLOSED;
      }
    } else if (command === "PARAR") {
      if (gateState === GateState.OPENING || gateState === GateState.CLOSING) {
        gateState = GateState.STOPPED;
      }
    } else if (command === "PULSO") {
      if (gateState === GateState.CLOSED) {
        gateState = GateState.OPENING;
        lastDirection = 1;
      } else if (gateState === GateState.OPEN) {
        gateState = GateState.CLOSING;
        lastDirection = -1;
      } else if (gateState === GateState.OPENING || gateState === GateState.CLOSING) {
        gateState = GateState.STOPPED;
      } else if (gateState === GateState.STOPPED) {
        if (lastDirection >= 0) {
          gateState = GateState.CLOSING;
          lastDirection = -1;
        } else {
          gateState = GateState.OPENING;
          lastDirection = 1;
        }
      }
    }
  }

  function normalizeShellyHost(raw) {
    const cleaned = String(raw || "")
      .trim()
      .replace(/^https?:\/\//i, "")
      .split("/")[0];
    return cleaned || "192.168.1.50";
  }

  function buildShellyUrl(hostInput) {
    return `http://${normalizeShellyHost(hostInput)}/rpc/Switch.Set?id=0&on=true`;
  }

  async function dispatchHttpRequest(targetUrl, method, bodyJson, label) {
    // If running inside the native Android APK, bypass WebView CORS via AndroidRFBridge
    if (window.AndroidRFBridge && typeof window.AndroidRFBridge.sendHttp === "function") {
      try {
        const respJson = window.AndroidRFBridge.sendHttp(targetUrl, method, bodyJson || "");
        const parsed = JSON.parse(respJson);
        return { success: !!parsed.success, detail: parsed.detail || "Enviado via Android" };
      } catch (err) {
        return { success: false, detail: `Erro ponte Android: ${err}` };
      }
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3500);
    try {
      const res = await fetch(targetUrl, {
        method,
        headers: method === "POST" ? { "Content-Type": "application/json" } : undefined,
        body: method === "POST" ? bodyJson : undefined,
        signal: controller.signal,
      });
      clearTimeout(timer);
      return {
        success: res.ok,
        detail: `HTTP ${res.status} para ${label}`,
      };
    } catch (err) {
      clearTimeout(timer);
      return {
        success: false,
        detail: `Falha HTTP: ${err.message || err}`,
      };
    }
  }

  async function transmitShelly() {
    const host = normalizeShellyHost(config.shellyHost);
    const url = buildShellyUrl(host);
    const res = await dispatchHttpRequest(url, "GET", "", `Shelly (${host})`);
    if (res.success) {
      res.detail = `Pulso enviado ao Shelly 1 Gen3 (${host})`;
    }
    return res;
  }

  async function transmitHttp(command, payloadHex) {
    const baseUrl = (config.httpEndpoint || "").trim();
    if (!baseUrl) {
      return { success: false, detail: "Informe a URL da ponte Wi-Fi nas configurações." };
    }

    const payloadObj = {
      frequency_mhz: config.frequencyMhz,
      protocol: config.protocol,
      command,
      code: payloadHex,
    };

    const sep = baseUrl.includes("?") ? "&" : "?";
    const targetUrl =
      config.httpMethod === "GET"
        ? `${baseUrl}${sep}command=${encodeURIComponent(command)}&code=${encodeURIComponent(payloadHex)}&freq=${encodeURIComponent(config.frequencyMhz)}`
        : baseUrl;

    return dispatchHttpRequest(
      targetUrl,
      config.httpMethod,
      config.httpMethod === "POST" ? JSON.stringify(payloadObj) : "",
      baseUrl
    );
  }

  async function sendCommand(command) {
    config.deviceCode = normalizeDeviceCode($("deviceCodeInput").value);
    $("deviceCodeInput").value = config.deviceCode;
    config.shellyHost = normalizeShellyHost($("shellyHostInput").value);
    $("shellyHostInput").value = config.shellyHost;
    config.httpEndpoint = $("httpEndpointInput").value.trim() || defaultConfig.httpEndpoint;

    const payloadHex = buildPayload(command);
    triggerRfWaveAnimation();

    let result;
    if (config.txMode === "simulation") {
      result = {
        success: true,
        detail: `Sinal RF ${config.frequencyMhz} MHz simulado (${payloadHex})`,
      };
    } else if (config.txMode === "shelly") {
      $("teleStatus").textContent = "Acionando Shelly 1 Gen3...";
      $("teleStatus").style.color = "#38bdf8";
      result = await transmitShelly();
    } else {
      $("teleStatus").textContent = "Transmitindo via Wi-Fi HTTP...";
      $("teleStatus").style.color = "#38bdf8";
      result = await transmitHttp(command, payloadHex);
    }

    playFeedback(result.success);

    const now = new Date();
    const ts = now.toTimeString().slice(0, 8);
    history.unshift({
      timestamp: ts,
      command,
      frequencyMhz: config.frequencyMhz,
      payloadHex,
      success: result.success,
    });
    history = history.slice(0, 50);

    if (result.success || config.txMode === "simulation") {
      applyGateTransition(command);
    }

    $("teleCode").textContent = `Frame Hex: ${payloadHex}`;
    $("teleStatus").textContent = result.detail;
    $("teleStatus").style.color = result.success ? "#10b981" : "#f43f5e";

    saveStorage();
    renderHistory();
    renderGateVisual();
  }

  function triggerRfWaveAnimation() {
    const emitter = $("rfEmitter");
    const dot = $("txIslandDot");
    emitter.classList.remove("transmitting");
    void emitter.offsetWidth;
    emitter.classList.add("transmitting");
    dot.classList.add("active");
    setTimeout(() => {
      emitter.classList.remove("transmitting");
      dot.classList.remove("active");
    }, 900);
  }

  function renderGateVisual() {
    const pct = Math.round(position * 100);
    $("gateLeaf").style.transform = `translateX(${position * 94}%)`;
    $("gateStateLabel").textContent = `ESTADO: ${gateState}`;
    $("gatePctLabel").textContent = `${pct}%`;

    const fill = $("gateProgressFill");
    fill.style.width = `${pct}%`;

    const beacon = $("gateBeacon");
    beacon.classList.remove("moving", "open", "stopped");
    let color = "#94a3b8";

    if (gateState === GateState.OPENING || gateState === GateState.CLOSING) {
      beacon.classList.add("moving");
      color = gateState === GateState.OPENING ? "#38bdf8" : "#f59e0b";
    } else if (gateState === GateState.OPEN) {
      beacon.classList.add("open");
      color = "#10b981";
    } else if (gateState === GateState.STOPPED) {
      beacon.classList.add("stopped");
      color = "#f59e0b";
    }

    $("gateStateLabel").style.color = color;
    fill.style.background = color;
  }

  function renderConfigUI() {
    $("freqBadge").textContent = `${config.frequencyMhz} MHz`;
    const modeLabel =
      config.txMode === "simulation"
        ? "SIMULAÇÃO"
        : config.txMode === "shelly"
          ? "SHELLY GEN3"
          : "WI-FI HTTP";
    $("modeBadge").textContent = modeLabel;
    $("teleProto").textContent = `Protocolo: ${config.protocol}`;
    $("deviceCodeInput").value = config.deviceCode;
    $("travelLabel").textContent = `${config.travelTimeSec}s`;
    $("shellyHostInput").value = config.shellyHost;
    $("shellyPreview").innerHTML = `Endpoint: <code>${buildShellyUrl(config.shellyHost)}</code> — Ative <b>Auto Off = 1s</b> no Shelly.`;
    $("httpEndpointInput").value = config.httpEndpoint;
    $("btnSoundToggle").textContent = config.soundEnabled ? "🔊 Som: Ligado" : "🔇 Som: Mudo";

    document.querySelectorAll("#freqPills .pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.freq === config.frequencyMhz);
    });
    document.querySelectorAll("#protoPills .pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.proto === config.protocol);
    });
    document.querySelectorAll("#modePills .pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === config.txMode);
    });
    document.querySelectorAll("#httpMethodPills .pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.method === config.httpMethod);
    });

    $("simHint").classList.toggle("hidden", config.txMode !== "simulation");
    $("shellyFields").classList.toggle("hidden", config.txMode !== "shelly");
    $("httpFields").classList.toggle("hidden", config.txMode !== "http");
  }

  function renderHistory() {
    const list = $("historyList");
    list.innerHTML = "";
    if (!history.length) {
      const li = document.createElement("li");
      li.textContent = "Nenhuma transmissão registrada.";
      li.style.color = "#64748b";
      list.appendChild(li);
      return;
    }
    history.forEach((item) => {
      const li = document.createElement("li");
      const left = document.createElement("span");
      left.textContent = `${item.timestamp} ${item.command} ${item.frequencyMhz}M ${item.payloadHex}`;
      const right = document.createElement("span");
      right.textContent = item.success ? "OK" : "ERR";
      right.className = item.success ? "history-ok" : "history-err";
      li.appendChild(left);
      li.appendChild(right);
      list.appendChild(li);
    });
  }

  function switchTab(tabKey) {
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabKey}`);
    });
    document.querySelectorAll(".nav-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabKey);
    });
  }

  function animationLoop(now) {
    const dt = Math.min(0.1, (now - lastFrameTime) / 1000);
    lastFrameTime = now;

    if (gateState === GateState.OPENING || gateState === GateState.CLOSING) {
      const step = dt / Math.max(2, config.travelTimeSec);
      if (gateState === GateState.OPENING) {
        position = Math.min(1.0, position + step);
        if (position >= 1.0) gateState = GateState.OPEN;
      } else {
        position = Math.max(0.0, position - step);
        if (position <= 0.0) gateState = GateState.CLOSED;
      }
      renderGateVisual();
    }

    const d = new Date();
    $("statusClock").textContent = d.toTimeString().slice(0, 5);
    requestAnimationFrame(animationLoop);
  }

  function bindEvents() {
    $("btnPulse").addEventListener("click", () => sendCommand("PULSO"));
    $("btnOpen").addEventListener("click", () => sendCommand("ABRIR"));
    $("btnStop").addEventListener("click", () => sendCommand("PARAR"));
    $("btnClose").addEventListener("click", () => sendCommand("FECHAR"));

    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("#freqPills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        config.frequencyMhz = btn.dataset.freq;
        saveStorage();
        renderConfigUI();
      });
    });

    document.querySelectorAll("#protoPills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        config.protocol = btn.dataset.proto;
        saveStorage();
        renderConfigUI();
      });
    });

    document.querySelectorAll("#modePills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        config.txMode = btn.dataset.mode;
        saveStorage();
        renderConfigUI();
      });
    });

    document.querySelectorAll("#httpMethodPills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        config.httpMethod = btn.dataset.method;
        saveStorage();
        renderConfigUI();
      });
    });

    $("btnGenCode").addEventListener("click", () => {
      const rand = Math.floor(0x100000 + Math.random() * 0xefffff);
      config.deviceCode = rand.toString(16).toUpperCase();
      saveStorage();
      renderConfigUI();
    });

    $("deviceCodeInput").addEventListener("change", () => {
      config.deviceCode = normalizeDeviceCode($("deviceCodeInput").value);
      saveStorage();
      renderConfigUI();
    });

    $("shellyHostInput").addEventListener("change", () => {
      config.shellyHost = normalizeShellyHost($("shellyHostInput").value);
      saveStorage();
      renderConfigUI();
    });

    $("httpEndpointInput").addEventListener("change", () => {
      config.httpEndpoint = $("httpEndpointInput").value.trim() || defaultConfig.httpEndpoint;
      saveStorage();
    });

    $("btnTravelDec").addEventListener("click", () => {
      config.travelTimeSec = Math.max(2, config.travelTimeSec - 1);
      saveStorage();
      renderConfigUI();
    });

    $("btnTravelInc").addEventListener("click", () => {
      config.travelTimeSec = Math.min(25, config.travelTimeSec + 1);
      saveStorage();
      renderConfigUI();
    });

    $("btnSoundToggle").addEventListener("click", () => {
      config.soundEnabled = !config.soundEnabled;
      saveStorage();
      renderConfigUI();
    });

    $("btnClearHistory").addEventListener("click", () => {
      history = [];
      saveStorage();
      renderHistory();
    });

    $("esp32CodeBox").textContent = ESP32_WIFI_RF_SKETCH;
    $("btnShowEsp32").addEventListener("click", () => $("esp32Modal").classList.remove("hidden"));
    $("btnCloseEsp32").addEventListener("click", () => $("esp32Modal").classList.add("hidden"));
    $("btnCopyEsp32").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(ESP32_WIFI_RF_SKETCH);
        $("btnCopyEsp32").textContent = "✓ Código Copiado!";
        setTimeout(() => ($("btnCopyEsp32").textContent = "Copiar Código ESP32"), 1800);
      } catch (_) {}
    });

    // PWA install prompt
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      deferredInstallPrompt = e;
      $("installBtn").classList.remove("hidden");
    });

    $("installBtn").addEventListener("click", async () => {
      if (!deferredInstallPrompt) return;
      deferredInstallPrompt.prompt();
      await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      $("installBtn").classList.add("hidden");
    });

    // Register Service Worker only on http/https (not file:// inside APK)
    if ("serviceWorker" in navigator && (location.protocol === "https:" || location.protocol === "http:")) {
      navigator.serviceWorker.register("sw.js").catch(() => {});
    }
  }

  loadStorage();
  bindEvents();
  renderConfigUI();
  renderHistory();
  renderGateVisual();
  requestAnimationFrame(animationLoop);
})();
