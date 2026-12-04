import asyncio
from datetime import datetime, timedelta
import json
import logging
import math
import os
import re
import uuid
from typing import Any

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from dotenv import load_dotenv

from downloader import (
    YouTubeDisabledError,
    download_audio,
    download_media,
    search_audio_tracks,
)

load_dotenv()

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    raise RuntimeError(".env faylida BOT_TOKEN topilmadi!")

OWNER_ID_RAW = (os.getenv("OWNER_ID") or "0").strip()
try:
    OWNER_ID = int(OWNER_ID_RAW)
except ValueError:
    OWNER_ID = 0

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "bot_data.json")
BOT_TAG_TEXT = "@ucharbot777bot bilan yuklab olindi"

PAGE_SIZE = 15
ROW_SIZE = 5
URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)

logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

SEARCH_CACHE: dict[str, dict[str, Any]] = {}
TRACK_CACHE: dict[str, dict[str, str]] = {}
URL_CACHE: dict[str, str] = {}
PENDING_POSTS: dict[str, dict[str, Any]] = {}
USER_STATES: dict[int, dict[str, Any]] = {}


def _load_data() -> dict[str, Any]:
    default_data: dict[str, Any] = {
        "users": {},
        "visits": [],
        "admins": [],
        "channels": [],
    }
    if not os.path.exists(DATA_FILE):
        return default_data
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        for k, v in default_data.items():
            if k not in loaded:
                loaded[k] = v
        return loaded
    except Exception:
        return default_data


def _save_data(data: dict[str, Any]) -> None:
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.warning("Ma'lumotlarni saqlashda xato: %s", e)


DB: dict[str, Any] = _load_data()


def is_owner(user_id: int) -> bool:
    return OWNER_ID != 0 and user_id == OWNER_ID


def is_admin(user_id: int) -> bool:
    return is_owner(user_id) or (user_id in DB.get("admins", []))


def _safe_filename(title: str, ext: str = ".mp3") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "", title).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)[:80]
    return f"{cleaned or 'file'}{ext}"


def _format_caption(title: str) -> str:
    return f"🎵 {title}\n{BOT_TAG_TEXT}"


def _save_url(url: str) -> str:
    token = uuid.uuid4().hex[:10]
    URL_CACHE[token] = url
    if len(URL_CACHE) > 1000:
        oldest = next(iter(URL_CACHE))
        del URL_CACHE[oldest]
    return token


def _save_track(item: dict[str, str]) -> str:
    token = uuid.uuid4().hex[:10]
    TRACK_CACHE[token] = item
    if len(TRACK_CACHE) > 2000:
        oldest = next(iter(TRACK_CACHE))
        del TRACK_CACHE[oldest]
    return token


def _save_search(query: str, items: list[dict[str, str]]) -> str:
    token = uuid.uuid4().hex[:10]
    SEARCH_CACHE[token] = {"query": query, "items": items}
    if len(SEARCH_CACHE) > 300:
        oldest = next(iter(SEARCH_CACHE))
        del SEARCH_CACHE[oldest]
    return token


def _save_pending_post(post_obj: dict[str, Any]) -> str:
    token = uuid.uuid4().hex[:10]
    PENDING_POSTS[token] = post_obj
    if len(PENDING_POSTS) > 100:
        oldest = next(iter(PENDING_POSTS))
        del PENDING_POSTS[oldest]
    return token


async def record_visit_and_notify(message: Message) -> None:
    user = message.from_user
    if not user:
        return

    now = datetime.now()
    now_iso = now.isoformat()
    uid_str = str(user.id)
    is_new_user = uid_str not in DB["users"]

    full_name = " ".join(x for x in [user.first_name, user.last_name] if x).strip() or "Foydalanuvchi"
    uname = f"@{user.username}" if user.username else "yo'q"

    DB["users"][uid_str] = {
        "first_seen": DB["users"].get(uid_str, {}).get("first_seen", now_iso),
        "name": full_name,
        "username": uname,
    }
    DB["visits"].append({"user_id": user.id, "ts": now_iso})
    if len(DB["visits"]) > 50000:
        DB["visits"] = DB["visits"][-50000:]
    _save_data(DB)

    if is_new_user:
        notify_text = (
            "🆕 Yangi user akkaunt qo'shildi!\n"
            f"• Ism: {full_name}\n"
            f"• Username: {uname}\n"
            f"• ID: <code>{user.id}</code>"
        )
        recipients = set(DB.get("admins", []))
        if OWNER_ID:
            recipients.add(OWNER_ID)
        for admin_id in recipients:
            if admin_id == user.id:
                continue
            try:
                await bot.send_message(admin_id, notify_text, parse_mode="HTML")
            except Exception:
                pass


def get_stats_text() -> str:
    now = datetime.now()
    day_ago = now - timedelta(days=1)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)
    year_ago = now - timedelta(days=365)

    daily_users: set[int] = set()
    weekly_users: set[int] = set()
    monthly_users: set[int] = set()
    yearly_users: set[int] = set()

    for item in DB.get("visits", []):
        try:
            ts = datetime.fromisoformat(item["ts"])
            uid = int(item["user_id"])
        except Exception:
            continue
        if ts >= day_ago:
            daily_users.add(uid)
        if ts >= week_ago:
            weekly_users.add(uid)
        if ts >= month_ago:
            monthly_users.add(uid)
        if ts >= year_ago:
            yearly_users.add(uid)

    total_users = len(DB.get("users", {}))
    return (
        "📊 <b>Statistika paneli</b>\n\n"
        f"• Kunlik kirish (24 soat): <b>{len(daily_users)}</b> ta\n"
        f"• Haftalik kirish (7 kun): <b>{len(weekly_users)}</b> ta\n"
        f"• Oylik kirish (30 kun): <b>{len(monthly_users)}</b> ta\n"
        f"• Yillik kirish (365 kun): <b>{len(yearly_users)}</b> ta\n"
        f"• Jami foydalanuvchilar: <b>{total_users}</b> ta"
    )


async def check_mandatory_subscriptions(user_id: int) -> list[dict[str, Any]]:
    if is_admin(user_id):
        return []

    missing: list[dict[str, Any]] = []
    updated_channels: list[dict[str, Any]] = []
    changed = False

    for ch in DB.get("channels", []):
        chat_id = int(ch["chat_id"])
        title = ch.get("title") or f"Kanal ({chat_id})"
        username = ch.get("username")
        invite_link = ch.get("invite_link")

        try:
            chat_obj = await bot.get_chat(chat_id)
            if chat_obj.title and chat_obj.title != title:
                title = chat_obj.title
                ch["title"] = title
                changed = True
            if chat_obj.username and not username:
                username = chat_obj.username
                ch["username"] = username
                changed = True
            if not invite_link and not username:
                try:
                    exp_link = await bot.create_chat_invite_link(
                        chat_id=chat_id,
                        creates_join_request=True,
                        name="Majburiy azolik",
                    )
                    invite_link = exp_link.invite_link
                    ch["invite_link"] = invite_link
                    changed = True
                except Exception:
                    pass
        except Exception:
            pass

        updated_channels.append(ch)

        is_member = False
        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
            if member.status in ("creator", "administrator", "member", "restricted"):
                is_member = True
        except Exception:
            is_member = False

        if not is_member:
            join_url = invite_link or (f"https://t.me/{username.lstrip('@')}" if username else None)
            missing.append({
                "chat_id": chat_id,
                "title": title,
                "url": join_url,
            })

    if changed:
        DB["channels"] = updated_channels
        _save_data(DB)

    return missing


def build_sub_keyboard(missing: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, ch in enumerate(missing, start=1):
        if ch.get("url"):
            rows.append([
                InlineKeyboardButton(
                    text=f"📢 {idx}. {ch['title'][:35]}",
                    url=ch["url"],
                )
            ])
        else:
            rows.append([
                InlineKeyboardButton(
                    text=f"📢 {idx}. {ch['title'][:35]} (ID: {ch['chat_id']})",
                    callback_data="sub:noop",
                )
            ])
    rows.append([
        InlineKeyboardButton(text="✅ A'zo bo'ldim (Tekshirish)", callback_data="sub:check")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_owner_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Majburiy a'zo qo'shish (ID)", callback_data="panel:add_sub")],
            [InlineKeyboardButton(text="📋 Majburiy a'zolar ro'yxati (Del)", callback_data="panel:list_sub")],
            [InlineKeyboardButton(text="👮 Admin berish / olish", callback_data="panel:admins")],
            [InlineKeyboardButton(text="📊 Statistika", callback_data="panel:stats")],
            [InlineKeyboardButton(text="📣 Post / Reklama yuborish", callback_data="panel:post")],
        ]
    )


def build_admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Statistika", callback_data="panel:stats")],
            [InlineKeyboardButton(text="📣 Post / Reklama yuborish", callback_data="panel:post")],
        ]
    )


def build_channels_manage_keyboard() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    channels = DB.get("channels", [])
    for ch in channels:
        cid = ch["chat_id"]
        title = ch.get("title") or str(cid)
        rows.append([
            InlineKeyboardButton(text=f"{title[:24]} ({cid})", callback_data="sub:noop"),
            InlineKeyboardButton(text="❌ Del", callback_data=f"sub:del:{cid}"),
        ])
    rows.append([
        InlineKeyboardButton(text="➕ Kanal/Guruh ID ulash", callback_data="panel:add_sub"),
        InlineKeyboardButton(text="⬅️ Panelga", callback_data="panel:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admins_manage_keyboard() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for aid in DB.get("admins", []):
        rows.append([
            InlineKeyboardButton(text=f"👮 Admin ID: {aid}", callback_data="sub:noop"),
            InlineKeyboardButton(text="❌ Olish", callback_data=f"adm:del:{aid}"),
        ])
    rows.append([
        InlineKeyboardButton(text="➕ Admin qo'shish (ID)", callback_data="adm:add"),
        InlineKeyboardButton(text="⬅️ Panelga", callback_data="panel:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _format_page_text(query: str, items: list[dict[str, str]], page: int, total_pages: int) -> str:
    start = page * PAGE_SIZE
    end = start + PAGE_SIZE
    chunk = items[start:end]

    lines = [f"«{query}» bo'yicha {len(items)} ta MP3 ({page + 1}/{total_pages}-sahifa):\n"]
    for idx, item in enumerate(chunk, start=start + 1):
        lines.append(f"{idx}. {item['display_title']}")
    lines.append("\nKerakli raqamni bosing:")
    return "\n".join(lines)


def build_search_keyboard(search_token: str, page: int) -> InlineKeyboardMarkup:
    data = SEARCH_CACHE[search_token]
    items: list[dict[str, str]] = data["items"]
    total_pages = max(1, math.ceil(len(items) / PAGE_SIZE))
    page = max(0, min(page, total_pages - 1))

    start = page * PAGE_SIZE
    end = start + PAGE_SIZE
    chunk = items[start:end]

    rows: list[list[InlineKeyboardButton]] = []
    current_row: list[InlineKeyboardButton] = []

    for idx, item in enumerate(chunk, start=start + 1):
        track_token = _save_track(item)
        current_row.append(
            InlineKeyboardButton(
                text=str(idx),
                callback_data=f"pick:{track_token}",
            )
        )
        if len(current_row) == ROW_SIZE:
            rows.append(current_row)
            current_row = []

    if current_row:
        rows.append(current_row)

    nav_row: list[InlineKeyboardButton] = []
    if page > 0:
        nav_row.append(
            InlineKeyboardButton(
                text="⬅️ Orqaga",
                callback_data=f"page:{search_token}:{page - 1}",
            )
        )
    if page < total_pages - 1:
        nav_row.append(
            InlineKeyboardButton(
                text="Keyingi taklif ➡️",
                callback_data=f"page:{search_token}:{page + 1}",
            )
        )
    if nav_row:
        rows.append(nav_row)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_url_keyboard(url: str) -> InlineKeyboardMarkup:
    url_token = _save_url(url)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 Video (MP4)", callback_data=f"dl:video:{url_token}"),
                InlineKeyboardButton(text="🎵 Audio (MP3)", callback_data=f"dl:audio:{url_token}"),
            ]
        ]
    )


def build_video_result_keyboard(url: str) -> InlineKeyboardMarkup:
    url_token = _save_url(url)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎵 Videodagi MP3 ni tinglash", callback_data=f"dl:audio:{url_token}")
            ]
        ]
    )


async def _cleanup_message_and_file(status_msg: Message, file_path: str | None) -> None:
    try:
        await status_msg.delete()
    except Exception:
        pass
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except Exception:
            pass


def _parse_post_buttons(raw_text: str) -> list[list[InlineKeyboardButton]]:
    rows: list[list[InlineKeyboardButton]] = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        row: list[InlineKeyboardButton] = []
        for part in line.split("||"):
            if "|" not in part:
                continue
            btn_text, btn_url = part.split("|", 1)
            btn_text = btn_text.strip()
            btn_url = btn_url.strip()
            if btn_text and btn_url.startswith(("http://", "https://")):
                row.append(InlineKeyboardButton(text=btn_text, url=btn_url))
        if row:
            rows.append(row)
    return rows


async def _send_post_to_chat(target_chat_id: int, post_obj: dict[str, Any]) -> None:
    kb = InlineKeyboardMarkup(inline_keyboard=post_obj["buttons"]) if post_obj.get("buttons") else None
    ptype = post_obj["type"]
    text = post_obj.get("text") or None
    file_id = post_obj.get("file_id")

    if ptype == "text":
        await bot.send_message(target_chat_id, text or "", reply_markup=kb)
    elif ptype == "photo":
        await bot.send_photo(target_chat_id, photo=file_id, caption=text, reply_markup=kb)
    elif ptype == "video":
        await bot.send_video(target_chat_id, video=file_id, caption=text, reply_markup=kb)
    elif ptype == "audio":
        await bot.send_audio(target_chat_id, audio=file_id, caption=text, reply_markup=kb)
    elif ptype == "document":
        await bot.send_document(target_chat_id, document=file_id, caption=text, reply_markup=kb)


@dp.message(Command("panel"))
async def cmd_panel(message: Message) -> None:
    if not message.from_user:
        return
    uid = message.from_user.id
    if is_owner(uid):
        await message.answer("🛠 <b>Yaratuvchi boshqaruv paneli</b>", reply_markup=build_owner_panel_keyboard(), parse_mode="HTML")
    elif is_admin(uid):
        await message.answer("👮 <b>Admin boshqaruv paneli</b>", reply_markup=build_admin_panel_keyboard(), parse_mode="HTML")
    else:
        await message.answer("Bu panel faqat yaratuvchi va adminlar uchun.")


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    if not message.from_user:
        return
    await record_visit_and_notify(message)

    missing = await check_mandatory_subscriptions(message.from_user.id)
    if missing:
        await message.answer(
            "⚠️ Botdan foydalanish uchun quyidagi kanal/guruhlarga a'zo bo'ling (yoki so'rov yuboring), so'ng «✅ A'zo bo'ldim» tugmasini bosing:",
            reply_markup=build_sub_keyboard(missing),
        )
        return

    await message.answer(
        "Assalomu alaykum!\n"
        "• Instagram yoki TikTok video havolasini yuboring — yuklab beraman va video ostida MP3 tinglash tugmasi chiqadi.\n"
        "• MP3 bilan ishlashingiz mumkin (YouTube vaqtincha o'chirilgan)."
    )


@dp.callback_query(F.data == "sub:noop")
async def cb_sub_noop(callback: CallbackQuery) -> None:
    await callback.answer("Kanal/guruh havolasi mavjud emas.", show_alert=False)


@dp.callback_query(F.data == "sub:check")
async def cb_sub_check(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    missing = await check_mandatory_subscriptions(callback.from_user.id)
    if missing:
        await callback.answer("Hali barcha kanal/guruhlarga a'zo bo'lmagansiz!", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=build_sub_keyboard(missing))
        except Exception:
            pass
        return

    await callback.answer("Rahmat! A'zolik tasdiqlandi.", show_alert=False)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        "✅ A'zolik tasdiqlandi! Endi Instagram yoki TikTok havolasini yuboring (YouTube vaqtincha o'chirilgan)."
    )


@dp.callback_query(F.data == "panel:home")
async def cb_panel_home(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.answer()
    if is_owner(callback.from_user.id):
        await callback.message.edit_text("🛠 <b>Yaratuvchi boshqaruv paneli</b>", reply_markup=build_owner_panel_keyboard(), parse_mode="HTML")
    else:
        await callback.message.edit_text("👮 <b>Admin boshqaruv paneli</b>", reply_markup=build_admin_panel_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data == "panel:stats")
async def cb_panel_stats(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.answer()
    kb = build_owner_panel_keyboard() if is_owner(callback.from_user.id) else build_admin_panel_keyboard()
    await callback.message.edit_text(get_stats_text(), reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "panel:add_sub")
async def cb_panel_add_sub(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    await callback.answer()
    USER_STATES[callback.from_user.id] = {"step": "await_channel_id"}
    await callback.message.answer(
        "➕ Ulamoqchi bo'lgan kanal yoki guruh <b>ID</b> sini yuboring (masalan: <code>-1001234567890</code>).\n"
        "Eslatma: bot ushbu kanal/guruhda admin bo'lishi kerak (zayafka kanal bo'lsa ham).",
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "panel:list_sub")
async def cb_panel_list_sub(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    await callback.answer()
    await callback.message.edit_text(
        "📋 <b>Ulangan majburiy a'zolik ID lari</b> (o'chirish uchun yonidagi ❌ Del tugmasini bosing):",
        reply_markup=build_channels_manage_keyboard(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("sub:del:"))
async def cb_sub_del(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    raw_id = callback.data.split(":", 2)[2]
    try:
        target_id = int(raw_id)
    except ValueError:
        await callback.answer("Noto'g'ri ID", show_alert=True)
        return

    before_len = len(DB.get("channels", []))
    DB["channels"] = [ch for ch in DB.get("channels", []) if int(ch["chat_id"]) != target_id]
    _save_data(DB)

    if len(DB["channels"]) < before_len:
        await callback.answer(f"{target_id} majburiy a'zolikdan o'chirildi.", show_alert=False)
    else:
        await callback.answer("Topilmadi.", show_alert=False)

    await callback.message.edit_text(
        "📋 <b>Ulangan majburiy a'zolik ID lari</b> (o'chirish uchun yonidagi ❌ Del tugmasini bosing):",
        reply_markup=build_channels_manage_keyboard(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "panel:admins")
async def cb_panel_admins(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    await callback.answer()
    await callback.message.edit_text(
        "👮 <b>Adminlar boshqaruvi</b>",
        reply_markup=build_admins_manage_keyboard(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "adm:add")
async def cb_adm_add(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    await callback.answer()
    USER_STATES[callback.from_user.id] = {"step": "await_admin_id"}
    await callback.message.answer("👮 Admin qilmoqchi bo'lgan foydalanuvchining raqamli <b>ID</b> sini yuboring:", parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm:del:"))
async def cb_adm_del(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Faqat yaratuvchi uchun!", show_alert=True)
        return
    try:
        adm_id = int(callback.data.split(":", 2)[2])
    except ValueError:
        await callback.answer("Noto'g'ri ID", show_alert=True)
        return
    if adm_id in DB.get("admins", []):
        DB["admins"].remove(adm_id)
        _save_data(DB)
        await callback.answer("Admin olib tashlandi.", show_alert=False)
    else:
        await callback.answer("Topilmadi.", show_alert=False)
    await callback.message.edit_text(
        "👮 <b>Adminlar boshqaruvi</b>",
        reply_markup=build_admins_manage_keyboard(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "panel:post")
async def cb_panel_post(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    await callback.answer()
    USER_STATES[callback.from_user.id] = {"step": "await_post_content"}
    await callback.message.answer(
        "📣 <b>Post / reklama yuborish</b>\n\n"
        "1-qadam: yubormoqchi bo'lgan xabaringizni (matn, rasm, video yoki audio) yuboring.\n"
        "Keyin tugmalar qo'shish imkoni chiqadi.",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("post:addbtn:"))
async def cb_post_addbtn(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    token = callback.data.split(":", 2)[2]
    if token not in PENDING_POSTS:
        await callback.answer("Post eskirgan.", show_alert=True)
        return
    await callback.answer()
    USER_STATES[callback.from_user.id] = {"step": "await_post_buttons", "post_token": token}
    await callback.message.answer(
        "🔘 Tugmalarni quyidagi ko'rinishda yuboring (har qator — bitta qator tugmalar, bir qatorda bir nechta tugma uchun <code>||</code> ishlating):\n\n"
        "<code>Kanalga kirish | https://t.me/kanal_nomi\n"
        "Sayt | https://example.com || Bot | https://t.me/ucharbot777bot</code>",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("post:send:"))
async def cb_post_send(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Ruxsat yo'q", show_alert=True)
        return
    token = callback.data.split(":", 2)[2]
    post_obj = PENDING_POSTS.get(token)
    if not post_obj:
        await callback.answer("Post eskirgan.", show_alert=True)
        return

    await callback.answer("Yuborilmoqda...")
    user_ids = [int(uid) for uid in DB.get("users", {}).keys()]
    sent = 0
    failed = 0

    for uid in user_ids:
        try:
            await _send_post_to_chat(uid, post_obj)
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1

    PENDING_POSTS.pop(token, None)
    await callback.message.answer(
        f"✅ Post yuborildi!\n• Yetkazildi: <b>{sent}</b> ta\n• Xato / bloklagan: <b>{failed}</b> ta",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("page:"))
async def handle_page_switch(callback: CallbackQuery) -> None:
    await callback.answer()
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        return

    _, search_token, page_str = parts
    if search_token not in SEARCH_CACHE:
        await callback.message.edit_text("Qidiruv eskirgan. Havola yoki so'rovni qayta yuboring.")
        return

    try:
        page = int(page_str)
    except ValueError:
        return

    data = SEARCH_CACHE[search_token]
    items = data["items"]
    total_pages = max(1, math.ceil(len(items) / PAGE_SIZE))
    page = max(0, min(page, total_pages - 1))

    kb = build_search_keyboard(search_token, page=page)
    msg_text = _format_page_text(data["query"], items, page=page, total_pages=total_pages)
    await callback.message.edit_text(msg_text, reply_markup=kb)


@dp.callback_query(F.data.startswith("pick:"))
async def handle_pick_track(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    missing = await check_mandatory_subscriptions(callback.from_user.id)
    if missing:
        await callback.answer("Avval kanal/guruhlarga a'zo bo'ling!", show_alert=True)
        await callback.message.answer(
            "⚠️ Avval majburiy kanal/guruhlarga a'zo bo'ling:",
            reply_markup=build_sub_keyboard(missing),
        )
        return

    await callback.answer()
    track_token = (callback.data or "").split(":", 1)[1]
    track = TRACK_CACHE.get(track_token)
    if not track:
        await callback.message.answer("Taklif eskirgan. Qaytadan urinib ko'ring.")
        return

    url = track["url"]
    status = await callback.message.answer(f"🎵 «{track['title']}» yuklanmoqda...")
    file_path: str | None = None
    try:
        file_path, real_title = await download_audio(url)
        audio_name = real_title or track["title"]
        input_file = FSInputFile(file_path, filename=_safe_filename(audio_name, ".mp3"))
        await callback.message.answer_audio(
            input_file,
            title=audio_name,
            caption=_format_caption(audio_name),
        )
    except YouTubeDisabledError as e:
        await callback.message.answer(str(e))
    except Exception as e:
        await callback.message.answer(f"MP3 yuklashda xatolik: {e}")
    finally:
        await _cleanup_message_and_file(status, file_path)


@dp.callback_query(F.data.startswith("dl:"))
async def handle_direct_download(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    missing = await check_mandatory_subscriptions(callback.from_user.id)
    if missing:
        await callback.answer("Avval kanal/guruhlarga a'zo bo'ling!", show_alert=True)
        await callback.message.answer(
            "⚠️ Avval majburiy kanal/guruhlarga a'zo bo'ling:",
            reply_markup=build_sub_keyboard(missing),
        )
        return

    await callback.answer()
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        return

    _, mode, url_token = parts
    url = URL_CACHE.get(url_token)
    if not url:
        await callback.message.answer("Havola eskirgan. Qayta yuboring.")
        return

    status = await callback.message.answer("⏳ Yuklab olinmoqda, biroz kuting...")
    file_path: str | None = None
    try:
        if mode == "video":
            file_path, title = await download_media(url)
            input_file = FSInputFile(file_path, filename=_safe_filename(title, ".mp4"))
            await callback.message.answer_video(
                input_file,
                caption=_format_caption(title),
                reply_markup=build_video_result_keyboard(url),
            )
        else:
            file_path, title = await download_audio(url)
            input_file = FSInputFile(file_path, filename=_safe_filename(title, ".mp3"))
            await callback.message.answer_audio(
                input_file,
                title=title,
                caption=_format_caption(title),
            )
    except YouTubeDisabledError as e:
        await callback.message.answer(str(e))
    except Exception as e:
        await callback.message.answer(f"Xatolik: {e}")
    finally:
        await _cleanup_message_and_file(status, file_path)


async def _handle_admin_state(message: Message) -> bool:
    if not message.from_user:
        return False
    uid = message.from_user.id
    state = USER_STATES.get(uid)
    if not state:
        return False

    step = state.get("step")

    if step == "await_channel_id":
        raw_id = (message.text or "").strip()
        try:
            chat_id = int(raw_id)
        except ValueError:
            await message.answer("Iltimos, to'g'ri raqamli kanal/guruh ID yuboring (masalan: -1001234567890).")
            return True

        USER_STATES.pop(uid, None)
        try:
            chat_obj = await bot.get_chat(chat_id)
            me = await bot.get_chat_member(chat_id=chat_id, user_id=(await bot.me()).id)
            if me.status not in ("administrator", "creator"):
                await message.answer(
                    "⚠️ Bot ushbu kanal/guruhda admin emas! Avval botni kanal/guruhga admin qiling, keyin qayta ID yuboring."
                )
                return True

            invite_link: str | None = None
            username = chat_obj.username
            if not username:
                try:
                    inv = await bot.create_chat_invite_link(
                        chat_id=chat_id,
                        creates_join_request=True,
                        name="Majburiy azolik",
                    )
                    invite_link = inv.invite_link
                except Exception:
                    invite_link = chat_obj.invite_link

            exists = any(int(c["chat_id"]) == chat_id for c in DB.get("channels", []))
            if not exists:
                DB["channels"].append({
                    "chat_id": chat_id,
                    "title": chat_obj.title or str(chat_id),
                    "username": username,
                    "invite_link": invite_link,
                })
                _save_data(DB)

            await message.answer(
                f"✅ Muvaffaqiyatli ulandi!\n• Nomi: <b>{chat_obj.title or chat_id}</b>\n• ID: <code>{chat_id}</code>",
                reply_markup=build_channels_manage_keyboard(),
                parse_mode="HTML",
            )
        except Exception as e:
            await message.answer(f"Kanal/guruhni ulashda xatolik: {e}")
        return True

    if step == "await_admin_id":
        raw_id = (message.text or "").strip()
        try:
            adm_id = int(raw_id)
        except ValueError:
            await message.answer("Iltimos, foydalanuvchining raqamli ID sini yuboring.")
            return True

        USER_STATES.pop(uid, None)
        admins = DB.setdefault("admins", [])
        if adm_id not in admins:
            admins.append(adm_id)
            _save_data(DB)
        await message.answer(
            f"✅ <code>{adm_id}</code> admin qilindi.",
            reply_markup=build_admins_manage_keyboard(),
            parse_mode="HTML",
        )
        return True

    if step == "await_post_content":
        USER_STATES.pop(uid, None)
        post_obj: dict[str, Any] = {"buttons": []}

        if message.photo:
            post_obj["type"] = "photo"
            post_obj["file_id"] = message.photo[-1].file_id
            post_obj["text"] = message.caption or ""
        elif message.video:
            post_obj["type"] = "video"
            post_obj["file_id"] = message.video.file_id
            post_obj["text"] = message.caption or ""
        elif message.audio:
            post_obj["type"] = "audio"
            post_obj["file_id"] = message.audio.file_id
            post_obj["text"] = message.caption or ""
        elif message.document:
            post_obj["type"] = "document"
            post_obj["file_id"] = message.document.file_id
            post_obj["text"] = message.caption or ""
        elif message.text:
            post_obj["type"] = "text"
            post_obj["text"] = message.text
        else:
            await message.answer("Bu xabar turi qo'llab-quvvatlanmaydi. Matn, rasm, video yoki audio yuboring.")
            return True

        token = _save_pending_post(post_obj)
        preview_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="➕ Tugma qo'shish", callback_data=f"post:addbtn:{token}")],
                [InlineKeyboardButton(text="🚀 Barchaga yuborish", callback_data=f"post:send:{token}")],
            ]
        )
        await message.answer("👀 Post tayyor. Tugma qo'shasizmi yoki barchaga yuboraymi?", reply_markup=preview_kb)
        return True

    if step == "await_post_buttons":
        token = state.get("post_token")
        USER_STATES.pop(uid, None)
        post_obj = PENDING_POSTS.get(token or "")
        if not post_obj:
            await message.answer("Post eskirgan. Qaytadan boshlang.")
            return True

        buttons = _parse_post_buttons(message.text or "")
        post_obj["buttons"] = [[b.model_dump() for b in row] for row in buttons]
        kb = InlineKeyboardMarkup(inline_keyboard=post_obj["buttons"]) if post_obj["buttons"] else None

        await _send_post_to_chat(uid, post_obj)
        send_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🚀 Barchaga yuborish", callback_data=f"post:send:{token}")]
            ]
        )
        await message.answer(
            "✅ Tugmalar qo'shildi. Yuqoridagi ko'rinishni tasdiqlasangiz, barchaga yuborish tugmasini bosing:",
            reply_markup=send_kb if kb is not None else send_kb,
        )
        return True

    return False


@dp.message(F.text)
async def handle_text_message(message: Message) -> None:
    if not message.from_user:
        return
    await record_visit_and_notify(message)

    if await _handle_admin_state(message):
        return

    missing = await check_mandatory_subscriptions(message.from_user.id)
    if missing:
        await message.answer(
            "⚠️ Botdan foydalanish uchun quyidagi kanal/guruhlarga a'zo bo'ling (yoki so'rov yuboring), so'ng «✅ A'zo bo'ldim» tugmasini bosing:",
            reply_markup=build_sub_keyboard(missing),
        )
        return

    text = (message.text or "").strip()
    if not text:
        return

    url_match = URL_PATTERN.search(text)
    if url_match:
        url = url_match.group(0).rstrip(".,!?)")
        if any(domain in url.lower() for domain in ("youtube.com", "youtu.be", "youtube-nocookie.com")):
            await message.answer(
                "YouTube'dan yuklab olish vaqtincha o'chirilgan. Faqat Instagram, TikTok va MP3 ishlaydi."
            )
            return
        await message.answer(
            "Formatni tanlang:",
            reply_markup=build_url_keyboard(url),
        )
        return

    status = await message.answer(f"🔎 «{text}» bo'yicha MP3 qidirilmoqda...")
    try:
        items = await search_audio_tracks(text, limit=30)
    except YouTubeDisabledError as e:
        await _cleanup_message_and_file(status, None)
        await message.answer(str(e))
        return
    except Exception as e:
        await _cleanup_message_and_file(status, None)
        await message.answer(f"Qidiruvda xatolik: {e}")
        return

    await _cleanup_message_and_file(status, None)
    if not items:
        await message.answer("Hech narsa topilmadi. Boshqa so'z bilan urinib ko'ring.")
        return

    search_token = _save_search(text, items)
    total_pages = max(1, math.ceil(len(items) / PAGE_SIZE))
    kb = build_search_keyboard(search_token, page=0)
    msg_text = _format_page_text(text, items, page=0, total_pages=total_pages)
    await message.answer(msg_text, reply_markup=kb)


async def main() -> None:
    await dp.start_polling(bot)
import asyncio
import os
import uuid
from pathlib import Path
import yt_dlp
from aiogram import F, Router
from aiogram.types import CallbackQuery, FSInputFile

router = Router()

TEMP_DIR = Path("temp_media")
TEMP_DIR.mkdir(exist_ok=True)

# Vaqtinchalik kesh: callback_data qisqa bo'lishi uchun job_id -> video_url
PENDING_AUDIO_JOBS: dict[str, str] = {}


def create_audio_job(url: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    PENDING_AUDIO_JOBS[job_id] = url
    return job_id


def _download_mp3_sync(url: str, output_template: str) -> Path:
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        base_path = Path(ydl.prepare_filename(info)).with_suffix(".mp3")
        if base_path.exists():
            return base_path

        # Ba'zi hollarda fayl nomi kengaytmasi farq qilishi mumkin
        parent = Path(output_template).parent
        prefix = Path(output_template).name
        for file in parent.glob(f"{prefix}*"):
            if file.suffix.lower() == ".mp3":
                return file

    raise FileNotFoundError("MP3 fayl yaratilmadi.")


@router.callback_query(F.data.startswith("fmt_mp3:"))
async def send_mp3_handler(callback: CallbackQuery) -> None:
    job_id = callback.data.split(":", 1)[1]
    url = PENDING_AUDIO_JOBS.get(job_id)

    if not url:
        await callback.answer("Havola muddati tugagan, qaytadan yuboring.", show_alert=True)
        return

    await callback.answer("MP3 tayyorlanmoqda...")
    status_msg = await callback.message.answer("🎧 Audio (MP3) ajratilmoqda, biroz kuting...")

    unique_name = f"audio_{uuid.uuid4().hex[:10]}"
    output_template = str(TEMP_DIR / unique_name)
    mp3_path: Path | None = None

    try:
        mp3_path = await asyncio.to_thread(_download_mp3_sync, url, output_template)

        # Telegram bot uchun standart fayl hajmi cheklovi (~50 MB)
        size_mb = mp3_path.stat().st_size / (1024 * 1024)
        if size_mb > 50:
            await status_msg.edit_text("❌ MP3 hajmi 50 MB dan katta, yuborib bo‘lmadi.")
            return

        audio_file = FSInputFile(path=mp3_path, filename=f"{mp3_path.stem}.mp3")
        await callback.message.answer_audio(
            audio=audio_file,
            caption="🎵 Tayyor! @ucharbot777bot orqali yuklab olindi.",
        )
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ MP3 yuborishda xatolik: {e}")

    finally:
        if mp3_path and mp3_path.exists():
            try:
                os.remove(mp3_path)
            except OSError:
                pass
                


if __name__ == "__main__":
    asyncio.run(main())
