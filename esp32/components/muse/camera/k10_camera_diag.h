#pragma once

/* Forensic JPEG dump for the K10 camera (build-time switch, off by default).
 *
 * Turn K10_CAMERA_JPEG_DUMP on in one forensic build only. It copies the exact
 * JPEG that is about to be displayed and sent to Muse to the console as base64,
 * so the log then holds a personal photo: keep it for the investigation, never
 * publish it, and turn the switch back off afterwards.
 *
 * Records, one line each, printed with printf so the log buffer cannot cut
 * them (no log prefix, so the parser sees the bare record):
 *   JPGDUMP-BEGIN total=<bytes> chunks=<n> chunk=<bytes> crc32=<8 hex>
 *   JPGDUMP <index>/<chunks> <bytes> <base64>
 *   JPGDUMP-END total=<bytes> chunks=<n> crc32=<8 hex>
 * base64 uses the standard alphabet with '=' padding; crc32 is the standard
 * reflected CRC-32 (zlib) over the whole JPEG.
 * tools/k10_jpeg_dump_extract.py reassembles it and rejects a missing,
 * duplicated or reordered chunk, bad base64, a length that disagrees with the
 * records, or a CRC mismatch.
 *
 * Cost: no allocation (a 129 byte base64 buffer on the caller's stack, well
 * into K10_CAMERA_WORKER_STACK) and the console time it takes to print, which
 * is why it must not be enabled in a normal build.
 */

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#ifndef K10_CAMERA_JPEG_DUMP
#define K10_CAMERA_JPEG_DUMP 0
#endif

/* Raw bytes per record: 96 encodes to exactly 128 base64 characters. */
#define K10_CAMERA_DUMP_CHUNK 96
/* Console rate used only to report how long the dump occupies the wire. */
#define K10_CAMERA_DUMP_BAUD 115200

#if K10_CAMERA_JPEG_DUMP

/* Standard reflected CRC-32, the same value zlib.crc32() returns. */
static inline uint32_t k10_camera_dump_crc32(const uint8_t *data, size_t len)
{
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (0xEDB88320u & (uint32_t)-(int32_t)(crc & 1u));
    }
    return ~crc;
}

/* out must hold 4 * ((len + 2) / 3) + 1 bytes; returns the characters written. */
static inline size_t k10_camera_dump_base64(const uint8_t *in, size_t len, char *out)
{
    static const char alphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t i = 0, o = 0;
    while (i + 3 <= len) {
        uint32_t v = ((uint32_t)in[i] << 16) | ((uint32_t)in[i + 1] << 8) | in[i + 2];
        out[o++] = alphabet[(v >> 18) & 63u];
        out[o++] = alphabet[(v >> 12) & 63u];
        out[o++] = alphabet[(v >> 6) & 63u];
        out[o++] = alphabet[v & 63u];
        i += 3;
    }
    if (len - i == 1) {
        uint32_t v = (uint32_t)in[i] << 16;
        out[o++] = alphabet[(v >> 18) & 63u];
        out[o++] = alphabet[(v >> 12) & 63u];
        out[o++] = '=';
        out[o++] = '=';
    } else if (len - i == 2) {
        uint32_t v = ((uint32_t)in[i] << 16) | ((uint32_t)in[i + 1] << 8);
        out[o++] = alphabet[(v >> 18) & 63u];
        out[o++] = alphabet[(v >> 12) & 63u];
        out[o++] = alphabet[(v >> 6) & 63u];
        out[o++] = '=';
    }
    out[o] = '\0';
    return o;
}

/* Prints one complete dump and returns how long it took, in microseconds.
 * now_us is esp_timer_get_time; the wire time the console still needs after
 * this returns is longer and is estimated by the caller. */
static inline int64_t k10_camera_dump_jpeg(const uint8_t *jpeg, size_t len,
                                           int64_t (*now_us)(void))
{
    if (!jpeg || !len) return 0;
    const uint32_t crc = k10_camera_dump_crc32(jpeg, len);
    const size_t chunks = (len + K10_CAMERA_DUMP_CHUNK - 1) / K10_CAMERA_DUMP_CHUNK;
    const int64_t start = now_us ? now_us() : 0;
    char b64[4 * ((K10_CAMERA_DUMP_CHUNK + 2) / 3) + 1];
    printf("JPGDUMP-BEGIN total=%u chunks=%u chunk=%u crc32=%08lx\n",
           (unsigned)len, (unsigned)chunks, (unsigned)K10_CAMERA_DUMP_CHUNK,
           (unsigned long)crc);
    for (size_t i = 0; i < chunks; ++i) {
        const size_t off = i * K10_CAMERA_DUMP_CHUNK;
        size_t n = len - off;
        if (n > K10_CAMERA_DUMP_CHUNK) n = K10_CAMERA_DUMP_CHUNK;
        k10_camera_dump_base64(jpeg + off, n, b64);
        printf("JPGDUMP %04u/%04u %u %s\n", (unsigned)i, (unsigned)chunks,
               (unsigned)n, b64);
    }
    printf("JPGDUMP-END total=%u chunks=%u crc32=%08lx\n",
           (unsigned)len, (unsigned)chunks, (unsigned long)crc);
    fflush(stdout);
    return now_us ? now_us() - start : 0;
}

#else

/* Compiled out: the call stays in the caller, the dump does not exist. */
static inline int64_t k10_camera_dump_jpeg(const uint8_t *jpeg, size_t len,
                                           int64_t (*now_us)(void))
{
    (void)jpeg; (void)len; (void)now_us;
    return 0;
}

#endif
