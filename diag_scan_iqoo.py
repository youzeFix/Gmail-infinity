#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diag_scan_iqoo.py — 用 ADB 查 iQOO 在扫码时段 (20:18-20:39) 到底做了什么

回答:
  1. 扫码后 GMS 设备验证有没有被触发
  2. 手机是否能上网 (有线/WiFi/蜂窝)
  3. GMS 有没有报错 (认证失败/无网/账号未登录)
"""
import subprocess
import sys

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
    print("设备:", sh("getprop ro.product.model; getprop ro.build.version.release"))

    sec("① 手机当前网络")
    # WiFi / 蜂窝 / 有线
    out = sh("dumpsys connectivity")
    for line in out.splitlines():
        s = line.strip()
        if ("NetworkAgentInfo" in s or "Active default network" in s
                or "Validated" in s and len(s) < 100):
            print("  ", s[:170])
    print("  --- 接口 ---")
    print("  ", sh("ls /sys/class/net/"))
    print("  --- IP ---")
    print("  ", sh("ip addr show 2>/dev/null | grep -E 'inet |wlan|eth|rmnet_data0:|tun'"[:200]
                   ).replace("\\n", "\n   "))

    sec("② 能否访问 Google")
    r = sh("ping -c 2 -W 2 www.google.com 2>&1 | tail -3")
    print("  ping:", r if r else "(ping 被禁)")
    # 用 curl (Android 有 curl/toybox wget)
    for host in ("www.google.com", "accounts.google.com", "android.googleapis.com"):
        out = sh(f"curl -sS -o /dev/null -w '%{{http_code}}' --max-time 8 https://{host} 2>&1"
                 if False else
                 f"curl -sS -o /dev/null -w %{{http_code}} --max-time 8 https://{host}")
        print(f"  https://{host} -> {out[:80]}")

    sec("③ GMS 日志: 扫码时段 (20:18-20:40) 设备验证活动")
    log = sh("logcat -d -v time 2>&1 | grep -iE 'devicephoneverification|gms.*verify|"
             "play.*integrity|droidguard|CertifiedDevice|provision|devicecheck|"
             "com.google.android.gms.*auth|DeviceVerify'")
    if log:
        lines = log.splitlines()
        # 过滤 20:18-20:41 时间段
        sel = [l for l in lines
               if re.search(r"^\d{2}-\d{2} 20:(1[89]|2\d|3\d|4[01]):", l)]
        print(f"  相关日志 {len(lines)} 条, 扫码时段 {len(sel)} 条")
        for l in sel[:40]:
            print("   ", l[:170])
    else:
        print("  (无匹配日志)")

    sec("④ GMS / intent 历史与当前登录态")
    print("  GMS 账号登录态:")
    print("   ", sh("dumpsys account 2>&1 | grep -i 'Account {' | head -5"))
    print("  最近 Activity 任务:")
    print("   ", sh("dumpsys activity activities 2>&1 | grep -iE "
                     "'topResumedActivity|Recent.*gms|com.google.android.gms.*Activity' "
                     "| head -8"))

    sec("⑤ logcat 全量里 20:18-20:41 与 GMS 相关的关键行")
    log2 = sh("logcat -d -v time -t 4000 2>&1")
    for line in log2.splitlines():
        if not re.search(r"20:(1[89]|2\d|3\d|4[01]):", line):
            continue
        low = line.lower()
        if any(k in low for k in ("droidguard", "integrity", "devicecheck",
                                  "provision", "verifyapps", "gms .verify",
                                  "device_id", "attestation", "certif")):
            print("   ", line[:170])

    return 0


import re  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
