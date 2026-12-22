"""Динамическое меню платформы по включённым модулям и правам."""

from __future__ import annotations

from delayu.models import Organization, Role, Subsystem, SubsystemMembership

MENU_SECTIONS = [
    {
        "header": "Главная",
        "items": [
            {"url_name": "platform-home", "codes": [], "icon": "ri-home-smile-line", "label": "Главная"},
        ],
    },
    {
        "header": "Ежедневная работа",
        "items": [
            {"url_name": "platform-cabinet", "codes": ["M07"], "icon": "ri-user-line", "label": "Личный кабинет"},
            {"url_name": "platform-today", "codes": ["M08"], "icon": "ri-calendar-check-line", "label": "Мне на сегодня"},
            {"url_name": "platform-calendar", "codes": ["M09"], "icon": "ri-calendar-line", "label": "Календарь"},
            {"url_name": "platform-kanban", "codes": ["M10"], "icon": "ri-kanban-view", "label": "Канбан"},
            {"url_name": "platform-gantt", "codes": ["M11"], "icon": "ri-bar-chart-horizontal-line", "label": "Гант"},
            {"url_name": "platform-mind-maps", "codes": ["M11"], "icon": "ri-node-tree", "label": "Карта задач"},
            {"url_name": "platform-favorites", "codes": ["M13"], "icon": "ri-star-line", "label": "Избранное"},
            {"url_name": "platform-cases", "codes": ["M22"], "icon": "ri-folder-line", "label": "Реестр дел"},
            {"url_name": "platform-inbox", "codes": ["M24"], "icon": "ri-mail-line", "label": "Корреспонденция"},
            {"url_name": "platform-notifications", "codes": ["M12"], "icon": "ri-notification-3-line", "label": "Уведомления"},
            {"url_name": "platform-activity", "codes": ["M14"], "icon": "ri-pulse-line", "label": "Лента активности"},
            {"url_name": "platform-help-center", "codes": [], "icon": "ri-question-line", "label": "Центр помощи"},
            {"url_name": "platform-system-updates", "codes": [], "icon": "ri-road-map-line", "label": "Обновления и роадмап"},
            {"url_name": "platform-onboarding-checklist", "codes": [], "icon": "ri-guide-line", "label": "Первые шаги"},
        ],
    },
    {
        "header": "Документы",
        "items": [
            {"url_name": "platform-documents", "codes": ["M05"], "icon": "ri-file-line", "label": "Документы"},
            {"url_name": "platform-inbox", "url_query": "?folder=sent", "codes": ["M25"], "icon": "ri-send-plane-line", "label": "Исходящие"},
            {"url_name": "platform-journal", "codes": ["M26"], "icon": "ri-book-2-line", "label": "Журнал регистрации"},
            {"url_name": "platform-print-templates", "codes": ["M29"], "icon": "ri-printer-line", "label": "Печатные формы"},
            {"url_name": "platform-signatures", "codes": ["M30"], "icon": "ri-quill-pen-line", "label": "Электронная подпись"},
            {"url_name": "platform-scan-batch", "codes": ["M32"], "icon": "ri-scanner-line", "label": "Сканирование"},
            {"url_name": "platform-goskey", "codes": ["M31"], "icon": "ri-government-line", "label": "Госключ"},
        ],
    },
    {
        "header": "Данные",
        "items": [
            {"url_name": "platform-registries", "codes": ["M23"], "icon": "ri-database-2-line", "label": "Реестры"},
            {"url_name": "platform-ai-search", "codes": ["M48"], "icon": "ri-search-line", "label": "Семантический поиск"},
        ],
    },
    {
        "header": "НСИ и операции",
        "items": [
            {"url_name": "platform-ops", "codes": ["M73"], "icon": "ri-dashboard-line", "label": "Обзор"},
            {"url_name": "platform-nsi", "codes": ["M73"], "icon": "ri-list-check", "label": "НСИ"},
            {"url_name": "platform-form-schemas", "codes": ["M74"], "icon": "ri-layout-4-line", "label": "Конструктор форм"},
            {"url_name": "platform-bulk-ops", "codes": ["M75"], "icon": "ri-stack-line", "label": "Массовые операции"},
            {"url_name": "platform-exports", "codes": ["M76"], "icon": "ri-file-download-line", "label": "Выгрузки"},
            {"url_name": "platform-directives", "codes": ["M77"], "icon": "ri-task-line", "label": "Поручения"},
        ],
    },
    {
        "header": "Процессы",
        "items": [
            {"url_name": "platform-bpm-approvals", "codes": ["M34"], "icon": "ri-checkbox-circle-line", "label": "Согласования"},
            {"url_name": "platform-bpm", "codes": ["M33"], "icon": "ri-git-branch-line", "label": "Процессы"},
            {"url_name": "platform-bpm-templates", "codes": ["M33"], "icon": "ri-flow-chart", "label": "Конструктор BPM"},
            {"url_name": "platform-bpm-sla-monitor", "codes": ["M35"], "icon": "ri-timer-flash-line", "label": "SLA"},
            {"url_name": "platform-bpm-regulations", "codes": ["M36"], "icon": "ri-calendar-schedule-line", "label": "Регламенты сроков"},
        ],
    },
    {
        "header": "Коммуникации",
        "items": [
            {"url_name": "platform-chat", "codes": ["M37"], "icon": "ri-wechat-line", "label": "Чат"},
            {"url_name": "platform-comments", "codes": ["M38"], "icon": "ri-chat-3-line", "label": "Комментарии"},
            {"url_name": "platform-mentions", "codes": ["M39"], "icon": "ri-at-line", "label": "Упоминания"},
            {"url_name": "platform-subscriptions", "codes": ["M39"], "icon": "ri-notification-badge-line", "label": "Подписки"},
            {"url_name": "platform-meetings", "codes": ["M40"], "icon": "ri-vidicon-line", "label": "ВКС"},
            {"url_name": "platform-messengers", "codes": ["M41"], "icon": "ri-telegram-line", "label": "Мессенджеры"},
        ],
    },
    {
        "header": "Аналитика",
        "items": [
            {"url_name": "platform-dashboard", "codes": ["M15"], "icon": "ri-bar-chart-line", "label": "Дашборды"},
            {"url_name": "platform-reports", "codes": ["M16"], "icon": "ri-file-chart-line", "label": "Отчёты"},
            {"url_name": "platform-charts", "codes": ["M18"], "icon": "ri-line-chart-line", "label": "Графики"},
            {"url_name": "platform-regulatory", "codes": ["M17"], "icon": "ri-government-line", "label": "Регл. отчётность"},
            {"url_name": "platform-quality", "codes": ["M19"], "icon": "ri-award-line", "label": "Качество"},
            {"url_name": "platform-overdue", "codes": ["M20"], "icon": "ri-alarm-warning-line", "label": "Просрочки"},
            {"url_name": "platform-departments", "codes": ["M21"], "icon": "ri-building-4-line", "label": "По отделам"},
        ],
    },
    {
        "header": "ИИ",
        "items": [
            {"url_name": "platform-ai-hub", "codes": ["M47"], "icon": "ri-robot-line", "label": "ИИ-обзор"},
            {"url_name": "platform-ai-assistant", "codes": ["M47"], "icon": "ri-chat-smile-2-line", "label": "Ассистент"},
            {"url_name": "platform-ai-search", "codes": ["M48"], "icon": "ri-search-eye-line", "label": "Семантический поиск"},
            {"url_name": "platform-ai-tools", "codes": ["M47"], "icon": "ri-magic-line", "label": "Инструменты ИИ"},
            {"url_name": "platform-odysseus", "codes": ["M87"], "icon": "ri-terminal-box-line", "label": "Odysseus"},
            {"url_name": "platform-knowledge", "codes": ["M61"], "icon": "ri-book-open-line", "label": "База знаний"},
            {"url_name": "platform-ai-policies", "codes": ["M66"], "icon": "ri-shield-check-line", "label": "Политики ИИ"},
        ],
    },
    {
        "header": "Инфраструктура",
        "items": [
            {"url_name": "platform-infra", "codes": ["M67"], "icon": "ri-road-map-line", "label": "Обзор"},
            {"url_name": "platform-gis", "codes": ["M67"], "icon": "ri-map-2-line", "label": "Геопортал"},
            {"url_name": "platform-pwa", "codes": ["M68"], "icon": "ri-smartphone-line", "label": "PWA"},
            {"url_name": "platform-sso", "codes": ["M69"], "icon": "ri-shield-keyhole-line", "label": "SSO / ЕСИА"},
            {"url_name": "platform-etl", "codes": ["M70"], "icon": "ri-upload-cloud-2-line", "label": "ETL"},
            {"url_name": "platform-data-hub", "codes": ["M71"], "icon": "ri-database-2-line", "label": "Data Hub"},
            {"url_name": "platform-citizen", "codes": ["M72"], "icon": "ri-user-community-line", "label": "Портал гражданина"},
        ],
    },
    {
        "header": "Топливный пропуск",
        "template": "fuel",
        "items": [
            {"url_name": "fuel-operator-hub", "codes": ["F01"], "icon": "ri-gas-station-line", "label": "Обзор штаба"},
            {"url_name": "fuel-operator-dashboard", "codes": ["F02"], "icon": "ri-dashboard-3-line", "label": "Дашборд"},
            {"url_name": "fuel-operator-leadership", "codes": ["F02"], "icon": "ri-presentation-line", "label": "Руководство"},
            {"url_name": "fuel-operator-applications", "codes": ["F01"], "icon": "ri-file-list-3-line", "label": "Заявки"},
            {"url_name": "fuel-operator-azs", "codes": ["F01"], "icon": "ri-map-pin-line", "label": "АЗС"},
            {"url_name": "fuel-operator-blacklist", "codes": ["F01"], "icon": "ri-forbid-line", "label": "Чёрный список"},
            {"url_name": "fuel-operator-parity", "codes": ["F01"], "icon": "ri-calendar-check-line", "label": "Чётность ГРЗ"},
            {"url_name": "fuel-operator-reports", "codes": ["F02"], "icon": "ri-bar-chart-line", "label": "Отчёты"},
            {"url_name": "fuel-operator-logs-ops", "codes": ["F01"], "icon": "ri-history-line", "label": "Журнал штаб/АЗС"},
            {"url_name": "fuel-operator-logs-citizen", "codes": ["F01"], "icon": "ri-user-search-line", "label": "Журнал жителей"},
            {"url_name": "fuel-operator-support", "codes": ["F01"], "icon": "ri-customer-service-2-line", "label": "Обращения ТП"},
            {"url_name": "fuel-operator-settings", "codes": ["F01"], "icon": "ri-settings-3-line", "label": "Настройки прогноза"},
            {"url_name": "fuel-operator-demo", "codes": ["F02"], "icon": "ri-speed-line", "label": "Нагрузка и health"},
            {"url_name": "fuel-operator-security", "codes": ["F02"], "icon": "ri-shield-check-line", "label": "Безопасность"},
        ],
    },
    {
        "header": "АИС УЖВ",
        "template": "uzhv",
        "items": [
            {"url_name": "uzhv-hub", "codes": ["U01"], "icon": "ri-home-smile-line", "label": "Обзор УЖВ"},
            {"url_name": "uzhv-create-hub", "codes": ["U01"], "icon": "ri-magic-line", "label": "Мастер создания"},
            {"url_name": "uzhv-deadlines", "codes": ["U01"], "icon": "ri-calendar-event-line", "label": "Сроки"},
            {"url_name": "uzhv-cases", "codes": ["U01"], "icon": "ri-file-list-2-line", "label": "Учёт нуждающихся"},
            {"url_name": "uzhv-young-families", "codes": ["U01"], "icon": "ri-heart-2-line", "label": "Молодые семьи"},
            {"url_name": "uzhv-orphans", "codes": ["U01"], "icon": "ri-user-star-line", "label": "Дети-сироты"},
            {"url_name": "uzhv-interagency", "codes": ["U01"], "icon": "ri-exchange-box-line", "label": "Межвед. запросы"},
            {"url_name": "uzhv-citizens", "codes": ["U01"], "icon": "ri-user-heart-line", "label": "Граждане"},
            {"url_name": "uzhv-fund", "codes": ["U01"], "icon": "ri-building-4-line", "label": "Жилфонд"},
            {"url_name": "uzhv-fund-okrug", "codes": ["U01"], "icon": "ri-community-line", "label": "Реестр округов"},
            {"url_name": "uzhv-personal-accounts", "codes": ["U01"], "icon": "ri-bank-card-line", "label": "Лицевые счета"},
            {"url_name": "uzhv-private-premises", "codes": ["U01"], "icon": "ri-home-3-line", "label": "Частный фонд"},
            {"url_name": "uzhv-inspections", "codes": ["U01"], "icon": "ri-shield-check-line", "label": "Жилконтроль"},
            {"url_name": "uzhv-inspection-plans", "codes": ["U01"], "icon": "ri-calendar-check-line", "label": "Планы проверок"},
            {"url_name": "uzhv-inspection-orders", "codes": ["U01"], "icon": "ri-file-list-line", "label": "Предписания на проверку"},
            {"url_name": "uzhv-enforcement", "codes": ["U01"], "icon": "ri-scales-2-line", "label": "Исп. производства"},
            {"url_name": "uzhv-prescriptions", "codes": ["U01"], "icon": "ri-file-warning-line", "label": "Предписания"},
            {"url_name": "uzhv-admin-protocols", "codes": ["U01"], "icon": "ri-file-shield-2-line", "label": "Протоколы об АП"},
            {"url_name": "uzhv-court-cases", "codes": ["U01"], "icon": "ri-scales-3-line", "label": "Судебные дела"},
            {"url_name": "uzhv-resettlement", "codes": ["U01"], "icon": "ri-home-gear-line", "label": "Расселение"},
            {"url_name": "uzhv-resettlement-decrees", "codes": ["U01"], "icon": "ri-file-list-3-line", "label": "Постановления"},
            {"url_name": "uzhv-reconstruction", "codes": ["U01"], "icon": "ri-building-line", "label": "Реконструкция"},
            {"url_name": "uzhv-unfit-premises", "codes": ["U01"], "icon": "ri-home-smile-line", "label": "Непригодные"},
            {"url_name": "uzhv-contracts", "codes": ["U01"], "icon": "ri-file-paper-2-line", "label": "Договоры"},
            {"url_name": "uzhv-contract-visits", "codes": ["U01"], "icon": "ri-user-received-line", "label": "Обращения за договорами"},
            {"url_name": "uzhv-contract-privatization", "codes": ["U01"], "icon": "ri-home-heart-line", "label": "Заявления на приватизацию"},
            {"url_name": "uzhv-contract-links", "codes": ["U01"], "icon": "ri-links-line", "label": "Связи договоров"},
            {"url_name": "uzhv-contract-mfc", "codes": ["U01"], "icon": "ri-file-transfer-line", "label": "Реестр в МФЦ"},
            {"url_name": "uzhv-documents", "codes": ["U05"], "icon": "ri-file-text-line", "label": "Документы"},
            {"url_name": "uzhv-appeals", "codes": ["U02"], "icon": "ri-customer-service-2-line", "label": "Обращения"},
            {"url_name": "uzhv-reports", "codes": ["U03"], "icon": "ri-file-chart-line", "label": "Отчёты"},
            {"url_name": "uzhv-support", "codes": ["U04", "M22"], "icon": "ri-customer-service-2-line", "label": "Поддержка"},
        ],
    },
    {
        "header": "Инвестконтур",
        "template": "invest",
        "items": [
            {"url_name": "invest-hub", "codes": ["I01"], "icon": "ri-home-smile-line", "label": "Обзор"},
            {"url_name": "invest-inbox", "codes": ["I01"], "icon": "ri-inbox-line", "label": "Сегодня"},
            {"url_name": "invest-projects", "codes": ["I01"], "icon": "ri-briefcase-4-line", "label": "Проекты"},
            {"url_name": "invest-sites", "codes": ["I01"], "icon": "ri-map-pin-line", "label": "Площадки"},
            {"url_name": "invest-sites-map", "codes": ["I01"], "icon": "ri-map-2-line", "label": "Карта площадок"},
            {"url_name": "invest-smev-console", "codes": ["I01"], "icon": "ri-government-line", "label": "СМЭВ"},
            {"url_name": "invest-extracts", "codes": ["I01"], "icon": "ri-file-paper-2-line", "label": "Выписки"},
            {"url_name": "invest-fgistp", "codes": ["I01"], "icon": "ri-building-4-line", "label": "ФГИС ТП"},
            {"url_name": "invest-opendata-catalog", "codes": ["I01"], "icon": "ri-database-2-line", "label": "Открытые данные"},
            {"url_name": "invest-bookings", "codes": ["I01"], "icon": "ri-calendar-check-line", "label": "Брони"},
            {"url_name": "invest-handoffs", "codes": ["I01"], "icon": "ri-exchange-box-line", "label": "Передачи"},
            {"url_name": "invest-imports", "codes": ["I01"], "icon": "ri-upload-cloud-2-line", "label": "Импорт"},
            {
                "url_name": "invest-ai-chat",
                "codes": ["I01"],
                "icon": "ri-robot-2-line",
                "label": "ИИ-чат инвестора",
                "role_codes": ["invest_agency", "invest_dept", "invest_admin"],
            },
            {"url_name": "invest-dashboard", "codes": ["I02"], "icon": "ri-dashboard-3-line", "label": "Дашборд"},
            {
                "url_name": "invest-automation",
                "codes": ["I01"],
                "icon": "ri-robot-2-line",
                "label": "Автоматизация",
                "role_codes": ["invest_admin"],
            },
        ],
    },
    {
        "header": "Архитектура края",
        "template": "arch",
        "items": [
            {"url_name": "arch-today", "codes": ["A01"], "icon": "ri-sun-line", "label": "Сегодня"},
            {"url_name": "arch-week", "codes": ["A01"], "icon": "ri-calendar-check-line", "label": "Неделя"},
            {"url_name": "arch-calendar", "codes": ["A01"], "icon": "ri-calendar-line", "label": "Календарь"},
            {"url_name": "arch-search", "codes": ["A01"], "icon": "ri-search-line", "label": "Поиск"},
            {"url_name": "arch-hub", "codes": ["A01"], "icon": "ri-dashboard-3-line", "label": "Сводка КРТ"},
            {"url_name": "arch-contracts", "codes": ["A02"], "icon": "ri-file-paper-2-line", "label": "Договоры КРТ"},
            {"url_name": "arch-pzz", "codes": ["A01"], "icon": "ri-map-pin-line", "label": "Реестр ПЗЗ"},
            {"url_name": "arch-notes", "codes": ["A01"], "icon": "ri-draft-line", "label": "Записка и свод"},
            {"url_name": "arch-assignments", "codes": ["A01"], "icon": "ri-task-line", "label": "Поручения"},
            {"url_name": "arch-agencies", "codes": ["A01"], "icon": "ri-government-line", "label": "Ведомства края"},
            {"url_name": "arch-muni", "codes": ["A01"], "icon": "ri-community-line", "label": "Муниципалитеты"},
            {"url_name": "arch-smev", "codes": ["A01"], "icon": "ri-exchange-line", "label": "СМЭВ"},
            {"url_name": "arch-rgis", "codes": ["A01"], "icon": "ri-radar-line", "label": "РГИС"},
            {"url_name": "arch-gisogd", "codes": ["A01"], "icon": "ri-database-2-line", "label": "ГИСОГД края"},
            {"url_name": "arch-fgistp", "codes": ["A01"], "icon": "ri-map-2-line", "label": "ФГИС ТП"},
            {"url_name": "arch-ai-chat", "codes": ["A01"], "icon": "ri-chat-smile-2-line", "label": "ИИ-чат"},
        ],
    },
    {
        "header": "АИС Имущество",
        "template": "property",
        "items": [
            {
                "url_name": "property-hub",
                "codes": ["P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08", "P09", "P10", "P11", "P12"],
                "icon": "ri-home-smile-line",
                "label": "Обзор",
            },
            {"url_name": "property-registry", "codes": ["P01"], "icon": "ri-building-4-line", "label": "Реестр имущества"},
            {"url_name": "property-map", "codes": ["P01"], "icon": "ri-map-2-line", "label": "Карта объектов"},
            {"url_name": "property-ops-queue", "codes": ["P01"], "icon": "ri-list-check-2", "label": "Очередь работ"},
            {"url_name": "property-ops-egrn", "codes": ["P01"], "icon": "ri-file-search-line", "label": "Сверка ЕГРН"},
            {"url_name": "property-ops-transforms", "codes": ["P01"], "icon": "ri-git-merge-line", "label": "Преобразования"},
            {"url_name": "property-ops-free-fund", "codes": ["P01"], "icon": "ri-building-line", "label": "Свободный фонд"},
            {"url_name": "property-ops-revenue", "codes": ["P09"], "icon": "ri-funds-line", "label": "План доходов"},
            {"url_name": "property-ops-publications", "codes": ["P14"], "icon": "ri-calendar-event-line", "label": "Публикации"},
            {"url_name": "property-ops-deposits", "codes": ["P14"], "icon": "ri-safe-2-line", "label": "Задатки"},
            {"url_name": "property-ops-privatization", "codes": ["P14"], "icon": "ri-auction-line", "label": "Ход приватизации"},
            {"url_name": "property-ops-risks", "codes": ["P15"], "icon": "ri-alert-line", "label": "Риски контроля"},
            {"url_name": "property-ops-watches", "codes": ["P06"], "icon": "ri-eye-line", "label": "Наблюдение (банкротство)"},
            {"url_name": "property-ops-campaigns", "codes": ["P08"], "icon": "ri-survey-line", "label": "Инвентаризация балансодержателей"},
            {"url_name": "property-ops-interagency", "codes": ["P01"], "icon": "ri-exchange-box-line", "label": "Межведомственные пакеты"},
            {"url_name": "property-ops-esuond", "codes": ["P10"], "icon": "ri-upload-cloud-2-line", "label": "Обмен ЕСУОНД"},
            {"url_name": "property-ai-ask", "codes": ["P01"], "icon": "ri-chat-search-line", "label": "Спросить реестр"},
            {"url_name": "property-subjects", "codes": ["P02"], "icon": "ri-contacts-book-2-line", "label": "Субъекты"},
            {"url_name": "property-extracts", "codes": ["P01"], "icon": "ri-file-list-3-line", "label": "Журнал выписок"},
            {"url_name": "property-prev-list", "codes": ["P01"], "icon": "ri-search-eye-line", "label": "Ранее учтённые (518-ФЗ)"},
            {"url_name": "property-import", "codes": ["P01"], "icon": "ri-upload-2-line", "label": "Импорт из XLSX"},
            {"url_name": "property-contracts", "codes": ["P03"], "icon": "ri-file-paper-2-line", "label": "Договоры"},
            {"url_name": "property-accruals", "codes": ["P04"], "icon": "ri-calculator-line", "label": "Начисления"},
            {"url_name": "property-methods", "codes": ["P04"], "icon": "ri-functions", "label": "Методики расчёта"},
            {"url_name": "property-indexation", "codes": ["P04"], "icon": "ri-line-chart-line", "label": "Индексация"},
            {"url_name": "property-payments", "codes": ["P05"], "icon": "ri-bank-line", "label": "Поступления"},
            {"url_name": "property-payment-imports", "codes": ["P05"], "icon": "ri-file-upload-line", "label": "Загрузка выписок"},
            {"url_name": "property-osv", "codes": ["P05"], "icon": "ri-table-line", "label": "ОСВ"},
            {"url_name": "property-debts", "codes": ["P05"], "icon": "ri-alarm-warning-line", "label": "Задолженность"},
            {"url_name": "property-closings", "codes": ["P05"], "icon": "ri-lock-line", "label": "Закрытие периода"},
            {"url_name": "property-debtors", "codes": ["P06"], "icon": "ri-user-unfollow-line", "label": "Должники"},
            {"url_name": "property-claims", "codes": ["P06"], "icon": "ri-mail-send-line", "label": "Претензии"},
            {"url_name": "property-lawsuits", "codes": ["P06"], "icon": "ri-scales-3-line", "label": "Иски"},
            {"url_name": "property-hearings", "codes": ["P06"], "icon": "ri-calendar-event-line", "label": "Заседания"},
            {"url_name": "property-restructurings", "codes": ["P06"], "icon": "ri-calendar-schedule-line",
             "label": "Реструктуризация"},
            {"url_name": "property-claims-report", "codes": ["P06"], "icon": "ri-file-chart-line",
             "label": "Сводка по взысканию"},
            {"url_name": "property-documents", "codes": ["P07"], "icon": "ri-file-text-line", "label": "Документы"},
            {"url_name": "property-sed", "codes": ["P07"], "icon": "ri-exchange-line", "label": "Обмен с СЭД"},
            {"url_name": "property-document-routes", "codes": ["P07"], "icon": "ri-route-line", "label": "Маршруты согласования"},
            {"url_name": "property-cabinet", "codes": ["P08"], "icon": "ri-user-shared-line", "label": "Кабинет балансодержателя"},
            {"url_name": "property-holder-requests", "codes": ["P08"], "icon": "ri-inbox-archive-line",
             "label": "Заявки балансодержателей"},
            {"url_name": "property-reports", "codes": ["P09"], "icon": "ri-file-chart-line", "label": "Отчёты и формы"},
            {"url_name": "property-report-query", "codes": ["P09"], "icon": "ri-filter-3-line", "label": "Конструктор выборок"},
            {"url_name": "property-ai-summary", "codes": ["P09"], "icon": "ri-file-list-2-line", "label": "Сводка руководителю"},
            {"url_name": "property-report-subscriptions", "codes": ["P09"], "icon": "ri-mail-settings-line",
             "label": "Регламентные отчёты"},
            {"url_name": "property-integrations", "codes": ["P10"], "icon": "ri-exchange-box-line", "label": "Внешние интеграции"},
            {"url_name": "property-gisgmp", "codes": ["P10"], "icon": "ri-bank-line", "label": "ГИС ГМП"},
            {"url_name": "property-gar", "codes": ["P10"], "icon": "ri-map-pin-line", "label": "Адреса ГАР"},
            {"url_name": "property-migration", "codes": ["P11"], "icon": "ri-database-2-line", "label": "Перенос из SAUMI"},
            {"url_name": "property-print-templates", "codes": ["P12"], "icon": "ri-file-word-line", "label": "Шаблоны форм"},
            {"url_name": "property-decisions", "codes": ["P13"], "icon": "ri-quill-pen-line", "label": "Решения"},
            {"url_name": "property-privatization", "codes": ["P14"], "icon": "ri-hand-coin-line", "label": "Приватизация"},
            {"url_name": "property-auctions", "codes": ["P14"], "icon": "ri-auction-line", "label": "Торги"},
            {"url_name": "property-control", "codes": ["P15"], "icon": "ri-shield-check-line", "label": "Контроль использования"},
            {"url_name": "property-appeals", "codes": ["P16"], "icon": "ri-question-answer-line", "label": "Обращения и услуги"},
            {"url_name": "property-tenant", "codes": ["P17"], "icon": "ri-store-2-line", "label": "Кабинет арендатора"},
            {"url_name": "property-budget", "codes": ["P18"], "icon": "ri-book-2-line", "label": "Бюджетный учёт"},
            {"url_name": "property-taxlist", "codes": ["P18"], "icon": "ri-percent-line", "label": "Перечень 378.2 НК"},
            {"url_name": "property-special", "codes": ["P19"], "icon": "ri-archive-line", "label": "Особый учёт"},
            {"url_name": "property-families", "codes": ["P20"], "icon": "ri-parent-line", "label": "Земли многодетным"},
            {"url_name": "property-stock", "codes": ["P21"], "icon": "ri-stack-line", "label": "Складской учёт"},
        ],
    },
    {
        "header": "Сервисный контур",
        "template": "service",
        "items": [
            {"url_name": "service-hub", "codes": ["S01"], "icon": "ri-customer-service-2-line", "label": "Обзор"},
            {"url_name": "service-report", "codes": ["S01"], "icon": "ri-bar-chart-line", "label": "Отчёт"},
            {"url_name": "service-deals", "codes": ["S01"], "icon": "ri-kanban-view", "label": "Воронка"},
            {"url_name": "service-quotes", "codes": ["S01"], "icon": "ri-file-list-3-line", "label": "Заявки"},
            {"url_name": "service-customers", "codes": ["S01"], "icon": "ri-contacts-book-line", "label": "Заказчики"},
            {"url_name": "service-inbox", "codes": ["S01"], "icon": "ri-chat-1-line", "label": "Переписка"},
            {"url_name": "service-tasks", "codes": ["S01"], "icon": "ri-task-line", "label": "Задачи"},
            {"url_name": "service-queue", "codes": ["S01"], "icon": "ri-list-check-2", "label": "Очередь"},
            {"url_name": "service-playbooks", "codes": ["S01"], "icon": "ri-book-open-line", "label": "Плейбуки"},
            {"url_name": "service-channels", "codes": ["S01"], "icon": "ri-chat-voice-line", "label": "Каналы"},
            {"url_name": "service-fields", "codes": ["S01"], "icon": "ri-input-field", "label": "Поля"},
            {"url_name": "service-forms", "codes": ["S01"], "icon": "ri-survey-line", "label": "Формы"},
            {"url_name": "service-phones", "codes": ["S01"], "icon": "ri-phone-line", "label": "Телефония"},
            {"url_name": "service-calendars", "codes": ["S01"], "icon": "ri-calendar-line", "label": "Календари"},
            {"url_name": "service-workflows", "codes": ["S01"], "icon": "ri-flow-chart", "label": "Сценарии"},
            {"url_name": "service-funnels", "codes": ["S01"], "icon": "ri-pages-line", "label": "Воронки"},
            {"url_name": "service-mailings", "codes": ["S01"], "icon": "ri-mail-send-line", "label": "Рассылки"},
            {"url_name": "service-ads", "codes": ["S01"], "icon": "ri-advertisement-line", "label": "Реклама"},
            {"url_name": "service-invoices", "codes": ["S01"], "icon": "ri-bill-line", "label": "Счета"},
            {"url_name": "service-media", "codes": ["S01"], "icon": "ri-gallery-line", "label": "Медиатека"},
            {"url_name": "service-objects", "codes": ["S02"], "icon": "ri-map-pin-line", "label": "Объекты"},
        ],
    },
    {
        "header": "Администрирование",
        "items": [
            {"url_name": "platform-studio", "codes": ["M01"], "icon": "ri-palette-2-line", "label": "Студия ДелаЮ"},
            {"url_name": "platform-subsystems", "codes": ["M01"], "icon": "ri-settings-3-line", "label": "Подсистемы"},
            {"url_name": "platform-modules", "codes": ["M01"], "icon": "ri-apps-line", "label": "Каталог модулей"},
            {"url_name": "platform-users", "codes": ["M03"], "icon": "ri-group-line", "label": "Пользователи"},
            {
                "url_name": "platform-cabinet-fields",
                "codes": ["M03"],
                "icon": "ri-input-field",
                "label": "Поля личного кабинета",
                "admin_only": True,
            },
            {"url_name": "platform-roles", "codes": ["M02"], "icon": "ri-shield-user-line", "label": "Роли и права"},
            {"url_name": "platform-structure", "codes": ["M04"], "icon": "ri-organization-chart", "label": "Структура (ШР)"},
            {"url_name": "platform-integrations", "codes": ["M42"], "icon": "ri-plug-line", "label": "Шлюз интеграций"},
            {"url_name": "platform-api-docs", "codes": ["M43"], "icon": "ri-code-s-slash-line", "label": "REST API"},
            {"url_name": "platform-smev", "codes": ["M44"], "icon": "ri-government-line", "label": "СМЭВ"},
            {"url_name": "platform-external", "codes": ["M45"], "icon": "ri-exchange-line", "label": "Внешние ИС"},
            {"url_name": "platform-archive-cases", "codes": ["M06"], "icon": "ri-archive-line", "label": "Архив дел"},
            {"url_name": "platform-audio", "codes": ["M46"], "icon": "ri-mic-line", "label": "Аудиоархив"},
            {"url_name": "platform-audit", "codes": ["M01"], "icon": "ri-file-list-3-line", "label": "Журнал аудита"},
        ],
    },
    {
        "header": "Эксплуатация",
        "items": [
            {"url_name": "platform-exploit", "codes": ["M78"], "icon": "ri-settings-4-line", "label": "Обзор"},
            {"url_name": "platform-notification-templates", "codes": ["M78"], "icon": "ri-mail-settings-line", "label": "Шаблоны уведомлений"},
            {"url_name": "platform-antivirus", "codes": ["M79"], "icon": "ri-shield-virus-line", "label": "Антивирус"},
            {"url_name": "platform-pii", "codes": ["M80"], "icon": "ri-eye-off-line", "label": "Маскирование ПДн"},
            {"url_name": "platform-backups", "codes": ["M81"], "icon": "ri-database-2-line", "label": "Бэкапы"},
            {"url_name": "platform-health", "codes": ["M82"], "icon": "ri-heart-pulse-line", "label": "Мониторинг"},
            {"url_name": "platform-module-hints", "codes": ["M78"], "icon": "ri-lightbulb-line", "label": "Подсказки модулей"},
        ],
    },
    {
        "header": "UX и лицензии",
        "items": [
            {"url_name": "platform-ux", "codes": ["M83"], "icon": "ri-palette-line", "label": "Обзор UX"},
            {"url_name": "platform-licenses", "codes": ["M83"], "icon": "ri-key-line", "label": "Лицензии"},
            {"url_name": "platform-onboarding", "codes": ["M84"], "icon": "ri-graduation-cap-line", "label": "Обучение"},
            {"url_name": "platform-dashboard-layouts", "codes": ["M85"], "icon": "ri-layout-grid-line", "label": "Дашборды"},
            {"url_name": "platform-marketplace", "codes": ["M86"], "icon": "ri-store-2-line", "label": "Коннекторы"},
        ],
    },
]


def _enabled_codes(membership: SubsystemMembership) -> set[str]:
    return set(
        membership.subsystem.module_links.filter(enabled=True).values_list(
            "module__code", flat=True
        )
    )


def _role_view_codes(membership: SubsystemMembership) -> set[str]:
    return set(
        membership.role.module_permissions.filter(can_view=True).values_list(
            "module__code", flat=True
        )
    )


def _apply_contour_fallback(membership, enabled: set[str], allowed: set[str]) -> None:
    """Пункт нового кода виден, пока у роли нет своей строки и действует прежний код."""
    from delayu.services.access import CONTOUR_ROLE_FALLBACK

    configured = set(
        membership.role.module_permissions.values_list("module__code", flat=True)
    )
    for new_code, legacy_code in CONTOUR_ROLE_FALLBACK.items():
        if new_code in configured:
            continue
        if legacy_code in enabled:
            enabled.add(new_code)
        if legacy_code in allowed:
            allowed.add(new_code)


def build_menu_for_membership(membership: SubsystemMembership) -> list[dict]:
    from delayu.services import studio
    from delayu.services.scope import filter_menu_for_user, menu_item_allowed

    layout = membership.subsystem.menu_layout
    if layout:
        custom = studio.menu_layout_to_menu_json(layout, membership)
        if custom:
            from delayu.services.menu_badges import apply_menu_badges
            from delayu.services.scope import filter_menu_for_user

            filtered = filter_menu_for_user(custom, membership.user)
            from delayu.services.uzhv_menu_empty import reorder_empty_uzhv_menu

            filtered = reorder_empty_uzhv_menu(filtered, membership.subsystem)
            return apply_menu_badges(filtered, membership.user, membership.subsystem)
    enabled = _enabled_codes(membership)
    allowed = _role_view_codes(membership)
    _apply_contour_fallback(membership, enabled, allowed)
    is_admin = membership.user.is_superuser
    template = membership.subsystem.industry_template
    menu: list[dict] = []
    for section in MENU_SECTIONS:
        if section.get("template") and section["template"] != template:
            continue
        section_items = []
        for item in section["items"]:
            if not menu_item_allowed(membership.user, item["url_name"]):
                continue
            if item.get("admin_only"):
                from delayu.services.cabinet_fields import user_configures_cabinet

                if not user_configures_cabinet(membership.user, membership):
                    continue
            codes = item.get("codes") or []
            if codes and not any(
                c in enabled and (c in allowed or is_admin) for c in codes
            ):
                continue
            role_codes = item.get("role_codes")
            if role_codes:
                from delayu.services.invest_automation_access import (
                    user_can_manage_invest_automation,
                )
                from delayu.services.scope import is_platform_admin

                if item["url_name"] == "invest-automation":
                    if not user_can_manage_invest_automation(
                        membership.user, membership
                    ):
                        continue
                elif membership.role.code not in role_codes and not (
                    membership.user.is_superuser
                    or is_platform_admin(membership.user)
                ):
                    continue
            from django.urls import reverse

            href = reverse(item["url_name"])
            if item.get("url_query"):
                href += item["url_query"]
            section_items.append(
                {
                    "url": item["url_name"],
                    "url_href": href,
                    "icon": f"menu-icon icon-base ri {item['icon']}",
                    "name": item["label"],
                    "slug": item["url_name"],
                }
            )
        if section_items:
            header_class = _section_header_class(section)
            role_code = (membership.role.code or "").lower()
            contour_admin = membership.user.is_superuser or role_code == "admin" or role_code.endswith("_admin")
            fold_headers = {
                "НСИ и операции",
                "ИИ",
                "Инфраструктура",
                "Администрирование",
                "Эксплуатация",
                "UX и лицензии",
            }
            work_headers = {
                "Главная",
                "Ежедневная работа",
                "Документы",
                "Данные",
                "Процессы",
                "Коммуникации",
                "Аналитика",
                "Топливный пропуск",
                "АИС УЖВ",
                "Инвестконтур",
                "Сервисный контур",
                "АИС Имущество",
            }
            floor = "menu-header--work" if section["header"] in work_headers else "menu-header--settings"
            header_class = (header_class + " " + floor).strip()
            if section["header"] in fold_headers and not contour_admin:
                header_class = (header_class + " menu-header--fold").strip()
            item_class = _section_item_class(header_class)
            for entry in section_items:
                entry["menu_li_class"] = item_class
            menu.append({"menu_header": section["header"], "menu_header_class": header_class})
            menu.extend(section_items)
    from delayu.services.uzhv_menu_empty import reorder_empty_uzhv_menu

    return reorder_empty_uzhv_menu(filter_menu_for_user(menu, membership.user), membership.subsystem)


def annotate_menu(menu: list[dict], request) -> tuple[str, str, str]:
    """Отмечает пункт меню на вложенной странице и возвращает раздел, пункт и ссылку."""
    path = request.path or "/"
    if not path.endswith("/"):
        path += "/"
    query = request.META.get("QUERY_STRING") or ""
    match = getattr(request, "resolver_match", None)
    url_name = getattr(match, "url_name", "") or ""
    best_i = None
    best_score = -1
    header = ""
    headers: dict[int, str] = {}
    for index, item in enumerate(menu):
        if "menu_header" in item:
            header = item.get("menu_header") or ""
            continue
        headers[index] = header
        raw = item.get("url_href") or ""
        href, _, item_query = raw.partition("?")
        if href and not href.endswith("/"):
            href += "/"
        score = -1
        if item.get("url") == url_name:
            score = 100000 + len(href)
        elif href and href != "/" and (path == href or path.startswith(href)):
            if item_query and item_query not in query:
                score = -1
            else:
                score = len(href) + (1 if item_query else 0)
        if score > best_score:
            best_score = score
            best_i = index
    for index, item in enumerate(menu):
        if "menu_header" not in item:
            item["active"] = index == best_i and best_score >= 0
    if best_i is None:
        return "", "", ""
    current = menu[best_i]
    return headers.get(best_i, ""), current.get("name") or "", current.get("url_href") or ""


def _section_header_class(section: dict) -> str:
    if section.get("template"):
        return "menu-header--subsystem"
    return ""


def _section_item_class(header_class: str) -> str:
    if header_class == "menu-header--subsystem":
        return "menu-item--subsystem"
    return ""


def memberships_for_user(user):
    """Контуры пользователя. Сотрудник контура имущества без прав платформы видит только имущество."""
    if not getattr(user, "is_authenticated", False):
        return SubsystemMembership.objects.none()
    qs = SubsystemMembership.objects.filter(user=user).select_related(
        "subsystem", "organization", "role"
    )
    if getattr(user, "is_superuser", False):
        return qs
    if qs.filter(subsystem__industry_template="property").exists():
        return qs.filter(subsystem__industry_template="property")
    return qs


def _lookup_membership(user, subsystem_id=None) -> SubsystemMembership | None:
    if not getattr(user, "is_authenticated", False):
        return None
    qs = memberships_for_user(user)
    if subsystem_id:
        return qs.filter(subsystem_id=subsystem_id).first()
    return qs.filter(is_default=True).first() or qs.first()


def _org_for_subsystem(sub: Subsystem) -> Organization:
    org = Organization.objects.filter(subsystem=sub, is_active=True).order_by("pk").first()
    if org:
        return org
    return Organization.objects.create(
        subsystem=sub,
        code="main",
        name=sub.name[:255] or sub.code,
    )


def ensure_superuser_membership(user) -> SubsystemMembership | None:
    """Superuser без membership → admin в УЖВ (или первой подсистеме)."""
    if not user.is_authenticated or not user.is_superuser:
        return None

    existing = _lookup_membership(user)
    if existing:
        return existing

    sub = (
        Subsystem.objects.filter(code="uzhv").exclude(status=Subsystem.Status.ARCHIVED).first()
        or Subsystem.objects.exclude(status=Subsystem.Status.ARCHIVED).order_by("pk").first()
    )
    if not sub:
        return None

    role = (
        Role.objects.filter(subsystem=sub, code="uzhv_admin").first()
        or Role.objects.filter(subsystem=sub, code="admin").first()
        or Role.objects.filter(subsystem=sub).order_by("pk").first()
    )
    if not role:
        return None

    org = _org_for_subsystem(sub)
    membership, _created = SubsystemMembership.objects.update_or_create(
        user=user,
        subsystem=sub,
        organization=org,
        role=role,
        defaults={"is_default": True},
    )
    SubsystemMembership.objects.filter(user=user).exclude(pk=membership.pk).update(
        is_default=False
    )
    if not membership.is_default:
        membership.is_default = True
        membership.save(update_fields=["is_default"])
    return membership


def get_active_membership(user, subsystem_id=None) -> SubsystemMembership | None:
    if not getattr(user, "is_authenticated", False):
        return None
    from delayu.services.uzhv_roles import ensure_hide_privatization_column

    ensure_hide_privatization_column()
    membership = _lookup_membership(user, subsystem_id=subsystem_id)
    if membership or subsystem_id:
        return membership
    if user.is_superuser:
        return ensure_superuser_membership(user)
    return None
