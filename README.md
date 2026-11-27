# Portão RF — Controle em Formato de Celular

Aplicativo executável para Windows (`PortaoRF-Celular.exe`) com interface em formato de smartphone para controle de portão eletrônico acionado por radiofrequência (RF).

## Recursos

- **Interface em formato de celular**: janela sem bordas tradicionais do Windows, cantos arredondados transparentes, botões físicos laterais, *Dynamic Island*, barra de status com relógio e barra de navegação inferior.
- **Controle animado do portão**: visualização em tempo real do portão deslizando (`FECHADO`, `ABRINDO...`, `ABERTO`, `FECHANDO...`, `PARADO`), sinaleiro piscante e ondas de transmissão RF.
- **Comandos RF**:
  - `ACIONAR / PULSO (1 BOTÃO)` (ciclo clássico abrir → parar → fechar)
  - `ABRIR`, `PARAR` e `FECHAR` dedicados
- **Frequências e Protocolos**: `433.92 MHz`, `299.00 MHz`, `315.00 MHz`, `868.35 MHz` com codificação `HT6P20B (Código Fixo)` ou `HCS301 (Rolling Code)`.
- **Modos de transmissão**:
  - **Simulação (PC)**: pronto para testar e visualizar sem hardware adicional.
  - **USB Serial (Arduino / ESP32 + módulo RF 433 MHz)**: envia comandos pela porta `COM` (com sketch pronto dentro do app em `RF / Config > Código Arduino`).
  - **Wi-Fi HTTP**: envia JSON `POST` para pontes RF como Tasmota / Sonoff RF Bridge / ESPHome.

## Como executar / gerar o executável

- Executável pronto: `dist/PortaoRF-Celular.exe`
- Rodar via Python: `python main.py`
- Rodar testes unitários: `python -m unittest discover -s tests -v`
