# Gate attendance readers: IT setup and device pairing

M58 (GitHub issue #3, owner decision 2026-12-21). Each gate reader in the ERP is bound to one physical device.
A reader screen that is not paired cannot record attendance, and a paired reader accepts scans only from its own device.
There is no factory yet. This guide lists what IT collects and does when the real devices arrive.

## How attendance works (one paragraph for IT)

1. The employee opens **My Business Card** on their phone and taps **Verify my location**. The phone sends one fresh GPS
   fix, and the ERP checks that it is inside the site's geofence. If the site has a network set, the fix must also come
   from that network.
2. The employee shows the card QR to the gate reader within 2 minutes.
3. The reader is a browser page, `/dashboard/hr/attendance-reader`, on the gate device. A USB/HID 2D scanner types the
   QR URL followed by Enter; the device camera also works. The page sends the URL and the device's pairing key to the
   ERP, and the ERP records an entry or an exit, depending on the reader's direction.

## What to collect before installing a reader

Collect one row per reader. HR enters the site and reader values in **HR → Gate attendance → Sites and readers**.

| Item | Example (synthetic) | Why |
|---|---|---|
| Site name | `POVU Demo Site` | Shown on the reader screen and in reports |
| Site GPS centre (latitude, longitude) | `-1.3050, 36.7800` | Geofence centre. Measure it at the gate with a phone, outdoors |
| Geofence radius (m) | `150` | Phones farther than this from the centre are refused |
| Max GPS error (m) | `100` | Fixes with a worse accuracy are refused |
| Time zone | `Africa/Nairobi` | Work-day and lateness calculation |
| Site network (optional) | `203.0.113.0/24` | The site Wi-Fi's **public** address or CIDR. If set, location checks from other networks are refused (see "Site network" below) |
| Reader name | `Main gate IN` | One reader per direction and lane |
| Direction | `IN` or `OUT` | A reader records only its own direction |
| Device name (asset tag) | `GATE-01 Main gate IN` | Typed when the device is paired; shown to HR as the bound device |
| Device hardware | `mini PC + 15" touch screen` | For replacement and support |
| Scanner model and mode | `2D USB scanner, HID keyboard, QR on, Enter suffix` | The scanner must type the URL and press Enter |
| Operating system and browser | `Windows 11, Chrome (kiosk mode)` | A current Chrome or Edge |
| Network | `Gate VLAN, DHCP, internet to the ERP URL` | The device must reach the ERP over HTTPS |
| ERP address | the company ERP URL (HTTPS) | Opened in kiosk mode |
| Reader user account | `gate-01@<company domain>` with role `gate_reader` | Use one account per device. The `gate_reader` role can only scan |
| Responsible person | gate supervisor name and phone | Who to call when the reader is down |
| Physical location | `Main gate, left lane, 1.2 m high` | Where the scanner and screen are mounted |

## Device requirements

- A screen with a current Chrome or Edge; a kiosk/full-screen mode is recommended.
- A 2D QR scanner in USB HID (keyboard) mode, with QR Code symbology on and an Enter (CR) suffix. Test it in a text
  editor: one scan must type the whole card URL and start a new line.
- A camera is optional; the reader page has a camera button that uses it.
- The device's clock does not matter: the ERP uses its own clock for punches.
- Do not let browser cleaning tools clear the site data of the ERP address: the pairing key is kept in the browser's
  local storage. If the key is cleared, pair the device again.

## Pairing a device (about 5 minutes)

You need an HR user with `hr.edit`, plus the device's reader account (`gate_reader`).

1. **HR** opens **HR → Gate attendance → Sites and readers**, finds the reader and presses **Pairing code**. The ERP
   shows an 8-character code that is valid for 15 minutes and can be used once.
2. **On the gate device**, sign in with the reader account and open `/dashboard/hr/attendance-reader`. The page asks
   for a pairing code.
3. Type the code and the device name (asset tag), then press **Pair this device**. The ERP binds the reader to this
   browser and gives the browser a secret key, which the page keeps. The code stops working.
4. HR now sees the reader as **Paired: \<device name\> (date)**.
5. Test it: an employee verifies their location and shows their card QR. The reader shows their name, photo and
   "Entry recorded" (or "Exit recorded").

## Replacing or removing a device

- **Replace:** HR presses **Pairing code** again and the new device pairs with it. The old device's key stops working
  as soon as the new device pairs.
- **Lost or stolen device:** HR presses **Unpair**. The reader then refuses every scan until a device is paired again.
  Also disable the device's reader account in **Users**.
- **Browser data cleared on the device:** the page asks for a pairing code again. HR makes a new code.

## Site network (optional, stronger against faked GPS)

A phone can fake its GPS position, and a web page cannot see that. If the site Wi-Fi has a fixed public address, enter
it as the site network. A location check is then accepted only from that network, so a check sent from home is
refused, even with a faked position.

- Enter the address that the ERP sees, which is the site's public internet address, not the local `192.168.x.x`.
- Several networks can be separated with commas, for example `203.0.113.0/24, 2001:db8::/32`.
- Behind a reverse proxy or load balancer, list the proxy's address in the backend setting `TRUSTED_PROXIES`
  (comma-separated CIDRs, see `docs/ERRORS_AND_RETRY.md`). Otherwise the ERP sees the proxy's address and refuses every
  phone.
- Employees must join the site Wi-Fi before they tap **Verify my location**.

The ERP also flags location checks that look faked: an impossible jump from the previous fix, the very same position
repeated, a fix exactly on the site centre, or an accuracy no phone reports. A flagged punch still counts. The reader
shows "Location looks unusual", and HR sees `GPS_CHECK` in the daily report.

## Troubleshooting

| Reader shows | Meaning | Fix |
|---|---|---|
| This reader is not paired with a device yet | HR unpaired the device, or it was never paired | Make a new pairing code |
| This device is not the registered device for this reader | Another device was paired later, or the key was copied | Pair this device again, or use the paired device |
| This reader is switched off | HR switched it off | HR → Sites and readers → Switch on |
| No fresh location check at this site | The employee did not verify their location in the last 2 minutes, or did it at another site | The employee taps Verify my location again |
| The pairing code is wrong or has expired | Code mistyped, used, or older than 15 minutes | Make a new code |

## What the ERP stores about the device

- The device name typed at pairing, and when and by whom the device was paired.
- A SHA-256 hash of the device key. The key itself is never stored, so it cannot be read back.
- The time of the reader's last punch.

The device key travels only over HTTPS, with each scan. Treat the gate device like a key to the attendance system:
lock the screen to kiosk mode and do not install other software on it.
