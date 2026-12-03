#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小米扫码卡住诊断：实时 logcat 抓 GMS 设备验证相关日志"""
import subprocess
import sys
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")
ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")

# 清空 logcat
subprocess.run([ADB, "logcat", "-c"], capture_output=True, timeout=30)
print("logcat 已清空。请在手机上扫描 GMS 二维码（15 秒窗口）…", flush=True)
time.sleep(1)

# 后台实时抓取 15 秒
out = []


def reader():
    r = subprocess.Popen([ADB, "logcat", "-v", "time"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True,
                         encoding="utf-8", errors="replace")
    deadline = time.time() + 16
    for line in r.stdout:
        out.append(line)
        if time.time() > deadline:
            r.kill()
            break


t = threading.Thread(target=reader)
t.start()
t.join()

print(f"\n抓取 {len(out)} 行，过滤关键内容:")
keys = ("verify", "Verify", "droidguard", "DroidGuard", "DeviceVerify",
        "integrity", "Integrity", "consent", "crossflow", "FATAL",
        "AndroidRuntime", "Exception", "gms", "intended", "crash")
hits = [l for l in out if any(k in l for k in keys)]
for l in hits[-50:]:
    print(l[:190].rstrip())
if not hits:
    print("(无匹配 — 打印原始尾部)")
    for l in out[-40:]:
        print(l[:190].rstrip())
