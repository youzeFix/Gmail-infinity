#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
probe_otg2.py — 精确定位「OTG 开关置灰」的原因

思路:
  1. 从 Settings.apk 里挖出 OTG 开关的 activity / preference key
  2. 用 uiautomator dump 读出开关真实的 enabled 状态和 resource-id
  3. 列出所有可能的"置灰条件"（USB 调试 / USB 用途 / 热点 / 开发者选项）
"""
import re
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(cmd, timeout=90):
    try:
        r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return f"[ERR {e}]"


def sec(t):
    print(f"\n=== {t} ===")


def main():
    sec("① pm dump 里搜 otg (比 dumpsys package 全)")
    out = sh("pm dump com.android.settings")
    hits = [l.strip() for l in out.splitlines() if "otg" in l.lower()]
    if hits:
        for h in hits[:30]:
            print("  ", h[:170])
    else:
        print("  (无)")

    sec("② pm dump 里搜 ethernet")
    hits2 = [l.strip() for l in out.splitlines() if "ethernet" in l.lower()]
    for h in hits2[:15]:
        print("  ", h[:170])
    if not hits2:
        print("  (无)")

    sec("③ 候选 OTG intent 探测")
    intents = [
        "android.settings.USB_SETTINGS",
        "com.vivo.settings.OTG",
        "android.settings.USB_OTG",
        "vivo.settings.OTG",
        "android.settings.HOTSPOT_SETTINGS",
    ]
    for act in intents:
        r = sh(f"cmd package resolve-activity --brief -a android.settings.USB_SETTINGS")
        break
    r = sh("cmd package query-activities -a android.intent.action.MAIN 2>&1 "
           "| grep -i -E 'otg|usb|ethernet'")
    print("  MAIN activities 含 otg/usb/ethernet:", r if r else "(无)")

    sec("④ 打开『其他网络与连接』并 dump UI 找 OTG 开关")
    # 尝试直接拉起 USB 设置页
    sh("am start -a android.settings.USB_SETTINGS")
    time.sleep(2)
    sh("input keyevent KEYCODE_BACK")
    time.sleep(1)

    sec("⑤ 当前置灰相关的开关状态")
    checks = [
        ("USB 调试", "settings get global adb_enabled"),
        ("开发者选项", "settings get global development_settings_enabled"),
        ("USB 用途(configfs)", "getprop sys.usb.config"),
        ("USB 状态", "getprop sys.usb.state"),
        ("USB functions", "svc usb getFunctions"),
        ("热点状态", "settings get global wifi_on"),
        ("USB 挂载", "settings get global usb_mass_storage_enabled"),
    ]
    for name, cmd in checks:
        print(f"  {name:<18} = {sh(cmd)}")

    sec("⑥ 尝试拉起 OTG 设置页并读 UI 树")
    # vivo OTG 页一般在 其他网络与连接 里，intent 不标准；直接 dump 当前 UI
    r = sh("uiautomator dump /sdcard/ui.xml")
    if "dumped" in r.lower() or "UI hierchary" in r:
        xml = sh("cat /sdcard/ui.xml")
        # 找所有 Switch/CheckBox 及其 enabled 状态
        for m in re.finditer(r'<node[^>]*>', xml):
            node = m.group(0)
            if re.search(r'class="android\.widget\.(Switch|CheckBox|ToggleButton)"',
                         node):
                rid = re.search(r'resource-id="([^"]*)"', node)
                txt = re.search(r'text="([^"]*)"', node)
                en = re.search(r'enabled="([^"]*)"', node)
                ck = re.search(r'checked="([^"]*)"', node)
                print(f"  enabled={en.group(1) if en else '?':<5} "
                      f"checked={ck.group(1) if ck else '?':<5} "
                      f"id={(rid.group(1) if rid else '')[-45:]:<45} "
                      f"text={(txt.group(1) if txt else '')}")
        if "OTG" in xml:
            print("\n  ⚡ UI 树里含 OTG 字样")
            for m in re.finditer(r'<node[^>]*OTG[^>]*>', xml):
                print("   ", m.group(0)[:250])
    else:
        print("  uiautomator dump 失败:", r[:200])

    print("\n=== 已知 vivo 置灰条件（按可能性排序）===")
    print("  1. 开发者选项『USB 调试』开启 → OTG 开关置灰（最常见）")
    print("  2. Type-C 处于『仅充电』/ MTP 模式且被占用")
    print("  3. 系统判定当前 USB 功能为 adb/mtp，不允许切 host")
    return 0


if __name__ == "__main__":
    sys.exit(main())
