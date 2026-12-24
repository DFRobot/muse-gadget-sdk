#pragma once
#include <stdbool.h>

void sdk_credentials_init(void);
void sdk_credentials_link_ready(void);

/* Serialize USB writes with setup. Successful restarts retain the gate. */
bool app_credentials_begin(void);
void app_credentials_end(void);
bool app_credentials_factory_locked(void);
