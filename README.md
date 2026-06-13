# 📌 Pinterest Pirate

Парсер изображений Pinterest с GUI. Скачивает картинки по поисковому запросу или по ссылке на пин (+ похожие).

## Возможности

- 🔍 Поиск по запросу — скачивает первые N картинок по ключевому слову
- 📌 По ссылке на пин — скачивает это изображение + похожие
- 🗃 Дедупликация — не скачивает одно и то же дважды (по URL и содержимому файла)
- 📁 Папки с timestamp — каждый запрос в отдельной папке
- 🔄 Цепочка пинов — если страница перестаёт грузить новое, автоматически переходит на следующий пин

## Установка

### Linux (Arch, Ubuntu и др.)

```bash
git clone https://github.com/sl33pwalk/pinterest_pirate.git
cd pinterest_pirate
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
# Если не хватает системных зависимостей:
playwright install-deps chromium
```

### Windows

```bat
git clone https://github.com/sl33pwalk/pinterest_pirate.git
cd pinterest_pirate
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

## Запуск

### Linux

```bash
source venv/bin/activate
python gui.py
```

### Windows

```bat
venv\Scripts\activate
python gui.py
```

## Первый запуск: авторизация

Pinterest отдаёт больше картинок авторизованным пользователям. При первом запуске:

1. Нажми кнопку **"Войти / обновить сессию"**
2. В открывшемся браузере войди в Pinterest (через Google или email)
3. Браузер закроется автоматически, сессия сохранится в `session.json`

> Сессия действует несколько недель. Если парсер перестал находить картинки — обнови сессию той же кнопкой.

## Использование

**Режим поиска** — вкладка "По запросу":

- Введи запрос на любом языке: `милые котики`, `sunset beach`, `dark academia`
- Выбери количество (по умолчанию 300)
- Нажми "Запустить"

**Режим пина** — вкладка "По ссылке на пин":

- Вставь URL вида `https://www.pinterest.com/pin/123456789/`
- Скачается это изображение + похожие

## Структура файлов

pinterest*pirate/
├── gui.py ← запускать это
├── parser.py ← логика парсинга (Playwright)
├── database.py ← SQLite дедупликация
├── requirements.txt
├── .gitignore
├── session.json ← создаётся после входа (в git не попадает)
├── history.db ← база скачанных (в git не попадает)
└── downloads/ ← сюда сохраняются картинки (в git не попадает)
├── 20240615_143022_search*милые_котики/
└── 20240615_150011_pin_12345678/

## Зависимости

- Python 3.11+
- [Playwright](https://playwright.dev/python/) — браузерная автоматизация
- [httpx](https://www.python-httpx.org/) — скачивание файлов
- SQLite — встроен в Python, ничего устанавливать не нужно
