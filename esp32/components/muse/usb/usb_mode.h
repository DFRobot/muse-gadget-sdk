#pragma once
#include <stdbool.h>

/* RAM-only K10 configuration gate; the normal wired console stays available. */
bool muse_usb_mode_request(void);
bool muse_usb_mode_enabled(void);
const char *muse_usb_mode_name(void);

/* Physical serial task only; one complete line without the leading >. */
bool muse_usb_command(const char *line);
