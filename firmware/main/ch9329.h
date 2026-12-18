#ifndef CH9329_H
#define CH9329_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define CH9329_MAX_DATA 64
#define CH9329_MAX_FRAME (6 + CH9329_MAX_DATA)
#define CH9329_PARA_CFG_LEN 50
#define CH9329_LINK_WATCHDOG_TIMEOUT_US (2LL * 1000LL * 1000LL)
#define CH9329_RX_BUFFER_SIZE 128

typedef enum {
    CH9329_CMD_GET_INFO = 0x01,
    CH9329_CMD_KB_GENERAL = 0x02,
    CH9329_CMD_KB_MEDIA = 0x03,
    CH9329_CMD_MS_ABS = 0x04,
    CH9329_CMD_MS_REL = 0x05,
    CH9329_CMD_GET_PARA_CFG = 0x08,
    CH9329_CMD_SET_PARA_CFG = 0x09,
    CH9329_CMD_GET_USB_STRING = 0x0A,
    CH9329_CMD_SET_USB_STRING = 0x0B,
    CH9329_CMD_SET_DEFAULT_CFG = 0x0C,
    CH9329_CMD_RESET = 0x0F,
} ch9329_cmd_t;

typedef enum {
    CH9329_STATUS_OK = 0x00,
    CH9329_STATUS_ERR_TIMEOUT = 0xE1,
    CH9329_STATUS_ERR_HEAD = 0xE2,
    CH9329_STATUS_ERR_CMD = 0xE3,
    CH9329_STATUS_ERR_SUM = 0xE4,
    CH9329_STATUS_ERR_PARA = 0xE5,
    CH9329_STATUS_ERR_OPERATE = 0xE6,
} ch9329_status_t;

typedef struct {
    uint8_t keyboard[8];
    uint8_t abs_buttons;
    uint16_t abs_x;
    uint16_t abs_y;
    uint8_t rel_buttons;
    bool usb_ready;
    bool sleeping;
    uint8_t leds;
} ch9329_state_t;

typedef struct {
    bool keyboard;
    uint8_t keyboard_report[8];
    bool mouse_abs;
    uint8_t mouse_abs_report[7];
    bool mouse_rel;
    uint8_t mouse_rel_report[3];
} ch9329_reports_t;

typedef struct {
    uint8_t response[CH9329_MAX_FRAME];
    size_t response_len;
    ch9329_reports_t reports;
    bool valid_frame;
    uint8_t request_cmd;
} ch9329_outcome_t;

/* Collects received UART bytes until a frame is complete or the line goes idle. */
typedef struct {
    uint8_t buf[CH9329_RX_BUFFER_SIZE];
    size_t len;
    bool overflow;
} ch9329_rx_t;

void ch9329_state_init(ch9329_state_t *state);

void ch9329_rx_init(ch9329_rx_t *rx);
/*
 * Appends one byte. Bytes before the header 57 AB are dropped as line noise.
 * Returns true once buf holds a frame whose length field is satisfied, so
 * frames sent back to back are processed one by one. Truncated frames and
 * overflow are finished by the idle gap.
 */
bool ch9329_rx_push(ch9329_rx_t *rx, uint8_t byte);

uint8_t ch9329_checksum(const uint8_t *buf, size_t len);
size_t ch9329_encode_frame(uint8_t *out, uint8_t addr, uint8_t cmd,
                           const uint8_t *data, size_t len);
size_t ch9329_encode_error_response(uint8_t *out, uint8_t request_cmd,
                                    ch9329_status_t status);

/* Scales a CH9329 coordinate (0..4095) to the HID absolute range (0..32767). */
uint16_t ch9329_scale_abs(uint16_t value_0_to_4095);

/*
 * Processes one received frame (complete by length or ended by the idle gap).
 * out->response always holds the frame to send back (response_len > 0 for
 * every non-empty input). out->reports tells the HID layer which reports to
 * send before the success response. out->valid_frame is true when the input
 * was a syntactically valid frame (it resets the link watchdog).
 */
void ch9329_process(ch9329_state_t *state, const uint8_t *buf, size_t len,
                    ch9329_outcome_t *out);

/* Builds empty reports for keyboard and both mouse interfaces. */
void ch9329_release_all(ch9329_state_t *state, ch9329_reports_t *reports);
bool ch9329_any_pressed(const ch9329_state_t *state);
bool ch9329_watchdog_due(const ch9329_state_t *state, int64_t elapsed_us);

const uint8_t *ch9329_default_para_cfg(void);

#endif
