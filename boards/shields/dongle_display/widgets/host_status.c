/*
 * SPDX-License-Identifier: MIT
 */

#include <string.h>

#include <zephyr/device.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/usb/class/hid.h>
#include <zephyr/usb/class/usb_hid.h>

#include <zephyr/logging/log.h>
LOG_MODULE_DECLARE(zmk, CONFIG_ZMK_LOG_LEVEL);

#include <zmk/display.h>
#include <zmk/event_manager.h>

#include "host_status.h"

ZMK_EVENT_IMPL(host_status_changed);

/* ---------- USB: vendor-defined HID interface (second HID device) ---------- */

/* Without a report for this long the host info is blanked (PC off, in the
 * BIOS, sender not running, ...). The sender repeats at least once a second. */
#define HOST_STATUS_TIMEOUT K_SECONDS(4)

static const uint8_t host_hid_report_desc[] = {
    HID_ITEM(HID_ITEM_TAG_USAGE_PAGE, HID_ITEM_TYPE_GLOBAL, 2), 0x60, 0xFF, /* 0xFF60 */
    HID_USAGE(0x61),
    HID_COLLECTION(0x01),
    HID_LOGICAL_MIN8(0x00),
    HID_LOGICAL_MAX16(0xFF, 0x00),
    HID_REPORT_SIZE(0x08),
    HID_REPORT_COUNT(HOST_STATUS_REPORT_SIZE),
    HID_USAGE(0x01),
    HID_INPUT(0x02), /* data, variable, absolute */
    HID_USAGE(0x02),
    HID_OUTPUT(0x02),
    HID_END_COLLECTION,
};

static struct host_status_changed current;

static void timeout_work_cb(struct k_work *work) {
    current.valid = false;
    raise_host_status_changed(current);
}

static K_WORK_DELAYABLE_DEFINE(timeout_work, timeout_work_cb);

static int set_report_cb(const struct device *dev, struct usb_setup_packet *setup, int32_t *len,
                         uint8_t **data) {
    const struct host_status_report *report = (const struct host_status_report *)*data;

    if (*len < (int32_t)sizeof(*report) || report->magic != HOST_STATUS_MAGIC) {
        return 0;
    }

    struct host_status_changed next = {
        .valid = true,
        .chinese = report->flags & HOST_STATUS_FLAG_CHINESE,
        .cpu = MIN(report->cpu, 100),
        .mem = MIN(report->mem, 100),
    };
    memcpy(next.workspace, report->workspace, HOST_STATUS_WORKSPACE_LEN);
    memcpy(next.app, report->app, HOST_STATUS_APP_LEN);

    k_work_reschedule(&timeout_work, HOST_STATUS_TIMEOUT);

    if (memcmp(&next, &current, sizeof(next)) != 0) {
        current = next;
        raise_host_status_changed(current);
    }
    return 0;
}

static const struct hid_ops host_hid_ops = {
    .set_report = set_report_cb,
};

static int host_status_usb_init(void) {
    const struct device *dev = device_get_binding("HID_1");
    if (dev == NULL) {
        LOG_ERR("host status: HID_1 not found (CONFIG_USB_HID_DEVICE_COUNT must be 2)");
        return -EINVAL;
    }

    usb_hid_register_device(dev, host_hid_report_desc, sizeof(host_hid_report_desc),
                            &host_hid_ops);
    return usb_hid_init(dev);
}

/* Must run before ZMK enables USB (CONFIG_ZMK_USB_INIT_PRIORITY). */
SYS_INIT(host_status_usb_init, APPLICATION, CONFIG_ZMK_USB_HID_INIT_PRIORITY);

/* ---------- display ---------- */

/* "中" - the screen font has no CJK glyphs. */
static const uint8_t ime_zh_map[] = {
    0xff, 0xff, 0xff, 0xff, /*Color of index 0*/
    0x00, 0x00, 0x00, 0xff, /*Color of index 1*/

    0x04, 0x00,
    0x04, 0x00,
    0x7f, 0xc0,
    0x44, 0x40,
    0x44, 0x40,
    0x44, 0x40,
    0x7f, 0xc0,
    0x04, 0x00,
    0x04, 0x00,
    0x04, 0x00,
    0x04, 0x00,
};

static const lv_img_dsc_t ime_zh_icon = {
    .header.cf = LV_COLOR_FORMAT_I1,
    .header.w = 11,
    .header.h = 11,
    .data_size = sizeof(ime_zh_map),
    .data = ime_zh_map,
};

static lv_obj_t *workspace_label;
static lv_obj_t *app_label;
static lv_obj_t *load_label;
static lv_obj_t *ime_zh_img;
static lv_obj_t *ime_en_label;

static void set_hidden(lv_obj_t *obj, bool hidden) {
    if (hidden) {
        lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_clear_flag(obj, LV_OBJ_FLAG_HIDDEN);
    }
}

static void host_status_update_cb(struct host_status_changed state) {
    if (workspace_label == NULL) {
        return;
    }

    set_hidden(workspace_label, !state.valid || state.workspace[0] == '\0');
    set_hidden(app_label, !state.valid);
    set_hidden(load_label, !state.valid);
    set_hidden(ime_zh_img, !state.valid || !state.chinese);
    set_hidden(ime_en_label, !state.valid || state.chinese);

    if (!state.valid) {
        return;
    }

    lv_label_set_text(workspace_label, state.workspace);
    lv_label_set_text(app_label, state.app);
    lv_label_set_text_fmt(load_label, "CPU%u%% MEM%u%%", state.cpu, state.mem);
}

static struct host_status_changed host_status_get_state(const zmk_event_t *eh) {
    return current;
}

ZMK_DISPLAY_WIDGET_LISTENER(widget_host_status, struct host_status_changed, host_status_update_cb,
                            host_status_get_state)
ZMK_SUBSCRIPTION(widget_host_status, host_status_changed);

int zmk_widget_host_status_init(lv_obj_t *screen) {
    /* Workspace: inverse-video box in the middle of the top row. */
    static lv_style_t box_style;
    lv_style_init(&box_style);
    lv_style_set_bg_color(&box_style, lv_color_black());
    lv_style_set_bg_opa(&box_style, LV_OPA_COVER);
    lv_style_set_text_color(&box_style, lv_color_white());
    lv_style_set_pad_left(&box_style, 3);
    lv_style_set_pad_right(&box_style, 2);
    lv_style_set_pad_top(&box_style, 2);
    lv_style_set_pad_bottom(&box_style, 2);

    workspace_label = lv_label_create(screen);
    lv_obj_add_style(workspace_label, &box_style, LV_PART_MAIN);
    lv_obj_set_pos(workspace_label, 22, 3);

    app_label = lv_label_create(screen);
    lv_obj_set_width(app_label, 126);
    lv_label_set_long_mode(app_label, LV_LABEL_LONG_MODE_CLIP);
    lv_obj_set_pos(app_label, 1, 22);

    load_label = lv_label_create(screen);
    lv_obj_set_width(load_label, 126);
    lv_label_set_long_mode(load_label, LV_LABEL_LONG_MODE_CLIP);
    lv_obj_set_pos(load_label, 1, 33);

    ime_zh_img = lv_img_create(screen);
    lv_img_set_src(ime_zh_img, &ime_zh_icon);
    lv_obj_set_pos(ime_zh_img, 67, 44);

    ime_en_label = lv_label_create(screen);
    lv_label_set_text(ime_en_label, "EN");
    lv_obj_set_pos(ime_en_label, 66, 45);

    widget_host_status_init();

    return 0;
}
