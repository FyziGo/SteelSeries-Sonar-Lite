"""
Safe SteelSeries GG 126.0.0 Trimmer (ggez.db + surgical app.asar UI patch)
==========================================================================
1. ggez.db (NEVER touches database.db, where sonar=0 in GG 126.0.0):
   - Optional --disable-engine: disables 'engine' in ggez.db (removes
     SteelSeriesEngine.exe + SteelSeriesPrism.exe) and patches render/879.js
     to skip the EngineStarted, DeviceScan, and FETCH_DEVICES startup waits.
   - sub_apps: disables moments, threeDAT (Aim Tools), performanceCoach.
   - side_nav: keeps only sonar.
   - application_settings: enableAutomaticGameScanning = 'False'.

2. app.asar (in-place equal-length patch, zero repacking, factory backup):
   - Hides sidebar buttons: Engine, Moments, Aim Tools, Giveaways, News.
   - Hides the entire left sidebar (Sonar fills 100% width; pass --keep-sidebar
     to keep the narrow Sonar-only sidebar with the Settings button).
   - Settings cleanup: hides "My Account" tab (keeps Sonar Shortcuts & Overlays
     visible) and hides the "Log out" button.
   - Promo cleanup: skips fetching and rendering Sonar's Contentful InAppToast.
   - Redirects Home (/home), News (/news/*), Giveaways (/giveaways/*), and
     fallback (*) directly to Sonar.
   - Login wall: getIsLoggedIn selector always returns true and
     getIsLoginSkipped always returns false. The route guard and startup
     saga then never redirect to the sign-in screen, and the Sonar page
     shows the real mixer instead of the "login skipped" splash promo
     (isLoginSkipped=true is guest mode, where Sonar itself is locked).
     Pair with --unlink-account so the core also sees a local guest user.

Backups created automatically (first run):
   - C:\\ProgramData\\SteelSeries\\GG\\db\\ggez.db.factory.bak
   - C:\\Program Files\\SteelSeries\\GG\\resources\\app.asar.factory.bak

Usage:
  python trim_gg.py --status
  python trim_gg.py --apply [--keep-sidebar] [--disable-engine] [--keep-nav] [--skip-ui-patch] [--unlink-account] [--block-network] [--keep-updates]
  python trim_gg.py --block-network
  python trim_gg.py --unblock-network
  python trim_gg.py --disable-updates
  python trim_gg.py --enable-updates
  python trim_gg.py --restore
"""

import argparse
import ctypes
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys

PROGRAM_DATA = os.environ.get("ProgramData", r"C:\ProgramData")
GGEZ_DB = os.path.join(PROGRAM_DATA, "SteelSeries", "GG", "db", "ggez.db")
GGEZ_BAK = GGEZ_DB + ".factory.bak"

DATABASE_DB = os.path.join(PROGRAM_DATA, "SteelSeries", "GG", "db", "database.db")
DATABASE_BAK = DATABASE_DB + ".factory.bak"

ASAR_PATH = r"C:\Program Files\SteelSeries\GG\resources\app.asar"
ASAR_BAK = ASAR_PATH + ".factory.bak"

GG_ROOT = r"C:\Program Files\SteelSeries\GG"
FW_GROUP = "SteelSeries-GG-Offline"
UPDATE_FW_GROUP = "SteelSeries-GG-NoUpdates"
UPDATE_SERVICE_NAME = "SteelSeriesGGUpdateServiceProxy"

NETWORK_BLOCK_EXES = [
    r"SteelSeriesGG.exe",
    r"SteelSeriesGGClient.exe",
    r"SteelSeriesGGEZ.exe",
    r"apps\engine\SteelSeriesEngine.exe",
    r"apps\engine\SSOverlay.exe",
    r"apps\engine\prism\SteelSeriesPrism.exe",
    r"apps\engine\engineApps\audiovisualizer\AudioSync.exe",
    r"apps\engine\engineApps\discord\gamesense-discord-x64.exe",
    r"apps\engine\engineApps\now-playing\now-playing.exe",
    r"apps\sonar\SteelSeriesSonar.exe",
    r"apps\moments\SteelSeriesMoments.exe",
    r"apps\moments\SteelSeriesCaptureSvc.exe",
    r"apps\moments\crashpad_handler.exe",
    r"apps\performanceCoach\SteelSeriesPerformanceCoachLauncher.exe",
    r"apps\threeDAT\SteelSeries3DATLauncher.exe",
    r"cvgamesense\SteelSeriesCVGameSense.exe",
]

UPDATE_EXES = [
    r"updateService\SteelSeriesGGUpdateService.exe",
    r"updateService\SteelSeriesGGUpdateServiceProxy.exe",
]


def is_admin():
    """True on non-Windows; on Windows, whether the process is elevated."""
    if os.name != "nt":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def pad_to(target_bytes, new_bytes):
    if len(new_bytes) > len(target_bytes):
        raise ValueError(f"Replacement too long: {len(new_bytes)} > {len(target_bytes)}")
    return new_bytes + (b" " * (len(target_bytes) - len(new_bytes)))


def pad_comment(target_bytes, new_bytes):
    rem = len(target_bytes) - len(new_bytes)
    if rem == 0:
        return new_bytes
    if rem < 4:
        return pad_to(target_bytes, new_bytes)
    return new_bytes + b"/*" + (b" " * (rem - 4)) + b"*/"


def build_ui_patches(hide_sidebar=True):
    old_sme = b"t?I.NEWS:e===ui.P.QUICKSET?I.QUICKSET:I.NEWS"
    old_fallback = (
        b'i.createElement(h.qh,{path:"engine",element:null}),'
        b'i.createElement(h.qh,{path:"*",element:i.createElement(h.C5,{to:I.NEWS})})'
    )
    new_fallback = b'i.createElement(h.qh,{path:"*",element:i.createElement(h.C5,{to:I.SONAR})})'

    old_news_route = b'i.createElement(h.qh,{path:"news/*",element:i.createElement(EK,null)})'
    new_news_route = b'i.createElement(h.qh,{path:"news/*",element:i.createElement(Zye)})'

    old_giveaways_route = (
        b'i.createElement(h.qh,{path:"giveaways/*",element:i.createElement(GW,{showNewsletterSubscribe:!1})})'
    )
    new_giveaways_route = b'i.createElement(h.qh,{path:"giveaways/*",element:i.createElement(Zye)})'

    old_settings_filter = (
        b"if(e.requireLoggedIn&&!n)return null;if(e.windowsOnly&&(0,m.cX)())return null;"
    )
    new_settings_filter = (
        b"if(e.key===fa.SettingsPage.MyAccount||e.windowsOnly&&(0,m.cX)())return null;"
    )

    old_settings_logout = (
        b'C,n&&i.createElement(i.Fragment,null,i.createElement(gh,null),i.createElement(g.LpM,{selected:!1,onClick:()=>f(!0),"data-test-id":"settings-logout"}'
    )
    new_settings_logout = (
        b'C,!1&&i.createElement(i.Fragment,null,i.createElement(gh,null),i.createElement(g.LpM,{selected:0,onClick:()=>f(!0),"data-test-id":"settings-logout"}'
    )

    patches = [
        (
            "Hide Engine from sidebar",
            b'S&&s.push(i.createElement(CMe,{key:"ENGINE"}',
            b'0&&s.push(i.createElement(CMe,{key:"ENGINE"}',
        ),
        (
            "Hide Moments from sidebar",
            b'_&&s.push(i.createElement(CMe,{"data-test-id":"moments-nav",key:"MOMENTS"}',
            b'0&&s.push(i.createElement(CMe,{"data-test-id":"moments-nav",key:"MOMENTS"}',
        ),
        (
            "Hide Aim Tools from sidebar",
            b'x&&s.push(i.createElement(CMe,{"data-test-id":"aimtools-nav",key:"AIMTOOLS"}',
            b'0&&s.push(i.createElement(CMe,{"data-test-id":"aimtools-nav",key:"AIMTOOLS"}',
        ),
        (
            "Hide Giveaways from sidebar",
            b'E&&s.push(i.createElement(CMe,{key:"GIVEAWAYS"}',
            b'0&&s.push(i.createElement(CMe,{key:"GIVEAWAYS"}',
        ),
        (
            "Hide News from sidebar",
            b'w&&s.push(i.createElement(CMe,{key:"NEWS"}',
            b'0&&s.push(i.createElement(CMe,{key:"NEWS"}',
        ),
        (
            "Logged in (no account wall)",
            b"getIsLoggedIn:e=>e.loggedIn",
            pad_to(
                b"getIsLoggedIn:e=>e.loggedIn",
                b"getIsLoggedIn:e=>!0",
            ),
        ),
        (
            "Login not skipped (Sonar splash off)",
            b"getIsLoginSkipped:e=>e.loginSkipped",
            pad_to(
                b"getIsLoginSkipped:e=>e.loginSkipped",
                b"getIsLoginSkipped:e=>!1",
            ),
        ),
        (
            "Hide My Account tab in Settings",
            old_settings_filter,
            pad_to(old_settings_filter, new_settings_filter),
        ),
        (
            "Hide Log out button in Settings",
            old_settings_logout,
            new_settings_logout,
        ),
        (
            "Disable Sonar InAppToast fetch (Contentful promo)",
            b"o&&(v(),f(),$(a))",
            b"o&&(v(),0  ,$(a))",
        ),
        (
            "Hide Sonar InAppToast promo popup",
            b"ne&&!ie&&oe&&i.createElement(Hye",
            b"!1&&!ie&&oe&&i.createElement(Hye",
        ),
        (
            "Home redirect -> Sonar",
            old_sme,
            pad_comment(old_sme, b"I.SONAR"),
        ),
        (
            "Fallback route (*) -> Sonar",
            old_fallback,
            pad_comment(old_fallback, new_fallback),
        ),
        (
            "News route -> Sonar",
            old_news_route,
            pad_to(old_news_route, new_news_route),
        ),
        (
            "Giveaways route -> Sonar",
            old_giveaways_route,
            pad_to(old_giveaways_route, new_giveaways_route),
        ),
    ]

    if hide_sidebar:
        old_grid = b"grid-template-columns: ${({theme:e})=>e.sidebarNarrowWidth}px 1fr;"
        new_grid = b"grid-template-columns: 0px 1fr;"
        old_sb = b"grid-area: sidebar;"
        new_sb = b"display: none;"
        patches.extend(
            [
                ("Collapse sidebar column to 0px", old_grid, pad_to(old_grid, new_grid)),
                ("Hide entire left sidebar", old_sb, pad_to(old_sb, new_sb)),
            ]
        )

    return patches


def safe_backup_db(src_path, dst_path):
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    dst = sqlite3.connect(dst_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def ensure_factory_backup_db():
    if not os.path.isfile(GGEZ_BAK):
        safe_backup_db(GGEZ_DB, GGEZ_BAK)
        print(f"[+] Created DB factory backup: {GGEZ_BAK}")
    else:
        print(f"[*] Using existing DB factory backup: {GGEZ_BAK}")


def build_285_patches():
    return [
        (
            "Logged in in render/285.js (no startup /login redirect)",
            b"getIsLoggedIn:e=>e.loggedIn",
            pad_to(
                b"getIsLoggedIn:e=>e.loggedIn",
                b"getIsLoggedIn:e=>!0",
            ),
        ),
        (
            "Login not skipped in render/285.js (Sonar splash off)",
            b"getIsLoginSkipped:e=>e.loginSkipped",
            pad_to(
                b"getIsLoginSkipped:e=>e.loginSkipped",
                b"getIsLoginSkipped:e=>!1",
            ),
        ),
    ]


def build_engine_bypass_patches():
    old_engine_wait = (
        b"let w=yield(0,a.s)(i);for(;w.payload.app!==f.O.Engine||!w.payload.isEnabled;)w=yield(0,a.s)(i);"
    )
    old_device_wait = (
        b"let C=yield(0,a.s)(u);for(;!C.startupAllowed;)C=yield(0,a.s)(u);"
    )
    old_fetch_devices_wait = (
        b"function*w(){(yield(0,n.Lt)(l.xF))||(yield(0,n.s)([g,f]))}"
    )
    return [
        (
            "Skip EngineStarted wait (render/879.js)",
            old_engine_wait,
            pad_comment(old_engine_wait, b""),
        ),
        (
            "Skip DeviceScan startupAllowed wait (render/879.js)",
            old_device_wait,
            pad_comment(old_device_wait, b""),
        ),
        (
            "Skip FETCH_DEVICES wait in X.HG (render/879.js)",
            old_fetch_devices_wait,
            pad_comment(old_fetch_devices_wait, b"function*w(){}"),
        ),
    ]


def build_main_patches():
    old_core_check = (
        b'async function c(){return(0,o.isMac)()?r("SteelSeriesEngine"):r("SteelSeriesEngine.exe")}'
    )
    return [
        (
            "Skip SteelSeriesEngine tasklist check (no GGEZ relaunch)",
            old_core_check,
            pad_comment(old_core_check, b"async function c(){return!0}"),
        ),
    ]


def get_asar_file_range(path, *parts):
    with open(path, "rb") as f:
        _, hdr_total, _, json_len = struct.unpack("<IIII", f.read(16))
        hdr = json.loads(f.read(json_len).decode("utf-8"))
        base_off = 8 + hdr_total
        node = hdr
        for part in parts:
            node = node["files"][part]
        return base_off + int(node["offset"]), int(node["size"])


def get_asar_render_index_range(path):
    return get_asar_file_range(path, "render", "index.js")


def patch_asar(hide_sidebar=True, disable_engine_wait=False):
    if not os.path.isfile(ASAR_PATH):
        print(f"[!] app.asar not found at {ASAR_PATH}")
        return False

    if not os.path.isfile(ASAR_BAK):
        shutil.copy2(ASAR_PATH, ASAR_BAK)
        print(f"[+] Created app.asar factory backup: {ASAR_BAK}")
    else:
        print(f"[*] Using existing app.asar factory backup: {ASAR_BAK}")

    patches = build_ui_patches(hide_sidebar=hide_sidebar)
    offset, size = get_asar_render_index_range(ASAR_BAK)
    with open(ASAR_BAK, "rb") as f:
        f.seek(offset)
        js = f.read(size)

    applied = 0
    for label, old, new in patches:
        assert len(old) == len(new), f"Length mismatch for {label}: {len(old)} != {len(new)}"
        cnt = js.count(old)
        if cnt == 1:
            js = js.replace(old, new, 1)
            applied += 1
            print(f"  [+] {label}")
        else:
            print(f"  [!] Skipped '{label}' (expected 1 match, found {cnt})")

    if applied == 0:
        print("[!] No UI patches matched this GG version.")
        return False

    shutil.copy2(ASAR_BAK, ASAR_PATH)
    with open(ASAR_PATH, "r+b") as f:
        f.seek(offset)
        f.write(js)

    print(f"[+] Patched {applied}/{len(patches)} UI items in render/index.js (identical file size & offsets).")

    p285 = build_285_patches()
    off285, size285 = get_asar_file_range(ASAR_BAK, "render", "285.js")
    with open(ASAR_BAK, "rb") as f:
        f.seek(off285)
        js285 = f.read(size285)
    applied285 = 0
    for label, old, new in p285:
        assert len(old) == len(new), f"Length mismatch for {label}: {len(old)} != {len(new)}"
        cnt = js285.count(old)
        if cnt == 1:
            js285 = js285.replace(old, new, 1)
            applied285 += 1
            print(f"  [+] {label}")
        else:
            print(f"  [!] Skipped '{label}' (expected 1 match, found {cnt})")
    if applied285 > 0:
        with open(ASAR_PATH, "r+b") as f:
            f.seek(off285)
            f.write(js285)
        print(f"[+] Patched {applied285}/{len(p285)} login selector(s) in render/285.js.")

    if disable_engine_wait:
        e_patches = build_engine_bypass_patches()
        e_off, e_size = get_asar_file_range(ASAR_BAK, "render", "879.js")
        with open(ASAR_BAK, "rb") as f:
            f.seek(e_off)
            e_js = f.read(e_size)
        e_applied = 0
        for label, old, new in e_patches:
            assert len(old) == len(new), f"Length mismatch for {label}: {len(old)} != {len(new)}"
            cnt = e_js.count(old)
            if cnt == 1:
                e_js = e_js.replace(old, new, 1)
                e_applied += 1
                print(f"  [+] {label}")
            else:
                print(f"  [!] Skipped '{label}' (expected 1 match, found {cnt})")
        if e_applied > 0:
            with open(ASAR_PATH, "r+b") as f:
                f.seek(e_off)
                f.write(e_js)
            print(f"[+] Patched {e_applied}/{len(e_patches)} startup wait items in render/879.js.")
        if e_applied != len(e_patches):
            print("[!] Warning: not all Engine startup waits matched; UI may stall if Engine is disabled.")

        m_patches = build_main_patches()
        m_off, m_size = get_asar_file_range(ASAR_BAK, "main", "index.js")
        with open(ASAR_BAK, "rb") as f:
            f.seek(m_off)
            m_js = f.read(m_size)
        m_applied = 0
        for label, old, new in m_patches:
            assert len(old) == len(new), f"Length mismatch for {label}: {len(old)} != {len(new)}"
            cnt = m_js.count(old)
            if cnt == 1:
                m_js = m_js.replace(old, new, 1)
                m_applied += 1
                print(f"  [+] {label}")
            else:
                print(f"  [!] Skipped '{label}' (expected 1 match, found {cnt})")
        if m_applied > 0:
            with open(ASAR_PATH, "r+b") as f:
                f.seek(m_off)
                f.write(m_js)
            print(f"[+] Patched {m_applied}/{len(m_patches)} item(s) in main/index.js.")

    return True


def restore_asar():
    if not os.path.isfile(ASAR_BAK):
        print(f"[-] No app.asar backup found at {ASAR_BAK}")
        return False
    shutil.copy2(ASAR_BAK, ASAR_PATH)
    print(f"[+] Restored app.asar from {ASAR_BAK}")
    return True


def check_asar_status():
    if not os.path.isfile(ASAR_PATH):
        print("app.asar: NOT FOUND")
        return
    patches = build_ui_patches(hide_sidebar=True)
    offset, size = get_asar_render_index_range(ASAR_PATH)
    with open(ASAR_PATH, "rb") as f:
        f.seek(offset)
        js = f.read(size)
    patched = sum(1 for _, _, new in patches if js.count(new) == 1)
    p285 = build_285_patches()
    off285, size285 = get_asar_file_range(ASAR_PATH, "render", "285.js")
    with open(ASAR_PATH, "rb") as f:
        f.seek(off285)
        js285 = f.read(size285)
    patched285 = sum(1 for _, _, new in p285 if js285.count(new) == 1)
    e_patches = build_engine_bypass_patches()
    e_off, e_size = get_asar_file_range(ASAR_PATH, "render", "879.js")
    with open(ASAR_PATH, "rb") as f:
        f.seek(e_off)
        e_js = f.read(e_size)
    e_patched = sum(1 for _, _, new in e_patches if e_js.count(new) == 1)
    m_patches = build_main_patches()
    m_off, m_size = get_asar_file_range(ASAR_PATH, "main", "index.js")
    with open(ASAR_PATH, "rb") as f:
        f.seek(m_off)
        m_js = f.read(m_size)
    m_patched = sum(1 for _, _, new in m_patches if m_js.count(new) == 1)
    print("\n=== app.asar UI patch ===")
    print(f"  render/index.js rules: {patched}/{len(patches)}")
    print(f"  render/285.js (login bypass): {patched285}/{len(p285)}")
    print(f"  render/879.js (Engine bypass): {e_patched}/{len(e_patches)}")
    print(f"  main/index.js (no GGEZ relaunch): {m_patched}/{len(m_patches)}")
    print(f"  Factory backup present: {os.path.isfile(ASAR_BAK)}")


def unlink_account_local():
    if not os.path.isfile(DATABASE_DB):
        print(f"[!] database.db not found at {DATABASE_DB}")
        return False

    if not os.path.isfile(DATABASE_BAK):
        safe_backup_db(DATABASE_DB, DATABASE_BAK)
        print(f"[+] Created database.db factory backup: {DATABASE_BAK}")
    else:
        print(f"[*] Using existing database.db factory backup: {DATABASE_BAK}")

    con = sqlite3.connect(DATABASE_DB, timeout=10)
    cur = con.cursor()
    try:
        cur.execute("DELETE FROM user_tokens")
        cur.execute("DELETE FROM users")
        cur.execute(
            """
            INSERT INTO users (
                id, uuid, name, email, avatar_small_url, username, discriminator,
                verified_at, created_at, updated_at, is_current, login_skipped_at, is_username_changed
            ) VALUES (
                1, '00000000-0000-0000-0000-000000000000', 'Sonar', '', '', 'Sonar', '0000',
                '0001-01-01 00:00:00+00:00',
                strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'),
                strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'),
                1,
                strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'),
                0
            )
            """
        )
        con.commit()
        print("[+] Unlinked SteelSeries account: cleared user_tokens & set local guest 'Sonar' (loginSkipped=true).")
        print("[*] Note: database.db sub_apps table was NOT modified.")
        return True
    except Exception as e:
        con.rollback()
        print(f"[!] Failed to unlink account in database.db: {e}")
        return False
    finally:
        con.close()


def check_account_status():
    if not os.path.isfile(DATABASE_DB):
        return
    con = sqlite3.connect(f"file:{DATABASE_DB}?mode=ro", uri=True)
    try:
        users = con.execute("SELECT id, name, username, is_current, login_skipped_at FROM users").fetchall()
        tok_cnt = con.execute("SELECT COUNT(*) FROM user_tokens").fetchone()[0]
        print("\n=== database.db: account ===")
        for u in users:
            print(f"  id={u[0]} name={u[1]!r} username={u[2]!r} current={u[3]} login_skipped_at={u[4]!r}")
        print(f"  user_tokens count: {tok_cnt}")
        print(f"  Factory backup present: {os.path.isfile(DATABASE_BAK)}")
    finally:
        con.close()


def _run_ps(script):
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _ps_quote(s):
    return "'" + s.replace("'", "''") + "'"


def _set_fw_block_group(group, rel_paths):
    exes = []
    for rel in rel_paths:
        full = os.path.join(GG_ROOT, rel)
        if os.path.isfile(full):
            exes.append((rel, full))
    if not exes:
        print(f"[!] No SteelSeries executables found under {GG_ROOT} for group {group}")
        return False, 0

    # Idempotent: clear existing rules in this group first
    _run_ps(f"Get-NetFirewallRule -Group {_ps_quote(group)} -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue")

    cmds = []
    for rel, full in exes:
        name = f"{group}: {rel}"
        cmds.append(
            "New-NetFirewallRule "
            f"-DisplayName {_ps_quote(name)} "
            f"-Group {_ps_quote(group)} "
            "-Direction Outbound -Action Block -Profile Any -Enabled True "
            f"-Program {_ps_quote(full)} -ErrorAction Stop | Out-Null"
        )
    res = _run_ps("; ".join(cmds))
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        print(f"[!] Failed to create firewall rules ({group}): {err}")
        return False, 0
    return True, len(exes)


def _remove_fw_group(group):
    res = _run_ps(
        f"$r = Get-NetFirewallRule -Group {_ps_quote(group)} -ErrorAction SilentlyContinue; "
        "if ($r) { $n = ($r | Measure-Object).Count; $r | Remove-NetFirewallRule -ErrorAction Stop; Write-Output $n } "
        "else { Write-Output 0 }"
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        print(f"[!] Failed to remove firewall rules ({group}): {err}")
        return False
    cnt = (res.stdout or "0").strip()
    if cnt != "0":
        print(f"[+] Removed {cnt} firewall block rule(s) (group: {group}).")
    else:
        print(f"[-] No firewall block rules found (group: {group}).")
    return True


def _count_fw_group(group):
    res = _run_ps(
        f"$r = Get-NetFirewallRule -Group {_ps_quote(group)} -ErrorAction SilentlyContinue; "
        "if ($r) { ($r | Measure-Object).Count } else { 0 }"
    )
    if res.returncode != 0:
        return None
    return (res.stdout or "0").strip()


def block_network():
    ok, cnt = _set_fw_block_group(FW_GROUP, NETWORK_BLOCK_EXES)
    if not ok:
        return False
    print(f"[+] Blocked outbound internet for {cnt} SteelSeries executables (group: {FW_GROUP}).")
    print("[*] Localhost (127.0.0.1) IPC between Sonar and GGClient remains allowed by Windows Firewall.")
    return True


def unblock_network():
    return _remove_fw_group(FW_GROUP)


def disable_updates():
    res = _run_ps(
        f"$s = Get-Service -Name {_ps_quote(UPDATE_SERVICE_NAME)} -ErrorAction SilentlyContinue; "
        "if ($s) { "
        "  if ($s.Status -eq 'Running') { Stop-Service -Name $s.Name -Force -ErrorAction SilentlyContinue }; "
        "  Set-Service -Name $s.Name -StartupType Disabled -ErrorAction Stop; "
        "  Write-Output 'disabled' "
        "} else { Write-Output 'missing' }"
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        print(f"[!] Failed to disable service {UPDATE_SERVICE_NAME}: {err}")
        return False
    svc_state = (res.stdout or "").strip()
    if svc_state == "disabled":
        print(f"[+] Stopped and disabled service {UPDATE_SERVICE_NAME}.")
    else:
        print(f"[-] Service {UPDATE_SERVICE_NAME} not found (skipped).")

    ok, cnt = _set_fw_block_group(UPDATE_FW_GROUP, UPDATE_EXES)
    if not ok:
        return False
    print(f"[+] Blocked auto-update executables ({cnt} rule(s), group: {UPDATE_FW_GROUP}).")
    return True


def enable_updates():
    ok_fw = _remove_fw_group(UPDATE_FW_GROUP)
    res = _run_ps(
        f"$s = Get-Service -Name {_ps_quote(UPDATE_SERVICE_NAME)} -ErrorAction SilentlyContinue; "
        "if ($s) { "
        "  Set-Service -Name $s.Name -StartupType Manual -ErrorAction Stop; "
        "  Write-Output 'manual' "
        "} else { Write-Output 'missing' }"
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        print(f"[!] Failed to restore service {UPDATE_SERVICE_NAME}: {err}")
        return False
    svc_state = (res.stdout or "").strip()
    if svc_state == "manual":
        print(f"[+] Restored service {UPDATE_SERVICE_NAME} startup type to Manual.")
    else:
        print(f"[-] Service {UPDATE_SERVICE_NAME} not found (skipped).")
    return ok_fw


def check_network_status():
    cnt = _count_fw_group(FW_GROUP)
    print("\n=== Windows Firewall (offline block) ===")
    if cnt is None:
        print("  Status: unavailable")
        return
    print(f"  Active block rules ({FW_GROUP}): {cnt}/{len(NETWORK_BLOCK_EXES)}")


def check_updates_status():
    res = _run_ps(
        f"$s = Get-Service -Name {_ps_quote(UPDATE_SERVICE_NAME)} -ErrorAction SilentlyContinue; "
        "if ($s) { Write-Output ($s.StartType.ToString() + ' (' + $s.Status.ToString() + ')') } "
        "else { Write-Output 'not found' }"
    )
    svc_info = (res.stdout or "unavailable").strip() if res.returncode == 0 else "unavailable"
    cnt = _count_fw_group(UPDATE_FW_GROUP)
    fw_info = f"{cnt}/{len(UPDATE_EXES)}" if cnt is not None else "unavailable"
    print("\n=== Auto-update protection ===")
    print(f"  Service {UPDATE_SERVICE_NAME}: {svc_info}")
    print(f"  Update firewall rules ({UPDATE_FW_GROUP}): {fw_info}")


def show_status():
    if not os.path.isfile(GGEZ_DB):
        print(f"[!] ggez.db not found at {GGEZ_DB}")
        return
    con = sqlite3.connect(f"file:{GGEZ_DB}?mode=ro", uri=True)
    print("\n=== ggez.db: sub_apps ===")
    for name, en, auto, exe in con.execute(
        "SELECT name, is_enabled, auto_start, executable_name FROM sub_apps ORDER BY id"
    ).fetchall():
        print(f"  {name:<18} enabled={en} auto_start={auto} ({exe})")
    print("\n=== ggez.db: side_nav ===")
    for row in con.execute("SELECT name, order_index FROM side_nav ORDER BY order_index").fetchall():
        print(f"  [{row[1]}] {row[0]}")
    print("\n=== ggez.db: application_settings ===")
    for k, v in con.execute("SELECT key, value FROM application_settings").fetchall():
        print(f"  {k} = {v}")
    con.close()
    print(f"\nDB factory backup present: {os.path.isfile(GGEZ_BAK)}")
    check_account_status()
    check_asar_status()
    check_network_status()
    check_updates_status()


def apply_trim(keep_engine=True, keep_nav=False, skip_ui_patch=False, hide_sidebar=True, unlink_account=False):
    if not os.path.isfile(GGEZ_DB):
        print(f"[!] ggez.db not found at {GGEZ_DB}")
        return False

    ensure_factory_backup_db()

    con = sqlite3.connect(GGEZ_DB, timeout=10)
    cur = con.cursor()
    try:
        cur.execute("UPDATE sub_apps SET is_enabled = 1, auto_start = 1 WHERE name IN ('sonar', 'oldGG')")
        cur.execute(
            "UPDATE sub_apps SET is_enabled = 0, auto_start = 0 WHERE name IN ('moments', 'threeDAT', 'performanceCoach')"
        )
        if keep_engine:
            cur.execute("UPDATE sub_apps SET is_enabled = 1, auto_start = 1 WHERE name = 'engine'")
            print("[+] Kept 'engine' enabled in background (required for official GG UI).")
        else:
            cur.execute("UPDATE sub_apps SET is_enabled = 0, auto_start = 0 WHERE name = 'engine'")
            print("[+] Disabled 'engine' (SteelSeriesEngine + SteelSeriesPrism will not start).")

        cur.execute(
            "UPDATE application_settings SET value = 'False' WHERE key = 'enableAutomaticGameScanning'"
        )

        if not keep_nav:
            cur.execute("DELETE FROM side_nav WHERE name NOT IN ('sonar')")
            cur.execute("UPDATE side_nav SET order_index = 0 WHERE name = 'sonar'")
            print("[+] Trimmed ggez.db side_nav to: sonar")

        con.commit()
        print("[+] Trimmed ggez.db successfully (database.db left untouched).")
    except Exception as e:
        con.rollback()
        print(f"[!] Failed to trim ggez.db: {e}")
        return False
    finally:
        con.close()

    if unlink_account:
        unlink_account_local()

    if not skip_ui_patch:
        patch_asar(hide_sidebar=hide_sidebar, disable_engine_wait=not keep_engine)

    return True


def restore_factory():
    ok = False
    if os.path.isfile(GGEZ_BAK):
        safe_backup_db(GGEZ_BAK, GGEZ_DB)
        print(f"[+] Restored ggez.db from {GGEZ_BAK}")
        ok = True
    else:
        print(f"[-] No DB factory backup found at {GGEZ_BAK}")
    if os.path.isfile(DATABASE_BAK):
        safe_backup_db(DATABASE_BAK, DATABASE_DB)
        print(f"[+] Restored database.db from {DATABASE_BAK}")
        ok = True
    if restore_asar():
        ok = True
    unblock_network()
    enable_updates()
    return ok


def main():
    parser = argparse.ArgumentParser(description="Safe SteelSeries GG 126.0.0 Trimmer")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--keep-sidebar", action="store_true", help="Keep narrow sidebar (for Settings gear icon)")
    parser.add_argument("--disable-engine", action="store_true")
    parser.add_argument("--keep-engine", action="store_true")
    parser.add_argument("--keep-nav", action="store_true")
    parser.add_argument("--skip-ui-patch", action="store_true")
    parser.add_argument("--unlink-account", action="store_true", help="Clear tokens & set local guest user 'Sonar' (loginSkipped)")
    parser.add_argument("--block-network", action="store_true", help="Block outbound internet for SteelSeries GG executables via Windows Firewall")
    parser.add_argument("--unblock-network", action="store_true", help="Remove SteelSeries GG Windows Firewall block rules")
    parser.add_argument("--disable-updates", action="store_true", help="Disable SteelSeriesGGUpdateServiceProxy service and block updateService executables (default on --apply)")
    parser.add_argument("--keep-updates", action="store_true", help="Keep auto-update enabled when running --apply")
    parser.add_argument("--enable-updates", action="store_true", help="Restore SteelSeriesGGUpdateServiceProxy to Manual and remove updateService firewall rules")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()

    if args.apply:
        do_disable_updates = not args.keep_updates
        if (not args.skip_ui_patch or args.block_network or do_disable_updates) and not is_admin():
            print("[!] app.asar / Windows Firewall / update service changes require an elevated terminal (Run as administrator), or use Apply_Trimmed_GG.bat.")
            sys.exit(1)
        keep_eng = not args.disable_engine
        if not apply_trim(
            keep_engine=keep_eng,
            keep_nav=args.keep_nav,
            skip_ui_patch=args.skip_ui_patch,
            hide_sidebar=not args.keep_sidebar,
            unlink_account=args.unlink_account,
        ):
            sys.exit(1)
        if args.block_network:
            if not block_network():
                sys.exit(1)
        if do_disable_updates:
            if not disable_updates():
                sys.exit(1)
        else:
            print("[*] Kept auto-update enabled (--keep-updates).")
        show_status()
    elif args.disable_updates:
        if not is_admin():
            print("[!] Disabling auto-update requires an elevated terminal (Run as administrator).")
            sys.exit(1)
        if not disable_updates():
            sys.exit(1)
        show_status()
    elif args.enable_updates:
        if not is_admin():
            print("[!] Enabling auto-update requires an elevated terminal (Run as administrator).")
            sys.exit(1)
        if not enable_updates():
            sys.exit(1)
        show_status()
    elif args.block_network:
        if not is_admin():
            print("[!] Adding Windows Firewall rules requires an elevated terminal (Run as administrator).")
            sys.exit(1)
        if not block_network():
            sys.exit(1)
        show_status()
    elif args.unblock_network:
        if not is_admin():
            print("[!] Removing Windows Firewall rules requires an elevated terminal (Run as administrator).")
            sys.exit(1)
        if not unblock_network():
            sys.exit(1)
        show_status()
    elif args.unlink_account:
        if not unlink_account_local():
            sys.exit(1)
        show_status()
    elif args.restore:
        if not is_admin():
            print("[!] Restoring app.asar in Program Files needs an elevated terminal (Run as administrator).")
            sys.exit(1)
        if not restore_factory():
            sys.exit(1)
        show_status()
    else:
        show_status()


if __name__ == "__main__":
    main()
