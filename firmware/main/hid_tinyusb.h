#ifndef HID_TINYUSB_H
#define HID_TINYUSB_H

#include <stdbool.h>
#include <stdint.h>

#include "ch9329.h"

void hid_tinyusb_install(void);
bool hid_tinyusb_usb_ready(void);
bool hid_tinyusb_target_sleeping(void);
bool hid_tinyusb_send_reports(const ch9329_reports_t *reports);
uint8_t hid_tinyusb_get_leds(void);
bool hid_tinyusb_take_reset_event(void);
void hid_tinyusb_reset_snapshots(void);

#endif
