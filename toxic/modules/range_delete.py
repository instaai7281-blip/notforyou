import asyncio
import re
import time
from pyrogram import filters, Client
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery

from toxic import app, pro_clients, get_client
from toxic.core.mongo.db import admin_filter, is_admin_or_owner

_PENDING_DELRANGE_JOBS = {}  # job_id -> dict
_PENDING_DELRANGE_INPUT = {}  # user_id -> {"step": 1|2, "first_link": str|None, "chat_id": int, "ts": float}
_ACTIVE_DELRANGE = {}  # user_id -> {"running": bool}


def _parse_post_link(link: str):
    """
    Parses a Telegram post link into (chat_id_or_username, msg_id).
    Supports:
      - https://t.me/c/1234567890/50
      - https://t.me/c/1234567890/12/50  (forum topic post)
      - https://t.me/channel_username/50
      - tg://openmessage?chat_id=-1001234567890&message_id=50
    """
    if not link:
        return None, None
    s = str(link).strip().split("?")[0].rstrip("/")
    full = str(link).strip()

    if "tg://openmessage" in full:
        c_m = re.search(r"chat_id=(-?\d+)", full)
        m_m = re.search(r"message_id=(\d+)", full)
        if c_m and m_m:
            return int(c_m.group(1)), int(m_m.group(1))
        return None, None

    # Private /c/ link (optional topic id before post id)
    m_priv = re.search(r"(?:t\.me|telegram\.me|telegram\.dog)/c/(\d+)/(?:(\d+)/)?(\d+)$", s)
    if m_priv:
        raw_cid = m_priv.group(1)
        chat_id = int(f"-100{raw_cid}")
        msg_id = int(m_priv.group(3))
        return chat_id, msg_id

    # Public username link
    m_pub = re.search(r"(?:t\.me|telegram\.me|telegram\.dog)/([A-Za-z0-9_]+)/(?:(\d+)/)?(\d+)$", s)
    if m_pub and m_pub.group(1).lower() not in ("c", "s", "joinchat", "addstickers"):
        uname = m_pub.group(1)
        msg_id = int(m_pub.group(3))
        return uname, msg_id

    return None, None


def _same_chat(c1, c2) -> bool:
    if c1 == c2:
        return True
    s1 = str(c1).lstrip("@").lower()
    s2 = str(c2).lstrip("@").lower()
    if s1 == s2:
        return True
    n1 = s1.replace("-100", "").lstrip("-")
    n2 = s2.replace("-100", "").lstrip("-")
    return bool(n1.isdigit() and n2.isdigit() and n1 == n2)


async def _build_client_pool(user_id: int):
    """Returns ordered list of available clients: [app, userbot, pro_clients...]."""
    pool = [app]
    try:
        from toxic.core.userbot_manager import get_or_create_userbot
        ub = await asyncio.wait_for(get_or_create_userbot(user_id), timeout=15.0)
        if ub and getattr(ub, "is_connected", False) and ub not in pool:
            pool.append(ub)
    except Exception:
        pass
    try:
        for pc in (pro_clients or []):
            if pc and getattr(pc, "is_connected", False) and pc not in pool:
                pool.append(pc)
    except Exception:
        pass
    return pool


async def _try_delete_chunk(clients, chat_id, chunk_ids):
    """Deletes a batch of message IDs using bot first, then userbot fallback."""
    last_err = None
    for cl in clients:
        try:
            kwargs = {"chat_id": chat_id, "message_ids": chunk_ids}
            if cl != app:
                kwargs["revoke"] = True
            await cl.delete_messages(**kwargs)
            return len(chunk_ids), cl, None
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 5)) + 1
            await asyncio.sleep(wait_s)
            try:
                await cl.delete_messages(**kwargs)
                return len(chunk_ids), cl, None
            except Exception as e2:
                last_err = e2
        except Exception as e:
            last_err = e
            continue
    return 0, None, last_err


async def _queue_confirmation(client: Client, message: Message, user_id: int, first_link: str, last_link: str):
    c1, id1 = _parse_post_link(first_link)
    c2, id2 = _parse_post_link(last_link)

    if not c1 or not id1:
        await message.reply_text("❌ **Invalid FIRST post link!**\nExample: `https://t.me/c/1234567890/10` or `https://t.me/channel/10`")
        return
    if not c2 or not id2:
        await message.reply_text("❌ **Invalid LAST post link!**\nExample: `https://t.me/c/1234567890/150` or `https://t.me/channel/150`")
        return
    if not _same_chat(c1, c2):
        await message.reply_text("❌ **Both links must be from the SAME channel/group!**")
        return

    start_id, end_id = (id1, id2) if id1 <= id2 else (id2, id1)
    total = (end_id - start_id) + 1
    if total > 50000:
        await message.reply_text(f"⚠️ Range too large (`{total:,}` messages). Max `50,000` per run.")
        return

    chat_title = str(c1)
    resolved_cid = c1
    try:
        ch = await client.get_chat(c1)
        chat_title = getattr(ch, "title", None) or str(c1)
        resolved_cid = getattr(ch, "id", c1)
    except Exception:
        pass

    job_id = f"dr_{user_id}_{int(time.time())}"
    _PENDING_DELRANGE_JOBS[job_id] = {
        "user_id": user_id,
        "chat_id": resolved_cid,
        "raw_chat": c1,
        "chat_title": chat_title,
        "start_id": start_id,
        "end_id": end_id,
        "total": total,
    }

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🗑️ Confirm Delete", callback_data=f"delrange_go_{job_id}"),
            InlineKeyboardButton("❌ Cancel", callback_data=f"delrange_cancel_{job_id}"),
        ]
    ])
    await message.reply_text(
        f"⚠️ <b>CONFIRM RANGE DELETE</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📢 <b>Channel/Group:</b> <code>{chat_title}</code>\n"
        f"🆔 <b>Chat ID:</b> <code>{resolved_cid}</code>\n"
        f"🔢 <b>Range:</b> <code>#{start_id}</code> ➔ <code>#{end_id}</code>\n"
        f"📦 <b>Total IDs:</b> <code>{total:,}</code>\n\n"
        f"<i>Uses Bot first, then automatically falls back to Userbot if needed.</i>\n"
        f"<b>Are you sure you want to delete these messages?</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


@app.on_message(filters.command(["delrange", "deleterange", "cdel", "delposts", "deletefromchannel"]) & admin_filter, group=-98)
async def delrange_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    if _ACTIVE_DELRANGE.get(user_id, {}).get("running"):
        await message.reply_text("⚠️ **A range delete task is already running!** Stop it first.")
        message.stop_propagation()
        return

    args = message.command[1:] if message.command else []
    if len(args) >= 2:
        _PENDING_DELRANGE_INPUT.pop(user_id, None)
        await _queue_confirmation(client, message, user_id, args[0], args[1])
        message.stop_propagation()
        return

    _PENDING_DELRANGE_INPUT[user_id] = {
        "step": 1,
        "first_link": None,
        "chat_id": message.chat.id,
        "ts": time.time(),
    }
    await message.reply_text(
        "🗑️ <b>CHANNEL RANGE DELETE</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "1️⃣ Send the <b>FIRST post link</b> to start deleting from:\n\n"
        "<i>• Private:</i> <code>https://t.me/c/1234567890/10</code>\n"
        "<i>• Public:</i> <code>https://t.me/channel_name/10</code>\n\n"
        "<i>Send /cancel to abort.</i>",
        parse_mode=ParseMode.HTML,
    )
    message.stop_propagation()


@app.on_message(filters.private & filters.text, group=-98)
async def delrange_link_listener(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id or user_id not in _PENDING_DELRANGE_INPUT:
        return
    state = _PENDING_DELRANGE_INPUT.get(user_id)
    if not state or (time.time() - state.get("ts", 0) > 300):
        _PENDING_DELRANGE_INPUT.pop(user_id, None)
        return
    if message.chat.id != state.get("chat_id"):
        return
    if not is_admin_or_owner(user_id):
        _PENDING_DELRANGE_INPUT.pop(user_id, None)
        return

    txt = (message.text or "").strip()
    if txt.lower() == "/cancel":
        _PENDING_DELRANGE_INPUT.pop(user_id, None)
        await message.reply_text("❌ **Range delete cancelled.**")
        message.stop_propagation()
        return

    if state["step"] == 1:
        c1, id1 = _parse_post_link(txt)
        if not c1 or not id1:
            await message.reply_text(
                "❌ **Invalid FIRST post link!**\n"
                "Example: `https://t.me/c/1234567890/10` or `https://t.me/channel/10`\n\n"
                "_Send `/cancel` to abort._"
            )
            message.stop_propagation()
            return
        state["step"] = 2
        state["first_link"] = txt
        state["ts"] = time.time()
        await message.reply_text(
            f"✅ <b>First link saved:</b> <code>#{id1}</code>\n\n"
            "2️⃣ Now send the <b>LAST post link</b> to stop deleting at:\n\n"
            "<i>Send /cancel to abort.</i>",
            parse_mode=ParseMode.HTML,
        )
        message.stop_propagation()
        return

    if state["step"] == 2:
        first_link = state["first_link"]
        _PENDING_DELRANGE_INPUT.pop(user_id, None)
        await _queue_confirmation(client, message, user_id, first_link, txt)
        message.stop_propagation()
        return


@app.on_callback_query(filters.regex(r"^delrange_(go|cancel)_(.+)$") & admin_filter)
async def delrange_confirm_cb(client: Client, query: CallbackQuery):
    action = query.matches[0].group(1)
    job_id = query.matches[0].group(2)
    user_id = query.from_user.id

    job = _PENDING_DELRANGE_JOBS.pop(job_id, None)
    if not job:
        await query.answer("⚠️ This confirmation expired.", show_alert=True)
        return
    if job["user_id"] != user_id and not is_admin_or_owner(user_id):
        await query.answer("❌ Not authorized!", show_alert=True)
        return

    if action == "cancel":
        await query.answer("Cancelled.")
        try:
            await query.message.edit_text("❌ **Range delete cancelled.**")
        except Exception:
            pass
        return

    if _ACTIVE_DELRANGE.get(user_id, {}).get("running"):
        await query.answer("⚠️ A range delete is already running!", show_alert=True)
        return

    await query.answer("🗑️ Starting range delete...")
    _ACTIVE_DELRANGE[user_id] = {"running": True}
    stop_kb = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Deleting", callback_data=f"delrange_stop_{user_id}")]])
    status_msg = query.message

    chat_id = job["chat_id"]
    chat_title = job["chat_title"]
    start_id = job["start_id"]
    end_id = job["end_id"]
    total = job["total"]

    clients = await _build_client_pool(user_id)
    # If chat_id wasn't resolved to int by bot, try resolving via userbot
    if isinstance(chat_id, str):
        for cl in clients:
            try:
                ch = await cl.get_chat(chat_id)
                chat_id = getattr(ch, "id", chat_id)
                chat_title = getattr(ch, "title", None) or chat_title
                break
            except Exception:
                pass

    all_ids = list(range(start_id, end_id + 1))
    chunks = [all_ids[i:i + 100] for i in range(0, len(all_ids), 100)]

    deleted_ok = 0
    failed_count = 0
    processed = 0
    used_clients = set()
    last_err = None
    last_ui = 0.0
    t_start = time.time()

    try:
        for chunk in chunks:
            if not _ACTIVE_DELRANGE.get(user_id, {}).get("running", False):
                break

            d_cnt, used_cl, err = await _try_delete_chunk(clients, chat_id, chunk)
            if d_cnt > 0:
                deleted_ok += d_cnt
                if used_cl:
                    used_clients.add("Bot" if used_cl == app else "Userbot")
            else:
                # Fallback: try smaller 20-msg subchunks so a single protected/bad ID doesn't fail all 100
                last_err = err
                for j in range(0, len(chunk), 20):
                    if not _ACTIVE_DELRANGE.get(user_id, {}).get("running", False):
                        break
                    sub = chunk[j:j + 20]
                    sd, su, se = await _try_delete_chunk(clients, chat_id, sub)
                    if sd > 0:
                        deleted_ok += sd
                        if su:
                            used_clients.add("Bot" if su == app else "Userbot")
                    else:
                        failed_count += len(sub)
                        last_err = se

            processed += len(chunk)
            now = time.time()
            if (now - last_ui >= 2.5) or processed >= total:
                last_ui = now
                pct = int((processed / total) * 100) if total > 0 else 100
                bar = "▰" * (pct // 10) + "▱" * (10 - (pct // 10))
                try:
                    await status_msg.edit_text(
                        f"🗑️ <b>DELETING FROM CHANNEL...</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"📢 <b>Target:</b> <code>{chat_title}</code>\n"
                        f"📊 <code>[{bar}]</code> <b>{pct}%</b>\n"
                        f"🔢 <b>Processed:</b> <code>{processed:,}/{total:,}</code>\n"
                        f"✅ <b>Deleted:</b> <code>{deleted_ok:,}</code> | ❌ <b>Failed:</b> <code>{failed_count:,}</code>\n"
                        f"⚙️ <b>Via:</b> <code>{', '.join(sorted(used_clients)) or 'Checking...'}</code>",
                        parse_mode=ParseMode.HTML,
                        reply_markup=stop_kb,
                    )
                except Exception:
                    pass
            await asyncio.sleep(0.15)
    finally:
        stopped_early = not _ACTIVE_DELRANGE.get(user_id, {}).get("running", False)
        _ACTIVE_DELRANGE.pop(user_id, None)

    elapsed = round(time.time() - t_start, 1)
    status_hdr = "🛑 <b>RANGE DELETE STOPPED</b>" if stopped_early else "✅ <b>RANGE DELETE COMPLETED!</b>"
    err_line = f"\n⚠️ <b>Last Error:</b> <code>{str(last_err)[:160]}</code>" if (failed_count > 0 and last_err) else ""
    try:
        await status_msg.edit_text(
            f"{status_hdr}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📢 <b>Target:</b> <code>{chat_title}</code> (<code>{chat_id}</code>)\n"
            f"🔢 <b>Range:</b> <code>#{start_id}</code> ➔ <code>#{end_id}</code>\n"
            f"✅ <b>Deleted:</b> <code>{deleted_ok:,}</code>\n"
            f"❌ <b>Failed:</b> <code>{failed_count:,}</code>\n"
            f"⚙️ <b>Deleted Via:</b> <code>{', '.join(sorted(used_clients)) or 'None'}</code>\n"
            f"⏱️ <b>Time:</b> <code>{elapsed}s</code>"
            f"{err_line}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^delrange_stop_(\d+)$") & admin_filter)
async def delrange_stop_cb(_, query: CallbackQuery):
    req_uid = int(query.matches[0].group(1))
    if query.from_user.id != req_uid and not is_admin_or_owner(query.from_user.id):
        await query.answer("❌ Not authorized!", show_alert=True)
        return
    if req_uid in _ACTIVE_DELRANGE:
        _ACTIVE_DELRANGE[req_uid]["running"] = False
        await query.answer("🛑 Stopping range delete...", show_alert=True)
    else:
        await query.answer("ℹ️ No active delete task.", show_alert=True)
