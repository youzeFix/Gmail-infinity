#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解包 GMS 22 的 .apkm 并用 adb install-multiple 安装"""
import glob
import os
import re
import shutil
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")
dl = os.path.join(os.path.expanduser("~"), "Downloads")
work = os.path.join(os.path.expanduser("~"), "Downloads", "gms22_apkm")
os.makedirs(work, exist_ok=True)

cands = sorted(glob.glob(os.path.join(dl, "com.google.android.gms*.apkm")),
               key=os.path.getmtime, reverse=True)
if not cands:
    # 也许下载成了单个 APK
    apks = sorted(glob.glob(os.path.join(dl, "com.google.android.gms*.apk")),
                  key=os.path.getmtime, reverse=True)
    if apks:
        apk = apks[0]
        print("单 APK 安装:", os.path.basename(apk))
        r = subprocess.run([ADB, "install", "-r", apk], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=600)
        print((r.stdout or "") + (r.stderr or ""))
        sys.exit(0)
    print("未找到 GMS 包")
    sys.exit(1)

apkm = cands[0]
print("解包:", os.path.basename(apkm))
shutil.rmtree(work, ignore_errors=True)
os.makedirs(work, exist_ok=True)
with zipfile.ZipFile(apkm) as z:
    z.extractall(work)

apks = sorted(glob.glob(os.path.join(work, "**", "*.apk"), recursive=True))
print(f"包含 {len(apks)} 个 APK")

# 选择: base + 非架构化 split + arm64 + 必需语言
chosen = [a for a in apks if os.path.basename(a).lower() == "base.apk"]
for a in apks:
    n = os.path.basename(a).lower()
    if "base.apk" in n:
        continue
    if "armeabi" in n or "x86" in n or "mips" in n:
        continue
    if "arm64" in n:
        chosen.append(a)
        continue
    # 语言 split 只保留 zh/en
    if re.search(r"config\.(zh|en)", n):
        chosen.append(a)
        continue
    # 其他必需的 installtime/模块 split（无架构/语言标记的）保留
    if "config." not in n:
        chosen.append(a)

print("\n将安装:")
for a in chosen:
    print("  ", os.path.relpath(a, work))

import subprocess
r = subprocess.run([ADB, "install-multiple", "-r"] + chosen,
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=900)
print("\n结果:", (r.stdout or "").strip(), (r.stderr or "").strip())
