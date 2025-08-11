import json
from datetime import datetime
import telebot
from config import TELEGRAM_TOKEN, CHANNEL_ID
from bot import DB_FILE

import logging
import threading
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logging.getLogger().addHandler(logging.StreamHandler())

bot = telebot.TeleBot(TELEGRAM_TOKEN)
file_lock = threading.Lock()

def load_payments():
    with file_lock:
        try:
            with open(DB_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

def save_payments(data):
    with file_lock:
        with open(DB_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

def parse_expiry_date(expires_at):
    try:
        return datetime.fromisoformat(expires_at)
    except ValueError:
        try:
            return datetime.fromtimestamp(float(expires_at))
        except Exception as e:
            logging.error(f"Ошибка парсинга даты '{expires_at}': {e}")
            return None

def check_and_cleanup():
    with file_lock:
        payments = load_payments()
        now = datetime.now()
        updated = False

        for label, payment in payments.items():
            if payment.get("status") != "paid":
                continue
            user_id = payment.get("user_id")
            expires_at = payment.get("expires_at")

            if not user_id or not expires_at:
                logging.warning(f"⚠️ Пропущена запись {label}: нет user_id или expires_at")
                continue

            expires = parse_expiry_date(expires_at)
            if not expires:
                continue

            if now > expires:
                try:
                    bot.ban_chat_member(CHANNEL_ID, user_id, until_date=int(now.timestamp()) + 60)
                    bot.unban_chat_member(CHANNEL_ID, user_id)
                    logging.info(f"❌ Подписка {label} (user_id: {user_id}) истекла — пользователь удалён")
                except Exception as e:
                    msg = str(e).lower()
                    if "not enough rights" in msg:
                        logging.error(f"⚠️ Нет прав для удаления {user_id}: {e}")
                    elif "user not found" in msg or "chat not found" in msg:
                        logging.info(f"ℹ️ Пользователь {user_id} уже не в канале")
                    else:
                        logging.warning(f"⚠️ Ошибка при удалении {user_id}: {e}")

                payment["status"] = "expired"
                updated = True

        if updated:
            save_payments(payments)

if __name__ == '__main__':
    logging.info("🔍 Запуск планировщика...")
    while True:
        check_and_cleanup()
        time.sleep(60)