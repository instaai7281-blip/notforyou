# ---------------------------------------------------
# File Name: __main__.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan



# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# ---------------------------------------------------

import asyncio
import importlib
import gc
from pyrogram import idle
from toxic.modules import ALL_MODULES
from toxic.core.mongo.plans_db import check_and_remove_expired_users, check_and_remove_expired_mirror_users
from aiojobs import create_scheduler

# ----------------------------Bot-Start---------------------------- #

loop = asyncio.get_event_loop()

async def optimized_memory_cleanup():
    while True:
        # Purani aur unused memory manually free karo
        collected = gc.collect()
        print(f"[MEMORY] Garbage collected: {collected} objects freed.")
        
        # Har 10 minute mein memory cleanup run hoga taaki RAM overload na ho
        await asyncio.sleep(600)


# Function to schedule expiry checks & bio message auto-deletions
async def schedule_expiry_check():
    scheduler = await create_scheduler()
    while True:
        await scheduler.spawn(check_and_remove_expired_users())
        await scheduler.spawn(check_and_remove_expired_mirror_users())
        try:
            from toxic import app
            from toxic.core.bio_check import check_pending_bio_auto_deletions
            await scheduler.spawn(check_pending_bio_auto_deletions(app))
        except Exception:
            pass
        await asyncio.sleep(60)  # Check every 60 seconds


# Function to broadcast upgrade plans daily at 7 PM
async def daily_plans_broadcast_task():
    try:
        from toxic.core.mongo.users_db import get_all_registered_users
        from toxic.core.func import chk_user
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from toxic import app
        
        users = await get_all_registered_users()
        upgrade_msg = (
            "⚡ **𝖴𝗉𝗀𝗋𝖺𝖽𝖾 𝗍𝗈 𝖯𝖱𝖮!** ⚡\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "✨ **𝖴𝗇𝗅𝗈𝖼𝗄 𝖯𝗋𝖾𝗆𝗂𝗎𝗆 𝖥𝖾𝖺𝗍𝗎𝗋𝖾𝗌:**\n"
            "• **𝖴𝗇𝗅𝗂𝗆𝗂𝗍𝖾𝖽 𝖡𝖺𝗍𝖼𝗁 𝖫𝗂𝗆𝗂𝗍𝗌** (5000+ files!)\n"
            "• **𝖲𝗎𝗉𝖾𝗋 𝖥𝖺𝗌𝗍 𝖯𝖺𝗋𝖺𝗅𝗅𝖾𝗅 𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝗂𝗀** 🚀\n"
            "• **𝖭𝗈 𝖠𝖽𝗌 & 𝖢𝗎𝗌𝗍𝗈𝗆 𝖡𝗋𝖺𝗇𝖽𝗂𝗇𝗀** 🏷️\n"
            "• **𝖣𝗂𝗋𝖾𝖼𝗍 𝖱𝖾𝗌𝖾𝗅𝗅𝖾𝗋 𝖲𝗎𝗉𝗉𝗈𝗋𝗍** 👑\n\n"
            "👉 Use `/plans` to view details & upgrade today!"
        )
        buttons = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📋 See Plans", callback_data="see_plan")],
                [InlineKeyboardButton("💬 Contact Now", url="https://t.me/CrazyxDeveloper_Bot")],
            ]
        )
        
        count = 0
        for uid in users:
            try:
                freecheck = await chk_user(None, uid)
                if freecheck == 1:
                    await app.send_message(uid, upgrade_msg, reply_markup=buttons)
                    count += 1
                    await asyncio.sleep(0.1)
            except Exception:
                pass
        print(f"[DAILY BROADCAST] Sent daily plans upgrade message to {count} free users.")
    except Exception as e:
        print(f"[DAILY BROADCAST] Error: {e}")

async def schedule_broadcast_task():
    import datetime
    from toxic import app
    from toxic.core.mongo.db import (
        get_broadcast_config, 
        update_broadcast_config, 
        get_pending_deletions, 
        remove_broadcast_deletion
    )
    
    while True:
        try:
            # 1) Handle pending auto-deletions first
            pending_deletions = await get_pending_deletions()
            now = datetime.datetime.now()
            for deletion in pending_deletions:
                delete_at = deletion.get("delete_at")
                if delete_at and now >= delete_at:
                    chat_id = deletion["chat_id"]
                    message_id = deletion["message_id"]
                    try:
                        from toxic.modules.smart_broadcast import delete_single_sb_message
                        del_ok, _ = await delete_single_sb_message(chat_id, message_id)
                        if del_ok:
                            await remove_broadcast_deletion(deletion["_id"])
                        else:
                            retries = deletion.get("retries", 0) + 1
                            if retries >= 3:
                                await remove_broadcast_deletion(deletion["_id"])
                            else:
                                from toxic.core.mongo.db import deletions_db
                                next_retry = now + datetime.timedelta(seconds=20)
                                await deletions_db.update_one(
                                    {"_id": deletion["_id"]},
                                    {"$set": {"retries": retries, "delete_at": next_retry}}
                                )
                    except Exception as de:
                        print(f"[AUTO BROADCAST DELETION] Error: {de}")
                        await remove_broadcast_deletion(deletion["_id"])
                    await asyncio.sleep(0.05)

            # 2) Handle sending new broadcasts
            config = await get_broadcast_config()
            if config and config.get("is_active"):
                interval_mins = config.get("interval_mins", 60)
                last_run = config.get("last_run")
                max_runs = config.get("max_runs", 0)
                run_count = config.get("run_count", 0)
                
                if max_runs > 0 and run_count >= max_runs:
                    await update_broadcast_config({"is_active": False})
                    print(f"[AUTO BROADCAST] Max run limit ({max_runs}) reached. Deactivating.")
                    continue
                
                should_run = False
                if not last_run:
                    should_run = True
                else:
                    elapsed = (now - last_run).total_seconds() / 60.0
                    if elapsed >= interval_mins:
                        should_run = True
                        
                if should_run:
                    new_run_count = run_count + 1
                    await update_broadcast_config({
                        "last_run": now,
                        "run_count": new_run_count
                    })
                    
                    if max_runs > 0 and new_run_count >= max_runs:
                        await update_broadcast_config({"is_active": False})
                        
                    message_text = config.get("message")
                    if message_text:
                        from toxic.modules.broadcast import send_auto_broadcast_to_all
                        sent, failed = await send_auto_broadcast_to_all()
                        print(f"[AUTO BROADCAST] Sent run #{new_run_count}. Sent: {sent}, Failed: {failed}.")
                        
                        # Send real-time progress/stats report to the owner(s)
                        from config import OWNER_ID
                        owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
                        for owner in owner_list:
                            try:
                                limit_str = f"{max_runs}" if max_runs > 0 else "Unlimited"
                                delete_after_mins = config.get("delete_after_mins", 0)
                                del_str = f"Yes (after {delete_after_mins} mins)" if delete_after_mins > 0 else "No (keep posts)"
                                next_run = now + datetime.timedelta(minutes=interval_mins)
                                next_run_str = next_run.strftime("%d-%m-%Y %I:%M:%S %p")
                                
                                report = (
                                    f"📢 **[AUTO BROADCAST REPORT]** 📢\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                                    f"📊 **Runs Tracker:** `{new_run_count}` / `{limit_str}`\n"
                                    f"📤 **Delivered to:** `{sent}` chats\n"
                                    f"⚠️ **Failed/Skipped:** `{failed}` chats\n"
                                    f"🗑️ **Auto-Delete Enabled:** `{del_str}`\n\n"
                                    f"⏱️ **Next Scheduled Run:**\n"
                                    f"📅 `{next_run_str}` (IST)\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                                )
                                await app.send_message(owner, report)
                            except Exception as oe:
                                print(f"Failed to send broadcast report to owner {owner}: {oe}")
        except Exception as e:
            print(f"[AUTO BROADCAST] Error in scheduler: {e}")
        await asyncio.sleep(30)

async def schedule_daily_plans_broadcast():
    """Daily upgrade plans broadcast disabled by admin."""
    return

async def _preempt_all_bot_tasks(reason: str = "Auto-Update Priority"):
    """Stops ALL running Batch, Topic Mirror, C2T, and Range Forwarder tasks on THIS bot so only the priority task runs."""
    stopped_any = False
    try:
        from toxic.modules.main import batch_active_loops, users_loop
        for uid in list(batch_active_loops.keys()):
            if batch_active_loops.get(uid):
                batch_active_loops[uid] = False
                stopped_any = True
        for uid in list(users_loop.keys()):
            if users_loop.get(uid):
                users_loop[uid] = False
                stopped_any = True
    except Exception:
        pass

    try:
        from toxic.modules.topic_mirror import active_mirrors, stop_all_active_mirrors
        if active_mirrors:
            stop_all_active_mirrors()
            stopped_any = True
    except Exception:
        pass

    try:
        from toxic.modules.range_forwarder import active_range_jobs
        for uid in list(active_range_jobs.keys()):
            if isinstance(active_range_jobs.get(uid), dict) and active_range_jobs[uid].get("running"):
                active_range_jobs[uid]["running"] = False
                stopped_any = True
    except Exception:
        pass

    if stopped_any:
        print(f"[TaskPreempt] 🛑 Stopped all running tasks for {reason}. Waiting 3s for clean release...")
        await asyncio.sleep(3.0)
    return stopped_any


async def schedule_mirror_auto_updates():
    """High-Priority Scheduled Mirror & C2T Auto-Update Engine (Per-Bot Isolated)."""
    import datetime
    import toxic
    from toxic.core.mongo.db import (
        get_all_scheduled_mirror_sessions,
        update_mirror_schedule_last_run,
    )
    from toxic import app
    from config import OWNER_ID

    print("[MirrorAutoScheduler] Daily auto-update scheduler started (per-bot isolated).")
    # Wait 60 seconds after bot boot so Telegram sessions and peer caches initialize cleanly
    await asyncio.sleep(60)
    bot_key = str(getattr(toxic, "BOT_ID", None) or (app.me.id if getattr(app, "me", None) else "default"))
    while True:
        try:
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            sessions = await get_all_scheduled_mirror_sessions(bot_id=bot_key)
            for sess in sessions:
                try:
                    auto_sched = (sess.get("auto_schedules") or {}).get(bot_key, {})
                    if not auto_sched or not auto_sched.get("enabled"):
                        continue

                    hour = int(auto_sched.get("hour", 0))
                    minute = int(auto_sched.get("minute", 0))
                    tz_offset = float(auto_sched.get("tz_offset", 0))
                    last_run_date = auto_sched.get("last_run_date")

                    # Calculate current time in the user's selected timezone
                    user_now = now_utc + datetime.timedelta(hours=tz_offset)
                    user_today_str = user_now.strftime("%Y-%m-%d")

                    sched_total_mins = hour * 60 + minute
                    user_total_mins = user_now.hour * 60 + user_now.minute

                    # Check if scheduled time has arrived within a 5-minute window and not yet ran today
                    diff_mins = user_total_mins - sched_total_mins
                    
                    if 0 <= diff_mins <= 5 and last_run_date != user_today_str:
                        src_chat_id = int(sess.get("src_chat_id", 0))
                        tgt_chat_id = int(sess.get("tgt_chat_id", 0))
                        user_id = int(sess.get("user_id", 0))
                        tz_label = auto_sched.get("tz_label", "UTC")
                        src_title = sess.get("src_title") or str(src_chat_id)
                        tgt_title = sess.get("tgt_title") or str(tgt_chat_id)

                        if not src_chat_id or not tgt_chat_id or not user_id:
                            continue

                        print(f"[MirrorAutoScheduler] ⏰ Auto-sync triggered on bot {bot_key}: '{src_title}' → '{tgt_title}' at {hour:02d}:{minute:02d} {tz_label} (Date: {user_today_str})")

                        # Mark as run immediately for THIS bot only
                        await update_mirror_schedule_last_run(src_chat_id, tgt_chat_id, user_today_str, bot_id=bot_key)

                        # Notify user / owners
                        owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
                        notify_targets = set(owner_list)
                        if user_id > 0:
                            notify_targets.add(user_id)

                        notify_msg = None
                        for uid in notify_targets:
                            try:
                                notify_msg = await app.send_message(
                                    uid,
                                    f"⏰ **[AUTO-UPDATE TRIGGERED]**\n\n"
                                    f"🕐 Scheduled time: `{hour:02d}:{minute:02d} {tz_label}`\n"
                                    f"📤 **Source:** `{src_title}`\n"
                                    f"📥 **Target:** `{tgt_title}`\n\n"
                                    f"🔄 Starting 1-Click Sync now..."
                                )
                                if notify_msg:
                                    break
                            except Exception:
                                pass

                        # Save any currently running task for THIS user into the queue so it auto-resumes right after Auto-Update finishes!
                        try:
                            from toxic.core.mongo.db import get_all_bot_last_tasks
                            from toxic.core.task_queue import enqueue_task
                            running_docs = await get_all_bot_last_tasks(bot_key)
                            for rdoc in running_docs:
                                r_uid = int(rdoc.get("user_id", 0))
                                r_params = rdoc.get("params") or {}
                                if r_uid == user_id:
                                    # Skip queueing if it's the exact same group that Auto-Update is about to sync
                                    if int(r_params.get("src_chat_id", 0)) == src_chat_id and int(r_params.get("tgt_chat_id", 0)) == tgt_chat_id:
                                        continue
                                    enqueue_task({
                                        "task_type": rdoc.get("task_type"),
                                        "user_id": r_uid,
                                        "src_chat_id": int(r_params.get("src_chat_id", 0)),
                                        "tgt_chat_id": int(r_params.get("tgt_chat_id", 0)),
                                        "params": r_params,
                                        "label": "Paused Manual Task (Restoring after Auto-Update)",
                                    }, front=True)
                        except Exception as q_err:
                            print(f"[MirrorAutoScheduler] Queue save notice: {q_err}")

                        # Pre-empt and stop ALL currently running tasks on THIS bot first!
                        await _preempt_all_bot_tasks(reason=f"Scheduled Auto-Update ({src_title})")

                        # Run the mirror sync task
                        try:
                            sess_type = sess.get("session_type", "mirror")
                            if sess_type == "c2t":
                                from toxic.modules.topic_mirror import run_channel_to_topics_mirror
                                asyncio.create_task(run_channel_to_topics_mirror(
                                    user_id=user_id,
                                    src_chat_id=src_chat_id,
                                    tgt_chat_id=tgt_chat_id,
                                    status_msg=notify_msg,
                                    is_auto_update=True
                                ))
                            else:
                                from toxic.modules.topic_mirror import run_topic_mirror
                                asyncio.create_task(run_topic_mirror(
                                    user_id=user_id,
                                    src_chat_id=src_chat_id,
                                    tgt_chat_id=tgt_chat_id,
                                    mirror_all_topics=True,
                                    detected_topic_id=None,
                                    status_msg=notify_msg,
                                    is_auto_update=True
                                ))
                        except Exception as me:
                            print(f"[MirrorAutoScheduler] Mirror run error: {me}")

                except Exception as sess_err:
                    print(f"[MirrorAutoScheduler] Session error: {sess_err}")

        except Exception as e:
            print(f"[MirrorAutoScheduler] Scheduler error: {e}")

        await asyncio.sleep(25)  # Check every 25 seconds for precise matching


_auto_resume_already_ran = False
_auto_resume_done_event = asyncio.Event()

async def auto_resume_last_task_on_boot():
    """Resumes the latest interrupted task for EACH active/premium user on this bot after restart, stopping old UI cards first."""
    global _auto_resume_already_ran
    if _auto_resume_already_ran:
        return
    _auto_resume_already_ran = True

    import toxic, datetime
    from toxic.core.mongo.db import get_all_bot_last_tasks, clear_bot_last_task
    from toxic.core.userbot_manager import get_or_create_userbot
    from toxic import app

    try:
        await asyncio.sleep(3)
        bot_key = str(getattr(toxic, "BOT_ID", None) or (app.me.id if getattr(app, "me", None) else "default"))
        try:
            task_docs = await get_all_bot_last_tasks(bot_key)
        except Exception as e:
            print(f"[AutoResume] DB fetch error: {e}")
            return
        print(f"[AutoResume] Boot check for bot_key={bot_key}: found {len(task_docs)} interrupted task(s).")
        if not task_docs:
            return

        # Resume ONLY the single latest interrupted task for EACH active user on this bot!
        task_docs.sort(key=lambda d: d.get("updated_at") or datetime.datetime.min, reverse=True)

        from toxic.modules.main import batch_active_loops, execute_batch
        from toxic.modules.topic_mirror import active_mirrors, stop_user_active_mirror, run_topic_mirror, run_channel_to_topics_mirror

        resumed_users = set()
        for task_doc in task_docs:
            task_type = task_doc.get("task_type")
            user_id = int(task_doc.get("user_id", 0))
            params = task_doc.get("params") or {}
            if not user_id:
                continue

            # Strictly 1 task per user on this bot — skip any older duplicate docs for this user
            if user_id in resumed_users:
                continue
            resumed_users.add(user_id)

            # Warm up userbot & peer cache in parallel so source group access is instant
            try:
                await asyncio.gather(
                    app.get_users(user_id),
                    get_or_create_userbot(user_id),
                    return_exceptions=True
                )
            except Exception:
                pass

            # Ensure strictly 1 task per user on this bot
            if batch_active_loops.get(user_id) or (user_id in active_mirrors and active_mirrors[user_id].get("running")):
                print(f"[AutoResume] ⚠️ User {user_id} already has an active task. Skipping duplicate resume.")
                continue

            # Explicitly stop any lingering state for THIS user before resuming
            stop_user_active_mirror(user_id)
            batch_active_loops[user_id] = False

            # Cleanly stop & mark the old progress card as stopped
            old_msg_id = params.get("status_msg_id")
            if old_msg_id:
                try:
                    await app.edit_message_text(
                        chat_id=user_id,
                        message_id=int(old_msg_id),
                        text="🛑 **Previous Task Stopped (Bot Restarted)**\n━━━━━━━━━━━━━━━\n✅ Resuming cleanly from saved checkpoint below...",
                        reply_markup=None
                    )
                    try:
                        await app.unpin_chat_message(chat_id=user_id, message_id=int(old_msg_id))
                    except Exception:
                        pass
                except Exception:
                    pass

            print(f"[AutoResume] 🔄 Resuming latest '{task_type}' task for user {user_id} on bot {bot_key}...")
            notify_msg = None
            try:
                notify_msg = await app.send_message(
                    user_id,
                    f"🔄 **[AUTO-RESUME AFTER RESTART]**\n"
                    f"━━━━━━━━━━━━━━━\n"
                    f"⚡ Aapka **latest `{task_type.upper()}` task** saved checkpoint se instant continue ho raha hai!"
                )
            except Exception:
                pass

            try:
                if task_type == "batch":
                    orig_cs = int(params.get("cs", 1))
                    orig_cl = int(params.get("cl", 1))
                    cur_i = int(params.get("current_i", orig_cs))
                    done_so_far = max(0, cur_i - orig_cs)
                    rem_cl = max(1, orig_cl - done_so_far)
                    asyncio.create_task(execute_batch(
                        user_id=user_id,
                        base_url=params.get("base_url", ""),
                        cs=cur_i,
                        cl=rem_cl,
                        is_tg_openmessage=bool(params.get("is_tg_openmessage", False)),
                        freecheck=int(params.get("freecheck", 0)),
                    ))
                elif task_type == "mirror":
                    asyncio.create_task(run_topic_mirror(
                        user_id=user_id,
                        src_chat_id=int(params.get("src_chat_id", 0)),
                        tgt_chat_id=int(params.get("tgt_chat_id", 0)),
                        mirror_all_topics=bool(params.get("mirror_all_topics", True)),
                        detected_topic_id=params.get("detected_topic_id"),
                        forced_tgt_topic_id=params.get("forced_tgt_topic_id"),
                        status_msg=notify_msg,
                        force_sync=bool(params.get("force_sync", False)),
                        src_start_id=params.get("src_start_id"),
                        src_end_id=params.get("src_end_id"),
                    ))
                elif task_type == "c2t":
                    asyncio.create_task(run_channel_to_topics_mirror(
                        user_id=user_id,
                        src_chat_id=int(params.get("src_chat_id", 0)),
                        tgt_chat_id=int(params.get("tgt_chat_id", 0)),
                        src_start_id=params.get("src_start_id"),
                        src_end_id=params.get("src_end_id"),
                        status_msg=notify_msg,
                    ))
            except Exception as e:
                print(f"[AutoResume] Error resuming task for {user_id}: {e}")
                await clear_bot_last_task(bot_key, user_id, "stopped")
            await asyncio.sleep(0.5)
    finally:
        _auto_resume_done_event.set()


async def smart_disk_cleaner_loop():
    """Smart Auto-Disk Cleaner: removes stuck/incomplete files older than 1 hour in downloads/ every 30 min. Zero impact on MongoDB checkpoints."""
    import os, time
    while True:
        try:
            dl_dir = os.path.abspath("downloads")
            if os.path.exists(dl_dir):
                now = time.time()
                removed_files = 0
                freed_bytes = 0
                for root_d, _, files in os.walk(dl_dir):
                    for fname in files:
                        fpath = os.path.join(root_d, fname)
                        try:
                            st = os.stat(fpath)
                            if (now - st.st_mtime) > 3600:  # Older than 1 hour
                                fsize = st.st_size
                                os.remove(fpath)
                                removed_files += 1
                                freed_bytes += fsize
                        except Exception:
                            pass
                if removed_files > 0:
                    print(f"[AutoDiskCleaner] 🧹 Cleaned {removed_files} stale file(s), freed {freed_bytes / (1024*1024):.1f} MB.")
        except Exception as e:
            print(f"[AutoDiskCleaner] Error: {e}")
        await asyncio.sleep(1800)  # Run every 30 minutes


async def smart_content_detector_loop():
    """Smart Content Detector: watches live-enabled source groups/channels (per-topic + channel) and auto-extracts new posts into Target Topics."""
    import time
    import toxic
    from config import OWNER_ID
    from pyrogram import raw
    from toxic import app, pro_clients
    from toxic.core.mongo.db import get_all_live_detect_sessions
    from toxic.core.get_func import get_client
    from toxic.core.userbot_manager import get_or_create_userbot
    from toxic.modules.topic_mirror import (
        is_user_mirror_running,
        run_topic_mirror,
        run_channel_to_topics_mirror,
        resolve_source_chat_and_client,
    )

    print("[SmartDetector] Live Content Detector engine started (30s smart poll).")
    try:
        await asyncio.wait_for(_auto_resume_done_event.wait(), timeout=20)
    except Exception:
        pass
    await asyncio.sleep(10)
    bot_key = str(getattr(toxic, "BOT_ID", None) or (app.me.id if getattr(app, "me", None) else "default"))
    _default_owner = int(OWNER_ID[0] if isinstance(OWNER_ID, list) and OWNER_ID else (OWNER_ID or 7741467286))
    _last_triggered_marker = {}  # (src_chat_id, tgt_chat_id) -> (marker_id, ts)

    while True:
        try:
            sessions = await get_all_live_detect_sessions(bot_id=bot_key)
            for sess in sessions:
                try:
                    src_chat_id = int(sess.get("src_chat_id") or 0)
                    tgt_chat_id = int(sess.get("tgt_chat_id") or 0)
                    raw_uid = sess.get("user_id")
                    user_id = int(raw_uid) if raw_uid else _default_owner
                    if not src_chat_id or not tgt_chat_id or not user_id:
                        continue

                    from toxic.modules.main import batch_active_loops
                    user_running, _ = is_user_mirror_running(user_id)
                    user_busy = user_running or bool(batch_active_loops.get(user_id))

                    saved_topics = sess.get("topics") or {}
                    top_last_msg_id = int(sess.get("last_msg_id") or 0)
                    for t_info in saved_topics.values():
                        t_last = int((t_info or {}).get("last_msg_id") or 0)
                        if t_last > top_last_msg_id:
                            top_last_msg_id = t_last

                    # Pick a working userbot (or pro_client / app) and resolve peer safely
                    ub_cand = await get_or_create_userbot(user_id)
                    if not ub_cand or not getattr(ub_cand, "is_connected", False):
                        ub_cand = get_client()
                    src_cl, _, _, _ = await resolve_source_chat_and_client(ub_cand, app, src_chat_id)
                    if not src_cl:
                        continue

                    sess_type = sess.get("session_type", "mirror")
                    has_new_content = False
                    latest_marker = 0
                    new_summary = ""

                    # 1. For Forum Supergroups: check EVERY topic's top_message + new topics via 1 GetForumTopics RPC!
                    if sess_type != "c2t":
                        try:
                            peer = await src_cl.resolve_peer(src_chat_id)
                            res = await asyncio.wait_for(
                                src_cl.invoke(raw.functions.messages.GetForumTopics(
                                    peer=peer, offset_date=0, offset_id=0, offset_topic=0, limit=100
                                )),
                                timeout=10.0,
                            )
                            for t in getattr(res, "topics", []) or []:
                                tid = int(getattr(t, "id", 0) or 0)
                                top_m = int(getattr(t, "top_message", 0) or 0)
                                if not tid or not top_m:
                                    continue
                                if top_m > latest_marker:
                                    latest_marker = top_m
                                saved_t = saved_topics.get(str(tid)) or {}
                                saved_t_last = int(saved_t.get("last_msg_id") or 0)
                                if top_m > saved_t_last and (saved_t_last > 0 or tid not in saved_topics):
                                    has_new_content = True
                                    t_title = getattr(t, "title", None) or f"Topic {tid}"
                                    new_summary = f"`{t_title}` (`#{saved_t_last + 1}` ➔ `#{top_m}`)"
                                    break
                        except Exception:
                            pass

                    # 2. Fallback / Flat Channel (c2t): check latest message via userbot/pro_client history
                    if not has_new_content:
                        hist_client = src_cl
                        if getattr(getattr(hist_client, "me", None), "is_bot", False) or hist_client == app:
                            # Bots cannot call get_chat_history; pick a connected userbot if available
                            for pc in ([ub_cand] + list(pro_clients or [])):
                                if pc and getattr(pc, "is_connected", False):
                                    hist_client = pc
                                    break
                        if hist_client and hist_client != app:
                            try:
                                async for m in hist_client.get_chat_history(src_chat_id, limit=1):
                                    latest_id = int(m.id)
                                    if latest_id > latest_marker:
                                        latest_marker = latest_id
                                    if top_last_msg_id > 0 and latest_id > top_last_msg_id:
                                        has_new_content = True
                                        new_summary = f"`#{top_last_msg_id + 1}` ➔ `#{latest_id}`"
                                    break
                            except Exception:
                                pass

                    if has_new_content:
                        prev_trig = _last_triggered_marker.get((src_chat_id, tgt_chat_id))
                        if prev_trig and prev_trig[0] >= latest_marker and (time.time() - prev_trig[1]) < 900:
                            continue
                        _last_triggered_marker[(src_chat_id, tgt_chat_id)] = (latest_marker, time.time())

                        src_title = sess.get("src_title") or str(src_chat_id)
                        tgt_title = sess.get("tgt_title") or str(tgt_chat_id)

                        if user_busy:
                            # User already has a task running — queue this group cleanly!
                            from toxic.core.task_queue import enqueue_task, get_queue_count
                            added = enqueue_task({
                                "task_type": sess_type,
                                "user_id": user_id,
                                "src_chat_id": src_chat_id,
                                "tgt_chat_id": tgt_chat_id,
                                "params": {"src_chat_id": src_chat_id, "tgt_chat_id": tgt_chat_id, "mirror_all_topics": True, "is_auto_update": True},
                                "label": f"{src_title} ➔ {tgt_title}",
                            })
                            if added:
                                q_len = get_queue_count(user_id)
                                print(f"[SmartDetector] 📥 Queued '{src_title}' (pos #{q_len}) because user {user_id} has an active task.")
                                try:
                                    await app.send_message(
                                        user_id,
                                        f"📡 **[SMART QUEUE]** New posts detected in `{src_title}` ({new_summary})\n"
                                        f"⏳ Queued at **#{q_len}** — current task finish hote hi apne aap start ho jayega!"
                                    )
                                except Exception:
                                    pass
                            continue

                        print(f"[SmartDetector] 📡 New content detected in '{src_title}' ({new_summary})! Auto-extracting...")
                        notify_msg = None
                        try:
                            notify_msg = await app.send_message(
                                user_id,
                                f"📡 **[SMART CONTENT DETECTOR]**\n"
                                f"━━━━━━━━━━━━━━━\n"
                                f"🆕 New posts detected in `{src_title}` ({new_summary})\n"
                                f"📥 **Target:** `{tgt_title}`\n"
                                f"⚡ Auto-extracting now..."
                            )
                        except Exception:
                            pass

                        if sess_type == "c2t":
                            asyncio.create_task(run_channel_to_topics_mirror(
                                user_id=user_id,
                                src_chat_id=src_chat_id,
                                tgt_chat_id=tgt_chat_id,
                                status_msg=notify_msg,
                                is_auto_update=True,
                            ))
                        else:
                            asyncio.create_task(run_topic_mirror(
                                user_id=user_id,
                                src_chat_id=src_chat_id,
                                tgt_chat_id=tgt_chat_id,
                                mirror_all_topics=True,
                                status_msg=notify_msg,
                                is_auto_update=True,
                            ))
                except Exception as se:
                    print(f"[SmartDetector] Session check error: {se}")
                await asyncio.sleep(1.5)
        except Exception as e:
            print(f"[SmartDetector] Loop error: {e}")
        await asyncio.sleep(30)


async def smart_queue_worker_loop():
    """Processes queued tasks (multi-group Live Auto-Detect & paused manual tasks) sequentially at 100% full speed."""
    from toxic import app
    from toxic.core.task_queue import get_queued_users, pop_next_task
    from toxic.modules.main import batch_active_loops, execute_batch
    from toxic.modules.topic_mirror import is_user_mirror_running, run_topic_mirror, run_channel_to_topics_mirror

    print("[SmartQueue] Sequential Task Queue Worker started.")
    try:
        await asyncio.wait_for(_auto_resume_done_event.wait(), timeout=20)
    except Exception:
        pass
    await asyncio.sleep(10)
    while True:
        try:
            for uid in get_queued_users():
                user_running, _ = is_user_mirror_running(uid)
                if user_running or batch_active_loops.get(uid):
                    continue
                next_task = pop_next_task(uid)
                if not next_task:
                    continue
                t_type = next_task.get("task_type")
                params = next_task.get("params") or {}
                label = next_task.get("label") or t_type
                print(f"[SmartQueue] ▶️ Starting next queued task for user {uid}: {label}")
                notify_msg = None
                try:
                    notify_msg = await app.send_message(
                        uid,
                        f"▶️ **[SMART QUEUE] Starting Next Task**\n"
                        f"━━━━━━━━━━━━━━━\n"
                        f"📌 **Task:** `{label}`\n"
                        f"⚡ Running at 100% full speed from saved checkpoint..."
                    )
                except Exception:
                    pass

                if t_type == "batch":
                    orig_cs = int(params.get("cs", 1))
                    orig_cl = int(params.get("cl", 1))
                    cur_i = int(params.get("current_i", orig_cs))
                    rem_cl = max(1, orig_cl - max(0, cur_i - orig_cs))
                    asyncio.create_task(execute_batch(
                        user_id=uid,
                        base_url=params.get("base_url", ""),
                        cs=cur_i,
                        cl=rem_cl,
                        is_tg_openmessage=bool(params.get("is_tg_openmessage", False)),
                        freecheck=int(params.get("freecheck", 0)),
                    ))
                elif t_type == "c2t":
                    asyncio.create_task(run_channel_to_topics_mirror(
                        user_id=uid,
                        src_chat_id=int(params.get("src_chat_id", next_task.get("src_chat_id", 0))),
                        tgt_chat_id=int(params.get("tgt_chat_id", next_task.get("tgt_chat_id", 0))),
                        src_start_id=params.get("src_start_id"),
                        src_end_id=params.get("src_end_id"),
                        status_msg=notify_msg,
                        is_auto_update=bool(params.get("is_auto_update", False)),
                    ))
                else:
                    asyncio.create_task(run_topic_mirror(
                        user_id=uid,
                        src_chat_id=int(params.get("src_chat_id", next_task.get("src_chat_id", 0))),
                        tgt_chat_id=int(params.get("tgt_chat_id", next_task.get("tgt_chat_id", 0))),
                        mirror_all_topics=bool(params.get("mirror_all_topics", True)),
                        detected_topic_id=params.get("detected_topic_id"),
                        forced_tgt_topic_id=params.get("forced_tgt_topic_id"),
                        status_msg=notify_msg,
                        force_sync=bool(params.get("force_sync", False)),
                        src_start_id=params.get("src_start_id"),
                        src_end_id=params.get("src_end_id"),
                        is_auto_update=bool(params.get("is_auto_update", False)),
                    ))
        except Exception as e:
            print(f"[SmartQueue] Worker error: {e}")
        await asyncio.sleep(3)


async def clean_contact_from_all_group_bios_on_boot():
    """On startup, automatically removes any 'Contact: <id>' line from all connected groups/channels where auto-description was set."""
    import re
    from toxic import app
    from toxic.core.mongo.db import get_all_broadcast_chats, mirror_db, strip_contact_line_from_bio
    from pyrogram.errors import FloodWait

    await asyncio.sleep(25)
    try:
        chat_ids = set()
        try:
            bchats = await get_all_broadcast_chats()
            for c in bchats:
                cid = c.get("chat_id") or c.get("_id")
                if cid:
                    chat_ids.add(int(cid))
        except Exception:
            pass

        try:
            async for doc in mirror_db.find({}):
                if doc.get("tgt_chat_id"):
                    chat_ids.add(int(doc["tgt_chat_id"]))
        except Exception:
            pass

        cleaned_count = 0
        for cid in chat_ids:
            try:
                chat_obj = await app.get_chat(cid)
                desc = getattr(chat_obj, "description", None) or ""
                if desc and re.search(r'(?im)\bcontact\s*:', desc):
                    new_desc = strip_contact_line_from_bio(desc)
                    if new_desc != desc:
                        await app.set_chat_description(cid, new_desc)
                        cleaned_count += 1
                        await asyncio.sleep(1.2)
            except FloodWait as fw:
                await asyncio.sleep(int(getattr(fw, "value", 5)) + 1)
            except Exception:
                pass
        if cleaned_count > 0:
            print(f"[BioCleanup] ✅ Removed 'Contact: <id>' from {cleaned_count} group/channel descriptions on boot.")
    except Exception as e:
        print(f"[BioCleanup] Error: {e}")


async def telegram_connection_watchdog():
    """Self-healing watchdog: detects dead TCP sockets without false-restarting during heavy transfers."""
    import os
    from pyrogram.errors import FloodWait
    from toxic import app
    consecutive_failures = 0
    reconnect_failures = 0
    await asyncio.sleep(60)  # Grace period after boot
    while True:
        try:
            await asyncio.wait_for(app.get_me(), timeout=30)
            if consecutive_failures > 0:
                print("✅ [Watchdog] Telegram connection recovered!")
            consecutive_failures = 0
            reconnect_failures = 0
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 10)) + 2
            print(f"⏳ [Watchdog] FloodWait ({wait_s}s) — connection is alive, sleeping...")
            await asyncio.sleep(wait_s)
            consecutive_failures = 0
            continue
        except Exception as e:
            # If Pyrogram still reports an active connection, don't aggressively kill ongoing transfers on a slow RPC
            is_conn = bool(getattr(app, "is_connected", False))
            consecutive_failures += 1
            print(f"⚠️ [Watchdog] Health check notice ({consecutive_failures}/5, connected={is_conn}): {str(e) or type(e).__name__}")
            if consecutive_failures >= 5 and not is_conn:
                print("🔄 [Watchdog] Telegram socket disconnected! Attempting clean reconnect...")
                try:
                    await asyncio.wait_for(app.stop(), timeout=15)
                except Exception:
                    pass
                await asyncio.sleep(3)
                try:
                    await asyncio.wait_for(app.start(), timeout=30)
                    print("✅ [Watchdog] Clean reconnect succeeded!")
                    consecutive_failures = 0
                    reconnect_failures = 0
                    continue
                except Exception as rec_err:
                    reconnect_failures += 1
                    print(f"❌ [Watchdog] Reconnect attempt {reconnect_failures} failed ({rec_err}). Will retry on next cycle without killing process.")
            elif consecutive_failures >= 8:
                # Even if is_connected=True, 8+ minutes of consecutive RPC failures means a frozen socket
                print("🔄 [Watchdog] Socket unresponsive for 8 checks. Attempting clean reconnect...")
                try:
                    await asyncio.wait_for(app.stop(), timeout=15)
                except Exception:
                    pass
                await asyncio.sleep(3)
                try:
                    await asyncio.wait_for(app.start(), timeout=30)
                    print("✅ [Watchdog] Clean reconnect succeeded!")
                    consecutive_failures = 0
                    reconnect_failures = 0
                    continue
                except Exception as rec_err:
                    reconnect_failures += 1
                    print(f"❌ [Watchdog] Reconnect failed ({rec_err}). Keeping process alive and retrying next cycle.")
        await asyncio.sleep(60)


async def devggn_boot():
    from toxic import restrict_bot
    await restrict_bot()

    # Restore custom thumbnails and dynamic admins from DB on startup
    from toxic.core.mongo.db import load_all_thumbnails, load_all_admins

    from config import THUMBNAIL_DIR
    try:
        await load_all_thumbnails(THUMBNAIL_DIR)
        await load_all_admins()
    except Exception as e:
        print(f"Failed to load thumbnails/admins: {e}")

    # Reset global free access state on boot to ensure no accidental lingering free pass
    try:
        from toxic.core.mongo.plans_db import reset_global_free_access
        await reset_global_free_access()
    except Exception as e:
        print(f"Failed to reset global free access: {e}")

    for all_module in ALL_MODULES:
        importlib.import_module("toxic.modules." + all_module)

    # Load Youtube downloader package modules dynamically
    import glob
    from os.path import basename
    youtube_mod_files = glob.glob("Youtube/*.py")
    for f in youtube_mod_files:
        mod_name = basename(f)[:-3]
        if mod_name not in ["__init__", "config"]:
            try:
                importlib.import_module(f"Youtube.{mod_name}")
                print(f"Loaded Youtube module: {mod_name}")
            except Exception as e:
                print(f"Failed to load Youtube module {mod_name}: {e}")

    print("""
---------------------------------------------------
Restricted Content Saver & Topic Mirror Bot PRO
Status: Running Successfully...
---------------------------------------------------
""")

    asyncio.create_task(schedule_expiry_check())
    # Heavy startup tasks disabled to prevent resource hogging and auto-starts on boot
    # asyncio.create_task(schedule_broadcast_task())
    asyncio.create_task(schedule_mirror_auto_updates()) # Enabled: Priority Auto-Updates active
    try:
        from toxic.modules.view_once import load_all_view_once_listeners
        asyncio.create_task(load_all_view_once_listeners())
    except Exception as vo_boot_err:
        print(f"[Boot] Notice starting view-once listeners: {vo_boot_err}")
    asyncio.create_task(optimized_memory_cleanup())
    asyncio.create_task(telegram_connection_watchdog())
    asyncio.create_task(auto_resume_last_task_on_boot())
    asyncio.create_task(clean_contact_from_all_group_bios_on_boot())
    asyncio.create_task(smart_content_detector_loop())
    asyncio.create_task(smart_disk_cleaner_loop())
    asyncio.create_task(smart_queue_worker_loop())
    # All background auto-discovery and scraping disabled on boot for zero idle overhead & instant manual response
    print("Bot ready for manual commands (Auto-background sync disabled on restart)...")
    await idle()

    print("Bot stopped...")


if __name__ == "__main__":
    loop.run_until_complete(devggn_boot())

# ------------------------------------------------------------------ #
