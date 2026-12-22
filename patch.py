#!/usr/bin/env python3
"""
pixel-watch-cn-patcher
======================
Reproducible smali/manifest patcher for using a Google Pixel Watch on an
unrooted mainland China Android ROM (devices with the `cn.google.services`
system feature, such as Vivo OriginOS, OPPO/OnePlus ColorOS CN, Xiaomi
HyperOS CN, Samsung One UI CN, etc.).

This script contains NO proprietary Google binaries, decompiled source, or
signing keys. You supply your own stock APKs (pulled from your phone via ADB
or downloaded locally), and the script generates your own local keystore,
applies minimal surgical smali/manifest patches, rebuilds, aligns, and signs
both APKs.

Tested baseline:
  - Google Pixel Watch (`com.google.android.apps.wear.companion`): 5.2.0.1030635967
  - Wear OS by Google China (`com.google.android.wearable.app.cn`): 2.68.201.724051215.le
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

WATCH_PKG = "com.google.android.apps.wear.companion"
WEAR_CN_PKG = "com.google.android.wearable.app.cn"
BRIDGE_PKG = "com.pwcn.fitbitbridge"

# Public SHA-1 certificate digests of the official APKs (extractable via keytool/apksigner)
OFFICIAL_WATCH_SHA1 = "78f631ae7d905e163085a790049b875db65cab52"
OFFICIAL_WEAR_CN_SHA1 = "a197f9212f2fed64f0ff9c2a4edf24b9c8801c8c"
OFFICIAL_FITBIT_LINEAGE_SHA1 = "29a4514c3b90b90cb6badc79614262195c6a5747"


class PatchError(RuntimeError):
    """Raised when an expected smali anchor is missing or ambiguous."""


def log(msg: str) -> None:
    print(f"[pwcn] {msg}", flush=True)


def run(cmd: list[str], env: Optional[dict[str, str]] = None, capture: bool = False) -> str:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        cmd,
        env=merged_env,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if proc.returncode != 0:
        details = ""
        if capture:
            details = f"\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        raise RuntimeError(f"Command failed (exit {proc.returncode}): {' '.join(cmd)}{details}")
    return proc.stdout if capture else ""


def build_tool_env() -> dict[str, str]:
    """Build an environment that finds Homebrew OpenJDK and Android SDK tools."""
    env = os.environ.copy()
    extra_paths = [
        "/opt/homebrew/opt/openjdk/bin",
        "/usr/local/opt/openjdk/bin",
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]
    for sdk_env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        sdk_root = env.get(sdk_env)
        if sdk_root:
            extra_paths.append(str(Path(sdk_root) / "platform-tools"))
            bt_dir = Path(sdk_root) / "build-tools"
            if bt_dir.is_dir():
                versions = sorted(bt_dir.iterdir(), reverse=True)
                extra_paths.extend(str(v) for v in versions if v.is_dir())

    default_sdks = [
        Path("/opt/homebrew/share/android-commandlinetools"),
        Path("/usr/local/share/android-commandlinetools"),
        Path.home() / "Library" / "Android" / "sdk",
        Path.home() / "Android" / "Sdk",
        Path(__file__).resolve().parent / "android-sdk",
        Path(__file__).resolve().parent.parent / "android-sdk",
        Path.cwd() / "android-sdk",
    ]
    local_app_data = env.get("LOCALAPPDATA")
    if local_app_data:
        default_sdks.append(Path(local_app_data) / "Android" / "Sdk")

    for default_sdk in default_sdks:
        if default_sdk.is_dir():
            extra_paths.append(str(default_sdk / "platform-tools"))
            bt_dir = default_sdk / "build-tools"
            if bt_dir.is_dir():
                versions = sorted(bt_dir.iterdir(), reverse=True)
                extra_paths.extend(str(v) for v in versions if v.is_dir())

    existing_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([p for p in extra_paths if Path(p).is_dir()] + [existing_path])

    if "JAVA_HOME" not in env:
        for jh in (
            "/opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home",
            "/usr/local/opt/openjdk/libexec/openjdk.jdk/Contents/Home",
        ):
            if Path(jh).is_dir():
                env["JAVA_HOME"] = jh
                break
    return env


def find_tool(name: str, env: dict[str, str]) -> str:
    found = shutil.which(name, path=env.get("PATH"))
    if not found:
        raise FileNotFoundError(
            f"Required tool '{name}' not found in PATH.\n"
            "Install prerequisites (see README.md): openjdk, apktool, adb, zipalign, apksigner."
        )
    return found


def adb_base_cmd(env: dict[str, str], port: Optional[int], serial: Optional[str]) -> list[str]:
    cmd = [find_tool("adb", env)]
    if port is not None:
        cmd += ["-P", str(port)]
    if serial:
        cmd += ["-s", serial]
    return cmd


# ---------------------------------------------------------------------------
# Keystore management
# ---------------------------------------------------------------------------

def ensure_keystore(
    keystore: Path,
    alias: str,
    storepass: str,
    env: dict[str, str],
) -> str:
    """Create a local RSA keystore if missing and return its lowercase SHA-1 hex digest."""
    keytool = find_tool("keytool", env)
    keystore.parent.mkdir(parents=True, exist_ok=True)
    if not keystore.exists():
        log(f"Generating new local signing keystore at {keystore}")
        run(
            [
                keytool,
                "-genkeypair",
                "-keystore", str(keystore),
                "-alias", alias,
                "-keyalg", "RSA",
                "-keysize", "2048",
                "-validity", "10000",
                "-storepass", storepass,
                "-keypass", storepass,
                "-dname", "CN=PWCN, OU=Local, O=Local, L=Local, S=Local, C=US",
            ],
            env=env,
            capture=True,
        )

    out = run(
        [
            keytool,
            "-list",
            "-v",
            "-keystore", str(keystore),
            "-alias", alias,
            "-storepass", storepass,
        ],
        env=env,
        capture=True,
    )
    m = re.search(r"SHA1:\s*([0-9A-Fa-f:]+)", out)
    if not m:
        raise PatchError(f"Could not parse SHA1 digest from keytool output:\n{out}")
    sha1 = m.group(1).replace(":", "").lower()
    if len(sha1) != 40:
        raise PatchError(f"Unexpected SHA1 length: {sha1}")
    log(f"Using keystore {keystore} (SHA-1: {sha1})")
    return sha1


# ---------------------------------------------------------------------------
# Smali search & surgical edit helpers
# ---------------------------------------------------------------------------

def find_smali_files_containing(root: Path, *needles: str) -> list[Path]:
    """Return all .smali files under `root` containing every literal string in `needles`."""
    matches: list[Path] = []
    for smali_dir in sorted(root.glob("smali*")):
        if not smali_dir.is_dir():
            continue
        for path in smali_dir.rglob("*.smali"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if all(n in text for n in needles):
                matches.append(path)
    return matches


def find_unique_smali(root: Path, desc: str, *needles: str) -> Path:
    matches = find_smali_files_containing(root, *needles)
    if len(matches) != 1:
        raise PatchError(
            f"[{desc}] Expected exactly 1 smali file matching {needles!r}, found {len(matches)}: "
            f"{[str(m.relative_to(root)) for m in matches[:10]]}"
        )
    return matches[0]


def replace_exact(path: Path, target: str, replacement: str, desc: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(target)
    if count != 1:
        raise PatchError(
            f"[{desc}] Expected exact target once in {path.name}, found {count} matches."
        )
    path.write_text(text.replace(target, replacement, 1), encoding="utf-8")
    log(f"  ✓ {desc} ({path.name})")


def add_get_accounts_permission(manifest_path: Path, desc: str) -> None:
    text = manifest_path.read_text(encoding="utf-8")
    perm = '<uses-permission android:name="android.permission.GET_ACCOUNTS"/>'
    if perm in text:
        log(f"  ✓ {desc} (already present)")
        return
    anchor = '<uses-permission android:name="android.permission.READ_CONTACTS"/>'
    if anchor not in text:
        raise PatchError(f"[{desc}] Could not find READ_CONTACTS anchor in {manifest_path}")
    text = text.replace(anchor, f"{anchor}\n    {perm}", 1)
    manifest_path.write_text(text, encoding="utf-8")
    log(f"  ✓ {desc}")


def patch_method_return_const(
    path: Path,
    method_regex: str,
    const_return_smali: str,
    desc: str,
) -> None:
    """Insert an early return right after `.locals N` of the uniquely matched method."""
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"({method_regex}\n    \.locals (\d+)\n)")
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        raise PatchError(
            f"[{desc}] Expected 1 method matching {method_regex!r} in {path.name}, found {len(matches)}"
        )
    m = matches[0]
    header = m.group(1)
    injected = f"{header}\n{const_return_smali}\n"
    text = text[: m.start()] + injected + text[m.end() :]
    path.write_text(text, encoding="utf-8")
    log(f"  ✓ {desc} ({path.name})")


# ---------------------------------------------------------------------------
# Patch set 1: Wear OS by Google China (com.google.android.wearable.app.cn)
# ---------------------------------------------------------------------------

def patch_wear_cn(smali_root: Path, user_sha1: str) -> None:
    log("Applying Wear OS China patches (10 patches)...")

    # 1. AndroidManifest.xml: add GET_ACCOUNTS for AccountManager fallback
    add_get_accounts_permission(
        smali_root / "AndroidManifest.xml",
        "Wear OS CN manifest: add GET_ACCOUNTS",
    )

    # 2. DefaultAppConfigChecker: replace official ClockWork SHA-1 with user's keystore SHA-1
    checker = find_unique_smali(
        smali_root,
        "DefaultAppConfigChecker",
        '"DefaultAppConfigChecker"',
        f'"{OFFICIAL_WEAR_CN_SHA1}"',
    )
    replace_exact(
        checker,
        f'const-string v0, "{OFFICIAL_WEAR_CN_SHA1}"',
        f'const-string v0, "{user_sha1}"',
        "DefaultAppConfigChecker: replace self-signature SHA-1",
    )

    # 3. WearSignatureVerifier (gtg): whitelist CN Wear OS, Pixel Watch, and Fitbit Bridge
    wsv = find_unique_smali(
        smali_root,
        "WearSignatureVerifier (CN)",
        '"WearSignatureVerifier"',
        '"com.google.android.wearable.app.cn"',
        '"Test-keys aren\\\'t accepted on this build."',
    )
    wsv_patch = f"""    const-string v0, "{WEAR_CN_PKG}"

    invoke-virtual {{v0, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-nez v0, :cond_pwcn_ok

    const-string v0, "{WATCH_PKG}"

    invoke-virtual {{v0, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-nez v0, :cond_pwcn_ok

    const-string v0, "{BRIDGE_PKG}"

    invoke-virtual {{v0, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_pwcn_orig

    :cond_pwcn_ok
    const/4 v0, 0x1

    return v0

    :cond_pwcn_orig"""
    patch_method_return_const(
        wsv,
        r"\.method public final [A-Za-z0-9_]+\(Ljava/lang/String;\)Z",
        wsv_patch,
        "WearSignatureVerifier: whitelist companion packages",
    )

    # 4. GoogleSignatureVerifier (ewu): whitelist CN Wear OS, Pixel Watch, and Fitbit Bridge
    gsv = find_unique_smali(
        smali_root,
        "GoogleSignatureVerifier",
        '"GoogleSignatureVerifier"',
        '"null pkg"',
        '"debuggable release cert app rejected"',
    )
    gsv_text = gsv.read_text(encoding="utf-8")
    # Find the ALLOWED static singleton class (Lewn;->a:Lewn;)
    m_res = re.search(
        r"\.method public final [A-Za-z0-9_]+\(Ljava/lang/String;ZZ\)(L[^;]+;)\n",
        gsv_text,
    )
    if not m_res:
        raise PatchError(f"[GoogleSignatureVerifier] Could not locate (String,Z,Z) verify method in {gsv.name}")
    res_type = m_res.group(1)
    gsv_target = "    :cond_0\n    if-nez p3, :cond_2"
    gsv_replacement = f"""    :cond_0
    const-string v2, "{WEAR_CN_PKG}"

    invoke-virtual {{v2, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-nez v2, :cond_pwcn_ewu_ok

    const-string v2, "{WATCH_PKG}"

    invoke-virtual {{v2, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-nez v2, :cond_pwcn_ewu_ok

    const-string v2, "{BRIDGE_PKG}"

    invoke-virtual {{v2, p1}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-eqz v2, :cond_pwcn_ewu_orig

    :cond_pwcn_ewu_ok
    sget-object v2, {res_type}->a:{res_type}

    return-object v2

    :cond_pwcn_ewu_orig
    if-nez p3, :cond_2"""
    replace_exact(gsv, gsv_target, gsv_replacement, "GoogleSignatureVerifier: whitelist companion packages")

    # 5. AppKey constructor (gtu): rewrite our signing digest to official Google/ClockWork/Fitbit digests
    appkey = find_unique_smali(
        smali_root,
        "AppKey",
        '"AppKey[%s,%s]"',
        '"signatureDigest is null or empty"',
    )
    ak_text = appkey.read_text(encoding="utf-8")
    m_cls = re.search(r"^\.class public final (L[^;]+;)", ak_text, re.M)
    if not m_cls:
        raise PatchError(f"[AppKey] Could not parse class descriptor in {appkey.name}")
    ak_cls = m_cls.group(1)
    # Locate the `if-nez v0, :cond_2` right before `invoke-static {}, L...;->h()Z`
    m_ak = re.search(
        r"(    if-nez v0, :cond_2\n\n(?:    \.line \d+\n)+    invoke-static \{\}, L[^;]+;->h\(\)Z)",
        ak_text,
    )
    if not m_ak:
        raise PatchError(f"[AppKey] Could not locate constructor injection anchor in {appkey.name}")
    ak_inject = f"""    if-nez v0, :cond_2

    const-string v0, "{BRIDGE_PKG}"

    invoke-virtual {{p1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_pwcn_check_sig

    const-string v0, "{BRIDGE_PKG}"

    iput-object v0, p0, {ak_cls}->c:Ljava/lang/String;

    const-string v0, "com.fitbit.FitbitMobile"

    iput-object v0, p0, {ak_cls}->b:Ljava/lang/String;

    const-string v0, "{OFFICIAL_FITBIT_LINEAGE_SHA1}"

    iput-object v0, p0, {ak_cls}->d:Ljava/lang/String;

    return-void

    :cond_pwcn_check_sig
    const-string v0, "{user_sha1}"

    invoke-virtual {{p2, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_pwcn_gtu_orig

    const-string v0, "{WATCH_PKG}"

    invoke-virtual {{p1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_pwcn_check_cn

    const-string p2, "{OFFICIAL_WATCH_SHA1}"

    goto :cond_pwcn_gtu_orig

    :cond_pwcn_check_cn
    const-string v0, "{WEAR_CN_PKG}"

    invoke-virtual {{p1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-nez v0, :cond_pwcn_rewrite_cn

    const-string v0, "com.google.android.wearable.app"

    invoke-virtual {{p1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_pwcn_gtu_orig

    :cond_pwcn_rewrite_cn
    const-string p2, "{OFFICIAL_WEAR_CN_SHA1}"

    :cond_pwcn_gtu_orig
""" + m_ak.group(1)[len("    if-nez v0, :cond_2\n") :]
    replace_exact(appkey, m_ak.group(1), ak_inject, "AppKey: rewrite digests to official identities")

    # 6. PhoneSwitchingFeature.enablePhoneSwitching (hzx.O()Z): force true
    # Locate via `putConfig: called with a migrating config but the feature is not enabled`
    hpo = find_unique_smali(
        smali_root,
        "WearableServiceStub putConfig",
        '"putConfig: called with a migrating config but the feature is not enabled"',
    )
    hpo_text = hpo.read_text(encoding="utf-8")
    m_ps = re.search(
        r"invoke-static \{\}, (L[^;]+;)->([A-Za-z0-9_]+)\(\)Z(?:\s|\.line \d+)+move-result [^\n]+(?:\s|\.line \d+)+if-nez [^\n]+(?:\s|\.line \d+)+const-string [^\n]+, \"putConfig: called with a migrating config",
        hpo_text,
    )
    if not m_ps:
        raise PatchError("[PhoneSwitchingFeature] Could not resolve enablePhoneSwitching method from putConfig")
    ps_cls = m_ps.group(1)[1:-1]
    ps_method = m_ps.group(2)
    ps_candidates = list(smali_root.glob(f"smali*/{ps_cls}.smali"))
    if len(ps_candidates) != 1:
        raise PatchError(f"[PhoneSwitchingFeature] Expected 1 file for {ps_cls}.smali, found {ps_candidates}")
    ps_file = ps_candidates[0]
    patch_method_return_const(
        ps_file,
        rf"\.method public static {re.escape(ps_method)}\(\)Z",
        "    const/4 v0, 0x1\n\n    return v0",
        f"PhoneSwitchingFeature.{ps_method}: force enablePhoneSwitching=true",
    )

    # 7 & 8. AccountMatchRecordPrvdr (jvq):
    #   7) q(): use AccountManager.getAccountsByType("com.google") instead of GMS account provider
    #   8) p(): skip Gaia ID lookup loop (IAuthManagerService$Stub is stripped in CN Wear OS)
    amrp = find_unique_smali(
        smali_root,
        "AccountMatchRecordPrvdr",
        '"AccountMatchRecordPrvdr"',
        '"Could not fetch account id for "',
        '"Get accounts failed."',
    )
    amrp_text = amrp.read_text(encoding="utf-8")

    # Patch 7: replace static `([Landroid/accounts/Account;)`: invoke-static {v0}, L...;->l(Landroid/content/Context;)[Landroid/accounts/Account;
    m_acc = re.search(
        r"(    invoke-static \{v0\}, L[^;]+;->[A-Za-z0-9_]+\(Landroid/content/Context;\)\[Landroid/accounts/Account;)",
        amrp_text,
    )
    if not m_acc:
        raise PatchError(f"[AccountMatchRecordPrvdr.q] Could not find GMS getAccounts call in {amrp.name}")
    replace_exact(
        amrp,
        m_acc.group(1),
        """    invoke-static {v0}, Landroid/accounts/AccountManager;->get(Landroid/content/Context;)Landroid/accounts/AccountManager;

    move-result-object v0

    const-string v1, "com.google"

    invoke-virtual {v0, v1}, Landroid/accounts/AccountManager;->getAccountsByType(Ljava/lang/String;)[Landroid/accounts/Account;""",
        "AccountMatchRecordPrvdr.q: use AccountManager directly",
    )

    # Patch 8: skip Gaia ID retry loop right before `const/4 v7, 0x3`
    amrp_text = amrp.read_text(encoding="utf-8")
    m_gaia = re.search(
        r"(    const/4 v6, 0x0\n\n(?:    \.line \d+\n)*    :cond_0\n    :goto_1\n    const/4 v7, 0x3\n\n(?:    \.line \d+\n)*    if-ge v6, v7, :cond_1)",
        amrp_text,
    )
    if not m_gaia:
        raise PatchError(f"[AccountMatchRecordPrvdr.p] Could not find Gaia ID lookup loop in {amrp.name}")
    replace_exact(
        amrp,
        m_gaia.group(1),
        m_gaia.group(1).replace("    const/4 v6, 0x0\n", "    const/4 v6, 0x0\n\n    goto :cond_1\n", 1),
        "AccountMatchRecordPrvdr.p: skip stripped IAuthManagerService Gaia lookup",
    )

    # 9. Wear_Transport (hbr): skip unexported GMS AccountMatchingActivity loading_fragment launch
    hbr = find_unique_smali(
        smali_root,
        "Wear_Transport loading_fragment",
        '"doMigrationAccountMatchAndCompleteMigration(%s)"',
        '"loading_fragment"',
    )
    hbr_text = hbr.read_text(encoding="utf-8")
    m_load = re.search(
        r"(    (:cond_\w+)\n    if-nez v\d+, (:cond_\w+)\n\n(?:    \.line \d+\n)+    invoke-static \{v\d+\}, L[^;]+;->F\(Ljava/lang/Object;\)V\n\n(?:    \.line \d+\n)+    const-string v\d+, \"loading_fragment\")",
        hbr_text,
    )
    if not m_load:
        raise PatchError(f"[Wear_Transport] Could not locate loading_fragment launch block in {hbr.name}")
    block = m_load.group(1)
    lbl_start = m_load.group(2)
    lbl_skip = m_load.group(3)
    replace_exact(
        hbr,
        block,
        block.replace(f"    {lbl_start}\n", f"    {lbl_start}\n    goto {lbl_skip}\n\n", 1),
        "Wear_Transport: skip unexported GMS loading_fragment Activity",
    )

    # 10. Account-mismatch UI callback (hcn): abort mismatch UI and continue migration unconditionally
    hcn = find_unique_smali(
        smali_root,
        "AccountMatching sign_in_fragment callback",
        '"sign_in_fragment"',
        '"com.google.android.gms.wearable.node.accountmatching.ui.SignInAccounts"',
    )
    hcn_text = hcn.read_text(encoding="utf-8")
    # Extract the outer handler/controller types dynamically from the method body
    m_hcn = re.search(
        r"(    :cond_1\n    new-instance v0, L[^;]+;\n\n(?:    \.line \d+\n)+    check-cast v2, (L[^;]+;)\n\n(?:    \.line \d+\n)+    invoke-direct \{v0, v2\}, L[^;]+;-><init>\(L[^;]+;\)V\n\n(?:    \.line \d+\n)+    iget-object v1, v2, L[^;]+;->c:(L[^;]+;))",
        hcn_text,
    )
    if not m_hcn:
        raise PatchError(f"[AccountMatching callback] Could not locate sign_in_fragment block in {hcn.name}")
    hcp_cls = m_hcn.group(2)
    hcq_cls = m_hcn.group(3)
    # Find the exception class taken by hcq.b(...) from hco ("No remote accounts have been received.")
    hco = find_unique_smali(smali_root, "AccountMatching CallbackBinder", '"No remote accounts have been received."')
    m_hch = re.search(
        r"new-instance [^,]+, (L[^;]+;)(?:\s|\.line \d+)+const-string [^,]+, \"No remote accounts have been received\.\"",
        hco.read_text(encoding="utf-8"),
    )
    if not m_hch:
        raise PatchError(f"[AccountMatching callback] Could not resolve AccountMatchException class in {hco.name}")
    hch_cls = m_hch.group(1)
    hcn_replacement = f"""    :cond_1
    check-cast v2, {hcp_cls}

    iget-object p1, v2, {hcp_cls}->c:{hcq_cls}

    new-instance v0, {hch_cls}

    const-string v1, "skip_unexported_ui"

    invoke-direct {{v0, v1}}, {hch_cls}-><init>(Ljava/lang/String;)V

    invoke-virtual {{p1, v0}}, {hcq_cls}->b({hch_cls})V

    return-void

""" + m_hcn.group(1)[len("    :cond_1\n") :]
    replace_exact(hcn, m_hcn.group(1), hcn_replacement, "AccountMatching callback: skip unexported sign_in_fragment UI")


# ---------------------------------------------------------------------------
# Patch set 2: Google Pixel Watch (com.google.android.apps.wear.companion)
# ---------------------------------------------------------------------------

def patch_pixel_watch(smali_root: Path) -> None:
    log("Applying Google Pixel Watch patches (10 patches)...")

    # 1. AndroidManifest.xml: add GET_ACCOUNTS
    add_get_accounts_permission(
        smali_root / "AndroidManifest.xml",
        "Pixel Watch manifest: add GET_ACCOUNTS",
    )

    # 2. WearSignatureVerifier (tfg): force China Mode (return true)
    tfg = find_unique_smali(
        smali_root,
        "Pixel Watch WearSignatureVerifier",
        '"WearSignatureVerifier"',
        '"com.google.android.wearable.app.cn"',
        '"Test-keys aren\\\'t accepted on this build."',
    )
    patch_method_return_const(
        tfg,
        r"\.method public final [A-Za-z0-9_]+\(\)Z",
        "    const/4 v0, 0x1\n\n    return v0",
        "WearSignatureVerifier: force China Mode=true",
    )

    # 3. ChinaPersistentServiceStep (aawv): mark unavailable (fixes Unsupported step crash)
    cps = find_unique_smali(
        smali_root,
        "ChinaPersistentServiceStep",
        '"ChinaPersistentServiceStep(available="',
    )
    patch_method_return_const(
        cps,
        r"\.method public final e\(\)Z",
        "    const/4 v0, 0x0\n\n    return v0",
        "ChinaPersistentServiceStep: mark unavailable (fix crash)",
    )

    # 4. TermsOfServiceSetupStep (abfg): mark unavailable (skips unsupported GMS tx=96)
    tos1 = find_unique_smali(
        smali_root,
        "TermsOfServiceSetupStep",
        '"TermsOfServiceSetupStep(available="',
    )
    patch_method_return_const(
        tos1,
        r"\.method public final e\(\)Z",
        "    const/4 v0, 0x0\n\n    return v0",
        "TermsOfServiceSetupStep: mark unavailable",
    )

    # 5. SecondaryTermsOfServiceSetupStep (abff): mark unavailable
    tos2 = find_unique_smali(
        smali_root,
        "SecondaryTermsOfServiceSetupStep",
        '"SecondaryTermsOfServiceSetupStep(available="',
    )
    patch_method_return_const(
        tos2,
        r"\.method public final e\(\)Z",
        "    const/4 v0, 0x0\n\n    return v0",
        "SecondaryTermsOfServiceSetupStep: mark unavailable",
    )

    # 6. RestrictedTermsOfServiceSetupStep (abeg): mark unavailable
    tos3 = find_unique_smali(
        smali_root,
        "RestrictedTermsOfServiceSetupStep",
        '"TermsOfServiceSetupStepRestrictedImpl(available="',
    )
    tos3_text = tos3.read_text(encoding="utf-8")
    m_tos3 = re.search(r"\.method public final e\(\)Z\n    \.locals (\d+)\n", tos3_text)
    if not m_tos3:
        raise PatchError(f"[RestrictedTermsOfServiceSetupStep] Could not find e()Z in {tos3.name}")
    reg = "p0" if int(m_tos3.group(1)) == 0 else "v0"
    patch_method_return_const(
        tos3,
        r"\.method public final e\(\)Z",
        f"    const/4 {reg}, 0x0\n\n    return {reg}",
        "RestrictedTermsOfServiceSetupStep: mark unavailable",
    )

    # 7. Phone Switching feature check (aeor.by): return Boolean.TRUE
    ps_gate = find_unique_smali(
        smali_root,
        "Phone Switching feature check",
        '"Phone Switching feature check call failed!"',
    )
    ps_text = ps_gate.read_text(encoding="utf-8")
    m_ps_method = re.search(
        r"\.method public final ([A-Za-z0-9_]+)\((L[^;]+;)\)Ljava/lang/Object;\n    \.locals \d+\n(?:(?!\.end method)[\s\S])*?\"Phone Switching feature check call failed!\"",
        ps_text,
    )
    if not m_ps_method:
        raise PatchError(f"[Phone Switching feature check] Could not locate method containing error string in {ps_gate.name}")
    ps_mname = m_ps_method.group(1)
    ps_arg = m_ps_method.group(2)
    patch_method_return_const(
        ps_gate,
        rf"\.method public final {re.escape(ps_mname)}\({re.escape(ps_arg)}\)Ljava/lang/Object;",
        "    sget-object v0, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;\n\n    return-object v0",
        f"PhoneSwitching feature check ({ps_mname}): force Boolean.TRUE",
    )

    # 8. OOBE step-list builder (aaua): pick global step list (includes PHONE_SWITCHING) instead of CN-only list
    builder = find_unique_smali(
        smali_root,
        "OOBE step-list builder",
        '"Can not add SECONDARY_TERMS_OF_SERVICE step if moveTosAfterAccountTransfer builder method is set."',
    )
    b_text = builder.read_text(encoding="utf-8")
    m_lists = re.search(
        r"(    if-eqz v4, (:cond_\w+)\n\n(?:    \.line \d+\n)+    sget-object v4, (L[^;]+;)->b:Ljava/util/List;\n\n(?:    \.line \d+\n)+    goto :goto_\w+\n\n(?:    \.line \d+\n)+    \2\n    sget-object v4, \3->a:Ljava/util/List;)",
        b_text,
    )
    if not m_lists:
        raise PatchError(f"[OOBE step-list builder] Could not locate CN/global step list branch in {builder.name}")
    list_cls = m_lists.group(3)
    replace_exact(
        builder,
        m_lists.group(1),
        m_lists.group(1).replace(
            f"sget-object v4, {list_cls}->b:Ljava/util/List;",
            f"sget-object v4, {list_cls}->a:Ljava/util/List;",
            1,
        ),
        "OOBE step-list builder: use full step list including PHONE_SWITCHING",
    )

    # 9. GoogleAuthClientWrapper.getAccounts (rtp): use AccountManager directly
    gacw = find_unique_smali(
        smali_root,
        "GoogleAuthClientWrapper",
        '"com/google/android/gms/auth/aang/migration/GoogleAuthClientWrapper"',
        '"Using GoogleAuthUtil for getAccounts for 1p app: %s"',
    )
    patch_method_return_const(
        gacw,
        r"\.method public final [A-Za-z0-9_]+\(Landroid/content/Context;\)\[Landroid/accounts/Account;",
        """    invoke-static {p1}, Landroid/accounts/AccountManager;->get(Landroid/content/Context;)Landroid/accounts/AccountManager;

    move-result-object v0

    const-string v1, "com.google"

    invoke-virtual {v0, v1}, Landroid/accounts/AccountManager;->getAccountsByType(Ljava/lang/String;)[Landroid/accounts/Account;

    move-result-object v0

    return-object v0""",
        "GoogleAuthClientWrapper.getAccounts: use AccountManager directly",
    )

    # 10. GoogleAuthUtil.getAccounts (rsk): use AccountManager directly
    gau = find_unique_smali(
        smali_root,
        "GoogleAuthUtil",
        '"com.google.android.gms.auth.accounts"',
        '"Null result from AccountChimeraContentProvider"',
    )
    patch_method_return_const(
        gau,
        r"\.method public static [A-Za-z0-9_]+\(Landroid/content/Context;\)\[Landroid/accounts/Account;",
        """    invoke-static {p0}, Landroid/accounts/AccountManager;->get(Landroid/content/Context;)Landroid/accounts/AccountManager;

    move-result-object v0

    const-string v1, "com.google"

    invoke-virtual {v0, v1}, Landroid/accounts/AccountManager;->getAccountsByType(Ljava/lang/String;)[Landroid/accounts/Account;

    move-result-object v0

    return-object v0""",
        "GoogleAuthUtil.getAccounts: use AccountManager directly",
    )


# ---------------------------------------------------------------------------
# Build, sign, pull, install commands
# ---------------------------------------------------------------------------

def decode_patch_build_sign(
    apk_path: Path,
    work_dir: Path,
    out_apk: Path,
    keystore: Path,
    alias: str,
    storepass: str,
    patch_fn,
    env: dict[str, str],
) -> None:
    apktool = find_tool("apktool", env)
    zipalign = find_tool("zipalign", env)
    apksigner = find_tool("apksigner", env)

    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.parent.mkdir(parents=True, exist_ok=True)
    out_apk.parent.mkdir(parents=True, exist_ok=True)

    log(f"Decoding {apk_path.name} with apktool...")
    run([apktool, "d", "-f", str(apk_path), "-o", str(work_dir)], env=env)

    patch_fn(work_dir)

    unsigned_apk = out_apk.with_name(out_apk.stem + "-unsigned.apk")
    aligned_apk = out_apk.with_name(out_apk.stem + "-aligned.apk")

    log(f"Rebuilding {out_apk.name} with apktool...")
    run([apktool, "b", str(work_dir), "-o", str(unsigned_apk)], env=env)

    log(f"Aligning {out_apk.name}...")
    run([zipalign, "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)], env=env)

    log(f"Signing {out_apk.name}...")
    run(
        [
            apksigner,
            "sign",
            "--ks", str(keystore),
            "--ks-key-alias", alias,
            "--ks-pass", f"pass:{storepass}",
            "--key-pass", f"pass:{storepass}",
            "--out", str(out_apk),
            str(aligned_apk),
        ],
        env=env,
    )
    run([apksigner, "verify", "--print-certs", str(out_apk)], env=env, capture=True)
    unsigned_apk.unlink(missing_ok=True)
    aligned_apk.unlink(missing_ok=True)
    log(f"Built & verified: {out_apk}")


def pull_apks(orig_dir: Path, env: dict[str, str], port: Optional[int], serial: Optional[str]) -> tuple[Path, Path]:
    adb = adb_base_cmd(env, port, serial)
    orig_dir.mkdir(parents=True, exist_ok=True)
    pulled: dict[str, Path] = {}
    for pkg, filename in (
        (WATCH_PKG, "pixel-watch-stock.apk"),
        (WEAR_CN_PKG, "wear-os-cn-stock.apk"),
    ):
        out = run(adb + ["shell", "pm", "path", pkg], env=env, capture=True).strip()
        lines = [ln.removeprefix("package:").strip() for ln in out.splitlines() if ln.startswith("package:")]
        if not lines:
            raise RuntimeError(f"Package '{pkg}' is not installed on the connected phone.")
        if len(lines) > 1:
            raise RuntimeError(
                f"Package '{pkg}' is installed as split APKs ({len(lines)} files). "
                "Please install/supply a single universal APK instead."
            )
        dest = orig_dir / filename
        log(f"Pulling {pkg} -> {dest}")
        run(adb + ["pull", lines[0], str(dest)], env=env)
        pulled[pkg] = dest
    return pulled[WATCH_PKG], pulled[WEAR_CN_PKG]


def install_apks(
    wear_cn_apk: Path,
    watch_apk: Path,
    env: dict[str, str],
    port: Optional[int],
    serial: Optional[str],
    skip_uninstall: bool,
) -> None:
    adb = adb_base_cmd(env, port, serial)
    if not skip_uninstall:
        for pkg in (WATCH_PKG, WEAR_CN_PKG):
            log(f"Uninstalling stock {pkg} (if installed)...")
            subprocess.run(adb + ["uninstall", pkg], env=env)

    log("Installing patched Wear OS China APK (confirm USB prompt on phone if shown)...")
    run(adb + ["install", "-r", "--no-incremental", "-g", str(wear_cn_apk)], env=env)
    log("Installing patched Pixel Watch APK (confirm USB prompt on phone if shown)...")
    run(adb + ["install", "-r", "--no-incremental", "-g", str(watch_apk)], env=env)

    log("Granting GET_ACCOUNTS and whitelisting background services...")
    shell_cmd = (
        f"cmd deviceidle tempwhitelist -d 300000 {WEAR_CN_PKG}; "
        f"cmd deviceidle tempwhitelist -d 300000 {WATCH_PKG}; "
        f"pm grant {WEAR_CN_PKG} android.permission.GET_ACCOUNTS 2>/dev/null || true; "
        f"pm grant {WATCH_PKG} android.permission.GET_ACCOUNTS 2>/dev/null || true"
    )
    run(adb + ["shell", shell_cmd], env=env)
    log("Installation complete! Open Wear OS China once (tap Agree), then follow the README transfer steps.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Patch Google Pixel Watch + Wear OS China APKs for unrooted China-ROM Android phones."
    )
    parser.add_argument("--adb-port", type=int, default=None, help="Optional ADB server port (e.g. 5041)")
    parser.add_argument("--serial", type=str, default=None, help="Optional ADB device serial")
    parser.add_argument("--workdir", type=Path, default=Path("work"), help="Working directory for apktool trees")
    parser.add_argument("--outdir", type=Path, default=Path("out"), help="Output directory for signed APKs")
    parser.add_argument("--origdir", type=Path, default=Path("orig"), help="Directory for pulled stock APKs")
    parser.add_argument("--keystore", type=Path, default=Path("keys/pwcn.jks"), help="Local signing keystore path")
    parser.add_argument("--alias", type=str, default="pwcn", help="Keystore key alias")
    parser.add_argument("--storepass", type=str, default="pwcn1234", help="Keystore password")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pull", help="Pull stock Pixel Watch + Wear OS China APKs from connected phone via ADB")

    p_build = sub.add_parser("build", help="Patch, rebuild, align, and sign both APKs")
    p_build.add_argument("--watch", type=Path, help="Path to stock Google Pixel Watch APK")
    p_build.add_argument("--wear-cn", type=Path, help="Path to stock Wear OS by Google China APK")

    p_inst = sub.add_parser("install", help="Install the built signed APKs onto connected phone via ADB")
    p_inst.add_argument("--skip-uninstall", action="store_true", help="Skip uninstalling existing packages first (update in place)")

    p_all = sub.add_parser("all", help="Run pull -> build -> install end-to-end")
    p_all.add_argument("--skip-uninstall", action="store_true", help="Skip uninstalling existing packages first")

    args = parser.parse_args()
    env = build_tool_env()

    wear_cn_out = args.outdir / "wear-os-cn-patched-signed.apk"
    watch_out = args.outdir / "pixel-watch-patched-signed.apk"

    if args.command == "pull":
        pull_apks(args.origdir, env, args.adb_port, args.serial)
        return 0

    if args.command in ("build", "all"):
        if args.command == "all":
            watch_in, wear_cn_in = pull_apks(args.origdir, env, args.adb_port, args.serial)
        else:
            watch_in = args.watch or (args.origdir / "pixel-watch-stock.apk")
            wear_cn_in = args.wear_cn or (args.origdir / "wear-os-cn-stock.apk")
        for p in (watch_in, wear_cn_in):
            if not p.is_file():
                raise FileNotFoundError(f"Input APK not found: {p}")

        user_sha1 = ensure_keystore(args.keystore, args.alias, args.storepass, env)

        decode_patch_build_sign(
            wear_cn_in,
            args.workdir / "wear-cn-smali",
            wear_cn_out,
            args.keystore,
            args.alias,
            args.storepass,
            lambda d: patch_wear_cn(d, user_sha1),
            env,
        )
        decode_patch_build_sign(
            watch_in,
            args.workdir / "watch-smali",
            watch_out,
            args.keystore,
            args.alias,
            args.storepass,
            patch_pixel_watch,
            env,
        )

    if args.command in ("install", "all"):
        for p in (wear_cn_out, watch_out):
            if not p.is_file():
                raise FileNotFoundError(f"Built APK not found: {p} (run 'build' first)")
        install_apks(wear_cn_out, watch_out, env, args.adb_port, args.serial, args.skip_uninstall)

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"\n[pwcn] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
