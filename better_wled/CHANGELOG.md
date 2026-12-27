# Changelog

## 1.31.0

- **Gentle start** for an ESP32 with a weak power supply, such as one that crashes when its WiFi starts or is lost. After a
  crash or a low voltage, the processor is slower while the radio starts, and the radio is no longer restarted each time the
  WiFi is lost. It turns on by itself, and off when the power is cut

This is new firmware, so update your controllers. You can do that over WiFi.

## 1.30.0

- A controller now remembers its last crash until its power is cut, and shows it in the **Console** over WiFi. So you no
  longer need a computer on its USB port to find out why it restarted

This is new firmware, so update your controllers.

## 1.29.0

- Two possible causes of a crash with **ESP-NOW Ring** when the WiFi is lost are fixed: the radio was stopped while messages
  were still being sent, and the ESP32 could reconnect by itself while WLED was restarting the WiFi

This is new firmware, so update your controllers. Use USB for one that keeps restarting.

## 1.28.0

- **ESP-NOW Ring** is now a checkbox in **New Device** and **Edit**. Ticking it there turns it on for all controllers if it
  was off; with it on, you can leave a single device out
- **Always Advanced Mode** under **Config > User Interface**: Advanced Mode is always on, and its button is gone from the top
  bar. Like the rest of that page, it applies to all controllers with Better WLED

The firmware is still version 1.27.0, so nothing needs an update.

## 1.27.0

- New button next to **Info**: control a controller over **WiFi** or by **ESP**-NOW. It is there while **ESP-NOW Ring** is on
- Firmware updates by ESP-NOW, for controllers without WiFi and ones you set to **ESP**. The firmware is signed as before,
  and encrypted because your WiFi password is in it. Each controller needs this version once over WiFi or USB first
- **New Device** and **Edit** now say whether ESP-NOW Ring is on. It is one option for all devices, under **Global options**.
  **ESP-NOW Wireless** is something else, for WiZ remotes, and turns the ring off for that device
- Removed the example `WLED_MAX_BUSSES=4` from the build options, because WLED 16 ignores it

## 1.26.0

- New **ESP-NOW Ring** under **Global options**: controllers with weak WiFi can still be controlled. When one does not answer
  over the WiFi, another controller passes your commands on to it directly. It is off until you tick it, and all controllers
  need new firmware for it: choose **Reflash all** afterwards
- **Rename this controller** moved from the dropdown to **Config**, under **This controller**, as **Edit Controller Name**

## 1.25.0

- **Rename this controller** in the dropdown, also for controllers with the regular WLED and ones that are off
- A new **Device Name** under **Edit** now shows in the dropdown too. Before, the name in Home Assistant stayed there

## 1.24.0

- The first time you open a controller after Better WLED was installed on it, a prompt helps you to set up its LEDs and
  usermods. Controllers you already have do not show it, and do not need an update

## 1.23.0

- A welcome the first time the app is opened: enter your WiFi, then install Better WLED on the controllers it found or
  set up a new device
- **Add Usermod**: a list of WLED's optional usermods, such as AudioReactive. Nothing extra is installed unless you add it.
  AudioReactive is ready-made; with any other, your Home Assistant builds the firmware itself
- Devices you already have keep AudioReactive, because their firmware had it. Remove it under **Edit** if you do not use it
- The hostname is filled in from the device name
- **Board Template** is now separate from **Board**. It is only there when firmware is installed next: for a new device, over
  USB and with **Install again**, which now shows the options first
- **PC Mode** is now called **Advanced Mode**

## 1.22.0

- New button next to **Info**: a console that shows what a controller says on its serial port, over WiFi
- That button also shows when something is wrong, with an icon, a colour and a word, such as **Brownout** or **Memory**. An
  error without its own icon shows a white exclamation mark on red. It uses WLED's errors and the serial output
- Fixed: after **Not now**, newer versions were not offered for a day either. **Don't ask again** hid all later updates;
  now it only applies to that version
- The console needs the new Better WLED firmware on the controller. The app offers the update

## 1.21.0

- **Measure voltage**, on the Firmware page: shows about how far the voltage of an ESP32's chip drops while it runs, to
  tell a small dip from a real power problem. Only for the original ESP32, not the C3, S2, S3 or ESP8266
- New option under **Edit > Advanced**: **Keep GPIOs on in safe mode**. For testing: after three failed starts because of
  low voltage, the board ignores it but still uses its LEDs, buttons and relay
- Both need the new Better WLED firmware on the controller. The app offers the update

## 1.20.0

- Choose a **QuinLED** board under **Board**, and its LED, button, relay and IR pins are filled in: Dig-Uno, Dig-Quad,
  Dig-Octa, Dig2Go and An-Penta. This also works with **Edit** for a device you already have; it asks before it replaces
  LED settings
- Your controllers do not need an update: the pins are kept in Home Assistant, and the firmware stays the same

## 1.19.1

- **Error 8: Effect RAM depleted!** no longer appears when a controller has no LEDs to control. WLED reports that as full
  memory. The message now says why the LEDs are off, such as Install Mode, low voltage or no LEDs set up. Your
  controllers do not need an update

## 1.19.0

- A controller that starts without its GPIOs, after three failed starts in a row, now also ignores low voltage. Before,
  one with a weak power supply went on restarting as soon as it used WiFi
- This is a new Better WLED version for your controllers

## 1.18.0

- **Serial console** on the Firmware page shows everything a device on a USB port says, with its restart messages. It
  goes on when you unplug the device and plug it in again
- It only listens. The earlier console asked the device for its address, which could turn on Install Mode and so hide
  why a device does not start. **Only open the console** now opens the new one, unless you tick Install Mode

## 1.17.0

- A controller that keeps restarting stays on your WiFi. After three failed starts in a row, because its voltage dropped
  or because it crashed with its settings, it starts without its GPIOs. The Firmware page then says why, with
  **Restart** and **Reset GPIO settings**. It no longer has to be installed over USB again
- This is a new Better WLED version for your controllers

## 1.16.1

- Installed devices are now always added to Home Assistant's WLED integration, also if they were in the dropdown or in
  Home Assistant before. If that does not work right away, the app keeps trying
- A controller that Home Assistant only lists below another one can now be added with **Add to Home Assistant**
- After Install Mode, plug the device into its power supply and choose **Plugged In**: the full version is then
  installed over WiFi

## 1.16.0

- Newly installed devices that did not appear in the dropdown now do. It went wrong when Home Assistant still knew
  another controller at the same address, or the new one at an earlier address, and for a device that was removed before
- **Update All** updates all your controllers, from the offer in WLED's interface and from the Firmware page
- New firmware is made ready as soon as it is available, so that updating is quick
- **Install Mode** replaces Laptop mode. It is an option when installing over USB, and turns itself off: once the device
  is on your network, it is installed again without it
- Buttons show when they are busy
- The WiFi of your global options is filled in for new devices, and saved passwords show as stars
- **Time** is now **Date and Time**, and **Controllers in the dropdown** is **Active Controllers**
- Less empty space on the WiFi page

## 1.15.0

- **Laptop mode**, a checkbox for each device: for a board that keeps restarting on a laptop with "Brownout detector
  was triggered". While its console is open, it ignores low voltage, keeps all GPIOs off and only uses WiFi. Without
  the laptop, it starts normally
- **Only open the console**, under **Install over USB**, shows what a device says without installing anything
- This is a new Better WLED version for your controllers

## 1.14.1

- The dropdown's list is the original one again. Only **+ New Device** has a different background

## 1.14.0

- A console shows what is happening while firmware is installed: in the window in WLED's interface, on the
  Firmware page, and over USB, where it also shows what the device itself says
- The dropdown is now a real button of WLED's toolbar, with the same height as the others, and its list looks
  like WLED's own lists in every browser
- The toolbar's order is Power, Peek, Timer, Sync, PC Mode, Info, Config, and the dropdown

## 1.13.0

- After installing over USB, the app waits until the device is online: the device says its IP address over the
  cable, whether it comes from DHCP or is fixed. It is then added to the dropdown and Home Assistant
- Only the last backup of each controller is kept. Older ones are deleted when the app starts
- **+ New Device** stands out in the dropdown, and **Add or Remove** is gone from it. That is still on the
  Firmware page, under **Controllers in the dropdown**
- **Clear removed** empties the list of controllers that you took out of the dropdown

## 1.12.0

- After a change of the global options, this Home Assistant's address or the keys, the app offers to reflash
  all controllers that need it. It does them one after another, and stops if one does not come back
- **Global options** are at the top of the Firmware page
- Changing the global DNS server also changes it for devices that used the earlier one
- Fixed: changing only the WiFi of a device could reset a fixed IP address that was set in WLED itself

## 1.11.0

- New devices appear in the dropdown by themselves: when one connects, the app finds its IP address, and also
  adds it to Home Assistant's WLED integration
- When a controller with Better WLED gets another IP address, both are corrected at its next start
- **Add or Remove** in the dropdown: add a WLED by its IP address or one that Home Assistant found, take
  controllers out of the dropdown, and put them back
- The Better WLED settings are at the top of the Config menu

## 1.10.1

- Installing Better WLED on a regular WLED now removes its old settings PIN. A PIN that you set in the app stays
- More space at the top and bottom of the settings pages

## 1.10.0

For controllers with Better WLED only; the regular WLED keeps its own pages:

- Settings that are the same everywhere have their own part of the Config menu, **Better WLED**: User Interface
  and Time. They are kept in Home Assistant and apply to all controllers and all browsers
- WiFi & Network is view-only, with a link to change it in the app
- Gone: the Nodes button and instance list, MQTT, Alexa, Philips Hue and the Security & Updates page.
  Syncing controllers over UDP stays
- The settings PIN is set under **Edit** on the Firmware page
- ESP-NOW only shows on firmware built with it
- Fixed: changing a device's name or network in 1.9.0 could reset its gamma correction and linked remotes

## 1.9.0

- Much faster installs: the firmware for every board is ready-made on GitHub. The app downloads it and adds
  your WiFi, name and keys on this Home Assistant, which takes about a minute instead of half an hour.
  Nothing private leaves your Home Assistant. Only devices with their own build options are still built here
- New setup for devices: connect the ESP over USB and its configuration is copied from it, copy one from
  another WLED, or start blank. Then **Install** does the rest and tells you when the device is connected
- One short form: name, board, WiFi, WiFi power, hostname and IP address. The rest is under **Advanced**
- WiFi, WiFi power and DNS server can be set once for all devices, under **Global options**
- Changes to a device are sent to the controller over the network; it does not need new firmware for them
- MQTT, Alexa and Philips Hue are no longer in the firmware, because Home Assistant does these jobs.
  ESP-NOW is a build option
- Regular WLED controllers on your network are listed with **Install Better WLED**

## 1.8.0

- Fixed: an update of a controller with a PIN failed at the end of a long build, because WLED locks itself
  again after 15 minutes. The app now asks for the PIN once, saves it, and unlocks the controller when needed
- Updates only copy the settings and presets, not the firmware. To go back to the regular WLED, the app
  downloads that version when you restore
- Builds skip a second pass and repeated downloads that were not needed
- The build log ends with what happened, also when sending the firmware failed

## 1.7.3

- The chip on the icon has proper arms and hands

## 1.7.2

- New icon: the chip from WLED's logo with the yellow "Better" banner. Controllers do not need an update for this

## 1.7.1

- Building firmware needs much less memory: 500 MB free instead of 900 MB. The firmware stays the same, so
  controllers do not need an update for this

## 1.7.0

- Controllers now have two versions: WLED's, and Better WLED's for what this app adds to the firmware. The
  Info page and the Firmware page show both
- Two kinds of updates: a new WLED version, or a new Better WLED version that leaves WLED as it is
- A Better WLED version is only for controllers. Changes to the app alone never ask you to update them
- Controllers with firmware from before 1.7.0 are offered an update once, because they cannot tell their
  Better WLED version yet

## 1.6.5

- The logo on the Info page has a yellow "Better" banner across its top right corner, instead of the plaster

## 1.6.4

- WLED's Info page shows when a controller runs Better WLED: the version ends in "-better", the name of
  the release starts with "Better", and the logo has a plaster on it. Controllers do not need an update for this

## 1.6.3

- Fixed: building firmware could take all memory and processor time, so that Home Assistant crashed or
  restarted. A build now uses at most half of the processor, looks at the memory that is really free,
  and is slowed down or stopped before Home Assistant runs short
- After a crash or restart, the app shows which step was interrupted, and its log. It does not start
  again by itself
- The log no longer contains whole preset files when something goes wrong, and says when a PIN is in the way
- Builds may take up to eight hours, because they are gentler

## 1.6.2

- Fixed: backing up and installing failed with "UnicodeDecodeError" if a name or other setting on the
  controller contained a character that is not valid text. It is now kept exactly as it is
- A damaged settings file is reported as such

## 1.6.1

- **Install Better WLED** is now always in the list of controllers, while you view a controller that runs the regular
  WLED. If it cannot be installed, it says why
- The offer no longer waits until WLED's own pop-up about sharing hardware details is closed
- **Not now** hides the offer for a day. Before, it did so until the next WLED release
- Controllers with firmware from before 1.6.0 are offered the update that lets Home Assistant keep their
  configuration

## 1.6.0

- Home Assistant now keeps the configuration of every controller: LEDs, presets and all other settings.
  A controller asks for it when it starts, before it uses any pin
- If a controller cannot reach Home Assistant for a minute, it starts with the copy it stored last time
- A new device uses no pins until you set up its LEDs. Before, it used the board's default pin
- A replaced board gets the configuration of the one before
- This needs port 8098 on Home Assistant to be reachable for controllers, and a fixed IP address for Home
  Assistant. Update your controllers once to use it

## 1.5.0

- LED outputs, pins and the current limit are no longer built into the firmware. Set them in WLED, under
  **Config > LED & Hardware**. LED settings you entered here for a device that is not installed yet are not used
- A static IP, gateway, subnet mask and DNS server can be built in, next to the name, network address and WiFi
- Controllers on which nothing was ever saved can now be backed up and updated. They first save what
  they are using, so LEDs that were built in before are kept

## 1.4.0

- Firmware from this app no longer contains WLED's web pages, which saves about 105 KB on the
  controller. The app shows them instead. The controller keeps one small page with on/off, WiFi setup
  and restart, for when Home Assistant is not available
- The app's own screens now look like WLED's settings
- To get this on a controller that already has firmware from this app, install it once more

## 1.3.0

- Controllers with firmware from this app only accept firmware signed with a key they trust, like SSH
  keys. Regular WLED does not check this, so it applies after the first install
- Import and export this Home Assistant's private key, and trust the public key of a second one
- The other ways to replace the firmware over the network are closed: WLED's own update page,
  bootloader updates, going back to the previous version and Arduino's update service

## 1.2.1

- New devices accept updates from other private networks, so Home Assistant can be on another VLAN
- If a controller only accepts updates from its own network, the app explains how to change that

## 1.2.0

- The list of controllers is now part of WLED's own toolbar, with **+ New Device** at the end
- Opening a controller offers to back it up and install Better WLED or a new version
- Backups of settings, presets and official firmware, made before every update, with restore
- Locked controllers and wrong boards are noticed before the firmware is built
- Builds show how many files are done
- WLED's interface for v16.0.0 and v16.0.1

## 1.1.0

- New Firmware page: build WLED on your own machine with your Wi-Fi, LEDs, pins and other settings
- Install new devices over USB from the browser
- Update controllers over the network when WLED releases a new version
- The app is larger, and the first firmware build needs about 5 GB of free space

## 1.0.0

- First version, with the interface of WLED v16.1.0
