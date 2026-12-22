#include "ch9329.h"

#include <stdio.h>
#include <string.h>

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__,   \
                    #cond);                                                    \
            return 1;                                                          \
        }                                                                      \
    } while (0)

static int check_response(const ch9329_outcome_t *outcome, const uint8_t *expected,
                          size_t expected_len) {
    CHECK(outcome->response_len == expected_len);
    CHECK(memcmp(outcome->response, expected, expected_len) == 0);
    return 0;
}

static int test_encode_golden_keyboard_frame(void) {
    const uint8_t data[8] = {0x00, 0x00, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00};
    const uint8_t expected[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                                0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10};
    uint8_t frame[CH9329_MAX_FRAME];
    size_t len = ch9329_encode_frame(frame, 0x00, CH9329_CMD_KB_GENERAL, data, sizeof(data));
    CHECK(len == sizeof(expected));
    CHECK(memcmp(frame, expected, sizeof(expected)) == 0);
    CHECK(ch9329_checksum(expected, sizeof(expected) - 1) == 0x10);
    return 0;
}

static int test_keyboard_golden_frames(void) {
    const uint8_t press[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                             0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10};
    const uint8_t release[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                               0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x0C};
    const uint8_t ack[] = {0x57, 0xAB, 0x00, 0x82, 0x01, 0x00, 0x85};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    ch9329_process(&state, press, sizeof(press), &outcome);
    CHECK(outcome.valid_frame);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    CHECK(outcome.request_cmd == 0x02);
    CHECK(outcome.reports.keyboard);
    CHECK(!outcome.reports.mouse_abs);
    CHECK(!outcome.reports.mouse_rel);
    const uint8_t expected_report[8] = {0x00, 0x00, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00};
    CHECK(memcmp(outcome.reports.keyboard_report, expected_report, 8) == 0);
    CHECK(ch9329_any_pressed(&state));

    ch9329_process(&state, release, sizeof(release), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    CHECK(outcome.reports.keyboard);
    const uint8_t zero_report[8] = {0};
    CHECK(memcmp(outcome.reports.keyboard_report, zero_report, 8) == 0);
    CHECK(!ch9329_any_pressed(&state));
    return 0;
}

static int test_keyboard_without_target_usb(void) {
    const uint8_t press[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                             0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10};
    const uint8_t error_e6[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE6, 0xAB};
    ch9329_state_t state;
    ch9329_state_init(&state);

    ch9329_outcome_t outcome;
    ch9329_process(&state, press, sizeof(press), &outcome);
    CHECK(outcome.valid_frame);
    CHECK(check_response(&outcome, error_e6, sizeof(error_e6)) == 0);
    CHECK(!outcome.reports.keyboard);
    CHECK(!ch9329_any_pressed(&state));
    return 0;
}

static int test_get_info(void) {
    const uint8_t request[] = {0x57, 0xAB, 0x00, 0x01, 0x00, 0x03};
    const uint8_t info_disconnected[] = {0x57, 0xAB, 0x00, 0x81, 0x08, 0x31, 0x00,
                                         0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xBC};
    const uint8_t info_connected[] = {0x57, 0xAB, 0x00, 0x81, 0x08, 0x31, 0x01,
                                      0x05, 0x00, 0x00, 0x00, 0x00, 0x00, 0xC2};
    ch9329_state_t state;
    ch9329_state_init(&state);

    ch9329_outcome_t outcome;
    ch9329_process(&state, request, sizeof(request), &outcome);
    CHECK(check_response(&outcome, info_disconnected, sizeof(info_disconnected)) == 0);

    state.usb_ready = true;
    state.leds = 0x05;
    ch9329_process(&state, request, sizeof(request), &outcome);
    CHECK(check_response(&outcome, info_connected, sizeof(info_connected)) == 0);

    const uint8_t info_sleeping[] = {0x57, 0xAB, 0x00, 0x81, 0x08, 0x31, 0x01,
                                     0x05, 0x03, 0x00, 0x00, 0x00, 0x00, 0xC5};
    state.sleeping = true;
    ch9329_process(&state, request, sizeof(request), &outcome);
    CHECK(check_response(&outcome, info_sleeping, sizeof(info_sleeping)) == 0);
    return 0;
}

static int test_error_frames(void) {
    const uint8_t bad_checksum[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                                    0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
    const uint8_t err_sum[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE4, 0xA9};
    const uint8_t unknown_cmd[] = {0x57, 0xAB, 0x00, 0x77, 0x00, 0x79};
    const uint8_t err_cmd[] = {0x57, 0xAB, 0x00, 0xF7, 0x01, 0xE3, 0xDD};
    const uint8_t abs_x_too_large[] = {0x57, 0xAB, 0x00, 0x04, 0x07, 0x02, 0x01,
                                       0x00, 0x10, 0x00, 0x00, 0x00, 0x20};
    const uint8_t err_para[] = {0x57, 0xAB, 0x00, 0xC4, 0x01, 0xE5, 0xAC};
    const uint8_t incomplete[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00, 0x04,
                                  0x00, 0x00, 0x00, 0x00, 0x00};
    const uint8_t err_timeout[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE1, 0xA6};
    const uint8_t bad_header[] = {0x57, 0xAA, 0x00, 0x02, 0x00};
    const uint8_t err_head[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE2, 0xA7};
    const uint8_t declared_len_too_large[] = {0x57, 0xAB, 0x00, 0x02, 0x41};
    const uint8_t extra_bytes[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                                   0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10,
                                   0x00};
    const uint8_t err_length[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE5, 0xAA};
    ch9329_state_t state;
    ch9329_state_init(&state);

    ch9329_outcome_t outcome;
    ch9329_process(&state, bad_checksum, sizeof(bad_checksum), &outcome);
    CHECK(!outcome.valid_frame);
    CHECK(check_response(&outcome, err_sum, sizeof(err_sum)) == 0);

    ch9329_process(&state, unknown_cmd, sizeof(unknown_cmd), &outcome);
    CHECK(outcome.valid_frame);
    CHECK(check_response(&outcome, err_cmd, sizeof(err_cmd)) == 0);

    ch9329_process(&state, abs_x_too_large, sizeof(abs_x_too_large), &outcome);
    CHECK(check_response(&outcome, err_para, sizeof(err_para)) == 0);

    ch9329_process(&state, incomplete, sizeof(incomplete), &outcome);
    CHECK(!outcome.valid_frame);
    CHECK(check_response(&outcome, err_timeout, sizeof(err_timeout)) == 0);

    ch9329_process(&state, bad_header, sizeof(bad_header), &outcome);
    CHECK(!outcome.valid_frame);
    CHECK(check_response(&outcome, err_head, sizeof(err_head)) == 0);

    ch9329_process(&state, declared_len_too_large,
                   sizeof(declared_len_too_large), &outcome);
    CHECK(!outcome.valid_frame);
    CHECK(check_response(&outcome, err_length, sizeof(err_length)) == 0);

    ch9329_process(&state, extra_bytes, sizeof(extra_bytes), &outcome);
    CHECK(!outcome.valid_frame);
    CHECK(check_response(&outcome, err_length, sizeof(err_length)) == 0);
    return 0;
}

static int test_invalid_parameters_and_usb_errors(void) {
    const uint8_t reserved_nonzero[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x01,
                                        0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x11};
    const uint8_t err_key_para[] = {0x57, 0xAB, 0x00, 0xC2, 0x01, 0xE5, 0xAA};
    const uint8_t move_abs[] = {0x57, 0xAB, 0x00, 0x04, 0x07, 0x02, 0x01, 0x40,
                                0x01, 0x15, 0x02, 0x00, 0x68};
    const uint8_t move_rel[] = {0x57, 0xAB, 0x00, 0x05, 0x05, 0x01, 0x01, 0x03,
                                0xFD, 0x00, 0x0E};
    const uint8_t err_abs_operate[] = {0x57, 0xAB, 0x00, 0xC4, 0x01, 0xE6, 0xAD};
    const uint8_t err_rel_operate[] = {0x57, 0xAB, 0x00, 0xC5, 0x01, 0xE6, 0xAE};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    ch9329_process(&state, reserved_nonzero, sizeof(reserved_nonzero), &outcome);
    CHECK(check_response(&outcome, err_key_para, sizeof(err_key_para)) == 0);
    CHECK(!outcome.reports.keyboard);
    CHECK(!ch9329_any_pressed(&state));

    state.usb_ready = false;
    ch9329_process(&state, move_abs, sizeof(move_abs), &outcome);
    CHECK(check_response(&outcome, err_abs_operate, sizeof(err_abs_operate)) == 0);
    CHECK(!outcome.reports.mouse_abs);
    ch9329_process(&state, move_rel, sizeof(move_rel), &outcome);
    CHECK(check_response(&outcome, err_rel_operate, sizeof(err_rel_operate)) == 0);
    CHECK(!outcome.reports.mouse_rel);
    CHECK(!ch9329_any_pressed(&state));
    return 0;
}

static int test_absolute_mouse(void) {
    const uint8_t move[] = {0x57, 0xAB, 0x00, 0x04, 0x07, 0x02, 0x01, 0x40,
                            0x01, 0x15, 0x02, 0x00, 0x68};
    const uint8_t corner[] = {0x57, 0xAB, 0x00, 0x04, 0x07, 0x02, 0x00, 0xFF,
                              0x0F, 0xFF, 0x0F, 0x00, 0x2B};
    const uint8_t ack[] = {0x57, 0xAB, 0x00, 0x84, 0x01, 0x00, 0x87};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    ch9329_process(&state, move, sizeof(move), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    CHECK(outcome.reports.mouse_abs);
    CHECK(!outcome.reports.keyboard);
    const uint8_t expected_report[7] = {0x01, 0x01, 0x0A, 0xA9, 0x10, 0x00, 0x00};
    CHECK(memcmp(outcome.reports.mouse_abs_report, expected_report, 7) == 0);
    CHECK(ch9329_any_pressed(&state));

    ch9329_process(&state, corner, sizeof(corner), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    const uint8_t corner_report[7] = {0x00, 0xFF, 0x7F, 0xFF, 0x7F, 0x00, 0x00};
    CHECK(memcmp(outcome.reports.mouse_abs_report, corner_report, 7) == 0);
    CHECK(!ch9329_any_pressed(&state));
    return 0;
}

static int test_relative_mouse(void) {
    const uint8_t move[] = {0x57, 0xAB, 0x00, 0x05, 0x05, 0x01, 0x01, 0x03,
                            0xFD, 0x00, 0x0E};
    const uint8_t wheel_frame[] = {0x57, 0xAB, 0x00, 0x05, 0x05, 0x01, 0x00,
                                   0x05, 0xFB, 0x02, 0x0F};
    const uint8_t invalid_dx[] = {0x57, 0xAB, 0x00, 0x05, 0x05, 0x01, 0x00,
                                  0x80, 0x00, 0x00, 0x8D};
    const uint8_t ack[] = {0x57, 0xAB, 0x00, 0x85, 0x01, 0x00, 0x88};
    const uint8_t err_para[] = {0x57, 0xAB, 0x00, 0xC5, 0x01, 0xE5, 0xAD};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    ch9329_process(&state, move, sizeof(move), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    CHECK(outcome.reports.mouse_rel);
    const uint8_t expected_report[3] = {0x01, 0x03, 0xFD};
    CHECK(memcmp(outcome.reports.mouse_rel_report, expected_report, 3) == 0);
    CHECK(ch9329_any_pressed(&state));

    ch9329_process(&state, wheel_frame, sizeof(wheel_frame), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    const uint8_t wheel_report[3] = {0x00, 0x05, 0xFB};
    CHECK(memcmp(outcome.reports.mouse_rel_report, wheel_report, 3) == 0);
    CHECK(!ch9329_any_pressed(&state));

    ch9329_process(&state, invalid_dx, sizeof(invalid_dx), &outcome);
    CHECK(check_response(&outcome, err_para, sizeof(err_para)) == 0);
    CHECK(!outcome.reports.mouse_rel);
    return 0;
}

static int test_media_keys(void) {
    const uint8_t release4[] = {0x57, 0xAB, 0x00, 0x03, 0x04, 0x02, 0x00, 0x00, 0x00, 0x0B};
    const uint8_t press4[] = {0x57, 0xAB, 0x00, 0x03, 0x04, 0x02, 0x01, 0x00, 0x00, 0x0C};
    const uint8_t release2[] = {0x57, 0xAB, 0x00, 0x03, 0x02, 0x01, 0x00, 0x08};
    const uint8_t invalid[] = {0x57, 0xAB, 0x00, 0x03, 0x02, 0x02, 0x00, 0x09};
    const uint8_t ack[] = {0x57, 0xAB, 0x00, 0x83, 0x01, 0x00, 0x86};
    const uint8_t err_operate[] = {0x57, 0xAB, 0x00, 0xC3, 0x01, 0xE6, 0xAC};
    const uint8_t err_para[] = {0x57, 0xAB, 0x00, 0xC3, 0x01, 0xE5, 0xAB};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    ch9329_process(&state, release4, sizeof(release4), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);
    CHECK(!outcome.reports.keyboard && !outcome.reports.mouse_abs && !outcome.reports.mouse_rel);

    ch9329_process(&state, press4, sizeof(press4), &outcome);
    CHECK(check_response(&outcome, err_operate, sizeof(err_operate)) == 0);
    CHECK(!outcome.reports.keyboard && !outcome.reports.mouse_abs && !outcome.reports.mouse_rel);

    ch9329_process(&state, release2, sizeof(release2), &outcome);
    CHECK(check_response(&outcome, ack, sizeof(ack)) == 0);

    ch9329_process(&state, invalid, sizeof(invalid), &outcome);
    CHECK(check_response(&outcome, err_para, sizeof(err_para)) == 0);
    return 0;
}

static int test_para_cfg_and_other_commands(void) {
    const uint8_t get_para[] = {0x57, 0xAB, 0x00, 0x08, 0x00, 0x0A};
    const uint8_t get_para_response[] = {
        0x57, 0xAB, 0x00, 0x88, 0x32, 0x80, 0x80, 0x00, 0x00, 0x01, 0xC2,
        0x00, 0x00, 0x00, 0x00, 0x03, 0x86, 0x1A, 0x29, 0xE1, 0x00, 0x00,
        0x00, 0x01, 0x00, 0x0D, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x3A,
    };
    const uint8_t set_para[] = {
        0x57, 0xAB, 0x00, 0x09, 0x32, 0x80, 0x80, 0x00, 0x00, 0x00, 0x25,
        0x80, 0x00, 0x00, 0x00, 0x03, 0x86, 0x1A, 0x29, 0xE1, 0x00, 0x00,
        0x00, 0x01, 0x00, 0x0D, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x9D,
    };
    const uint8_t refuse_set_para[] = {0x57, 0xAB, 0x00, 0xC9, 0x01, 0xE6, 0xB2};
    const uint8_t get_default[] = {0x57, 0xAB, 0x00, 0x0C, 0x00, 0x0E};
    const uint8_t ack_default[] = {0x57, 0xAB, 0x00, 0x8C, 0x01, 0x00, 0x8F};
    const uint8_t get_string_ok[] = {0x57, 0xAB, 0x00, 0x0A, 0x01, 0x00, 0x0D};
    const uint8_t get_string_response[] = {0x57, 0xAB, 0x00, 0x8A, 0x02, 0x00, 0x00, 0x8E};
    const uint8_t set_string[] = {0x57, 0xAB, 0x00, 0x0B, 0x05, 0x01, 0x03, 0x41,
                                  0x42, 0x43, 0xDC};
    const uint8_t refuse_set_string[] = {0x57, 0xAB, 0x00, 0xCB, 0x01, 0xE6, 0xB4};
    const uint8_t reset[] = {0x57, 0xAB, 0x00, 0x0F, 0x00, 0x11};
    const uint8_t refuse_reset[] = {0x57, 0xAB, 0x00, 0xCF, 0x01, 0xE6, 0xB8};
    const uint8_t get_string_bad_type[] = {0x57, 0xAB, 0x00, 0x0A, 0x01, 0x03, 0x10};
    ch9329_state_t state;
    ch9329_state_init(&state);

    ch9329_outcome_t outcome;
    ch9329_process(&state, get_para, sizeof(get_para), &outcome);
    CHECK(check_response(&outcome, get_para_response, sizeof(get_para_response)) == 0);
    CHECK(memcmp(ch9329_default_para_cfg(), &get_para_response[5], 50) == 0);

    ch9329_process(&state, set_para, sizeof(set_para), &outcome);
    /* Settings are fixed; a write the firmware cannot apply must not report success. */
    CHECK(check_response(&outcome, refuse_set_para, sizeof(refuse_set_para)) == 0);

    ch9329_process(&state, get_default, sizeof(get_default), &outcome);
    CHECK(check_response(&outcome, ack_default, sizeof(ack_default)) == 0);

    ch9329_process(&state, get_string_ok, sizeof(get_string_ok), &outcome);
    CHECK(check_response(&outcome, get_string_response, sizeof(get_string_response)) == 0);

    ch9329_process(&state, set_string, sizeof(set_string), &outcome);
    CHECK(check_response(&outcome, refuse_set_string, sizeof(refuse_set_string)) == 0);

    ch9329_process(&state, reset, sizeof(reset), &outcome);
    CHECK(check_response(&outcome, refuse_reset, sizeof(refuse_reset)) == 0);

    ch9329_process(&state, get_string_bad_type, sizeof(get_string_bad_type), &outcome);
    CHECK(outcome.response[3] == 0xCA);
    CHECK(outcome.response[4] == 1);
    CHECK(outcome.response[5] == CH9329_STATUS_ERR_PARA);
    return 0;
}

static int test_back_to_back_frames_are_split_by_length(void) {
    /* Two requests sent within the UART idle timeout arrive as one burst. */
    const uint8_t press[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                             0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10};
    const uint8_t info[] = {0x57, 0xAB, 0x00, 0x01, 0x00, 0x03};
    uint8_t burst[sizeof(press) + sizeof(info)];
    memcpy(burst, press, sizeof(press));
    memcpy(burst + sizeof(press), info, sizeof(info));

    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;
    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    uint8_t answered[2] = {0};
    size_t answers = 0;
    for (size_t i = 0; i < sizeof(burst); i++) {
        if (ch9329_rx_push(&rx, burst[i])) {
            ch9329_outcome_t outcome;
            ch9329_process(&state, rx.buf, rx.len, &outcome);
            CHECK(answers < 2);
            answered[answers++] = outcome.response[3];
            ch9329_rx_init(&rx);
        }
    }
    CHECK(answers == 2);
    CHECK(answered[0] == 0x82);
    CHECK(answered[1] == 0x81);
    CHECK(rx.len == 0);
    return 0;
}

static int test_noise_before_header_is_dropped(void) {
    /* Line noise in front of a frame must not swallow the frame itself. */
    const uint8_t burst[] = {0x00, 0x13, 0x57, 0x57, 0xAB, 0x00, 0x01, 0x00, 0x03};
    ch9329_state_t state;
    ch9329_state_init(&state);
    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    size_t answers = 0;
    for (size_t i = 0; i < sizeof(burst); i++) {
        if (ch9329_rx_push(&rx, burst[i])) {
            ch9329_outcome_t outcome;
            ch9329_process(&state, rx.buf, rx.len, &outcome);
            CHECK(outcome.response[3] == 0x81);
            answers++;
            ch9329_rx_init(&rx);
        }
    }
    CHECK(answers == 1);
    CHECK(rx.len == 0);
    return 0;
}

static int test_noise_alone_is_dropped(void) {
    const uint8_t noise[] = {0x00, 0x13, 0x57, 0x00, 0xAB};
    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    for (size_t i = 0; i < sizeof(noise); i++) {
        CHECK(!ch9329_rx_push(&rx, noise[i]));
    }
    CHECK(rx.len == 0);
    return 0;
}

static int test_oversized_length_waits_for_idle_gap_and_flags_overflow(void) {
    /* A length byte above CH9329_MAX_DATA never completes by length; a stream
     * longer than the buffer is flagged so the idle gap answers with E5. */
    const uint8_t head[] = {0x57, 0xAB, 0x00, 0x02, 0xFF};
    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    for (size_t i = 0; i < sizeof(head); i++) {
        CHECK(!ch9329_rx_push(&rx, head[i]));
    }
    CHECK(!rx.overflow);
    for (size_t i = 0; i < CH9329_RX_BUFFER_SIZE; i++) {
        CHECK(!ch9329_rx_push(&rx, 0x00));
    }
    CHECK(rx.overflow);
    CHECK(rx.len == CH9329_RX_BUFFER_SIZE);
    return 0;
}

static int test_truncated_frame_is_answered_after_idle_gap(void) {
    const uint8_t truncated[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00};
    ch9329_state_t state;
    ch9329_state_init(&state);
    ch9329_rx_t rx;
    ch9329_rx_init(&rx);
    for (size_t i = 0; i < sizeof(truncated); i++) {
        CHECK(!ch9329_rx_push(&rx, truncated[i]));
    }
    /* The main loop hands the incomplete buffer to process after the gap. */
    ch9329_outcome_t outcome;
    ch9329_process(&state, rx.buf, rx.len, &outcome);
    CHECK(outcome.response[3] == 0xC2);
    CHECK(outcome.response[5] == CH9329_STATUS_ERR_TIMEOUT);
    return 0;
}

static int test_release_all(void) {
    const uint8_t press_key[] = {0x57, 0xAB, 0x00, 0x02, 0x08, 0x00, 0x00,
                                 0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10};
    const uint8_t press_abs[] = {0x57, 0xAB, 0x00, 0x04, 0x07, 0x02, 0x01, 0x40,
                                 0x01, 0x15, 0x02, 0x00, 0x68};
    const uint8_t press_rel[] = {0x57, 0xAB, 0x00, 0x05, 0x05, 0x01, 0x01, 0x03,
                                 0xFD, 0x00, 0x0E};
    ch9329_state_t state;
    ch9329_state_init(&state);
    state.usb_ready = true;

    ch9329_outcome_t outcome;
    CHECK(!ch9329_watchdog_due(&state, CH9329_LINK_WATCHDOG_TIMEOUT_US));
    ch9329_process(&state, press_key, sizeof(press_key), &outcome);
    ch9329_process(&state, press_abs, sizeof(press_abs), &outcome);
    ch9329_process(&state, press_rel, sizeof(press_rel), &outcome);
    CHECK(ch9329_any_pressed(&state));
    CHECK(!ch9329_watchdog_due(&state, CH9329_LINK_WATCHDOG_TIMEOUT_US - 1));
    CHECK(ch9329_watchdog_due(&state, CH9329_LINK_WATCHDOG_TIMEOUT_US));

    ch9329_reports_t reports;
    ch9329_release_all(&state, &reports);
    CHECK(reports.keyboard && reports.mouse_abs && reports.mouse_rel);
    const uint8_t zero_keyboard[8] = {0};
    const uint8_t zero_rel[3] = {0};
    CHECK(memcmp(reports.keyboard_report, zero_keyboard, 8) == 0);
    CHECK(memcmp(reports.mouse_rel_report, zero_rel, 3) == 0);
    CHECK(reports.mouse_abs_report[0] == 0x00);
    CHECK(reports.mouse_abs_report[5] == 0x00);
    CHECK(reports.mouse_abs_report[6] == 0x00);
    CHECK(!ch9329_any_pressed(&state));
    CHECK(!ch9329_watchdog_due(&state, CH9329_LINK_WATCHDOG_TIMEOUT_US));
    return 0;
}

static int test_scaling(void) {
    CHECK(ch9329_scale_abs(0) == 0);
    CHECK(ch9329_scale_abs(4095) == 32767);
    CHECK(ch9329_scale_abs(320) == 2561);
    CHECK(ch9329_scale_abs(533) == 4265);
    CHECK(ch9329_scale_abs(2048) == 16388);
    uint16_t previous = ch9329_scale_abs(0);
    for (uint16_t i = 1; i <= 4095; i++) {
        uint16_t current = ch9329_scale_abs(i);
        CHECK(current >= previous);
        previous = current;
    }
    return 0;
}

typedef int (*test_fn_t)(void);

int main(void) {
    const struct {
        const char *name;
        test_fn_t fn;
    } tests[] = {
        {"encode golden keyboard frame", test_encode_golden_keyboard_frame},
        {"keyboard golden frames", test_keyboard_golden_frames},
        {"keyboard without target usb", test_keyboard_without_target_usb},
        {"get info", test_get_info},
        {"error frames", test_error_frames},
        {"invalid parameters and usb errors", test_invalid_parameters_and_usb_errors},
        {"absolute mouse", test_absolute_mouse},
        {"relative mouse", test_relative_mouse},
        {"media keys", test_media_keys},
        {"para cfg and other commands", test_para_cfg_and_other_commands},
        {"release all", test_release_all},
        {"scaling", test_scaling},
        {"back-to-back frames are split by length", test_back_to_back_frames_are_split_by_length},
        {"noise before header is dropped", test_noise_before_header_is_dropped},
        {"noise alone is dropped", test_noise_alone_is_dropped},
        {"oversized length flags overflow", test_oversized_length_waits_for_idle_gap_and_flags_overflow},
        {"truncated frame answered after gap", test_truncated_frame_is_answered_after_idle_gap},
    };
    int failures = 0;
    for (size_t i = 0; i < sizeof(tests) / sizeof(tests[0]); i++) {
        int result = tests[i].fn();
        printf("%s: %s\n", result == 0 ? "PASS" : "FAIL", tests[i].name);
        failures += result != 0;
    }
    if (failures != 0) {
        fprintf(stderr, "%d test(s) failed\n", failures);
        return 1;
    }
    printf("%zu tests passed\n", sizeof(tests) / sizeof(tests[0]));
    return 0;
}
