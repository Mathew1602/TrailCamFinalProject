# iPhone setup: install the app and turn on notifications

You need an iPhone with **iOS 16.4 or later** on the **same Wi-Fi/hotspot as the Pi**, and the Pi needs internet access, because Apple's push servers deliver the notifications.
Do this once per phone.

## 1. Trust the Pi's certificate
The Pi uses its own small certificate authority (mkcert), so the phone has to trust it once.
1. In **Safari**, open `https://group2.local:8443/rootCA.crt`. Safari shows a certificate warning first: tap **Show Details**, then **visit this website**.
   *(If that fails, AirDrop `certs/rootCA.pem` from the Pi/PC to the phone instead.)*
2. Tap **Allow** to download the configuration profile.
3. Go to **Settings → General → VPN & Device Management**, tap the **mkcert** profile, and tap **Install**.
4. Go to **Settings → General → About → Certificate Trust Settings** and turn **on** the mkcert root certificate.
5. Reopen `https://group2.local:8443` in Safari. It should load with **no warning**.

## 2. Add it to the Home Screen
1. In Safari, on `https://group2.local:8443`, tap **Share → Add to Home Screen → Add**.
2. Open **TrailCam** from the Home Screen. Push only works in the installed app, not in a Safari tab.

## 3. Turn on notifications
1. In the app, open **Settings → Enable notifications** and tap **Allow**.
2. Tap **Send test notification**. Lock the phone or close the app, and the notification still arrives.
3. Tapping a detection notification opens that detection.

## Live alerts while the app is open
The first tap anywhere in the app turns on the alert sound. When an alert arrives, the screen flashes red and white and a siren plays. iOS can't switch on the phone's flashlight from a web app.

## If something doesn't work
| Problem | Fix |
|---|---|
| "Notifications need HTTPS" | Use `https://group2.local:8443`, not `http://…:8000` |
| No "Enable notifications" button | Open the app from the **Home Screen** icon, not Safari |
| Certificate warning keeps appearing | Step 1.4 (Certificate Trust Settings) was skipped |
| `group2.local` doesn't load | Use the Pi's IP instead: `https://<pi-ip>:8443`. The certificate covers the IP addresses the Pi had when `install.sh` ran; re-run it if the IP changed |
| The test says "Sent to 0 device(s)" | Re-tap **Enable notifications** |
| Nothing arrives | Check that the Pi has internet (`ping -c1 apple.com` on the Pi) |

## Fallback for the demo: a public HTTPS URL
If iOS won't accept the local certificate for push, use a Cloudflare quick tunnel. It gives a public, trusted HTTPS address with no account needed:
```
# on the Pi (download once: https://github.com/cloudflare/cloudflared/releases, cloudflared-linux-arm64)
cloudflared tunnel --url https://localhost:8443 --no-tls-verify
```
Open the printed `https://….trycloudflare.com` address on the iPhone, then do steps 2 and 3. The address changes every time the tunnel starts, and each new address needs to be added to the Home Screen and subscribed again.
