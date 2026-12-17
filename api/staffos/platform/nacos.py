"""Lightweight Nacos 2.5 service registrar and heartbeat loop for StaffOS auto-discovery.

StaffOS ``platform-iam`` scans Nacos every 10 seconds for services carrying
``staffos.product=true`` metadata, then pulls ``GET /.well-known/staffos-manifest.yaml`` from the
registered instance to synchronize routes, menus, permissions, and role templates automatically.

Uses Nacos HTTP Open API (``/nacos/v1/auth/login``, ``/nacos/v1/ns/instance``,
``/nacos/v1/ns/instance/beat``) via ``httpx`` with zero extra third-party SDK dependencies.
"""

from __future__ import annotations

import atexit
import json
import logging
import socket
import threading
import time
from dataclasses import dataclass

import httpx

from configs import dify_config

from .manifest import MANIFEST_PATH

logger = logging.getLogger(__name__)

_DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 5.0
_HTTP_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class NacosRegistrationConfig:
    server_addr: str
    namespace: str
    group: str
    username: str
    password: str
    service_name: str
    ip: str
    port: int
    metadata: dict[str, str]

    @property
    def base_url(self) -> str:
        addr = self.server_addr.strip().rstrip("/")
        if addr.startswith(("http://", "https://")):
            return addr
        return f"http://{addr}"


def detect_instance_ip(server_addr: str = "") -> str:
    """Resolve the container's local IP on the network reaching Nacos.

    When attached to multiple Docker networks (e.g. AgentStudio's ``default`` and StaffOS's
    ``platform_net``), an unconnected UDP ``connect()`` queries the kernel routing table for the
    exact interface IP reaching Nacos without sending any packets.
    """
    explicit = dify_config.STAFFOS_PLATFORM_NACOS_INSTANCE_IP.strip()
    if explicit:
        return explicit
    addr = (server_addr or dify_config.STAFFOS_PLATFORM_NACOS_SERVER_ADDR).strip()
    host_port = addr.split("://", 1)[-1].split("/", 1)[0]
    host, _, port_str = host_port.partition(":")
    try:
        port = int(port_str) if port_str else 8848
        if host:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((host, port))
                local_ip = sock.getsockname()[0]
                if local_ip and local_ip != "0.0.0.0":
                    return local_ip
    except OSError:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def build_registration_config() -> NacosRegistrationConfig:
    key = dify_config.STAFFOS_PLATFORM_PRODUCT_KEY
    metadata = {
        "staffos.product": "true",
        "staffos.manifest-path": MANIFEST_PATH,
        "staffos.product-key": key,
        "staffos.product-name": dify_config.STAFFOS_PLATFORM_PRODUCT_NAME.strip() or "智能体平台",
        "staffos.product-version": dify_config.STAFFOS_PLATFORM_PRODUCT_VERSION,
        "staffos.frontend-uri": dify_config.STAFFOS_PLATFORM_FRONTEND_URI,
    }
    return NacosRegistrationConfig(
        server_addr=dify_config.STAFFOS_PLATFORM_NACOS_SERVER_ADDR,
        namespace=dify_config.STAFFOS_PLATFORM_NACOS_NAMESPACE.strip(),
        group=dify_config.STAFFOS_PLATFORM_NACOS_GROUP.strip() or "DEFAULT_GROUP",
        username=dify_config.STAFFOS_PLATFORM_NACOS_USERNAME.strip(),
        password=dify_config.STAFFOS_PLATFORM_NACOS_PASSWORD,
        service_name=dify_config.STAFFOS_PLATFORM_NACOS_SERVICE_NAME.strip() or "agentstudio-api",
        ip=detect_instance_ip(),
        port=int(dify_config.STAFFOS_PLATFORM_NACOS_INSTANCE_PORT),
        metadata=metadata,
    )


class NacosRegistrar:
    """Registers an ephemeral service instance in Nacos and refreshes heartbeats in a daemon thread."""

    def __init__(
        self,
        config: NacosRegistrationConfig,
        *,
        heartbeat_interval: float = _DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        timeout: float = _HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self._config = config
        self._heartbeat_interval = heartbeat_interval
        self._timeout = timeout
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def login(self, force: bool = False) -> str | None:
        """Obtain a Nacos JWT accessToken when credentials are configured."""
        if not self._config.username or not self._config.password:
            return None
        now = time.monotonic()
        if not force and self._access_token and now < self._token_expires_at - 30:
            return self._access_token

        url = f"{self._config.base_url}/nacos/v1/auth/login"
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(
                url,
                data={"username": self._config.username, "password": self._config.password},
            )
        if response.status_code != 200:
            raise RuntimeError(f"Nacos login failed with HTTP {response.status_code}")
        payload = response.json()
        token = payload.get("accessToken")
        if not isinstance(token, str) or not token:
            raise RuntimeError("Nacos login response did not include accessToken")
        ttl = payload.get("tokenTtl")
        ttl_seconds = float(ttl) if isinstance(ttl, (int, float)) and ttl > 60 else 18000.0
        self._access_token = token
        self._token_expires_at = now + ttl_seconds
        return token

    def _base_params(self) -> dict[str, str]:
        params: dict[str, str] = {
            "serviceName": self._config.service_name,
            "groupName": self._config.group,
            "ip": self._config.ip,
            "port": str(self._config.port),
            "ephemeral": "true",
        }
        if self._config.namespace:
            params["namespaceId"] = self._config.namespace
        token = self.login()
        if token:
            params["accessToken"] = token
        return params

    def register_once(self) -> bool:
        params = self._base_params()
        params.update(
            {
                "healthy": "true",
                "enabled": "true",
                "metadata": json.dumps(self._config.metadata, ensure_ascii=False),
            }
        )
        url = f"{self._config.base_url}/nacos/v1/ns/instance"
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(url, params=params)
            if response.status_code == 403 and self._config.username and self._config.password:
                params["accessToken"] = self.login(force=True) or ""
                response = client.post(url, params=params)
        return response.status_code == 200

    def send_beat(self) -> bool:
        params = self._base_params()
        beat_payload = {
            "serviceName": f"{self._config.group}@@{self._config.service_name}",
            "ip": self._config.ip,
            "port": self._config.port,
            "metadata": self._config.metadata,
        }
        params["beat"] = json.dumps(beat_payload, ensure_ascii=False)
        url = f"{self._config.base_url}/nacos/v1/ns/instance/beat"
        with httpx.Client(timeout=self._timeout) as client:
            response = client.put(url, params=params)
            if response.status_code == 403 and self._config.username and self._config.password:
                params["accessToken"] = self.login(force=True) or ""
                response = client.put(url, params=params)
        if response.status_code != 200:
            return False
        try:
            body = response.json()
        except ValueError:
            return True
        # Nacos code 20404 means the server has no record of this instance yet (e.g. after Nacos restart).
        if isinstance(body, dict) and body.get("code") == 20404:
            return self.register_once()
        return True

    def deregister(self) -> None:
        try:
            params = self._base_params()
            url = f"{self._config.base_url}/nacos/v1/ns/instance"
            with httpx.Client(timeout=self._timeout) as client:
                client.delete(url, params=params)
        except Exception:
            logger.debug("StaffOS Nacos deregister failed on shutdown", exc_info=True)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="staffos-staffos-nacos",
            daemon=True,
        )
        self._thread.start()
        atexit.register(self.stop)

    def stop(self) -> None:
        self._stop_event.set()
        self.deregister()

    def _run_loop(self) -> None:
        registered = False
        while not self._stop_event.is_set():
            try:
                if not registered:
                    registered = self.register_once()
                    if registered:
                        logger.info(
                            "StaffOS Nacos registered %s at %s:%s -> %s",
                            self._config.service_name,
                            self._config.ip,
                            self._config.port,
                            self._config.base_url,
                        )
                else:
                    if not self.send_beat():
                        registered = False
            except Exception as exc:
                registered = False
                logger.warning("StaffOS Nacos sync error (%s): %s", self._config.base_url, exc)
            self._stop_event.wait(self._heartbeat_interval)


_registrar_lock = threading.Lock()
_active_registrar: NacosRegistrar | None = None


def start_nacos_registration() -> NacosRegistrar | None:
    """Start the background Nacos registrar once per process when enabled."""
    global _active_registrar
    if not (dify_config.STAFFOS_PLATFORM_ENABLED and dify_config.STAFFOS_PLATFORM_NACOS_ENABLED):
        return None
    with _registrar_lock:
        if _active_registrar is None:
            _active_registrar = NacosRegistrar(build_registration_config())
            _active_registrar.start()
        return _active_registrar
