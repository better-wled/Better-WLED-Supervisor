# Better WLED

Start the app and turn on **Show in sidebar**. Controllers in Home Assistant's WLED integration appear
by themselves.

## Set up a new device

1. Open **Firmware**, enter your Wi-Fi details and save them.
2. Choose **Add a device**, give it a name, choose its board, add its LEDs and save.
3. Choose **Build firmware**. The first build downloads the compilers and takes longest.
4. Plug the device into your computer and choose **Install over USB**. This needs Chrome or Edge, and
   Home Assistant opened with https. If that is not possible, download the file and install it with
   [web.esphome.io](https://web.esphome.io).
5. Add the device to Home Assistant's WLED integration when it is discovered.

## Update a controller

Under **Firmware**, choose **Add a device** and pick the controller. When a new WLED version is out,
**Update** builds it and sends it over the network. The controller keeps its settings and presets, so
changes to Wi-Fi, LEDs or pins under **Firmware** only apply to new or erased devices.

If the controller refuses the update, unlock it in its own **Config > Security & Updates** first.

## Extra controllers

For controllers that are not in the integration, add a name and an IP address under
**Configuration**, then restart the app.

## Good to know

- The app has WLED's interface for the firmware versions listed in the changelog. A controller with
  another version shows its own pages.
- The firmware update page always comes from the controller.
- If a controller is not responding, check that it is on and that its IP address has not changed.
