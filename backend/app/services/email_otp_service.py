import re
import asyncio
import imaplib
import email as py_email
from email.header import decode_header
from datetime import datetime, timezone, timedelta
from typing import Optional, Set, Tuple, Any
import httpx

from app.core.logging import logger

MICROSOFT_CLIENT_ID = "9e5f94bc-e8a4-4e73-b8be-63364c29d753"
TOKEN_URL = "https://login.live.com/oauth20_token.srf"
GRAPH_MESSAGES_URL = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages"


class EmailOtpService:
    """
    Automated service to retrieve TikTok verification OTP codes from Hotmail/Outlook mailboxes
    using OAuth2 Refresh Token and Microsoft Graph API.
    Zero manual reading needed.
    """

    @staticmethod
    def is_microsoft_token(token: Optional[str]) -> bool:
        """Kiểm tra token có phải là Refresh Token của Microsoft OAuth (Hotmail/Outlook) không."""
        if not token:
            return False
        clean = token.strip()
        return "MsaArtifacts" in clean or clean.startswith("M.") or len(clean) > 80

    @staticmethod
    async def get_access_token_from_refresh_token(refresh_token: str) -> Optional[str]:
        if not refresh_token:
            return None
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": MICROSOFT_CLIENT_ID,
                        "refresh_token": refresh_token.strip()
                    }
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("access_token")
                else:
                    logger.warning(f"Lỗi lấy access_token Hotmail: {resp.status_code} - {resp.text[:100]}")
                    return None
        except Exception as e:
            logger.error(f"Lỗi kết nối Microsoft OAuth: {e}")
            return None

    @classmethod
    async def get_latest_email_ids(cls, refresh_token: str) -> Set[str]:
        """Lấy danh sách ID các email hiện có trong inbox trước khi bấm gửi mã để tránh đọc nhầm OTP cũ."""
        if not refresh_token:
            return set()
        access_token = await cls.get_access_token_from_refresh_token(refresh_token)
        if not access_token:
            return set()
        try:
            headers = {"Authorization": f"Bearer {access_token}"}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{GRAPH_MESSAGES_URL}?$top=10&$select=id,subject,receivedDateTime&$orderby=receivedDateTime desc",
                    headers=headers
                )
                if resp.status_code == 200:
                    items = resp.json().get("value", [])
                    return {msg.get("id") for msg in items if msg.get("id")}
        except Exception as e:
            logger.warning(f"Lỗi khi lấy snapshot message IDs từ Hotmail: {e}")
        return set()

    @classmethod
    async def fetch_latest_tiktok_otp(
        cls,
        refresh_token: str,
        wait_seconds: int = 75,
        poll_interval: float = 2.5,
        min_datetime: Optional[datetime] = None,
        exclude_msg_ids: Optional[Set[str]] = None
    ) -> Optional[str]:
        """
        Polls Microsoft Graph inbox to find the newest TikTok 6-digit verification code.
        """
        if not refresh_token:
            return None

        access_token = await cls.get_access_token_from_refresh_token(refresh_token)
        if not access_token:
            return None

        headers = {"Authorization": f"Bearer {access_token}"}

        # Mặc định chỉ lấy email gửi đến trong vòng 4 phút gần nhất nếu không chỉ định min_datetime
        if min_datetime is None:
            min_datetime = datetime.now(timezone.utc) - timedelta(minutes=4)

        if exclude_msg_ids is None:
            exclude_msg_ids = set()

        elapsed = 0.0

        while elapsed < wait_seconds:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(
                        f"{GRAPH_MESSAGES_URL}?$top=5&$select=id,subject,from,bodyPreview,receivedDateTime&$orderby=receivedDateTime desc",
                        headers=headers
                    )
                    if resp.status_code == 200:
                        messages = resp.json().get("value", [])
                        for msg in messages:
                            msg_id = msg.get("id")
                            from_addr = msg.get("from", {}).get("emailAddress", {}).get("address", "").lower()
                            subj = msg.get("subject", "")
                            body_prev = msg.get("bodyPreview", "")
                            received_str = msg.get("receivedDateTime")

                            # Kiểm tra thời gian nhận email
                            is_recent = True
                            if received_str:
                                try:
                                    rec_dt = datetime.fromisoformat(received_str.replace("Z", "+00:00"))
                                    if rec_dt < min_datetime:
                                        is_recent = False
                                except Exception:
                                    pass

                            # Nếu email này đã nằm trong hòm thư từ trước khi bấm gửi hoặc quá cũ -> bỏ qua
                            if msg_id in exclude_msg_ids or not is_recent:
                                continue

                            is_tiktok_sender = any(
                                dom in from_addr for dom in ("@tiktok.com", "@account.tiktok.com", "@mail.tiktok.com", "noreply@tiktok", "tiktok")
                            )
                            if is_tiktok_sender and ("tiktok" in from_addr or "tiktok" in subj.lower()):
                                m_code = re.search(r"\b(\d{6})\b", subj) or re.search(r"\b(\d{6})\b", body_prev)
                                if m_code:
                                    code = m_code.group(1)
                                    logger.info("ĐÃ TỰ ĐỘNG LẤY THÀNH CÔNG MÃ OTP TIKTOK: <REDACTED>")
                                    return code

                    elif resp.status_code == 401:
                        # Refresh access token
                        access_token = await cls.get_access_token_from_refresh_token(refresh_token)
                        if access_token:
                            headers = {"Authorization": f"Bearer {access_token}"}

            except Exception as e:
                logger.warning(f"Lỗi khi kiểm tra hòm thư Hotmail: {e}")

            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

        return None

    @staticmethod
    def is_microsoft_email(email_addr: Optional[str]) -> bool:
        """Kiểm tra email có thuộc hệ sinh thái Microsoft (@hotmail.com, @outlook.com, @live.com, @msn.com) không."""
        if not email_addr or "@" not in email_addr:
            return False
        domain = email_addr.strip().lower().split("@")[-1]
        return domain in {"hotmail.com", "outlook.com", "live.com", "msn.com"}

    @staticmethod
    def _decode_mime_str(raw_val: Optional[str]) -> str:
        if not raw_val:
            return ""
        parts = []
        for chunk, enc in decode_header(raw_val):
            if isinstance(chunk, bytes):
                parts.append(chunk.decode(enc or "utf-8", errors="ignore"))
            else:
                parts.append(str(chunk))
        return "".join(parts)

    @staticmethod
    def _extract_imap_uids_sync(email_addr: str, email_password: str) -> Set[str]:
        try:
            with imaplib.IMAP4_SSL("outlook.office365.com", 993, timeout=12) as mail:
                mail.login(email_addr.strip(), email_password)
                mail.select("INBOX", readonly=True)
                status, data = mail.uid("search", None, "ALL")
                if status == "OK" and data and data[0]:
                    return {uid.decode("utf-8", errors="ignore") for uid in data[0].split()[-15:]}
        except Exception as e:
            logger.debug(f"IMAP snapshot không khả dụng cho {email_addr}: {e}")
        return set()

    @classmethod
    async def get_latest_imap_uids(cls, email_addr: Optional[str], email_password: Optional[str]) -> Set[str]:
        if not email_addr or not email_password:
            return set()
        return await asyncio.to_thread(cls._extract_imap_uids_sync, email_addr, email_password)

    @classmethod
    def _poll_imap_once_sync(
        cls,
        email_addr: str,
        email_password: str,
        exclude_uids: Set[str]
    ) -> Tuple[Optional[str], bool]:
        """Trả về (otp_code, auth_failed)."""
        try:
            with imaplib.IMAP4_SSL("outlook.office365.com", 993, timeout=12) as mail:
                mail.login(email_addr.strip(), email_password)
                mail.select("INBOX", readonly=True)
                status, data = mail.uid("search", None, "ALL")
                if status != "OK" or not data or not data[0]:
                    return None, False
                uids = [u.decode("utf-8", errors="ignore") for u in data[0].split()[-8:]]
                for uid in reversed(uids):
                    if uid in exclude_uids:
                        continue
                    st, msg_data = mail.uid("fetch", uid, "(RFC822)")
                    if st != "OK" or not msg_data or not msg_data[0]:
                        continue
                    raw_bytes = msg_data[0][1]
                    if not isinstance(raw_bytes, bytes):
                        continue
                    msg = py_email.message_from_bytes(raw_bytes)
                    subj = cls._decode_mime_str(msg.get("Subject"))
                    from_addr = cls._decode_mime_str(msg.get("From")).lower()
                    body_text = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            ctype = part.get_content_type()
                            if ctype in ("text/plain", "text/html"):
                                payload = part.get_payload(decode=True)
                                if payload:
                                    body_text += payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
                    else:
                        payload = msg.get_payload(decode=True)
                        if payload:
                            body_text = payload.decode(msg.get_content_charset() or "utf-8", errors="ignore")

                    if "tiktok" in from_addr or "tiktok" in subj.lower() or "tiktok" in body_text.lower():
                        m_code = re.search(r"\b(\d{6})\b", subj) or re.search(r"\b(\d{6})\b", body_text)
                        if m_code:
                            return m_code.group(1), False
                return None, False
        except imaplib.IMAP4.error as e:
            logger.warning(f"IMAP Basic Auth bị từ chối cho {email_addr}: {e}")
            return None, True
        except Exception as e:
            logger.warning(f"Lỗi đọc IMAP cho {email_addr}: {e}")
            return None, False

    @classmethod
    async def fetch_tiktok_otp_imap(
        cls,
        email_addr: str,
        email_password: str,
        wait_seconds: int = 30,
        poll_interval: float = 2.5,
        exclude_uids: Optional[Set[str]] = None
    ) -> Tuple[Optional[str], bool]:
        exclude = exclude_uids or set()
        elapsed = 0.0
        while elapsed < wait_seconds:
            code, auth_failed = await asyncio.to_thread(
                cls._poll_imap_once_sync, email_addr, email_password, exclude
            )
            if code:
                logger.info(f"ĐÃ TỰ ĐỘNG LẤY MÃ OTP TIKTOK QUA IMAP ({email_addr}): <REDACTED>")
                return code, False
            if auth_failed:
                return None, True
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval
        return None, False

    @classmethod
    async def fetch_tiktok_otp_webmail(
        cls,
        context: Any,
        email_addr: str,
        email_password: str,
        wait_seconds: int = 50
    ) -> Optional[str]:
        """Fallback: mở tab phụ đăng nhập outlook.live.com để đọc mã OTP TikTok."""
        if not context or not email_addr or not email_password:
            return None
        mail_page = None
        try:
            mail_page = await context.new_page()
            logger.info(f"Mở tab phụ outlook.live.com để lấy OTP cho {email_addr}...")
            await mail_page.goto(
                "https://login.live.com/login.srf?wa=wsignin1.0&rpsnv=13&rver=7.0.6737.0&wp=MBI_SSL&wreply=https%3a%2f%2foutlook.live.com%2fowa%2f%3fnlp%3d1&id=292841",
                wait_until="domcontentloaded",
                timeout=25000,
            )

            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait_seconds
            email_entered = False
            pwd_entered = False

            while loop.time() < deadline:
                url = mail_page.url.lower()
                if "login.live.com" in url or "login.microsoftonline.com" in url:
                    email_input = mail_page.locator("input[type='email'], input[name='loginfmt']").first
                    if not email_entered and await email_input.is_visible():
                        await email_input.fill(email_addr.strip())
                        await mail_page.locator("input[type='submit'], button[type='submit'], #idSIButton9").first.click()
                        email_entered = True
                        await asyncio.sleep(1.5)
                        continue

                    use_pwd_btn = mail_page.locator(
                        "button:has-text('Sử dụng mật khẩu của bạn'), "
                        "span:has-text('Sử dụng mật khẩu của bạn'), "
                        "a:has-text('Sử dụng mật khẩu của bạn'), "
                        "div[role='button']:has-text('Sử dụng mật khẩu của bạn'), "
                        "button:has-text('Use your password'), "
                        "span:has-text('Use your password'), "
                        "a:has-text('Use your password'), "
                        "#idA_PWD_SwitchToPassword"
                    ).first
                    if not pwd_entered and await use_pwd_btn.count() > 0:
                        try:
                            await use_pwd_btn.scroll_into_view_if_needed()
                            await use_pwd_btn.click(force=True)
                            await asyncio.sleep(1.5)
                            continue
                        except Exception:
                            pass

                    pwd_input = mail_page.locator("input[type='password'], input[name='passwd']").first
                    if not pwd_entered and await pwd_input.is_visible():
                        await pwd_input.fill(email_password)
                        await mail_page.locator("input[type='submit'], button[type='submit'], #idSIButton9").first.click()
                        pwd_entered = True
                        await asyncio.sleep(2.0)
                        continue

                    stay_btn = mail_page.locator("#acceptButton, #idSIButton9, button:has-text('Yes'), button:has-text('Có')").first
                    if await stay_btn.is_visible():
                        await stay_btn.click()
                        await asyncio.sleep(2.0)
                        continue

                if "outlook.live.com/mail" in url:
                    tiktok_row = mail_page.locator("[role='option']:has-text('TikTok'), div:has-text('TikTok')").first
                    if await tiktok_row.is_visible():
                        try:
                            await tiktok_row.click()
                            await asyncio.sleep(1.2)
                        except Exception:
                            pass
                    body_text = await mail_page.inner_text("body")
                    m_code = re.search(r"\b(\d{6})\b", body_text)
                    if "tiktok" in body_text.lower() and m_code:
                        code = m_code.group(1)
                        logger.info(f"Đã tự động lấy mã OTP TikTok qua Webmail ({email_addr}).")
                        return code

                await asyncio.sleep(2.0)
        except Exception as e:
            logger.warning(f"Lỗi fallback Webmail outlook.live.com ({email_addr}): {e}")
        finally:
            if mail_page is not None:
                try:
                    await mail_page.close()
                except Exception:
                    pass
        return None

    @classmethod
    async def fetch_tiktok_otp_smart(
        cls,
        refresh_token: Optional[str] = None,
        email_addr: Optional[str] = None,
        email_password: Optional[str] = None,
        context: Any = None,
        wait_seconds: int = 70,
        poll_interval: float = 2.5,
        min_datetime: Optional[datetime] = None,
        exclude_msg_ids: Optional[Set[str]] = None
    ) -> Optional[str]:
        """Điều phối tự động lấy OTP: OAuth2 Graph API -> IMAP -> Webmail outlook.live.com."""
        if cls.is_microsoft_token(refresh_token):
            return await cls.fetch_latest_tiktok_otp(
                refresh_token=refresh_token,
                wait_seconds=wait_seconds,
                poll_interval=poll_interval,
                min_datetime=min_datetime,
                exclude_msg_ids=exclude_msg_ids,
            )

        if cls.is_microsoft_email(email_addr) and email_password:
            code, auth_failed = await cls.fetch_tiktok_otp_imap(
                email_addr=email_addr,
                email_password=email_password,
                wait_seconds=25 if context else wait_seconds,
                poll_interval=poll_interval,
                exclude_uids=exclude_msg_ids,
            )
            if code:
                return code
            if context and (auth_failed or wait_seconds > 25):
                return await cls.fetch_tiktok_otp_webmail(
                    context=context,
                    email_addr=email_addr,
                    email_password=email_password,
                    wait_seconds=45,
                )
        return None


