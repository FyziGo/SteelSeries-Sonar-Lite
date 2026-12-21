"""
Safe SteelSeries GG 126.0.0 Trimmer (ggez.db + surgical app.asar UI patch)
==========================================================================
1. ggez.db (NEVER touches database.db, where sonar=0 in GG 126.0.0):
   - sub_apps: keeps sonar, oldGG, and engine enabled (engine is required in
     background so SteelSeriesGGClient finishes UI Initialization step:
     EngineStarted without hanging on an infinite loading spinner).
   - sub_apps: disables moments, threeDAT (Aim Tools), performanceCoach.
   - side_nav: keeps only sonar.
   - application_settings: enableAutomaticGameScanning = 'False'.

2. app.asar (in-place equal-length patch, zero repacking, factory backup):
   - Hides sidebar buttons: Engine, Moments, Aim Tools, Giveaways, News.
   - Hides the entire left sidebar (Sonar fills 100% width; pass --keep-sidebar
     to keep the narrow Sonar-only sidebar with the Settings button).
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
  python trim_gg.py --apply [--keep-sidebar] [--disable-engine] [--keep-nav] [--skip-ui-patch] [--unlink-account]
  python trim_gg.py --restore
"""

import argparse
import ctypes
import json
import os
import shutil
import sqlite3
import struct
import sys

PROGRAM_DATA = os.environ.get("ProgramData", r"C:\ProgramData")
GGEZ_DB = os.path.join(PROGRAM_DATA, "SteelSeries", "GG", "db", "ggez.db")
GGEZ_BAK = GGEZ_DB + ".factory.bak"

DATABASE_DB = os.path.join(PROGRAM_DATA, "SteelSeries", "GG", "db", "database.db")
DATABASE_BAK = DATABASE_DB + ".factory.bak"

ASAR_PATH = r"C:\Program Files\SteelSeries\GG\resources\app.asar"
ASAR_BAK = ASAR_PATH + ".factory.bak"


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


def get_asar_render_index_range(path):
    with open(path, "rb") as f:
        _, hdr_total, _, json_len = struct.unpack("<IIII", f.read(16))
        hdr = json.loads(f.read(json_len).decode("utf-8"))
        base_off = 8 + hdr_total
        node = hdr["files"]["render"]["files"]["index.js"]
        return base_off + int(node["offset"]), int(node["size"])


def patch_asar(hide_sidebar=True):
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

    print(f"[+] Patched {applied}/{len(patches)} UI items in app.asar (identical file size & offsets).")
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
    print("\n=== app.asar UI patch ===")
    print(f"  Patched rules: {patched}/{len(patches)}")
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
            print("[+] Disabled 'engine' (WARNING: official GG UI will hang on spinner).")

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
        patch_asar(hide_sidebar=hide_sidebar)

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
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()

    if args.apply:
        if not args.skip_ui_patch and not is_admin():
            print("[!] app.asar lives in Program Files: re-run from an elevated terminal (Run as administrator), or use Apply_Trimmed_GG.bat.")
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
