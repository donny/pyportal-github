# Updating the ESP32 Wi-Fi Firmware

The PyPortal's Wi-Fi is provided by an on-board **ESP32** running Adafruit's
`nina-fw`, which is **separate** from CircuitPython. Older PyPortals shipped
with firmware so old (e.g. **1.2.2**) that it cannot complete a modern TLS
handshake — Wi-Fi association works, but every HTTPS request fails with:

```
Expected 01 but got 00
```

Updating to **nina-fw 1.7.1 or later** fixes HTTPS. This project was developed
against **3.3.0**.

> **There is no HTTP workaround here.** GitHub's API is served **only** over
> HTTPS, so unlike some APIs you cannot fall back to plain `http://`. If your
> board fails the TLS handshake, updating the ESP32 firmware is **required**.

---

## What you need

1. **Passthrough firmware** for the PyPortal (turns the SAMD51 into a
   USB→ESP32 bridge): `PyPortal_M4_ESP_32_Passthrough_TinyUSB_2023_07_30.uf2`,
   from Adafruit's guide (see link below).
2. **New ESP32 firmware:** the latest `NINA_ADAFRUIT-esp32-*.bin` from the
   [nina-fw releases](https://github.com/adafruit/nina-fw/releases). Use the
   plain `esp32` variant (not `fruitjam_c6`).
3. **Your CircuitPython `.uf2`** to reinstall afterward.
4. **esptool** on your computer (`pip install esptool`, or your distro's
   package). This project was flashed with esptool **4.7.0**.

## Procedure (command-line, Linux)

1. **Load the passthrough firmware.** Double-tap reset to get the `PORTALBOOT`
   drive, then drag the PyPortal passthrough `.uf2` onto it. The screen goes
   dark — this is normal; the board is now a USB→ESP32 bridge.

2. **Flash the ESP32.** The PyPortal passthrough does **not** support esptool's
   auto reset-into-bootloader, and the packaged esptool on some distros is
   missing its stub-flasher data, so use `--before no_reset --after no_reset`
   **and** `--no-stub`:

   ```bash
   esptool --port /dev/ttyACM0 --before no_reset --after no_reset \
           --baud 115200 --no-stub \
           write_flash 0x0 NINA_ADAFRUIT-esp32-3.3.0.bin
   ```

   > On some systems the command is `esptool.py` instead of `esptool`.
   > At 115200 baud with `--no-stub`, a ~1.3 MB image takes several minutes.
   > Wait for `Hash of data verified.`

3. **Reinstall CircuitPython.** Double-tap reset to get `PORTALBOOT` again and
   drag your CircuitPython `.uf2` onto it. Your `CIRCUITPY` files
   (`code.py`, `lib/`, `settings.toml`) survive the firmware reflash.

4. **Verify.** The version can be read in CircuitPython:

   ```python
   from adafruit_esp32spi import adafruit_esp32spi
   from digitalio import DigitalInOut
   import board
   esp = adafruit_esp32spi.ESP_SPIcontrol(
       board.SPI(), DigitalInOut(board.ESP_CS),
       DigitalInOut(board.ESP_BUSY), DigitalInOut(board.ESP_RESET))
   print(esp.firmware_version)
   ```

## Web-based alternative

Adafruit's [WebSerial ESPTool](https://adafruit.github.io/Adafruit_WebSerial_ESPTool/)
(Chrome/Edge) flashes without installing esptool: enable **"No reset for
Passthrough updates"**, connect at 115200, set offset **`0x0`**, choose the
`.bin`, and program. Do the passthrough load (step 1) and CircuitPython
reinstall (step 3) the same way.

## Reference

- Adafruit guide: **Upgrading AirLift ESP32 Firmware** —
  <https://learn.adafruit.com/upgrading-esp32-firmware>
