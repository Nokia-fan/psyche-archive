import sys
sys.stdout.reconfigure(encoding='utf-8')
import urllib.request
import json
import socket
import base64
import os
import struct
import time

def simple_ws_connect(ws_url):
    url_clean = ws_url.replace("ws://", "")
    host_port, path = url_clean.split("/", 1)
    host, port = host_port.split(":")
    port = int(port)
    path = "/" + path

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.connect((host, port))

    sec_key = base64.b64encode(os.urandom(16)).decode('utf-8')
    headers = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {sec_key}",
        "Sec-WebSocket-Version: 13",
        "\r\n"
    ]
    s.sendall("\r\n".join(headers).encode('utf-8'))

    resp = b""
    while b"\r\n\r\n" not in resp:
        data = s.recv(4096)
        if not data:
            break
        resp += data

    if b"101 " not in resp:
        raise Exception(f"WS handshake failed: {resp.decode('utf-8', errors='ignore')}")

    return s

def send_ws_text(sock, text):
    payload = text.encode('utf-8')
    length = len(payload)
    mask_key = os.urandom(4)
    header = bytearray()
    header.append(0x81)

    if length <= 125:
        header.append(0x80 | length)
    elif length <= 65535:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))

    header.extend(mask_key)
    masked = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    sock.sendall(header + masked)

def read_ws_text(sock):
    # 读取返回的 frame
    data = sock.recv(2)
    if not data:
        return None
    b1, b2 = data[0], data[1]
    length = b2 & 0x7f
    if length == 126:
        length = struct.unpack("!H", sock.recv(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", sock.recv(8))[0]
    payload = b""
    while len(payload) < length:
        chunk = sock.recv(length - len(payload))
        if not chunk:
            break
        payload += chunk
    return payload.decode('utf-8', errors='ignore')

def inspect_bilibili():
    data = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json").read().decode('utf-8'))
    pages = [t for t in data if t.get("type") == "page"]
    
    print(f"当前检测到 {len(pages)} 个网页标签：")
    for p in pages:
        print(f"👉 标题: {p.get('title')} | 网址: {p.get('url')}")

    # 找到 B 站相关的页面
    bili_target = next((p for p in pages if "bilibili" in p.get("url", "").lower()), None)
    if bili_target:
        print("\n正在连入 B站 页面提取当前画面与内容...")
        ws = simple_ws_connect(bili_target["webSocketDebuggerUrl"])
        
        # 1. 抓取当前页面内首个视频标题或搜索结果
        eval_cmd = {
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": "document.title + ' || ' + (document.querySelector('h1, .video-card, .bili-video-card__info--tit') ? document.querySelector('h1, .video-card, .bili-video-card__info--tit').innerText : '无特定视频元素')"
            }
        }
        send_ws_text(ws, json.dumps(eval_cmd))
        
        # 接收响应
        for _ in range(5):
            res_str = read_ws_text(ws)
            if res_str and '"id":1' in res_str:
                res = json.loads(res_str)
                val = res.get("result", {}).get("result", {}).get("value")
                print("【AI 成功读取到的页面信息】:", val)
                break
        
        # 2. 抓取一张当前屏幕截图并保存
        snap_cmd = {
            "id": 2,
            "method": "Page.captureScreenshot",
            "params": { "format": "jpeg", "quality": 80 }
        }
        send_ws_text(ws, json.dumps(snap_cmd))
        for _ in range(10):
            res_str = read_ws_text(ws)
            if res_str and '"id":2' in res_str:
                res = json.loads(res_str)
                img_data = res.get("result", {}).get("data")
                if img_data:
                    with open("current_bilibili_view.jpg", "wb") as f:
                        f.write(base64.b64decode(img_data))
                    print("【AI 成功截获当前页面实时视觉快照】: current_bilibili_view.jpg")
                break
        ws.close()

if __name__ == "__main__":
    inspect_bilibili()
