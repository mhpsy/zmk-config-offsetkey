/*
 * Copyright (c) 2024 The ZMK Contributors
 *
 * SPDX-License-Identifier: MIT
 */

#include <zephyr/kernel.h>

#include <zephyr/logging/log.h>
LOG_MODULE_DECLARE(zmk, CONFIG_ZMK_LOG_LEVEL);

#include <zmk/display.h>
#include <zmk/event_manager.h>
#include <zmk/events/hid_indicators_changed.h>
#include <zmk/hid_indicators.h>

#include "hid_indicators.h"

/* HID LED page usages 1..5 map to bits 0..4 of the indicators byte. */
#define LED_CLCK 0x02
#define LED_KANA 0x10

/*
 * The host mirrors its input-method state onto the Kana LED (see the
 * ime-kana-led service on the PC): on = Chinese, off = English.
 */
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

enum hid_indicators_child {
    child_ime_zh,
    child_ime_en,
    child_caps,
};

struct hid_indicators_state {
    uint8_t hid_indicators;
};

static sys_slist_t widgets = SYS_SLIST_STATIC_INIT(&widgets);

static void set_hidden(lv_obj_t *obj, bool hidden) {
    if (hidden) {
        lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_clear_flag(obj, LV_OBJ_FLAG_HIDDEN);
    }
}

/*
 * The host compositor rewrites every keyboard LED on key presses, which clears
 * Kana until the ime-kana-led service puts it back a moment later. Switching to
 * Chinese is shown at once, but a switch to English only counts once Kana has
 * stayed off for IME_OFF_DELAY_MS, so those blips never reach the screen.
 */
#define IME_OFF_DELAY_MS 300

static lv_timer_t *ime_off_timer;
static lv_obj_t *ime_off_widget;
static bool ime_shows_chinese;

static void show_ime(lv_obj_t *widget, bool chinese) {
    ime_shows_chinese = chinese;
    set_hidden(lv_obj_get_child(widget, child_ime_zh), !chinese);
    set_hidden(lv_obj_get_child(widget, child_ime_en), chinese);
}

static void ime_off_timer_cb(lv_timer_t *timer) {
    lv_timer_pause(timer);
    show_ime(ime_off_widget, false);
}

static void set_hid_indicators(lv_obj_t *widget, struct hid_indicators_state state) {
    bool chinese = state.hid_indicators & LED_KANA;

    if (chinese) {
        lv_timer_pause(ime_off_timer);
        show_ime(widget, true);
    } else if (ime_shows_chinese) {
        ime_off_widget = widget;
        lv_timer_reset(ime_off_timer);
        lv_timer_resume(ime_off_timer);
    } else {
        show_ime(widget, false);
    }

    /* Num Lock is permanently on for most hosts and Scroll Lock is irrelevant,
     * so Caps Lock is the only lock worth screen space. */
    lv_label_set_text(lv_obj_get_child(widget, child_caps),
                      (state.hid_indicators & LED_CLCK) ? "CAPS" : "");
}

void hid_indicators_update_cb(struct hid_indicators_state state) {
    struct zmk_widget_hid_indicators *widget;
    SYS_SLIST_FOR_EACH_CONTAINER(&widgets, widget, node) { set_hid_indicators(widget->obj, state); }
}

static struct hid_indicators_state hid_indicators_get_state(const zmk_event_t *eh) {
    return (struct hid_indicators_state) {
        .hid_indicators = zmk_hid_indicators_get_current_profile(),
    };
}

ZMK_DISPLAY_WIDGET_LISTENER(widget_hid_indicators, struct hid_indicators_state,
                            hid_indicators_update_cb, hid_indicators_get_state)

ZMK_SUBSCRIPTION(widget_hid_indicators, zmk_hid_indicators_changed);

int zmk_widget_hid_indicators_init(struct zmk_widget_hid_indicators *widget, lv_obj_t *parent) {
    widget->obj = lv_obj_create(parent);
    lv_obj_set_size(widget->obj, 62, 12);

    lv_obj_t *ime_zh = lv_img_create(widget->obj);
    lv_img_set_src(ime_zh, &ime_zh_icon);
    lv_obj_align(ime_zh, LV_ALIGN_TOP_LEFT, 2, 0);

    lv_obj_t *ime_en = lv_label_create(widget->obj);
    lv_label_set_text(ime_en, "EN");
    lv_obj_align(ime_en, LV_ALIGN_TOP_LEFT, 1, 2);

    lv_obj_t *caps = lv_label_create(widget->obj);
    lv_label_set_text(caps, "");
    lv_obj_align(caps, LV_ALIGN_TOP_LEFT, 24, 2);

    ime_off_timer = lv_timer_create(ime_off_timer_cb, IME_OFF_DELAY_MS, NULL);
    lv_timer_pause(ime_off_timer);

    sys_slist_append(&widgets, &widget->node);

    widget_hid_indicators_init();

    return 0;
}

lv_obj_t *zmk_widget_hid_indicators_obj(struct zmk_widget_hid_indicators *widget) {
    return widget->obj;
}
