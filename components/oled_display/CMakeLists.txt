if(IDF_TARGET STREQUAL "esp32" OR IDF_TARGET STREQUAL "esp32c3" OR IDF_TARGET STREQUAL "esp32s3")
    if(CONFIG_TDISPLAY)
        set(OLED_SRCS "tdisplay.c")
    else()
        set(OLED_SRCS "oled_display.c")
    endif()
    set(OLED_REQUIRES esp_driver_i2c esp_driver_spi esp_lcd nvs_flash freertos log lwip esp_netif esp_wifi esp_driver_gpio)
else()
    set(OLED_SRCS "")
    set(OLED_REQUIRES "")
endif()

idf_component_register(
    SRCS ${OLED_SRCS}
    INCLUDE_DIRS "include"
    REQUIRES ${OLED_REQUIRES}
)
if(OLED_SRCS)
    target_compile_options(${COMPONENT_LIB} PRIVATE -Os)
endif()
