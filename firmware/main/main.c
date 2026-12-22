#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "ch9329.h"
#include "driver/uart.h"
#include "esp_err.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hid_tinyusb.h"

#define UART_PORT UART_NUM_0
#define UART_TX_GPIO 43
#define UART_RX_GPIO 44
#define UART_BAUD_RATE 115200
#define UART_RX_BUFFER_SIZE 256

#define FRAME_GAP_MS 3
#define UART_TX_TIMEOUT_MS 100

static void uart_init(void) {
    const uart_config_t config = {
        .baud_rate = UART_BAUD_RATE,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_param_config(UART_PORT, &config));
    ESP_ERROR_CHECK(uart_set_pin(UART_PORT, UART_TX_GPIO, UART_RX_GPIO,
                                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(UART_PORT, UART_RX_BUFFER_SIZE, 0, 0,
                                        NULL, 0));
}

static bool reports_pending(const ch9329_reports_t *reports) {
    return reports->keyboard || reports->mouse_abs || reports->mouse_rel;
}

static void send_response(const ch9329_outcome_t *outcome) {
    if (outcome->response_len == 0) {
        return;
    }
    uart_write_bytes(UART_PORT, outcome->response, outcome->response_len);
    uart_wait_tx_done(UART_PORT, pdMS_TO_TICKS(UART_TX_TIMEOUT_MS));
}

/* Returns true if the frame's HID reports reached the target. */
static bool process_frame(const uint8_t *frame, size_t len,
                          ch9329_state_t *state,
                          int64_t *last_valid_frame_us) {
    bool reports_sent = false;
    ch9329_state_t next_state = *state;
    ch9329_outcome_t outcome;
    ch9329_process(&next_state, frame, len, &outcome);

    if (outcome.valid_frame) {
        *last_valid_frame_us = esp_timer_get_time();
    }
    if (reports_pending(&outcome.reports)) {
        if (hid_tinyusb_send_reports(&outcome.reports)) {
            *state = next_state;
            reports_sent = true;
        } else {
            outcome.response_len = ch9329_encode_error_response(
                outcome.response, outcome.request_cmd,
                CH9329_STATUS_ERR_OPERATE);
        }
    } else {
        *state = next_state;
    }
    send_response(&outcome);
    return reports_sent;
}

static void send_overflow_error(const ch9329_rx_t *rx) {
    uint8_t request_cmd = rx->len >= 4 ? rx->buf[3] : 0;
    ch9329_outcome_t outcome;
    memset(&outcome, 0, sizeof(outcome));
    outcome.response_len = ch9329_encode_error_response(
        outcome.response, request_cmd, CH9329_STATUS_ERR_PARA);
    send_response(&outcome);
}

static bool release_all_state(ch9329_state_t *state) {
    ch9329_state_t released = *state;
    ch9329_reports_t reports;
    ch9329_release_all(&released, &reports);
    if (!hid_tinyusb_send_reports(&reports)) {
        return false;
    }
    *state = released;
    return true;
}

void app_main(void) {
    ch9329_state_t state;
    ch9329_state_init(&state);

    uart_init();
    hid_tinyusb_install();
    ESP_ERROR_CHECK(esp_task_wdt_add(NULL));

    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    bool neutral_reports_pending = false;
    int64_t last_valid_frame_us = esp_timer_get_time();

    while (true) {
        ESP_ERROR_CHECK(esp_task_wdt_reset());

        state.usb_ready = hid_tinyusb_usb_ready();
        state.sleeping = hid_tinyusb_target_sleeping();
        state.leds = hid_tinyusb_get_leds();

        if (hid_tinyusb_take_reset_event()) {
            ch9329_state_init(&state);
            hid_tinyusb_reset_snapshots();
            state.usb_ready = hid_tinyusb_usb_ready();
            state.sleeping = hid_tinyusb_target_sleeping();
            state.leds = hid_tinyusb_get_leds();
            last_valid_frame_us = esp_timer_get_time();
            /* After resume the host may still hold old key states. */
            neutral_reports_pending = true;
        }
        if (neutral_reports_pending && state.usb_ready &&
            release_all_state(&state)) {
            neutral_reports_pending = false;
        }

        uint8_t byte;
        int read = uart_read_bytes(UART_PORT, &byte, 1,
                                   pdMS_TO_TICKS(FRAME_GAP_MS));
        if (read > 0) {
            if (ch9329_rx_push(&rx, byte)) {
                /* Reports carry the full state; once one reached the target,
                 * a pending neutral report would only undo the fresh press. */
                if (process_frame(rx.buf, rx.len, &state, &last_valid_frame_us)) {
                    neutral_reports_pending = false;
                }
                ch9329_rx_init(&rx);
            }
        } else if (rx.len > 0) {
            if (rx.overflow) {
                send_overflow_error(&rx);
            } else if (process_frame(rx.buf, rx.len, &state, &last_valid_frame_us)) {
                neutral_reports_pending = false;
            }
            ch9329_rx_init(&rx);
        }

        int64_t now = esp_timer_get_time();
        if (ch9329_watchdog_due(&state, now - last_valid_frame_us)) {
            (void)release_all_state(&state);
        }
    }
}
