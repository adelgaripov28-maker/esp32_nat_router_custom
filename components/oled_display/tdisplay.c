/* TTGO T-Display ESP32 — ST7789 135x240 SPI live traffic display.
 * Enabled with CONFIG_TDISPLAY=y (build_tdisplay.ps1).
 * Pins: SCLK=18, MOSI=19, DC=16, RST=17, CS=5, BLK=4.
 * Uses a single 240x16 RGB565 row buffer (~7.7 KB) instead of a full framebuffer.
 */
#include "oled_display.h"

#if defined(CONFIG_TDISPLAY) && defined(CONFIG_IDF_TARGET_ESP32)

#include <stdio.h>
#include <string.h>
#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_vendor.h"
#include "esp_lcd_panel_ops.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/ip4_addr.h"
#include "font5x7.h"

#define TD_W          240
#define TD_H          135
#define ROW_H         16
#define TD_SCLK       18
#define TD_MOSI       19
#define TD_DC         16
#define TD_RST        17
#define TD_CS         5
#define TD_BLK        4
#define PARAM_NAMESPACE "esp32_nat"

extern uint64_t sta_bytes_sent;
extern uint64_t sta_bytes_received;
extern uint32_t my_ap_ip;
extern bool vpn_is_connected(void);

static const char *TAG = "tdisplay";
static esp_lcd_panel_handle_t panel = NULL;
static uint16_t row_buf[TD_W * ROW_H];

static void row_clear(void)
{
    memset(row_buf, 0, sizeof(row_buf));
}

static void pixel(int x, int y, uint16_t color)
{
    if (x >= 0 && x < TD_W && y >= 0 && y < ROW_H)
        row_buf[y * TD_W + x] = color;
}

static void draw_text(int x, int y, const char *s, int scale, uint16_t color)
{
    int cx = x;
    for (int i = 0; s[i]; i++) {
        const uint8_t *g = &font5x7[(unsigned char)(s[i] - 0x20) * 5];
        if (s[i] < 0x20 || s[i] > 0x7E) continue;
        for (int gx = 0; gx < 5; gx++) {
            for (int gy = 0; gy < 7; gy++) {
                if (g[gx] & (1 << gy)) {
                    for (int sx = 0; sx < scale; sx++)
                        for (int sy = 0; sy < scale; sy++)
                            pixel(cx + gx * scale + sx, y + gy * scale + sy, color);
                }
            }
        }
        cx += 6 * scale;
    }
}

static void send_row(int y)
{
    if (panel) esp_lcd_panel_draw_bitmap(panel, 0, y, TD_W, y + ROW_H, row_buf);
}

static void format_mb(uint64_t bytes, char *out, size_t sz)
{
    uint32_t whole = (uint32_t)(bytes / (1024ULL * 1024ULL));
    uint32_t frac  = (uint32_t)(((bytes & 0xFFFFFULL) * 100ULL) / (1024ULL * 1024ULL));
    snprintf(out, sz, "%u.%02uM", (unsigned)whole, (unsigned)frac);
}

static void tdisplay_task(void *arg)
{
    (void)arg;
    uint64_t prev_rx = sta_bytes_received, prev_tx = sta_bytes_sent;
    uint32_t prev_ms = xTaskGetTickCount() * portTICK_PERIOD_MS;
    char line[48], dl[12], ul[12], ipbuf[20];

    while (true) {
        vTaskDelay(pdMS_TO_TICKS(500));
        if (!panel) continue;

        uint32_t now = xTaskGetTickCount() * portTICK_PERIOD_MS;
        uint32_t dt = now - prev_ms ? now - prev_ms : 1;
        uint64_t rx = sta_bytes_received, tx = sta_bytes_sent;
        uint32_t rx_rate = (rx > prev_rx) ? (uint32_t)(((rx - prev_rx) * 1000ULL) / dt) : 0;
        uint32_t tx_rate = (tx > prev_tx) ? (uint32_t)(((tx - prev_tx) * 1000ULL) / dt) : 0;
        prev_rx = rx; prev_tx = tx; prev_ms = now;

        /* clear display in 16-px bands */
        row_clear();
        for (int y = 0; y < TD_H; y += ROW_H) send_row(y);

        row_clear(); draw_text(0, 0, "DOWN/UP  B/s", 1, 0x07FF); send_row(0);
        snprintf(line, sizeof(line), "D %u", (unsigned)rx_rate);
        row_clear(); draw_text(0, 0, line, 2, 0xFFFF); send_row(16);
        snprintf(line, sizeof(line), "U %u", (unsigned)tx_rate);
        row_clear(); draw_text(0, 0, line, 2, 0xF81F); send_row(48);

        format_mb(rx, dl, sizeof(dl));
        format_mb(tx, ul, sizeof(ul));
        snprintf(line, sizeof(line), "T D %s U %s", dl, ul);
        row_clear(); draw_text(0, 0, line, 1, 0xFD20); send_row(80);

        snprintf(ipbuf, sizeof(ipbuf), "%u.%u.%u.%u",
                 (unsigned)(my_ap_ip & 0xFF), (unsigned)((my_ap_ip >> 8) & 0xFF),
                 (unsigned)((my_ap_ip >> 16) & 0xFF), (unsigned)((my_ap_ip >> 24) & 0xFF));
        snprintf(line, sizeof(line), "AP %s %s", ipbuf, vpn_is_connected() ? "VPN" : "");
        row_clear(); draw_text(0, 0, line, 1, 0x07E0);
        /* traffic progress bar */
        uint64_t total = rx + tx;
        int fill = total ? (int)((total % (1024 * 1024)) / (1024 * 1024 / 100)) : 0;
        for (int i = 0; i < 100; i++)
            for (int y = 12; y < 15; y++)
                for (int x = 138 + i * 2; x < 138 + i * 2 + 1; x++)
                    if (i < fill) pixel(x, y, 0x001F);
        send_row(100);
    }
}

static bool display_enabled(void)
{
    nvs_handle_t nvs;
    int32_t val = 1; /* enabled by default on WiFi-uplink builds */
    if (nvs_open(PARAM_NAMESPACE, NVS_READONLY, &nvs) == ESP_OK) {
        if (nvs_get_i32(nvs, "oled_en", &val) != ESP_OK) val = 1;
        nvs_close(nvs);
    }
#if defined(CONFIG_ETH_UPLINK) && CONFIG_ETH_UPLINK
    val = 0;
#endif
    return val != 0;
}

void oled_display_init(void)
{
    if (!display_enabled()) {
        ESP_LOGI(TAG, "T-Display disabled");
        return;
    }

    gpio_config_t blk = { .pin_bit_mask = (1ULL << TD_BLK), .mode = GPIO_MODE_OUTPUT };
    gpio_config(&blk);
    gpio_set_level(TD_BLK, 1);

    spi_bus_config_t bus = {
        .mosi_io_num = TD_MOSI, .miso_io_num = -1, .sclk_io_num = TD_SCLK,
        .quadwp_io_num = -1, .quadhd_io_num = -1, .max_transfer_sz = sizeof(row_buf),
    };
    if (spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO) != ESP_OK) {
        ESP_LOGE(TAG, "SPI2 init failed");
        return;
    }

    esp_lcd_panel_io_handle_t io = NULL;
    esp_lcd_panel_io_spi_config_t io_cfg = {
        .dc_gpio_num = TD_DC, .cs_gpio_num = TD_CS,
        .pclk_hz = 20 * 1000 * 1000, .lcd_cmd_bits = 8, .lcd_param_bits = 8,
        .spi_mode = 0, .trans_queue_depth = 8,
    };
    if (esp_lcd_new_panel_io_spi(SPI2_HOST, &io_cfg, &io) != ESP_OK) {
        ESP_LOGE(TAG, "panel IO init failed");
        return;
    }

    esp_lcd_panel_dev_config_t dev = {
        .reset_gpio_num = TD_RST, .bits_per_pixel = 16,
        .rgb_ele_order = LCD_RGB_ELEMENT_ORDER_RGB,
    };
    if (esp_lcd_new_panel_st7789(io, &dev, &panel) != ESP_OK) {
        ESP_LOGE(TAG, "ST7789 init failed");
        return;
    }
    esp_lcd_panel_reset(panel);
    esp_lcd_panel_init(panel);
    esp_lcd_panel_invert_color(panel, true);
    esp_lcd_panel_swap_xy(panel, true);
    esp_lcd_panel_mirror(panel, false, true);
    esp_lcd_panel_set_gap(panel, 40, 52); /* TTGO T-Display 135x240 offset */
    esp_lcd_panel_disp_on_off(panel, true);
    ESP_LOGI(TAG, "TTGO T-Display ST7789 240x135 ready");
    xTaskCreate(tdisplay_task, "tdisplay", 3072, NULL, 2, NULL);
}

void oled_display_enable(void)
{
    nvs_handle_t nvs;
    if (nvs_open(PARAM_NAMESPACE, NVS_READWRITE, &nvs) == ESP_OK) {
        nvs_set_i32(nvs, "oled_en", 1);
        nvs_commit(nvs);
        nvs_close(nvs);
    }
}

void oled_display_disable(void)
{
    nvs_handle_t nvs;
    if (nvs_open(PARAM_NAMESPACE, NVS_READWRITE, &nvs) == ESP_OK) {
        nvs_set_i32(nvs, "oled_en", 0);
        nvs_commit(nvs);
        nvs_close(nvs);
    }
}

void oled_display_set_gpio(int sda, int scl)
{
    (void)sda; (void)scl; /* SPI pins are fixed on TTGO T-Display */
}

void oled_display_get_config(bool *enabled, int *sda, int *scl)
{
    if (enabled) *enabled = display_enabled();
    if (sda) *sda = TD_MOSI;
    if (scl) *scl = TD_SCLK;
}

#endif /* CONFIG_TDISPLAY && IDF_TARGET_ESP32 */
