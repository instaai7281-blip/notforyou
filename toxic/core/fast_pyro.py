import asyncio
import os
import math
import time
import inspect
import logging
import functools
from hashlib import sha256
from typing import Union, Optional, Callable, BinaryIO, AsyncGenerator

import pyrogram
from pyrogram import Client, filters, raw, utils
from pyrogram.file_id import FileId, FileType, ThumbnailSource
from pyrogram.session import Session, Auth
from pyrogram.crypto import aes
from pyrogram.errors import FloodWait, CDNFileHashMismatch, VolumeLocNotFound
try:
    from pyrogram.errors import FloodPremiumWait
except ImportError:
    FloodPremiumWait = FloodWait

log = logging.getLogger(__name__)

_patched = False

def patch_pyrogram_downloader():
    """
    Patches Pyrogram's internal `Client.get_file` to use 512KB (524288 bytes) chunks.
    
    Standard Telegram user accounts without Telegram Premium encounter a strict
    14-16 second FloodWait on DC1/DC2/DC5 when requesting 1024KB (1MB) chunks via
    `upload.GetFile`. Using 512KB chunks bypasses this rate limiter completely and
    allows full-speed sequential downloading without 15-second wait loops!
    """
    global _patched
    if _patched:
        return
    _patched = True

    orig_get_file = Client.get_file

    async def _safe_invoke_get_file(session, req, max_retries=10):
        """Invokes upload.GetFile with robust retry on FloodPremiumWait and FloodWait."""
        for attempt in range(max_retries):
            try:
                return await session.invoke(req, sleep_threshold=60)
            except (FloodPremiumWait, FloodWait) as fw:
                wait_time = getattr(fw, "value", None) or getattr(fw, "x", None) or 15
                log.warning(f"[FastPyro] Caught {type(fw).__name__} ({wait_time}s) in get_file. Sleeping {wait_time + 1}s (attempt {attempt+1}/{max_retries})...")
                await asyncio.sleep(wait_time + 1)
            except Exception as e:
                # Some Pyrogram versions raise generic RPCError with FLOOD_PREMIUM_WAIT_X in str
                err_str = str(e).upper()
                if "FLOOD_PREMIUM_WAIT" in err_str or "FLOOD_WAIT" in err_str:
                    import re
                    digits = re.findall(r'\d+', str(e))
                    wait_sec = int(digits[-1]) if digits else 15
                    log.warning(f"[FastPyro] Caught flood regex ({wait_sec}s): {e}. Sleeping {wait_sec + 1}s...")
                    await asyncio.sleep(wait_sec + 1)
                else:
                    raise e
        return await session.invoke(req, sleep_threshold=60)

    async def optimized_get_file(
        self: Client,
        file_id: FileId,
        file_size: int = 0,
        limit: int = 0,
        offset: int = 0,
        progress: Callable = None,
        progress_args: tuple = ()
    ) -> Optional[AsyncGenerator[bytes, None]]:
        async with self.get_file_semaphore:
            file_type = file_id.file_type

            if file_type == FileType.CHAT_PHOTO:
                if file_id.chat_id > 0:
                    peer = raw.types.InputPeerUser(
                        user_id=file_id.chat_id,
                        access_hash=file_id.chat_access_hash
                    )
                else:
                    if file_id.chat_access_hash == 0:
                        peer = raw.types.InputPeerChat(
                            chat_id=-file_id.chat_id
                        )
                    else:
                        peer = raw.types.InputPeerChannel(
                            channel_id=utils.get_channel_id(file_id.chat_id),
                            access_hash=file_id.chat_access_hash
                        )

                location = raw.types.InputPeerPhotoFileLocation(
                    peer=peer,
                    photo_id=file_id.media_id,
                    big=file_id.thumbnail_source == ThumbnailSource.CHAT_PHOTO_BIG
                )
            elif file_type == FileType.PHOTO:
                location = raw.types.InputPhotoFileLocation(
                    id=file_id.media_id,
                    access_hash=file_id.access_hash,
                    file_reference=file_id.file_reference,
                    thumb_size=file_id.thumbnail_size
                )
            else:
                location = raw.types.InputDocumentFileLocation(
                    id=file_id.media_id,
                    access_hash=file_id.access_hash,
                    file_reference=file_id.file_reference,
                    thumb_size=file_id.thumbnail_size
                )

            current = 0
            total = abs(limit) or (1 << 31) - 1
            # 512KB chunks bypass the Telegram non-premium 15-second DC floodwait rate limit!
            chunk_size = 512 * 1024
            offset_bytes = abs(offset) * chunk_size

            dc_id = file_id.dc_id

            if not hasattr(self, "_cached_media_sessions"):
                self._cached_media_sessions = {}

            session = self._cached_media_sessions.get(dc_id)
            _sess_alive = bool(
                session and (
                    getattr(session, "is_connected", False)
                    or (hasattr(session, "is_started") and session.is_started.is_set())
                )
            )
            if not _sess_alive:
                if session:
                    try:
                        await session.stop()
                    except Exception:
                        pass
                session = Session(
                    self, dc_id,
                    await Auth(self, dc_id, await self.storage.test_mode()).create()
                    if dc_id != await self.storage.dc_id()
                    else await self.storage.auth_key(),
                    await self.storage.test_mode(),
                    is_media=True
                )

                await session.start()

                if dc_id != await self.storage.dc_id():
                    exported_auth = await self.invoke(
                        raw.functions.auth.ExportAuthorization(
                            dc_id=dc_id
                        )
                    )

                    await session.invoke(
                        raw.functions.auth.ImportAuthorization(
                            id=exported_auth.id,
                            bytes=exported_auth.bytes
                        )
                    )

                self._cached_media_sessions[dc_id] = session

            try:

                r = await _safe_invoke_get_file(
                    session,
                    raw.functions.upload.GetFile(
                        location=location,
                        offset=offset_bytes,
                        limit=chunk_size
                    )
                )

                if isinstance(r, raw.types.upload.File):
                    while True:
                        chunk = r.bytes

                        yield chunk

                        current += 1
                        offset_bytes += chunk_size

                        if progress:
                            func = functools.partial(
                                progress,
                                min(offset_bytes, file_size)
                                if file_size != 0
                                else offset_bytes,
                                file_size,
                                *progress_args
                            )

                            if inspect.iscoroutinefunction(progress):
                                await func()
                            else:
                                await self.loop.run_in_executor(self.executor, func)

                        if len(chunk) < chunk_size or current >= total:
                            break

                        # Removed artificial delay for high speed
                        await asyncio.sleep(0)
                        r = await _safe_invoke_get_file(
                            session,
                            raw.functions.upload.GetFile(
                                location=location,
                                offset=offset_bytes,
                                limit=chunk_size
                            )
                        )

                elif isinstance(r, raw.types.upload.FileCdnRedirect):
                    cdn_session = Session(
                        self, r.dc_id, await Auth(self, r.dc_id, await self.storage.test_mode()).create(),
                        await self.storage.test_mode(), is_media=True, is_cdn=True
                    )

                    try:
                        await cdn_session.start()

                        while True:
                            r2 = await cdn_session.invoke(
                                raw.functions.upload.GetCdnFile(
                                    file_token=r.file_token,
                                    offset=offset_bytes,
                                    limit=chunk_size
                                )
                            )

                            if isinstance(r2, raw.types.upload.CdnFileReuploadNeeded):
                                try:
                                    await session.invoke(
                                        raw.functions.upload.ReuploadCdnFile(
                                            file_token=r.file_token,
                                            request_token=r2.request_token
                                        )
                                    )
                                except VolumeLocNotFound:
                                    break
                                else:
                                    continue

                            chunk = r2.bytes

                            # https://core.telegram.org/cdn#decrypting-files
                            decrypted_chunk = aes.ctr256_decrypt(
                                chunk,
                                r.encryption_key,
                                bytearray(
                                    r.encryption_iv[:-4]
                                    + (offset_bytes // 16).to_bytes(4, "big")
                                )
                            )

                            hashes = await session.invoke(
                                raw.functions.upload.GetCdnFileHashes(
                                    file_token=r.file_token,
                                    offset=offset_bytes
                                )
                            )

                            # https://core.telegram.org/cdn#verifying-files
                            for i, h in enumerate(hashes):
                                cdn_chunk = decrypted_chunk[h.limit * i: h.limit * (i + 1)]
                                CDNFileHashMismatch.check(
                                    h.hash == sha256(cdn_chunk).digest(),
                                    "h.hash == sha256(cdn_chunk).digest()"
                                )

                            yield decrypted_chunk

                            current += 1
                            offset_bytes += chunk_size

                            if progress:
                                func = functools.partial(
                                    progress,
                                    min(offset_bytes, file_size) if file_size != 0 else offset_bytes,
                                    file_size,
                                    *progress_args
                                )

                                if inspect.iscoroutinefunction(progress):
                                    await func()
                                else:
                                    await self.loop.run_in_executor(self.executor, func)

                            if len(chunk) < chunk_size or current >= total:
                                break
                            # Removed artificial delay for high speed
                        await asyncio.sleep(0)
                    except Exception as e:
                        raise e
                    finally:
                        await cdn_session.stop()
            except (pyrogram.StopTransmission, pyrogram.errors.FloodWait, FloodPremiumWait, pyrogram.errors.FileReferenceExpired):
                raise
            except Exception as e:
                # Evict broken media session so it reconnects on next request
                if hasattr(self, "_cached_media_sessions") and dc_id in self._cached_media_sessions:
                    self._cached_media_sessions.pop(dc_id, None)
                try:
                    await session.stop()
                except Exception:
                    pass
                log.exception(e)
                raise

    Client.get_file = optimized_get_file
    print("[FastPyro] Patched Pyrogram get_file chunk_size to 512KB for zero-floodwait downloads.")

    # Patch Session.stop and Session.restart to prevent RuntimeError during concurrent/dead TCP stream shutdown
    orig_session_stop = Session.stop
    orig_session_restart = Session.restart

    async def safe_session_stop(self):
        try:
            await orig_session_stop(self)
        except (RuntimeError, asyncio.CancelledError, OSError, Exception) as stop_err:
            log.debug(f"[FastPyro] Suppressed Session.stop error during cleanup: {type(stop_err).__name__}: {stop_err}")
            for task_attr in ("recv_task", "ping_task"):
                t = getattr(self, task_attr, None)
                if t and not t.done():
                    t.cancel()
                    try:
                        await t
                    except BaseException:
                        pass
            conn = getattr(self, "connection", None)
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
            try:
                self.is_started.clear()
            except Exception:
                pass

    async def safe_session_restart(self):
        lock = getattr(self, "_fastpyro_restart_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._fastpyro_restart_lock = lock
        async with lock:
            try:
                await safe_session_stop(self)
                await self.start()
            except (RuntimeError, OSError, asyncio.TimeoutError) as rest_err:
                log.warning(f"[FastPyro] Session.restart recovered from {type(rest_err).__name__}: {rest_err}. Backing off 5s before retry...")
                await safe_session_stop(self)
                await asyncio.sleep(5.0)
                await self.start()

    Session.stop = safe_session_stop
    Session.restart = safe_session_restart
    print("[FastPyro] Patched Pyrogram Session.stop & Session.restart for RuntimeError-free reconnects.")

    orig_handle_updates = getattr(Client, "handle_updates", None)
    if orig_handle_updates:
        async def safe_handle_updates(self, *args, **kwargs):
            try:
                return await orig_handle_updates(self, *args, **kwargs)
            except (OSError, TimeoutError, asyncio.TimeoutError, ConnectionError, asyncio.CancelledError) as upd_err:
                log.debug(f"[FastPyro] Suppressed transient handle_updates error: {type(upd_err).__name__}: {upd_err}")
                return None
            except Exception as upd_err:
                err_s = str(upd_err).lower()
                if any(k in err_s for k in ("connection lost", "timed out", "timeout", "transport", "not connected")):
                    log.debug(f"[FastPyro] Suppressed handle_updates network error: {upd_err}")
                    return None
                raise

        Client.handle_updates = safe_handle_updates
        print("[FastPyro] Patched Pyrogram Client.handle_updates to suppress transient OSError/TimeoutError task crashes.")


async def download_chunk(client, dc_id, file_id, offset, limit):
    return await client.get_file_chunk(dc_id, file_id, offset, limit)

async def fast_download(client, message, file_name, progress_bar, progress_args):
    return await client.download_media(
        message,
        file_name=file_name,
        progress=progress_bar,
        progress_args=progress_args
    )

async def fast_upload(client, file_path, caption, thumb, duration, width, height, progress_bar, progress_args):
    ext = file_path.split('.')[-1].lower()
    if ext in ['mp4', 'mkv', 'mov']:
        return await client.send_video(
            chat_id=progress_args[1].chat.id,
            video=file_path,
            caption=caption,
            thumb=thumb,
            duration=duration,
            width=width,
            height=height,
            progress=progress_bar,
            progress_args=progress_args
        )
    else:
        return await client.send_document(
            chat_id=progress_args[1].chat.id,
            document=file_path,
            caption=caption,
            thumb=thumb,
            progress=progress_bar,
            progress_args=progress_args
        )
