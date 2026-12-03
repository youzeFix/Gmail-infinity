#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重新生成包页面二维码并打开到屏幕"""
import os
import sys
import urllib.parse

sys.stdout.reconfigure(encoding="utf-8")
import qrcode

os.makedirs("tools", exist_ok=True)
pages = [
    ("1_GSF包页", "https://www.apkmirror.com/apk/google-inc/google-services-framework/"),
    ("2_GMS包页", "https://www.apkmirror.com/apk/google-inc/google-play-services/"),
]
for name, url in pages:
    img = qrcode.make(url)
    path = f"tools/qr_{name}.png"
    img.save(path)
    print("已生成:", path, "→", url)
    # 打开到屏幕
    os.startfile(path)
    print("（已打开到屏幕，供手机扫描）")
