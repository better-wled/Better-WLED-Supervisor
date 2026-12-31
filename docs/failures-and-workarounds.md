# Failures and workarounds

[Back to the README](../README.md) · [Full manual](../better_wled/DOCS.md)

Better WLED is made to keep you in control when something fails: the configuration is in Home Assistant, and a controller
in trouble gives up its LEDs before its connection. This page helps you to find out what is wrong, and what you can do without
taking a controller off the wall. It is about controllers with Better WLED's firmware.

## Find your problem

| What you see | Go to |
| --- | --- |
| It restarts again and again | [It keeps restarting](#it-keeps-restarting) |
| **Safe start** in the console, LEDs off | [Safe start](#safe-start) |
| It drops off the WiFi | [Weak or lost WiFi](#weak-or-lost-wifi) |
| Only the first few LEDs light up | [Some LEDs stay dark](#some-leds-stay-dark) |
| No LEDs light up, but the page works | [No LEDs light up](#no-leds-light-up) |
| LEDs stay off for a minute after a power cut | [Slow after a power cut](#slow-after-a-power-cut) |
| It was erased, or the board is dead | [Replace or restore a controller](#replace-or-restore-a-controller) |
| It has the wrong WiFi | [Wrong WiFi details](#wrong-wifi-details) |

## Look at the console first

Open the controller and choose the button next to **Info**. It works over WiFi. These lines matter most:

| Line | Meaning |
| --- | --- |
| **Started again: …** | Why it restarted, such as a crash or low voltage |
| **Last crash: …** | Where in the firmware it crashed. It is remembered until the power is cut. Copy it into a bug report |
| **Gentle start: …** | It failed before, so it uses less power while its WiFi starts |
| **Safe start: …** | It failed three times in a row, so its LEDs and other pins are off |

The messages **error 90** (crash) and **error 91** (low voltage) belong to these. **Error 8** during a safe start is harmless.

## It keeps restarting

Most often this is power. The WiFi radio needs the most current when it starts, so a weak supply fails right then, even with the LEDs
off.

What Better WLED does by itself:

1. **Gentle start** (ESP32), from the first crash or low voltage: the processor slows down while the radio starts, and the radio
   stays on when the WiFi is lost.
2. **Safe start**, after three failed starts: the pins are off and low voltage is ignored.

What you can do over WiFi:

- **Lower the current:** set a lower maximum under **Config > LED & Hardware**, no higher than your power supply can deliver.
- **Measure voltage** on the Firmware page shows whether the voltage of the chip drops (original ESP32 only).
- **Lower the WiFi power** under **Edit** on the Firmware page, if the controller is close to an access point.

What you can do at the controller: use a good 5 V supply and short, thick wires, and try another board. If a different board works in
the same place, the first one is weak. Software can make such crashes rarer, but does not repair the cause.

## Safe start

The LEDs are off on purpose, so that you can still reach the controller. Settings you change now are not saved. The Firmware page
says why it happened:

- **Voltage:** check the power supply, then choose **Restart**.
- **Crash:** choose **Restart** to try again. If it comes back, choose **Reset GPIO settings** and set up the LEDs again. Your
  presets stay.

**Workaround for testing:** **Keep GPIOs on in safe mode** under **Edit > Advanced** uses the LEDs although the voltage is too low.
The controller can then freeze or lose settings, so turn it off afterwards.

## Weak or lost WiFi

- Turn on [ESP-NOW Ring](../better_wled/DOCS.md#esp-now-ring-controllers-with-weak-wifi) **while the controller is still on the
  WiFi**, because it needs new firmware for it. Tick it under **Global options**, save, and choose **Reflash all**.
- After that, a controller without WiFi is reached through another one. You can control its lights and update its firmware.
  Settings and saving presets still need the WiFi.
- Set all access points to the same 2.4 GHz channel. Controllers on different channels do not hear each other.
- At least one controller nearby needs good WiFi.

The ring does not help a controller that keeps restarting. Fix that first.

## Some LEDs stay dark

An LED strip passes the signal on from one LED to the next, so one bad LED or joint makes everything after it dark.

1. Look at the **Segments** on the controller's page. The segment has to include all your LEDs.
2. Set **Length** under **Config > LED & Hardware** to one more than the number that works. If no more light up, the signal stops
   there.
3. To be sure, set **Length** to the number that works, for example 6, and **Skip first LEDs** to 1. If LED 7 now lights up, the strip
   is good and it is a setting. If only LEDs 2 to 6 do, the signal stops after LED 6.

**Fix:** replace the last LED that works and the first one that does not, or repair the joint between them.
**Workaround:** set **Length** to the LEDs that work. Afterwards, set **Skip first LEDs** back to 0.

## No LEDs light up

- Look for **Safe start** in the console. If it is there, the pins are off: see [Safe start](#safe-start).
- Check the GPIO, LED type and length under **Config > LED & Hardware**. On a QuinLED board, choose its template under **Edit**.
- A new controller uses no pins until you have set up its LEDs.
- Check that the LEDs have their own power, and share ground with the controller.

## Slow after a power cut

A controller asks Home Assistant for its configuration before it uses its LEDs. If your router or Home Assistant is still starting,
it tries for a minute and then uses its own copy. If it always takes a minute:

- Give Home Assistant a fixed IP address. If it changed, update your controllers once.
- Let the controllers reach Home Assistant on TCP port 8098, also from another VLAN.

## Replace or restore a controller

- **Erased, but with Better WLED's firmware:** let it start on your network. It gets its configuration by itself.
- **Broken board:** on the Firmware page, choose **Install over USB** at the old device and connect the new board. It becomes the old
  one, with its LEDs and presets.
- **Settings from before Better WLED:** choose **Restore** at its backup on the Firmware page.

## Wrong WiFi details

A controller that cannot connect opens its own hotspot, where you can enter the right details. After that, correct them under
**Edit** on the Firmware page too, or the next update brings the wrong ones back.

If you are moving to a new router, the easiest way is to give it the same WiFi name and password. If that is not possible, keep the
old WiFi on until **Reflash all** is done.

## Before you mount a controller out of reach

1. Install Better WLED, and let it run for a day with its own power supply and all LEDs on.
2. Set the maximum current to what the supply can deliver.
3. Turn on **ESP-NOW Ring**, and check on the Firmware page that another controller hears it.
4. **Export private key** on the Firmware page. Without this key, controllers can only be updated over USB.
5. Include Better WLED in your Home Assistant backups.

## Report a problem

[Open an issue](https://github.com/better-wled/Better-WLED-Supervisor/issues) with your board, both versions from **Info**, and the
**Last crash** line. Check the console text first: it can contain names and IP addresses. Never share downloaded firmware files,
because your WiFi password is in them.
