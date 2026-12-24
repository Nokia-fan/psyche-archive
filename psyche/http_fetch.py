"""
psyche/http_fetch.py - 专用 curl HTTP/HTTPS 获取工具 (http.fetch)
遵循 PSYCHE_自主思考与互联网游荡实施规格.md §5.1 与 §7.4 (W03):
1. 后端调用明确路径的 curl.exe，把程序与参数以安全列表形式分开传递；
2. 边界约束: 拦截回环、内网、链路本地地址以及 file: / ftp: 等非 HTTP 协议；
3. 逐跳解析重定向并复核目标 IP 与协议，防止重定向越界；
4. 固定传输协议、TLS 校验、连接和总时限、响应体上限 (max_bytes)；
5. 返回结构化字段: final_url, status_code, content_type, bytes_read, truncated, exit_code, artifact_id, body；
6. 对 429 限流和暂时失败提供退避标记。
"""

import os
import sys
import json
import hashlib
import time
import uuid
import socket
import ipaddress
import subprocess
import urllib.parse
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple


# 安全网络边界检查
BLOCKED_SCHEMES = {"file", "ftp", "gopher", "data", "blob", "javascript", "mailto", "dict"}
FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def get_curl_path() -> str:
    """定位系统中可用的 curl.exe"""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    std_curl = os.path.join(system_root, "System32", "curl.exe")
    if os.path.isfile(std_curl):
        return std_curl
    # 兜底通过 PATH 寻找
    return "curl.exe"


def is_blocked_ip(ip_str: str, allow_fake_ip: bool = False) -> bool:
    """
    检查 IP 是否属于回环、私网、链路本地或保留网段。
    Fake-IP 始终拒绝；保留的 allow_fake_ip 参数不再提供放行旁路。
    """
    try:
        ip = ipaddress.ip_address(ip_str)
        if ip in FAKE_IP_NET:
            return True
        return (
            ip.is_loopback or
            ip.is_private or
            ip.is_link_local or
            ip.is_multicast or
            ip.is_reserved or
            ip.is_unspecified
        )
    except ValueError:
        return True


def check_url_security(url: str, allow_loopback: bool = False, resolver=None) -> Tuple[bool, str, Optional[str]]:
    """
    核验目标 URL 协议与主机 IP 地址边界。
    返回 (is_safe, error_reason, resolved_ip)
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception as e:
        return False, f"invalid_url: {e}", None

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"blocked_protocol: {scheme or 'none'}", None

    hostname = parsed.hostname
    if not hostname:
        return False, "missing_hostname", None
    if parsed.username is not None or parsed.password is not None:
        return False, 'url_credentials_forbidden', None
    if hostname.lower().rstrip('.').endswith(('.local', '.internal', '.lan')):
        return False, 'blocked_internal_hostname', None

    if hostname.lower() in ("localhost", "localhost.localdomain"):
        if not allow_loopback:
            return False, "blocked_loopback_hostname", "127.0.0.1"

    # 解析 DNS 获取真实 IP
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
        try:
            port = parsed.port or (443 if scheme == 'https' else 80)
        except ValueError:
            return False, 'invalid_port', None
    if port not in (80, 443) and not (allow_loopback and (hostname.lower() == 'localhost' or literal and literal.is_loopback)):
        return False, 'blocked_destination_port', None
    if literal and is_blocked_ip(str(literal)) and not (allow_loopback and literal.is_loopback):
        return False, 'blocked_literal_ip', str(literal)
    try:
        addresses = resolver(hostname, port) if resolver else [item[4][0] for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        return False, f"dns_resolution_failed: {e}", None
    for ip_addr in addresses:
        try:
            is_loopback = ipaddress.ip_address(ip_addr).is_loopback
        except ValueError:
            return False, 'invalid_resolver_address', None
        if is_blocked_ip(ip_addr) and not (allow_loopback and is_loopback):
            return False, f"blocked_destination_ip: {ip_addr}", ip_addr
    if not addresses:
        return False, 'dns_no_addresses', None
    resolved_ip = addresses[0]
    return True, "", resolved_ip


class HttpFetchTool:
    """专用 curl.exe 抓取器，逐跳核验重定向与响应限制"""

    def __init__(self, curl_exe: Optional[str] = None, artifacts_dir: Optional[Path] = None, proxy_url=None):
        self.curl_exe = curl_exe or get_curl_path()
        self.artifacts_dir = artifacts_dir
        self._dns_cache = {}
        self.proxy_url = proxy_url if proxy_url is not None else os.getenv('PSYCHE_HTTP_PROXY')
        if self.proxy_url:
            proxy = urllib.parse.urlsplit(self.proxy_url)
            if (proxy.scheme != 'http' or proxy.hostname not in ('127.0.0.1', '::1')
                    or not proxy.port or proxy.username or proxy.password or proxy.path not in ('', '/')
                    or proxy.query or proxy.fragment):
                raise ValueError('HTTP proxy must be an explicitly configured loopback endpoint without credentials')

    def _resolve_addresses(self, hostname, port, timeout_sec=8):
        cached = self._dns_cache.get((hostname, port))
        if cached and cached[0] > time.monotonic():
            return list(cached[1])
        try:
            addresses = [item[4][0] for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)]
        except socket.gaierror:
            addresses = []
        fake = [ip for ip in addresses if ipaddress.ip_address(ip) in FAKE_IP_NET]
        if any(is_blocked_ip(ip) and ip not in fake for ip in addresses):
            return addresses
        if addresses and not fake:
            return addresses
        if not self.proxy_url:
            return addresses
        # This fixed DNS infrastructure endpoint is authenticated by TLS through
        # the explicit trusted proxy. User destinations still require public IP
        # validation and pinned CONNECT targets; fake IPs are never destinations.
        query = 'https://cloudflare-dns.com/dns-query?' + urllib.parse.urlencode({'name': hostname, 'type': 'A'})
        command = [self.curl_exe, '--disable', '--silent', '--show-error', '--fail',
                   '--proto', '=https', '--max-time', str(timeout_sec), '--max-filesize', '65536',
                   '--proxy', self.proxy_url, '--noproxy', '', '--proxytunnel',
                   '-H', 'accept: application/dns-json', query]
        response = subprocess.run(command, capture_output=True, timeout=timeout_sec + 2)
        if response.returncode:
            raise RuntimeError('explicit_proxy_dns_unavailable')
        data = json.loads(response.stdout)
        questions = data.get('Question', [])
        if (data.get('Status') != 0 or data.get('TC') or not questions
                or questions[0].get('name', '').rstrip('.').lower() != hostname.rstrip('.').lower()
                or questions[0].get('type') != 1):
            raise RuntimeError('explicit_proxy_dns_failed')
        records = [answer for answer in data.get('Answer', []) if answer.get('type') == 1]
        ips = [answer['data'] for answer in records]
        if ips and not any(is_blocked_ip(ip) for ip in ips):
            ttl = max(0, min(60, min(int(answer.get('TTL', 0)) for answer in records)))
            self._dns_cache[(hostname, port)] = (time.monotonic() + ttl, tuple(ips))
        return ips

    def fetch(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        max_bytes: int = 1048576,  # 1 MB
        timeout_sec: float = 15.0,
        allow_loopback: bool = False,
        max_redirects: int = 5,
        action_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        执行逐跳校验的 curl 抓取。
        返回包含标准化字段的回执字典。
        """
        if not (0 < max_bytes <= 4 * 1024 * 1024 and 0 < timeout_sec <= 60 and 0 <= max_redirects <= 10):
            return {'status': 'failed', 'error': 'invalid_fetch_budget'}
        for key, value in (headers or {}).items():
            if (key.lower() in ('host', 'authorization', 'cookie', 'proxy-authorization', 'connection')
                    or '\r' in key + str(value) or '\n' in key + str(value)):
                return {'status': 'failed', 'error': 'forbidden_header'}
        method = method.upper() if method else "GET"
        if method not in ("GET", "HEAD"):
            return {
                "status": "failed",
                "final_url": url,
                "status_code": 0,
                "content_type": "",
                "bytes_read": 0,
                "truncated": False,
                "exit_code": -1,
                "artifact_id": None,
                "body": "",
                "error": f"unsupported_method: {method}"
            }

        current_url = url
        redirects_followed = 0
        deadline = time.monotonic() + timeout_sec

        while redirects_followed <= max_redirects:
            resolved_addresses = []
            def resolve_for_request(host, port):
                ips = self._resolve_addresses(host, port, max(0.1, min(8, deadline - time.monotonic())))
                resolved_addresses.extend(ips)
                return ips
            # 1. 边界核查
            safe, err, resolved_ip = check_url_security(current_url, allow_loopback=allow_loopback,
                resolver=resolve_for_request)
            if not safe:
                return {
                    "status": "failed",
                    "final_url": current_url,
                    "status_code": 0,
                    "content_type": "",
                    "bytes_read": 0,
                    "truncated": False,
                    "exit_code": -2,
                    "artifact_id": None,
                    "body": "",
                    "error": err
                }

            # 2. 构造 curl 命令参数
            # 使用临时文件保存 headers 和 body，避免控制台编码问题
            import tempfile
            temp_dir = self.artifacts_dir / '.tmp' if self.artifacts_dir else None
            if temp_dir:
                temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("wb", delete=False, dir=temp_dir) as body_tmp, \
                 tempfile.NamedTemporaryFile("wb", delete=False, dir=temp_dir) as hdr_tmp:
                body_tmp_path = body_tmp.name
                hdr_tmp_path = hdr_tmp.name

            try:
                cmd = [
                    self.curl_exe,
                    '--disable', '--proto', '=http,https', '--max-filesize', str(max_bytes),
                    "-s", "-S",
                    "--connect-timeout", str(min(3, timeout_sec)),
                    "--max-time", str(timeout_sec),
                    "-D", hdr_tmp_path,
                    "-o", body_tmp_path,
                    "-w", "%{http_code}\n%{content_type}\n%{url_effective}\n%{size_download}",
                ]
                host = urllib.parse.urlsplit(current_url)
                port = host.port or (443 if host.scheme == 'https' else 80)
                address = '[' + resolved_ip + ']' if ':' in resolved_ip else resolved_ip
                cmd.extend(['--connect-to', f'{host.hostname}:{port}:{address}:{port}'])
                if self.proxy_url and not ipaddress.ip_address(resolved_ip).is_loopback:
                    cmd.extend(['--proxy', self.proxy_url, '--noproxy', '', '--proxytunnel', '--suppress-connect-headers'])
                else:
                    cmd.extend(['--proxy', '', '--noproxy', '*'])
                if method == "HEAD":
                    cmd.append("-I")
                else:
                    cmd.extend(["-X", method])

                if headers:
                    for k, v in headers.items():
                        cmd.extend(["-H", f"{k}: {v}"])

                cmd.append(current_url)

                # 执行 curl 子进程
                # Only retry read-only GET/HEAD on other already-validated
                # public addresses, within the original overall deadline.
                for selected_ip in list(dict.fromkeys(resolved_addresses)) or [resolved_ip]:
                    resolved_ip = selected_ip
                    address = '[' + selected_ip + ']' if ':' in selected_ip else selected_ip
                    cmd[cmd.index('--connect-to') + 1] = f'{host.hostname}:{port}:{address}:{port}'
                    remaining = max(0.1, deadline - time.monotonic())
                    cmd[cmd.index('--max-time') + 1] = str(remaining)
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=remaining + 2)
                    if res.returncode not in (7, 28, 35) or time.monotonic() >= deadline:
                        break

                exit_code = res.returncode
                stdout = res.stdout.strip()
                stderr = res.stderr.strip()

                # 解析 curl 退出码
                if exit_code == 28:
                    return {
                        "status": "timeout",
                        "final_url": current_url,
                        "status_code": 0,
                        "content_type": "",
                        "bytes_read": 0,
                        "truncated": False,
                        "exit_code": exit_code,
                        "artifact_id": None,
                        "body": "",
                        "error": "request_timeout"
                    }
                elif exit_code in (60, 35, 51):
                    # SSL/TLS 证书或握手失败
                    return {
                        "status": "failed",
                        "final_url": current_url,
                        "status_code": 0,
                        "content_type": "",
                        "bytes_read": 0,
                        "truncated": False,
                        "exit_code": exit_code,
                        "artifact_id": None,
                        "body": "",
                        "error": f"tls_verification_failed: curl_exit_{exit_code} ({stderr})"
                    }
                elif exit_code != 0:
                    return {
                        "status": "failed",
                        "final_url": current_url,
                        "status_code": 0,
                        "content_type": "",
                        "bytes_read": 0,
                        "truncated": False,
                        "exit_code": exit_code,
                        "artifact_id": None,
                        "body": "",
                        "error": f"curl_failed_code_{exit_code}: {stderr}"
                    }

                # 解析 -w 的输出
                lines = stdout.splitlines()
                status_code = int(lines[0]) if len(lines) >= 1 and lines[0].isdigit() else 0
                content_type = lines[1] if len(lines) >= 2 else ""
                effective_url = lines[2] if len(lines) >= 3 and lines[2] else current_url

                # 读取响应头
                header_lines = []
                if os.path.isfile(hdr_tmp_path):
                    with open(hdr_tmp_path, "r", encoding="latin-1", errors="replace") as hf:
                        header_lines = [hl.strip() for hl in hf if hl.strip()]

                # 读取响应体
                raw_bytes = b""
                if os.path.isfile(body_tmp_path):
                    with open(body_tmp_path, "rb") as bf:
                        raw_bytes = bf.read()

                # 检查重定向 (301, 302, 303, 307, 308)
                if status_code in (301, 302, 303, 307, 308):
                    location = None
                    for hl in header_lines:
                        if hl.lower().startswith("location:"):
                            location = hl.split(":", 1)[1].strip()
                            break
                    if location:
                        next_url = urllib.parse.urljoin(current_url, location)
                        current_url = next_url
                        redirects_followed += 1
                        continue

                # 截断控制
                total_bytes = len(raw_bytes)
                truncated = False
                if total_bytes > max_bytes:
                    raw_bytes = raw_bytes[:max_bytes]
                    truncated = True

                # 解码正文
                body_text = ""
                try:
                    body_text = raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    body_text = raw_bytes.decode("gbk", errors="replace")

                # 生成 artifact
                artifact_id = None
                if self.artifacts_dir and raw_bytes:
                    self.artifacts_dir.mkdir(parents=True, exist_ok=True)
                    art_id = f"art_fetch_{int(time.time()*1000)}_{uuid.uuid4().hex[:4]}"
                    ext = ".html" if "html" in content_type else (".json" if "json" in content_type else ".txt")
                    art_file = self.artifacts_dir / f"{art_id}{ext}"
                    art_file.write_bytes(raw_bytes)
                    artifact_id = art_id

                # 429 限流判断
                if status_code == 429:
                    return {
                        "status": "rate_limited",
                        "final_url": effective_url,
                        "status_code": 429,
                        "content_type": content_type,
                        "bytes_read": len(raw_bytes),
                        "truncated": truncated,
                        "exit_code": 0,
                        "artifact_id": artifact_id,
                        "body": body_text,
                        "retry_after_sec": 5.0,
                        "error": "rate_limit_exceeded_429"
                    }

                status_str = "success" if (200 <= status_code < 400) else "failed"

                return {
                    "status": status_str,
                    "final_url": effective_url,
                    "status_code": status_code,
                    "content_type": content_type,
                    "bytes_read": len(raw_bytes),
                    "truncated": truncated,
                    "exit_code": 0,
                    "artifact_id": artifact_id,
                    "body": body_text,
                    'content_sha256': hashlib.sha256(raw_bytes).hexdigest(),
                    'fetched_at': time.time(), 'resolved_ip': resolved_ip,
                    'proxy_used': bool(self.proxy_url),
                    'dns_infrastructure': 'cloudflare-dns.com via explicit proxy' if self.proxy_url else 'system DNS',
                    "error": None if status_str == "success" else f"http_status_{status_code}"
                }

            except subprocess.TimeoutExpired:
                return {
                    "status": "timeout",
                    "final_url": current_url,
                    "status_code": 0,
                    "content_type": "",
                    "bytes_read": 0,
                    "truncated": False,
                    "exit_code": -1,
                    "artifact_id": None,
                    "body": "",
                    "error": "subprocess_timeout_expired"
                }
            finally:
                for p in (body_tmp_path, hdr_tmp_path):
                    if os.path.exists(p):
                        try:
                            os.remove(p)
                        except OSError:
                            pass

        return {
            "status": "failed",
            "final_url": current_url,
            "status_code": 310,
            "content_type": "",
            "bytes_read": 0,
            "truncated": False,
            "exit_code": -1,
            "artifact_id": None,
            "body": "",
            "error": "too_many_redirects"
        }
