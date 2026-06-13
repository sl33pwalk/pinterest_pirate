# Pinterest Parser — Инструкция по установке и запуску

## Требования

- Python 3.11+
- Интернет-соединение

---

## Установка (один раз)

### Windows

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### Arch Linux / любой Linux

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
# Возможно понадобятся системные зависимости:
playwright install-deps chromium
```

---

## Запуск

### Windows

```bat
venv\Scripts\activate
python gui.py
```

### Linux

```bash
source venv/bin/activate
python gui.py
```

---

## Первый запуск: вход в Pinterest

1. Запусти приложение
2. Нажми кнопку **"Войти / обновить сессию"**
3. В открывшемся окне браузера войди в Pinterest (через Google или любым способом)
4. После входа окно закроется автоматически, сессия сохранится в `session.json`
5. Теперь можно парсить!

> Сессия хранится локально в файле `session.json` и действует несколько недель.
> Если парсинг перестал работать — обнови сессию через ту же кнопку.

---

## Структура файлов

```
pinterest_parser/
├── gui.py              ← запускать это
├── parser.py           ← логика парсинга
├── database.py         ← SQLite база дедупликации
├── requirements.txt
├── session.json        ← создаётся после входа (не удалять!)
├── history.db          ← база данных скачанных картинок
└── downloads/
    ├── 20240615_143022_search_милые_котики/
    │   ├── 0001_a3f8b1c2.jpg
    │   └── ...
    └── 20240615_150011_pin_12345678/
        └── ...
```

---

## Как использовать

### Режим поиска

- Открой вкладку "По запросу"
- Введи запрос на любом языке: `милые котики`, `sunset beach`, `minimalist interior`
- Нажми "Запустить"

### Режим пина

- Открой вкладку "По ссылке на пин"
- Вставь URL вида `https://www.pinterest.com/pin/123456789/`
- Нажми "Запустить" — скачается это изображение + похожие

### Дедупликация

- Уже скачанные картинки (по URL и содержимому) пропускаются автоматически
- Чтобы сбросить историю — удали `history.db`

---

## Советы

- Если сайт грузится медленно — снять галочку "Скрытый браузер" чтобы видеть что происходит
- Количество можно ставить от 10 до 1000
- Папка `downloads/` открывается кнопкой "Открыть папку"
