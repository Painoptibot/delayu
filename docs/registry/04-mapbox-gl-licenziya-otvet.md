# Ответ на уточняющий вопрос экспертизы (реестр ПО Минцифры)

**Вопрос:** Компонент `mapbox-gl` распространяется под проприетарной (закрытой) лицензией. Необходимо предоставить текст лицензии и разъяснение, как осуществляется плата за использование.

**ПО:** ПК «ДелаЮ»  
**Компонент:** `mapbox-gl` версии **3.8.0** (зависимость UI-темы Materialize в каталоге `src/`)  
**Дата подготовки ответа:** 14.09.2026

---

## 1. Краткий вывод для экспертизы

1. Текст лицензии `mapbox-gl` v2+ (в т.ч. v3.8.0) — **проприетарный**, условия Mapbox TOS / Product Terms (см. раздел 2).
2. Плата за использование (если компонент **реально инициализируется** в runtime) — по модели **Map Loads** через аккаунт Mapbox и access token; до порога бесплатного тарифа плата не взимается, сверх порога — по прайсу Mapbox (см. раздел 3).
3. В **промышленной поставке и функционировании ПК «ДелаЮ»** компонент `mapbox-gl` **не используется**: картографические функции продукта реализованы через **Яндекс.Карты** (`YANDEX_MAPS_API_KEY`). В исходных текстах приложения `delayu` обращений к `mapbox` / `mapboxgl` **нет**. Пакет присутствует в манифесте UI-темы как артефакт шаблона и отражён в перечне библиотек для полноты аудита; **платы Mapbox за эксплуатацию ПК «ДелаЮ» не возникает**, пока компонент не активирован.
4. При необходимости по итогам экспертизы правообладатель готов **исключить** `mapbox-gl` из промышленного комплекта поставки (удаление из `src/package.json` / vendor-артефактов темы), чтобы снять вопрос о проприетарном компоненте.

---

## 2. Текст лицензии Mapbox GL JS (v2.0+, применимо к v3.8.0)

Источник: официальный файл `LICENSE.txt` репозитория Mapbox GL JS  
(например: https://github.com/mapbox/mapbox-gl-js/blob/v3.8.0/LICENSE.txt)

```
mapbox-gl-js v2.0

Mapbox Web SDK

Copyright © 2021 - 2023 Mapbox, Inc. All rights reserved.

The software and files in this repository (collectively, "Software") are
licensed under the Mapbox TOS for use only with the relevant Mapbox product(s)
listed at www.mapbox.com/pricing. This license allows developers with a
current active Mapbox account to use and modify the authorized portions of the
Software as needed for use only with the relevant Mapbox product(s) through
their Mapbox account in accordance with the Mapbox TOS. This license
terminates automatically if a developer no longer has a Mapbox account in good
standing or breaches the Mapbox TOS. For the license terms, please see the
Mapbox TOS at https://www.mapbox.com/legal/tos/ which incorporates the Mapbox
Product Terms at www.mapbox.com/legal/service-terms. If this Software is a
SDK, modifications that change or interfere with marked portions of the code
related to billing, accounting, or data collection are not authorized and the
SDK sends limited de-identified location and usage data which is used in
accordance with the Mapbox TOS. [Updated 2023-01]
```

**Смысл условий (кратко, по тексту лицензии и TOS Mapbox):**

- использование разрешено только при **действующем аккаунте Mapbox** и в соответствии с **Mapbox Terms of Service** и **Product Terms**;
- лицензия **автоматически прекращается**, если аккаунт не в статусе good standing или нарушены TOS;
- запрещены модификации частей SDK, связанных с биллингом / учётом / сбором данных;
- SDK может передавать обезличенные сведения об использовании в соответствии с TOS;
- полные условия: https://www.mapbox.com/legal/tos/ и https://www.mapbox.com/legal/service-terms  
- прайс продуктов: https://www.mapbox.com/pricing  

**Примечание:** версии mapbox-gl-js **v1.13 и ранее** распространялись под **BSD-3-Clause**; начиная с **v2.0** (декабрь 2020) действует указанная проприетарная модель. В перечне библиотек ПК «ДелаЮ» указана версия **3.8.0** (проприетарные условия).

В составе дистрибутива также приведены выдержки BSD/MIT на включённые фрагменты чужого кода (mapbox-gl-js v1.13, d3-*, glfx.js и др.) — они не отменяют проприетарных условий основного SDK v2+/v3.

К ответу целесообразно приложить файл `LICENSE.txt` версии 3.8.0 как отдельное приложение.

---

## 3. Как осуществляется плата за использование

Официальная модель биллинга Mapbox GL JS (Web):

| Параметр | Содержание |
|----------|------------|
| Условие легального использования | Регистрация в Mapbox, действующий **access token**, согласие с TOS |
| Единица учёта | **Map Load** — инициализация объекта `Map` (загрузка карты на странице / в веб-приложении) |
| Что входит в Map Load | Неограниченные (в рамках сессии карты) запросы Vector Tiles / Raster Tiles по условиям продукта |
| Бесплатный порог | Mapbox публикует **free tier** для большинства продуктов; объём бесплатных Map Loads и тарифы сверх порога — на https://www.mapbox.com/pricing (раздел Mapbox GL JS / Map Loads for Web). Конкретные USD-ставки меняются вендором; актуальные цифры фиксируются по прайсу на дату заключения договора с Mapbox |
| Оплата сверх порога | Pay-as-you-go: списание с аккаунта Mapbox (банковская карта / счёт) по объёму Map Loads; при росте объёма действуют volume discounts |
| Альтернатива | Модель **Map Seats** / enterprise / Commercial Application License — по отдельному соглашению с Mapbox (для отдельных B2B/навигационных/аналитических сценариев) |
| Когда плата **не** возникает | Если SDK **не инициализируется** (нет вызова карты Mapbox, нет access token, компонент не входит в runtime-поставку) |

**Важно:** по условиям Mapbox с v2 биллинг Map Load применяется к использованию библиотеки при инициализации карты **независимо от того, чьи тайлы** отображаются (в т.ч. сторонние источники), если используется именно Mapbox GL JS v2+.

---

## 4. Применение к ПК «ДелаЮ»

| Вопрос | Ответ |
|--------|--------|
| Где указан `mapbox-gl`? | В зависимостях UI-темы (`src/package.json`, версия 3.8.0) и vendor-артефактах темы; отражён в документе «Перечень библиотек и лицензий» |
| Используется ли в runtime продукта? | **Нет.** Модули карт ПК «ДелаЮ» (инвестплощадки, УЖВ, топливо и др.) работают через **Яндекс.Карты / HTTP Геокодер** при наличии `YANDEX_MAPS_API_KEY`. В коде `delayu` нет подключений `mapbox-gl` |
| Есть ли access token Mapbox в конфигурации продукта? | Не является обязательным параметром поставки; промышленная конфигурация ориентирована на Яндекс.Карты |
| Плата Mapbox при штатной эксплуатации | **Не осуществляется**, т.к. компонент не активируется |
| Плата при гипотетическом включении демо-страниц темы с Mapbox | Потребовались бы аккаунт Mapbox, token и оплата Map Loads по прайсу Mapbox (раздел 3) |

Таким образом, наличие `mapbox-gl` в манифесте темы **не означает** использование проприетарного картографического сервиса Mapbox в составе заявленного функционала ПК «ДелаЮ».

---

## 5. Предлагаемая формулировка для поля ответа в ЛК реестра (кратко)

> Компонент mapbox-gl версии 3.8.0 распространяется Mapbox, Inc. на условиях проприетарной лицензии Mapbox Web SDK (LICENSE.txt v2.0+): использование допускается только при действующем аккаунте Mapbox и в соответствии с Mapbox Terms of Service (https://www.mapbox.com/legal/tos/) и Product Terms (https://www.mapbox.com/legal/service-terms/). Текст лицензии прилагается.
>
> Плата (при фактическом использовании) взимается Mapbox по модели Map Loads: учёт инициализаций объекта карты, free tier и тарификация сверх порога — по публичному прайсу https://www.mapbox.com/pricing (раздел Mapbox GL JS / Map Loads for Web); возможны enterprise/seat-модели по договору с вендором.
>
> В ПК «ДелаЮ» mapbox-gl входит в состав UI-темы (Materialize) и указан в перечне для полноты аудита, однако **не используется** в промышленном runtime: картография продукта реализована средствами Яндекс.Карт. Плата Mapbox при штатной эксплуатации ПО не возникает. По запросу экспертизы компонент может быть исключён из комплекта промышленной поставки.

---

## 6. Приложения (рекомендуется приложить к ответу)

1. Файл `LICENSE.txt` mapbox-gl-js v3.8.0 (полный).
2. Выдержка из `docs/registry/02-perechen-bibliotek-licenzii.md` (строка mapbox-gl + примечание).
3. (По желанию) скрин/выписка из кода / конфигурации, подтверждающая использование Яндекс.Карт (`YANDEX_MAPS_API_KEY`, шаблоны карт).

Ссылки:

- LICENSE: https://github.com/mapbox/mapbox-gl-js/blob/v3.8.0/LICENSE.txt  
- TOS: https://www.mapbox.com/legal/tos/  
- Product Terms: https://www.mapbox.com/legal/service-terms  
- Pricing: https://www.mapbox.com/pricing  
