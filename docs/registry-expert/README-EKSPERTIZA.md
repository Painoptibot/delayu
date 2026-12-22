# Проверочный экземпляр ПО «ДелаЮ» для экспертизы реестра Минцифры

**Правообладатель:** Худяева Ирина Сергеевна  
**Версия:** 1.0  
**Форма поставки:** набор исходных текстов + Docker Compose  
**ТСЗАП / лицензионные ключи:** не применяются  

Документ соответствует п. 11 «а» и 11 «д» Правил (ПП РФ от 16.11.2015 № 1236)  
и п. 2.1.2.3 методических рекомендаций ФГИС «Реестры».

---

## 1. Быстрый запуск (рекомендуется)

Требуется: Docker Engine 24+ и Docker Compose v2, порт **8000** свободен.

```bash
# из корня распакованного комплекта
docker compose -f deploy/expert/docker-compose.yml up --build -d
```

Дождитесь окончания сборки (первый запуск 5–15 минут). Затем откройте:

**http://127.0.0.1:8000/auth/login/**

| Роль | Логин | Пароль |
|------|--------|--------|
| Специалист АИС УЖВ | `uzhv_spec` | `uzhv_spec` |
| Администратор УЖВ | `uzhv_admin` | `uzhv_admin` |

Остановка:

```bash
docker compose -f deploy/expert/docker-compose.yml down
```

Полное удаление с БД:

```bash
docker compose -f deploy/expert/docker-compose.yml down -v
```

---

## 2. Ручная установка (без Docker)

См. подробную инструкцию: `docs/word/01-delayu-instrukciya-ustanovka-ekspertiza.docx`  
Кратко: Python 3.12+, PostgreSQL 14+, `.env` из `deploy/expert/.env.expert.example`,  
`pip install -r requirements.txt`, `migrate`, `collectstatic`, `seed_registry_demo`, Gunicorn.

---

## 3. Документация комплекта (п. 11 «д»)

| Файл | Содержание |
|------|------------|
| `docs/word/01-delayu-instrukciya-ustanovka-ekspertiza.docx` | Установка экземпляра |
| `docs/word/02-delayu-funkcionalnye-harakteristiki.docx` | Функциональные характеристики |
| `docs/word/03-delayu-zhiznennyy-cikl-podderzhka.docx` | Жизненный цикл и поддержка |
| `docs/word/04-delayu-ekspluataciya-ekzemplyara.docx` | Эксплуатация экземпляра |

Дополнительно на сайте правообладателя: https://delau.tech/docs/registry/

---

## 4. Подтверждение отсутствия ТСЗАП

Экземпляр запускается без активации, серийных номеров, аппаратных ключей,  
обфускации исходного кода и онлайн-проверки лицензии.  
Поле «Активация, выпуск, распространение, управление лицензионными ключами  
программного обеспечения не осуществляется» — применимо.

---

## 5. Контакты

- Правообладатель: Худяева Ирина Сергеевна  
- E-mail технической поддержки: support@delau.tech  
- Сайт: https://delau.tech  
