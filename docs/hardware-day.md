# Hardware day runbook

From "box arrives" to "real readings on my phone". Written for the reference build (SONOFF
ZBDongle-E, 2× SNZB-02WD, THIRDREALITY smart plug) on an Ubuntu Server host. Other
coordinators and devices work the same way; differences are noted.

Steps marked ⚠️ change the host or the coordinator. Read them before running them.

**Time needed:** about an hour, most of it walking between the house and the greenhouse.

---

## 0. Before you unbox (do this the day before)

- [ ] The stack runs with the simulator: `COMPOSE_PROFILES=dev`, `./sensable up`, the UI shows
      the simulated devices, and you can sign in from your phone.
- [ ] You have a backup of the current state: `./sensable backup`.
- [ ] The final Zigbee channel is chosen (`SENSABLE_ZIGBEE2MQTT_CHANNEL`, default 25). Check which 2.4
      GHz Wi-Fi channels your access points use: channel 25 sits above Wi-Fi channel 11, 15 sits
      between Wi-Fi 1 and 6, 20 between 6 and 11. **Changing it after pairing means re-pairing every
      device.**
- [ ] You know the host's LAN IP (`ip -4 addr`) for the Zigbee2MQTT admin page.

## 1. Plug in the coordinator

1. Connect the dongle through the **USB 2.0 extension cable** to a USB 2.0 port if you have one.
   Keep it at least 50 cm from USB 3 ports, SSD enclosures and the server case; USB 3 radiates
   noise right in the 2.4 GHz band.
2. Screw on the antenna and point it straight up.
3. Identify it:

   ```bash
   lsusb                       # ZBDongle-E: 1a86:55d4 QinHeng (CH9102), or 10c4:ea60 Silicon Labs CP210x
   sudo dmesg | tail -n 20     # look for "cdc_acm" / "ttyACM0", or "cp210x" / "ttyUSB0"
   ls -l /dev/serial/by-id/    # the stable path you'll put in .env
   ```

   Expected: something like
   `/dev/serial/by-id/usb-SONOFF_SONOFF_Dongle_Plus_MG21_<serial>-if00-port0 -> ../../ttyACM0`.
   Units with a CP210x bridge show up as
   `usb-Itead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_V2_<serial>-if00-port0 -> ../../ttyUSB0`.
   Neither the name nor the bridge chip tells you which radio is inside; the probe in step 2 does.

4. Keep the path in a shell variable; the commands below use it:

   ```bash
   DEV=/dev/serial/by-id/usb-...   # your path from above
   ```

5. ⚠️ Keep ModemManager off the stick. Check whether it runs on this host:
   `systemctl is-active ModemManager`. It can probe every new serial port with AT commands,
   which can upset the dongle, and does it again on every replug and boot. A log line like
   `couldn't check support for device '...': not supported by any plugin`
   (`journalctl -u ModemManager`) means it probed the stick and let it go. If it's `active`, add
   a udev rule that tells it to ignore this stick, matched by the stick's USB serial number:

   ```bash
   serial="$(udevadm info -q property -n "$DEV" | sed -n 's/^ID_SERIAL_SHORT=//p')"
   echo "ATTRS{serial}==\"$serial\", ENV{ID_MM_DEVICE_IGNORE}=\"1\"" |
     sudo tee /etc/udev/rules.d/99-zigbee-mm-ignore.rules
   sudo udevadm control --reload
   sudo udevadm trigger --action=change "$(readlink -f "$DEV")"
   udevadm info -q property -n "$DEV" | grep ID_MM_DEVICE_IGNORE   # want ID_MM_DEVICE_IGNORE=1
   ```

   The `change` trigger applies the rule without unplugging the stick. If you don't use a
   cellular modem on this host, you can turn ModemManager off entirely instead:
   `sudo systemctl disable --now ModemManager`.

### If no serial device appears: brltty

On Ubuntu, **brltty** (a braille-display daemon) can grab CH340/CH9102 USB-serial chips the
moment they're plugged in. `dmesg` then shows `usbfs: interface 0 claimed by ch341 while 'brltty'
sets config` or the device disconnects right away.

- Check: `systemctl status brltty-udev.service brltty.service` and `dpkg -l brltty`.
- ⚠️ **Fix** (pick one, and ask yourself whether anyone uses a braille display on this server):
  - Least invasive: `sudo systemctl mask brltty-udev.service brltty.service` then replug.
  - Or remove it: `sudo apt remove brltty` (Ubuntu Server rarely needs it).

### Permissions

Containers run as your user, so your user's group must be able to open the device:

```bash
stat -c '%G %g' "$(readlink -f "$DEV")"   # usually: dialout 20
```

Put that group id in `.env` as `SENSABLE_ZIGBEE2MQTT_SERIAL_GID` (default 20). You don't need to add yourself to
`dialout` on the host; only the container gets the group.

## 2. Check, and if needed flash, the coordinator firmware

Zigbee2MQTT's `ember` driver needs **EmberZNet 7.4 or newer** on the stick. Many ZBDongle-E units
shipped with 6.10.x, which only works with the deprecated `ezsp` driver. Flash on the **host**,
with the stack stopped, **before** Zigbee2MQTT ever starts on it.

```bash
./sensable down                                   # nothing may hold the serial port
pipx install universal-silabs-flasher         # or: python3 -m pip install --user universal-silabs-flasher
universal-silabs-flasher --device "$DEV" probe   # $DEV from step 1
```

The flasher opens the port as you. If you're not in the device's group (step 1 doesn't need you
to be), it fails with `Permission denied`. Either run it as root,
`sudo "$(command -v universal-silabs-flasher)" --device "$DEV" probe`, or probe from a throwaway
container that gets the group, which installs nothing on the host:

```bash
docker run --rm --device "$(readlink -f "$DEV")":/dev/zigbee \
  --group-add "$(stat -c %g "$(readlink -f "$DEV")")" --user "$(id -u):$(id -g)" -e HOME=/tmp \
  python:3.13-slim sh -c 'pip install -q --user --disable-pip-version-check \
    universal-silabs-flasher==1.3.0 && /tmp/.local/bin/universal-silabs-flasher --device /dev/zigbee probe'
```

`probe` reports the running application and version, for example
`Detected ApplicationType.EZSP, version '7.4.4.0 build 0'`.

- **7.4.x or newer:** done, go to step 3.
- **Older, or the probe fails:** flash it.

⚠️ **Flashing** (reversible: you can always flash another image, but don't unplug mid-flash):

1. Download a Zigbee **NCP** firmware for the ZBDongle-E (EFR32MG21). Use **software flow
   control, 115200 baud**, because that's what `SENSABLE_ZIGBEE2MQTT_RTSCTS=false` and
   `SENSABLE_ZIGBEE2MQTT_BAUDRATE=115200` expect. Sources:
   - ITead's official repo: `github.com/itead/Sonoff_Zigbee_Dongle_Firmware` (Dongle-E → EZNet
     folder)
   - Community builds: `github.com/darkxst/silabs-firmware-builder` releases
     (`zbdonglee_zigbee_ncp_*_115200_sw.gbl`)

   Check the file's SHA-256 against the release page.
2. Flash. If `probe` gave you `Permission denied`, replace `universal-silabs-flasher` in both
   commands with `sudo "$(command -v universal-silabs-flasher)"`; the container above only probes:
   ```bash
   universal-silabs-flasher --device "$DEV" flash --firmware ./zbdonglee_zigbee_ncp_X.Y.Z_115200_sw.gbl
   universal-silabs-flasher --device "$DEV" probe   # confirm the new version
   ```
3. If the flasher can't enter the bootloader: unplug, hold the **BOOT** button on the dongle's
   board (open the case), plug in, release, and run the `flash` command again.

**Alternative: the web flasher.** On a desktop with Chrome or Edge (WebSerial), open the
silabs-firmware-builder web flasher, plug the dongle into that computer, and follow the prompts.
Then move the dongle back to the server.

## 3. Switch the stack from simulator to hardware

1. Stop everything, including the simulator: `./sensable down`.
2. Edit `.env`:
   ```bash
   COMPOSE_PROFILES=zigbee                                     # remove "dev"
   SENSABLE_ZIGBEE2MQTT_SERIAL_PORT=/dev/serial/by-id/usb-...  # $DEV from step 1
   SENSABLE_ZIGBEE2MQTT_ADAPTER=ember
   SENSABLE_ZIGBEE2MQTT_BAUDRATE=115200
   SENSABLE_ZIGBEE2MQTT_RTSCTS=false
   SENSABLE_ZIGBEE2MQTT_CHANNEL=25                             # final answer
   SENSABLE_ZIGBEE2MQTT_SERIAL_GID=20
   SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND=192.168.1.10             # this host's LAN IP
   ```
3. Run `./sensable setup`. This removes the simulator's MQTT account. It won't touch an existing
   `data/z2m/configuration.yaml`; it was created with the channel from `.env`, so check it says
   `channel: 25`.
4. Optional ⚠️: clear simulated history so charts start clean. This deletes the app database
   (readings, alert history, push subscriptions) and the broker's retained messages:
   ```bash
   ./sensable backup                                     # just in case
   rm data/app/sensable.db* && rm -r data/mosquitto/data
   ```
   If you skip this, the simulated devices disappear from the dashboard automatically once
   Zigbee2MQTT publishes its own device list. Their history stays in the database.

## 4. Start Zigbee2MQTT and confirm it talks to the coordinator

```bash
./sensable up
./sensable logs zigbee2mqtt
```

Look for:
- `Starting zigbee-herdsman` → `Coordinator firmware version:
  '{"meta":{...,"revision":"7.4.x..."}}'`
- `Currently X devices are joined` and `Zigbee2MQTT started!`
- On first start: network key, PAN ID and extended PAN ID are generated and written to
  `data/z2m/secret.yaml` / `configuration.yaml`.

In the Sensable UI: **Settings → About** shows Zigbee2MQTT online, coordinator `EmberZNet`, channel
25.

**Back up now:** `./sensable backup`. `data/z2m` holds the network key and device database. Losing
it means re-pairing everything.

Common failures:
| Log says | Cause / fix |
|---|---|
| `Error: Failed to open serial port ... Permission denied` | `SENSABLE_ZIGBEE2MQTT_SERIAL_GID` doesn't match the device's group |
| `no such file or directory` for `/dev/serial/by-id/...` | wrong path in `.env`, or brltty grabbed it (step 1) |
| `ASH ... RSTACK timeout` / `Failed to start EZSP layer` | firmware too old or a hardware-flow-control image (step 2), or the wrong baud rate |
| `Resource busy` | something else holds the port: `sudo lsof "$(readlink -f "$DEV")"` |

## 5. Pair devices: router first

Open the Zigbee2MQTT admin page at `http://<host-LAN-IP>:8080`. It asks for the token in
`data/z2m/secret.yaml` (`frontend_auth_token`).

To pair from a phone or anywhere off the LAN, turn on the admin-only route instead
([ADR-0007](adr/0007-z2m-frontend-lan-only.md)): set `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE=true` in `.env`, add
DNS for `z2m.<domain>`, then apply the change as the README's
[Configuration](../README.md#configuration) section says. With `SENSABLE_TLS=local` or `acme`, the
certificate covers the name without further steps. With `tunnel`, add `z2m.<domain>` as a public
hostname as well. Behind your own proxy (`proxy`), the proxy needs the name and its certificate:
[exposure option C](exposure.md#option-c-behind-a-reverse-proxy-you-already-run-sensable_tlsproxy).
The page is then at `https://z2m.<domain>`, for users with the `admin` role, and still asks for
the token after sign-in.

Admins can pair from Sensable itself instead, once pairing is on: `features.pairing: true` in
`config/sensable.yaml` (then `./sensable up`), or **Pairing** under **Admin → Features** once an
admin has moved the `features` area into Sensable ([spec](specs/features-switch.md)). **Devices →
Pair devices** opens joining with a countdown and lists devices as they join and finish their
interview, and **Remove device** on a device's page unpairs it
([ADR-0015](adr/0015-pairing-from-the-zbui-ui.md)). However a device joins, **Devices → Set up
devices** lists it until it is renamed and, once locations are managed in Sensable, given a
location; its **Set up** button renames it in Zigbee2MQTT and, while each is managed in Sensable,
sets its location and settings, in one place ([spec](specs/device-adoption.md)). The Z2M frontend
can still rename it too.

An admin's device page, and its **Set up** panel, also have **Re-interview** and
**Reconfigure**, with or without `features.pairing` ([spec](specs/z2m-maintenance.md)).
Re-interview asks the device what it is again: use it when its model or readings are missing,
typically after an interview that failed while it slept. Reconfigure resends how often it
reports: use it when it has stopped reporting. Wake a battery device first by pressing its
button. Sensable answers at once and keeps track of the request for up to 10 minutes
([spec](specs/maintenance-tracking.md)): the device's row under **Set up devices** on the
Devices page shows it while it runs and how it ended, and the device page shows how it
ended. Until it ends, another request for that device is refused.

**Order matters.** Pair the mains-powered **plug first**. It's a Zigbee router and extends the mesh
to the greenhouse. Sensors pair to whatever is nearest, so they should find the plug.

1. **Plug** (`greenhouse_plug`): plug it in under the porch near the greenhouse.
   - Permit join: `./sensable pair 180`, **Devices → Pair devices** in Sensable, or "Permit join
     (All)" in the Z2M frontend.
   - Factory-reset the plug into pairing mode (THIRDREALITY: hold the button until the LED blinks;
     check the leaflet for the exact time).
   - When it shows up, **rename** it to `greenhouse_plug`: **Devices → Set up devices** in Sensable,
     or the Z2M frontend.
2. **Greenhouse sensor** (`greenhouse_th`): permit join again, then press and hold the SNZB-02WD's
   pairing button (about 5 s, until its LED/screen indicates pairing). Do this **inside the
   greenhouse** so it joins through the plug. Rename to `greenhouse_th` under **Devices → Set up
   devices** or in the Z2M frontend.
3. **Outdoor sensor** (`outdoor_th`): same procedure under the eave. Rename to `outdoor_th`, the
   same way.

Where labels, locations and alert rules still come from `config/sensable.yaml`, names must match
that file for them to apply; once an admin has moved them into Sensable, the file no longer sets
them, and the name matters only to you. Other names still show up in the UI, just without your
labels. Once an admin has moved locations into Sensable
(**Admin → Locations**), set a new device's location under **Devices → Set up devices**, and any
device's from its page.

## 6. Check the mesh

- **Link quality (LQI)** is on each device card in Sensable and in the Z2M frontend.
  - **> 80:** solid.
  - **30–80:** OK, but watch it.
  - **< 30:** fix the routing. Move the plug closer, re-orient the coordinator antenna, or add
    another router.
- The Z2M frontend's **Map** shows which parent each sensor uses. The greenhouse sensor should
  route through the plug.
- Battery sensors report on change (0.2 °C / 1 % RH) and at least hourly, so allow a few minutes.

## 7. Verify end to end

- [ ] All three devices are **Online** in Sensable with fresh "seen" times.
- [ ] Charts are filling in.
- [ ] Phone: open the site, **Add to Home Screen** (required for push on iOS), open it from the
      Home Screen, **Settings → Turn on notifications in this browser**, then **Send test**.
- [ ] Trigger a real alert: hold the greenhouse sensor in your hand (temperature rises), or
      temporarily set a rule like `above: 25` with `for: 0s`, then run `./sensable up`.
- [ ] Unplug the plug for ~10 minutes. You get a "Device offline" alert, then "Resolved" after you
      plug it back in. (Z2M marks routers offline after `availability.active.timeout`, default 10
      min.)
- [ ] Time a re-interview: on the plug's page press **Re-interview**, and note the seconds
      until "Re-interviewed …" or an error shows there. Then the same on `greenhouse_th`,
      pressing its button just before. Do the same with **Reconfigure**. If any takes more than
      a few minutes, record it in an issue: Sensable stops waiting at 10 minutes.

## 8. Backups

`./sensable backup` writes `backups/sensable-<timestamp>.tar.gz` with `.env`,
`config/sensable.yaml`, `secrets/` and `data/` (less `data/pomerium/autocert`, Pomerium's
certificate store). It contains secrets, so store it **encrypted and off this machine**. It is
readable by its owner only.

The stack keeps running while it is taken. The database is copied through its running container
(SQLite through the app, TimescaleDB through `pg_basebackup`), so the copy is consistent while
readings keep arriving (with the stack stopped, the files are copied as they are); Zigbee2MQTT
stops only while `data/z2m` is copied. It needs free space for a staged copy of `data/` beside the
archive, about twice the size of `data/` at its peak, removed when it finishes.

Schedule it nightly (crontab of the user who runs the stack). Only the command's normal output is
discarded, so cron mails you its errors:

```cron
17 3 * * * cd /path/to/sensable && ./sensable backup >/dev/null && find backups -name 'sensable-*.tar.gz' -mtime +14 -delete
```

Then copy `backups/` off the host with your usual tool (restic, rclone to encrypted storage, …).
Test a restore once on a spare machine: `./sensable restore backups/sensable-….tar.gz && ./sensable
up`. The network key in `data/z2m` lets a new host with the **same coordinator** take over without
re-pairing.

`./sensable restore` checks the archive before it changes anything, and refuses one holding
anything outside those four paths, a link, a device or a setuid, setgid or sticky bit, or missing
one of the four. It then stops the stack, moves the current `.env`, `config/sensable.yaml`,
`secrets/` and `data/` to `backups/restore-previous-<timestamp>/`, and extracts the archive as
files owned by the stack's user and readable by that user only; `data/pomerium/autocert` stays as
it was. If the restore fails or is interrupted, the previous files are put back. Once the restored
stack works, delete the `restore-previous-` directory (no sudo needed): it holds secrets too.

An archive's `.env` chooses the stack's images and Compose files, so restore only an archive you
trust as much as your own `.env`.
