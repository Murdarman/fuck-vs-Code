from flask import Flask, request
import json
import telebot
import logging
from datetime import datetime, timedelta
import time
import re
import threading
import requests
from config import TELEGRAM_TOKEN, CHANNEL_ID, DA_MIN_AMOUNT, ADMIN_USERNAMES, INVITE_LINK_EXPIRATION, DA_ACCESS_TOKEN
from bot import DB_FILE, TARIFFS, register_bot_handlers

logging.basicConfig(
    filename="webhook.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

bot = telebot.TeleBot(TELEGRAM_TOKEN)
register_bot_handlers(bot)
app = Flask(__name__)

# Automatically set webhook if not in polling mode
import os
if os.getenv('USE_POLLING', '0') != '1':
    # Автоматически устанавливаем webhook при запуске на хостинге
    domain = os.getenv('WEBHOOK_DOMAIN')
    if domain:
        bot.remove_webhook()
        bot.set_webhook(url=f"{domain}/telegram_webhook")
        logging.info(f"Webhook установлен: {domain}/telegram_webhook")

# Тестовый корневой маршрут
@app.route("/")
def index():
    return "Bot is running!"

# --- DonationAlerts webhook route ---
from flask import abort
from config import DA_WEBHOOK_SECRET

@app.route(f'/webhook/{DA_WEBHOOK_SECRET}', methods=['POST'])
def da_webhook():
    if not request.is_json:
        logging.warning("DA webhook: получен запрос без JSON")
        abort(400)
    data = request.get_json()
    # Здесь можно вызывать process_donations или отдельную функцию обработки одного доната
    logging.info(f"DA webhook: получены данные: {data}")
    # Для простоты вызовем process_donations, чтобы обновить базу с донатами
    process_donations()
    return '', 200

# --- Polling vs Webhook mode selection ---
import os
import threading

USE_POLLING = os.getenv('USE_POLLING', '0') == '1'

if USE_POLLING:
    def polling_thread():
        bot.polling(none_stop=True)
    threading.Thread(target=polling_thread, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)

def load_payments():
    try:
        with open(DB_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.error(f"Ошибка загрузки платежей: {e}")
        return {}

def save_payments(data):
    try:
        with open(DB_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.error(f"Ошибка сохранения платежей: {e}")


@app.route('/telegram_webhook', methods=['POST'])
def telegram_webhook():
    json_str = request.get_data().decode('utf-8')
    update = telebot.types.Update.de_json(json_str)
    bot.process_new_updates([update])
    return '', 200


# --- DonationAlerts API polling logic ---

def fetch_donations():
    """Получить список донатов через DonationAlerts API."""
    url = "https://www.donationalerts.com/api/v1/alerts/donations"
    headers = {
        "Authorization": f"Bearer {DA_ACCESS_TOKEN}"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logging.error(f"Ошибка при получении донатов через API: {e}")
        return None

def process_donations():
    """Обработка новых донатов."""
    try:
        payments = load_payments()
        # Получаем все донаты через API
        data = fetch_donations()
        if not data or 'data' not in data:
            logging.warning("Нет данных о донатах из API")
            return
        donations = data['data']
        for donation in donations:
            comment = donation.get('comment', '')
            amount = float(donation.get('amount', 0))
            if amount < DA_MIN_AMOUNT:
                continue
            match = re.search(r'@(\w+)', comment)
            if not match:
                continue
            username = match.group(1).lower()
            # Найти ожидающий платеж для этого username
            label_key = None
            payment = None
            for label, pay in payments.items():
                if pay.get('username', '').lower() == username and pay.get('status') == 'waiting':
                    payment = pay
                    label_key = label
                    break
            if not payment:
                continue
            tariff_key = payment['tariff']
            if tariff_key not in TARIFFS:
                logging.error(f"❗ Неизвестный тариф: {tariff_key}")
                continue
            # Проверка: если уже есть paid_at, значит уже обработан
            if payment.get('status') == 'paid':
                continue
            now = datetime.now()
            payment['status'] = 'paid'
            payment['paid_at'] = now.isoformat()
            tariff_days = TARIFFS[tariff_key]['days']
            payment['expires_at'] = (now + timedelta(days=tariff_days)).isoformat()
            save_payments(payments)
            try:
                expire_date = int(time.time()) + INVITE_LINK_EXPIRATION
                invite_link = bot.create_chat_invite_link(CHANNEL_ID, member_limit=1, expire_date=expire_date)
                bot.send_message(payment['user_id'], f"Ваша ссылка для вступления в канал: {invite_link.invite_link}")
                logging.info(f"✅ Отправлена инвайт-ссылка пользователю {payment['user_id']}")
            except Exception as e:
                logging.warning(f"⚠️ Ошибка при создании или отправке инвайт-ссылки: {e}")
            admin_msg = f"💰 Новый платёж от @{username} на сумму {amount} ₽"
            for admin_username in ADMIN_USERNAMES:
                admin_user_id = None
                for pay in payments.values():
                    if pay.get('username', '').lower() == admin_username.lower():
                        admin_user_id = pay.get('user_id')
                        break
                if admin_user_id:
                    try:
                        bot.send_message(admin_user_id, admin_msg)
                    except Exception as e:
                        logging.warning(f"⚠️ Не удалось отправить сообщение админу {admin_username}: {e}")
                else:
                    logging.warning(f"⚠️ Не найден user_id для админа @{admin_username}")
    except Exception as e:
        logging.error(f"Ошибка в process_donations: {e}")
