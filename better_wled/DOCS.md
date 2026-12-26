# Better WLED

Start the app and turn on **Show in sidebar**. Controllers in Home Assistant's WLED integration appear
by themselves.

Switch between controllers with the list next to **PC Mode** in WLED's toolbar.

## Set up a new device

1. Choose **+ New Device** in the list of controllers. Give it a name, choose its board and
   save. If you like, give it a network address or a static IP.
2. Enter your Wi-Fi details under **WiFi**, if you have not done so before.
3. Choose **Build firmware**. The first build downloads the compilers and takes longest, on a small
   machine possibly several hours. Home Assistant goes first: a build uses at most half of the processor,
   needs 900 MB of free memory, and is stopped if memory runs low.
4. Plug the device into your computer and choose **Install over USB**. This needs Chrome or Edge, and
   Home Assistant opened with https. If that is not possible, download the file and install it with
   [web.esphome.io](https://web.esphome.io).
5. Add the device to Home Assistant's WLED integration when it is discovered.
6. Open it in this app and set up its LEDs under **Config > LED & Hardware**. Until then, it uses no pins
   at all.

## Update a controller

To install Better WLED on a controller you already have, open it and choose **Install Better WLED** in the list
of controllers. The app also offers this by itself.

Open a controller that runs the regular WLED or an older version, and the app offers to install the
latest one. **Back up and install** saves a backup, builds the firmware and sends it over the network.
The controller keeps its settings and presets, so changes to WiFi or IP settings in this app only
apply to new or erased devices.

## Two versions, two kinds of updates

A controller with Better WLED has two versions, which **Info** and the Firmware page show:

- **WLED version:** WLED's own, such as 16.1.0. The app offers an update when WLED releases a new one.
- **Better WLED version:** what this app adds to the firmware, such as signed updates and getting the
  configuration from Home Assistant. The app offers an update when that part changes. WLED stays at the version it has.

If both are available, you can update both, or only Better WLED. A new WLED version is always built with the
latest Better WLED. The Better WLED version is the version of the app that last changed the firmware, so it can
be lower than the version of the app itself.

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
- **The controller has a PIN:** the app can only read its presets, and so save changes, after you entered the
  PIN in its **Config**. The controller asks for it again after each restart.
- **You replace a board:** install the same device's firmware on the new one, and it gets the old one's
  configuration.
- **Stays on the controller:** WiFi and IP settings, so that a mistake cannot cut it off, and passwords,
  which WLED does not hand out. Enter an MQTT password again after replacing a board.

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

It leaves out WLED's web pages, because this app shows them. That saves about 105 KB
on the controller. Lights, presets, schedules, buttons, Home Assistant's integration and other apps that
use WLED's API work as before.

If you open the controller's own address, you get one small page with on/off, WiFi setup and restart.
Without Home Assistant, you cannot change effects or other settings in a browser. A new device that
cannot connect opens its own hotspot, as usual, where you can enter your WiFi details.

WLED's phone app shows the controller's own page too, so there you see the same small page.

To go back to the regular WLED, use **Restore** on the backup from before the first install, if that
backup includes the firmware. Otherwise install WLED over USB.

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
**Config > Security & Updates**. It also does not encrypt: firmware contains your Wi-Fi password and
travels over your network readable, as with regular WLED. USB always works, so whoever holds a
controller can replace its firmware.

### Controllers on another network

Firmware from this app lets new and erased devices be updated from any private network, so Home
Assistant and the controllers can be on separate VLANs. Public addresses are still refused. Only
updates signed with a trusted key are accepted, wherever they come from.

Controllers that already run WLED keep their own setting, which normally allows only their own network.
Change it once: from a device on the controller's network, open the controller at its own address and
turn off **Only allow update from same network/WiFi** under **Config > Security & Updates**.

### Locked controllers

If the controller refuses the update, unlock it in its own **Config > Security & Updates** first.

## Backups

Backups are listed below your devices: choose **+ New Device**, then **Back**. The last five of each
controller are kept, and **Restore** puts one back.

A controller cannot send its firmware, so the app downloads the same official version for the backup,
or uses its own build. Other firmware cannot be included; then only settings and presets are saved.
Passwords are not in a backup, because the controller does not hand them over.

## Extra controllers

For controllers that are not in the integration, add a name and an IP address under
**Configuration**, then restart the app.

## Good to know

- The app has WLED's interface for the firmware versions listed in the changelog. A controller with
  another version shows its own pages, if it has them. When the app builds a newer version, it also adds
  the interface for it.
- For controllers with the regular WLED, the firmware update page comes from the controller itself.
- If a controller is not responding, check that it is on and that its IP address has not changed.
