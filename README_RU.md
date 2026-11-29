# WATCHER AI: сервер + агент

Бот живёт на сервере 24/7, а на ноутбуке работает маленький агент. Поэтому бот пишет даже когда ноутбук выключен или разряжен.

## Что куда копировать
Открой эту папку и скопируй её СОДЕРЖИМОЕ в папку проекта WATCHER-AI (на согласие «заменить файлы» отвечай «Да»):

    main.py, requirements.txt, .gitignore  -> заменят старые
    watcher/remote.py                      -> новый
    watcher/alert.py                       -> заменит старый
    watcher/quiet.py, watcher/siren.mp3    -> те же, что уже есть
    agent/                                 -> новая папка целиком

Свои файлы (.env, watcher/config.py, brain.py, summary.py и остальные) НЕ трогай.
Можно удалить как ненужные: watcher/monitors.py и watcher/guard.py.

## Ключ связи
Один раз придумай секретный ключ:

    py -c "import secrets;print(secrets.token_hex(24))"

Впиши его как AGENT_KEY и в корневой .env, и в agent/.env. В корневой .env добавь ещё AGENT_PORT=8787.

## agent/.env  (создай из agent/.env.example)
    SERVER_URL=http://127.0.0.1:8787     (для пробы на этом же ноутбуке)
    AGENT_KEY=тот же ключ
    BOT_TOKEN=тот же токен бота
    CHAT_ID=твой chat id
    NTFY_TOPIC=твоя секретная тема

## Шаг 1. Проба на одном ноутбуке (без сервера)
Два окна терминала:
  Окно 1:  cd WATCHER-AI                 затем   py -m pip install -r requirements.txt   и   py main.py
  Окно 2:  cd WATCHER-AI/agent           затем   py -m pip install -r requirements.txt   и   py agent.py
Напиши боту «статус»: должно быть «Ноутбук: онлайн». Проверь «скрин», «ушёл».

## Шаг 2. Перенос на сервер (Oracle или любой VPS)
1. Останови бота в окне 1 (Ctrl+C). Одновременно запускать нельзя: будет конфликт токена.
2. Залей проект на приватный GitHub:  git add . ; git commit -m "cloud" ; git push
   (файлы .env в GitHub не попадут, их закрывает .gitignore)
3. На сервере по SSH:
       sudo apt update && sudo apt install -y python3-venv git
       git clone https://github.com/ТВОЁ_ИМЯ/watcher-ai.git
       cd watcher-ai
       python3 -m venv venv
       venv/bin/pip install -r requirements.txt
       nano .env        (скопируй сюда содержимое корневого .env с ноутбука, плюс AGENT_KEY и AGENT_PORT=8787)
4. Открой порт 8787:
   - Oracle Cloud: сеть (VCN) -> Security List -> Add Ingress Rule: источник 0.0.0.0/0, TCP, порт 8787
   - на самой машине:
         sudo iptables -I INPUT -p tcp --dport 8787 -j ACCEPT
         sudo apt install -y iptables-persistent
         sudo netfilter-persistent save
5. Служба (sudo nano /etc/systemd/system/watcher.service):

       [Unit]
       Description=WATCHER AI
       After=network-online.target

       [Service]
       User=ubuntu
       WorkingDirectory=/home/ubuntu/watcher-ai
       ExecStart=/home/ubuntu/watcher-ai/venv/bin/python main.py
       Restart=always
       RestartSec=5

       [Install]
       WantedBy=multi-user.target

       sudo systemctl daemon-reload
       sudo systemctl enable --now watcher
       journalctl -u watcher -f        (логи)

6. В agent/.env на ноутбуке поменяй SERVER_URL на  http://IP_СЕРВЕРА:8787  и перезапусти агента.

## Шаг 3. Автозапуск агента на ноутбуке
Win+R -> shell:startup -> положи туда ярлык на agent/start_agent.bat.

## Обновление
Ноутбук:  git add . ; git commit -m "update" ; git push
Сервер:   cd ~/watcher-ai && git pull && sudo systemctl restart watcher
(агент обновляется копированием файла agent.py и перезапуском)

## Если не работает
- Логи сервера: journalctl -u watcher -f     Логи агента: agent/agent.log
- «подпись ответа неверна» в agent.log: AGENT_KEY в двух .env разный.
- «нет связи с сервером»: проверь SERVER_URL, открыт ли порт 8787, запущена ли служба.
- Команды вроде /battery, /screenshot, /shutdown, /away теперь идут через агента. Если ноутбук оффлайн, бот так и ответит.
