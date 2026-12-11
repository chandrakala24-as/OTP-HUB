# MT Authenticator

The company's phone app for the MT OTP Hub (Android and iOS, Expo / React Native, TypeScript).
It receives sign-in codes from the hub instead of email or SMS, and shows offline codes (TOTP)
for apps that have them turned on.

## How it works

1. **Linking.** A company app (or the admin dashboard's *Account* page) shows a QR code holding
   `mtauth://enroll?hub=…&token=…&app=…`. The app shows which server and app it is about to link
   and waits for the user to confirm. A link can arrive from anywhere, so nothing happens before that.
2. **Key.** The app creates a P-256 key pair for that account:
   - **Android 12 and later:** inside the Android Keystore (TEE, or StrongBox where the phone has one).
   - **iOS:** inside the Secure Enclave.

   The private key cannot be read out, including by the app's own JavaScript. The app can only ask
   the key to sign a request or to run ECDH. This is the local native module in
   [modules/mt-device-keys](modules/mt-device-keys).
3. **Register.** `POST /v1/devices/register` sends the public key and the raw FCM or APNs push
   token, signed with the new key. If the app has offline codes turned on, the hub returns the
   TOTP secret sealed to that key.
4. **Codes.** The hub's push only says "you have a new code for ERP login", so the code never
   appears on the lock screen or passes through Google or Apple. The app then:
   - fetches waiting codes with a signed `GET /v1/devices/pending`;
   - opens each sealed box with ECDH, HKDF-SHA256 and AES-256-GCM;
   - shows the app name, purpose and a countdown;
   - acknowledges with `POST /v1/devices/ack/{id}`, which marks the code delivered so the hub does
     not fall back to email or SMS after 20 seconds.
5. **Removal.** *Remove this phone* sends a signed `DELETE /v1/devices/{id}` and deletes the key
   and account from the phone. If an administrator removed the phone, the app sees the hub
   refuse it and says so.

Each request is signed over the string
`MT-OTP-DEVICE-V1\nMETHOD\npath\ntimestamp\nnonce\ndevice-id-or-"-"\nsha256(body)`, which matches
`hub/hub/crypto.py`. If the phone's clock is wrong, the app corrects its offset from the hub's
`Date` header and retries once.

## Layout

| Path | What it is |
|---|---|
| `src/app/` | Screens (Expo Router): codes and accounts (`index`), QR scanner (`scan`), link confirmation (`enroll`), account details and removal (`account/[id]`) |
| `src/lib/crypto.ts` | Signing string, sealed-box opening, TOTP |
| `src/lib/keys.ts` | Device key: native module, or the fallback described below |
| `src/lib/hub.ts` | Signed calls to the device API, clock offset |
| `src/lib/codes.ts` | Fetch, open and acknowledge codes |
| `src/lib/background.ts` | Background push task |
| `src/lib/storage.ts` | Accounts in expo-secure-store |
| `src/state/accounts.tsx` | App state, push-token rotation, refresh on open or push |
| `modules/mt-device-keys/` | Kotlin (Android Keystore) and Swift (Secure Enclave) key module |

## Running it

The app has its own native module, so it needs a **development build**; Expo Go is not enough.

```bash
npm install
npx expo run:android        # or: npx expo run:ios (macOS)
```

The same works on EAS: `npx eas-cli@latest build --profile development`, after
`npx eas-cli@latest build:configure`.

To try it against a hub on your computer:

- Set the hub's `PUBLIC_BASE_URL` to an address the phone can reach. From the Android emulator
  that is `http://10.0.2.2:8080`.
- Plain `http` hub addresses are accepted only in development builds. Release builds require `https`.

Checks to run before committing:

```bash
npx tsc --noEmit
npx expo lint
```

## Push setup

**Android (FCM)**
1. Create a Firebase project and add an Android app with the package
   `com.manchestertech.authenticator`.
2. Put its `google-services.json` next to `app.json`. On EAS, upload it as a file variable named
   `GOOGLE_SERVICES_JSON` instead. `app.config.js` picks it up only when it exists.
3. On the hub, set `FCM_PROJECT_ID` and the service-account settings (see `.env.example`).

**iOS (APNs)**
1. In the Apple developer account, turn on Push Notifications for
   `com.manchestertech.authenticator`.
2. Give the hub the APNs key (`.p8`), key id, team id and topic.
3. For App Store or TestFlight builds, the `aps-environment` entitlement must be `production`.

Without push the app still works. It checks for codes when it is opened, when the user pulls down,
and every 30 seconds while it is open. That interval is kept low because phones on one office IP
share the hub's per-IP device limit (`RL_DEVICE_IP_PER_HOUR`, 600 by default).

## Behaviour worth knowing

- **Key storage fallback.** Android 11 and older cannot run ECDH inside the Keystore. On those
  phones, and in builds without the native module, the app keeps a software key in
  expo-secure-store instead. That key is encrypted by the Keystore or Keychain, is only on this
  device, and is excluded from backups. The account screen shows where each key lives.
- **Background acknowledgement is best effort.** On Android, a push that carries a visible
  notification does not run JavaScript while the app is in the background. On either platform the
  OS may also skip background work. The app then acknowledges when the user opens it, so if they
  don't open it within 20 seconds the hub sends the code by email or SMS as well. That is the
  design's fallback rule.
- **Path prefix.** Signatures cover the request path. If the hub sits under a path prefix (for
  example `https://example.com/otp`), the proxy must pass that path through unchanged.
- **Copying codes.** Copied codes are marked sensitive on Android 13 and later, so they don't
  appear in clipboard previews. On iOS they stay on this device and clear when the code expires.
- **Icons.** The app and notification icons are still the Expo template's placeholders. Replace
  them under `assets/` before release.
