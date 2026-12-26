# Заметки: патч под TTGO T-Display ESP32 (ST7789 135x240 SPI)

## Что уже сделано
- `components/oled_display/Kconfig.projbuild` — опция `CONFIG_TDISPLAY` (только esp32)
- `components/oled_display/CMakeLists.txt` — при `CONFIG_TDISPLAY` компилируется `tdisplay.c` вместо `oled_display.c`; добавлены `esp_driver_spi`, `esp_lcd`
- `components/oled_display/oled_display.c` — обёрнут в `#if defined(OLED_SUPPORTED) && !defined(CONFIG_TDISPLAY)` (исходная SSD1306-логика не менялась)
- `components/oled_display/tdisplay.c` — новый драйвер ST7789 через esp_lcd + SPI2:
  - пины: SCLK=18, MOSI=19, DC=16, RST=17, CS=5, BLK=4
  - 240x135 landscape (`swap_xy`, `mirror(false,true)`, `set_gap(40,52)`, `invert_color(false)` — без инверсии: 0xFFFF = белый, 0x0000 = чёрный, чёрный фон + гипер белый текст)
  - один row-буфер 240x16 RGB565 (~7.7 КБ), не полный framebuffer
  - 3 страницы по 5 с (цикл): 1) `DOWN xx.xxGB` / `UP xx.xxGB` (суммарно за всё время), 2) `CLIENTS N` (подключённые клиенты), 3) `UPTIME d hh:mm:ss` (аптайм); текст — гипер-белый (0xFFFF), без других цветов
  - публичный API `oled_display_*` сохранён → `main/` и `cmd_router/` не трогались
  - NVS: `oled_en` (по умолчанию 1 для WiFi-uplink), команды `set_oled` / `set_oled_gpio` работают (gpio — no-op)
- `sdkconfig.defaults.tdisplay` — `CONFIG_TDISPLAY=y`
- `build_tdisplay.ps1` — сборка в `build_tdisplay`, результат в `firmware_tdisplay/`
- `esp_flasher.py` — добавлен вариант `tdisplay` ("TTGO T-Display (ST7789 SPI)")

## Проверка
- ✅ Сборка `.\build_tdisplay.ps1` прошла успешно, `firmware_tdisplay/` готов (esp32_nat_router.bin 1,40 МБ, свободно 11% ota_0)
- ✅ `esp_flasher.py --list` видит вариант `tdisplay`
- Железная проверка на плате не проводилась (нужно подключить TTGO T-Display и прошить)

## Если экран не отображается / смещён
- Подправить `esp_lcd_panel_set_gap(panel, 40, 52)` в `tdisplay.c` (распространённые варианты: `52, 40` или `0, 0`)
- Попробовать `esp_lcd_panel_mirror(panel, true, false)` (инверсия цветов уже выключена: `invert_color(false)`)
- Проверить, что плата именно **TTGO T-Display (ST7789, SPI)**, а не I2C OLED: для 0,96" I2C нужен вариант `esp32_oled` (GPIO 25/26)

## Прошивка
`ESP32_Flasher.cmd` → порт → вариант **TTGO T-Display (ST7789 SPI)** → ⚡ ПРОШИТЬ
Или: `python esp_flasher.py --port COMx --variant tdisplay`
