#include "hid_tinyusb.h"

#include <string.h>

#include "class/hid/hid_device.h"
#include "esp_check.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "tinyusb.h"
#include "tinyusb_default_config.h"

#define HID_INSTANCE_KEYBOARD 0
#define HID_INSTANCE_MOUSE_REL 1
#define HID_INSTANCE_MOUSE_ABS 2
#define HID_INTERFACE_COUNT 3

#define HID_EP_SIZE 8
#define HID_POLL_INTERVAL_MS 10
#define TUSB_DESC_TOTAL_LEN (TUD_CONFIG_DESC_LEN + HID_INTERFACE_COUNT * TUD_HID_DESC_LEN)
#define HID_SEND_TIMEOUT_MS 50

static const uint8_t report_desc_keyboard[] = {
    TUD_HID_REPORT_DESC_KEYBOARD()
};

/* HID 1.11 Appendix B.2: 3 buttons, 5 bit padding, signed relative X/Y. */
static const uint8_t report_desc_mouse_rel[] = {
    0x05, 0x01, /* Usage Page (Generic Desktop) */
    0x09, 0x02, /* Usage (Mouse) */
    0xA1, 0x01, /* Collection (Application) */
    0x09, 0x01, /*   Usage (Pointer) */
    0xA1, 0x00, /*   Collection (Physical) */
    0x05, 0x09, /*     Usage Page (Button) */
    0x19, 0x01, /*     Usage Minimum (Button 1) */
    0x29, 0x03, /*     Usage Maximum (Button 3) */
    0x15, 0x00, /*     Logical Minimum (0) */
    0x25, 0x01, /*     Logical Maximum (1) */
    0x95, 0x03, /*     Report Count (3) */
    0x75, 0x01, /*     Report Size (1) */
    0x81, 0x02, /*     Input (Data, Variable, Absolute) */
    0x95, 0x01, /*     Report Count (1) */
    0x75, 0x05, /*     Report Size (5) */
    0x81, 0x01, /*     Input (Constant) */
    0x05, 0x01, /*     Usage Page (Generic Desktop) */
    0x09, 0x30, /*     Usage (X) */
    0x09, 0x31, /*     Usage (Y) */
    0x15, 0x81, /*     Logical Minimum (-127) */
    0x25, 0x7F, /*     Logical Maximum (127) */
    0x75, 0x08, /*     Report Size (8) */
    0x95, 0x02, /*     Report Count (2) */
    0x81, 0x06, /*     Input (Data, Variable, Relative) */
    0xC0,       /*   End Collection */
    0xC0,       /* End Collection */
};

static const uint8_t report_desc_mouse_abs[] = {
    TUD_HID_REPORT_DESC_ABSMOUSE()
};

static const uint8_t hid_configuration_descriptor[] = {
    TUD_CONFIG_DESCRIPTOR(1, HID_INTERFACE_COUNT, 0, TUSB_DESC_TOTAL_LEN, 0, 100),
    TUD_HID_DESCRIPTOR(0, 0, HID_ITF_PROTOCOL_KEYBOARD,
                       sizeof(report_desc_keyboard), 0x81, HID_EP_SIZE,
                       HID_POLL_INTERVAL_MS),
    TUD_HID_DESCRIPTOR(1, 0, HID_ITF_PROTOCOL_MOUSE,
                       sizeof(report_desc_mouse_rel), 0x82, HID_EP_SIZE,
                       HID_POLL_INTERVAL_MS),
    TUD_HID_DESCRIPTOR(2, 0, HID_ITF_PROTOCOL_NONE,
                       sizeof(report_desc_mouse_abs), 0x83, HID_EP_SIZE,
                       HID_POLL_INTERVAL_MS),
};

static volatile uint8_t s_keyboard_report[8];
static volatile uint8_t s_mouse_rel_report[3];
static volatile uint8_t s_mouse_abs_report[7];
static volatile uint8_t s_leds;
static volatile bool s_reset_event;

static void device_event_cb(tinyusb_event_t *event, void *arg) {
    (void)arg;
    switch (event->id) {
    case TINYUSB_EVENT_ATTACHED:
    case TINYUSB_EVENT_DETACHED:
#ifdef CONFIG_TINYUSB_SUSPEND_CALLBACK
    case TINYUSB_EVENT_SUSPENDED:
#endif
#ifdef CONFIG_TINYUSB_RESUME_CALLBACK
    case TINYUSB_EVENT_RESUMED:
#endif
        s_reset_event = true;
        break;
    default:
        break;
    }
}

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance) {
    switch (instance) {
    case HID_INSTANCE_KEYBOARD:
        return report_desc_keyboard;
    case HID_INSTANCE_MOUSE_REL:
        return report_desc_mouse_rel;
    case HID_INSTANCE_MOUSE_ABS:
        return report_desc_mouse_abs;
    default:
        return NULL;
    }
}

static uint16_t copy_report(volatile const uint8_t *src, size_t len,
                            uint8_t *buffer, uint16_t reqlen) {
    if (buffer == NULL || reqlen < len) {
        return 0;
    }
    for (size_t i = 0; i < len; i++) {
        buffer[i] = src[i];
    }
    return (uint16_t)len;
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id,
                               hid_report_type_t report_type, uint8_t *buffer,
                               uint16_t reqlen) {
    if (report_id != 0 || report_type != HID_REPORT_TYPE_INPUT) {
        return 0;
    }
    switch (instance) {
    case HID_INSTANCE_KEYBOARD:
        return copy_report(s_keyboard_report, sizeof(s_keyboard_report), buffer, reqlen);
    case HID_INSTANCE_MOUSE_REL:
        return copy_report(s_mouse_rel_report, sizeof(s_mouse_rel_report), buffer, reqlen);
    case HID_INSTANCE_MOUSE_ABS:
        return copy_report(s_mouse_abs_report, sizeof(s_mouse_abs_report), buffer, reqlen);
    default:
        return 0;
    }
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id,
                           hid_report_type_t report_type, uint8_t const *buffer,
                           uint16_t bufsize) {
    if (instance == HID_INSTANCE_KEYBOARD && report_id == 0 &&
        report_type == HID_REPORT_TYPE_OUTPUT && buffer != NULL && bufsize >= 1) {
        s_leds = (uint8_t)(buffer[0] & 0x07);
    }
}

bool tud_hid_set_idle_cb(uint8_t instance, uint8_t idle_rate) {
    (void)instance;
    (void)idle_rate;
    return true;
}

static void update_snapshot(volatile uint8_t *dst, const uint8_t *src, size_t len) {
    for (size_t i = 0; i < len; i++) {
        dst[i] = src[i];
    }
}

static bool send_one_report(uint8_t instance, volatile uint8_t *snapshot,
                            const uint8_t *report, size_t len) {
    TickType_t start = xTaskGetTickCount();
    while (!tud_hid_n_ready(instance)) {
        if ((xTaskGetTickCount() - start) >= pdMS_TO_TICKS(HID_SEND_TIMEOUT_MS)) {
            return false;
        }
        vTaskDelay(1);
    }
    if (!tud_hid_n_report(instance, 0, report, (uint16_t)len)) {
        return false;
    }
    if (snapshot != NULL) {
        update_snapshot(snapshot, report, len);
    }
    return true;
}

bool hid_tinyusb_send_reports(const ch9329_reports_t *reports) {
    if (!hid_tinyusb_usb_ready()) {
        return false;
    }
    if (reports->keyboard &&
        !send_one_report(HID_INSTANCE_KEYBOARD, s_keyboard_report,
                         reports->keyboard_report, sizeof(reports->keyboard_report))) {
        return false;
    }
    if (reports->mouse_rel &&
        !send_one_report(HID_INSTANCE_MOUSE_REL, s_mouse_rel_report,
                         reports->mouse_rel_report, sizeof(reports->mouse_rel_report))) {
        return false;
    }
    if (reports->mouse_abs &&
        !send_one_report(HID_INSTANCE_MOUSE_ABS, s_mouse_abs_report,
                         reports->mouse_abs_report, sizeof(reports->mouse_abs_report))) {
        return false;
    }
    return true;
}

bool hid_tinyusb_usb_ready(void) {
    return tud_mounted() && !tud_suspended();
}

uint8_t hid_tinyusb_get_leds(void) {
    return s_leds;
}

bool hid_tinyusb_take_reset_event(void) {
    if (!s_reset_event) {
        return false;
    }
    s_reset_event = false;
    return true;
}

void hid_tinyusb_reset_snapshots(void) {
    memset((void *)s_keyboard_report, 0, sizeof(s_keyboard_report));
    memset((void *)s_mouse_rel_report, 0, sizeof(s_mouse_rel_report));
    memset((void *)s_mouse_abs_report, 0, sizeof(s_mouse_abs_report));
    s_leds = 0;
}

void hid_tinyusb_install(void) {
    tinyusb_config_t config = TINYUSB_DEFAULT_CONFIG(device_event_cb, NULL);
    config.descriptor.device = NULL;
    config.descriptor.string = NULL;
    config.descriptor.string_count = 0;
    config.descriptor.full_speed_config = hid_configuration_descriptor;
    ESP_ERROR_CHECK(tinyusb_driver_install(&config));
}
