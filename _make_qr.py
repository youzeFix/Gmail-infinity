#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import qrcode
import sys
sys.stdout.reconfigure(encoding="utf-8")

links = [
    ("GSF_android11", "https://www.apkmirror.com/apk/google-inc/google-services-framework/google-services-framework-11-2023-12-01-android-apk-download/download/"),
    ("GMS_page", "https://www.apkmirror.com/apk/google-inc/google-play-services/"),
]
for name, url in links:
    img = qrcode.make(url)
    path = f"tools/qr_{name}.png"
    img.save(path)
    print("二维码已生成:", path)
    print("   ->", url)
