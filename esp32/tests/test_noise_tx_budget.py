#!/usr/bin/env python3
"""Host-side check of the small-send DMA budget (no board, no IDF build).

The firmware decides whether one control send may start from a total-free
budget derived from the bytes it is about to send. Those numbers and the three
call sites that must agree with them cannot be exercised without a board, so
this test pins them two ways:

  1. it re-evaluates the budget formula against the acceptance matrix, taking
     the constants out of the shipped sources (so drift fails here), and
  2. it asserts that the result-queue boundary, the per-chunk gate and the
     held-message log all use that same budget, and that the 8 KiB batch path
     still uses the original 16 KiB reserve.

It mirrors the arithmetic; it does not compile the C++. Run:
    python tests/test_noise_tx_budget.py
"""

import pathlib
import re
import sys

MAIN = pathlib.Path(__file__).resolve().parent.parent / "main"
TUNNEL_H = (MAIN / "noise_tunnel_internal.h").read_text(encoding="utf-8")
TUNNEL_CPP = (MAIN / "noise_tunnel.cpp").read_text(encoding="utf-8")
CONTROL_CPP = (MAIN / "noise_control.cpp").read_text(encoding="utf-8")

failures = []


def check(name, ok, detail=""):
    if ok:
        print("PASS %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def value_of(expr):
    try:
        return eval(expr)
    except SyntaxError:
        # A per-session ternary: the largest arm is the chunk size to bound.
        return max(int(tok) for tok in re.findall(r"[0-9]+", expr))


def define(text, name):
    """Integer value of '#define NAME (expr)' or 'constexpr ... NAME = expr;'."""
    for line in text.splitlines():
        line = line.split("//")[0].rstrip()
        if line.startswith("#define " + name) and line[len(name) + 8:len(name) + 9].isspace():
            expr = line[len(name) + 8:].strip()
            if expr.startswith("(") and expr.endswith(")"):
                expr = expr[1:-1]
            return value_of(expr)
        marker = " " + name + " = "
        if marker in line and line.endswith(";"):
            return value_of(line.split(marker, 1)[1].rstrip(";").strip())
    raise AssertionError("missing definition of %s" % name)


# ---- 1. the shipped constants ------------------------------------------------
reserve = define(TUNNEL_H, "NOISE_TX_DMA_RESERVE_BYTES")
small_chunk = define(TUNNEL_H, "NOISE_TX_DMA_SMALL_CHUNK_BYTES")
small_reserve = define(TUNNEL_H, "NOISE_TX_DMA_SMALL_RESERVE_BYTES")
contiguous = define(TUNNEL_CPP, "NOISE_TX_DMA_CONTIGUOUS_BYTES")
batch = define(TUNNEL_CPP, "TUN_MAX_MSG_BYTES")
ctrl_chunk_max = define(CONTROL_CPP, "CTRL_BODY_CHUNK_MAX")

check("batch reserve is still 16 KiB", reserve == 16 * 1024, reserve)
check("batch payload is still 8 KiB", batch == 8192, batch)
check("contiguous AES floor is still 2 KiB", contiguous == 2 * 1024, contiguous)
check("small chunk is 2 KiB", small_chunk == 2 * 1024, small_chunk)
check("small reserve == 2 * small chunk + AES floor",
      small_reserve == 2 * small_chunk + contiguous, small_reserve)
check("small chunk <= transport chunk", ctrl_chunk_max >= small_chunk, ctrl_chunk_max)
check("control chunk minimum is the small chunk",
      "NOISE_TX_DMA_SMALL_CHUNK_BYTES" in
      re.search(r"^#define CTRL_BODY_CHUNK_MIN.*$", CONTROL_CPP, re.MULTILINE).group(0),
      "CTRL_BODY_CHUNK_MIN must alias the small chunk")

# The formula itself must keep the shape the test below re-evaluates.
body = TUNNEL_CPP[TUNNEL_CPP.index("tx_burst_need(size_t bytes)"):]
body = body[:body.index("static_assert")]
check("formula keeps the full-batch branch", "bytes >= TUN_MAX_MSG_BYTES" in body)
check("formula scales by 2 and adds the AES floor",
      "bytes * 2 + NOISE_TX_DMA_CONTIGUOUS_BYTES" in body)
check("formula floors at the small reserve",
      "NOISE_TX_DMA_SMALL_RESERVE_BYTES" in body)
check("formula caps at the batch reserve (never stricter than a full batch)",
      "scaled >= NOISE_TX_DMA_RESERVE_BYTES" in body)


def burst_need(nbytes):
    """Mirror of noise_tunnel.cpp tx_burst_need()."""
    if nbytes >= batch:
        return reserve
    scaled = nbytes * 2 + contiguous
    if scaled >= reserve:
        return reserve
    return max(scaled, small_reserve)


# ---- 2. the acceptance matrix ------------------------------------------------
# The call case this fixes: a Live call leaves 14183 B free and 10240 B largest.
CALL_FREE = 14183
CALL_LARGEST = 10240

check("full 8 KiB batch still needs the 16 KiB reserve",
      burst_need(batch) == reserve == 16384, burst_need(batch))
check("a full batch does NOT fit the call case (protection kept)",
      CALL_FREE < burst_need(batch), burst_need(batch))
check("one small chunk fits the call case",
      CALL_FREE >= burst_need(small_chunk), burst_need(small_chunk))
check("one small chunk fits the call case with the AES floor too",
      CALL_LARGEST >= contiguous and CALL_FREE >= burst_need(small_chunk))
check("a one-byte ping fits the call case",
      CALL_FREE >= burst_need(1) and CALL_LARGEST >= contiguous, burst_need(1))
check("a one-byte ping still needs a real margin (not zero)",
      burst_need(1) == small_reserve, burst_need(1))
check("zero free never sends",
      0 < burst_need(1) and 0 < burst_need(small_chunk) and 0 < burst_need(batch))
check("just under the small reserve still refuses",
      small_reserve - 1 < burst_need(small_chunk), burst_need(small_chunk))
check("monotonic in payload size",
      all(burst_need(a) <= burst_need(b)
          for a, b in zip(range(0, 9000, 7), range(7, 9007, 7))))
check("never weaker than the batch rule for the same size",
      all(burst_need(n) >= 2 * n for n in range(0, batch)))
check("stricter than 2n for every sub-batch size that matters",
      all(burst_need(n) > 2 * n for n in range(1, batch)))

# ---- 3. every gate uses the same budget --------------------------------------
def region(text, start, end, name):
    i = text.index(start)
    j = text.index(end, i)
    check("found region %s" % name, j > i)
    return text[i:j]


chunk_gate = region(CONTROL_CPP, "Recheck the send budget before EVERY chunk",
                    "const uint8_t *data", "per-chunk gate")
check("per-chunk gate uses the budget, not the bare 16 KiB reserve",
      "noise_tx_has_burst_headroom(" in chunk_gate
      and "noise_tx_has_dma_headroom(" not in chunk_gate)
check("per-chunk gate falls back to the small chunk",
      "chunk_max = CTRL_BODY_CHUNK_MIN" in chunk_gate)
check("per-chunk gate re-checks after the fallback",
      chunk_gate.count("noise_tx_has_burst_headroom(") == 2)
check("per-chunk gate is inside the TLS-only path",
      "tx_needs_dma_reserve<Session>::value" in chunk_gate)

dequeue = region(CONTROL_CPP, "Dequeue once even the small-send budget",
                 "xQueueReceive(s_result_q", "dequeue gate")
check("result dequeue uses the small-send budget",
      "noise_tx_has_burst_free(CTRL_BODY_CHUNK_MIN" in dequeue)
check("result dequeue keeps the BLE exemption",
      "tx_needs_dma_reserve<Session>::value" in dequeue)

held = region(CONTROL_CPP, "The same budget the dequeue and per-chunk gates use",
              "int64_t now = esp_timer_get_time();", "held log")
check("held log uses the same budget as the gates",
      "noise_tx_has_burst_headroom(CTRL_BODY_CHUNK_MIN" in held)
check("held log prints the requirement it actually checked",
      "(unsigned)dma_need" in CONTROL_CPP and
      "sending needs %u" in CONTROL_CPP)

ping = region(TUNNEL_CPP, "The ping seals through the same AES DMA path as data",
              "s_last_ping_us = now;", "tunnel ping")
check("ping is not gated on the batch margin",
      "noise_tx_has_burst_headroom(1" in ping
      and "noise_tx_has_dma_headroom(" not in ping)

batch_site = region(TUNNEL_CPP, "if (!noise_tx_has_dma_headroom(&dma_free)) {",
                    "}", "tunnel batch send")
check("8 KiB tunnel batches keep the original reserve",
      "noise_tx_has_dma_headroom(&dma_free)" in batch_site)

check("BLE session keeps its exemption from the reserve",
      re.search(r"struct tx_needs_dma_reserve<BleSessionOut> \{\s*"
                r"static constexpr bool value = false;", CONTROL_CPP) is not None)
check("no control path gained a message drop/deadline",
      "json_send_status::Dropped" not in CONTROL_CPP)

# ---- 4. prefix and last-chunk boundaries ------------------------------------
def framed(total, chunk_max, free):
    """The stream a receiver reassembles: [u32-LE len][json] with exact chunks."""
    wire = bytearray()
    offset = 0
    prefix_sent = False
    for _ in range(10000):
        prefix_len = 0 if prefix_sent else 4
        chunk = chunk_max
        n = total - offset
        if n > chunk - prefix_len:
            n = chunk - prefix_len
        if burst_need(prefix_len + n) > free and chunk > small_chunk:
            chunk = small_chunk
            n = total - offset
            if n > chunk - prefix_len:
                n = chunk - prefix_len
        if burst_need(prefix_len + n) > free:
            return None
        if prefix_len:
            wire += total.to_bytes(4, "little")
        wire += bytes([(offset + i) & 0xFF for i in range(n)])
        offset += n
        prefix_sent = True
        if offset == total:
            return bytes(wire)
    raise AssertionError("chunk loop did not terminate")


for total in (0, 1, 3, 4, 5, 2047, 2048, 2049, 8187, 8188, 8189, 8192, 8193,
              92000):
    for free in (CALL_FREE, reserve, reserve + 4096):
        wire = framed(total, ctrl_chunk_max, free)
        if wire is None:
            check("drain %d bytes at %d free" % (total, free), False, "pending")
            continue
        ok = (len(wire) == total + 4
              and wire[:4] == total.to_bytes(4, "little")
              and wire[4:] == bytes([i & 0xFF for i in range(total)]))
        check("drain %d bytes at %d free reassembles byte-exactly"
              % (total, free), ok, len(wire))

# The last chunk ends exactly at the message end, never past it.
for total in (1, 2048, 8192, 8193, 92000):
    wire = framed(total, ctrl_chunk_max, CALL_FREE)
    check("no overrun at %d bytes" % total,
          wire is not None and len(wire) == total + 4)

print()
if failures:
    print("%d check(s) FAILED: %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
print("all checks passed")
