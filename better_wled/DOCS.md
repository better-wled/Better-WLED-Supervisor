# Better WLED

Start the app and turn on **Show in sidebar**. Controllers in Home Assistant's WLED integration appear
by themselves.

Switch between controllers with the list next to **PC Mode** in WLED's toolbar.

## Set up a new device

1. Choose **+ New Device** in the list of controllers. Give it a name, choose its board and
   save. If you like, give it a network address or a static IP.
2. Enter your Wi-Fi details under **WiFi**, if you have not done so before.
3. Choose **Build firmware**. The first build downloads the compilers and takes longest, on a small
   machine possibly well over an hour.
4. Plug the device into your computer and choose **Install over USB**. This needs Chrome or Edge, and
   Home Assistant opened with https. If that is not possible, download the file and install it with
   [web.esphome.io](https://web.esphome.io).
5. Add the device to Home Assistant's WLED integration when it is discovered.
6. Open it in this app and set up its LEDs under **Config > LED & Hardware**. Until then, it uses WLED's
   default for the board.

## Update a controller

Open a controller that runs the regular WLED or an older version, and the app offers to install the
latest one. **Back up and install** saves a backup, builds the firmware and sends it over the network.
The controller keeps its settings and presets, so changes to WiFi or IP settings in this app only
apply to new or erased devices.

## What is in the firmware

Only what a controller needs to get on your network: its name, network address (mDNS), WiFi, IP settings
and hotspot password, and the public keys it trusts, plus any usermods and build options you add. LEDs, pins
and everything else are WLED's own settings. The controller stores those itself and keeps them when it is updated; a backup contains them.

It leaves out WLED's web pages, because this app shows them. That saves about 105 KB
on the controller. Lights, presets, schedules, buttons, Home Assistant's integration and other apps that
use WLED's API work as before, also when this app is not running.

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
