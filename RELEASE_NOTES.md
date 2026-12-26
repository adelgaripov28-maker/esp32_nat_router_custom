# ESP32 NAT Router v2.5.0-custom6

Кастомная сборка прошивки ESP32 NAT Router (база: upstream 2.5.0, ESP-IDF 5.5.x) с экраном и удобным прошивальщиком для Windows.

## Что изменилось в custom6

- **Wemos Lolin + OLED SSD1306 128x64 — 5 страниц по 5 секунд (цикл)**: 1) `TOTAL GB` (`D`/`U`), 2) `CLIENTS N`, 3) `UPTIME`, 4) `RSSI dBm`, 5) `RATE KB/s` (живые скорости ↓/↑), `HEAP`, `SSID` аплинка и его канал `CH`. Пины I2C: SDA GPIO 25 / SCL GPIO 26.
- `esp_flasher.py`: инфо-блок `esp32_oled` обновлён под 5 страниц.

## Что изменилось в custom5

- **Wemos Lolin + OLED SSD1306 128x64 — 4 страницы по 5 секунд (цикл)**: 1) `TOTAL GB` → `D xx.xxGB` / `U xx.xxGB`, 2) `CLIENTS N`, 3) `UPTIME d hh:mm:ss`, 4) `RSSI` + уровень сигнала Wi-Fi аплинка в dBm (`NO LINK`, если нет связи). Пины I2C: SDA GPIO 25 / SCL GPIO 26.
- `esp_flasher.py`: в инфо-блоке `esp32_oled` указан цикл из 4 страниц.

## Что изменилось в custom4

- **Wemos Lolin + OLED SSD1306 128x64 — 3 страницы по 5 секунд (цикл)**: 1) `TOTAL GB` → `D xx.xxGB` / `U xx.xxGB` (скачано и отдано за всё время), 2) `CLIENTS N` (подключено клиентов), 3) `UPTIME d hh:mm:ss` (аптайм). Пины I2C: SDA GPIO 25 / SCL GPIO 26.
- `esp_flasher.py`: в инфо-блоке `esp32_oled` указан новый цикл страниц; 👑 автоматически отмечает свежую сборку (`esp32_oled`).

## Что изменилось в custom3

- **TTGO T-Display — 3 страницы по 5 секунд (цикл)**: 1) `DOWN xx.xxGB` / `UP xx.xxGB` (скачано и отдано за всё время), 2) `CLIENTS N` (подключено клиентов), 3) `UPTIME d hh:mm:ss` (аптайм). Белый гипер-яркий текст на чёрном фоне, как и раньше.
- `esp_flasher.py`: в инфо-блоке `tdisplay` указан новый цикл страниц; 👑 автоматически отмечает свежую сборку (`tdisplay`).

## Что изменилось в custom2

- **Wemos Lolin + OLED**: дефолтные пины I2C изменены с GPIO 21/22 на **SDA GPIO 25 / SCL GPIO 26**, сборка `firmware_esp32_oled/` пересобрана.
- **Прошивальщик `esp_flasher.py`**: 👑 отмечает самую свежую сборку по `Build Time` и выбирает её по умолчанию; для OLED-варианта в инфо-блоке показаны `SDA GPIO25 / SCL GPIO26`; добавлен алиас `tddisplay → tdisplay`.
- **TTGO T-Display**: обновлены бинарники `firmware_tdisplay/` и драйвер `tdisplay.c`.

## Что изменилось

- **Классический ESP32 (Wemos Lolin) + OLED SSD1306 128x64 (I2C)**: включён компонент `oled_display`, на экране живые `DOWN/UP B/s`, суммарный трафик в МБ, IP точки доступа и статус VPN, полоска прогресса. Обновление раз в 500 мс. Команды консоли `set_oled` и `set_oled_gpio <sda> <scl>` позволяют выключить экран или переназначить пины.
- **TTGO T-Display ESP32 (ST7789 135x240 SPI)**: добавлен драйвер `components/oled_display/tdisplay.c`, опция `CONFIG_TDISPLAY` в `Kconfig.projbuild`, `sdkconfig.defaults.tdisplay`, скрипт сборки `build_tdisplay.ps1` и заметки `TDISPLAY_NOTES.md`. На экране тот же набор данных.
- **GUI-прошивальщик `esp_flasher.py`** (Python/tkinter): автопоиск COM-портов, выбор варианта прошивки, смещения из `manifest_*.json`, стирание флеша, запасной режим 115200, монитор COM и CLI-режим (`--list`, `--port`).
- **Скрипты сборки** `build_custom_esp32.ps1` и `build_tdisplay.ps1`, обновлённый `README.md`.

## Готовые бинари в релизе

| Папка | Плата / экран |
| --- | --- |
| `firmware_esp32_oled/` | Классический ESP32 (Wemos Lolin) + SSD1306 128x64 I2C |
| `firmware_tdisplay/` | TTGO T-Display ESP32 + ST7789 135x240 SPI |

В каждой папке 4 файла: `bootloader.bin`, `partition-table.bin`, `ota_data_initial.bin`, `esp32_nat_router.bin`.

## Подключение экрана

**0,96" OLED SSD1306 128x64 (I2C, адрес 0x3C, питание 3.3V):**
- SDA → GPIO 25
- SCL → GPIO 26
- GND → GND, VCC → 3.3V

**TTGO T-Display ESP32 (встроенный ST7789 135x240 SPI):**
- SCLK → GPIO 18
- MOSI → GPIO 19
- DC → GPIO 16
- RST → GPIO 17
- CS → GPIO 5
- BLK → GPIO 4

## Как прошить

Самый простой путь на Windows: запустить `Desktop\ESP32_Flasher.cmd` (ярлык для GUI) или вручную:

```
python esp_flasher.py                 # GUI: автопоиск COM, выбор сборки
python esp_flasher.py --list          # список портов и сборок
python esp_flasher.py --port COM3     # прошить выбранный вариант
```

Для GUI нужны `esptool` и `pyserial`.

Если прошиваете вручную через `esptool`, смещения для **ESP32** (из `manifest_esp32_wifi.json`):

| Файл | Смещение |
| --- | --- |
| `bootloader.bin` | `0x1000` |
| `partition-table.bin` | `0x8000` |
| `ota_data_initial.bin` | `0xf000` |
| `esp32_nat_router.bin` | `0x20000` |

Пример для `firmware_esp32_oled` (для `firmware_tdisplay` подставьте файлы из этой папки):

```
python -m esptool --port COM3 --baud 921600 write_flash ^
  0x1000 bootloader.bin 0x8000 partition-table.bin ^
  0xf000 ota_data_initial.bin 0x20000 esp32_nat_router.bin
```

Перед первой прошивкой рекомендуется стереть флеш (`erase_flash`); GUI-прошивальщик умеет делать это сам.
