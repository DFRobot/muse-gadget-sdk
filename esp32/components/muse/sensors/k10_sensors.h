#pragma once
#include <stddef.h>
#include <stdbool.h>
#include "cJSON.h"
#include "driver/i2c_master.h"

#ifdef __cplusplus
extern "C" {
#endif
void k10_sensors_start(i2c_master_bus_handle_t bus);
cJSON *k10_sensors_command(void);
void k10_lamp_init(void);
void k10_lamp_call(bool live);
void k10_lamp_heard(const char *text);
cJSON *k10_lamp_command(const char *command);
const char *k10_sensors_description(void);
#ifdef __cplusplus
}
#endif
