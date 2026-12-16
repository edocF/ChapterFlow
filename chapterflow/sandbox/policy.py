"""会话权限约定：任务路径、公网目的地和策略指纹。"""

import hashlib
import ipaddress
import json
import posixpath
import re
from urllib.parse import urlsplit

from chapterflow.config.schema import SandboxConfig

WORKSPACE = "/workspace"
POLICY_REVISION = "session-v2-resources"
PRIVATE_NETWORKS = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "::/0",
)


def normalize_task_path(path: str, *, read_only: bool = False) -> str:
    if not path or any(c in path for c in ("\\", ":", "\x00")) or path.startswith("~"):
        raise ValueError("Use a sandbox path, not a host path or URI")
    if ".." in path.split("/"):
        raise ValueError("Parent traversal is not allowed")
    result = posixpath.normpath(path if path.startswith("/") else f"{WORKSPACE}/{path}")
    roots = (WORKSPACE, "/skills", "/memory") if read_only else (WORKSPACE,)
    if not any(result == root or result.startswith(root + "/") for root in roots):
        raise ValueError("Read under /workspace, /skills or /memory; writes and working directories must stay under /workspace")
    return result


def validate_allowed_hosts(hosts: list[str]) -> list[str]:
    result = []
    for value in hosts:
        host = value.lower().rstrip(".")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("Network allowlist accepts public DNS names, not IP addresses")
        if host.endswith((".local", ".localhost", ".internal", ".lan")) or not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host
        ):
            raise ValueError("Use exact public DNS names in the network allowlist")
        if host not in result:
            result.append(host)
    return sorted(result)


def policy_version(settings: SandboxConfig) -> str:
    values = {
        "revision": POLICY_REVISION,
        "image": settings.image,
        "hosts": validate_allowed_hosts(settings.allowed_hosts),
        "cpu": settings.cpu,
        "memory": settings.memory,
        "proxy_fake_ip": settings.proxy_fake_ip,
    }
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:20]


def validate_fetch_url(url: str, allowed_hosts: list[str]) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Only HTTP/HTTPS URLs without credentials are supported")
    if parsed.hostname not in validate_allowed_hosts(allowed_hosts) or parsed.port not in (
        None,
        80,
        443,
    ):
        raise ValueError("URL is outside the configured network allowlist")
