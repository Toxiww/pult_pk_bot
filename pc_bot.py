"""Telegram-бот для керування власним ПК (Windows або Linux).

Встановлення:  setup.bat
Запуск:        run.bat
Токен та ID:   файл .env
"""

import asyncio
import os
from pathlib import Path
import platform
import subprocess
import sys
from datetime import datetime

from dotenv import load_dotenv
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

# Визначаємо правильну папку для .env (працює і для .py, і для зібраного .exe)
if getattr(sys, "frozen", False):
  BASE_DIR = Path(sys.executable).resolve().parent
else:
  BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env", encoding="utf-8-sig")

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID") or 0)

WINDOWS = platform.system() == "Windows"

# ---------- Кнопки головного меню ----------
BTN_OFF = "🔌 Вимкнути ПК"
BTN_RESTART = "🔄 Перезавантажити"
BTN_WINDOWS = "🪟 Вікна"
BTN_CANCEL = "↩️ Скасувати"

MENU = ReplyKeyboardMarkup(
    [[BTN_OFF, BTN_RESTART], [BTN_WINDOWS, BTN_CANCEL]],
    resize_keyboard=True,
)

# ---------- Керування вікнами (тільки Windows) ----------
IGNORED_TITLES = {
    "Program Manager",
    "Settings",
    "Microsoft Text Input Application",
}

if WINDOWS:
  import ctypes
  from ctypes import wintypes

  user32 = ctypes.windll.user32
  dwmapi = ctypes.windll.dwmapi
  kernel32 = ctypes.windll.kernel32

  WM_CLOSE = 0x0010
  GWL_EXSTYLE = -20
  WS_EX_TOOLWINDOW = 0x00000080
  GW_OWNER = 4
  DWMWA_CLOAKED = 14

  EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
  kernel32.GetConsoleWindow.restype = wintypes.HWND
  user32.IsWindow.argtypes = [wintypes.HWND]
  user32.IsWindowVisible.argtypes = [wintypes.HWND]
  user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
  user32.GetWindow.restype = wintypes.HWND
  user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
  user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
  user32.GetWindowTextW.argtypes = [
      wintypes.HWND,
      wintypes.LPWSTR,
      ctypes.c_int,
  ]
  user32.PostMessageW.argtypes = [
      wintypes.HWND,
      wintypes.UINT,
      wintypes.WPARAM,
      wintypes.LPARAM,
  ]

  def list_windows() -> list[tuple[int, str]]:
    """Повертає видимі вікна верхнього рівня: (handle, заголовок)."""
    found: list[tuple[int, str]] = []
    own_console = kernel32.GetConsoleWindow()

    def callback(hwnd, _):
      if hwnd == own_console:  # не закривати консоль самого бота
        return True
      if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
        return True
      if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return True
      cloaked = ctypes.c_int(0)  # приховані вікна UWP-програм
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
    """Те саме, що натиснути хрестик: програма сама виріє, закриватись чи ні."""
    if not user32.IsWindow(hwnd):
      return False
    return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def windows_view() -> tuple[str, InlineKeyboardMarkup]:
  """Текст і кнопки зі списком відкритих вікон."""
  windows = list_windows()[:30]
  rows = [
      [
          InlineKeyboardButton(
              f"✖ {title[:40]}", callback_data=f"close:{hwnd}"
          )
      ]
      for hwnd, title in windows
  ]
  if windows:
    rows.append([InlineKeyboardButton("✖ Закрити всі", callback_data="closeall")])
    text = "🪟 Натисни на вікно, щоб закрити його:"
  else:
    text = "Відкритих вікон не знайдено"
  rows.append([InlineKeyboardButton("🔄 Оновити", callback_data="refresh")])
  return text, InlineKeyboardMarkup(rows)


# ---------- Захист: команди приймаються тільки від власника ----------
async def allowed(update: Update) -> bool:
  user = update.effective_user
  if user is None:
    return False
  if OWNER_ID == 0:  # режим першого налаштування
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


async def power(update: Update, command: list[str], success: str) -> None:
  flags = subprocess.CREATE_NO_WINDOW if WINDOWS else 0
  result = subprocess.run(command, capture_output=True, creationflags=flags)
  if result.returncode == 0:
    await update.message.reply_text(success)
  else:
    await update.message.reply_text(f"❌ Помилка, код {result.returncode}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  if await allowed(update):
    await update.message.reply_text("Меню керування ПК 👇", reply_markup=MENU)


async def on_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  if not await allowed(update):
    return
  text = update.message.text
  delay = "30 секунд" if WINDOWS else "1 хвилину"

  if text == BTN_OFF:
    command = (
        ["shutdown", "/s", "/t", "30"] if WINDOWS else ["shutdown", "-h", "+1"]
    )
    await power(
        update,
        command,
        f"🔌 ПК вимкнеться через {delay}. Натисни «Скасувати», щоб відмінити",
    )
  elif text == BTN_RESTART:
    command = (
        ["shutdown", "/r", "/t", "30"] if WINDOWS else ["shutdown", "-r", "+1"]
    )
    await power(
        update,
        command,
        f"🔄 ПК перезавантажиться через {delay}. Натисни «Скасувати», щоб"
        " відмінити",
    )
  elif text == BTN_CANCEL:
    command = ["shutdown", "/a"] if WINDOWS else ["shutdown", "-c"]
    await power(update, command, "✅ Скасовано")
  elif text == BTN_WINDOWS:
    if not WINDOWS:
      await update.message.reply_text("Керування вікнами працює тільки у Windows")
      return
    view_text, markup = windows_view()
    await update.message.reply_text(view_text, reply_markup=markup)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  """Натискання на inline-кнопки зі списку вікон."""
  if not await allowed(update):
    return
  query = update.callback_query
  if not WINDOWS:
    await query.answer("Тільки для Windows", show_alert=True)
    return

  if query.data.startswith("close:"):
    hwnd = int(query.data.split(":")[1])
    if hwnd in {
        h for h, _ in list_windows()
    }:  # закриваємо лише реальні вікна зі списку
      close_window(hwnd)
    await asyncio.sleep(0.7)
  elif query.data == "closeall":
    for hwnd, _ in list_windows():
      close_window(hwnd)
    await asyncio.sleep(0.7)

  await query.answer()
  view_text, markup = windows_view()
  try:
    await query.edit_message_text(view_text, reply_markup=markup)
  except BadRequest:
    pass  # список не змінився

async def on_startup(app: Application) -> None:
  """Повідомлення власнику, що ПК увімкнувся (бот запустився)."""
  if OWNER_ID == 0:
    return
  text = f"🟢 ПК увімкнено\n🕒 {datetime.now():%d.%m.%Y %H:%M:%S}"
  for _ in range(10):  # інтернет може з'явитись не одразу після старту ПК
    try:
      await app.bot.send_message(OWNER_ID, text, reply_markup=MENU)
      return
    except Exception:
      await asyncio.sleep(5)

def main() -> None:
  if not TOKEN:
    raise SystemExit("Впиши BOT_TOKEN у файл .env")
  app = Application.builder().token(TOKEN).build()
  app.add_handler(CommandHandler("start", start))
  app.add_handler(CallbackQueryHandler(on_button))
  app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_menu))
  app = Application.builder().token(TOKEN).post_init(on_startup).build()
  # drop_pending_updates: старі команди не спрацюють після ввімкнення ПК
  # bootstrap_retries: чекати, поки з'явиться інтернет
  app.run_polling(drop_pending_updates=True, bootstrap_retries=-1)


if __name__ == "__main__":
  main()
