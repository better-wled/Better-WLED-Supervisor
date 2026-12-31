# Better WLED

**Manage all your WLED controllers from one place in Home Assistant, and keep them manageable when WiFi, power or hardware
lets you down.**

Better WLED is a free, open-source Home Assistant app (add-on) for [WLED](https://github.com/wled/WLED) on ESP32 and ESP8266.
It puts every controller behind one WLED interface, keeps their configuration safe in Home Assistant, and installs and
updates their firmware over USB, WiFi or ESP-NOW.

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbetter-wled%2FBetter-WLED-Supervisor)

![WLED's interface in Better WLED, with a list of controllers in the toolbar](docs/images/controller.png)

[Install](#install) · [What it fixes](#what-it-fixes) · [Compare](#how-it-compares) ·
[Full manual](better_wled/DOCS.md) · [Failures and workarounds](docs/failures-and-workarounds.md) ·
[Changelog](better_wled/CHANGELOG.md)

> **Built with Claude, by a software engineer.** A software engineer designed, directed and tried this project on real
> controllers. The code and documentation were written with [Claude](https://claude.com/claude-code), Anthropic's AI. It is a
> young project, so keep a backup, and please [report what goes wrong](https://github.com/better-wled/Better-WLED-Supervisor/issues).

## What it fixes

It started with controllers that kept losing their WiFi details, and grew into a way to keep control when something fails.

| When this happens | Better WLED |
| --- | --- |
| You have many controllers, each with its own web page | One WLED interface, with a list to switch between them |
| A controller forgets its WiFi | Your WiFi is built into its firmware |
| A controller is erased or loses its LED settings | It gets them back from Home Assistant when it starts |
| A board dies | Install over USB on a new one, and it gets the old one's configuration |
| A controller is out of reach of the WiFi | [ESP-NOW Ring](better_wled/DOCS.md#esp-now-ring-controllers-with-weak-wifi): other controllers pass your commands and firmware updates on to it |
| A controller keeps restarting | After three failed starts it runs with its LEDs off, so you can still reach and repair it over WiFi |
| A weak power supply crashes it when the WiFi starts | Gentle start lowers the power it needs at that moment |
| It restarts and you do not know why | A console over WiFi shows low voltage, memory errors and its last crash, without a USB cable |
| Home Assistant is off | Running lights keep working. A controller that starts uses its own copy after a minute |
| Somebody else on your network sends it firmware | It only accepts updates over the network that are signed with your key |

It cannot repair hardware. A dead LED, broken wire or weak power supply still has to be replaced, but
[the guide](docs/failures-and-workarounds.md) helps you to find out which one it is.

## Install

You need Home Assistant with apps (add-ons), such as Home Assistant OS, on a 64-bit system (aarch64 or amd64).

1. Use the button above. Or go to **Settings > Apps**, open the app store, choose **Repositories** from the menu and add:

   ```text
   https://github.com/better-wled/Better-WLED-Supervisor
   ```

2. Open **Better WLED** in the store, install and start it, and turn on **Show in sidebar**. Home Assistant builds the app on
   your device, so the first install can take a few minutes.
3. Give Home Assistant a fixed IP address, and let your controllers reach it on TCP port 8098.

Controllers in Home Assistant's WLED integration appear by themselves. Add others on the Firmware page.

**You can try it without changing any firmware:** controllers with the regular WLED work in the list too. The features for
failures need Better WLED's firmware. The app offers to install it over WiFi, keeps your settings and presets, and makes a backup
first.

## Set up a controller

![New Device: connect over USB, copy from a WLED, or start blank](docs/images/new-device.png)

Choose **+ New Device** in the list of controllers and plug in the board. The firmware is ready-made, so this takes about a
minute. Your WiFi, names and keys are added on your own Home Assistant and are never sent to GitHub.

- **Boards:** ESP32, including the C3, S2 and S3, and ESP8266, with templates for QuinLED boards.
- **Usermods:** AudioReactive is ready-made for the boards it fits on. Home Assistant can build firmware with others itself.
- **Updates:** for WLED and for Better WLED, one controller or all of them, one after another.
- **USB** needs Chrome or Edge, and Home Assistant opened with https. Otherwise, download the file and install it with
  [web.esphome.io](https://web.esphome.io).

The firmware files you download contain your WiFi password, so do not share them.

## How it compares

WLED is excellent, and Better WLED is built on it. If you have one or two reliable controllers, you may not need this.

| | Best for | Difference |
| --- | --- | --- |
| **Regular WLED** | A few controllers, with or without Home Assistant | Each controller has its own web page and keeps its own settings. It also has MQTT, Alexa and Philips Hue, which Better WLED leaves out |
| **Home Assistant's WLED integration** | Lights in dashboards and automations | Use both: Better WLED adds WLED's full interface, configuration and firmware tools |
| **ESPHome** | Your own devices, described in YAML | More than lights, but without WLED's interface and effects library |
| **Better WLED** | Several controllers with Home Assistant, some in places that are hard to reach | One interface, configuration in Home Assistant, and tools for when things fail |

**It may not be for you if** you do not use Home Assistant, rely on WLED's own MQTT, Alexa or Hue support, or want to change
effects from the controller's own web page or WLED's phone app. With Better WLED's firmware, that page only has on/off, WiFi
setup and restart. [Going back to the regular WLED](better_wled/DOCS.md#what-is-in-the-firmware) is possible.

## Questions

**Is this a fork of WLED?** The firmware is an official WLED release with a small part added, and WLED's web pages left out.
Its effects, presets and API are WLED's own.

**Does it need the internet?** To install and update. Your lights and the app work on your own network.

**What if Home Assistant stops?** Lights that are on keep working, with their schedules, buttons and presets. You cannot use this
interface until it is back.

**Does ESP-NOW Ring replace WiFi?** No. At least one controller needs good WiFi, and all have to use the same channel. Settings
still need the WiFi.

**How well tested is it?** Automatic tests run on the app and its firmware code, but it has only been used on a few real boards. ESP-NOW
Ring and gentle start are the newest parts.

## Documentation

- [Full manual](better_wled/DOCS.md): every feature, also in Home Assistant on the app's **Documentation** tab
- [Failures and workarounds](docs/failures-and-workarounds.md): find out what is wrong, and what to do
- [Changelog](better_wled/CHANGELOG.md): what is new
- [How it works and development](docs/development.md): for people who want to change it

Found a problem or have an idea? [Open an issue](https://github.com/better-wled/Better-WLED-Supervisor/issues). If this helps you,
a star makes it easier for others to find.

## Licence

Better WLED is licensed under the [EUPL 1.2 or later](LICENSE), the same licence as WLED. The pages in
`better_wled/ui` are part of [WLED](https://github.com/wled/WLED), copyright Christian Schwinne and
WLED contributors ([licence](better_wled/ui/LICENSE)). The chip in `better_wled/icon.png` comes from
WLED's logo; the arms and the banner were added. `better_wled/usb/esptool.js` is
[esptool-js](https://github.com/espressif/esptool-js) 0.8.0, under the
[Apache License 2.0](better_wled/usb/LICENSE). `better_wled/trust/micro-ecc` is
[micro-ecc](https://github.com/kmackay/micro-ecc) 1.1, under the
[BSD 2-Clause License](better_wled/trust/micro-ecc/LICENSE.txt).

This is an independent project, not made or supported by the WLED team.
