"""Telegram-бот для вимкнення власного ПК (Windows або Linux).

Встановлення:  setup.bat
Запуск:        run.bat
Токен та ID:   файл .env
"""
import os
import platform
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# .env шукаємо поруч із .exe (якщо зібрано) або поруч зі скриптом, щоб працював автозапуск
BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", encoding="utf-8-sig")

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID") or 0)  # дізнайся командою /id

WINDOWS = platform.system() == "Windows"


def is_owner(update: Update) -> bool:
    return update.effective_user is not None and update.effective_user.id == OWNER_ID


async def run(update: Update, command: list[str], success: str) -> None:
    """Виконує системну команду, тільки якщо пише власник."""
    if not is_owner(update):
        await update.message.reply_text("⛔ Доступ заборонено")
        return
    result = subprocess.run(
        command,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode == 0:
        await update.message.reply_text(success)
    else:
        await update.message.reply_text(f"❌ Помилка, код {result.returncode}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "/shutdown - вимкнути ПК\n"
        "/restart - перезавантажити\n"
        "/cancel - скасувати\n"
        "/id - мій Telegram ID"
    )


async def my_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Твій ID: {update.effective_user.id}")


async def shutdown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    command = ["shutdown", "/s", "/t", "30"] if WINDOWS else ["shutdown", "-h", "+1"]
    delay = "30 секунд" if WINDOWS else "1 хвилину"
    await run(update, command, f"🔌 ПК вимкнеться через {delay}. /cancel щоб скасувати")


async def restart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    command = ["shutdown", "/r", "/t", "30"] if WINDOWS else ["shutdown", "-r", "+1"]
    delay = "30 секунд" if WINDOWS else "1 хвилину"
    await run(update, command, f"🔄 ПК перезавантажиться через {delay}. /cancel щоб скасувати")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    command = ["shutdown", "/a"] if WINDOWS else ["shutdown", "-c"]
    await run(update, command, "✅ Скасовано")


def main() -> None:
    if not TOKEN:
        raise SystemExit("Впиши BOT_TOKEN у файл .env")
    app = Application.builder().token(TOKEN).build()
    handlers = {
        "start": start,
        "id": my_id,
        "shutdown": shutdown,
        "restart": restart,
        "cancel": cancel,
    }
    for name, handler in handlers.items():
        app.add_handler(CommandHandler(name, handler))

    # drop_pending_updates: старі команди не спрацюють після ввімкнення ПК
    # bootstrap_retries: чекати, поки з'явиться інтернет
    app.run_polling(drop_pending_updates=True, bootstrap_retries=-1)


if __name__ == "__main__":
    main()