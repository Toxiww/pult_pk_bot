"""Telegram-бот для керування власним ПК (Windows або Linux).

Встановлення:  pip install -r requirements.txt
Токен та ID:   файл .env
"""

import asyncio
import ctypes
from datetime import datetime
from html import escape
from io import BytesIO
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import webbrowser

import cv2
from dotenv import load_dotenv
import mss
import mss.tools
import psutil
import pyautogui
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env", encoding="utf-8-sig")

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID") or 0)
WINDOWS = platform.system() == "Windows"

pyautogui.FAILSAFE = False

# Прапорець для subprocess: на Linux атрибута немає
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Заборонені символи в назвах папок Windows/Linux
INVALID_FOLDER_CHARS = set('\\/:*?"<>|')

# ---------- Нижні кнопки (Reply-меню) ----------
BTN_MAIN = "🎛 Основні команди"
BTN_MEDIA = "🎵 Медіа та звук"
BTN_STATUS = "📊 Статус ПК"
BTN_WINDOWS = "🪟 Вікна"
BTN_CANCEL = "↩️ Скасувати вимкнення"

REPLY_MENU = ReplyKeyboardMarkup(
    [[BTN_MAIN, BTN_MEDIA], [BTN_STATUS, BTN_WINDOWS], [BTN_CANCEL]],
    resize_keyboard=True,
)


# ---------- Інлайн-меню ----------
def main_commands_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ Закрити меню", callback_data="cmd:back")],
        [
            InlineKeyboardButton("Завершення роботи ✅", callback_data="confirm:shutdown"),
            InlineKeyboardButton("Перезавантаження 🔄", callback_data="confirm:restart"),
        ],
        [
            InlineKeyboardButton("Сон 💤", callback_data="cmd:sleep"),
            InlineKeyboardButton("Таймер вимкнення ⏱", callback_data="menu:timer"),
        ],
        [InlineKeyboardButton("Блокування екрана 👀", callback_data="cmd:lock")],
        [
            InlineKeyboardButton("Скріншот 📸", callback_data="cmd:screenshot"),
            InlineKeyboardButton("Вебкамера 📷", callback_data="cmd:webcam"),
        ],
        [
            InlineKeyboardButton("Змінити мову 🌐", callback_data="cmd:lang"),
            InlineKeyboardButton("Згорнути всі ⚪", callback_data="cmd:minimize"),
        ],
        [
            InlineKeyboardButton("Скрол вгору ⬆️", callback_data="cmd:scroll_up"),
            InlineKeyboardButton("Скрол вниз ⬇️", callback_data="cmd:scroll_down"),
        ],
        [
            InlineKeyboardButton("Повний екран 🖥️", callback_data="cmd:fullscreen"),
            InlineKeyboardButton("Швидкий запуск 🚀", callback_data="menu:apps"),
        ],
        [InlineKeyboardButton("Очистити кошик 🗑️", callback_data="confirm:empty_bin")],
        [InlineKeyboardButton("Створити папку 📁", callback_data="cmd:mkdir")],
    ])


def media_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔉 -", callback_data="media:voldown"),
            InlineKeyboardButton("🔇 Mute", callback_data="media:mute"),
            InlineKeyboardButton("🔊 +", callback_data="media:volup"),
        ],
        [
            InlineKeyboardButton("⏮ Назад", callback_data="media:prev"),
            InlineKeyboardButton("⏯ Плей/Пауза", callback_data="media:playpause"),
            InlineKeyboardButton("⏭ Вперед", callback_data="media:next"),
        ],
        [
            InlineKeyboardButton("␣ Space", callback_data="media:space"),
            InlineKeyboardButton("⎋ Esc", callback_data="media:esc"),
            InlineKeyboardButton("🖥️ F11", callback_data="cmd:fullscreen"),
        ],
        [
            InlineKeyboardButton("⬆️ Скрол", callback_data="cmd:scroll_up"),
            InlineKeyboardButton("⬇️ Скрол", callback_data="cmd:scroll_down"),
        ],
        [InlineKeyboardButton("⬅️ Назад", callback_data="cmd:back")],
    ])


def timer_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("15 хв", callback_data="timer:900"),
            InlineKeyboardButton("30 хв", callback_data="timer:1800"),
        ],
        [
            InlineKeyboardButton("1 год", callback_data="timer:3600"),
            InlineKeyboardButton("2 год", callback_data="timer:7200"),
        ],
        [InlineKeyboardButton("↩️ Скасувати таймер", callback_data="timer:cancel")],
        [InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")],
    ])


def apps_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("▶️ YouTube", callback_data="app:youtube"),
            InlineKeyboardButton("🌐 Браузер", callback_data="app:browser"),
        ],
        [
            InlineKeyboardButton("🗂 Провідник", callback_data="app:explorer"),
            InlineKeyboardButton("🎮 Steam", callback_data="app:steam"),
        ],
        [InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")],
    ])


def confirm_markup(action: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Так", callback_data=f"cmd:{action}"),
        InlineKeyboardButton("❌ Ні", callback_data="menu:main"),
    ]])


def cancel_mkdir_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("❌ Скасувати", callback_data="mkdir:cancel")]]
    )


# ---------- Керування вікнами та системою (Windows) ----------
IGNORED_TITLES = {
    "Program Manager",
    "Settings",
    "Microsoft Text Input Application",
}

if WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32

    WM_CLOSE = 0x0010
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    GW_OWNER = 4
    DWMWA_CLOAKED = 14

    SHERB_NOCONFIRMATION = 0x00000001
    SHERB_NOPROGRESSUI = 0x00000002
    SHERB_NOSOUND = 0x00000004

    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    kernel32.GetConsoleWindow.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    def list_windows() -> list[tuple[int, str]]:
        found: list[tuple[int, str]] = []
        own_console = kernel32.GetConsoleWindow()

        def callback(hwnd, _):
            if hwnd == own_console:
                return True
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
                return True
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            cloaked = ctypes.c_int(0)
            dwmapi.DwmGetWindowAttribute(
                hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            if cloaked.value:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value not in IGNORED_TITLES:
                found.append((hwnd, buf.value))
            return True

        user32.EnumWindows(EnumProc(callback), 0)
        return found

    def close_window(hwnd: int) -> bool:
        if not user32.IsWindow(hwnd):
            return False
        return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))

    def empty_recycle_bin() -> bool:
        flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        res = shell32.SHEmptyRecycleBinW(None, None, flags)
        return res in (0, -2147418113)


def windows_view() -> tuple[str, InlineKeyboardMarkup]:
    windows = list_windows()[:30]
    rows = [
        [InlineKeyboardButton(f"✖ {title[:40]}", callback_data=f"close:{hwnd}")]
        for hwnd, title in windows
    ]
    if windows:
        rows.append([InlineKeyboardButton("✖ Закрити всі", callback_data="closeall")])
        text = "🪟 Натисни на вікно, щоб закрити його:"
    else:
        text = "Відкритих вікон не знайдено"
    rows.append([InlineKeyboardButton("🔄 Оновити", callback_data="refresh")])
    return text, InlineKeyboardMarkup(rows)


def get_system_status() -> str:
    cpu = psutil.cpu_percent(interval=0.5)
    ram = psutil.virtual_memory()
    uptime_sec = int(time.time() - psutil.boot_time())
    hours, rem = divmod(uptime_sec, 3600)
    minutes = rem // 60

    disks_info = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or part.fstype == "":
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            free_gb = usage.free / (1024**3)
            total_gb = usage.total / (1024**3)
            disks_info.append(
                f"  • <code>{escape(part.device)}</code> вільно {free_gb:.1f} / {total_gb:.0f} ГБ"
            )
        except PermissionError:
            continue

    text = (
        f"📊 <b>Статус ПК</b>\n\n"
        f"🧠 CPU: <b>{cpu}%</b>\n"
        f"💾 RAM: <b>{ram.percent}%</b> ({ram.used / 1024**3:.1f} / {ram.total / 1024**3:.1f} ГБ)\n"
        f"⏱ Аптайм: <b>{hours} год {minutes} хв</b>\n"
        f"💿 Диски:\n" + "\n".join(disks_info[:4])
    )
    return text


def top_processes_view() -> tuple[str, InlineKeyboardMarkup]:
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mem = p.info["memory_info"].rss / (1024**2)
            procs.append((mem, p.info["pid"], p.info["name"] or "?"))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(reverse=True)
    top = procs[:5]

    rows = [
        [InlineKeyboardButton(f"✖ {name[:20]} ({mem:.0f} МБ)", callback_data=f"kill:{pid}")]
        for mem, pid, name in top
    ]
    rows.append([
        InlineKeyboardButton("🔄 Оновити", callback_data="status:procs"),
        InlineKeyboardButton("⬅️ Назад", callback_data="status:main"),
    ])
    return "🔝 <b>Топ-5 процесів за RAM</b> (натисни, щоб закрити):", InlineKeyboardMarkup(rows)


def take_screenshot() -> BytesIO:
    with mss.mss() as sct:
        monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        sct_img = sct.grab(monitor)
        png_bytes = mss.tools.to_png(sct_img.rgb, sct_img.size)
    buf = BytesIO(png_bytes)
    buf.seek(0)
    return buf


def take_webcam_photo() -> BytesIO | None:
    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW if WINDOWS else cv2.CAP_ANY)
    if not cap.isOpened():
        return None
    try:
        for _ in range(5):  # прогрів камери
            cap.read()
        ret, frame = cap.read()
        if not ret:
            return None
        ok, encoded = cv2.imencode(".jpg", frame)
        if not ok:
            return None
        buf = BytesIO(encoded.tobytes())
        buf.seek(0)
        return buf
    finally:
        cap.release()


def run_cmd(command: list[str]) -> int:
    try:
        return subprocess.run(
            command, capture_output=True, creationflags=CREATE_NO_WINDOW
        ).returncode
    except FileNotFoundError:
        return 127


def open_steam() -> None:
    if WINDOWS:
        os.startfile("steam://open/main")  # type: ignore[attr-defined]
    else:
        webbrowser.open("steam://open/main")


# ---------- Захист: команди приймаються тільки від власника ----------
async def allowed(update: Update) -> bool:
    user = update.effective_user
    if user is None:
        return False
    if OWNER_ID == 0:
        await update.effective_message.reply_text(
            f"Твій ID: {user.id}\nВпиши його в .env як OWNER_ID і перезапусти бота"
        )
        return False
    if user.id != OWNER_ID:
        if update.callback_query:
            await update.callback_query.answer("⛔ Доступ заборонено", show_alert=True)
        else:
            await update.effective_message.reply_text("⛔ Доступ заборонено")
        return False
    return True


# ---------- Обробники ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await allowed(update):
        return
    context.user_data["awaiting_folder"] = False
    await update.message.reply_text("Меню керування ПК 👇", reply_markup=REPLY_MENU)
    await update.message.reply_text(
        "Основні команди:", reply_markup=main_commands_markup()
    )


async def on_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await allowed(update):
        return
    text = update.message.text.strip()

    # Очікування назви нової папки
    if context.user_data.get("awaiting_folder"):
        context.user_data["awaiting_folder"] = False
        if text not in {BTN_MAIN, BTN_MEDIA, BTN_STATUS, BTN_WINDOWS, BTN_CANCEL}:
            if not text or any(c in INVALID_FOLDER_CHARS for c in text):
                await update.message.reply_text(
                    "❌ Назва містить недопустимі символи: \\ / : * ? \" < > |"
                )
                return
            desktop = Path.home() / "Desktop"
            folder_path = desktop / text
            try:
                folder_path.mkdir(parents=True, exist_ok=True)
                await update.message.reply_text(
                    f"✅ Папку створено на Робочому столі:\n<code>{escape(str(folder_path))}</code>",
                    parse_mode="HTML",
                )
            except Exception as e:
                await update.message.reply_text(f"❌ Не вдалося створити папку: {escape(str(e))}")
            return

    if text == BTN_MAIN:
        await update.message.reply_text(
            "Основні команди:", reply_markup=main_commands_markup()
        )
    elif text == BTN_MEDIA:
        await update.message.reply_text(
            "🎵 Медіа та звук:", reply_markup=media_markup()
        )
    elif text == BTN_STATUS:
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔝 Топ процесів", callback_data="status:procs"),
            InlineKeyboardButton("🔄 Оновити", callback_data="status:main"),
        ]])
        await update.message.reply_text(
            get_system_status(), parse_mode="HTML", reply_markup=markup
        )
    elif text == BTN_CANCEL:
        cmd = ["shutdown", "/a"] if WINDOWS else ["shutdown", "-c"]
        code = run_cmd(cmd)
        if code == 0:
            await update.message.reply_text("✅ Вимкнення/перезавантаження скасовано")
        else:
            await update.message.reply_text("ℹ️ Немає активного таймера для скасування")
    elif text == BTN_WINDOWS:
        if not WINDOWS:
            await update.message.reply_text("Керування вікнами працює тільки у Windows")
            return
        view_text, markup = windows_view()
        await update.message.reply_text(view_text, reply_markup=markup)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await allowed(update):
        return
    query = update.callback_query
    data = query.data

    # --- Підтвердження небезпечних дій ---
    if data.startswith("confirm:"):
        action = data.split(":")[1]
        labels = {
            "shutdown": "🔌 Точно вимкнути ПК?",
            "restart": "🔄 Точно перезавантажити ПК?",
            "empty_bin": "🗑️ Точно очистити кошик?",
        }
        await query.answer()
        await query.edit_message_text(
            labels.get(action, "Підтвердити дію?"),
            reply_markup=confirm_markup(action),
        )
        return

    # --- Перемикання підменю ---
    if data == "menu:main":
        await query.answer()
        await query.edit_message_text(
            "Основні команди:", reply_markup=main_commands_markup()
        )
        return
    if data == "menu:timer":
        await query.answer()
        await query.edit_message_text(
            "⏱ Через скільки вимкнути ПК?", reply_markup=timer_markup()
        )
        return
    if data == "menu:apps":
        await query.answer()
        await query.edit_message_text(
            "🚀 Швидкий запуск:", reply_markup=apps_markup()
        )
        return

    # --- Скасування створення папки ---
    if data == "mkdir:cancel":
        context.user_data["awaiting_folder"] = False
        await query.answer("Скасовано")
        try:
            await query.message.delete()
        except BadRequest:
            pass
        return

    # --- Таймер вимкнення ---
    if data.startswith("timer:"):
        val = data.split(":")[1]
        if val == "cancel":
            cmd = ["shutdown", "/a"] if WINDOWS else ["shutdown", "-c"]
            code = run_cmd(cmd)
            msg = "✅ Таймер скасовано" if code == 0 else "ℹ️ Немає активного таймера"
            await query.answer(msg, show_alert=True)
        else:
            seconds = int(val)
            minutes = seconds // 60
            cmd = (
                ["shutdown", "/s", "/t", str(seconds)]
                if WINDOWS
                else ["shutdown", "-h", f"+{minutes}"]
            )
            code = run_cmd(cmd)
            msg = (
                f"⏱ ПК вимкнеться через {minutes} хв"
                if code == 0
                else f"❌ Помилка, код {code}"
            )
            await query.answer(msg, show_alert=True)
        return

    # --- Швидкий запуск програм ---
    if data.startswith("app:"):
        app_name = data.split(":")[1]
        if app_name == "youtube":
            webbrowser.open("https://www.youtube.com")
            await query.answer("▶️ Відкриваю YouTube")
        elif app_name == "browser":
            webbrowser.open("https://www.google.com")
            await query.answer("🌐 Відкриваю браузер")
        elif app_name == "explorer":
            if WINDOWS:
                subprocess.Popen(["explorer"])
            else:
                subprocess.Popen(["xdg-open", str(Path.home())])
            await query.answer("🗂 Відкриваю провідник")
        elif app_name == "steam":
            open_steam()
            await query.answer("🎮 Відкриваю Steam")
        return

    # --- Медіа та звук ---
    if data.startswith("media:"):
        m = data.split(":")[1]
        key_map = {
            "volup": "volumeup",
            "voldown": "volumedown",
            "mute": "volumemute",
            "playpause": "playpause",
            "next": "nexttrack",
            "prev": "prevtrack",
            "space": "space",
            "esc": "esc",
        }
        key = key_map.get(m)
        if key:
            pyautogui.press(key)
            await query.answer(f"Виконано: {m}")
        return

    # --- Статус та процеси ---
    if data == "status:main":
        await query.answer()
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔝 Топ процесів", callback_data="status:procs"),
            InlineKeyboardButton("🔄 Оновити", callback_data="status:main"),
        ]])
        try:
            await query.edit_message_text(
                get_system_status(), parse_mode="HTML", reply_markup=markup
            )
        except BadRequest:
            pass
        return

    if data == "status:procs":
        await query.answer()
        text, markup = top_processes_view()
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest:
            pass
        return

    if data.startswith("kill:"):
        pid = int(data.split(":")[1])
        try:
            psutil.Process(pid).terminate()
            await query.answer("✅ Процес завершено")
        except Exception as e:
            await query.answer(f"❌ Помилка: {e}", show_alert=True)
        await asyncio.sleep(0.5)
        text, markup = top_processes_view()
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest:
            pass
        return

    # --- Основні команди ---
    if data.startswith("cmd:"):
        action = data.split(":")[1]

        if action == "back":
            context.user_data["awaiting_folder"] = False
            await query.answer("Закрито")
            try:
                await query.message.delete()
            except BadRequest:
                pass
            return

        elif action == "shutdown":
            cmd = ["shutdown", "/s", "/t", "30"] if WINDOWS else ["shutdown", "-h", "+1"]
            delay = "30 секунд" if WINDOWS else "1 хвилину"
            code = run_cmd(cmd)
            msg = (
                f"🔌 ПК вимкнеться через {delay}."
                if code == 0
                else f"❌ Не вдалося вимкнути, код {code}. На Linux потрібні права sudo."
            )
            await query.answer(msg, show_alert=True)
            await query.edit_message_text(
                "Основні команди:", reply_markup=main_commands_markup()
            )

        elif action == "restart":
            cmd = ["shutdown", "/r", "/t", "30"] if WINDOWS else ["shutdown", "-r", "+1"]
            delay = "30 секунд" if WINDOWS else "1 хвилину"
            code = run_cmd(cmd)
            msg = (
                f"🔄 ПК перезавантажиться через {delay}."
                if code == 0
                else f"❌ Не вдалося перезавантажити, код {code}. На Linux потрібні права sudo."
            )
            await query.answer(msg, show_alert=True)
            await query.edit_message_text(
                "Основні команди:", reply_markup=main_commands_markup()
            )

        elif action == "sleep":
            if WINDOWS:
                code = run_cmd(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            else:
                code = run_cmd(["systemctl", "suspend"])
            if code == 0:
                await query.answer("💤 Переводжу ПК у сон...")
            else:
                await query.answer(f"❌ Не вдалося, код {code}", show_alert=True)

        elif action == "lock":
            if WINDOWS:
                ctypes.windll.user32.LockWorkStation()
                await query.answer("🔒 Екран заблоковано")
            else:
                code = run_cmd(["xdg-screensaver", "lock"])
                if code == 0:
                    await query.answer("🔒 Команду блокування надіслано")
                else:
                    await query.answer("❌ Не вдалося заблокувати екран", show_alert=True)

        elif action == "screenshot":
            await query.answer("📸 Роблю скріншот...")
            buf = take_screenshot()
            await query.message.reply_photo(
                photo=buf, caption=f"📸 {datetime.now():%d.%m.%Y %H:%M:%S}"
            )

        elif action == "webcam":
            await query.answer("📷 Роблю фото з вебкамери...")
            buf = take_webcam_photo()
            if buf is None:
                await query.message.reply_text("❌ Вебкамера недоступна або зайнята")
            else:
                await query.message.reply_photo(
                    photo=buf, caption=f"📷 {datetime.now():%d.%m.%Y %H:%M:%S}"
                )

        elif action == "lang":
            if WINDOWS:
                pyautogui.hotkey("alt", "shift")
            else:
                pyautogui.hotkey("super", "space")
            await query.answer("🌐 Мову змінено")

        elif action == "minimize":
            pyautogui.hotkey("win", "d")
            await query.answer("⚪ Вікна згорнуто")

        elif action == "scroll_up":
            pyautogui.scroll(500)
            await query.answer("⬆️ Скрол вгору")

        elif action == "scroll_down":
            pyautogui.scroll(-500)
            await query.answer("⬇️ Скрол вниз")

        elif action == "fullscreen":
            pyautogui.press("f11")
            await query.answer("🖥️ Повний екран (F11)")

        elif action == "empty_bin":
            if WINDOWS:
                ok = empty_recycle_bin()
                await query.answer(
                    "🗑️ Кошик очищено" if ok else "❌ Помилка очищення кошика",
                    show_alert=True,
                )
            else:
                await query.answer("Працює тільки у Windows", show_alert=True)
            await query.edit_message_text(
                "Основні команди:", reply_markup=main_commands_markup()
            )

        elif action == "mkdir":
            context.user_data["awaiting_folder"] = True
            await query.answer()
            await query.message.reply_text(
                "📁 Напиши назву нової папки (вона створиться на Робочому столі):",
                reply_markup=cancel_mkdir_markup(),
            )
        return

    # --- Керування вікнами ---
    if not WINDOWS:
        await query.answer("Тільки для Windows", show_alert=True)
        return

    if data.startswith("close:"):
        hwnd = int(data.split(":")[1])
        if hwnd in {h for h, _ in list_windows()}:
            close_window(hwnd)
        await asyncio.sleep(0.7)
    elif data == "closeall":
        for hwnd, _ in list_windows():
            close_window(hwnd)
        await asyncio.sleep(0.7)

    await query.answer()
    view_text, markup = windows_view()
    try:
        await query.edit_message_text(view_text, reply_markup=markup)
    except BadRequest:
        pass


async def on_startup(app: Application) -> None:
    if OWNER_ID == 0:
        return
    text = f"🟢 ПК увімкнено\n🕒 {datetime.now():%d.%m.%Y %H:%M:%S}"
    for _ in range(10):
        try:
            await app.bot.send_message(OWNER_ID, text, reply_markup=REPLY_MENU)
            return
        except Exception:
            await asyncio.sleep(5)


def main() -> None:
    if not TOKEN:
        raise SystemExit("Впиши BOT_TOKEN у файл .env")
    app = Application.builder().token(TOKEN).post_init(on_startup).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_menu))
    app.run_polling(drop_pending_updates=True, bootstrap_retries=-1)


if __name__ == "__main__":
    main()
