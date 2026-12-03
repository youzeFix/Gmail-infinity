#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
probe_otg.py — 查 vivo OTG 开关被置灰的真正原因

排查项:
  1. 当前 USB 调试 / USB 用途状态 (vivo 在 USB 调试开启时会把 OTG 置灰)
  2. vivo 私有属性与 settings provider 里 OTG 的真实 key
  3. Settings.apk 中与 OTG 相关的组件/字符串
"""
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(cmd, timeout=60):
    try:
        r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return f"[ERR {e}]"


def sec(t):
    print(f"\n=== {t} ===")


def main():
    sec("① USB 调试 & USB 用途相关状态")
    for k in ("adb_enabled", "adb_enabled_trigger_restart_if_disabled",
              "default_usb_configuration", "usb_mass_storage_enabled"):
        print(f"  global.{k} = {sh(f'settings get global {k}')}")
    for k in ("usb_debugging", "adb_enabled", "developer_options_enabled"):
        print(f"  secure.{k} = {sh(f'settings get secure {k}')}")
    print("  sys.usb.config  =", sh("getprop sys.usb.config"))
    print("  sys.usb.state   =", sh("getprop sys.usb.state"))
    print("  persist.sys.usb.config =", sh("getprop persist.sys.usb.config"))
    print("  svc usb getFunctions =", sh("svc usb getFunctions"))

    sec("② vivo 私有 OTG 属性")
    out = sh("getprop")
    for line in out.splitlines():
        low = line.lower()
        if "otg" in low or "usb" in low and "vivo" in low:
            print("  ", line.strip())

    sec("③ 搜索 OTG 的 settings key (三个命名空间全文扫)")
    blob = ""
    for ns in ("global", "secure", "system"):
        blob += sh(f"settings list {ns}") + "\n"
    hits = [l.strip() for l in blob.splitlines()
            if "otg" in l.lower() or "ethernet" in l.lower()]
    print("  命中:", hits if hits else "(无)")

    sec("④ vivo 私有 ContentProvider 里找 otg")
    for prov in ("content://com.vivo.behavior",
                 "content://com.vivo.globalpersistent",
                 "content://com.vivo.settings"):
        r = sh(f"content query --uri {prov} 2>&1 | head -3")
        if r and "Could not find provider" not in r and "Error" not in r:
            print(f"  {prov} -> {r[:300]}")

    sec("⑤ Settings.apk 里的 OTG 相关组件")
    r = sh("dumpsys package com.android.settings")
    got = [l.strip() for l in r.splitlines()
           if "otg" in l.lower() or "ethernet" in l.lower()]
    print("  ", got[:25] if got else "(com.android.settings 无 otg/ethernet 组件)")

    sec("⑥ 谁在监听 USB host 事件 (OTG 框架)")
    for p in ("com.vivo.systemui", "com.vivo.framework",
              "com.vivo.doubleinstance"):
        r = sh(f"pm path {p}")
        if r and "package:" in r:
            print(f"  {p} 存在")

    print("\n=== 结论提示 ===")
    print("  vivo/iQOO 已知行为: 开启『USB 调试』时, 设置里的 OTG 开关会被置灰")
    print("  (系统认为 USB 口正被调试占用, 不允许切换到 host 角色)")
    print("  验证方法: 关闭开发者选项里的『USB 调试』-> OTG 开关应可点 -> 再插扩展坞")
    return 0


if __name__ == "__main__":
    sys.exit(main())
