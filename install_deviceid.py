#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装 Device ID APK 到小米"""
import glob
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
dl = os.path.join(os.path.expanduser("~"), "Downloads")
cands = sorted(glob.glob(os.path.join(dl, "Device*ID*.apk")),
               key=os.path.getmtime, reverse=True)
if not cands:
    print("未找到 Device ID APK")
    sys.exit(1)
apk = cands[0]
print("安装:", os.path.basename(apk), f"({os.path.getsize(apk) // 1024} KB)")
r = subprocess.run([ADB, "install", "-r", apk], capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=300)
print((r.stdout or "") + (r.stderr or ""))
# 启动 Device ID
r = subprocess.run([ADB, "shell",
                    "monkey -p com.evozi.deviceid -c android.intent.category.LAUNCHER 1"],
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=60)
print("已启动 Device ID（请在手机上查看 GSF ID）")
