#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从小米抓取崩溃日志（main/crash buffer）"""
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")

r = subprocess.run([ADB, "logcat", "-d", "-b", "crash"], capture_output=True,
                   encoding="utf-8", errors="replace", timeout=60)
buf = r.stdout or r.stderr
lines = buf.splitlines()
# 只打印 AndroidRuntime / FATAL 相关
for l in lines[-40:]:
    if any(k in l for k in ("AndroidRuntime", "FATAL", "Caused by", "Process:",
                            "gms", "gsf")):
        print(l[:180])
