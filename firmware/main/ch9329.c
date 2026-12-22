#include "ch9329.h"

#include <string.h>

#define CH9329_HEAD_0 0x57
#define CH9329_HEAD_1 0xAB
#define CH9329_RESPONSE_OK 0x80
#define CH9329_RESPONSE_ERR 0xC0

typedef enum {
    PARSE_OK = 0,
    PARSE_INCOMPLETE,
    PARSE_BAD_HEADER,
    PARSE_BAD_LENGTH,
    PARSE_BAD_CHECKSUM,
} parse_result_t;

typedef struct {
    uint8_t addr;
    uint8_t cmd;
    uint8_t len;
    uint8_t data[CH9329_MAX_DATA];
} parsed_frame_t;

static const uint8_t DEFAULT_PARA_CFG[CH9329_PARA_CFG_LEN] = {
    0x80,                         /* chip working mode: hardware pins, mode 0 */
    0x80,                         /* serial mode: hardware pins, protocol mode */
    0x00,                         /* chip address */
    0x00, 0x01, 0xC2, 0x00,       /* baud rate 115200, high byte first */
    0x00, 0x00,                   /* reserved */
    0x00, 0x03,                   /* packet interval 3 ms */
    0x86, 0x1A, 0x29, 0xE1,       /* USB VID/PID 1A86:E129 */
    0x00, 0x00,                   /* keyboard upload interval */
    0x00, 0x01,                   /* keyboard release delay */
    0x00,                         /* keyboard auto-enter */
    0x0D, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, /* enter characters */
    0x00, 0x00, 0x00, 0x00,       /* filter start */
    0x00, 0x00, 0x00, 0x00,       /* filter end */
    0x00,                         /* custom USB strings disabled */
    0x00,                         /* fast upload disabled */
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, /* reserved */
};

uint8_t ch9329_checksum(const uint8_t *buf, size_t len) {
    uint8_t sum = 0;
    for (size_t i = 0; i < len; i++) {
        sum = (uint8_t)(sum + buf[i]);
    }
    return sum;
}

size_t ch9329_encode_frame(uint8_t *out, uint8_t addr, uint8_t cmd,
                           const uint8_t *data, size_t len) {
    if (len > CH9329_MAX_DATA) {
        return 0;
    }
    out[0] = CH9329_HEAD_0;
    out[1] = CH9329_HEAD_1;
    out[2] = addr;
    out[3] = cmd;
    out[4] = (uint8_t)len;
    if (len > 0) {
        memcpy(&out[5], data, len);
    }
    out[5 + len] = ch9329_checksum(out, 5 + len);
    return 6 + len;
}

size_t ch9329_encode_error_response(uint8_t *out, uint8_t request_cmd,
                                    ch9329_status_t status) {
    uint8_t data = (uint8_t)status;
    return ch9329_encode_frame(out, 0x00,
                               (uint8_t)(request_cmd | CH9329_RESPONSE_ERR),
                               &data, 1);
}

uint16_t ch9329_scale_abs(uint16_t value_0_to_4095) {
    return (uint16_t)(((uint32_t)value_0_to_4095 * 32767u + 2047u) / 4095u);
}

static size_t encode_success(uint8_t *out, uint8_t request_cmd) {
    uint8_t data = (uint8_t)CH9329_STATUS_OK;
    return ch9329_encode_frame(out, 0x00,
                               (uint8_t)(request_cmd | CH9329_RESPONSE_OK),
                               &data, 1);
}

static parse_result_t parse_frame(const uint8_t *buf, size_t len,
                                  parsed_frame_t *frame) {
    memset(frame, 0, sizeof(*frame));
    if (len == 0) {
        return PARSE_INCOMPLETE;
    }
    if (len >= 3) {
        frame->addr = buf[2];
    }
    if (len >= 4) {
        frame->cmd = buf[3];
    }
    if (len < 2 || buf[0] != CH9329_HEAD_0 || buf[1] != CH9329_HEAD_1) {
        return PARSE_BAD_HEADER;
    }
    if (len < 5) {
        return PARSE_INCOMPLETE;
    }
    frame->len = buf[4];
    if (frame->len > CH9329_MAX_DATA) {
        return PARSE_BAD_LENGTH;
    }
    size_t total = 6u + (size_t)frame->len;
    if (len < total) {
        return PARSE_INCOMPLETE;
    }
    if (len > total) {
        return PARSE_BAD_LENGTH;
    }
    if (ch9329_checksum(buf, total - 1) != buf[total - 1]) {
        return PARSE_BAD_CHECKSUM;
    }
    memcpy(frame->data, &buf[5], frame->len);
    return PARSE_OK;
}

static void set_error(ch9329_outcome_t *out, ch9329_status_t status) {
    out->response_len = ch9329_encode_error_response(
        out->response, out->request_cmd, status);
}

static void set_success(ch9329_outcome_t *out) {
    out->response_len = encode_success(out->response, out->request_cmd);
}

static void build_keyboard_report(ch9329_reports_t *reports,
                                  const uint8_t data[8]) {
    reports->keyboard = true;
    memcpy(reports->keyboard_report, data, 8);
}

static void build_abs_report(ch9329_reports_t *reports,
                             const ch9329_state_t *state, uint8_t wheel) {
    reports->mouse_abs = true;
    reports->mouse_abs_report[0] = state->abs_buttons;
    uint16_t x = ch9329_scale_abs(state->abs_x);
    uint16_t y = ch9329_scale_abs(state->abs_y);
    reports->mouse_abs_report[1] = (uint8_t)(x & 0xFF);
    reports->mouse_abs_report[2] = (uint8_t)(x >> 8);
    reports->mouse_abs_report[3] = (uint8_t)(y & 0xFF);
    reports->mouse_abs_report[4] = (uint8_t)(y >> 8);
    reports->mouse_abs_report[5] = wheel;
    reports->mouse_abs_report[6] = 0x00;
}

static void handle_get_info(const ch9329_state_t *state, ch9329_outcome_t *out) {
    uint8_t info[8] = {
        0x31,
        state->usb_ready ? 0x01 : 0x00,
        (uint8_t)(state->leds & 0x07),
        state->sleeping ? 0x03 : 0x00,
        0x00, 0x00, 0x00, 0x00,
    };
    out->response_len = ch9329_encode_frame(out->response, 0x00, 0x81, info,
                                             sizeof(info));
}

static void handle_get_para_cfg(ch9329_outcome_t *out) {
    out->response_len = ch9329_encode_frame(out->response, 0x00, 0x88,
                                             DEFAULT_PARA_CFG,
                                             sizeof(DEFAULT_PARA_CFG));
}

static void handle_get_usb_string(const parsed_frame_t *frame,
                                  ch9329_outcome_t *out) {
    if (frame->len != 1 || frame->data[0] > 0x02) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    uint8_t string_info[2] = {frame->data[0], 0x00};
    out->response_len = ch9329_encode_frame(out->response, 0x00, 0x8A,
                                             string_info, sizeof(string_info));
}

static void handle_keyboard(const parsed_frame_t *frame, ch9329_state_t *state,
                            ch9329_outcome_t *out) {
    if (frame->len != 8 || frame->data[1] != 0x00) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    if (!state->usb_ready) {
        set_error(out, CH9329_STATUS_ERR_OPERATE);
        return;
    }
    memcpy(state->keyboard, frame->data, 8);
    build_keyboard_report(&out->reports, frame->data);
    set_success(out);
}

static bool media_payload_valid(const parsed_frame_t *frame) {
    if (frame->len == 4 && frame->data[0] == 0x02) {
        return true;
    }
    if (frame->len == 2 && frame->data[0] == 0x01) {
        return true;
    }
    return false;
}

static bool media_payload_all_released(const parsed_frame_t *frame) {
    for (uint8_t i = 1; i < frame->len; i++) {
        if (frame->data[i] != 0) {
            return false;
        }
    }
    return true;
}

static void handle_media(const parsed_frame_t *frame, ch9329_outcome_t *out) {
    if (!media_payload_valid(frame)) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    /*
     * The MVP USB composite has no Consumer Control interface. Releasing is
     * already true when no media key is active, so acknowledge it; pressing a
     * media key cannot be executed and is reported as E6.
     */
    if (!media_payload_all_released(frame)) {
        set_error(out, CH9329_STATUS_ERR_OPERATE);
        return;
    }
    set_success(out);
}

static void handle_abs_mouse(const parsed_frame_t *frame, ch9329_state_t *state,
                             ch9329_outcome_t *out) {
    if (frame->len != 7 || frame->data[0] != 0x02 ||
        (frame->data[1] & ~0x07u) != 0) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    uint16_t x = (uint16_t)frame->data[2] | ((uint16_t)frame->data[3] << 8);
    uint16_t y = (uint16_t)frame->data[4] | ((uint16_t)frame->data[5] << 8);
    if (x > 4095 || y > 4095) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    if (!state->usb_ready) {
        set_error(out, CH9329_STATUS_ERR_OPERATE);
        return;
    }
    state->abs_buttons = frame->data[1];
    state->abs_x = x;
    state->abs_y = y;
    build_abs_report(&out->reports, state, frame->data[6]);
    set_success(out);
}

static void handle_rel_mouse(const parsed_frame_t *frame, ch9329_state_t *state,
                             ch9329_outcome_t *out) {
    if (frame->len != 5 || frame->data[0] != 0x01 ||
        (frame->data[1] & ~0x07u) != 0 ||
        frame->data[2] == 0x80 || frame->data[3] == 0x80) {
        set_error(out, CH9329_STATUS_ERR_PARA);
        return;
    }
    if (!state->usb_ready) {
        set_error(out, CH9329_STATUS_ERR_OPERATE);
        return;
    }
    state->rel_buttons = frame->data[1];
    out->reports.mouse_rel = true;
    out->reports.mouse_rel_report[0] = frame->data[1];
    out->reports.mouse_rel_report[1] = frame->data[2];
    out->reports.mouse_rel_report[2] = frame->data[3];
    /* The 3-byte Boot mouse has no wheel; wheel is delivered via 0x04. */
    set_success(out);
}

static void handle_parsed_frame(const parsed_frame_t *frame, ch9329_state_t *state,
                                ch9329_outcome_t *out) {
    switch (frame->cmd) {
    case CH9329_CMD_GET_INFO:
        if (frame->len != 0) {
            set_error(out, CH9329_STATUS_ERR_PARA);
        } else {
            handle_get_info(state, out);
        }
        break;
    case CH9329_CMD_KB_GENERAL:
        handle_keyboard(frame, state, out);
        break;
    case CH9329_CMD_KB_MEDIA:
        handle_media(frame, out);
        break;
    case CH9329_CMD_MS_ABS:
        handle_abs_mouse(frame, state, out);
        break;
    case CH9329_CMD_MS_REL:
        handle_rel_mouse(frame, state, out);
        break;
    case CH9329_CMD_GET_PARA_CFG:
        if (frame->len != 0) {
            set_error(out, CH9329_STATUS_ERR_PARA);
        } else {
            handle_get_para_cfg(out);
        }
        break;
    case CH9329_CMD_SET_PARA_CFG:
        if (frame->len != CH9329_PARA_CFG_LEN) {
            set_error(out, CH9329_STATUS_ERR_PARA);
        } else {
            /* Settings are fixed; report that the change was not applied. */
            set_error(out, CH9329_STATUS_ERR_OPERATE);
        }
        break;
    case CH9329_CMD_GET_USB_STRING:
        handle_get_usb_string(frame, out);
        break;
    case CH9329_CMD_SET_USB_STRING:
        if (frame->len < 2 || frame->len > 25 || frame->data[0] > 0x02 ||
            frame->len != (size_t)frame->data[1] + 2) {
            set_error(out, CH9329_STATUS_ERR_PARA);
        } else {
            set_error(out, CH9329_STATUS_ERR_OPERATE);
        }
        break;
    case CH9329_CMD_RESET:
        /* A software reset would drop the target's USB connection; refuse it. */
        set_error(out, frame->len != 0 ? CH9329_STATUS_ERR_PARA
                                       : CH9329_STATUS_ERR_OPERATE);
        break;
    case CH9329_CMD_SET_DEFAULT_CFG:
        /* The fixed settings are the defaults, so restoring them succeeds. */
        if (frame->len != 0) {
            set_error(out, CH9329_STATUS_ERR_PARA);
        } else {
            set_success(out);
        }
        break;
    default:
        set_error(out, CH9329_STATUS_ERR_CMD);
        break;
    }
}

void ch9329_state_init(ch9329_state_t *state) {
    memset(state, 0, sizeof(*state));
}

void ch9329_rx_init(ch9329_rx_t *rx) {
    memset(rx, 0, sizeof(*rx));
}

bool ch9329_rx_push(ch9329_rx_t *rx, uint8_t byte) {
    /* Synchronise on the header: bytes before 57 AB are line noise. */
    if (rx->len == 0 && byte != CH9329_HEAD_0) {
        return false;
    }
    if (rx->len == 1 && byte != CH9329_HEAD_1) {
        rx->len = byte == CH9329_HEAD_0 ? 1u : 0u;
        return false;
    }
    if (rx->len >= sizeof(rx->buf)) {
        rx->overflow = true;
        return false;
    }
    rx->buf[rx->len++] = byte;
    if (rx->len < 5 || rx->buf[4] > CH9329_MAX_DATA) {
        return false;
    }
    return rx->len == 6u + (size_t)rx->buf[4];
}

void ch9329_process(ch9329_state_t *state, const uint8_t *buf, size_t len,
                    ch9329_outcome_t *out) {
    memset(out, 0, sizeof(*out));
    if (len == 0) {
        return;
    }

    parsed_frame_t frame;
    parse_result_t result = parse_frame(buf, len, &frame);
    out->request_cmd = frame.cmd;
    if (result == PARSE_OK) {
        out->valid_frame = true;
        handle_parsed_frame(&frame, state, out);
        return;
    }

    switch (result) {
    case PARSE_BAD_HEADER:
        set_error(out, CH9329_STATUS_ERR_HEAD);
        break;
    case PARSE_INCOMPLETE:
        set_error(out, CH9329_STATUS_ERR_TIMEOUT);
        break;
    case PARSE_BAD_LENGTH:
        set_error(out, CH9329_STATUS_ERR_PARA);
        break;
    case PARSE_BAD_CHECKSUM:
        set_error(out, CH9329_STATUS_ERR_SUM);
        break;
    default:
        break;
    }
}

bool ch9329_any_pressed(const ch9329_state_t *state) {
    for (size_t i = 0; i < sizeof(state->keyboard); i++) {
        if (state->keyboard[i] != 0) {
            return true;
        }
    }
    return state->abs_buttons != 0 || state->rel_buttons != 0;
}

bool ch9329_watchdog_due(const ch9329_state_t *state, int64_t elapsed_us) {
    return ch9329_any_pressed(state) &&
           elapsed_us >= CH9329_LINK_WATCHDOG_TIMEOUT_US;
}

void ch9329_release_all(ch9329_state_t *state, ch9329_reports_t *reports) {
    memset(reports, 0, sizeof(*reports));
    memset(state->keyboard, 0, sizeof(state->keyboard));
    state->abs_buttons = 0;
    state->rel_buttons = 0;

    reports->keyboard = true;
    reports->mouse_abs = true;
    reports->mouse_rel = true;
    build_abs_report(reports, state, 0);
}

const uint8_t *ch9329_default_para_cfg(void) {
    return DEFAULT_PARA_CFG;
}
