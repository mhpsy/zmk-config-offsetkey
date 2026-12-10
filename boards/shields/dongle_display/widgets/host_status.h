/*
 * SPDX-License-Identifier: MIT
 *
 * Status pushed from the host PC over a dedicated vendor ("raw") USB HID
 * interface: input method, workspace, focused app, CPU and memory load.
 * The sender is tools/host-status/offsetkey-host-status in this repo.
 */

#pragma once

#include <lvgl.h>
#include <zephyr/kernel.h>
#include <zmk/event_manager.h>

#define HOST_STATUS_REPORT_SIZE 32
#define HOST_STATUS_MAGIC 0x4F /* 'O' */
#define HOST_STATUS_WORKSPACE_LEN 3
#define HOST_STATUS_APP_LEN 14

/* Wire format of one 32-byte report (unused tail bytes are zero). */
struct host_status_report {
    uint8_t magic;
    uint8_t flags; /* bit 0: Chinese input active */
    uint8_t cpu;   /* percent */
    uint8_t mem;   /* percent */
    char workspace[HOST_STATUS_WORKSPACE_LEN];
    char app[HOST_STATUS_APP_LEN];
} __packed;

#define HOST_STATUS_FLAG_CHINESE BIT(0)

struct host_status_changed {
    bool valid; /* false: nothing heard from the host recently */
    bool chinese;
    uint8_t cpu;
    uint8_t mem;
    char workspace[HOST_STATUS_WORKSPACE_LEN + 1];
    char app[HOST_STATUS_APP_LEN + 1];
};

ZMK_EVENT_DECLARE(host_status_changed);

/* Creates the host widgets directly on the screen at their fixed positions. */
int zmk_widget_host_status_init(lv_obj_t *screen);
