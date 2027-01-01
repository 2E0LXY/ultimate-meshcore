# Ultimate MeshCore — User Manual

**Version 0.1.24** · Covers the repeater and the **Ultimate MeshCore Client** firmware for Heltec V3 / V3.2 (and the Heltec V4 builds). Sections marked *(coming soon)* describe features that are planned but not in this release.

---

## Contents

1. [What is Ultimate MeshCore?](#1-what-is-ultimate-meshcore)
2. [What you need](#2-what-you-need)
3. [Installing the firmware](#3-installing-the-firmware)
4. [First-time setup](#4-first-time-setup)
5. [The device display and button](#5-the-device-display-and-button)
6. [The web interface](#6-the-web-interface)
7. [Dashboard](#7-dashboard)
8. [Radio](#8-radio)
9. [Mesh & routing](#9-mesh--routing)
10. [Identity & access](#10-identity--access)
11. [Regions](#11-regions)
12. [Network (WiFi, hotspot, services, time)](#12-network)
13. [MQTT](#13-mqtt)
14. [Bridge](#14-bridge)
15. [Power & hardware (GPS, display)](#15-power--hardware)
16. [Neighbours, routes, trace and live traffic](#16-neighbours-routes-trace-and-live-traffic)
17. [Console](#17-console)
18. [Firmware updates](#18-firmware-updates)
19. [Backup, restore and factory reset](#19-backup-restore-and-factory-reset)
20. [Using apps and other tools](#20-using-apps-and-other-tools)
21. [Ultimate MeshCore Client](#21-ultimate-meshcore-client)
22. [Security](#22-security)
23. [Troubleshooting](#23-troubleshooting)
24. [Command reference A–Z](#24-command-reference-az)
25. [Glossary A–Z](#25-glossary-az)

---

## 1. What is Ultimate MeshCore?

Ultimate MeshCore (UMC) is firmware for LoRa radios that run the [MeshCore](https://github.com/meshcore-dev/MeshCore) mesh network. It is fully compatible with standard MeshCore nodes and apps, and adds:

- a **web interface** in your browser for every setting,
- a **setup wizard** on its own WiFi hotspot,
- **firmware updates** from the internet, from a file, or with a USB web flasher,
- up to **three saved WiFi networks**, static IP, a `.local` name, and an automatic **rescue hotspot**,
- a **display** that cycles through the address, settings and live traffic,
- MQTT observer uploads, ESP-NOW bridging, telnet, region presets, backup and restore.

It builds on upstream MeshCore 1.17.1 and the MeshCore-EastMesh fork, and brings in ideas from many community projects (see `docs/umc/SOURCES.md`).

### Firmware types

| Type | What it does | Status |
|---|---|---|
| **Repeater** | Relays mesh packets to extend coverage. Managed over WiFi, USB, or remotely over the mesh. | Available (Heltec V3/V3.2) |
| **Ultimate MeshCore Client** (companion) | Your personal radio: the MeshCore apps over Bluetooth, USB and WiFi at the same time, plus a complete messenger in the browser. | Available (Heltec V3/V3.2; V4 builds published) |
| **Room server** | A shared message board on the mesh. | *(coming soon)* |

### Supported hardware

| Board | Repeater | Client |
|---|---|---|
| Heltec WiFi LoRa 32 V3 / V3.2 | ✅ | ✅ |
| Heltec V4 (OLED, TFT, R8) | ✅ (not yet tested on hardware) | ✅ (not yet tested on hardware) |
| LilyGo T-Deck / T-Deck Plus | — | ✅ touch client with home dashboard, radio meters and maps (not yet tested on hardware) |
| LilyGo T-TWR with SX1262 add-on | *(coming soon)* | *(coming soon)* |

---

## 2. What you need

- A supported board and a suitable **antenna for your band** (never transmit without an antenna).
- A **data** USB cable (some cables only charge).
- For USB flashing: a computer with **Chrome** or **Edge**.
- For setup: any phone, tablet or computer with WiFi and a web browser.
- Optional: a home WiFi network (2.4 GHz only) for remote management, internet updates and MQTT.

---

## 3. Installing the firmware

### 3.1 Web flasher (easiest)

![The web flasher: pick the board and the firmware type, then Install](../images/web-flasher.png)

1. Open **https://2e0lxy.github.io/ultimate-meshcore/** in Chrome or Edge on a computer.
2. Choose your **board** and **firmware type**.
3. Plug the device in, press **Install**, select the USB serial port and flash the fixed firmware image.
4. Keep the device connected while the installer writes and verifies the image.
5. When asked **“Erase device?”**:
   - **No** — update an existing MeshCore / EastMesh / UMC device and **keep** its identity, name, radio settings and everything else.
   - **Yes** — fresh install. All data is erased and a new identity is created.
6. Wait for “Installation complete” and close the installer. The device restarts.
7. Optional: use **Configure the installed device over USB** after the device restarts. It supports WiFi and backup WiFi, every bundled MeshCore frequency preset, multiple regions from the weekly GB community catalogue, a home region, node name, passwords, location, timezone, PIN, hostname, TX power, MQTT analyzer setup and the role's airtime limit. Select the same port and press **Apply setup to installed device**. Credentials stay in browser memory only; they are not embedded in the fixed firmware image, placed in a URL or uploaded, and password boxes are cleared on success.

This post-install USB step is deliberate: it gives each device its settings after the published build is installed, without modifying the firmware image or exposing secrets in a custom binary. It works with both repeater and Ultimate MeshCore Client builds.

Repeater builds include the packet/status MQTT publisher used by services such as Let's Mesh, MeshMapper, waev and EastMesh. They authenticate with the repeater's MeshCore identity and publish directly over WiFi, covering the normal `meshcoretomqtt` forwarding use case without a permanently attached Raspberry Pi. The external `meshcoretomqtt` project remains useful for stock firmware, USB debug forwarding and its separately secured remote-serial feature; UMC does not enable remote command execution from public brokers.

### USB Web Client

The flasher page remains useful after installation. In **USB Web Client**:

1. Press **Connect device** and choose the serial port. The page automatically tries both the repeater text bridge and the Ultimate MeshCore Client framed bridge, then shows the node name, board, role, UMC version and setup state.
2. Use **Apply setup to installed device** above while connected to finish or change first-boot settings without choosing the port again.
3. Pick a common function such as radio, WiFi, network, regions, neighbours, routes or statistics, or type any command from the command reference and press **Enter**.
4. Use **↑** and **↓** to revisit command history. Password, PIN, private-key and secret values in commands are redacted from the transcript. Restart, erase, update and other disruptive commands require confirmation.

The Web Client keeps the port open until **Disconnect** is pressed or the cable is unplugged. It does not upload the transcript or device data.

The flasher always offers the **latest build** of the `main` branch.

If the port doesn't appear: hold **PRG/BOOT**, tap **RST**, release **PRG**, and try again. Windows may need the CP210x USB driver.

### 3.2 esptool (command line)

Fresh install (erases everything):

```bash
esptool --chip esp32s3 erase-flash
esptool --chip esp32s3 write-flash 0x0 ultimate-meshcore-<version>-heltec_v3_repeater-merged.bin
```

Update and keep settings:

```bash
esptool --chip esp32s3 write-flash 0x0 bootloader.bin 0x8000 partitions.bin 0xe000 boot_app0.bin 0x10000 firmware.bin
```

Binaries are attached to the **latest** release on GitHub and published on the flasher site.

> **Back up first.** `esptool --chip esp32s3 read-flash 0 0x800000 backup.bin` saves the whole 8 MB flash (identity and settings included) so you can restore it exactly.

### 3.3 Building from source

```bash
git clone https://github.com/2E0LXY/ultimate-meshcore
cd ultimate-meshcore
pio run -e umc_heltec_v3_repeater
```

---

## 4. First-time setup

![The setup wizard on a new device](../images/setup-wizard.png)

A new or erased device, or one where you run `setup start`, enters **setup mode**.

1. The display shows **SETUP: join WiFi**, the hotspot name `UMC-Setup-XXXX` and **Open – no password**.
2. Join that WiFi network from your phone or computer. The setup page usually opens by itself. If not, browse to **http://192.168.4.1**.
3. Follow the wizard:

| Step | What you set | Notes |
|---|---|---|
| Welcome | — | Shows the board, firmware type and version. Nothing is saved until the end. |
| Region & radio | Radio preset, TX power, duty cycle | Pick the preset used by your local mesh. In the UK/EU 869.4–869.65 MHz band the wizard suggests a **10 %** duty cycle, the legal limit there. |
| Name & location | Node name, optional latitude/longitude | **Pick from map…** opens OpenStreetMap; paste the coordinates or map link. Location is rounded to about 100 m. |
| Admin password | Admin password (8+ characters), guest password (repeaters) | Protects the web page, telnet and remote admin over the mesh. |
| Home WiFi | Network name and password | **Scan** lists nearby networks. Skip to stay on the hotspot. |
| Services | Telnet, MQTT location code | Everything can be changed later. |
| Review | — | Shows exactly what will change, then **Apply & finish**. |

4. The device joins your WiFi. Reconnect your phone/computer to your home network and open **http://umc-<name>.local/** or the IP address shown on the display.

Existing settings are **kept and pre-filled**: running setup again only changes what you edit.

---

## 5. The device display and button

### Display cycle

By default the display repeats this cycle:

| Screen | Default time | Shows |
|---|---|---|
| **Network** | 6 s | WiFi name, `.local` name, signal, and the **IP address flashing** in a bar. In setup mode: hotspot name and “Open – no password”. In rescue mode: hotspot name and PIN. |
| **Radio** | 5 s | Frequency, bandwidth, SF, CR, TX power, duty cycle, RX gain, AGC, noise floor |
| **Mesh** | 5 s | Node name, repeat on/off, flood hops, advert intervals, loop detection, path hash size, TX/RX delays |
| **WiFi** | 5 s | SSID, IP, signal and channel, hotspot mode, web and telnet status |
| **Status** | 5 s | Uptime, battery, UTC clock, packets received/sent, UMC version |
| **Traffic** | 60 s | Packets per minute and the last 5 packets, e.g. `RX CHAN F3 -97/6` (received channel message, flood, 3 hops, −97 dBm, SNR 6) |

Change the timings on **Power & hardware → Display** or with `set display.ip|page|traffic <seconds>`. For the IP to flash exactly once a minute, set traffic to 35 s.

Display modes (`set display.mode`):

- `cycle` — the cycle above (default)
- `status` — network screen only
- `off` — blank; press the button to wake it

`set display.timeout <seconds>` blanks the screen after that long without a button press (0 = never). Long-term installs benefit from blanking to reduce OLED burn-in.

### Button (PRG)

| Action | Result |
|---|---|
| Short press | Wake the display, then step through Network → Radio → Mesh → WiFi → Status → Traffic. The automatic cycle pauses for 30 s. |
| Long press | Power off the device. |

---

## 6. The web interface

![Every setting has a ? with what it is, how to use it, why it matters and how it works](../images/repeater-help.png)

Open `http://<device IP>/` or `http://umc-<name>.local/` from any device on the same network.

- **Sign in** with the admin password. Sessions end after 30 minutes idle (`set http.timeout`).
- After 5 wrong passwords, sign-in is locked for 1 minute.
- Sign-in is refused while the admin password is still the factory default `password`. Change it over USB (`password <new>`) or re-run setup.
- The sidebar lists every page. On a phone, tap ☰.
- Each setting has its own **Save** button, and **Save all changes** saves everything you edited (changed fields are outlined). Replies from the device appear beside each field and as pop-ups.
- If the device reboots or moves networks, a **Device not reachable** screen explains why, links to its home-network address, and reconnects automatically.

Every web setting is a normal command. You can do the same from the USB serial console, telnet, or remotely over the mesh (see [§23](#24-command-reference-az)).

---

## 7. Dashboard

![The repeater's dashboard](../images/repeater-dashboard.png)

- **Node summary**: uptime, battery, UTC clock, packets received/sent, neighbour count, transmit queue, repeat status, free memory.
- **Network**: WiFi network, LAN IP, signal, hotspot, `.local` name, MQTT status.
- **Radio**: preset name, frequency, BW · SF · CR, TX power, noise floor, last RSSI/SNR, TX airtime.
- **Quick actions**: flood advert, zero-hop advert, **Set clock from this browser**, refresh.
- A banner appears when a **firmware update is available**.

The dashboard refreshes every 15 seconds.

---

## 8. Radio

![Radio settings](../images/repeater-radio.png)

All nodes in a mesh must use the same **frequency, bandwidth and spreading factor**. The coding rate can differ.

| Setting | Command | Range / default | Explanation |
|---|---|---|---|
| Preset + frequency/BW/SF/CR | `set radio <MHz>,<kHz>,<SF>,<CR>` | e.g. `869.618,62.5,8,8` | Applies **immediately** on UMC (no reboot). |
| TX power | `set tx <dBm>` | 1–22 | Radio chip power. Boards with an amplifier (Heltec V4) add gain on top. Stay within your licence or local limits. |
| Duty cycle | `set dutycycle <%>` | 1–100, default 50 | Maximum share of time spent transmitting. **UK/EU 869.4–869.65 MHz: 10 %.** |
| RX boosted gain | `set radio.rxgain on\|off` | on | Better receive sensitivity for slightly more current. |
| AGC reset interval | `set agc.reset.interval <s>` | 0 = off, multiples of 4 | Periodically resets the receiver's gain control. **4** cures “deafness” caused by strong nearby signals. |
| Channel activity detection | `set cad on\|off` | off | Listens for LoRa activity before transmitting. |
| Interference threshold | `set int.thresh <n>` | 0 | Defers transmission when the channel is noisy. |
| Temporary radio test | `tempradio <MHz>,<kHz>,<SF>,<CR>,<minutes>` | — | Tries settings for a while, then reverts. Not saved. |
| Trial of a safe setting | `tryset <secs> <key> <value>`, then `tryset keep` / `revert` / `status` | 30–3600 s | Applies one setting live **without saving**; it goes back by itself when the time runs out or on reboot, `keep` saves it. One at a time; `set` of those same settings is refused meanwhile (other `set` commands still work). Only settings chosen to be recoverable by the timer, each with a range limit (duty cycle, airtime factor, advert intervals, flood hop limits, delays, AGC reset, multi acks); `tryset keys` lists them. Start, keep, revert and expiry are logged on the serial console. Radio frequency/bandwidth/SF/CR, TX power, passwords, WiFi and MQTT cannot be trialled; use `tempradio` for radio tests. |

**Presets** (same as the MeshCore apps): EU/UK Narrow (869.618 MHz, 62.5 kHz, SF8), EU/UK Medium Range, EU/UK Long Range, Switzerland, Czech Republic, Portugal 869/433, EU 433 MHz, USA/Canada, USA Arizona, USA Philly, Australia (and Narrow, Mid, SA/WA/QLD), New Zealand (and Narrow), Vietnam.

---

## 9. Mesh & routing

![Mesh and routing settings](../images/repeater-mesh.png)

*(Repeaters and room servers)*

| Setting | Command | Range / default | Explanation |
|---|---|---|---|
| Repeat | `set repeat on\|off` | on | Turn packet relaying on or off. |
| Loop detection | `set loop.detect off\|minimal\|moderate\|strict` | minimal | Drops flood packets that appear to be looping. |
| Advert path hash size | `set path.hash.mode 0\|1\|2` | 0 (1 byte) | Size of this node's ID in its own adverts. 2- and 3-byte IDs are safe on firmware 1.14+. Doesn't affect what it forwards. |
| Max flood hops | `set flood.max <n>` | 0–64, 64 | Floods that have already travelled more hops are not repeated. |
| Max hops, unscoped | `set flood.max.unscoped <n>` | 0–64 | Hop limit for packets without a region. |
| Max hops, adverts | `set flood.max.advert <n>` (alias `advert.hops.max`) | 0–64, 8 | Hop limit for flooded adverts. |
| Max hops, channel messages | `set group.hops.max <n>` | 0–64, 64 | How far public/group channel messages are relayed. 0 = never relay them. |
| Extra ACKs | `set multi.acks 0\|1` | — | Sends acknowledgements twice for reliability. |
| Flood retransmit delay | `set txdelay <0–2>` | 0.5 | Random wait before repeating floods, which reduces collisions. |
| Direct retransmit delay | `set direct.txdelay <0–2>` | 0.2 | The same for direct (routed) packets. |
| RX delay | `set rxdelay <0–20>` | 0 | Experimental: stronger-signal repeaters forward first. |
| Zero-hop advert | `set advert.interval <minutes>` | 0 or 60–240 | Announces the node to direct neighbours. |
| Flood advert | `set flood.advert.interval <hours>` | 0 or 3–168 | Announces across the mesh. UK guidance: use an **odd** number of hours (e.g. 51). |

Actions: `advert` (flood advert now), `advert.zerohop`, `discover.neighbors`.

---

## 10. Identity & access

![Identity & access: the node's name, position, owner details and public key, and the admin and guest passwords](../images/repeater-identity.png)

| Setting | Command | Explanation |
|---|---|---|
| Node name | `set name <name>` | Up to 23 bytes when a location is included, 31 without. |
| Latitude / longitude | `set lat <deg>`, `set lon <deg>` | Optional. Round to 2–3 decimals to avoid pinpointing your home. **Set location from map…** helps. |
| Owner info | `set owner.info <text>` | Shown to others on request. `\|` becomes a new line. |
| Admin password | `password <new>` | Minimum 8 characters recommended (the web page requires it). |
| Guest password | `set guest.password <pw>` | Blank lets anyone log in as guest to view basic stats. Never reuse other passwords here: admins can read it remotely. |
| Public key | `get public.key` | This node's identity. |
| Private key | `get prv.key` / `set prv.key <hex>` | Keep it secret. Importing a key makes this device take over that identity (after reboot). |
| Permissions (ACL) | `setperm <pubkey> <0-3>` | 0 guest, 1 read-only, 2 read-write, 3 admin. Omit the number to remove. |

---

## 11. Regions

![Regions](../images/repeater-regions.png)

Regions limit how far **flood** traffic spreads, so local chatter stays local.

- Each repeater keeps a **region tree**. `*` is everything without a region.
- **F / Flooding on** means the repeater repeats floods for that region.
- Public region identifiers are exact, **case-sensitive**, 1–29 bytes long, and use only lowercase `a-z`, digits and `-`. Up to 32 regions can be stored.
- Changes work immediately but are **lost on reboot** until you press **Save regions** (`region save`).
- Keep wildcard `*` flood-enabled for unscoped messages and older clients unless your community has explicitly agreed otherwise.

On the **Regions** page:

- The tree lists every region. Each row has a **Flooding** switch, **Set home** and **Remove**. Remove deletes sub-regions first and asks before doing so.
- **LocalMesh presets** implement the documented Great Britain hierarchy (`gb` with a selected `gb-*` child) and the separate island-of-Ireland hierarchy (`ioi` with `bhd`, `snn`, `dub`, `noc`, or an optional code). Do not mix these conventions on an Ireland repeater.
- **Add region** creates a region under a parent.
- **Define in one line** uses `region def`, e.g. `gb gb-yor|gb gb-nwk`.

Commands: `region`, `region put <name> [parent]`, `region remove <name>`, `region allowf <name>`, `region denyf <name>`, `region home <name>`, `region default <name>`, `region def <tokens>`, `region preset <code>`, `region save`. See the [LocalMesh regional configuration guide](https://localmesh.co.uk/meshcore-region-configuration/) for the shared codes.

---

## 12. Network

![Network: WiFi networks, address, hotspot, services and time](../images/repeater-network.png)

### 12.1 WiFi networks

- Save up to **three** networks. The device tries them in order and moves to the next if one fails.
- **Scan…** lists nearby networks. Tap one to fill in its name.
- Passwords are never shown, only “password set”.

| Command | Explanation |
|---|---|
| `set wifi.ssid <name>` / `set wifi.pwd <pw>` | Network 1 |
| `set wifi.ssid2 …` / `set wifi.pwd2 …`, `wifi.ssid3` / `wifi.pwd3` | Networks 2 and 3 |
| `wifi clear <1-3>` | Forget a network |
| `wifi scan` then `get wifi.scan` | Scan |
| `get wifi.status` | Connection, IP, channel, signal, gateway health |
| `wifi reconnect` | Drop and rejoin |
| `set wifi.enabled on\|off` | WiFi radio on/off (off also stops the hotspot, except during setup) |
| `set wifi.powersaving none\|min\|max` | WiFi power saving (more saving = slower web page) |

The device checks every 30 seconds that your router is still reachable. If the router stops responding for 3 minutes, it reconnects by itself.

### 12.2 IP address and name

| Command | Explanation |
|---|---|
| `set net.ip dhcp` | Automatic address (default) |
| `set net.ip <ip> <mask> <gateway> [dns]` | Static address, e.g. `192.168.1.50 255.255.255.0 192.168.1.1` |
| `set net.hostname <name>` | Blank = automatic `umc-<node name>` |
| `set net.mdns on\|off` | `http://<hostname>.local/` on the network |

### 12.3 Hotspot (access point)

| Mode (`set ap.mode`) | Behaviour |
|---|---|
| `auto` (default) | Hotspot for **first setup** (open network), and a **rescue hotspot** whenever no saved WiFi has connected for `ap.rescue` seconds (default 60). Rescue stops once WiFi is back and nobody is using it. |
| `on` | Always on, alongside WiFi |
| `off` | Never (setup mode still uses it) |

- The hotspot address is always **192.168.4.1**. Any website you type redirects to the device page.
- The **setup hotspot** is open (no password).
- **Rescue** and **always-on** hotspots use `ap.password`, or the **device PIN** if none is set. The PIN is 8 digits, shown on the display, and changed with `set pin <8 digits>`.
- `get ap.status` shows whether it's up and how many clients are connected.

### 12.4 Services

| Command | Default | Explanation |
|---|---|---|
| `set http on\|off` | on | Web interface on port 80 |
| `set http.timeout <minutes>` | 30 | Idle sign-out time |
| `set telnet on\|off` | off | Password-protected command line on port 23. Only starts once the admin password is not the default. Plain text: use on trusted networks only. |
| `set web on\|off` | off | The classic EastMesh HTTPS panel on port 443 (uses more memory) |
| `set web.stats on\|off` | — | Stats history for the classic panel |

### 12.5 Time

- The mesh always uses **UTC**. On WiFi the clock sets itself from time servers (`ntp.server1–3`, default `uk.pool.ntp.org`, `time.cloudflare.com`, `time.google.com`).
- Without WiFi, use **Set clock from this browser** on the dashboard or firmware page, or `time <epoch seconds>`.
- `set timezone <POSIX TZ>` only affects local-time display (default Europe/London).
- The Heltec V3 has **no backup clock battery**: after a power cut, the time is wrong until WiFi or you set it again.

---

## 13. MQTT

![MQTT: the UMC Net switch at the top, everything else under Advanced](../images/repeater-umcnet-join.png)

MQTT uploads what the repeater hears to network maps and analysers.

1. Set a **location code** (IATA airport code for your area, e.g. `LBA`): `set mqtt.iata LBA`. Brokers stay idle while it is `UNSET`.
2. Enable **up to two brokers**: `set mqtt.meshmapper on` (global), `set mqtt.waev on`, `set mqtt.eastmesh-au on`, or a **custom** broker.
3. Choose what to publish: `mqtt.packets`, `mqtt.raw`, `mqtt.tx`, `mqtt.status` (on/off).
4. Optional: `mqtt.owner <64-hex public key>` and `mqtt.email <address>` identify you to brokers that use JWT authentication.

Custom broker: `set mqtt.custom on`, `mqtt.custom.host`, `mqtt.custom.port`, `mqtt.custom.transport tcp|wss`, `mqtt.custom.username`, `mqtt.custom.password`.

**UMC Net: joining repeaters over the internet.** Point the custom broker at a broker you run (the `server/umcnet` folder of this repository sets one up in a few minutes: `wss://net.<your domain>/mqtt`), then:

| Setting | Meaning |
|---|---|
| `set mqtt.iata <code>` | The area. Repeaters only exchange packets with others using the same code. |
| `set mqtt.raw on` | Publish every packet this repeater hears (as `meshcore/<area>/<device id>/raw`), so others can pick them up. |
| `set mqtt.advert.verify on\|off` | Check each advert heard by radio (structure and signature, the mesh's own rule) before publishing it, and drop corrupted ones. Default **on**. Each distinct advert is checked once (repeats reuse the verdict); fresh checks are limited to a burst of 2 and 2 a second, the rest are counted as `advert_skip` and not published. `get mqtt.advert` shows the checks, `mqtt.advert_drop`, `advert_skip` and repeats (also `stats.advert_drop` and `stats.advert_skip` in the status message sent to a custom broker). A valid signature is not trust: it only shows the advert is intact. |
| `set mqtt.tx off` | Publish only what it hears by radio, not what it transmits (avoids the same packet arriving twice). |
| `set mqtt.custom.bridge on` | **Also listen** for the other repeaters' packets and pass them to the mesh as if they had arrived by radio. The mesh drops anything it has already seen, so nothing loops, and forwards the rest by its normal rules (hop limit, regions, duty cycle). Off by default. |
| `set mqtt.custom.rate <1-120>` | Most packets a minute passed on from the network (default 20). Extras are dropped and counted. |
| `get mqtt.custom.bridge` | Whether it is on, and how many packets were heard, passed on and dropped. |
| *Targeted sending* | A packet on the broker can name the repeaters allowed to pass it on (`"target":"<id>[,<id>]"` in its JSON). The dashboard uses this to send a reply through only the repeater that heard the original. A repeater whose id is not in the list ignores the packet; with no target, every bridging repeater takes it, as before. Repeaters running older firmware ignore the target and pass everything on. |

Packets from the network are transmitted over the air, so they count against the repeater's duty cycle on 869 MHz; the rate limit and the mesh's own airtime budget keep that in check. Give each repeater its own broker account bound to its device id (`umcnet-user add <name> repeater --device <id>`), so it can only publish under its own topic.

Each status and telemetry message carries `boot_id`, a random 64-bit value (16 hex characters) chosen at every boot, so the dashboard can tell a restart from a gap. It is not stored and identifies nothing. It is sent to the custom (your own) broker only, not to the public brokers.

Status: `get mqtt.status` shows WiFi, time sync, location code and each broker (`conn` = connecting, `up` = connected). Topics are `meshcore/<IATA>/<device>/packets|raw|status`.

### 13.1 Catch-up for clients

A client that was offline can ask the dashboard for the last hour of channel messages (UMC Net dashboard 2.28 or later; run `umcnet-user sync`
or re-run `install-dash.sh` so the access lists gain the new topics).

* The dashboard keeps every group packet its repeaters hear or send for an hour, whether or not it holds the channel key.
* On connecting, the client publishes `{"since": <unix seconds>}` to `umcnet/v1/<area>/replay/req/<ID>` (`<ID>` is its 64 capital hex digit client id). `since` is never taken as older than one hour ago.
* The dashboard answers on `umcnet/v1/<area>/replay/<ID>`: up to 500 packets, oldest first, each `{"origin_id","timestamp","type":"RAW","data":"<hex>","direction":"rx|tx","snr","rssi","replay":1}`, then `{"done":1,"n":<count>}`. Not retained.
* One request per client id every 20 seconds; extra requests are ignored. A client may write only its own request topic and read only its own replay topic. Replays are never sent on `meshcore/.../raw`, so no repeater re-transmits them.

### 13.2 Sensor telemetry

A repeater with a battery gauge or sensors reports them to the UMC Net broker (UMC Net dashboard 2.30 or later; run `umcnet-user sync` or re-run `install-dash.sh` so the access lists gain the new topic).

* The repeater reads its sensors every 60 seconds (`SENSOR_READ_INTERVAL_SECS`) and publishes to `meshcore/<area>/<ID>/telemetry` when a value has moved by more than a default step (voltage 0.05 V, temperature 0.5 °C, humidity 2 %, pressure 1 hPa), and in any case at least every 15 minutes so a quiet sensor can be told from a dead repeater. If nobody is listening it does not read the sensors at all.
* Message: `{"timestamp","origin","lpp":"<hex>"}`, where `lpp` is the Cayenne LPP buffer. It goes to the UMC Net broker only, never to the public brokers.
* The dashboard keeps 90 days of readings (never under 8; **Settings > Checks**) and shows them on the **Sensors** tab: a **Presence timeline** (a strip per presence sensor over 1 h, 6 h, 24 h or 7 days: green when someone was detected, grey when clear, dark when there was no data, with the movement score as a line and the share of time occupied, the number of detections and when someone was last seen), then the latest value of every sensor with its 24 hour low and high and a 24 hour line. The app shows the newest readings on its **Sensors** tile.
* Over the radio, a client can ask the repeater to push telemetry only when values change: see `docs/payloads.md`, "Telemetry subscribe". Idea taken from `ripplebiz/MeshCore-sensor-playground` (`repeater-telem-push`).

### 13.2a Dashboard housekeeping, checks and alerts (dashboard 2.34)

* **Backup:** once a day (at or after 03:00 UTC, **Settings > Checks**) the dashboard copies its database with SQLite's online backup to a `backups` folder beside it (`DASH_BACKUP_DIR` to move it, `DASH_BACKUP=0` to switch off), checks the copy, then renames it into place (mode 0600). The newest 7 are kept. It is skipped, and flagged on the Checks card, if free space is under twice the database. Last time, size and result show on the Checks card and in `/api/overview` as `backup`. To restore: stop the dashboard, copy a `dash-*.sqlite` over `dash.sqlite`, delete `dash.sqlite-wal` and `-shm`, start it.
* **Retention:** traffic statistics (with routes, SNR and hop counts) **400 days** (the default since 2.34; 2.37 had lowered it to 30), sensor and airtime readings 90 days, trimmed hourly in small batches. Both are set in **Settings > Checks**. **Nothing is deleted until the first database backup has succeeded** (unless backups are switched off with `DASH_BACKUP=0`), so a new or restored install never trims before it has a copy. Growth is bounded as well as aged out: a repeater's sensor readings are stored at most every 20 seconds, new route rows are capped at 2,000 per clock hour (the busiest paths are kept; the dropped count is in `count.routes_dropped`) and 150,000 in all, and the new-node list at 50,000 rows. A half-written `.tmp-dash-*.sqlite` left in the backup folder by a crash is deleted when the next backup starts.
* **ID clashes:** repeaters are named in a packet's path by the first 1, 2 or 3 bytes of their key. Repeaters sharing a prefix are listed on the Checks card: 1 byte is information only (normal on a big mesh), 2 bytes amber if one of them is yours (otherwise information only), 3 bytes red. This is a clash of short IDs, not a sign of a stolen key. Each new 2 or 3 byte clash sends one alert (remembered in `collisions.json`, so a restart does not repeat it). Repeaters not heard for 30 days are ignored.
* **Airtime:** each repeater's transmit and receive airtime counters (from its status message) are stored once a minute and charted on **Traffic > Airtime and duty cycle** over 1 h, 6 h, 24 h and 7 d (`/api/airtime?hours=`). A reboot (counter goes backwards, or the status `boot_id` changes) leaves a gap, not a zero. An alert is sent when transmit time averages 10 % or more for 15 minutes, once, with a recovery message when it falls under 8 %; a new alert waits 30 minutes after a recovery. A changed `boot_id` also shows a "Rebooted" line on the Checks card for an hour; a repeater that sends none is simply unknown.
* **New nodes:** a node heard for the first time is listed on **Traffic > New nodes** and alerted (at most 6 an hour, and not in the first 30 minutes after the dashboard starts). Nodes already known when 2.34 first starts are recorded silently as the baseline.
* Alerts go to the address under **Settings > Alerts** (ntfy or any web address); each of the three has its own switch there.

### 13.2b Route health, node analytics, battery trend and silent limits (dashboard 2.35)

* **Observed routes** (**Traffic**, `/api/routes`): every path a flood packet was heard to take, ending at the repeater of ours that heard it, with when it was last seen and how many times in the last 24 hours and 7 days (receptions per whole clock hour; a packet heard by two repeaters counts twice). State: **live** (seen within 60 minutes), **stale** (older), **silent** (nothing for 12 hours), **unknown** (the hearing repeater is not connected now, or the dashboard has not been running long enough to say). The two limits and the "busy" level (20 packets in 7 days) are in **Settings > Checks**. This is what the radios observed, not link quality: a quiet route may only be unused, and a short hop ID shared by two repeaters can show the wrong name. Direct-routed packets are not counted (their path is the one still to go, not the one taken).
* **Silent route alert** (off by default, **Settings > Alerts**): sent once when a busy route (at or over the busy level in 7 days) goes silent; it recovers only when the route is live again (stale is not enough), and is not repeated within 6 hours of a recovery. More than three at once are sent as one message. The alert state is kept in the database, so a restart repeats nothing.
* **Node analytics** (**Traffic**, `/api/node?id=<64 hex key>&days=1..30`; without `id` it lists the busiest nodes): SNR over time (hourly average with lowest and highest), how many hops its packets had, and a heatmap of packets per hour for the last 7 days (UTC). SNR is recorded only for packets heard with no repeater in between (flood, 0 hops), because anything else is the last repeater's signal, not the node's; it starts when 2.35 is installed, and a node with none shows "no data". On the heatmap a dashed cell means nothing was being recorded in that hour, which is different from a quiet hour. Hop counts are the path length in the packet as heard.
* **Battery trend** (**Sensors**, `/api/battery?hours=1|6|24|168`): the repeater's own battery voltage (sensor channel 1) with the low limit (3.50 V, **Settings > Checks**) as a dashed line. An estimate of the time until the low limit appears only when there are at least 6 hours of readings since the last charge (a rise of 0.15 V) or gap in readings (3 hours), the last reading is under an hour old, the voltage is falling and a straight line fits it. It is a rough guide, not a prediction.
* **Silent limit per repeater** (**Settings**): a repeater can have its own number of minutes (2 to 1440) instead of the global "silent after". The silent alert is sent once, with a recovery message when the repeater is well back (inside half its limit), and not again within 30 minutes of that. A dashboard that has lost its broker link does not raise silent alerts. State is kept in the database across restarts.
* **ID clash line:** the 1-byte clash line on **Diagnostics** is collapsed; click it to see the prefixes.
* New tables `routes`, `snr` and `alertstate`; routes and SNR are trimmed with the traffic statistics (never under 8 days).

### 13.2c Map publishing, Watchtower and advice (dashboard 2.36)

* **Publish to map.meshcore.dev** (**Repeaters** tab, administrator only). **Off until you tick "Allow the administrator to publish a repeater to map.meshcore.dev" in Settings > General.** It is never automatic and never bulk: one button per repeater, one repeater per request. The dashboard POSTs `{"links": ["meshcore://<hex>"]}` to `https://map.meshcore.dev/api/v1/nodes`, the same request `meshcore-cli upload_contact` makes. The link is the repeater's own advert, the same bytes the apps export under Share. Because the dashboard did not keep adverts before, 2.36 stores the **newest signature-checked advert of each of your own repeaters** (one row each, table `adverts`; heard from another repeater or from the repeater's own transmitted packets). The signature is checked when it is stored and again when you publish; the path is removed (it is not signed). A repeater with no stored advert, one older than 7 days, or one whose advert has no position cannot be published, and the table says why. Pressing the button asks you to confirm, naming the position, because **the name and location become public**; the dashboard cannot take it off the map again (use the MeshCore app). **The confirmation is bound to what you were shown (2.38):** the first request returns the name, position and a token, valid for 120 seconds, that is a keyed hash over who is publishing, the repeater, the exact stored advert, and that name and position; the second request must present it. If the repeater sent a newer advert while the dialog was open, the token is refused and you are shown the new name and position instead. The enabled switch and the administrator check are made again on the second request, and the one-a-minute slot is taken *before* the request goes out, so a double click cannot publish twice. The map's HTTP status and reply are shown as they came, and every attempt is in the audit log. Requests use TLS with certificate and host name checked, a 15 second timeout and never follow a redirect (a redirect is reported as a failure). A second request for the same repeater within a minute is refused. The map's reply format is not documented here: any 2xx is treated as accepted.
* **Watchtower** (**Diagnostics**, `/api/watchtower`): everything below is advisory; nothing is applied to a repeater.
  * **Maximum flood hops.** From flood packets only (a direct-routed packet's hop count is the path still to travel, not the path travelled), each repeater's 95th percentile of hops heard, plus one, between 2 and 64, shown beside the current `flood.max` when the dashboard has read it. It needs at least 200 flood packets over at least 3 days, otherwise "not enough data". Counts are kept from 2.36 (table `hophist`, trimmed with the traffic statistics). It describes what reaches that repeater, not what it should forward; do not set it blindly.
  * **Signal getting worse.** For each repeater or room server heard directly (flood, 0 hops, table `snr`), the median of the hourly mean SNR over the last 24 hours against the median over the 7 days before. Needs the minimum number of packets in both periods (default 20), at least 3 hours of data in the last 24 hours and 12 in the week before; otherwise it is left out (missing data is never treated as 0 dB). An alert is sent once when it is worse by the set number of dB (default 4), recovers when back under half of that, and not again within 12 hours of a recovery. More than three at once are one message. State is kept in the database. The reading is the signal at whichever of your repeaters heard the node, so a moved antenna or a node that was carried away looks the same as a worse link.
  * **Clocks.** Each repeater's or room server's own clock, from the timestamp in its signature-checked adverts, against the time the dashboard heard it (median of up to five samples in 48 hours, at least two; table `clockdrift`). Shown for every such node. **Report only by default**; the alert (**Settings > Alerts**, "A node's clock is far out") fires beyond the set limit (default 600 s), recovers inside half of it and waits 12 hours after a recovery. A repeater of yours that already reports its clock in its status messages is covered by the existing "Clock off" check and is not alerted a second time. Adverts reach us a little late, so small differences are not meaningful.
  * **Transmit power.** Per repeater, from the neighbour signal the dashboard has already polled (`neighbors`, last 48 hours) and the repeater's own spreading factor (from its `radio` setting): the margin is the neighbour's SNR minus the standard LoRa demodulation limit (SF7 -7.5 dB, SF8 -10, SF9 -12.5, SF10 -15, SF11 -17.5, SF12 -20). Lowering by up to 6 dB at a time is suggested only when every active neighbour is more than the headroom (default 10 dB) above the limit, and only with at least two neighbours. **From 2.38 the signal is the recent median** (the lower of the median hourly mean over 7 days, needing the minimum packets over at least 6 hours, and over 24 hours, 5 packets over 3 hours; from the `snr` table), not the best ever heard, and only repeaters and room servers count. The direction your transmitter reaches must be **observed**: for a repeater of yours, the neighbour must have been seen hearing this one, otherwise there is no advice; for a neighbour that is not yours the dashboard only ever hears it, so it assumes the link is as strong both ways and the advice says so in words. The `snr` table is per heard node, not per receiving repeater, so it is a network-wide figure for that node. The advice is clamped to the supported range (`set tx` takes 1 to 22 dBm: it never goes under 1, and a setting outside the range gets no advice). It never suggests raising power, and gives no advice when the spreading factor or a neighbour's reading is unknown. **Advisory, test with `tryset` only after hardware validation.**
* New settings (**Settings > Checks / Alerts / General**, also `/api/config`): `map_publish` (off), `snr_worse_db` (4, 1 to 30), `snr_min_samples` (20, 5 to 1000), `drift_seconds` (600, 60 to 86400), `tx_headroom_db` (10, 3 to 30), alert switches `snr_worse` (on) and `clock_drift` (off). New endpoints: `GET /api/watchtower`, `GET /api/mappublish` and `POST /api/mappublish {"device": "<64 hex>", "confirm": "<token>"}` (administrator only; without `confirm` it only asks and returns `{needs_confirm, name, lat, lon, token, expires}`; `"confirm": true`, as in 2.36, no longer publishes).

### 13.2d Public channel catalogue (dashboard 2.37)

The dashboard can recognise and label public channels from the community catalogue [marcelverdult/meshcore-channels](https://github.com/marcelverdult/meshcore-channels). Its `LICENSE` is the CC0 1.0 Universal text and each file carries `"license": "CC0-1.0"`; the dashboard refuses a file that does not. The catalogue is credited in the Messages tab (no attribution is required).

* **What it holds.** `channels-unique.json`: `{generated_at, license, channels: [{channel, description, key?}]}`, about 3,200 entries, 250 KB. A `#hashtag` channel has no key: the key is derived from its name, by the same code as the name scan and the firmware (SHA-256 of the name, first 16 bytes; hash byte = first byte of SHA-256 of the key). A channel without `#` carries a base64 16-byte `key` (31 entries at the time of checking). Countries come from `channels-by-country.json` (`gb` has 76 channels, `sco` 10, `ie` 11, `ioi` 3); the dashboard reads it too, to put `gb` and `sco` first, then `ie` and `ioi`, then the rest. If that second file cannot be had, the order is alphabetical and a note says so.
* **What it does.** Only public channels. For an unreadable group packet the dashboard looks up catalogue entries with the same one-byte channel hash (several share one byte; that is expected) and tries only those, accepting a channel only when the **MAC also verifies**. A channel is **added, with its catalogue label and source `catalogue`, only after 3 real packets open with its key** (the same threshold as the name scan). Nothing decoded in the meantime is kept. It never guesses a key, never reads a private channel or a room, and infers nothing about rooms from encrypted traffic.
* **Precedence.** Channels you set up yourself (source `operator`) always win, by name (case ignored) and by being tried first. A catalogue channel is never a candidate when you already have one of that name. Channels found by the name scan have source `scan`; they pick up a catalogue label if the name is in the catalogue.
* **Keyed channels (off by default).** Settings > Public channel catalogue > "also use channels whose key the catalogue publishes". Those keys are published openly in the catalogue, so using them is not breaking anything, but the switch is off until you turn it on. A keyed channel added this way keeps no key in the settings file: its key is read from the saved catalogue, and the channel stops being read if you switch the option off.
* **Fetching.** HTTPS with certificate and host name checked, 15 second timeout, 2 MB limit, at most 5,000 entries, JSON checked entry by entry (name `#`? lowercase letters, digits, hyphens, each part at most 29 characters; label 1 to 200 characters; key base64 of exactly 16 bytes). A bad entry is skipped and counted; a file with more than a tenth bad, the wrong licence or the wrong shape is refused as a whole. A redirect is followed only to the same host. Default every 24 hours (1 to 720), first fetch about a minute after start; after a failure it retries hourly. The last good copy is kept in the dashboard database (table `catalogue`) and survives restarts and failures; the error and its time are shown. **Sync now** (administrator) is limited to once every 5 minutes. The address must be `https://`, port 443, a public host name (not an IP address or a local name); the default is `raw.githubusercontent.com`. Changing the address drops the saved copy.
* **Work limits.** At most 32 candidate keys per packet and 3,000 per minute; a packet over budget is skipped and counted ("packets skipped over budget"). The same packet heard by several repeaters is tried once.
* **Messages tab.** Each channel shows name, label, source (`operator`, `scan`, `catalogue`) and status. Hashes heard but not readable are listed as **unknown/encrypted** with counts only (never content). Filters for source and for readable or unknown. A status line shows the last sync, entry counts, any error, and the CC0 credit.
* **Settings** (`config.json`): `catalogue: {enabled: true, url, refresh_hours: 24, keyed: false}`. API: `GET /api/catalogue` (status, no keys), `POST /api/catalogue/sync` (administrator). Nothing here is on `/public/*`: the public viewer carries no messages, channel names, catalogue data or keys.
* **Limits.** The MAC is two bytes, so a very small chance of a false match exists per candidate; three authenticating packets are needed. A catalogue channel you remove from the list can be added again if its traffic is still heard. Channels already stored are not re-read.

### 13.2e Review fixes (dashboard 2.38)

* **A node exists only once its advert is signed.** A new node is recorded, and the "New node heard" alert sent, only after the advert's Ed25519 signature checks out; a forged advert creates nothing. Small-order public keys (for which an all-zero signature can verify) are refused. Checks are limited per known node, per receiving repeater (60 a minute), and in two lanes (known keys 120 a minute, unknown keys 30 a minute), so a flood of made-up keys cannot use up the checks genuine adverts need. A key whose advert failed is checked again after 60 seconds, not 20 minutes. Names and alert titles have control, line-break and direction-override characters removed, so a name can no longer break an alert's header.
* **Clocks.** A timestamp more than 300 s from the dashboard's clock is trusted only when a second sample agrees with it within 120 s: a replayed old advert gives an offset that grows by the time since it was recorded, a really wrong clock gives the same offset each time.
* **Alerts do not stay red.** The "High airtime" state is now kept in the database like the others. An airtime, "Signal worse" or "Clock off" alert whose repeater has no data in the window, or whose alert is switched off, is cleared (silently, no "back to normal" message). Observed-route alerts look at every route, not only the 100 the page shows.
* **Numbers from outside.** Query-string and repeater values are checked as finite and in range: `nan`, `inf` and `1e999` give HTTP 400 (or "no setting" for a repeater's reply), never a 500 or a `NaN` in the JSON. Airtime counters that are not finite are never stored.
* **Who sees what.** Only the administrator gets channel keys (`psk`), web users, the alert address, the backup folder and backup error text. Other roles see `psk_set: true` instead of a key. The public pages carry no boot id, boot time or reboot count.
* **The page.** The Traffic, Diagnostics, Sensors and Repeaters panels fetch again only when what they hold is 45 seconds old (a failed fetch is retried after 10 s), never twice at once; `/api/routes`, `/api/airtime` and `/api/watchtower` are computed at most every 15 seconds however many pages ask. The node analytics picker discards an answer for a node or range you have moved away from and reads its node list again every 5 minutes.
* **Catalogue.** A description with control, direction-override, zero-width or unassigned characters is refused. A redirect must keep the host, port 443 and https and carry no login. The download has a 60-second limit in all, not just per read. Channels the catalogue no longer lists stop being watched. Settings saves and promoted channels cannot lose each other's change, and settings are never seen half-replaced by another thread.
* **Settings** (`config.json`): `traffic_keep_days` default 400 (range 7 to 1000). API: `POST /api/mappublish` as above. Fixed in umcnet_enrol.ed_verify (dash 2.39): the same small-order-key weakness exists in `ed_verify` in `umcnet_enrol.py` (the enrolment code), which is outside this change.

### 13.2f Appearance (dashboard and public page)

* **Two dark themes.** **Overview** (navy and blue, the default) and **Analytics** (graphite, multi-colour). Use the two-option switch in the dashboard header, or **Settings > Appearance**. The public page (`/public`) has the same switch.
* **Remembered per browser.** The choice is kept in this browser (`localStorage`, key `umc-theme`) and applied before the page paints, so there is no flash. If storage is blocked the default is used. Charts and the live-flow canvas take their colours from the active theme and redraw when you switch.
* **Source of the colours.** `docs/umc/theme/tokens.json`; the Android app and T-Deck use the same values. Status colours (green, amber, red) are never used for chart series.
* **Small screens.** At 700 px or narrower the sidebar becomes the wrapped row of tab buttons. Reduced-motion settings are respected.

### 13.3 Wi-Fi motion sensing (optional)

Builds named `*_csi` (Heltec V3 and V4 OLED repeaters to start with) can detect movement in the room from the Wi-Fi signal alone, using the [ESPectre](https://espectre.dev/) library. It is a switch next to everything else the node does: LoRa, MQTT and the web panel keep running.

* `set csi on` / `set csi off` (saved), `get csi` shows the state. It is **off by default**. Sensing starts when the node is joined to Wi-Fi, takes a few seconds to calibrate (keep the room still), and stops by itself if Wi-Fi drops.
* Needs a **2.4 GHz access point** the node stays joined to. Place the node in the room you want to watch; on a mesh Wi-Fi, use the nearest access point. It detects movement, not people, and is weak on someone sitting still.
* The result joins the telemetry: **presence** on channel 20 and a **movement** percentage on channel 21. They go to the broker, the dash Sensors tab and the app Sensors tile like any other sensor (13.2).
* **Licence:** ESPectre is GPLv3 (or commercial), so `*_csi` firmware is GPLv3. Normal builds contain none of it.
* **Experimental:** ESPectre needs Arduino-ESP32 3.3 or later; the other ESP32 builds use 2.0.17. The `*_csi` builds use the pioarduino platform (Arduino 3.3.12). Nodes without Wi-Fi (nRF52, RP2040, STM32 boards) cannot do this.

---

## 14. Bridge

![The Bridge page: type, on or off, which packets, delay, and the ESP-NOW channel and secret](../images/repeater-bridge.png)

A bridge links two LoRa areas through another medium. The Heltec V3 build includes **ESP-NOW** (2.4 GHz, directly between two nearby devices).

| Command | Explanation |
|---|---|
| `set bridge.enabled on\|off` | Start/stop the bridge |
| `set bridge.source logTx\|logRx` | Bridge packets this node transmits (default) or receives |
| `set bridge.delay <ms>` | Delay before a bridged packet enters the mesh (0–10000, default 500) |
| `set bridge.channel <1-14>` | ESP-NOW channel. **Must match your WiFi channel** when connected (see `get wifi.status`). |
| `set bridge.secret <text>` | Shared secret, up to 15 characters, identical on both ends |
| `get bridge.type` | Which bridge this build has |

---

## 15. Power & hardware

| Setting | Command | Explanation |
|---|---|---|
| Power saving | `powersaving on\|off` | Sleep between packets. On UMC builds the WiFi services keep the processor awake, so this has little effect. |
| Battery calibration | `set adc.multiplier <n>` | 0 = board default |
| GPS | `gps on\|off`, `gps advert none\|share\|prefs`, `gps setloc`, `gps sync` | Only with a GPS module fitted |
| Display | `display.mode`, `display.ip`, `display.page`, `display.traffic`, `display.timeout` | See [§5](#5-the-device-display-and-button) |
| Board, boot reason | `board`, `get pwrmgt.bootreason` | Information |
| Power off | `poweroff` | Or long-press the button |

---

## 16. Neighbours, routes, trace and live traffic

![Neighbours: the repeaters this one hears directly, with how recently and how strongly; Discover asks nearby repeaters to announce themselves](../images/repeater-neighbours.png)

| Routes and trace | Live traffic |
|---|---|
| <img src="../images/repeater-routes.png" width="420"> | <img src="../images/repeater-traffic.png" width="420"> |

![The map on the repeater's own page](../images/repeater-map.png)

- **Neighbours** page: repeaters heard directly, with their **name**, how long ago and SNR. Names come from adverts; a neighbour restored after a reboot shows "name not heard yet" until its next advert (names saved before the reboot are kept). **Forget** removes one. **Discover neighbours** asks nearby repeaters to answer.

### Recommended repeater settings (Yorkshire guide)

**Mesh & routing → Actions → Yorkshire mesh recommended settings…** applies the settings from the [MeshCore Yorkshire guide](https://docs.meshcoreyorkshire.uk/repeaters/suggested-repeater-commands/) in one go, after showing you exactly what it will run:

| Setting | Value | Why |
|---|---|---|
| `flood.max` | 20 | Limit how far floods travel |
| `flood.max.advert` | 0 | Stop flooded adverts crossing the mesh |
| `flood.max.unscoped` | 32 | Limit for traffic with no region scope |
| `path.hash.mode` | 2 | 3-byte repeater IDs on a busy mesh |
| `loop.detect` | minimal | Drop packets that loop |
| `flood.advert.interval` | 0 | No flood adverts |
| `advert.interval` | 60 | Zero-hop advert every hour |
| `dutycycle` | 10 | UK/EU 869.4–869.65 MHz legal limit |

It then creates `gb` → `gb-yor`, enables flooding for both, sets `gb-yor` as home and default, and saves. Check with your local mesh group before applying these elsewhere: other regions use different values.

### Routes & trace

The repeater learns a **route table** from every advert it hears. Each advert carries the chain of repeaters it passed through, so the table shows, for every node heard, the route from this repeater back to that node.

- **Routes & trace** page: every node with its type, key, route (hops shown by key prefix and, when known, the repeater's name), hop count, when it was heard and SNR. Type in **Find** to filter by name or key.
- **Trace**: sends a trace packet out along the route and back. Each repeater on the way adds the SNR it received, and the result table shows the signal quality of every hop plus the final hop back to this repeater. No answer within 30 seconds means a hop didn't hear or forward it.
- **Add route / Edit route**: pin your own out-and-back list of repeater key prefixes (2 hex digits each, e.g. `27,da,27`) to use when tracing that node. **Unpin** goes back to the learned route.
- **Trace custom path**: trace any list of repeaters, e.g. `a1,b2,a1`.
- **Forget** removes a node from the table. The table holds the 48 most recently heard nodes (pinned routes are kept) and is saved to flash every 10 minutes, so names and routes survive reboots.

| Command | Explanation |
|---|---|
| `routes` | Summary list of nodes and hop counts |
| `route <name or key>` | Show a node's learned route, SNR, age and pinned route |
| `route find <text>` | Same, searching by name or key prefix |
| `route pin <node> <a1,b2,a1>` | Add/replace the trace route for a node |
| `route unpin <node>` / `route forget <node>` | Remove the pinned route / forget the node |
| `trace route <node>` | Trace out and back along the node's route |
| `trace <a1,b2,a1>` | Trace a custom list of repeaters |
| `get trace` | Result: `waiting`, `timeout` or `done` with the SNR for each hop and the final SNR |
- **Live traffic** page: the last 16 packets (direction, type, flood/direct, hops, RSSI, SNR, size), totals and packets per minute, with RX/TX and type filters and pause. Refreshes every 3 s.
- `get traffic`: total packets and the last 16 packets with age, type, route (F flood / D direct), hops, RSSI and SNR.
- `stats-core`, `stats-radio`, `stats-packets`: JSON statistics. `clear stats` resets them.
- `stats-rf`: the recent spread of the noise floor as one line: how many bursts were measured, the current floor, the lowest low and highest high, and the last eight highs. The OLED has a **NOISE** page that draws the same history.
- `stats-life`: how the device has behaved over its whole life: boots, abnormal restarts (crash, watchdog, brown-out), total uptime, its longest run, and packets carried, with the date it was first seen when the clock was set. Saved every ten minutes, so a power cut loses at most that. `stats-life clear` starts again.
- `safety log [N]`, `safety tail`, `safety state`, `safety clear`: a short log kept across reboots: every boot with the reason for it and how long the run before it lasted, plus watchdog recoveries and Bluetooth being switched on or off. `safety state` shows the reset reason, free and lowest memory, and uptime. After a crash, `safety log` says which kind and how long the repeater had run.
- `radio watchdog [on|off]`: if no noise-floor burst has completed for two minutes while the radio is listening, the receiver has stalled; it is restarted the same way an AGC reset does, and the count and the event are recorded. The command shows how many recoveries there have been. `off` and `on` last until the next reboot.
- `log start|stop|erase` and `log` (USB): a packet log stored on the device.

Packet types: ADVERT (node announcements), CHAN (channel message), MSG (direct message), ACK, PATH, REQ/RESP (requests and responses such as logins and stats), ANON, TRACE, CTRL (control/discovery), MULTI, RAW.

---

## 17. Console

![The Console page: a command and its answer](../images/repeater-console.png)

The **Console** page runs any command, exactly like the USB serial console. ↑ and ↓ recall previous commands.

Other ways to reach the same command line:

- **USB serial**: 115200 baud, commands end with Enter.
- **Telnet**: `telnet <device IP>`, then the admin password.
- **Over the mesh**: log in as admin to the repeater from the MeshCore app or meshcore-open and use its command-line screen.

---

## 18. Firmware updates

![Firmware and maintenance](../images/firmware-update.png)

### 18.0 Through the browser (every board)

**Firmware & maintenance → Update through this browser → Check**, then **Download & install**. Your browser fetches the latest build for this exact board and firmware type from GitHub and sends it to the device, which installs it and reboots, keeping its identity and settings. The device itself needs no internet access, only your browser does.

On the **Heltec V3 client**, Bluetooth leaves too little continuous memory for the device to make a secure download itself. Its own **Check** / **Install** therefore restart it into a short **update mode** with Bluetooth off: it checks (and installs if asked), keeps the result, and restarts back to normal within about a minute. Automatic daily checks don't restart the client unless automatic install is chosen. Updating through the browser avoids the restart altogether.

### 18.1 From the internet (on the device)

**Firmware & maintenance → Update from the internet**

- **Check for updates** compares this build with the latest published build.
- **Install latest** downloads the build for this exact board and firmware type over verified HTTPS, installs it and reboots. Identity and settings are kept.
- **Automatic**: *Off*, *Check daily and show on dashboard* (default), or *Install updates automatically*, with a custom interval in hours.

Commands: `update check`, `update install`, `get update.status`, `set update.auto off|check|install`, `set update.interval <hours>`, `set update.url <https://…/>`, `get build`.

### Automatic rollback

Every update method that goes through the device (internet update, file upload, legacy OTA hotspot) writes the new firmware to the **spare slot** and keeps the old one.

- After an update, the new firmware must run healthily for **60 seconds** before it is confirmed.
- If it crashes, reboots or can't start the radio before then, the device automatically goes back to the **previous firmware**.
- `get ota.state` shows which slot is running, its state (`pending-verify` / `valid`) and what's in the other slot.
- `ota rollback` switches back to the previous firmware on purpose.

Firmware flashed over USB replaces the running slot directly, so rollback only applies to on-device updates.

### 18.2 From a file (in the browser)

Choose the **non-merged** `.bin` for your board and firmware type and press **Upload & install**. The device checks that it is a valid ESP32-S3 app image before writing it. Merged/full-flash files are rejected, and file names that look like the wrong board or type trigger a warning.

### 18.3 USB web flasher

See [§3.1](#31-web-flasher-easiest).

### 18.4 Recovering a board that will not start

A board with a **blank screen**, or stuck on **"Please wait..."**, after an update has usually lost something an app-only update does not put back. Check it from a computer with `esptool` (the board's USB port shows as a COM port or `/dev/ttyACM0`):

| Check | Command | If it fails |
|---|---|---|
| Is there a bootloader and partition table? | `esptool --chip esp32s3 --port COMx read-flash 0x0 0x8002 head.bin`, then look: byte 0 must be `E9`, and the two bytes at `0x8000` must be `AA 50`. All `FF` means the flash was erased. | Do a **full install**: write the merged `.bin` at `0x0` (below). |
| Is the app there? | `esptool --chip esp32s3 --port COMx verify-flash 0x10000 firmware.bin` | Write the app `.bin` at `0x10000`. |

**Full install (erased or unknown board).** Use the **merged** file for your board and role, from the release page or the web flasher's *erase* option:

```
esptool --chip esp32s3 --port COMx -b 921600 write-flash 0x0 firmware-merged.bin
```

- A merged image rewrites the bootloader, partition table, boot selector and app. **It also clears the settings area, so the board gets a new identity and forgets its WiFi and passwords.** Set them again afterwards (`set wifi.ssid`, `set wifi.pwd`, `password`, ...).
- An **app-only** update (the `.bin` without `-merged`, written at `0x10000`) keeps identity and settings, but only works on a board that already has a bootloader.
- Do not erase the whole flash and then write only the app. That leaves nothing that can start, with a blank screen. The Desktop app now refuses an app-only update to a board that looks erased, and says so.
- To enter download mode by hand: hold **BOOT**, tap **RESET**, release **BOOT**. Release BOOT before the final reset, or the board stays in download mode and shows a blank screen.

### 18.5 Legacy OTA hotspot

`start ota` opens a `MeshCore-OTA` hotspot with an upload page at `http://192.168.4.1/update`, as on standard MeshCore.

---

## 19. Backup, restore and factory reset

![Backup & restore: download every setting to a file, or restore one (each command is shown before it runs)](../images/repeater-backup.png)

- **Backup** downloads a JSON file with every readable setting, the region tree and saved WiFi network names. WiFi, MQTT and admin passwords are never included. Tick **Include private key** to be able to restore the same identity.
- **Restore** shows every command before applying it. Regions are listed for you to re-enter on the Regions page.
- **Re-run setup wizard**: `setup start`.
- **Factory reset** erases the identity, all settings, WiFi and regions. On the Firmware page type `ERASE` to confirm, or send `factory reset confirm`.

---

## 20. Using apps and other tools

| Messages | Contacts | Channels |
|---|---|---|
| <img src="../images/app-messages.png" width="280"> | <img src="../images/app-contacts.png" width="280"> | <img src="../images/app-channels.png" width="280"> |

| Radio | Map |
|---|---|
| <img src="../images/app-radio.png" width="420"> | <img src="../images/app-map.png" width="420"> |

| Tool | How it connects to a UMC repeater |
|---|---|
| **Official MeshCore app**, **meshcore-open** | Connect to your own client radio, then log in to the repeater over the mesh with its admin password. Status, settings and command line all work. |
| **config.meshcore.io**, **meshcore-cli** | USB serial |
| **Telnet / PuTTY** | `telnet <IP>` |
| **Web browser** | `http://<IP>/` or `http://umc-<name>.local/` |
| **MQTT maps / analysers** | Via the MQTT settings |
| **Official MeshCore app**, **meshcore-open** over WiFi | Add a TCP / WiFi device with the repeater's IP and port **5000**. See below. |
| **meshcore_py**, **meshcore-cli**, **Home Assistant (meshcore-ha)** | TCP to the repeater's IP, port 5000 |
| Direct app connection over Bluetooth | Use the **Ultimate MeshCore Client** firmware (section 21) |
| **Ultimate MeshCore App (Android)** | Bluetooth or WiFi to a client; the Device tab manages any UMC repeater or client over WiFi. [Install the APK](https://github.com/2E0LXY/ultimate-meshcore/releases/tag/app-latest) |
| **Ultimate MeshCore Desktop (Windows, Linux)** | USB, Bluetooth, WiFi app link, or the network. See [20.1](#201-ultimate-meshcore-desktop-windows-and-linux). |

### Connecting an app over WiFi (port 5000)

1. Make sure the phone/computer is on the same network as the repeater, and **App connection (TCP port 5000)** is on (**Network → Services**, or `set app.tcp on`).
2. In the app, add a **TCP / WiFi** connection: host = the repeater's IP (shown on the display or `get wifi.status`), port = **5000**.
3. The app connects and shows one contact: **“<repeater name> (console)”**.
4. Open that contact and **log in** with the admin password (or the guest password for read-only status).
5. The app's usual repeater screens now work directly over WiFi: **status**, **telemetry**, **neighbours**, **command line** and settings.

Notes:
- A repeater has no chat identity, contacts or channels, so messaging and channels aren't available through it. Use client (companion) firmware for that.
- Up to 3 apps can be connected at once. Changing settings requires the admin login on that connection.
- `get app.status` shows whether it's on and how many apps are connected.

### 20.1 Ultimate MeshCore Desktop (Windows and Linux)

| Connect | Messages |
|---|---|
| <img src="../images/desktop-connect.png" width="420"> | <img src="../images/desktop-messages.png" width="420"> |

A program for your computer that gives you the complete web interface for any radio you can reach, including ones with no WiFi.

**Install**
- **Windows:** download `UltimateMeshCoreDesktop-windows.exe` from the [desktop-latest release](https://github.com/2E0LXY/ultimate-meshcore/releases/tag/desktop-latest) and run it. Windows SmartScreen may ask you to confirm the first time (**More info → Run anyway**).
- **Linux (x86-64):** download `ultimate-meshcore-desktop-linux-x86_64.tar.gz`, extract it and run `./install.sh`. It adds the app to your applications menu. For USB radios your account needs to be in the `dialout` group: `sudo usermod -aG dialout $USER`, then log out and back in.

The app opens in its own window. It uses Microsoft Edge, Google Chrome, Chromium or Brave in app mode if one is installed, otherwise your default browser. Closing the window closes the app.

**Connecting**

| Connection | Works with | What you get |
|---|---|---|
| **USB** | Repeaters, room servers and client radios | The full web interface. Firmware updates install over USB. |
| **On your network** | UMC repeaters and clients on WiFi | The device's own web interface (sign in with its admin password). **Search this network** finds them. |
| **Bluetooth** | Client radios | Messages, contacts, channels, routes, map and settings. Your computer asks for the pairing PIN the first time. |
| **WiFi app link** | Client radios with the TCP app connection on (port 5000) | As Bluetooth |

Recent connections are listed at the top of the connection page. **Connections** (top right of the interface) disconnects and returns to that page. If the radio restarts, the app reconnects by itself.

**Chat, bot and dashboard (client radios)**

The **Chat** button (top right of the interface, or `http://127.0.0.1:47815/omit`) opens a page for the client radio you are connected to. Nothing here needs a terminal.

| Part | What it does |
|---|---|
| **Feed** | One line per message: time, channel, `<name>` in a colour of its own, the text, and in grey how it arrived: `(2h +5.5dB via Hilltop>Ridge)`. Test calls are yellow, a message naming your node is highlighted, direct messages are lilac, old queued messages are dimmed. Click a name to start an `@[name]` mention. |
| **Windows and nicks** | One window per channel and for direct messages, with unread counts, and who was heard in the last three hours with their hops. |
| **Send box** | Pick the channel, type, press Enter (160 characters at most). **Quick lines** and **Reply to test** (fills in the station's name, hops, SNR and repeaters for you to check and send). |
| **Operator / Bot mode** | Operator: you talk, the bot is silent. Bot: it answers test calls and may send beacons. **Pause answers** keeps Bot mode but stops replying. The blue frame means Bot mode. |
| **The bot** | Answers a message that is exactly a test word (`test`, `ping`, `radio check`) on the channels you choose. It waits a few seconds, answers each station at most once every ten minutes and never more than six times an hour, never repeats a line to the same station until it has used them all, skips messages that were queued on the radio before the app started, and ignores names containing `bot`. The **Events** panel says why it stayed quiet. |
| **Beacons** | Off by default (a beacon is a message to everyone). Every 30 minutes at most, in Bot mode; messages naming your node afterwards are counted as replies. |
| **Dashboard** | Messages per hour, test calls, answers, stations heard most, how many hops away, which repeaters carry your traffic, beacon replies. |
| **Repeaters** | Add a repeater the radio has heard, with its admin password, and the app logs in to it every 30 minutes (Operator mode too) and records battery, uptime, noise floor, the trace SNR there and back, and the best neighbour it hears. Readings are kept in the database. The password stays in the app's settings folder and is never sent to the page again. **Poll now** runs it at once. |
| **Settings** | Every limit and every line of text (answers, mentions, beacons, quick lines) is edited in the form and applied when you save. |
| **Storage** | Messages, packets, beacons and events are kept in `omit.sqlite` in the app's settings folder, so they survive restarts and can be queried. |

**Automatic messages are labelled.** Replies and beacons end with `[auto]` and your callsign (set both in Settings), because other stations should know a machine answered. The chat page deliberately does not imitate a person (no slang or typos). Check that automatic transmission suits your licence and the network's rules before you switch Bot mode on.

*The chat page, the bot, the dashboard and repeater polling are new. They are tested with a simulated radio and repeater (85 tests, and the page driven in a real browser), not yet with real traffic.*

**What works where**
- **Ultimate MeshCore Client and repeater firmware** answer the desktop app's bridge requests. You get every page the device's own web interface has, over any connection: settings, WiFi, routes, live traffic, console and backup.
- **Other MeshCore companion radios** get messages, contacts, channels, routes and trace, the map, region scope, radio, messaging and identity settings, and the dashboard. Settings they don't have show *not supported*.
- **Other repeater firmware on USB** gets the console and basic settings.

**Firmware updates over USB**
On **Firmware & maintenance**, **Update through this browser** and **Upload a firmware file** both work over USB. The app writes the new firmware with the same layout as the web flasher, keeping identity and settings. The radio restarts on the new firmware and the app reconnects. Over Bluetooth, connect by USB (or use the device's web page on WiFi) to update.

**Options** (command line): `--port <n>` (local port, default 47815), `--browser` (use your default browser), `--no-window` (server only; open `http://127.0.0.1:47815/` yourself).

---

## 21. Ultimate MeshCore Client

![The client's dashboard](../images/client-dashboard.png)

The **Ultimate MeshCore Client** is the companion (personal radio) version of UMC. It is the standard MeshCore companion firmware, so every MeshCore app works with it, with the UMC web interface, WiFi and updates added on top.

### 21.1 What it does

| Feature | Details |
|---|---|
| **All app links at once** | **Bluetooth** (PIN pairing), **USB** serial, **WiFi TCP port 5000** (up to 3 apps) and the **browser**, all at the same time. |
| **Messenger in the browser** | Channels and direct messages with queued/pending/delivered/failed states, ACK round-trip time, reply return-path hops and SNR, failure diagnosis and automatic rerouting, search, unread counts and history saved in the browser. |
| **Contacts** | List with type, path, advert age and map link. Favourite, remove, reset path, share (zero-hop), export/import `meshcore://` contacts, adverts waiting to be added. |
| **Repeater and room tools** | Log in, **status**, **telemetry**, **remote admin console** (CLI over the mesh), **trace path** with per-hop SNR, **discover path**. |
| **Channels** | Public, hashtag (`#name`), private (random secret) and shared-secret channels. Share, remove, export and import the list. |
| **Settings** | Radio, messaging (extra ACKs, path hash size, location sharing, client repeat), auto-add rules, telemetry permissions, Bluetooth PIN, app connections, WiFi, and everything else in the UMC web UI. |
| **Updates** | Same internet update, file update, USB web flasher and automatic rollback as the repeater. |
| **Display** | Message count, Bluetooth PIN, recent adverts, radio, a **WiFi page** (network, IP, `.local` name, hotspot, connected apps), Bluetooth toggle, advert. |

### 21.2 Installing

1. Open the [web flasher](https://2e0lxy.github.io/ultimate-meshcore/), choose your board and **Ultimate MeshCore Client**, and press **Install**.
2. Choose **Erase** for a brand-new client. Choose **No** to keep an existing client's identity and contacts. Don't install a client over a repeater you want to keep: it is a different identity and role.
3. The device starts the open **`UMC-Setup-XXXX`** hotspot. Run the setup wizard (section 4) to set the radio preset, name, admin password and WiFi.

### 21.3 Connecting apps

| App link | How |
|---|---|
| **Bluetooth** | In the MeshCore app, connect to **MeshCore-<name>** and enter the PIN shown on the display (a new random PIN each boot), or the fixed PIN from **Bluetooth & apps**. |
| **USB** | Plug in and choose serial / USB in the app, **meshcore-cli** or **meshcore_py**. |
| **WiFi** | Add a **TCP / WiFi** device with the client's IP address and port **5000**. Works with the MeshCore app, meshcore-open, meshcore_py, meshcore-cli and Home Assistant. |
| **Browser** | Open `http://umc-<name>.local/` or the IP address and sign in: the **Messages** page opens. |

Every link sees the same contacts, channels and messages. The browser keeps its own copy of received messages, so a phone app collecting its queued messages doesn't hide them from the web page.

### 21.4 Messages

| Channel messages | A direct message |
|---|---|
| <img src="../images/client-messages.png" width="420"> | <img src="../images/client-dm.png" width="420"> |

- The left column lists channels and contacts, newest conversation first, with unread counts. The search box filters by name.
- Type a message and press **Enter** (Shift+Enter adds a new line). The counter shows bytes used. Direct messages allow 160 bytes; channel messages lose a few bytes to your name.
- Direct messages show **queued**, **submitting to radio**, **sent · pending delivery ACK**, **delivered** (with ACK round-trip time), **reply received**, or **failed**. A reply's hop figure is its **return path**; MeshCore's ACK does not report the exact outbound hop count.
- Every attempt records whether it used flood, direct delivery or a stored multi-hop route. **Why?** explains whether the local radio rejected it, the client disconnected before confirmation, or an end-to-end ACK timed out, and includes contact/route freshness.
- A failed direct message offers **Retry same route**, **Auto reroute + resend**, and **Flood + resend**. Automatic recovery first tries a different route previously proven by an ACK whose repeaters have been heard within six hours, then asks the mesh to discover a fresh path, then clears the stale route and floods as a safe fallback. It never invents a path from unrelated nearby repeaters.
- Channel messages show **✓ sent** (channels have no delivery confirmation).
- Received messages show the sender (for channels and room servers), return-path hops and SNR. A received reply is also attached to the newest recent outgoing message as independent delivery evidence.
- **Log in** in a room server conversation to receive its posts. **Contact…** opens the contact's tools.
- **Notifications** asks the browser to alert you while the page is open. Most browsers only allow this on HTTPS pages, so it may be refused on a plain local address.
- History is stored **in this browser** (last 400 messages per conversation). **Clear history** removes it from this browser only.

### 21.5 Contacts

![Contacts, with repeater status](../images/client-contacts.png)

- Filter by type or favourites, and search by name or key.
- **Open** shows the tools for a contact:
  - **Message**: opens the conversation.
  - **Log in…** *(repeaters, rooms, sensors)*: sends the password over the mesh. Blank = guest.
  - **Status**: battery, uptime, noise floor, RSSI/SNR, packet counts, airtime, duplicates and errors. Repeaters usually need a login first.
  - **Telemetry**: battery and sensors the node shares with you.
  - **Trace path**: sends a trace out along the known path and back, showing the SNR each hop heard (1- and 2-byte path hashes).
  - **Discover path**: floods a request and shows the route out and back. The contact's path is updated.
  - **Reset path**: forget the stored route. The next message floods and learns a new one.
  - **Share (zero-hop)**: broadcasts the contact to nodes in direct range.
  - **Export…**: a `meshcore://` link to give someone.
  - **Favourite**: favourites are kept when contacts are full, and can be given telemetry access.
  - **Remove**.
  - **Remote admin console**: after logging in with the admin password, send any repeater command (`ver`, `get radio`, `neighbors` …). Replies arrive over the mesh.
- **Add contact…** imports a `meshcore://` link. **Share my contact…** exports your own.
- With **Manual add only** on (Messaging settings), new adverts appear at the top with an **add** link.

### 21.5a Routes, trace and map

| Routes and trace | Map |
|---|---|
| <img src="../images/client-routes.png" width="420"> | <img src="../images/client-map.png" width="420"> |

- **Routes & trace** lists every contact with the route direct messages take, naming each repeater (ids are the first bytes of their keys). **Set route** fixes a route, e.g. `a1,b2,c3`; **Discover** asks the mesh for the best one; **Reset** floods the next message so a new route is learnt; **Trace** shows the signal each hop heard.
- **Trace any path** at the top traces a hop list you type, out and back (`a1,b2,a1`).
- **Map** shows everyone who shares a location on OpenStreetMap (blue = this radio, orange = repeaters, green = room servers, purple = people). The map is drawn by your browser, so it needs internet access; without it you get a list with map links. The Map page is on repeaters too, using the nodes they have heard.
- **Region** selects an exact Great Britain or island-of-Ireland scope and lists the room servers the radio knows.

### 21.6 Channels

![Channels](../images/client-channels.png)

| Kind | Use it when |
|---|---|
| **Hashtag** `#name` | A public topic. Everyone who adds the same name joins (the key is derived from the lower-case name). |
| **Private** | A group only people you give the secret to can read. Use **Share…** to copy the name and secret. |
| **Join with a shared secret** | Someone shared a private channel with you (32 hex characters or base64). |
| **Public** | The default MeshCore public channel (already added on a new device). |

**Export all…** copies the channel list, including the secrets, so keep it private. **Import list…** adds channels from an export, skipping duplicates.

### 21.6a Region scope (Great Britain and island of Ireland)

![Region scope](../images/client-region.png)

Regional meshes ask clients to **scope** flood traffic so it does not cross the whole country. Set **Region scope for sends** (Messaging settings, or `set scope gb-yor`) and flood messages, channel posts and adverts carry that exact scope; repeaters configured for it pass them on and others drop them.

- Great Britain uses `gb` and the documented `gb-*` examples. The island of Ireland uses the separate `ioi`, `bhd`, `snn`, `dub` and `noc` community codes; do not substitute `gb-nir` or mix the trees.
- Names must match exactly and use 1–29 lowercase letters, digits or hyphens.
- Blank (`set scope`) sends unscoped, reaching the whole mesh.
- The client Region page offers every code documented by [LocalMesh](https://localmesh.co.uk/meshcore-region-configuration/). The repeater preset creates the required broad parent plus the selected local child, allows flooding for both, and sets home.
- Each channel can have its own validated scope (**Channels → Region scope…**). Channels without one use the device scope.
- Hashtag channel keys come from the name exactly as typed, so `#Yorkshire` and `#yorkshire` are different channels. Use the spelling your group uses.

### 21.7 Client settings

| Messaging settings | Bluetooth and apps |
|---|---|
| <img src="../images/client-messaging-settings.png" width="420"> | <img src="../images/client-apps.png" width="420"> |

| Page | Settings |
|---|---|
| **Radio** | Preset / frequency / bandwidth / SF / CR (applied immediately), TX power, RX boosted gain, airtime factor, RX delay. |
| **Messaging settings** | Extra ACKs, path hash size, **region scope for sends**, location in adverts, client repeat (433.000 / 869.495 / 918.000 MHz only), manual add, auto-add per type, overwrite oldest, auto-add hop limit, telemetry permissions (nobody / favourites / everyone), storage use. |
| **Bluetooth & apps** | Bluetooth on/off, fixed PIN or random PIN each boot, PIN in use, WiFi app connection (TCP), connected apps. |
| **Identity & access** | Name, location, public key, web/telnet admin password. |
| **Network, Live traffic, Console, Firmware, Backup** | As for the repeater (sections 12, 16–19). |

### 21.8 T-Deck and T-Deck Plus: touch screen and maps

<img src="../images/tdeck-splash.png" width="420" alt="T-Deck start screen">

The `umc_lilygo_tdeck_client` build adds a touch interface on the T-Deck's 320x240 screen, using the keyboard, trackball and touch panel. It is the same client firmware, so Bluetooth, USB, WiFi apps, the web interface and updates all work as on any other board.

**Pages (the launcher)**

Home is the launcher: tap a tile to open that page. Every other page has a **back arrow** and the page's name at the top left; tap it to return to the launcher. The trackball still steps between pages. A count on the Messages tile, and a dot beside the back arrow, show unread messages.

Tap the three bars at the top right to open the page list, then tap a page; tap anywhere else to close it. A dot on the button means unread messages, and the **Messages** row shows how many. The trackball steps between pages too. Each conversation (a channel, or one person) shows only its own messages.

| Tab | What you get |
|---|---|
| **Home** | The launcher: tap a tile for Messages, Who, Map, GPS, Radio, Setup or Info. A count on the Messages tile shows unread messages. The bar across the top has this node's name, signal bars (from the strongest packet heard in the last ten minutes), a location pin (green with a GPS fix, grey otherwise), the battery, and the clock. |
| **Messages** | The conversation log. **To:** at the top picks the channel or contact (tap **change** to cycle). Type on the keyboard and press **Enter** (or tap **Send**). Drag the list to scroll back. Tap a message for explicit pending/delivered/failed state and route/return-hop details. Tap a timed-out direct message again to clear its stale path and resend by flood so a successful ACK can teach the radio a fresh route. Emoji show in colour; the **☺** button beside **Quick** opens an emoji picker (tap to add, **<** **>** for more pages), and Backspace removes a whole emoji. |
| **People** | Contacts with type, path and how long ago they were heard. Tap one, then **Message**, **Show map**, **Share** (zero-hop) or **Reset path**. |
| **Repeater page** | Tap a **repeater** in People to open it (other contacts still open as before; **Details** has the rest). **Status**: **Log in** with the admin password (a new repeater uses `password`), then its battery, uptime, noise floor, last RSSI/SNR, queue, errors, packets heard and sent (flood and direct), duplicates and airtime. **Path**: the route messages take (hop ids, with names where the repeater is in your contacts), **Trace** (out along the route and back; every hop's SNR; needs a known route of 1 or 2 byte ids), **Set route** (type ids like `a1,b2,c3`) and **Reset** (flood next time). **Admin**: run any repeater command. Eight quick buttons, **Command** to type one (or just start typing), and **List** with the usual ones: get/set name, radio, tx, repeat, lat/lon, advert intervals, flood.max, path.hash.mode, loop.detect, dutycycle, stats, passwords, clock sync, reboot and start ota. Reboot and start ota ask twice. Replies come back as text in the box above the buttons. |
| **Map** | Offline map with your position and every contact that shares a location. Drag to pan, **+**/**−** to zoom, **me** to recentre. Without map tiles it plots contacts by range and bearing with distance rings, and the Info tab's **Maps** line says what it found on the card. |
| **GPS** | Fix state, satellites used and seen, best signal, position, altitude, which receiver answered, and whether GPS is powered — beside a **sky view**: the circle edge is the horizon, the middle is straight up, north at the top. Filled dots are satellites being received, coloured by signal strength (green strong, amber fair, blue weak); hollow dots are known about but not heard. Buttons turn GPS on/off and store the current fix as this node's location. |
| **GPS** | Fix state, satellites used and seen, best signal, position, altitude, which receiver answered and whether GPS is powered — beside a **sky view**: the circle edge is the horizon, the middle is straight up, north at the top. Filled dots are satellites being received, coloured by signal (green strong, amber fair, blue weak); hollow dots are known about but not received. Buttons turn GPS on/off and store the fix as this node's location. |
| **Radio** | Frequency, spreading factor, bandwidth, coding rate and power; airtime for 32, 100 and 200 byte packets at the live settings; **NOW**, **FLOOR**, **PEAK** and **MARGIN** meters; a live four-minute trace, one column per noise-floor burst, drawn from the lowest to the highest reading with the mean as a white tick and a scale that follows the data (heard packets are dots, our transmissions red ticks); channel-busy percentage and packet counters. **MARGIN** is the last received packet's RSSI above the noise floor. |
| **Setup** | Sets the radio up without a computer, in sections: **Device** (name, restart, factory reset), **Radio** (nine bands to pick from — EU/UK 869 narrow/medium/long, EU 433, Switzerland, Czech, Portugal, USA/Canada, Australia/NZ — and TX power from 2 to 22 dBm), **WiFi** (scan for networks and pick one, or type the name, then the password, then Connect), **Bluetooth** (on/off and the pairing PIN), **Region** scope, **GPS**, and **Firmware** (version and update check). Move with the trackball or tap a row; **Enter** or a tap opens it. The band in use and the chosen region are marked *in use*. Text rows open a typing line — **Enter** saves, **Esc** cancels, Backspace deletes. Trackball left, the title bar, or **< Back** returns to the section list. |
| **Info** | Node name, WiFi and web address, Bluetooth PIN, radio settings, GPS fix and which receiver was found (u-blox 38400 or L76K 9600), map card status, contacts, memory, how long it has been running and why it last restarted, and buttons for **Advert**, **Flood advert**, **Bluetooth on/off** and **Reboot**. |

**GPS** — the T-Deck Plus has shipped with two different receivers (u-blox at 38400 baud and L76K at 9600). The firmware tries each speed at boot and uses whichever answers, so both work without a setting. Turn the receiver on with `gps on` (or Power & hardware in the web UI); **Info** shows the position once it has a fix.

**Offline maps on the SD card**

1. Format a micro-SD card as FAT32.
2. Build the tiles for the area you want. The easy way is the **[map builder](https://2e0lxy.github.io/ultimate-meshcore/maps.html)** in your browser: search for your area, draw a box round it, choose the zoom levels and press **Build**. It gives one zip that you unzip onto the **top level** of the card, so that the card has `maps/<zoom>/<x>/<y>.bin` (step by step, with pictures: [MAPS.md](MAPS.md)).

   ![The map builder](../images/map-builder.png)

   Or on a computer with Python:

   ```bash
   pip install pillow
   python scripts/umc_make_map_tiles.py --bbox 53.5,-2.0,54.0,-1.2 --zoom 10-13 --out E:/maps
   ```

   `--bbox` is `lat1,lon1,lat2,lon2`. Each zoom level roughly quadruples the number of tiles, so start small: a county at zoom 10–13 is a few hundred tiles (tens of MB). Tiles are stored as `/maps/<zoom>/<x>/<y>.bin` (raw RGB565), which the radio can draw without decoding images.
3. Put the card back and open the **Map** tab. **Info → Maps** shows exactly what was found:

   | Maps line | What it means |
   |---|---|
   | `SD maps, zoom 10-13` | Tiles found and in use |
   | `no SD card` | The card wasn't readable — reseat it, or try another card |
   | `card has no /maps folder` | The folder must be named `maps`, at the top of the card |
   | `/maps: 12 files, 0 folders - need /maps/<zoom>/<x>/<y>.bin` | Something is in `/maps`, but not the folder-per-zoom layout. Image files (`.png`, `.jpg`) are not read: the tool converts them to raw `.bin` tiles the radio can draw straight to the screen. |

Without a card (or outside the tiles you copied) the Map tab still works: it plots every contact by **distance and bearing** from your position, with range rings, which is often all you need in the field.

Tile servers have usage policies — OpenStreetMap's are fine for a small personal area but not for bulk downloads. The script waits between requests and refuses very large jobs. Map data © OpenStreetMap contributors.

**Touch not lining up?** Panels differ between batches. `set touch.map 0`…`7` in the console (or over USB) rotates and mirrors the touch mapping until taps land where you expect.

### 21.9 Memory on the Heltec V3

**Bluetooth on a repeater** (Heltec V4 builds). Off until you turn it on with `set ble on` (web console, telnet or serial) **and reboot**: Bluetooth is only created at start-up, before WiFi starts, and while it is off nothing is allocated. While it is on, WiFi is forced to modem sleep (the chip requires this; a repeater set to `powersave none` would otherwise crash). The device then advertises as **MeshCore-UMC-<name>**; pair with the **last six digits of the device PIN** (the PIN shown in setup). Pairing authenticates it, so a connected app has admin rights. It speaks the repeater subset of the companion protocol: device info, statistics, time, name, radio, advert, and the repeater command line. After `ble.idle` minutes (default as set by `set ble.idle`) with nobody connected it switches itself off to free the memory; turn `set ble` off and on again to bring it back. `get ble.status` says which state it is in. If starting Bluetooth ever crashes the board, the next boot skips it (`get ble.status` says so) instead of looping; turn `set ble` off and on again, and reboot, to retry. *Not yet tested with the apps.*

The V3 has no PSRAM, so the client uses the lightweight **NimBLE** Bluetooth stack, which leaves room for WiFi and the web interface. During an **internet firmware update** check or download, Bluetooth pauses for a few seconds to free memory, then comes back on its own. A phone app connected over Bluetooth reconnects afterwards. The V3 client stores up to 350 contacts, 40 channels and 64 messages waiting for an app.

---

## 22. Security

- **Change the admin password** from `password`. The web page and telnet refuse to sign you in until you do.
- The first-time **setup hotspot is open**. Anyone in range can configure a device that is in setup mode, so finish setup promptly.
- The rescue hotspot is protected by the device PIN or `ap.password`.
- The web page and telnet use **plain HTTP/telnet on your local network**. Don't forward them to the internet.
- The **UMC Net dashboard** gives each person their own login. An owner controls only their own repeaters; the administrator manages logins on the **Users** tab.

![The dashboard's Users tab: one login per person, with the repeaters each controls](../images/umcnet-users.png)
- Sign-in locks for 1 minute after 5 wrong passwords.
- Keep the **private key** secret. Backups only include it if you tick the box.
- Internet updates are downloaded only over HTTPS, verified against trusted certificate authorities.

---

## 23. Troubleshooting

| Problem | Fix |
|---|---|
| **Web page shows “Device not reachable”** | The device rebooted or moved from the hotspot to your home WiFi. Put your phone/computer on the same network and open the address shown on the display. |
| **Can't find the setup hotspot** | Setup is already done. Use the home-network address, or run `setup start` over USB. |
| **`.local` name doesn't open** | Some Android phones and older Windows don't support mDNS. Use the IP address from the display or `get wifi.status`. |
| **Sign-in refused: default password** | Set a new admin password over USB: `password <new>`. |
| **Repeater hears nothing** | Check the antenna. Try `set agc.reset.interval 4`. Confirm the radio preset matches your mesh. |
| **Blank screen, or stuck on “Please wait...” after an update** | The flash may have been erased. Follow [§18.4](#184-recovering-a-board-that-will-not-start). |
| **Clock wrong after power cut** | Normal on the V3 (no clock battery). It fixes itself on WiFi, or press **Set clock from this browser**. |
| **Region traffic not matching others** | Names are case-sensitive: check spelling and capitals with neighbouring repeater owners. |
| **“Location only allowed from secure origins”** | Browsers block GPS on plain HTTP pages. Use **Set location from map…** and paste coordinates. |
| **Update check says “HTTP 404” / “can't reach update server”** | The device needs internet access. Check `get update.url`. |
| **ESP-NOW bridge not linking** | Both ends need the same channel and secret, and the channel must match the WiFi channel. |
| **USB flasher can't see the device** | Use Chrome/Edge, a data cable, install the CP210x driver, and enter boot mode (hold PRG, tap RST). |
| **Client: the app won't pair over Bluetooth** | Use the PIN on the display (it changes every boot unless a fixed PIN is set). Remove old pairings for the device from the phone's Bluetooth settings and try again. |
| **Client: messages show the wrong time at others** | The client clock is set by the apps and the web page. Open the web page once, or connect an app, after a power cut. |
| **Client: “No response over the mesh”** | The node is out of range or needs a login first. Try **Discover path**, or log in, then retry. |
| **Client: Bluetooth dropped during an update check** | Normal on the V3: Bluetooth pauses while the device talks to the update server, then restarts. |

---

## 24. Command reference A–Z

Replies start with `>` for values, `OK` for success, or `Err`/`Error` for problems. *R* = repeater/room server. *C* = Ultimate MeshCore Client.

| Command | Description |
|---|---|
| `advert` | Send a flood advert now |
| `advert.zerohop` | Send a zero-hop advert now *(R)* |
| `advert` / `advert.flood` | Zero-hop / flood advert *(C)* |
| `get/set advert.loc none\|share` | Share location in adverts *(C)* |
| `get/set af <0-9>` | Airtime factor *(C)* |
| `get app.links` | Bluetooth, TCP and browser connections (JSON) *(C)* |
| `get/set autoadd.chat\|repeater\|room\|sensor\|overwrite on\|off` | Auto-add rules *(C)* |
| `get/set autoadd.maxhops <0-64>` | Auto-add hop limit *(C)* |
| `board` | Board name |
| `clear stats` | Reset statistics |
| `clkreboot` | Reset clock and reboot |
| `clock` | Show UTC time |
| `clock sync` | Set clock from the remote admin's app (over the mesh) |
| `discover.neighbors` | Ask nearby repeaters to respond *(R)* |
| `erase` | Format the file system (USB only) |
| `factory reset confirm` | Erase identity and all settings, then reboot |
| `get acl` | Print access list (USB) *(R)* |
| `get/set adc.multiplier <n>` | Battery reading calibration |
| `get/set advert.interval <min>` | Zero-hop advert interval (0, 60–240) *(R)* |
| `get/set agc.reset.interval <s>` | AGC reset (0 = off, multiples of 4) |
| `get/set allow.read.only on\|off` | Room server read-only logins |
| `get/set ap.mode auto\|on\|off` | Hotspot mode |
| `get/set ap.password <pw>\|pin` | Rescue/always-on hotspot password |
| `get/set ap.rescue <s>` | Seconds offline before the rescue hotspot starts (15–3600) |
| `get ap.status` | Hotspot state and clients |
| `get/set ble on\|off` | Bluetooth on/off *(C)* |
| `get ble.activepin` | Bluetooth PIN in use *(C)* |
| `get/set ble.pin <6 digits\|0>` | Fixed pairing PIN, 0 = random each boot *(C)* |
| `get/set bridge.channel <1-14>` | ESP-NOW channel |
| `get/set bridge.delay <ms>` | Bridge delay |
| `get/set bridge.enabled on\|off` | Bridge on/off |
| `get/set bridge.source logTx\|logRx` | Which packets to bridge |
| `get/set bridge.secret <text>` | ESP-NOW secret |
| `get bridge.type` | Bridge type in this build |
| `get build` | UMC version, build target and commit |
| `get contacts.count` | Contacts, channels and queued messages (JSON) *(C)* |
| `get/set contacts.manual on\|off` | Manual add only *(C)* |
| `get/set cad on\|off` | Channel activity detection |
| `get/set direct.txdelay <0-2>` | Direct retransmit delay factor *(R)* |
| `get/set display.ip <s>` | Flashing network screen time |
| `get/set display.mode cycle\|status\|off` | Display mode |
| `get/set display.page <s>` | Time per settings screen |
| `get/set display.timeout <s>` | Blank after (0 = never) |
| `get/set display.traffic <s>` | Live traffic screen time |
| `get/set dutycycle <%>` | Transmit duty cycle limit |
| `get/set flood.advert.interval <h>` | Flood advert interval (0, 3–168) *(R)* |
| `get/set flood.max <n>` | Max flood hops *(R)* |
| `get/set flood.max.advert <n>` / `advert.hops.max` | Max hops for flooded adverts *(R)* |
| `get/set group.hops.max <n>` | Max hops for channel messages *(R)* |
| `get/set flood.max.unscoped <n>` | Max hops for unscoped floods *(R)* |
| `get/set freq <MHz>` | Frequency only (prefer `set radio`) |
| `get/set guest.password <pw>` | Guest password *(R)* |
| `gps [on\|off\|sync\|setloc]`, `gps advert none\|share\|prefs` | GPS control |
| `get/set http on\|off` | Web interface |
| `get/set http.timeout <min>` | Web session timeout |
| `get/set int.thresh <n>` | Interference threshold |
| `get/set lat <deg>`, `lon <deg>` | Location |
| `log`, `log start\|stop\|erase` | Packet log |
| `get/set loop.detect off\|minimal\|moderate\|strict` | Loop detection *(R)* |
| `memory` | Heap / PSRAM usage (JSON) |
| `get/set mqtt.custom on\|off`, `.host`, `.port`, `.transport tcp\|wss`, `.username`, `.password` | Custom MQTT broker |
| `get/set mqtt.custom.bridge on\|off`, `get/set mqtt.custom.rate <1-120>` | Pass other repeaters' packets on the broker to the mesh (UMC Net) |
| `get/set mqtt.eastmesh-au\|meshmapper\|waev\|letsmesh-eu\|letsmesh-us on\|off` | Preset MQTT brokers |
| `get/set mqtt.email <addr>`, `mqtt.owner <hex>` | MQTT identity |
| `get/set mqtt.iata <code>` | MQTT location code (`UNSET` = idle) |
| `get/set mqtt.packets\|raw\|tx\|status on\|off` | What MQTT publishes |
| `get mqtt.status`, `mqtt.client_version` | MQTT state |
| `get/set multi.acks 0\|1` | Extra ACKs |
| `get/set name <name>` | Node name |
| `neighbor.remove <prefix>` | Forget a neighbour *(R)* |
| `neighbors` | List neighbours *(R)* |
| `get/set net.hostname <name>` | Network hostname (blank = automatic) |
| `get/set net.ip dhcp\|<ip> <mask> <gw> [dns]` | IP configuration |
| `get/set net.mdns on\|off` | `.local` name |
| `get net.status` | Network summary (JSON) |
| `get/set ntp.server1\|2\|3 <host>` | Time servers |
| `get/set owner.info <text>` | Owner information *(R)* |
| `password <new>` | Change admin password |
| `get/set path.hash.mode 0\|1\|2` | Path hash size (repeater adverts / client sends) |
| `get/set pin <8 digits>` | Device PIN (rescue hotspot password) |
| `poweroff` / `shutdown` | Power off |
| `powersaving [on\|off]` | Sleep between packets *(R)* |
| `get/set prv.key <hex>` | Private key |
| `get public.key` | Public key |
| `get pwrmgt.bootmv\|bootreason\|source\|support` | Power management info |
| `get/set radio <MHz>,<kHz>,<SF>,<CR>` | Radio parameters (applied immediately) |
| `get/set radio.rxgain on\|off` | RX boosted gain |
| `reboot` | Restart |
| `route <node>`, `route find\|pin\|unpin\|forget …` | Learned and pinned routes |
| `routes` | Route table summary |
| `region` | Show region tree |
| `region allowf\|denyf <name>` | Allow/deny flooding for a region |
| `region def <tokens>` | Define a region hierarchy in one line |
| `region default [name]` | Default scope region |
| `region home [name]` | Home region |
| `region list allowed\|denied` | List regions (USB) |
| `region load` | Interactive bulk load (USB) |
| `region preset <code>` | Add a LocalMesh GB or Ireland parent/local preset and set home |
| `region put <name> [parent]` | Create a region |
| `region remove <name>` | Remove a region (no sub-regions) |
| `region save` | Save region changes |
| `get/set repeat on\|off` | Repeat packets (client: only on allowed frequencies) |
| `get role` | Firmware role |
| `get/set scope <region>` | Region scope added to flood sends, blank = none *(C)* |
| `get/set touch.map <0-7>` | T-Deck touch orientation *(C)* |
| `get/set theme overview\|analytics` | App look on colour screens, and the web panel's default is per browser *(C)*. `set theme <0-15>` still picks the chat colours; `get chat.theme` reads them |
| `get/set rxdelay <0-20>` | RX delay base |
| `sensor list\|get\|set` | Sensors (if fitted) |
| `get setup`, `setup start`, `setup done` | Setup mode |
| `setperm <pubkey> [0-3]` | Access permissions *(R)* |
| `start ota` | Legacy OTA hotspot |
| `stats-core`, `stats-radio`, `stats-packets` | Statistics (JSON) |
| `stats-rf` | Recent noise-floor spread (one line) |
| `stats-life` / `stats-life clear` | Lifetime boots, abnormal restarts, uptime and packets |
| `safety log [N]` / `tail` / `state` / `clear` | Events kept across reboots; reset reason and memory |
| `radio watchdog [on\|off]` | Receiver watchdog status and recoveries |
| `set ble on\|off` / `get ble.status` / `set ble.idle <min>` | Bluetooth on repeaters (Heltec V4 builds) |
| `get/set telemetry.base\|loc\|env deny\|contacts\|all` | Who may request telemetry *(C)* |
| `get/set telnet on\|off` | Telnet command line |
| `get/set app.tcp on\|off`, `get app.status` | MeshCore app connection on TCP port 5000 |
| `tempradio <MHz>,<kHz>,<SF>,<CR>,<min>` | Temporary radio settings |
| `tryset <secs> <key> <value>`, `tryset keep\|revert\|status\|keys` | Timed, unsaved trial of one safe setting |
| `get mqtt.advert`, `set mqtt.advert.verify on\|off` | Advert check before MQTT publish; `mqtt.advert_drop` count |
| `time <epoch>` | Set clock |
| `trace <a1,b2,…>`, `trace route <node>`, `get trace` | Trace a path and read the per-hop SNR |
| `get/set timezone <POSIX TZ>` | Display time zone |
| `get traffic` | Recent packets |
| `get/set tx <dBm>` | TX power |
| `get/set txdelay <0-2>` | Flood retransmit delay factor *(R)* |
| `get umc.version` | Ultimate MeshCore version |
| `update check`, `update install`, `get update.status` | Internet firmware update |
| `get ota.state`, `ota rollback` | Firmware slots and manual rollback |
| `get/set update.auto off\|check\|install`, `update.interval <h>`, `update.url <https>` | Update settings |
| `ver` | MeshCore base version (used by apps) |
| `get/set web on\|off`, `web.stats on\|off`, `get web.status` | Classic HTTPS panel |
| `get/set wifi.enabled on\|off` | WiFi radio |
| `get wifi.networks` | Saved network names |
| `get/set wifi.powersaving none\|min\|max` | WiFi power saving |
| `set wifi.pwd[2\|3] <pw>` / `get wifi.pwd[2\|3]` | WiFi passwords (get shows only “set”) |
| `wifi clear <1-3>` | Forget a saved network |
| `wifi reconnect` | Rejoin WiFi |
| `wifi scan`, `get wifi.scan` | Scan networks |
| `get/set wifi.ssid[2\|3] <name>` | WiFi network names |
| `get wifi.status` | WiFi connection details |

---

## 25. Glossary A–Z

- **ACK** — acknowledgement that a message arrived.
- **Admin password** — password for full control of a repeater: web, telnet and remote admin.
- **Advert** — a packet announcing a node's name, key and optional location. *Zero-hop* adverts reach direct neighbours; *flood* adverts cross the mesh.
- **AGC** — automatic gain control in the radio receiver.
- **AP / hotspot** — the WiFi network the device itself creates.
- **Bandwidth (BW)** — width of the radio channel. Narrower goes further but is slower.
- **Bridge** — joins two LoRa areas through another link (ESP-NOW, RS-232, MQTT).
- **CAD** — channel activity detection: listening for LoRa before transmitting.
- **Coding rate (CR)** — error-correction overhead (4/5 … 4/8). Nodes with different CRs can still talk.
- **Companion / client** — a personal radio used with a phone or desktop app. UMC's is the **Ultimate MeshCore Client**.
- **Hashtag channel** — a channel whose key comes from its `#name`, so anyone typing the same name joins.
- **NimBLE** — a lightweight Bluetooth stack used by the client to save memory.
- **Direct routing** — a packet follows a known path instead of flooding.
- **Duty cycle** — share of time spent transmitting. Legally limited in some bands.
- **ESP-NOW** — Espressif's direct 2.4 GHz link between ESP32 devices.
- **Flood** — a packet repeated by every repeater until its hop limit.
- **Guest** — limited login that can view basic information.
- **Hop** — one repeater relaying a packet.
- **IATA code** — three-letter airport code used as an MQTT location tag.
- **Identity / public key / private key** — cryptographic keys that identify a node. The private key must stay secret.
- **LoRa** — the long-range, low-power radio technology MeshCore uses.
- **mDNS / .local** — finding a device by name (`umc-<name>.local`) on a local network.
- **MeshCore** — the open-source mesh networking firmware and protocol UMC is built on.
- **MQTT** — a lightweight messaging protocol used to upload mesh data to maps and analysers.
- **Neighbour** — a repeater heard directly, without hops.
- **Noise floor** — background radio noise level (lower is better, e.g. −105 dBm).
- **OTA** — over-the-air firmware update.
- **PIN** — 8-digit device code used as the rescue hotspot password. The client's Bluetooth pairing PIN is separate (6 digits).
- **Preset** — a named set of radio parameters shared by a regional mesh.
- **Region** — a named area used to scope flood traffic. Names are case-sensitive.
- **Repeater** — a node that relays packets to extend coverage.
- **Rescue hotspot** — hotspot that appears when the device can't reach any saved WiFi.
- **Room server** — a node hosting a shared message board.
- **RSSI** — received signal strength (dBm, closer to 0 is stronger).
- **SNR** — signal-to-noise ratio (dB, higher is better. LoRa works below 0).
- **Spreading factor (SF)** — how much each symbol is spread (5–12). Higher goes further but is slower.
- **Telnet** — plain-text remote command line.
- **TX power** — transmit power in dBm.
- **UMC** — Ultimate MeshCore.
- **UTC** — Coordinated Universal Time. The mesh clock always uses UTC.
- **Zero-hop** — reaches direct neighbours only; not repeated.

---

## UMC Net: network dashboard, remote control and approvals

![The UMC Net dashboard](../images/umcnet-overview.png)

UMC Net links repeaters over the internet through a broker you run (Mosquitto behind Caddy). Three parts:

1. **On the repeater** (MQTT page): the custom broker settings, *UMC Net bridge* (hands packets other repeaters heard to the local mesh, off by default, rate limited) and *Remote control* (obeys signed commands from your dashboard, off by default, needs a control key).
2. **The server dashboard** at `https://net.<your domain>/`: the broker's statistics, every repeater, who is connected, a **Network** map with links coloured by hops (green direct, blue one hop, purple two, amber three, orange four or more), live packets with senders, diagnostics, accounts and a **Control** tab.
3. **Accounts and approval**: each repeater has its own broker account. A new account is *pending* until you approve it by pasting the repeater's full device id; it can listen but cannot publish or be controlled until then.

**Join with one switch (firmware 0.1.27).** In the repeater's MQTT page switch **UMC Net** on (or `set mqtt.umcnet on`). Open the dashboard's **Accounts** tab, check the request (name, device id), and press **Approve**. The repeater is given its own account, remote control and the bridge, encrypted so only it can read them, and connects within a minute; nothing is typed. **Decline** ignores it until you press **Forget**; **Remove** takes an approved repeater off the network. See [ENROL.md](ENROL.md).

<img src="../images/umcnet-enrol.png" width="560" alt="A repeater asking to join"> <img src="../images/repeater-umcnet-join.png" width="300" alt="The UMC Net switch on the repeater">

**Join with one line.** On the dashboard's Accounts tab add the repeater (or press *Join code* on its row) and copy the line it shows. Paste it into the repeater's Console, or into *Join code* on its MQTT page. It sets the broker, account, area, raw packets, bridge and remote-control key in one go. `get mqtt.umcnet` shows the state; `set mqtt.umcnet off` / `on` switches the link. `set mqtt.umcnet rejoin` forgets the account and asks to join again, which the repeater also does by itself after the broker refuses it three times (account removed, or password changed). A code carries the repeater's password: keep it private, and a new code (which gives the account a new password) replaces an old one.

**Put a repeater under control (the long way).** On the dashboard open Control, pick the repeater, press *Control setup* and paste the commands it shows into the repeater's Console page (broker address, its account, and the control key). Its settings appear automatically; press *Refresh settings* only when you need an immediate reread.

**Remote administration.** Settings are preloaded automatically, with *Refresh settings* available when a new copy is needed. The signed administrator can use the complete device CLI, including WiFi, broker and firmware commands. The Firmware panel checks for and installs the correct latest build, shows the active OTA slots and can roll back. Commands that change the device ask for confirmation; secret commands and replies are redacted from the server audit log. Commands remain signed, recent, in order and limited to 60 a minute, and a wrong signature gets no reply.

The public viewer at `https://net.<domain>/public/` is read-only. It shows operational repeater, network and traffic details without a login, but it has no write API and excludes accounts, addresses, keys, private settings, logs and administrator state.

**The map on a repeater's own page** draws a line from the device to every node it knows, coloured the same way, with a legend.

The full installation and operating guide is in [`server/umcnet/README.md`](../../server/umcnet/README.md).

### Messages

The **Messages** tab shows every group message your repeaters hear, live (it refreshes every few seconds and counts new ones on the tab while you are elsewhere): the channel, the region it was sent into, the sender, the text and which of your repeaters heard it and how many hops away. Narrow it by channel, region, heard or sent, or search. To send, pick a channel and (if you like) a region, type up to 130 characters and press **Send**; **Reply** on a message fills in its channel, region and `@[sender]`. Your repeaters transmit it through their bridge. The dashboard can read only the channels listed under **Settings → Messaging** (a `#hashtag` channel needs only its name, any other its key), and names a region only if it is in the list there. Room servers' messages are encrypted for their members and cannot be shown.

![Messages](../images/umcnet-messages.png)

![Channels and regions the Messages tab uses](../images/umcnet-settings-messaging.png)

### The map

Your repeaters that are connected and online are green dots with a yellow edge; one that is not on the network is not drawn. Other nodes appear if heard in the time you choose (an hour to 30 days). Click any dot for its details; for your repeaters that is the board, firmware, uptime, battery, noise floor, airtime, packet mix, bridge traffic, the main settings and who it hears. A station that was reflashed or replaced is shown once, under its newest key.

![The map with a repeater's details](../images/umcnet-network.png)

### Data flow

The overview's data-flow picture shows both directions for each repeater: **in**, packets it hears by radio and publishes (green), and **out**, packets the broker hands back for its radio to transmit for the bridge (amber), read once a minute. If one repeater shows packets in and another shows packets out, the bridge is carrying traffic between them.

<img src="../images/umcnet-flow.png" width="640" alt="Data flow in both directions">

### Control and neighbours

The Control tab reads the repeater's settings, firmware state and neighbours (with names from any repeater's adverts) as soon as you open it, and the neighbours again every minute.

![Control](../images/umcnet-control.png)

<img src="../images/umcnet-neighbours.png" width="700" alt="Neighbours with names">

### Logins for each person

The administrator adds people on the **Users** tab: a login name, a password (12 or more characters with a capital letter and a number), a role and the repeaters they control. An **owner** sees the whole network and every message, but controls, updates and restarts only their own repeaters, and sends messages under their own name; a **viewer** only looks. Each person changes their own password on their Settings tab. Removing a login stops it at once.

![Users](../images/umcnet-users.png)

![What an owner sees: only their own repeater on Control](../images/umcnet-owner.png)

