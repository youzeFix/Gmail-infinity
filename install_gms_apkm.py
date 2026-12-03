#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解包 .apkm 并用 adb install-multiple 安装 GMS（base + arm64 + 密度 + 中文语言）"""
import glob
import os
import re
import shutil
import subprocess
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
dl = os.path.join(os.path.expanduser("~"), "Downloads")
work = os.path.join(os.path.expanduser("~"), "Downloads", "gms_apkm")
os.makedirs(work, exist_ok=True)

cands = sorted(glob.glob(os.path.join(dl, "com.google.android.gms*.apkm")),
               key=os.path.getmtime, reverse=True)
if not cands:
    print("未找到 GMS .apkm")
    sys.exit(1)
apkm = cands[0]
print("解包:", os.path.basename(apkm))
with zipfile.ZipFile(apkm) as z:
    z.extractall(work)
    names = z.namelist()

apks = sorted(glob.glob(os.path.join(work, "**", "*.apk"), recursive=True))
print(f"包含 {len(apks)} 个 APK:")
for a in apks:
    print("  ", os.path.relpath(a, work), f"{os.path.getsize(a) // 1024}KB")

# 选择: base + arm64 + 密度(xxhdpi) + 中文语言(zh) + 无配置
chosen = []
for a in apks:
    name = os.path.basename(a).lower()
    if "arm64" in name or "arm" in name:
        if "armeabi" in name and "arm64" not in name:
            continue
    if re.search(r"(x86|i386|mips)", name):
        continue
    if any(k in name for k in ("config.xxhdpi", "config.xhdpi", "config.xhdpi",
                                "config.zh", "config.en", "config.arm64",
                                "config.7dpi", "config.hdpi", "config.mdpi",
                                "config.xxhdpi")):
        continue
    if name.startswith("split_config"):
        # 只保留 arm64 / 中文 / 7dpi 相关
        keep = any(k in name for k in ("arm64", "zh", "7dpi", "hdpi", "mdpi"))
        if not keep:
            continue
    chosen.append(a)

print("\n将安装:")
for a in chosen:
    print("  ", os.path.relpath(a, work))

r = subprocess.run([ADB, "install-multiple", "-r"] + chosen,
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=900)
print("\n结果:", (r.stdout or "").strip(), (r.stderr or "").strip())

r2 = subprocess.run([ADB, "shell",
                     "pm list packages | grep -E 'com.google.android.gms|com.google.android.gsf|com.android.vending'"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=60)
print("--- Google 组件 ---")
print(r2.stdout or r2.stderr)
r3 = subprocess.run([ADB, "shell",
                     "dumpsys package com.google.android.gms | grep -E 'versionName|versionCode' | head -2"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=60)
print(r3.stdout or r3.stderr)
