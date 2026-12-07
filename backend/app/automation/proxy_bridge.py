import asyncio
import base64
from typing import Optional, Set
from app.core.logging import logger

_HANDSHAKE_TIMEOUT_SEC = 15.0
_IDLE_READ_TIMEOUT_SEC = 60.0
_MAX_CONCURRENT_CONNS = 128


async def _pipe_stream_idle(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    idle_timeout: float = _IDLE_READ_TIMEOUT_SEC,
) -> None:
    """Copy stream chunks using per-read IDLE timeout (never cuts off long active video uploads)."""
    try:
        while True:
            data = await asyncio.wait_for(reader.read(32768), timeout=idle_timeout)
            if not data:
                break
            writer.write(data)
            await asyncio.wait_for(writer.drain(), timeout=idle_timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError, ConnectionError, OSError):
        pass
    except Exception:
        pass
    finally:
        try:
            if writer and writer.can_write_eof():
                writer.write_eof()
        except Exception:
            pass


class LocalSocks5Bridge:
    """
    Transparent Local SOCKS5 Proxy Bridge (Zero-Auth Local -> Authenticated Upstream SOCKS5).
    Hardened with RFC 1928/1929 `readexactly` framing, handshake timeouts, per-read idle timeout,
    connection cap, and safe task teardown before `server.wait_closed()`.
    """

    def __init__(self, remote_host: str, remote_port: int, username: Optional[str] = None, password: Optional[str] = None):
        self.remote_host = remote_host
        self.remote_port = remote_port
        self.username = username or ""
        self.password = password or ""
        self.server: Optional[asyncio.Server] = None
        self.port: Optional[int] = None
        self._active_tasks: Set[asyncio.Task] = set()
        self._handshake_sem = asyncio.Semaphore(6)

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle_client_wrapper, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        logger.info(f"LocalSocks5Bridge khởi động tại 127.0.0.1:{self.port} -> {self.remote_host}:{self.remote_port}")
        return self.port

    async def stop(self) -> None:
        # Cancel active connection tasks BEFORE server.wait_closed() so Python 3.12+ never hangs
        for task in list(self._active_tasks):
            if not task.done():
                task.cancel()
        if self._active_tasks:
            await asyncio.gather(*list(self._active_tasks), return_exceptions=True)
        self._active_tasks.clear()

        if self.server:
            port_snap = self.port
            self.server.close()
            try:
                await asyncio.wait_for(self.server.wait_closed(), timeout=3.0)
            except Exception:
                pass
            logger.info(f"LocalSocks5Bridge tại 127.0.0.1:{port_snap} đã đóng.")
            self.server = None
            self.port = None

    def _handle_client_wrapper(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
        if len(self._active_tasks) >= _MAX_CONCURRENT_CONNS:
            try:
                client_writer.close()
            except Exception:
                pass
            return
        task = asyncio.create_task(self._handle_client(client_reader, client_writer))
        self._active_tasks.add(task)
        task.add_done_callback(lambda t: self._active_tasks.discard(t))

    async def _handle_client(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
        r_reader = None
        r_writer = None
        try:
            # 1. Client greeting negotiation (strict framing + timeout)
            hdr = await asyncio.wait_for(client_reader.readexactly(2), timeout=_HANDSHAKE_TIMEOUT_SEC)
            if hdr[0] != 0x05:
                return
            nmethods = hdr[1]
            if nmethods > 0:
                await asyncio.wait_for(client_reader.readexactly(nmethods), timeout=_HANDSHAKE_TIMEOUT_SEC)
            client_writer.write(b"\x05\x00")
            await asyncio.wait_for(client_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)

            # 2. Client connection request
            req_hdr = await asyncio.wait_for(client_reader.readexactly(4), timeout=_HANDSHAKE_TIMEOUT_SEC)
            atyp = req_hdr[3]
            if atyp == 1:  # IPv4
                addr = await asyncio.wait_for(client_reader.readexactly(4), timeout=_HANDSHAKE_TIMEOUT_SEC)
            elif atyp == 3:  # Domain name
                len_b = await asyncio.wait_for(client_reader.readexactly(1), timeout=_HANDSHAKE_TIMEOUT_SEC)
                if not len_b:
                    return
                raw_domain = await asyncio.wait_for(client_reader.readexactly(len_b[0]), timeout=_HANDSHAKE_TIMEOUT_SEC)
                addr = len_b + raw_domain
            elif atyp == 4:  # IPv6
                addr = await asyncio.wait_for(client_reader.readexactly(16), timeout=_HANDSHAKE_TIMEOUT_SEC)
            else:
                return
            port_b = await asyncio.wait_for(client_reader.readexactly(2), timeout=_HANDSHAKE_TIMEOUT_SEC)
            req_payload = req_hdr + addr + port_b

            # 3. Connect to upstream authenticated SOCKS5 proxy
            r_reader, r_writer = await asyncio.wait_for(
                asyncio.open_connection(self.remote_host, self.remote_port),
                timeout=_HANDSHAKE_TIMEOUT_SEC,
            )
            want_auth = bool(self.username or self.password)
            greet = b"\x05\x02\x00\x02" if want_auth else b"\x05\x01\x00"
            r_writer.write(greet)
            await asyncio.wait_for(r_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
            auth_resp = await asyncio.wait_for(r_reader.readexactly(2), timeout=_HANDSHAKE_TIMEOUT_SEC)
            if auth_resp[0] != 0x05 or auth_resp[1] == 0xFF:
                logger.warning(f"Upstream SOCKS5 rejected auth methods: {self.remote_host}:{self.remote_port}")
                return

            if auth_resp[1] == 0x02:
                u = self.username.encode("utf-8")[:255]
                p = self.password.encode("utf-8")[:255]
                cred_payload = b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p
                r_writer.write(cred_payload)
                await asyncio.wait_for(r_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
                cred_resp = await asyncio.wait_for(r_reader.readexactly(2), timeout=_HANDSHAKE_TIMEOUT_SEC)
                if cred_resp != b"\x01\x00":
                    logger.warning(f"Upstream SOCKS5 proxy auth failed: {self.remote_host}:{self.remote_port}")
                    return

            # Forward client connection command to upstream proxy
            r_writer.write(req_payload)
            await asyncio.wait_for(r_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)

            resp_hdr = await asyncio.wait_for(r_reader.readexactly(4), timeout=_HANDSHAKE_TIMEOUT_SEC)
            r_atyp = resp_hdr[3]
            if r_atyp == 1:
                r_bnd = await asyncio.wait_for(r_reader.readexactly(6), timeout=_HANDSHAKE_TIMEOUT_SEC)
            elif r_atyp == 3:
                len_b = await asyncio.wait_for(r_reader.readexactly(1), timeout=_HANDSHAKE_TIMEOUT_SEC)
                if not len_b:
                    return
                r_bnd = len_b + await asyncio.wait_for(r_reader.readexactly(len_b[0] + 2), timeout=_HANDSHAKE_TIMEOUT_SEC)
            elif r_atyp == 4:
                r_bnd = await asyncio.wait_for(r_reader.readexactly(18), timeout=_HANDSHAKE_TIMEOUT_SEC)
            else:
                return

            client_writer.write(resp_hdr + r_bnd)
            await asyncio.wait_for(client_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)

            # 4. Full-duplex streaming with per-read idle timeout
            await asyncio.gather(
                _pipe_stream_idle(client_reader, r_writer),
                _pipe_stream_idle(r_reader, client_writer),
                return_exceptions=True,
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception as e:
            logger.debug(f"LocalSocks5Bridge pipe error: {type(e).__name__}: {e}")
        finally:
            for w in (client_writer, r_writer):
                if w:
                    try:
                        w.close()
                    except Exception:
                        pass


class LocalHttpBridge:
    """
    Transparent Local HTTP Proxy Bridge (Zero-Auth Local -> Authenticated Upstream HTTP Proxy).
    Hardened with per-read idle timeout, Connection: close on non-CONNECT requests (so Proxy-Authorization
    is never missed on HTTP keep-alive pipelines), connection cap, and safe task teardown.
    """

    def __init__(self, remote_host: str, remote_port: int, username: Optional[str] = None, password: Optional[str] = None):
        self.remote_host = remote_host
        self.remote_port = remote_port
        self.username = username or ""
        self.password = password or ""
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        self._auth_header = f"Proxy-Authorization: Basic {token}".encode("ascii")
        self.server: Optional[asyncio.Server] = None
        self.port: Optional[int] = None
        self._active_tasks: Set[asyncio.Task] = set()
        self._handshake_sem = asyncio.Semaphore(6)

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle_client_wrapper, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        logger.info(f"LocalHttpBridge khởi động tại 127.0.0.1:{self.port} -> {self.remote_host}:{self.remote_port}")
        return self.port

    async def stop(self) -> None:
        for task in list(self._active_tasks):
            if not task.done():
                task.cancel()
        if self._active_tasks:
            await asyncio.gather(*list(self._active_tasks), return_exceptions=True)
        self._active_tasks.clear()

        if self.server:
            port_snap = self.port
            self.server.close()
            try:
                await asyncio.wait_for(self.server.wait_closed(), timeout=3.0)
            except Exception:
                pass
            logger.info(f"LocalHttpBridge tại 127.0.0.1:{port_snap} đã đóng.")
            self.server = None
            self.port = None

    def _handle_client_wrapper(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
        if len(self._active_tasks) >= _MAX_CONCURRENT_CONNS:
            try:
                client_writer.close()
            except Exception:
                pass
            return
        task = asyncio.create_task(self._handle_client(client_reader, client_writer))
        self._active_tasks.add(task)
        task.add_done_callback(lambda t: self._active_tasks.discard(t))

    async def _handle_client(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
        r_reader = None
        r_writer = None
        try:
            try:
                raw_head = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), timeout=_HANDSHAKE_TIMEOUT_SEC)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                return

            lines = raw_head.split(b"\r\n")
            if not lines or not lines[0]:
                return

            is_connect = lines[0].upper().startswith(b"CONNECT ")
            out_lines = [lines[0]]
            for line in lines[1:]:
                if not line:
                    continue
                low = line.lower()
                if low.startswith(b"proxy-authorization:"):
                    continue
                if not is_connect and (low.startswith(b"connection:") or low.startswith(b"proxy-connection:")):
                    continue
                out_lines.append(line)
            if not is_connect:
                out_lines.append(b"Connection: close")
                out_lines.append(b"Proxy-Connection: close")
            if self.username or self.password:
                out_lines.append(self._auth_header)

            out_head = b"\r\n".join(out_lines) + b"\r\n\r\n"

            if is_connect:
                # RFC 9110 §9.3.6: 2xx responses to CONNECT MUST NOT carry Transfer-Encoding or Content-Length.
                # Many Go-based residential proxies emit `Transfer-Encoding: chunked` on `200 OK` and enforce
                # tight CONNECT rate limits (`429 Too Many Requests` wrapped in HTTP 500). Pace upstream
                # handshakes via semaphore and retry with backoff before forwarding errors to Chromium.
                resp_head = b""
                status_code = 0
                retry_delays = (0.4, 1.0, 1.8)
                for attempt in range(len(retry_delays) + 1):
                    if r_writer:
                        try:
                            r_writer.close()
                        except Exception:
                            pass
                        r_writer = None
                        r_reader = None
                    try:
                        async with self._handshake_sem:
                            r_reader, r_writer = await asyncio.wait_for(
                                asyncio.open_connection(self.remote_host, self.remote_port),
                                timeout=_HANDSHAKE_TIMEOUT_SEC,
                            )
                            r_writer.write(out_head)
                            await asyncio.wait_for(r_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
                            resp_head = await asyncio.wait_for(
                                r_reader.readuntil(b"\r\n\r\n"),
                                timeout=_HANDSHAKE_TIMEOUT_SEC,
                            )
                        first_line = resp_head.split(b"\r\n", 1)[0]
                        parts = first_line.split(b" ", 2)
                        status_code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
                    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
                        status_code = 0
                        resp_head = b""

                    if 200 <= status_code < 300:
                        break
                    if attempt < len(retry_delays) and status_code in (0, 429, 500, 502, 503, 504):
                        await asyncio.sleep(retry_delays[attempt])
                        continue
                    break

                if 200 <= status_code < 300 and r_reader and r_writer:
                    client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await asyncio.wait_for(client_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
                elif resp_head:
                    client_writer.write(resp_head)
                    await asyncio.wait_for(client_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
                    return
                else:
                    client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                    await asyncio.wait_for(client_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)
                    return
            else:
                r_reader, r_writer = await asyncio.wait_for(
                    asyncio.open_connection(self.remote_host, self.remote_port),
                    timeout=_HANDSHAKE_TIMEOUT_SEC,
                )
                r_writer.write(out_head)
                await asyncio.wait_for(r_writer.drain(), timeout=_HANDSHAKE_TIMEOUT_SEC)

            await asyncio.gather(
                _pipe_stream_idle(client_reader, r_writer),
                _pipe_stream_idle(r_reader, client_writer),
                return_exceptions=True,
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception as e:
            logger.debug(f"LocalHttpBridge pipe error: {type(e).__name__}: {e}")
        finally:
            for w in (client_writer, r_writer):
                if w:
                    try:
                        w.close()
                    except Exception:
                        pass
