# Comelit Cloud Intercom for Home Assistant

See who is ringing, talk to them and open the door from Home Assistant, for Comelit Wi-Fi
intercoms that work with the Comelit app.

It signs in with a Comelit app account, so it needs nothing from the intercom itself: no local
token, no web page, no extra hardware. That makes it an option for newer monitors, such as the
TP6842, where the ways used by local integrations are not available.

> **Early version.** The door, doorbell and video requests are the ones used by the projects
> credited below. Joining a call and talking during it are new here and not yet confirmed on a
> real intercom. See [what has been tested](#what-has-been-tested).

## What you get

| | |
|---|---|
| `event` Doorbell | `ring`, `answered` and `missed_call` |
| `camera` Doorbell | Live video and two-way audio. During a ring it joins that call; otherwise it shows the entrance camera, if your account has one. Its still image is the last caller |
| `button` Open | One for each door or relay on the account |
| `image` Doorbell snapshot | The last caller |
| `binary_sensor` Ringing | On during a call, for example to link to a HomeKit doorbell |
| Diagnostics | Connection to the doorbell service, last message, expiry |
| Dashboard card | Watch, Talk, and Open door with a second tap to confirm |
| Blueprint | Phone alert with the caller's picture, Talk, and Open door: one tap with the phone unlocked, or with a second question (on Android 11 and older, Open only opens the dashboard) |

Sound and pictures go directly between your phone or browser and the intercom. They do not pass
through Home Assistant, so there is no transcoding.

## Install

Needs Home Assistant 2026.10 or later.

1. In the Marketplace (or HACS), choose **Add from link** / **Custom repositories** and add
   `https://github.com/ben-broadley/ha-comelit-cloud` as an integration.
2. Install it and restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration > Comelit Cloud Intercom** and sign in
   with your Comelit app email and password.

A separate Comelit account, invited from the app, is a good idea: you can remove it at any time.

### The card

Edit a dashboard, add a card and choose **Comelit intercom**, or:

```yaml
type: custom:comelit-cloud-card
camera: camera.comelit_intercom_doorbell
door: button.front_door_open
ringing: binary_sensor.comelit_intercom_ringing
door_name: Open door # optional
```

### The phone alert

[Import the blueprint](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fben-broadley%2Fha-comelit-cloud%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fcomelit_cloud%2Fdoorbell.yaml),
then choose your phone and the dashboard page that holds the card. The picture and the buttons need
the phone to reach Home Assistant, at home or away.

## Good to know

- **Talking needs https.** Browsers and the Home Assistant app only allow the microphone on a
  secure address.
- **Prefer the card to the player's own microphone button.** Home Assistant's player (with the
  *Two-way audio* preview turned on) reconnects when you turn the microphone on, and intercoms
  refuse a new connection for 10 to 15 seconds after the last one. The card asks for the
  microphone first and connects once.
- **A live view can be short.** On some intercoms it ends after about 30 seconds.
- **Some monitors only show video during a call.** If the account lists no entrance camera, the
  Doorbell camera says so when nobody is ringing.
- **Cameras that are not entrances are disabled**, such as a concierge desk. Viewing one may call
  a person.
- **The Open button opens the door at once.** The card asks again, and so does the blueprint unless you turn that off. Think
  twice before using the button in an automation.
- **Networks that block video calls** (UDP/STUN) prevent the live view.

## Privacy and security

- Talks to Comelit (account, doors, call setup, pictures) and Google (Firebase, which delivers
  doorbell messages; and a STUN server, together with Comelit's, for the live view).
- Your email, password and doorbell credentials are stored by Home Assistant, and are in its
  backups. Encrypt your backups.
- It adds its own entry to the account's list of phones. It never changes your phone's entry, and
  deletes its own when you remove the integration.
- Passwords, tokens, ids and addresses are not logged. The diagnostics download holds none of them.

## What has been tested

| | State |
|---|---|
| Requests, call tracking, retries, card file and blueprint | Automated tests, with a fake Comelit |
| Home Assistant 2026.10 | Automated tests |
| A real intercom | Not yet. Working on a TP6842 (MaSS, firmware 5.2.0) |

If you try it, [open an issue](https://github.com/ben-broadley/ha-comelit-cloud/issues) with your
model, what worked, and the diagnostics download.

## Credits

This builds on the work of others, all under the MIT license:

- [HA_Comelit_Intercom_WiFi](https://github.com/pinheirofilipem-ux/HA_Comelit_Intercom_WiFi) by
  pinheirofilipem-ux: the account, doorbell message and snapshot code started as a copy of it.
- [gateopener](https://github.com/ebowman/gateopener) by Eric Bowman: how these intercoms expect
  a live session to be set up, and how two-way audio works.
- [home_assistant_comelit_intercom](https://github.com/jorgefspereira/home_assistant_comelit_intercom)
  by Jorge Pereira: the original work on the Comelit cloud.

Not affiliated with or endorsed by Comelit. It uses the same online service as the Comelit app,
which Comelit does not document and may change at any time.
