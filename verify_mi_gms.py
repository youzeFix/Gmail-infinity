#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_mi_gms.py — 小米刷完国际版 ROM 后的 GMS 体检

检查项：
  1. Google 组件是否为系统应用（刷国际版后应为 system app）
  2. GMS / GSF / Play 商店 版本
  3. Play 商店能否启动（无崩溃）
  4. GMS 进程是否稳定存活
  5. Play Protect 认证状态线索（日志/服务）
"""
import re
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(*args, timeout=60):
    r = subprocess.run([ADB] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def main():
    print("=== 设备信息 ===")
    info = sh("shell", "getprop ro.product.model; getprop ro.build.version.release;"
                       " getprop ro.build.version.incremental")
    print(info.strip())

    print("\n=== Google 组件 (包路径 / 版本) ===")
    for pkg in ["com.google.android.gms", "com.google.android.gsf",
                "com.android.vending"]:
        path = sh("shell", f"pm path {pkg}").strip()
        ver = sh("shell", f"dumpsys package {pkg} | grep -E 'versionName' | head -1").strip()
        sys_app = "/system/" in path or "/product/" in path or "/vendor/" in path
        print(f"  {pkg}: {'系统应用 ✅' if sys_app else '用户应用 ⚠'}")
        print(f"      {ver}")
        if path:
            print(f"      {path}")

    print("\n=== Play 商店启动测试 ===")
    sh("logcat", "-c")
    sh("shell", "monkey -p com.android.vending -c android.intent.category.LAUNCHER 1")
    time.sleep(8)
    crash = sh("logcat", "-d", "-b", "crash")
    if "FATAL EXCEPTION" in crash:
        print("  ❌ Play 商店崩溃：")
        for l in crash.splitlines():
            if "AndroidRuntime" in l:
                print("     ", l[:150])
    else:
        print("  ✅ 无崩溃")
    ps = sh("shell", "ps -A | grep -E 'com.android.vending|com.google.android.gms'")
    print("  进程:", " | ".join(l.strip() for l in ps.splitlines() if l.strip()) or "(无)")

    print("\n=== GMS 稳定性 (观察 10 秒是否反复崩溃) ===")
    sh("logcat", "-c")
    time.sleep(10)
    crash2 = sh("logcat", "-d", "-b", "crash")
    if "FATAL EXCEPTION" in crash2:
        print("  ❌ 仍有崩溃")
        for l in crash2.splitlines()[:12]:
            if "AndroidRuntime" in l or "Caused by" in l:
                print("     ", l[:150])
    else:
        print("  ✅ 10 秒内无崩溃")

    print("\n=== 认证线索 ===")
    log = sh("logcat", "-d")
    hits = [l for l in log.splitlines()
            if re.search(r"certif|play protect|licens", l, re.I)][:12]
    for l in hits:
        print("  ", l[:170])
    if not hits:
        print("  (日志中无认证相关信息 — 认证状态请在 Play 商店 → 设置 → 关于 查看)")


if __name__ == "__main__":
    main()
