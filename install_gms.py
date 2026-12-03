#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装下载目录里的 GMS APK 到手机（避开 PowerShell 路径转义问题）"""
import glob
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
dl = os.path.join(os.path.expanduser("~"), "Downloads")
cands = sorted(glob.glob(os.path.join(dl, "com.google.android.gms*.apk")),
               key=os.path.getmtime, reverse=True)
if not cands:
    print("未找到 GMS APK")
    sys.exit(1)
apk = cands[0]
print("安装:", os.path.basename(apk), f"({os.path.getsize(apk) // 1024} KB)")
r = subprocess.run([ADB, "install", "-r", apk], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=600)
print((r.stdout or "") + (r.stderr or ""))
r2 = subprocess.run([ADB, "shell",
                     "pm list packages | grep -E 'com.google.android.gms|com.google.android.gsf|com.android.vending'"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60)
print("--- 已安装的 Google 组件 ---")
print(r2.stdout or r2.stderr)
r3 = subprocess.run([ADB, "shell", "dumpsys package com.google.android.gms | grep -E 'versionName|versionCode' | head -2"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60)
print(r3.stdout or r3.stderr)
