# Patch Technical Reference

This document summarizes the 20 surgical smali/manifest patches applied by `patch.py` and the exact root cause each one addresses.

For the full protocol deep-dive (Wear OS dual `WearableService` architecture, `AppKey` identity verification, APK v3 signing lineage, and `phone switching`), see [`chenrunjiang/pixel-watch-cn`](https://github.com/chenrunjiang/pixel-watch-cn).

---

## Why mainland China ROMs block Pixel Watch

Devices shipping with the `cn.google.services` system feature have Google Play Services' built-in `WearableService` disabled (`Wear is not available on this device`). Instead, Wear OS traffic on China ROMs is supposed to route through the standalone **Wear OS by Google China** package (`com.google.android.wearable.app.cn`), which embeds its own complete `WearableService` stack.

However:
1. Stock **Google Pixel Watch** (`5.2.0`) crashes on `ChinaPersistentServiceStep` (`Unsupported step`), omits `PHONE_SWITCHING` from its China OOBE step list, and hits unsupported GMS ToS/account APIs.
2. Stock **Wear OS by Google China** (`2.68.201`) disables `PhoneSwitchingFeature.enablePhoneSwitching`, enforces Google signing certificates on callers, crashes on a stripped GMS class (`IAuthManagerService$Stub`) during account matching, and tries to launch an unexported GMS `AccountMatchingActivity`.
3. Re-signing either APK breaks certificate checks in both directions — including the watch's own `AppKey[packageName, sha1]` check (`Mismatched certificate`).

---

## Wear OS by Google China (`com.google.android.wearable.app.cn`) — 10 patches

| # | Anchor / Component | Change | Reason |
|---|---|---|---|
| 1 | `AndroidManifest.xml` | Add `android.permission.GET_ACCOUNTS` | Required for direct `AccountManager` account lookup after re-signing. |
| 2 | `DefaultAppConfigChecker` | Replace hardcoded official SHA-1 (`a197f921…`) with your local keystore SHA-1 | Passes user-build self-signature check. |
| 3 | `WearSignatureVerifier` | Whitelist `wearable.app.cn`, `wear.companion`, and `com.pwcn.fitbitbridge` | Allows our re-signed companion apps to call `WearableService` (`hpo.aS()`/`aT()`). |
| 4 | `GoogleSignatureVerifier` | Whitelist the same 3 packages and return `ALLOWED` singleton | Passes second-layer caller signature verification. |
| 5 | `AppKey` constructor | Rewrite our keystore SHA-1 back to official digests (`78f631ae…` for Pixel Watch, `a197f921…` for Wear OS CN) and map `com.pwcn.fitbitbridge` → `(com.fitbit.FitbitMobile, 29a4514c…)` | Ensures the unmodified Pixel Watch accepts all outbound messages/capabilities without `Mismatched certificate`. |
| 6 | `PhoneSwitchingFeature` (`putConfig` gate) | Return `true` | Enables `PhoneSwitchingFeature.enablePhoneSwitching` across `putConfig`, `NodeMigrationTracker`, and handshake logic (fixes `4014 FEATURE_DISABLED`). |
| 7 | `AccountMatchRecordPrvdr.q()` | Replace GMS account provider call with `AccountManager.get(ctx).getAccountsByType("com.google")` | GMS account provider rejects re-signed packages. |
| 8 | `AccountMatchRecordPrvdr.p()` | Skip the `IAuthManagerService$Stub` Gaia-ID lookup loop | `IAuthManagerService$Stub` is stripped in Wear OS CN (`NoClassDefFoundError`); skipping it cleanly falls back to email-address matching. |
| 9 | `Wear_Transport` (`doMigrationAccountMatchAndCompleteMigration`) | Skip launching unexported GMS `loading_fragment` Activity | Launching `com.google.android.gms/.wearable.node.accountmatching.ui.AccountMatchingActivity` throws `SecurityException`. |
| 10 | Account-mismatch callback (`sign_in_fragment`) | Replace unexported `sign_in_fragment` launch with `hcq.b(new AccountMatchException("skip_unexported_ui"))` | Follows the official unconditional-continue fallback straight to `onMigrationSucceeded` if account matching ever mismatches. |

---

## Google Pixel Watch (`com.google.android.apps.wear.companion`) — 10 patches

| # | Anchor / Component | Change | Reason |
|---|---|---|---|
| 1 | `AndroidManifest.xml` | Add `android.permission.GET_ACCOUNTS` | Required for direct `AccountManager` lookup. |
| 2 | `WearSignatureVerifier` | Force `return true` | Forces China Mode so all Wear IPC routes to `com.google.android.wearable.app.cn` even after re-signing. |
| 3 | `ChinaPersistentServiceStep.e()` | Force `return false` | Marks step unavailable; fixes `ors: Unsupported step` fatal crash when tapping **Set up watch**. |
| 4 | `TermsOfServiceSetupStep.e()` | Force `return false` | Skips primary ToS step (calls unsupported Wear OS CN transaction). |
| 5 | `SecondaryTermsOfServiceSetupStep.e()` | Force `return false` | Skips secondary ToS step. |
| 6 | `RestrictedTermsOfServiceSetupStep.e()` | Force `return false` | Skips restricted ToS step. |
| 7 | Phone Switching feature check (`"Phone Switching feature check call failed!"`) | Force `return Boolean.TRUE` | Prevents `ERROR_PHONE_SWITCHING_UNSUPPORTED` during watch discovery. |
| 8 | OOBE step-list builder | Select the full global step list (`a`) instead of the China-only list (`b`) | The China-only step list omits `PHONE_SWITCHING`, causing setup to jump straight to `ExitSetupStep` and crash after BT bonding. |
| 9 | `GoogleAuthClientWrapper.getAccounts` | Return `AccountManager.get(ctx).getAccountsByType("com.google")` | Bypasses GMS 1P signature check. |
| 10 | `GoogleAuthUtil.getAccounts` | Return `AccountManager.get(ctx).getAccountsByType("com.google")` | Bypasses `AccountChimeraContentProvider` signature check. |
