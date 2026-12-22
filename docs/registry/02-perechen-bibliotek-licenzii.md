# Перечень библиотек и компонентов  
## ПК «ДелаЮ» — разработка и функционирование (с типами лицензий)

**Продукт:** «ДелаЮ» (Дела.ЮГИт)  
**Дата фиксации версий:** 07.09.2026  
**Способ фиксации Python-зависимостей:** `pip freeze` + `pip-licenses` в окружении продукта  
**Исходные файлы манифестов:** `requirements.txt`, `requirements-dev.txt`, `src/package.json`

### 1. Принципы учёта

1. В перечень включены компоненты **runtime** (функционирование) и **сборки UI** (разработка фронтенда).  
2. Инструменты только для тестов/линтинга отмечены как **dev** (не обязательны в промышленном контуре заказчика).  
3. Системное ПО эксплуатации (ОС, СУБД, веб-сервер, контейнеры) вынесено в отдельный раздел — оно не является исходным кодом продукта, но используется при функционировании.  
4. **Блок ИИ** — отдельный раздел (п. 5).

---

## 2. Серверная часть (Python) — прямые зависимости продукта

| Компонент | Версия (зафиксировано) | Назначение | Лицензия | Runtime / Dev |
|-----------|------------------------|------------|----------|---------------|
| Django | 5.2.17 | Веб-фреймворк приложения | BSD-3-Clause | Runtime |
| psycopg / psycopg-binary | 3.3.4 | Драйвер PostgreSQL | LGPL-3.0-only | Runtime |
| python-dotenv | 1.2.2 | Конфигурация из `.env` | BSD-3-Clause | Runtime |
| whitenoise | 6.12.0 | Раздача статики | MIT | Runtime |
| gunicorn | 26.0.0 | WSGI-сервер | MIT | Runtime |
| Markdown | 3.10.3 | Разметка текстов | BSD-3-Clause | Runtime |
| openpyxl | 3.1.5 | Excel | MIT | Runtime |
| python-docx | 1.2.0 | Документы Word | MIT | Runtime |
| reportlab | 5.0.0 | PDF | BSD | Runtime |
| pypdf | 6.15.0 | PDF | BSD-3-Clause | Runtime |
| pillow | 12.3.0 | Изображения | MIT-CMU (HPND-подобная) | Runtime |
| pywebpush | 2.3.0 | Web Push | MPL-2.0 | Runtime |
| PyOTP | 2.10.0 | OTP / 2FA | MIT | Runtime |
| httpx | 0.28.1 | HTTP-клиент интеграций | BSD | Runtime |

Манифест: `requirements.txt` (диапазоны версий). Точные версии — по `pip freeze` на дату документа.

---

## 3. Транзитивные зависимости Python (полный список окружения)

Ниже — **полный перечень пакетов**, установленных в рабочем окружении на дату фиксации (включая транзитивные). Лицензии получены утилитой `pip-licenses`.

| Name | Version | License | URL |
|------|---------|---------|-----|
| Django | 5.2.17 | BSD-3-Clause | https://www.djangoproject.com/ |
| Markdown | 3.10.3 | BSD-3-Clause | https://Python-Markdown.github.io/ |
| PyOTP | 2.10.0 | MIT | https://github.com/pyauth/pyotp |
| Pygments | 2.20.0 | BSD-2-Clause | https://pygments.org |
| aiohappyeyeballs | 2.7.1 | PSF | https://github.com/aio-libs/aiohappyeyeballs |
| aiohttp | 3.14.3 | Apache-2.0 AND MIT | https://github.com/aio-libs/aiohttp |
| aiosignal | 1.4.0 | Apache-2.0 | https://github.com/aio-libs/aiosignal |
| anyio | 4.14.2 | MIT | https://anyio.readthedocs.io/ |
| asgiref | 3.12.1 | BSD | https://github.com/django/asgiref/ |
| attrs | 26.1.0 | MIT | https://www.attrs.org/ |
| certifi | 2026.7.22 | MPL-2.0 | https://github.com/certifi/python-certifi |
| cffi | 2.1.1 | MIT-0 | https://cffi.readthedocs.io/ |
| charset-normalizer | 3.4.9 | MIT | https://github.com/jawah/charset_normalizer |
| colorama | 0.4.6 | BSD | https://github.com/tartley/colorama |
| cryptography | 50.0.0 | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography |
| et_xmlfile | 2.0.0 | MIT | https://foss.heptapod.net/openpyxl/et_xmlfile |
| frozenlist | 1.8.0 | Apache-2.0 | https://github.com/aio-libs/frozenlist |
| gunicorn | 26.0.0 | MIT | https://gunicorn.org |
| h11 | 0.16.0 | MIT | https://github.com/python-hyper/h11 |
| http_ece | 1.2.1 | MIT | https://github.com/martinthomson/encrypted-content-encoding |
| httpcore | 1.0.9 | BSD-3-Clause | https://www.encode.io/httpcore/ |
| httpx | 0.28.1 | BSD | https://github.com/encode/httpx |
| idna | 3.18 | BSD-3-Clause | https://github.com/kjd/idna |
| iniconfig | 2.3.0 | MIT | https://github.com/pytest-dev/iniconfig |
| lxml | 6.1.1 | BSD-3-Clause | https://lxml.de/ |
| multidict | 6.7.1 | Apache-2.0 | https://github.com/aio-libs/multidict |
| openpyxl | 3.1.5 | MIT | https://openpyxl.readthedocs.io |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |
| pillow | 12.3.0 | MIT-CMU | https://python-pillow.github.io |
| pluggy | 1.6.0 | MIT | https://github.com/pytest-dev/pluggy |
| propcache | 0.5.2 | Apache-2.0 | https://github.com/aio-libs/propcache |
| psycopg | 3.3.4 | LGPL-3.0-only | https://psycopg.org/ |
| psycopg-binary | 3.3.4 | LGPL-3.0-only | https://psycopg.org/ |
| py-vapid | 1.9.4 | MPL-2.0 | https://github.com/mozilla-services/vapid |
| pycparser | 3.0 | BSD-3-Clause | https://github.com/eliben/pycparser |
| pypdf | 6.15.0 | BSD-3-Clause | https://github.com/py-pdf/pypdf |
| pytest | 9.1.1 | MIT | https://docs.pytest.org/ |
| pytest-django | 4.13.0 | BSD | https://github.com/pytest-dev/pytest-django |
| python-docx | 1.2.0 | MIT | https://github.com/python-openxml/python-docx |
| python-dotenv | 1.2.2 | BSD-3-Clause | https://github.com/theskumar/python-dotenv |
| pywebpush | 2.3.0 | MPL-2.0 | https://github.com/web-push-libs/pywebpush |
| reportlab | 5.0.0 | BSD | https://www.reportlab.com/ |
| requests | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| ruff | 0.16.1 | MIT | https://docs.astral.sh/ruff |
| sqlparse | 0.5.5 | BSD | https://github.com/andialbrecht/sqlparse |
| typing_extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions |
| tzdata | 2026.3 | Apache-2.0 | https://github.com/python/tzdata |
| urllib3 | 2.7.0 | MIT | https://github.com/urllib3/urllib3 |
| whitenoise | 6.12.0 | MIT | https://github.com/evansd/whitenoise |
| yarl | 1.24.5 | Apache-2.0 | https://github.com/aio-libs/yarl |

**Dev-only (не требуются для промышленной эксплуатации экземпляра заказчика):** `pytest`, `pytest-django`, `ruff`, `iniconfig`, `pluggy`, `Pygments` (как зависимость инструментов), `pip-licenses` / `prettytable` / `wcwidth` / `wheel` (утилиты сборки/аудита).

---

## 4. Клиентская часть (UI) — компоненты из `src/package.json`

Тема интерфейса основана на шаблоне **Materialize** (`package.json`: `"license": "Commercial"`) — коммерческая лицензия шаблона UI (ThemeForest / правообладатель темы).  

Ниже — **основные runtime-библиотеки UI** (неполный перечень транзитивных npm-пакетов; полный lockfile может быть приложен отдельно по запросу экспертизы). Типовые SPDX-лицензии указаны по общедоступным сведениям пакетов:

| Компонент | Версия | Назначение | Лицензия (типовая) |
|-----------|--------|------------|--------------------|
| Materialize (тема UI) | 3.0.0 | Каркас интерфейса | **Commercial** |
| bootstrap | 5.3.8 | CSS/JS UI | MIT |
| jquery | 3.7.1 | DOM | MIT |
| @fullcalendar/* | 6.1.19 | Календарь | MIT |
| apexcharts | 4.2.0 | Графики | MIT |
| chart.js | 4.4.9 | Графики | MIT |
| datatables.net-* | 2.x / 3.x / 4.x / 5.x | Таблицы | MIT |
| leaflet | 1.9.4 | Карты | BSD-2-Clause |
| mapbox-gl | 3.8.0 | Карты (при использовании) | лицензия Mapbox (proprietary terms) |
| quill | 2.0.3 | Редактор | BSD-3-Clause |
| sweetalert2 | 11.14.5 | Диалоги | MIT |
| sortablejs | 1.15.6 | Drag-and-drop | MIT |
| moment | 2.30.1 | Даты | MIT |
| pdfmake | 0.2.20 | PDF на клиенте | MIT |
| i18next | 24.1.2 | Локализация | MIT |
| animate.css / aos | 4.1.1 / 2.3.4 | Анимация | MIT / MIT |
| dropzone | 5.9.3 | Загрузка файлов | MIT |
| select2 | 4.0.13 | Списки | MIT |
| jstree | 3.3.17 | Деревья | MIT |
| jszip | 3.10.1 | Архивы | MIT / GPL dual (JSZip) |
| katex | 0.16.22 | Формулы | MIT |
| plyr | 3.7.8 | Медиа | MIT |
| swiper | 11.1.15 | Слайдер | MIT |
| @popperjs/core | 2.11.8 | Позиционирование | MIT |
| webpack / gulp / sass / babel / eslint / prettier (и др.) | см. package.json | **Сборка** UI | MIT / BSD и др. (dev) |

**Примечание:** `mapbox-gl` и сервисы Algolia (`@algolia/*` в манифесте темы) при промышленной поставке **не используются** в runtime ПК «ДелаЮ» (карты — Яндекс.Карты); факт наличия в манифесте темы отражён для полноты аудита. Подробный ответ по проприетарной лицензии и оплате Mapbox: [04-mapbox-gl-licenziya-otvet.md](./04-mapbox-gl-licenziya-otvet.md).

---

## 5. Блок ИИ (обязательный ответ экспертизы)

| Вопрос | Ответ |
|--------|--------|
| Входят ли в runtime сторонние SDK генеративных моделей (OpenAI, Anthropic, LangChain, PyTorch, Transformers и т.п.)? | **Нет.** В `requirements.txt` / установленном окружении на дату фиксации такие пакеты **отсутствуют**. |
| Предусмотрен ли в продукте функциональный каталог ИИ? | **Да.** По ТЗ платформы — модули **M47–M66** (ассистент, поиск, классификация, NER, OCR, суммаризация, RAG, транскрибация, политики и журнал запросов и др.). |
| Используются ли готовые нейросетевые веса / закрытые модели как встроенный компонент поставки? | **Не входят** в комплект исходных текстов и Docker-образа экспертизы как обязательный артефакт. Подключение внешних ИИ-сервисов — **опционально**, по отдельному решению заказчика и договору (в т.ч. с размещением в РФ). |
| Лицензии на «ИИ-библиотеки» в текущей поставке | **Не применимо** к runtime: отдельных AI/ML-библиотек в зависимостях нет. При появлении — перечень будет дополнен с указанием SPDX/договорной лицензии. |
| Политики и аудит ИИ | Модуль политик и журнала запросов (M66) — часть собственной разработки правообладателя. |

---

## 6. Системное ПО функционирования (не исходный код продукта)

| Компонент | Назначение | Лицензия |
|-----------|------------|----------|
| Python 3.12+ / 3.13 | Интерпретатор | PSF License |
| PostgreSQL 14+ / 16 | СУБД | PostgreSQL License |
| Nginx | Обратный прокси / статика (типовой контур) | BSD-2-Clause |
| Docker / Docker Compose | Упаковка экспертного и промышленного контура | Apache-2.0 (Engine) |
| ОС Astra Linux / Linux (по требованию заказчика) | Среда исполнения | по лицензии ОС |

---

## 7. Собственная разработка

Исходные тексты ПК «ДелаЮ» (приложение `delayu`, конфигурация `config`, шаблоны, отраслевые модули, скрипты развёртывания) — **исключительные права правообладателя**. Сторонние компоненты используются на условиях указанных открытых/коммерческих лицензий без передачи исключительных прав на ядро продукта третьим лицам.

---

## 8. Заявление

Правообладатель подтверждает, что перечень подготовлен по фактическим манифестам репозитория и установленного окружения на указанную дату. При обновлении зависимостей направляется актуальная редакция перечня.

**Приложения (по запросу):** `pip freeze`, выгрузка `pip-licenses`, `src/package.json` / lockfile.

---

*Служебная выгрузка сырых данных: `docs/_deps_licenses_raw.md` (пересобрать: `python -m piplicenses ...`).*
