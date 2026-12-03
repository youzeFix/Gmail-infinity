#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""卸载现有 GMS → 安装 GMS 22 (base + arm64 + zh/en splits)"""
import glob
import os
import re
import subprocess
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
work = os.path.join(os.path.expanduser("~"), "Downloads", "gms22_apkm")

# 找出所有 split APK 的名字
apks = sorted(glob.glob(os.path.join(work, "**", "*.apk"), recursive=True))
print("全部 APK:")
for a in apks:
    print("  ", os.path.relpath(a, work))

# 选择: base + arm64 密度 + zh/en 语言 + 模块 split
chosen = [a for a in apks if os.path.basename(a).lower() == "base.apk"]
for a in apks:
    n = os.path.basename(a).lower()
    if "base.apk" in n:
        continue
    if "armeabi" in n or "x86" in n or "mips" in n:
        continue
    if "arm64" in n or "2dpi" in n or "hdpi" in n or "mdpi" in n:
        chosen.append(a)
        continue
    if re.search(r"config\.(zh|en)\.", n):
        chosen.append(a)
        continue
    if "config." not in n:
        chosen.append(a)

print("\n将安装:")
for a in chosen:
    print("  ", os.path.relpath(a, work))

# 卸载现有 GMS
r = subprocess.run([ADB, "uninstall", "com.google.android.gms"],
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=120)
print("\n卸载旧 GMS:", (r.stdout or "").strip(), (r.stderr or "").strip())

# 安装
r = subprocess.run([ADB, "install-multiple", "-r"] + chosen,
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=900)
print("安装结果:", (r.stdout or "").strip(), (r.stderr or "").strip())

r = subprocess.run([ADB, "shell",
                    "dumpsys package com.google.android.gms | grep -E 'versionName|versionCode' | head -2"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=60)
print(r.stdout or r.stderr)
