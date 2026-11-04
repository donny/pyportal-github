# Hardware Notes

Everything this project uses is built into the PyPortal — no wiring required.

## Display

- 3.2" 320×240 **TFT LCD** (ILI9341 driver), LED backlight.
- It is an LCD, **not** an OLED, so there is no permanent burn-in. The main
  long-term wear item is the LED backlight, which is why this project uses an
  adaptive backlight and blanks the screen overnight.
- Backlight is controlled in software via `board.DISPLAY.brightness` (0.0–1.0).
- The screen is split into two 120-pixel bands, one per account. Each
  band's heatmap is a single `displayio.Bitmap` with a 6-entry palette (one
  transparent entry for the gaps, five contribution levels). At 38 weeks it
  is 303×55 pixels; the cell size follows the `WEEKS` setting. Cells are
  filled with `bitmaptools.fill_region` when available, which keeps a full
  redraw well under a second. With two accounts the board has about 70 KB of
  RAM free after a refresh.

## Touchscreen

- The display is a **resistive touchscreen** covering the full 320×240 area —
  no separate controller chip; it's read directly from four analog pins
  (`board.TOUCH_XL`, `board.TOUCH_XR`, `board.TOUCH_YD`, `board.TOUCH_YU`).
- Driver: `adafruit_touchscreen`. Usage:

  ```python
  import board, adafruit_touchscreen
  ts = adafruit_touchscreen.Touchscreen(
      board.TOUCH_XL, board.TOUCH_XR, board.TOUCH_YD, board.TOUCH_YU,
      calibration=((5200, 59000), (5800, 57000)),
      size=(320, 240))
  point = ts.touch_point   # (x, y, pressure) while pressed, else None
  ```

- This project only cares *whether* the screen is being touched (to switch
  between the activity and details views), so the calibration accuracy doesn't
  matter much — any press returns a non-`None` point. The
  `((5200, 59000), (5800, 57000))` values are the standard PyPortal profile
  from Adafruit's examples; adjust them only if you later want accurate touch
  coordinates.

## Light sensor

- Ambient light sensor on `board.LIGHT`, read with `analogio.AnalogIn`.
- Returns roughly `0` (dark) to `65535` (bright). Used to scale the backlight.

## Onboard temperature sensor (unused)

- The regular PyPortal has an onboard **ADT7410** temperature sensor on I²C,
  but this project does **not** use it, so its driver libraries
  (`adafruit_adt7410`, `adafruit_register`) are not required. Leave them out
  of `lib/` to save space.

## ESP32 Wi-Fi co-processor

- Wi-Fi is handled by an on-board **ESP32** running Adafruit's `nina-fw`,
  talked to over SPI via `adafruit_esp32spi`.
- The ESP32 firmware is **separate** from CircuitPython and must be new enough
  for modern TLS. Old firmware (e.g. 1.2.2) fails HTTPS with
  `Expected 01 but got 00`. Use **1.7.1 or later** (developed on 3.3.0).
- See [FIRMWARE.md](FIRMWARE.md) to update it.

## Clock

- The PyPortal has no battery-backed real-time clock, and on this nina-fw
  build the ESP32's SNTP time (`esp.get_time()`) raises an error, so the
  program takes the time from the `Date` header GitHub sends with every
  response and extrapolates with `time.monotonic()` between refreshes. The
  clock is kept in UTC and shifted by `UTC_OFFSET_HOURS` for everything the
  user sees: the date, the streak countdown, and night blanking.

## Board identification

```
Adafruit CircuitPython 10.2.1 on 2026-05-12; Adafruit PyPortal with samd51j20
Board ID: pyportal
```
