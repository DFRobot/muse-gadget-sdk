#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <math.h>

typedef struct {
    int64_t low_since_us;
    bool timing, latched;
    unsigned threshold;
} k10_light_policy_t;

static inline bool k10_light_policy_tick(k10_light_policy_t *p, bool enabled,
    bool fresh, double lux, unsigned threshold, bool idle, int64_t now)
{
    if (!enabled || threshold != p->threshold) {
        *p = (k10_light_policy_t){ .threshold = threshold };
        if (!enabled) return false;
    }
    if (!fresh || !isfinite(lux) || lux < 0 || now < 0) {
        p->timing = false;
        return false;
    }
    if (lux >= threshold + threshold / 5.0 + 10) {
        p->latched = false;
        p->timing = false;
        return false;
    }
    if (lux >= threshold) { p->timing = false; return false; }
    if (!idle) { p->timing = false; return false; }
    if (p->latched) return false;
    if (!p->timing) { p->timing = true; p->low_since_us = now; return false; }
    if (now - p->low_since_us < 3000000LL) return false;
    p->timing = false;
    p->latched = true;
    return true;
}
