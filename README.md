<img width="3072" height="4080" alt="IMG_20261222_234215" src="https://github.com/user-attachments/assets/24903ef1-b7f7-4136-a133-fe70805dd318" />


# pixel-watch-cn-patcher

Automated, reproducible APK patcher for pairing and using a **Google Pixel Watch** with an **unrooted mainland China Android phone** (any China-ROM device with `cn.google.services`, such as Vivo OriginOS, OPPO/OnePlus ColorOS CN, Xiaomi HyperOS CN, Samsung One UI CN, etc.).

> **No proprietary binaries included:** This repository contains **only** the Python patcher script and documentation — no Google APKs, no decompiled Google code, and no private signing keys. You pull your own stock APKs from your phone and sign them with your own locally generated keystore.

Based on the reverse-engineering and protocol documentation from [`chenrunjiang/pixel-watch-cn`](https://github.com/chenrunjiang/pixel-watch-cn), adapted and verified for **Google Pixel Watch `5.2.0`** and **Wear OS by Google China `2.68.201`**.

---

## Tested Environment

| Component | Tested Version |
|---|---|
| China-ROM Phone | Vivo X300 Ultra (`V2547A`), stock OriginOS 7 China, Android 17 (API 37), **unrooted** |
| Watch | Google Pixel Watch 5 (unmodified) |
| Google Pixel Watch APK | `com.google.android.apps.wear.companion` `5.2.0.1030635967` (Google Play) — SHA-256 `7c1a1a574fd81ca4c0e2481c9273b29ae1a21094d8f38e21be74530ce4613b87` |
| Wear OS by Google China APK | `com.google.android.wearable.app.cn` `2.68.201.724051215.le` (local CN app store) — SHA-256 `68e345ebea09941339d81b8e8838e6eeb65f355be1cc1f5bc5d21df2f664eb77` |
| Health / Fitbit App | Official `com.fitbit.FitbitMobile` from Google Play (**unmodified**) |

*(Nothing in the patches is Vivo-specific — they target the generic `cn.google.services` Wear OS stack used across mainland China ROMs.)*

---

## What Works vs. Known Limitations

| Feature | Status | Notes |
|---|---|---|
| Watch pairing & persistent Bluetooth connection | ✅ Working | Transferred with Google account intact (`phone switching`) |
| Watch faces, Tiles, Watch Settings | ✅ Working | Managed through the patched Google Pixel Watch app |
| Phone notifications on watch | ✅ Working | Grant Notification Access to Google Pixel Watch |
| Google Health / Fitbit app | ✅ Working | Keep official Health/Fitbit app **unmodified**; watch syncs over its own Wi-Fi/BT internet connection |
| Gemini / Assistant phone-assisted setup wizard | ❌ Not supported | Official Google app binds exclusively to GMS `WearableService`, which CN ROMs disable via `cn.google.services` |
| Google Wallet / Tap & Pay via phone GMS | ❌ Not supported | Blocked by GMS `cn.google.services` on unrooted CN ROMs |

---

## Step-by-Step Guide

### Step 0 — Prerequisites & Tool Setup

#### Hardware
1. Your **unrooted China-ROM Android phone** with **USB Debugging** enabled:
   - Open **Settings → About phone** and tap **Build number / Software version** 7 times to unlock Developer Options.
   - Open **Settings → System / Additional settings → Developer options** and enable **USB debugging** (and **Install via USB** if your ROM has a separate toggle).
2. A **second non-China (global GMS) Android phone** used **once** to complete initial Pixel Watch activation (OOBE, Google Account sign-in, firmware updates, and Health/Fitbit activation) before transferring the watch to your China-ROM phone.

#### Required Computer Tools (Windows / macOS / Linux)
- **Python 3.9+** (standard library only, no `pip install` required)
- **Java JDK 17+** (`java`, `keytool`)
- **`apktool`** (`3.0+`)
- **Android Platform Tools** (`adb`)
- **Android Build Tools** (`zipalign`, `apksigner`)

#### Windows Setup

**1. Install ADB (Android Platform Tools) & core tools via PowerShell (`winget`)**
Open **PowerShell** (or **Windows Terminal**) and run:
```powershell
winget install Google.PlatformTools
winget install Python.Python.3.12
winget install EclipseAdoptium.Temurin.21.JDK
```
Restart your terminal so `adb`, `python`, and `java` are on your `PATH`, then verify ADB sees your phone:
```powershell
adb devices
```
*(Tap **Allow USB debugging** on your phone when prompted. If Windows doesn't recognize the phone, install the OEM USB driver from your phone manufacturer — e.g., vivo, OPPO, Xiaomi, or Samsung — or the [Google USB Driver](https://developer.android.com/studio/run/win-usb).)*

> **Manual ADB install (without `winget`):**
> 1. Download the official Windows ZIP from [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools).
> 2. Extract it to `C:\platform-tools`.
> 3. Press **Win + S**, search **Edit the system environment variables** → **Environment Variables** → select **Path** → **Edit** → **New** → add `C:\platform-tools`, then reopen PowerShell.

**2. Install `apktool` and Android Build Tools (`zipalign`, `apksigner`) on Windows**
- **Option A — via [Scoop](https://scoop.sh/) (fastest):**
  ```powershell
  scoop bucket add extras
  scoop install apktool android-clt
  sdkmanager --sdk_root="$env:LOCALAPPDATA\Android\Sdk" "build-tools;35.0.0"
  ```
- **Option B — Manual:**
  - Install **`apktool`** following the [official apktool Windows guide](https://apktool.org/docs/install#windows) (place `apktool.bat` and `apktool.jar` in a folder on your `PATH`, e.g., `C:\Windows` or `C:\tools\apktool`).
  - Install **Android Studio** (or [Android Command-line Tools](https://developer.android.com/studio#command-line-tools-only)) and install **Android SDK Build-Tools 35.0.0** into `%LOCALAPPDATA%\Android\Sdk` — `patch.py` automatically detects `%LOCALAPPDATA%\Android\Sdk\build-tools\*`.

#### macOS Setup (Homebrew)
```bash
brew install openjdk apktool
brew install --cask android-platform-tools android-commandlinetools
sdkmanager "build-tools;35.0.0"
```

#### Linux Setup (Debian / Ubuntu example)
```bash
sudo apt update && sudo apt install -y python3 openjdk-21-jdk adb apktool zipalign apksigner
```

---

### Step 1 — Initial Setup on Your Second (Non-China) Phone
1. Pair and complete normal setup of your Pixel Watch on the **second non-China phone** using the official Google Pixel Watch app.
2. Sign in with the **exact same Google account** you use on your China-ROM phone.
3. Let the watch finish any pending system/app updates, and activate the **Google Health / Fitbit** app on the watch.
4. *(Recommended)* Unlock Developer Options on the watch (`Settings → System → About → Versions → tap Build number 7 times`) in case you ever want watch-side ADB logs.
5. **Do not tap "Transfer watch" yet.**

### Step 2 — Patch & Install Both Companion Apps on Your China-ROM Phone
1. Install the stock versions of **Google Pixel Watch** (Google Play) and **Wear OS by Google China** (your phone's CN app store) on your China-ROM phone.
2. Connect your China-ROM phone via USB with USB Debugging enabled, then run:
   ```bash
   # macOS / Linux
   python3 patch.py all

   # Windows (PowerShell / Command Prompt)
   python patch.py all
   ```
   *(Or run the stages separately: `patch.py pull`, `patch.py build`, `patch.py install`. Pass `--adb-port <port>` or `--serial <id>` if needed.)*
3. When prompted on your phone screen, confirm USB installation for both APKs.
4. **Configure background keep-alive on your China-ROM phone** (critical so the OS does not kill `WearableService`):
   - **OriginOS / ColorOS / HyperOS:** Open **Settings → Apps → Wear OS by Google China → Battery / Permissions**, enable **Autostart**, and set battery optimization to **Unrestricted / High background usage**. Do the same for **Google Pixel Watch**.
5. Open **Wear OS by Google China** **once** and tap **同意** (Agree) on the permission usage dialog, then leave it in the background (**do not pair inside Wear OS China**).
6. If you previously attempted pairing with the watch, open your phone's **Settings → Bluetooth** and **Forget** the watch first.
7. Install the **official, unmodified Google Health / Fitbit** app from Google Play and sign in with your Google account.

### Step 3 — Transfer Your Watch (`phone switching`)
1. On your Pixel Watch, open **Settings → System → Transfer watch**.
2. On your China-ROM phone, open **Google Pixel Watch**, tap **Set up watch**, select your watch, and confirm the Bluetooth pairing code.
3. Wait for the transfer to complete (`Connected`).
4. If Google Pixel Watch prompts *"Sign in to Google & link your watch"*, tap **Not now** — your watch already retains its Google account from Step 1, and in-app sign-in on a re-signed Google APK will fail GMS signature checks.
5. Enable **Notification Access** for Google Pixel Watch when prompted.

> **Note:** If a stale *"Watch not paired / Reset watch"* banner card appears at the top of the Pixel Watch app even though the watch shows **Connected** with live battery percentage, watch faces, and notifications working — **do not tap Reset watch**; your watch is paired and working normally.

---

## How the Patches Work

See [docs/PATCHES.md](docs/PATCHES.md) for the complete table of all 20 smali/manifest patches (10 in Wear OS China, 10 in Google Pixel Watch).

Because Google obfuscates class names across versions, `patch.py` locates every target dynamically via stable log/string/manifest anchors and verifies exact match counts before editing. If a future APK update changes an anchor, `patch.py` aborts cleanly without producing a broken APK.

---

## Credits & Legal Notice

- Deep protocol and architecture research credited to [`chenrunjiang/pixel-watch-cn`](https://github.com/chenrunjiang/pixel-watch-cn).
- This project is provided strictly for personal device interoperability research. No third-party APKs, copyrighted code, or signing keys are distributed here. Google, Pixel Watch, Wear OS, and Fitbit are trademarks of Google LLC. Use at your own risk.
