<!--
Copyright (c) Meta Platforms, Inc. and affiliates.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
-->

# DFRobot UNIHIKER K10 Full

The K10 Full firmware targets the UNIHIKER K10: ESP32-S3, 16 MB flash, 8 MB octal
PSRAM and a 2.8-inch 240x320 ILI9341 display. This port uses the SDK's existing
pairing, Wi-Fi, voice-input, reply-caption and menu flows.

- [Product and purchase page](https://www.dfrobot.com/product-2904.html)
- [Global distributors](https://www.unihiker.com/distributors)
- [DFRobot Arduino sources](https://github.com/DFRobot/framework-arduinounihiker)
- [Hardware schematic](https://www.unihiker.com/wiki/K10/HardwareReference/img/hardwarereference_onboard/UnihikerK10Schematic.pdf)

## Included functionality

- Phone pairing and Wi-Fi through the Muse app.
- Animated display and text replies.
- Hold A for a voice note, tap A to start or end a call, or enable **Wake word** and say “Hey Muse” for a hands-free Wi-Fi call.
- ES7243E microphone and NS4168 speaker drivers using the existing audio path.
- Three RGB LEDs for setup, connection, recording, thinking and errors.


## What changed in K10 Full?

This guide uses the K10 board profile **plus the wake-word overlay**. The board profile alone enables real-time voice but omits wake-word support. The table compares this build with the [previous Full guide at `1a5e75d`](https://github.com/DFRobot/muse-gadget-sdk/blob/1a5e75d9188b2f486c01c4b0fee9510c9a3304d5/esp32/devices/dfrobot-unihiker-k10.md).

| Task | Full at `1a5e75d` | Full with wake word |
|---|---|---|
| Talk to Muse | Hold A to record and release to send a voice note. | Tap A to call, hold A for a note or say “Hey Muse” with **Wake word** on. Press A to hang up. |
| Get a reminder | High humidity triggers a message to Muse. | Enable **Light care** and set **Low light lux**. After three seconds below the threshold, K10 asks Muse for a spoken check-in. |
| Answer a reminder | Send a new voice note. | When the spoken check-in finishes, K10 starts a call without a second greeting. The call ends if no speech is detected within 30 seconds of connection. |
| Control a desk lamp | No dedicated P0 lamp commands. | Ask during a live call to turn the lamp on or off. Muse can also query the output state. |
| Use the camera | Ask Muse to identify an object. | Capture and share a photo, display it full-screen and return to the photo during a call. |

### Try the desk lamp

Connect a compatible active-high relay module to P0 (GPIO1). The output starts low. Low light alone never turns the lamp on. In a live call, say “帮我开灯” or “帮我关灯”. The firmware requires a matching recent voice request before it accepts `desk_lamp.on` or `desk_lamp.off`. The lamp stays on after hang-up until switched off or the board restarts. `desk_lamp.status` reports the GPIO output, not a measurement of the lamp.

If Muse sends a command before the speech transcript arrives, K10 rejects it. Repeat the request once the call is ready. To trigger another check-in, restore the light above the reset level (1.2 × threshold + 10 lux), then dim it again.


## Build and flash

Use ESP-IDF v6.0.3 and run commands from `esp32/`. The included USB data cable
connects to the ESP32-S3's native USB Serial/JTAG (`303a:1001`). Several ESP32
boards share that ID; verify the board and port before flashing.

Start with a fresh build directory. Use the same wake-word configuration for setup, build and flash. After configuration, check `build-muse-dfrobot-unihiker-k10-wakeword/sdkconfig` for both settings:

```ini
CONFIG_MUSE_REALTIME_VOICE=y
CONFIG_MUSE_WAKEWORD_ENABLE=y
```

If **Wake word** is missing, check the build configuration before troubleshooting pairing. The Bluetooth audio server is off in this build; calls use Wi-Fi.

### 1. Configure your SDK Token

Get a Muse Gadgets SDK Token from
[Muse Gadgets](https://gadgets.muse.ai/settings/sdk-tokens). Either set it in
the build configuration, as below, or flash without one and send it over the
serial console afterwards (`>sdk_token=mgst_…`, see the
[SDK instructions](../README.md)). You do not need to edit any C source file.

To set it in the build configuration, run the following command on one line in
an activated ESP-IDF terminal (Windows, macOS or Linux):

```sh
idf.py -B build-muse-dfrobot-unihiker-k10-wakeword -DIDF_TARGET=esp32s3 -DSDKCONFIG=build-muse-dfrobot-unihiker-k10-wakeword/sdkconfig "-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;devices/sdkconfig.muse;devices/sdkconfig.muse-dfrobot-unihiker-k10;devices/sdkconfig.muse-wakeword" menuconfig
```

Open **ESP32 Device SDK > Muse Gadgets SDK token**, enter your Token, save,
and exit. The setting is stored in the ignored file
`build-muse-dfrobot-unihiker-k10-wakeword/sdkconfig`. If editing that generated file
directly, replace the placeholder below with your own Token:

```ini
CONFIG_GADGET_SDK_TOKEN="mgst_YOUR_TOKEN"
```

A Token set this way is embedded in the application binary. Keep it out of
board overlays and commits, and keep binaries containing your personal Token
private. A build without a Token compiles with a warning and needs one sent
over serial before it can pair.

For a build without a Token, K10 shows **USB / Set SDK Token first.**
After flashing, open the [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/)
in desktop Chrome or Edge. Enter your SDK Token, skip **Connect & install**,
expand **Already installed?** and choose **Send token to gadget**. Select
the K10 port. The board restarts after accepting the token. Pair and set up
Wi-Fi in the Muse app. Restart to leave manual **USB mode**.

With playback enabled and no custom speech key saved, K10 requests Muse
audio for voice notes. Captions remain available if audio is missing.
Playback of every message in a multi-message reply is still under test.
Live calls use Muse audio directly. Never share a configured flash dump.

### 2. Build

On Linux or macOS, use the existing helper:

```sh
MUSE_WAKEWORD=1 tools/muse/board.sh build k10
```

On Windows, run this command on one line in an activated IDF PowerShell:

```powershell
idf.py -B build-muse-dfrobot-unihiker-k10-wakeword -DIDF_TARGET=esp32s3 -DSDKCONFIG=build-muse-dfrobot-unihiker-k10-wakeword/sdkconfig "-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;devices/sdkconfig.muse;devices/sdkconfig.muse-dfrobot-unihiker-k10;devices/sdkconfig.muse-wakeword" build
```

### 3. Flash

On Linux or macOS:

```sh
MUSE_WAKEWORD=1 tools/muse/board.sh flash k10 YOUR_PORT
```

For manual flashing, run the same `idf.py` arguments with `-p YOUR_PORT flash`
in place of `build`. If the device does not enter the bootloader, hold BOOT,
press RESET, then release BOOT. After flashing, release BOOT and press RESET
once to boot normally. Flashing from another firmware may require backing up
its data and clearing its previous partition layout. Reflashing Muse preserves
NVS. See the [SDK flashing instructions](../README.md).

## Use

Enable Developer mode in the Muse phone app, add K10, press A to confirm pairing and configure Wi-Fi. Wait for K10 to connect. The controls below refer to the build above, not the older v0.1.0 download.

| Action | Controls |
|---|---|
| Send a voice note | From the awake home screen, hold A while speaking and release to send. |
| Start or end a call | Tap A on the awake home screen. Press A again to hang up. Works with **Wake word** on or off. |
| Change settings | Press B to open the menu. Tap A to move up or B to move down. Hold A for the previous value or B for the next value. The action fires once at 600 ms, without waiting for release. For actions, hold B to select or hold A to go back. |
| Turn pages | Each fixed page holds up to five items. Tap B after the last item to select the first item on the next page. Tap A at the top to go back to the previous page’s last item. |
| Set playback volume | **Volume** controls speech and notification sounds together. 0–50% maps to the original 0–100% range. Above 50%, base volume stays at maximum and only the boost increases, up to +18 dB; microphone sensitivity is separate. |
| Leave settings | Press A and B together from any menu page, including the reset confirmation. In active USB setup, restart to exit. |
| Start a hands-free call | Set **Wake word** to **On**, exit the menu and say “Hey Muse”. Wait for the call to connect, then speak without holding A. |
| End a hands-free call | Press A during the call. |

**Call greeting** controls the opening greeting; it does not start a call. Wi-Fi and hands-free echo cancellation are enabled at startup. Turning **Wake word** off stops wake-word listening; tap A to start a call even when listening is off.

The three menu pages are:

- **Settings**: Volume, Mic gain, Wake word, Call greeting, Auto-sleep.
- **Features**: Light care, Low light lux (50, 100, 200, 300, 500, 1000 or 2000 lux), Phone setup, USB mode.
- **System**: Status, Reset pairing (forgets Wi-Fi and pairing after confirmation), Screen off.

For a low-light check-in, set **Low light lux** and turn **Light care** on. This allows K10 to start a follow-up call with the microphone active after the spoken check-in. See [Try the desk lamp](#try-the-desk-lamp) for relay control and how to rearm the reminder.

RGB: breathing amber for setup/offline, breathing blue for pairing/connecting,
green for ready, blue for recording, breathing purple for thinking, and
breathing red for errors.

## Hardware and limits

| Device | Wiring |
|---|---|
| ILI9341 LCD | SPI MOSI21, SCLK12, CS14, DC13; no touch |
| XL9535 | I2C SDA47/SCL48, address 0x20 |
| Backlight / camera reset | Expander bits 0 / 1 |
| A / B | Expander bits 12 / 2, active low |
| ES7243E ADC | MCLK3, BCLK0, WS38, DIN39; address probed in 0x10–0x17 |
| NS4168 speaker | Shared I2S clocks, DOUT45 |
| WS2812 RGB | GPIO46, three LEDs, GRB |

BOOT/GPIO0 is an I2S clock, so use A for talking. Backlight control is on/off;
brightness percentages do not provide PWM dimming. Screen sleep can be woken
by A/B. There is no battery gauge.
