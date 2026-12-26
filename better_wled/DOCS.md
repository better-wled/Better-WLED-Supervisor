# Better WLED

Start the app and turn on **Show in sidebar**. Controllers in Home Assistant's WLED integration appear
by themselves.

Switch between controllers with the list next to **PC Mode** in WLED's toolbar.

## Set up a new device

1. Choose **+ New Device** in the list of controllers. Give it a name, choose its board, add its LEDs
   and save.
2. Enter your Wi-Fi details under **Wi-Fi**, if you have not done so before.
3. Choose **Build firmware**. The first build downloads the compilers and takes longest, on a small
   machine possibly well over an hour.
4. Plug the device into your computer and choose **Install over USB**. This needs Chrome or Edge, and
   Home Assistant opened with https. If that is not possible, download the file and install it with
   [web.esphome.io](https://web.esphome.io).
5. Add the device to Home Assistant's WLED integration when it is discovered.

## Update a controller

Open a controller that runs the regular WLED or an older version, and the app offers to install the
latest one. **Back up and install** saves a backup, builds the firmware and sends it over the network.
The controller keeps its settings and presets, so changes to Wi-Fi, LEDs or pins in this app only
apply to new or erased devices.

### Controllers on another network

Firmware from this app lets new and erased devices be updated from any private network, so Home
Assistant and the controllers can be on separate VLANs. Public addresses are still refused. Anything on
your private networks that can reach a controller can then update it; to prevent that, set a PIN under
**Config > Security & Updates** or limit access in your firewall.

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
  another version shows its own pages.
- The firmware update page always comes from the controller.
- If a controller is not responding, check that it is on and that its IP address has not changed.
