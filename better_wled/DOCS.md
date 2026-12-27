# Better WLED

Start the app and turn on **Show in sidebar**. Controllers in Home Assistant's WLED integration appear
by themselves.

Switch between controllers with the list next to **PC Mode** in WLED's toolbar.

## Set up a new device

Choose **+ New Device** in the list of controllers, and one of these:

- **Connect over USB:** plug the ESP into your computer and choose **Connect**. The app finds out which
  board it is. If it runs WLED, its configuration is copied: LEDs, presets, WiFi, name and address.
- **Copy from a WLED:** starts with the LEDs, presets and settings of a controller on your network.
- **Start blank:** only your global options are filled in.

Check the form and choose **Install**. The app downloads the firmware, adds your settings and writes it to the
device, which takes about a minute. Keep the device plugged in: it says over the cable when it is on your
network and at which IP address, from DHCP or fixed. The app then adds it, so that it is in the
dropdown and in Home Assistant's WLED integration. Without a copied configuration, set up its LEDs under
**Config > LED & Hardware**. Until then, it uses no pins at all.

The first time you open the new controller, a prompt takes you to its LED settings, and to those of its usermods.

### Board templates

A **Board Template** fills in the LED, button, relay and IR pins of a ready-made board, with the brightness limit of its own
firmware. The QuinLED boards are in the list. Then only set the type and number of your LEDs under **Config > LED &
Hardware**. Templates are only there when firmware is installed next: for a new device, over USB, or with **Install again**
on the Firmware page. The app asks before it replaces LED settings.

- Outputs Q1 to Q4 of the V3 boards, Ethernet, the temperature sensor and the microphone are not set up.
- The Dig-Next-2 is not in the list, because its outputs need a usermod that is not part of WLED.
- The Dig-Uno V3, Dig-Quad V3 and Dig-Octa use GPIO 1 or 3 for LEDs. Those are also the USB serial port, so the serial
  console may show nothing once the board has started.

USB needs Chrome or Edge on a computer, and Home Assistant opened with https. If that is not possible,
start blank or copy from a WLED, choose **Install**, download the file and install it with
[web.esphome.io](https://web.esphome.io).

**Global options**, at the top of the Firmware page, are used by every device that has nothing else set: WiFi, WiFi power
and the DNS server. If there are none yet, the WiFi of your first device becomes the global one.

When you change them, the app offers to **reflash all** controllers that need it. That installs the latest
firmware with the new options, one controller after another. For another WiFi, both networks must work until
all are done. If a controller does not come back, the app leaves the others as they are; correct the WiFi
and install that one over USB. Controllers that are off can be done later, with the same button.

### Usermods

Usermods are optional parts of WLED, such as support for a sensor or display. Choose them with **Add Usermod**; without any,
none are installed. **AudioReactive** is ready-made for the boards it fits on. With any other, this Home Assistant builds the
firmware itself, which can take half an hour. Not every usermod works on every board. After installing, set them up in
WLED under **Config > Usermods**.

### Build options

Ready-made firmware fits nearly everyone. Under **Advanced** you can add ESP-NOW and other build
options. The app then builds the firmware on Home Assistant itself. The first time it downloads
the compilers, which takes about 5 GB and, on a small machine, possibly hours. Home Assistant goes first: a build uses at most half of
the processor, needs 500 MB of free memory, and is stopped if memory runs low.

## Update a controller

To install Better WLED on a controller you already have, open it and choose **Install Better WLED** in the list
of controllers. The app also offers this by itself.

Open a controller that runs the regular WLED or an older version, and the app offers to install the
latest one. **Install** copies the settings and presets, downloads the firmware and sends it over the network.
The controller keeps its settings and presets.

To change a controller's name, WiFi or address, choose **Edit** on the Firmware page. The controller gets the
change over the network and restarts. If a new WiFi password is wrong, it opens its own hotspot, where you can
correct it.

## Two versions, two kinds of updates

A controller with Better WLED has two versions, which **Info** and the Firmware page show:

- **WLED version:** WLED's own, such as 16.1.0. The app offers an update when WLED releases a new one.
- **Better WLED version:** what this app adds to the firmware, such as signed updates and getting the
  configuration from Home Assistant. The app offers an update when that part changes. WLED stays at the version it has.

**Update All** updates every controller that needs it, one after another. If one does not come back, the others are left
as they are. When there is a new version, the app gets the firmware for your devices right away, so that updating is quick.

If both are available, you can update both, or only Better WLED. A new WLED version always comes with the
latest Better WLED. The Better WLED version is the version of the app that last changed the firmware, so it can
be lower than the version of the app itself.

## Settings of controllers with Better WLED

Under **Config**, these controllers have fewer settings, because Home Assistant does the rest:

- **WiFi & Network** is view-only. Change it under **Edit** on the Firmware page.
- **Better WLED > User Interface** and **Date and Time** (time server, time zone and location) are the same for all
  controllers. Save them once; a controller that is off gets them within 15 minutes after it is back.
- **Clock & Macros** has what differs per controller: clock overlay, countdown, buttons and schedules.
- **Sync Interfaces** keeps syncing over UDP. MQTT, Alexa and Philips Hue are gone.
- **Settings PIN:** set it under **Edit > Advanced** on the Firmware page. Without one, anyone on your network
  can change a controller's settings directly.

Controllers with the regular WLED show all of WLED's own settings.

**Always Advanced Mode** under **User Interface** keeps Advanced Mode on and hides its button. Phones and other narrow screens
do not have that mode in WLED. It cannot be combined with the simplified UI.

## Where the configuration is kept

Home Assistant keeps the configuration of every controller with firmware from this app: LEDs, pins,
presets, schedules, palettes and all other settings. You change them in WLED as usual, and the app saves
them a few seconds later. Changes made elsewhere are picked up within 15 minutes.

When a controller starts, it first connects to the network and asks this app for its configuration. Until
it has one, no LED output, button or relay is active. Then it starts straight away.

- **Home Assistant cannot be reached:** after trying for a minute, the controller uses the copy it stored
  last time. Until then its lights stay off and it does not respond. After a power cut, this can happen
  while Home Assistant or your router is still starting.
- **Home Assistant stops later:** the lights keep working, because a controller only asks when it starts.
- **The controller has a PIN:** the app asks for it when it needs it, and saves it in Home Assistant.
  Installing Better WLED on a regular WLED removes its PIN. You can set a new one under **Edit > Advanced**.
  To save changes it unlocks the controller for a moment, and locks it again.
- **You replace a board:** choose **Install over USB** at the device and connect the new one. It gets the old one's
  configuration.
- **Stays on the controller:** WiFi and IP settings, so that a mistake cannot cut it off, and passwords,
  which WLED does not hand out.

### What your network needs

Controllers reach this app at Home Assistant's address, on port 8098. That address is built into the
firmware, so **give Home Assistant a fixed IP address**. If it changes, update your controllers once;
until then they start a minute later, with their own copy. The app finds the address by itself. To use
another one, enter it under **Configuration** on the page with your devices.

If your controllers are on a separate VLAN, allow them to connect to Home Assistant on TCP port 8098.

The port only hands out configurations, and only for devices in this app. They are signed, so a
controller does not accept them from anything else, but they are not encrypted. They contain no passwords.

## What is in the firmware

Only what a controller needs to get on your network: its name, network address (mDNS), WiFi, IP settings
and hotspot password, Home Assistant's address and the public keys it trusts, plus any usermods and build
options you add. LEDs, pins and everything else come from Home Assistant.

It leaves out WLED's web pages, because this app shows them, which saves about 105 KB on the controller. It also
leaves out MQTT, Alexa and Philips Hue, because Home Assistant does these jobs. Lights, presets, schedules, buttons, Home Assistant's integration and other apps that
use WLED's API work as before.

If you open the controller's own address, you get one small page with on/off, WiFi setup and restart.
Without Home Assistant, you cannot change effects or other settings in a browser. A new device that
cannot connect opens its own hotspot, as usual, where you can enter your WiFi details.

WLED's phone app shows the controller's own page too, so there you see the same small page.

To go back to the regular WLED, use **Restore** on the backup from before the first install, if it
was an official version. The app downloads that version again. Otherwise install WLED over USB.

## Keys

It works like SSH keys. When the app first starts, it creates a private key. The matching public key is
built into the firmware, and from then on a controller only accepts firmware over the network that was
signed with the private key. You find the keys below your devices: choose **+ New Device**, then **Back**.

- **Export private key:** do this once and keep the file safe. It is also in Home Assistant's backups of
  this app. Without the key, controllers can only be updated over USB.
- **Import private key:** use the same key on another Home Assistant, for example after a new
  installation. Keys made with `ssh-keygen -t ecdsa -b 256` also work. The key it replaces is kept, so
  controllers that only know that one can still be updated.
- **Extra trusted public key:** lets a second Home Assistant update these controllers with its own key.
  Paste that Home Assistant's public key here.

A controller learns about a changed key when you next update it, so update your controllers once after
changing keys. WLED's own update page no longer works on them; use this app.

The signature protects the firmware, not the lights or WLED's settings; for the settings, set a PIN under
**Edit > Advanced** on the Firmware page. It also does not encrypt: firmware contains your Wi-Fi password and
travels over your network readable, as with regular WLED. USB always works, so whoever holds a
controller can replace its firmware.

### Controllers on another network

Firmware from this app lets new and erased devices be updated from any private network, so Home
Assistant and the controllers can be on separate VLANs. Public addresses are still refused. Only
updates signed with a trusted key are accepted, wherever they come from.

Controllers that already run WLED keep their own setting, which normally allows only their own network.
Change it once: from a device on the controller's network, open the controller at its own address and
turn off **Only allow update from same network/WiFi** under **Config > Security & Updates**.

### The console

While firmware is installed, a console shows each step: what is copied, how much is sent, and when the controller
is back. Over USB, it also shows what the device itself says. Afterwards, find it on the Firmware page
under **Console**, until the app restarts. It has no passwords, but it does have names and IP addresses.

### Serial console

To see what a device says, plug it into your computer and open **Serial console** on the Firmware page. Nothing is
installed or sent. **Restart device** shows its start from the beginning. You can unplug the device and plug it in again
while the console is open. It may show your WiFi name and IP addresses, so check that before you share a copy.

### Install Mode

If the console keeps repeating **Brownout detector was triggered**, the board gets too little power from the computer.
Tick **Install Mode** before you install it over USB. The board then ignores low voltage, keeps all GPIOs off and only uses
WiFi while the installer is connected. Once it is on your network, unplug it, plug it into its power supply and choose
**Plugged In**. The app then installs the full version over WiFi.

If the voltage drops very low, the board can still crash; try a shorter cable or a hub with its own power supply. The ESP8266 does
not check its voltage, so it does not have this.

### The console and status

The button next to **Info** opens a console with what the controller says on its serial port, over WiFi. It needs Better WLED
1.22.0 or later. When something is wrong, the button shows it, such as **Brownout**, **Crash** or **Memory**; an exclamation
mark on red is an error that has no icon of its own. **Clear** hides it until the controller starts again.

- WLED prints little itself. The app adds why the controller started, its WiFi and WLED's errors.
- The controller keeps only its latest lines, and forgets them when it restarts. After that, the console still says why it
  restarted, but not what it printed just before. For that, use the **Serial console** over USB.
- After a crash, a line that starts with **Last crash** says where in the firmware it happened, and how much memory was free.
  Copy it into a bug report. It stays there after each restart, until the power is cut. It has no names or passwords.
- Boards that use the chip's own USB for serial, such as some with an ESP32-C3 or S3, only show the lines that Better WLED adds.
- The current of the LEDs is calculated by WLED from their colours. It is not measured.

### A controller that keeps restarting

If a controller fails to start three times in a row, it starts without its GPIOs and ignores low voltage: the LEDs stay
off, but it can use your WiFi. The Firmware page says why:

- **Its voltage dropped too low:** check the power supply and wiring, then choose **Restart**.
- **It crashed with its GPIO settings:** choose **Reset GPIO settings**, then set up the LEDs again under **Config >
  LED & Hardware**. This also removes button and usermod settings. Your presets stay.

For testing, tick **Keep GPIOs on in safe mode** under **Edit > Advanced** and update the controller. After failed starts
because of low voltage, it then ignores the voltage but still uses its LEDs, buttons and relay. It can freeze or lose
settings, so untick it when you are done. After a crash, the GPIOs are always off.

**Gentle start:** after a crash or a low voltage, an ESP32 runs its processor at 160 instead of 240 MHz, and at 80 MHz while
its WiFi starts, because that is when it needs the most power. It also keeps the radio on when the WiFi is lost. Effects with
many LEDs can be a little slower. The **Console** says so, and it ends when you cut the power. It can help a weak power supply,
but does not replace a good one.

### ESP-NOW Ring: controllers with weak WiFi

Tick **ESP-NOW Ring** under **Global options**, save, then choose **Reflash all**. You can also tick it when you set up a new
device, or untick it there to leave that one out. From then on, your controllers look for
each other by ESP-NOW, a direct radio link between them that does not use your router. If one does not answer over the WiFi,
the app sends your commands through another one that hears it, across up to three others in between. WiFi stays on, and the
controller keeps trying to connect to it. The status next to **Info** then says **Ring**, and the Firmware page shows through
which one, and whom each hears. A new controller joins by itself with its first firmware.

The button next to **Info** says **WiFi** or **ESP**, and changes between them. With **ESP**, the lights are controlled and
updated through the ring also while the controller is on the WiFi; settings and saving presets still use the WiFi. A controller
that loses its WiFi changes to **ESP** by itself, and back. If no other controller hears it, the WiFi is used all the same.

- **What works:** power, brightness, colours, effects, palettes, segments and applying presets.
- **Updates** take a few minutes and work from Better WLED 1.27.0 on, so install that once over WiFi or USB. The controller that
  passes them on needs it too, or it goes more slowly. If the transfer breaks, the controller keeps its old firmware. Changed
  options, such as another WiFi, still need an update over the WiFi. While it is updated, its lights do not react.
- **What needs the WiFi:** settings, saving presets, the live preview and the console. Home Assistant's own WLED
  integration does not know about the ring either, so its entities are still unavailable.
- **At least one controller needs good WiFi**, and has to be near enough to the weak one, or to one in between.
- **They have to use the same WiFi channel.** With several access points on different channels, only those on the same
  one hear each other. A controller without WiFi looks for the others on channels 1 to 13. Set your access points to the same
  2.4 GHz channel if it does not work.
- A command can take a few seconds. While a controller tries the WiFi again, it may not hear the others.
- Commands are signed with a key for each controller, so nobody else can send or repeat them, but they are not encrypted. Firmware is.
- WiFi sleep is off while the ring is on, so a controller uses a little more power.
- It is not used on controllers built with WLED's own ESP-NOW, for WLED remotes.
- It cannot help a controller that keeps restarting. See above.

### Measure the voltage

**Measure voltage** on the Firmware page takes about ten seconds, and works on the original ESP32 with Better WLED 1.21.0 or later.
The chip cannot measure its supply, but it can tell whether the voltage dropped below eight levels between about 2.43 and
2.80 V, however short. The app shows the lowest one. A healthy board stays above all of them, near 3.3 V. It is the voltage
of the chip itself, after the board's regulator, not that of your power supply or LEDs, and it is not exact.

### Locked controllers

If the controller refuses the update, unlock it in its own **Config > Security & Updates** first.

## Backups

Backups are listed below your devices: choose **+ New Device**, then **Back**. The last one of each
controller is kept, and **Restore** puts it back. Every update replaces it, so download it first if you want to
keep it.

A backup has the settings and presets, not the firmware. When you restore one from the regular WLED, the app
downloads that official version again.
Passwords are not in a backup, because the controller does not hand them over.

## The controllers in the dropdown

To rename a controller, open its **Config** and choose **Edit Controller Name** under **This controller**. The name is only
for this app: Home Assistant and the controller itself keep theirs. Leave it empty to use the original name again.

On the Firmware page, under **Active Controllers**:

- **Add** a WLED by its IP address, or one that Home Assistant found on your network. It is added to Home
  Assistant's WLED integration too.
- **Remove** only takes it out of the dropdown. Home Assistant keeps it, and the app still keeps the
  configuration of a controller with Better WLED. **Put back** undoes it, and **Clear removed**
  empties the list of removed ones.

New devices are added when they first connect. If you delete one from the WLED integration later, the app does
not add it there again until you choose **Add to Home Assistant**.

## Good to know

- The app has WLED's interface for the firmware versions listed in the changelog. A controller with
  another version shows its own pages, if it has them. When the app installs a newer version, it also adds
  the interface for it.
- For controllers with the regular WLED, the firmware update page comes from the controller itself.
- If a controller is not responding, check that it is on and that its IP address has not changed.
