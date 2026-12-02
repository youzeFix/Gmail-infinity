#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""遍历 Clash 节点，找出能连通 ipwo 网关 7878 端口的节点。"""
import base64
import json
import socket
import struct
import sys
import urllib.parse
import urllib.request

CTRL = "http://127.0.0.1:9097"
SECRET = "mysecret"
NODES = ["日本01", "日本02", "日本03", "美国01", "美国02", "德国01"]
TOKEN = base64.b64encode(
    b"regfac01_custom_zone_US_sid_91848927_time_10:regreg123").decode()


def api(path, method="GET", body=None, timeout=15):
    req = urllib.request.Request(CTRL + path, method=method)
    req.add_header("Authorization", f"Bearer {SECRET}")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    r = urllib.request.urlopen(req, data=data, timeout=timeout)
    raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def test_chain():
    """经 Clash SOCKS5 → ipwo 网关 → CONNECT 测试，返回 HTTP 状态码"""
    s = socket.create_connection(("127.0.0.1", 7897), timeout=15)
    try:
        s.settimeout(15)
        s.sendall(b"\x05\x01\x00")
        s.recv(2)
        host = b"us.ipwo.net"
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host
                  + struct.pack(">H", 7878))
        s.recv(10)
        req = (f"CONNECT api.ipify.org:443 HTTP/1.1\r\n"
               f"Host: api.ipify.org:443\r\n"
               f"Proxy-Authorization: Basic {TOKEN}\r\n\r\n")
        s.sendall(req.encode())
        data = s.recv(64)
        if not data:
            return "无响应"
        return data.split(b"\r\n")[0].decode("latin1")
    finally:
        s.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    # 动态获取主 Selector 分组名（避免硬编码名字不精确）
    proxies = api("/proxies")["proxies"]
    group_name, group = max(
        ((n, p) for n, p in proxies.items() if p["type"] == "Selector"
         and n != "GLOBAL"),
        key=lambda kv: len(kv[1].get("all", [])))
    print(f"分组: {group_name} (当前 {group.get('now')})")
    ok = []
    for node in group.get("all", []):
        if node not in proxies or node in ("DIRECT", "REJECT"):
            continue
        try:
            api(f"/proxies/{urllib.parse.quote(group_name)}", method="PUT",
                body={"name": node})
            result = test_chain()
            print(f"  {node}: {result}")
            if "200" in result:
                ok.append(node)
        except Exception as e:
            print(f"  {node}: 错误 {e}")
    print()
    if ok:
        api(f"/proxies/{urllib.parse.quote(group_name)}", method="PUT",
            body={"name": ok[0]})
        try:
            api("/proxies/GLOBAL", method="PUT", body={"name": ok[0]})
        except Exception:
            pass
        print(f"✅ 可用节点: {ok} — 已切换到 {ok[0]}")
        return 0
    print("❌ 所有节点的 7878 出站都被封")
    return 1


if __name__ == "__main__":
    sys.exit(main())
