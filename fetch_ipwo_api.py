#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取 ipwo API 提取的代理列表并测试连通性"""
import json
import socket
import struct
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

API_URL = ("https://www.ipwo.net/api/proxy/get_proxy_ip?num=100&regions=US"
           "&protocol=http&return_type=txt&lb=1&sb=")


def fetch_api():
    # 先直连（面板是国内可访问的），失败再走 Clash
    for tag, proxy in [("直连", None),
                       ("Clash", {"http": "http://127.0.0.1:7897",
                                  "https": "http://127.0.0.1:7897"})]:
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(proxy) if proxy
                else urllib.request.ProxyHandler({}))
            req = urllib.request.Request(API_URL)
            req.add_header("User-Agent", "curl/8.0.1")
            r = opener.open(req, timeout=20)
            body = r.read().decode("utf-8", "replace")
            print(f"[{tag}] 拉取成功，前 300 字符:")
            print(body[:300])
            return body
        except Exception as e:
            print(f"[{tag}] 失败: {e}")
    return None


body = fetch_api()
if not body:
    sys.exit(1)

# 解析 ip:port 列表
proxies = []
for line in body.splitlines():
    line = line.strip()
    if line and ":" in line and line[0].isdigit():
        host, _, port = line.partition(":")
        try:
            proxies.append((host, int(port)))
        except ValueError:
            continue
print(f"\n解析出 {len(proxies)} 条代理")
if not proxies:
    print("无有效代理 — 响应可能是 JSON 错误信息")
    sys.exit(1)

# 测试前 3 条: 经 Clash 香港01 节点 SOCKS5 → ip:port → 目标
USER = b"regfac01_custom_zone_US_sid_85852314_time_10"
PWD = b"regreg123"


def test_via_chain(phost, pport):
    """经 Clash(当前节点) SOCKS5 → ip:port → api.ipify.org"""
    s = socket.create_connection(("127.0.0.1", 7897), timeout=20)
    try:
        s.sendall(b"\x05\x01\x00")
        s.recv(2)
        hb = phost.encode()
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
                  + struct.pack(">H", pport))
        r = s.recv(262)
        if r[1] != 0:
            return f"Clash→代理连接失败 REP={r[1]}"
        # 直接连目标（白名单模式下 ip:port 通常无需再认证；先试裸连）
        hb2 = b"api.ipify.org"
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb2)]) + hb2
                  + struct.pack(">H", 443))
        r2 = s.recv(64)
        if r2[1] != 0:
            return f"代理→目标失败 REP={r2[1]}"
        s.sendall(b"GET /?format=json HTTP/1.1\r\nHost: api.ipify.org\r\n"
                  b"Connection: close\r\n\r\n")
        s.settimeout(20)
        buf = b""
        try:
            while True:
                d = s.recv(4096)
                if not d:
                    break
                buf += d
        except Exception:
            pass
        tail = buf[-120:].decode("utf-8", "replace")
        return f"✅ {tail}"
    finally:
        s.close()


for phost, pport in proxies[:3]:
    print(f"--- 测试 {phost}:{pport} (经香港01 节点链) ---")
    try:
        print("  ", test_via_chain(phost, pport))
    except Exception as e:
        print("   错误:", e)
