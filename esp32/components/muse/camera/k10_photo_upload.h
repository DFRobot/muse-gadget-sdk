#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool k10_photo_upload(const char *base64, size_t len, int64_t deadline_us,
                      bool (*authorized)(void), char message_id[80]);
