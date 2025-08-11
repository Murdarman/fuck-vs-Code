from flask import Flask, request, abort
import telebot
import json
import os
import re
import time
import logging
from datetime import datetime, timedelta
import threading
import config
from bot import register_bot_handlers

app = Flask(__name__)
bot = telebot.TeleBot(config.TELEGRAM_TOKEN)
register_bot_handlers(bot)
DB_FILE = 'payments.json'

logging.basicConfig(
    filename='donationalerts_webhook.log',
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s'
)

def load_payments():
    try:
        with open(DB_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def save_payments(data):
    with open(DB_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

def verify_secret(req):
    secret = req.headers.get('X-Webhook-Secret')
    return secret == config.DA_WEBHOOK_SECRET

@app.route(f'/webhook/{config.DA_WEBHOOK_SECRET}', methods=['POST'])
def donation_alert():
    if not verify_secret(request):
        logging.warning('❌ Некорректный секретный ключ в заголовке')
        abort(403)

    if not request.is_json:
        logging.warning('❌ Запрос не JSON')
        return "Bad Request", 400

    data = request.get_json()
    amount = float(data.get('amount', 0))
    comment = data.get('comment', '')

    if amount < config.DA_MIN_AMOUNT:
        logging.info(f"Игнорируем платёж меньше минимальной суммы: {amount}")
        return "Ignored", 200

    match = re.search(r'@(\w+)', comment)
    if not match:
        logging.warning("❌ В комментарии не найден @username")
        return "Ignored", 200

    username = match.group(1).lower()
    payments = load_payments()

    user_key = None
    payment = None
    for key, pay in payments.items():
        if pay.get('username', '').lstrip('@').lower() == username and pay.get('status') == 'waiting':
            user_key = key
            payment = pay
            break

    if not payment:
        logging.warning(f"❌ Пользователь @{username} не найден или уже оплачен")
        return "Ignored", 200

    tariff_key = payment.get('tariff')
    if tariff_key not in config.TARIFFS:
        logging.error(f"❌ Неизвестный тариф: {tariff_key}")
        return "Error", 400

    try:
        now = datetime.now()
        days = config.TARIFFS[tariff_key]['days']
        expires_at = now + timedelta(days=days)

        payment['status'] = 'paid'
        payment['paid_at'] = now.isoformat()
        payment['expires_at'] = expires_at.isoformat()

        save_payments(payments)

        expire_unix = int(time.time()) + config.INVITE_LINK_EXPIRATION
        invite_link = bot.create_chat_invite_link(
            chat_id=config.CHANNEL_ID,
            member_limit=1,
            expire_date=expire_unix
        )
        bot.send_message(payment['user_id'], f"Ваша одноразовая ссылка для вступления в канал: {invite_link.invite_link}")

        logging.info(f"✅ Подписка активирована для @{username} (user_id: {payment['user_id']})")

        admin_msg = f"💰 Новый платёж от @{username} на сумму {amount} ₽"
        for admin_username in config.ADMIN_USERNAMES:
            admin_user_id = None
            for pay in payments.values():
                if pay.get('username', '').lstrip('@').lower() == admin_username.lstrip('@').lower():
                    admin_user_id = pay.get('user_id')
                    break
            if admin_user_id:
                try:
                    bot.send_message(admin_user_id, admin_msg)
                except Exception as e:
                    logging.warning(f"⚠️ Не удалось отправить сообщение админу @{admin_username}: {e}")
            else:
                logging.warning(f"⚠️ Не найден user_id для админа @{admin_username}")

        return "OK", 200

    except Exception as e:
        logging.error(f"Ошибка обработки платежа: {e}")
        return "Error", 500

@app.route('/')
def index():
    return "Bot is running!"

def run_bot():
    bot.polling(none_stop=True)

if __name__ == '__main__':
    threading.Thread(target=run_bot).start()
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)