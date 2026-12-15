"""Interface texts in two languages (English, Ukrainian) and small helpers.

Every text is stored as  key -> (English, Ukrainian).  Use  t(lang, key, **values)  to get a text:
the values are substituted into the {placeholders}. HTML tags are allowed (the bot sends HTML).
To add a language: add its code to LANGS and one more item to every tuple below.
"""

LANGS = {"en": "English", "uk": "Українська"}   # code -> name shown to the user
DEFAULT_LANG = "en"
_INDEX = {code: i for i, code in enumerate(LANGS)}   # position of a language inside the tuples


def detect_lang(language_code: str | None) -> str:
    """First guess from the Telegram client language; the user can change it in Settings or with /lang."""
    return "uk" if (language_code or "").lower().startswith("uk") else DEFAULT_LANG


def t(lang: str, key: str, **values) -> str:
    texts = S[key]
    text = texts[_INDEX.get(lang, _INDEX[DEFAULT_LANG])]
    return text.format(**values) if values else text


def variants(key: str) -> set[str]:
    """The text of a key in all languages (for matching menu-button presses)."""
    return set(S[key])


S: dict[str, tuple[str, ...]] = {
    # ---------- common ----------
    "cancelled": ("Cancelled.", "Скасовано."),
    "cancel_hint": ("/cancel: cancel", "/cancel: скасувати"),
    "saved": ("Saved", "Збережено"),
    "saved_ok": ("✅ Saved.", "✅ Збережено."),
    "back": ("⬅️ Back", "⬅️ Назад"),
    "btn_cancel": ("Cancel", "Скасувати"),
    "unit_s": ("s", "с"),
    "ago_s": ("{n} s", "{n} с"),
    "ago_m": ("{n} min", "{n} хв"),
    "ago_h": ("{n} h", "{n} год"),
    "ago_d": ("{n} d", "{n} дн"),
    "finish_input_first": ("Finish the input first or press /cancel.", "Спершу заверши введення або натисни /cancel."),
    "search_not_found": ("Search not found.", "Пошук не знайдено."),
    "search_not_found_alert": ("Search not found", "Пошук не знайдено"),

    # ---------- main menu ----------
    "btn_new": ("➕ New search", "➕ Новий пошук"),
    "btn_list": ("📋 My searches", "📋 Мої пошуки"),
    "btn_tariff": ("💳 Plan", "💳 Тариф"),
    "btn_settings": ("⚙️ Settings", "⚙️ Налаштування"),
    "btn_help": ("❓ Help", "❓ Допомога"),
    "btn_admin": ("🛠 Admin panel", "🛠 Адмін-панель"),

    # ---------- access ----------
    "access_pending": ("⏳ Your request has been sent to the administrator. I will write as soon as access is opened.",
                       "⏳ Заявку надіслано адміністратору. Я напишу, щойно доступ відкриють."),
    "access_blocked": ("🚫 Access is closed. If this is a mistake, contact the administrator.",
                       "🚫 Доступ закрито. Якщо це помилка, зверніться до адміністратора."),
    "access_closed": ("🔒 Registration is temporarily closed.", "🔒 Реєстрація тимчасово закрита."),
    "req_new": ("📥 <b>New access request</b>\n{name}{tag}\nID: <code>{uid}</code>",
                "📥 <b>Нова заявка на доступ</b>\n{name}{tag}\nID: <code>{uid}</code>"),
    "btn_accept": ("✅ Accept", "✅ Прийняти"),
    "btn_reject": ("❌ Reject", "❌ Відхилити"),

    # ---------- link errors ----------
    "url_not_link": ("This doesn't look like a link.", "Це не схоже на посилання."),
    "url_not_vinted": ("This is not a Vinted link.", "Це не посилання на Vinted."),
    "url_no_catalog": ("Open a catalog on Vinted, set your filters and copy the link.",
                       "Відкрий каталог на Vinted, постав фільтри і скопіюй посилання."),
    "url_no_filters": ("The link has no filters. Add at least one.", "У посиланні немає фільтрів. Додай хоча б один."),

    # ---------- welcome, help ----------
    "welcome": ("👋 I watch for new listings on Vinted and message you as soon as something matching your filters appears.\n\n"
                "Press <b>➕ New search</b> to start.",
                "👋 Я стежу за новими оголошеннями на Vinted і одразу пишу, коли з'являється щось за твоїми фільтрами.\n\n"
                "Натисни <b>➕ Новий пошук</b>, щоб почати."),
    "how_to_add": ("➕ <b>How to add a search</b>\n\n"
                   "1. Open Vinted and set your filters (category, brand, size, price...).\n"
                   "2. Copy the link of the results page.\n"
                   "3. Send it to me here, then give the search a name: it will be shown in every notification.",
                   "➕ <b>Як додати пошук</b>\n\n"
                   "1. Відкрий Vinted і постав фільтри (категорія, бренд, розмір, ціна...).\n"
                   "2. Скопіюй посилання зі сторінки з результатами.\n"
                   "3. Надішли його мені сюди, а потім дай пошуку назву: вона буде в кожному сповіщенні."),
    "help": ("❓ <b>Help</b>\n\n"
             "<b>➕ New search</b>: send a Vinted link with filters and give it a name.\n"
             "<b>📋 My searches</b>: pause, rename, extra filters (words, price), delete.\n"
             "<b>💳 Plan</b>: search limit and check speed.\n"
             "<b>⚙️ Settings</b>: quiet hours (silent notifications at night) and language.\n\n"
             "Under every notification there is a button to pause that search.\n"
             "/status: state of the checks · /cancel: cancel input · /id: your Telegram ID · /lang: language",
             "❓ <b>Допомога</b>\n\n"
             "<b>➕ Новий пошук</b>: надішли ссилку Vinted із фільтрами й дай назву.\n"
             "<b>📋 Мої пошуки</b>: пауза, перейменування, додаткові фільтри (слова, ціна), видалення.\n"
             "<b>💳 Тариф</b>: ліміт пошуків і швидкість перевірки.\n"
             "<b>⚙️ Налаштування</b>: тихі години (вночі сповіщення без звуку) і мова.\n\n"
             "Під кожним сповіщенням є кнопка паузи цього пошуку.\n"
             "/status: стан перевірок · /cancel: скасувати введення · /id: твій Telegram ID · /lang: мова"),
    "your_id": ("Your Telegram ID: <code>{id}</code>", "Твій Telegram ID: <code>{id}</code>"),
    "list_empty": ("You have no searches yet. Press “➕ New search”.", "У тебе ще немає пошуків. Натисни «➕ Новий пошук»."),
    "fallback": ("I didn't get that. Send a Vinted link or use the menu below.",
                 "Не зрозумів. Надішли ссилку Vinted або скористайся меню нижче."),

    # ---------- search card ----------
    "card_mode_fast": ("⚡ fast", "⚡ швидкий"),
    "card_mode_page": ("🐢 via page", "🐢 через сторінку"),
    "mode_fast": ("fast", "швидкий"),
    "mode_page": ("via page", "через сторінку"),
    "card_paused": ("⏸ <i>paused</i>", "⏸ <i>на паузі</i>"),
    "card_words": ("➕ Words: {v}", "➕ Слова: {v}"),
    "card_exclude": ("➖ Exclude: {v}", "➖ Виключити: {v}"),
    "card_price": ("💰 Price: {a} – {b}", "💰 Ціна: {a} – {b}"),
    "kb_pause": ("⏸ Pause", "⏸ Пауза"),
    "kb_resume": ("▶️ Resume", "▶️ Увімкнути"),
    "kb_rename": ("✏️ Name", "✏️ Назва"),
    "kb_filters": ("🔎 Filters", "🔎 Фільтри"),
    "kb_open": ("🔗 Open search", "🔗 Відкрити пошук"),
    "kb_delete": ("🗑 Delete", "🗑 Видалити"),
    "fm_inc": ("➕ Required words", "➕ Слова, що мають бути"),
    "fm_exc": ("➖ Excluded words", "➖ Слова-виключення"),
    "fm_pmin": ("💰 Min price", "💰 Ціна від"),
    "fm_pmax": ("💰 Max price", "💰 Ціна до"),
    "fm_reset": ("🧹 Reset extra filters", "🧹 Скинути додаткові фільтри"),

    # ---------- adding / naming a search ----------
    "search_exists": ("You already have this search: “{name}”.", "Такий пошук уже є: «{name}»."),
    "limit_active": ("Active-search limit of the “{title}” plan: {max}.\nPause one, delete it, or look at “💳 Plan”.",
                     "Ліміт активних пошуків за тарифом «{title}»: {max}.\nПостав якийсь на паузу, видали його або подивись «💳 Тариф»."),
    "limit_stored": ("You can keep at most {max} searches. Delete the ones you don't need.",
                     "Можна зберігати не більше {max} пошуків. Видали зайві."),
    "ask_name": ("✍️ <b>What should this search be called?</b>\n"
                 "The name is shown in every notification, for example “Nike jackets up to 150”.\n"
                 "/cancel: cancel",
                 "✍️ <b>Як назвати цей пошук?</b>\n"
                 "Назва буде в кожному сповіщенні, наприклад «Nike куртки до 150».\n"
                 "/cancel: скасувати"),
    "limit_reached": ("The active-search limit is used up. Pause another search and try again.",
                      "Ліміт активних пошуків вичерпано. Постав інший на паузу й спробуй ще раз."),
    "search_exists_short": ("You already have this search.", "Такий пошук уже є."),
    "saving_current": ("⏳ Saving the current listings so I don't send old ones...",
                       "⏳ Зберігаю поточні оголошення, щоб не слати старе..."),
    "search_added": ("✅ Search “{name}” added. I will write as soon as a new listing appears.\n"
                     "You can set extra filters (words, price) in the card below.",
                     "✅ Пошук «{name}» додано. Напишу, щойно з'явиться нове оголошення.\n"
                     "Додаткові фільтри (слова, ціна) можна налаштувати в картці нижче."),
    "name_finish_first": ("Finish entering the name first or press /cancel.", "Спершу заверши введення назви або натисни /cancel."),
    "name_looks_like_url": ("This looks like a link. Write a short name, for example “Nike jackets up to 150”.",
                            "Це схоже на ссилку. Напиши коротку назву, наприклад «Nike куртки до 150»."),
    "name_length": ("The name must be 1 to {max} characters long.", "Назва має бути від 1 до {max} символів."),
    "name_taken": ("You already have a search with this name. Think of another one.",
                   "Пошук із такою назвою вже є. Придумай іншу."),
    "ask_rename": ("✏️ New name for “{name}”? Up to {max} characters.\n/cancel: cancel",
                   "✏️ Нова назва для «{name}»? До {max} символів.\n/cancel: скасувати"),

    # ---------- extra filters ----------
    "filters_intro": ("🔎 <b>Extra filters</b> work on top of the link: the bot itself drops listings that don't match.",
                      "🔎 <b>Додаткові фільтри</b> працюють поверх ссилки: бот сам відсіює оголошення, які не підходять."),
    "field_inc": ("➕ Send words separated by commas. A listing passes if its title or brand contains at least one of them.\n"
                  "Example: <code>jacket, kurtka</code>\nSend “-” to clear.",
                  "➕ Надішли слова через кому. Оголошення пройде, якщо в назві або бренді є хоча б одне з них.\n"
                  "Приклад: <code>куртка, jacket</code>\n«-» щоб очистити."),
    "field_exc": ("➖ Send words separated by commas. Listings containing any of them are skipped.\n"
                  "Example: <code>kopia, replica</code>\nSend “-” to clear.",
                  "➖ Надішли слова через кому. Оголошення з будь-яким із них буде пропущено.\n"
                  "Приклад: <code>kopia, replica</code>\n«-» щоб очистити."),
    "field_pmin": ("💰 Send the minimum price as a number (for example <code>50</code>). Send “-” to clear.",
                   "💰 Надішли мінімальну ціну числом (наприклад <code>50</code>). «-» щоб очистити."),
    "field_pmax": ("💰 Send the maximum price as a number (for example <code>150</code>). Send “-” to clear.",
                   "💰 Надішли максимальну ціну числом (наприклад <code>150</code>). «-» щоб очистити."),
    "too_long": ("❌ Too long (at most {max} characters).", "❌ Занадто довго (максимум {max} символів)."),
    "need_number": ("❌ Send a number, for example 150, or “-” to clear.", "❌ Надішли число, наприклад 150, або «-» щоб очистити."),
    "price_negative": ("❌ The price cannot be negative.", "❌ Ціна не може бути від'ємною."),
    "filters_cleared": ("Filters cleared", "Фільтри скинуто"),

    # ---------- pause, resume, delete ----------
    "search_paused": ("⏸ Search paused", "⏸ Пошук призупинено"),
    "search_resumed": ("▶️ Resumed", "▶️ Увімкнено"),
    "limit_resume": ("Active-search limit ({max}) of the “{title}” plan. Pause another search or look at “💳 Plan”.",
                     "Ліміт активних пошуків ({max}) за тарифом «{title}». Постав інший на паузу або подивись «💳 Тариф»."),
    "btn_yes_delete": ("🗑 Yes, delete", "🗑 Так, видалити"),
    "delete_ask": ("Delete the search “{name}”?", "Видалити пошук «{name}»?"),
    "deleted": ("🗑 Search deleted.", "🗑 Пошук видалено."),
    "already_deleted": ("The search is already deleted.", "Пошук уже видалено."),

    # ---------- plan ----------
    "term_until": ("until {date}", "до {date}"),
    "term_forever": ("no expiry", "безстроково"),
    "tariff_title": ("💳 <b>Your plan: {title}</b> ({term})", "💳 <b>Твій тариф: {title}</b> ({term})"),
    "tariff_active": ("Active searches: {active} of {max}", "Активних пошуків: {active} з {max}"),
    "tariff_interval": ("Checked every {sec:g} s", "Перевірка кожні {sec:g} с"),
    "tariff_available": ("<b>Available plans</b>", "<b>Доступні тарифи</b>"),
    "tariff_line": ("• {title}: up to {max} searches, checked every {sec:g} s",
                    "• {title}: до {max} пошуків, перевірка кожні {sec:g} с"),
    "btn_tariff_request": ("📩 Request a plan change", "📩 Запит на зміну тарифу"),
    "tariff_request_wait": ("The request has already been sent, wait for the administrator's reply.",
                            "Запит уже надіслано, зачекай відповіді адміністратора."),
    "btn_open_card": ("👤 Open card", "👤 Відкрити картку"),
    "tariff_request_admin": ("📩 <b>Plan change request</b>\n{name}{tag} · ID <code>{uid}</code>\nCurrent plan: {plan}",
                             "📩 <b>Запит на зміну тарифу</b>\n{name}{tag} · ID <code>{uid}</code>\nПоточний тариф: {plan}"),
    "tariff_request_sent": ("✅ Request sent to the administrator", "✅ Запит надіслано адміністратору"),

    # ---------- settings, language ----------
    "quiet_off": ("off", "вимкнено"),
    "settings": ("⚙️ <b>Settings</b>\n\n🌙 Quiet hours: <b>{quiet}</b>\nTime zone: {tz}\n"
                 "Notifications arrive silently during this time.\n\n🌐 Language: {language}",
                 "⚙️ <b>Налаштування</b>\n\n🌙 Тихі години: <b>{quiet}</b>\nЧасовий пояс: {tz}\n"
                 "У цей час сповіщення приходять без звуку.\n\n🌐 Мова: {language}"),
    "quiet_turn_off": ("Turn off", "Вимкнути"),
    "btn_language": ("🌐 Language", "🌐 Мова"),
    "lang_prompt": ("🌐 Choose a language:", "🌐 Обери мову:"),
    "lang_changed": ("✅ Language: English", "✅ Мова: українська"),

    # ---------- status ----------
    "status_title": ("📊 <b>Status</b>", "📊 <b>Стан</b>"),
    "status_plan": ("Plan: {title} · checked every {sec:g} s", "Тариф: {title} · перевірка кожні {sec:g} с"),
    "status_paused": ("⏸ paused", "⏸ на паузі"),
    "status_error": ("⚠️ error: {err} (for {ago} already)", "⚠️ помилка: {err} (вже {ago})"),
    "status_not_checked": ("⏳ not checked yet", "⏳ ще не перевірявся"),
    "status_checked": ("✅ checked {ago} ago", "✅ перевірено {ago} тому"),
    "status_line": ("{state} · mode: {mode}", "{state} · режим: {mode}"),

    # ---------- notifications (monitor) ----------
    "open_on_vinted": ("Open on Vinted", "Відкрити на Vinted"),
    "no_title": ("No title", "Без назви"),
    "price_total": ("(total {total})", "(разом {total})"),
    "overflow": ("⚠️ Too many new listings, I skipped some. Narrow your filters (brand, size, price, words) so nothing is lost.",
                 "⚠️ Нових оголошень забагато, частину я пропустив. Звузь фільтри (бренд, розмір, ціна, слова), щоб нічого не губити."),
    "tariff_expired": ("⌛ Your plan has expired, you have been switched to {free}.",
                       "⌛ Тариф закінчився, тебе переведено на {free}."),
    "tariff_expired_paused": ("Searches paused: {n} (limit of the free plan).", "Призупинено пошуків: {n} (ліміт безкоштовного тарифу)."),
    "tariff_expired_renew": ("To continue, open “{btn}” and send a request.", "Щоб продовжити, відкрий «{btn}» і надішли запит."),
    "admin_tariff_expired": ("⌛ The plan “{plan}” of user {uid} has expired.", "⌛ У користувача {uid} закінчився тариф «{plan}»."),
    "tariff_reminder": ("⏰ Your plan expires on {date}. To keep your speed and searches, open “{btn}” and send a renewal request.",
                        "⏰ Тариф закінчується {date}. Щоб не втратити швидкість і пошуки, відкрий «{btn}» і надішли запит на продовження."),
    "backup_caption": ("💾 Database backup · {when} · {kb:.0f} KB", "💾 Резервна копія бази · {when} · {kb:.0f} КБ"),
    "backup_too_big": ("💾 The backup was created on the server, but the file is too big for Telegram: {path}",
                       "💾 Копію створено на сервері, але файл завеликий для Telegram: {path}"),
    "alert_backup_failed": ("⚠️ Could not create a database backup: {err}", "⚠️ Не вдалося створити резервну копію бази: {err}"),
    "alert_recovered": ("✅ Recovered: {name} (was down for ~{down} s)", "✅ Відновилось: {name} (не працювало ~{down} с)"),
    "alert_failing": ("⚠️ A search has been failing for {sec} s\n{name}\nError: {error}\n\n"
                      "If all searches fail like this, Vinted may have changed its API.",
                      "⚠️ Пошук не працює вже {sec} с\n{name}\nПомилка: {error}\n\n"
                      "Якщо так у всіх пошуків, Vinted міг змінити API."),

    # ---------- messages to users from the admin side ----------
    "access_granted": ("✅ <b>Access granted!</b>\nPlan: {title} · up to {max} searches, checked every {sec:g} s.\n\n"
                       "Press “➕ New search” to start.",
                       "✅ <b>Доступ відкрито!</b>\nТариф: {title} · до {max} пошуків, перевірка кожні {sec:g} с.\n\n"
                       "Натисни «➕ Новий пошук», щоб почати."),
    "request_rejected": ("Unfortunately, your request was rejected.", "На жаль, заявку відхилено."),
    "access_closed_now": ("🚫 Access closed.", "🚫 Доступ закрито."),
    "access_reopened": ("✅ Access granted.", "✅ Доступ відкрито."),
    "plan_changed": ("💳 Your plan was changed: <b>{title}</b>", "💳 Твій тариф змінено: <b>{title}</b>"),
    "plan_changed_until": (" until {date}", " до {date}"),
    "plan_changed_limits": ("Up to {max} searches, checked every {sec:g} s.", "До {max} пошуків, перевірка кожні {sec:g} с."),
    "plan_changed_paused": ("Searches paused (over the limit): {n}.", "Призупинено пошуків (понад ліміт): {n}."),
    "plan_extended": ("✅ The plan “{title}” was extended until {date}.", "✅ Тариф «{title}» продовжено до {date}."),
    "admin_message": ("✉️ <b>Message from the administrator</b>\n\n{text}", "✉️ <b>Повідомлення від адміністратора</b>\n\n{text}"),

    # ---------- statistics ----------
    "pool_active": ("Proxies: {active} active of {total}", "Проксі: {active} активних з {total}"),
    "pool_banned": (" (disabled: {names})", " (відключені: {names})"),
    "pool_tail": (" · 429: {rl} · network failures: {net}", " · 429: {rl} · мережевих збоїв: {net}"),
    "st_title": ("📊 <b>Statistics</b>", "📊 <b>Статистика</b>"),
    "st_up": ("Uptime: {up} · check step: {interval:g} s", "Працює: {up} · крок перевірки: {interval:g} с"),
    "st_users": ("Users: {users} · pending: {pending} · blocked: {blocked}",
                 "Користувачів: {users} · заявок: {pending} · заблоковано: {blocked}"),
    "st_searches": ("Active searches: {n} (unique: {unique})", "Активних пошуків: {n} (унікальних: {unique})"),
    "st_sent": ("Sent: {sent} · queued: {queue} · dropped: {dropped}", "Надіслано: {sent} · у черзі: {queue} · пропущено: {dropped}"),
    "st_errors": ("Errors: {errors} · 429: {rl}", "Помилок: {errors} · 429: {rl}"),
    "st_db": ("Records in the database: {n}", "Записів у базі: {n}"),
    "st_speed_title": ("⚡ <b>Real speed</b> (last 30 s)", "⚡ <b>Реальна швидкість</b> (за 30 с)"),
    "st_rate": ("Checks per second: {v:.1f}", "Перевірок на секунду: {v:.1f}"),
    "st_latency": ("Duration of one check: {v}", "Час однієї перевірки: {v}"),
    "st_period": ("Interval of the fastest search: {fast} · average: {avg}",
                  "Інтервал найшвидшого пошуку: {fast} · середній: {avg}"),
    "st_delay_title": ("🕒 <b>Notification delay</b> (last {n})", "🕒 <b>Затримка сповіщень</b> (останні {n})"),
    "st_delay_age": ("Already on Vinted when found: {avg:.0f} s on average, max {max:.0f} s",
                     "На Vinted уже було при знаходженні: у середньому {avg:.0f} с, максимум {max:.0f} с"),
    "st_delay_bot": ("In the bot (queue + Telegram): {avg:.1f} s on average, max {max:.1f} s",
                     "У боті (черга + Telegram): у середньому {avg:.1f} с, максимум {max:.1f} с"),
    "st_traffic": ("📦 Traffic: {rate:.0f} KB/s · per day ≈ {day:.1f} GB · per 30 days ≈ {month:.0f} GB",
                   "📦 Трафік: {rate:.0f} КБ/с · за добу ≈ {day:.1f} ГБ · за 30 днів ≈ {month:.0f} ГБ"),
    "st_budget": (" (limit {budget:g} GB)", " (ліміт {budget:g} ГБ)"),
    "st_over": (" ⚠️ OVER THE LIMIT", " ⚠️ БІЛЬШЕ ЛІМІТУ"),
    "st_since_start": (" · since start: {mb:.0f} MB", " · від старту: {mb:.0f} МБ"),
    "st_html": ("Of that, “page” mode: {mb:.0f} MB ({pct:.0f}%)", "З них режим «сторінка»: {mb:.0f} МБ ({pct:.0f}%)"),
    "st_deep": ("🔎 Deep check of each search: once per {sec:.1f} s (see DEEP_MIN_INTERVAL)",
                "🔎 Глибока перевірка кожного пошуку: раз на {sec:.1f} с (див. DEEP_MIN_INTERVAL)"),

    # ---------- admin panel ----------
    "a_title": ("🛠 <b>Admin panel</b>", "🛠 <b>Адмін-панель</b>"),
    "a_btn_requests": ("📥 Requests ({n})", "📥 Заявки ({n})"),
    "a_btn_users": ("👥 Users", "👥 Користувачі"),
    "a_btn_plans": ("💳 Plans", "💳 Тарифи"),
    "a_btn_registration": ("🔐 Registration", "🔐 Реєстрація"),
    "a_btn_broadcast": ("📣 Broadcast", "📣 Розсилка"),
    "a_btn_stats": ("📊 Statistics", "📊 Статистика"),
    "a_btn_live": ("📡 Live state", "📡 Стан користувачів"),
    "a_btn_backup": ("💾 Backup", "💾 Резервна копія"),
    "a_btn_menu": ("🏠 Menu", "🏠 Меню"),
    "a_cancelled_again": ("Cancelled. Press the button again.", "Скасовано. Натисни кнопку ще раз."),
    "a_no_requests": ("📥 No new requests.", "📥 Нових заявок немає."),
    "a_requests_title": ("📥 <b>Access requests</b>", "📥 <b>Заявки на доступ</b>"),
    "a_user_not_found": ("User not found", "Користувача не знайдено"),
    "a_accepted": ("✅ {name} accepted.", "✅ {name} прийнято."),
    "a_accepted_alert": ("Accepted", "Прийнято"),
    "a_rejected": ("❌ {name} rejected.", "❌ {name} відхилено."),
    "a_rejected_alert": ("Rejected", "Відхилено"),
    "a_btn_card": ("👤 Card", "👤 Картка"),
    "a_btn_back_requests": ("📥 Requests", "📥 Заявки"),
    "a_users_title": ("👥 <b>Users</b> ({total})", "👥 <b>Користувачі</b> ({total})"),
    "status_active": ("active", "активний"),
    "status_pending": ("waiting for approval", "очікує схвалення"),
    "status_blocked": ("blocked", "заблокований"),
    "a_plan_expired": ("{title} (the term of the previous plan has ended)", "{title} (термін попереднього тарифу вийшов)"),
    "a_plan_until": ("{title} until {date}", "{title} до {date}"),
    "a_plan_forever": ("{title}, no expiry", "{title}, безстроково"),
    "a_user_card": ("👤 <b>{name}</b>{tag}\nID: <code>{uid}</code>\nStatus: {icon} {status}\nPlan: {plan}\n"
                    "Searches: active {active} of {max} (total {total})\nRegistered: {created}",
                    "👤 <b>{name}</b>{tag}\nID: <code>{uid}</code>\nСтатус: {icon} {status}\nТариф: {plan}\n"
                    "Пошуків: активних {active} з {max} (усього {total})\nРеєстрація: {created}"),
    "a_btn_ban": ("🚫 Block", "🚫 Заблокувати"),
    "a_btn_activate": ("✅ Activate", "✅ Активувати"),
    "a_btn_change_plan": ("💳 Change plan", "💳 Змінити тариф"),
    "a_btn_plus_days": ("➕ {n} days", "➕ {n} днів"),
    "a_btn_write": ("✉️ Write", "✉️ Написати"),
    "a_btn_to_list": ("⬅️ To the list", "⬅️ До списку"),
    "a_cannot_change_admin": ("An admin cannot be changed", "Адміна змінювати не можна"),
    "a_banned_alert": ("Blocked", "Заблоковано"),
    "a_activated_alert": ("Activated", "Активовано"),
    "a_plan_button": ("{title} · {max} searches · {sec:g} s", "{title} · {max} пошуків · {sec:g} с"),
    "a_choose_plan": ("💳 Choose a plan:", "💳 Обери тариф:"),
    "a_no_such_plan": ("No such plan", "Такого тарифу немає"),
    "a_plan_changed_alert": ("Plan changed", "Тариф змінено"),
    "a_days": ("{n} days", "{n} днів"),
    "a_forever": ("♾ No expiry", "♾ Безстроково"),
    "a_choose_term": ("⏱ For how long?", "⏱ На який термін?"),
    "a_bad_data": ("Invalid data", "Невірні дані"),
    "a_pick_paid_first": ("Choose a paid plan first.", "Спочатку вибери платний тариф."),
    "a_already_forever": ("The plan has no expiry already.", "Тариф уже безстроковий."),
    "a_extended_alert": ("Extended until {date}", "Продовжено до {date}"),
    "a_write_prompt": ("✉️ Write a message for {name}.\n/cancel: cancel", "✉️ Напиши повідомлення для {name}.\n/cancel: скасувати"),
    "a_sent": ("✅ Sent.", "✅ Надіслано."),
    "a_send_failed": ("❌ Could not send (the user may have blocked the bot).",
                      "❌ Не вдалося надіслати (користувач міг заблокувати бота)."),
    "a_plan_card": ("💳 <b>{title}</b> (<code>{name}</code>)\nActive-search limit: {max}\nCheck interval: {sec:g} s",
                    "💳 <b>{title}</b> (<code>{name}</code>)\nЛіміт активних пошуків: {max}\nІнтервал перевірки: {sec:g} с"),
    "a_btn_limit": ("🔢 Search limit", "🔢 Ліміт пошуків"),
    "a_btn_interval": ("⏱ Interval", "⏱ Інтервал"),
    "a_btn_plans_back": ("⬅️ Plans", "⬅️ Тарифи"),
    "a_plans_title": ("💳 <b>Plans</b>\nPress one to change its limit or speed.", "💳 <b>Тарифи</b>\nНатисни, щоб змінити ліміт або швидкість."),
    "a_plan_not_found": ("Plan not found", "Тариф не знайдено"),
    "a_prompt_limit": ("🔢 Send the new active-search limit (an integer from 1 to 1000).",
                       "🔢 Надішли новий ліміт активних пошуків (ціле число від 1 до 1000)."),
    "a_prompt_interval": ("⏱ Send the check interval in seconds (from 0.1 to 3600). A smaller value = faster, but more load.",
                          "⏱ Надішли інтервал перевірки в секундах (від 0.1 до 3600). Менше значення = швидше, але більше навантаження."),
    "a_prompt_title": ("✏️ Send the new plan name (up to 30 characters).", "✏️ Надішли нову назву тарифу (до 30 символів)."),
    "a_bad_value": ("❌ Invalid value, try again or /cancel.", "❌ Невірне значення, спробуй ще раз або /cancel."),
    "a_paused_over_limit": ("Searches paused over the new limit: {n}.", "Призупинено пошуків понад новий ліміт: {n}."),
    "reg_approval": ("📥 By request (you accept manually)", "📥 За заявками (ти приймаєш вручну)"),
    "reg_open": ("🔓 Open (instant access, the free plan)", "🔓 Відкрита (доступ одразу, безкоштовний тариф)"),
    "reg_closed": ("🔒 Closed (no new users)", "🔒 Закрита (нових не пускаємо)"),
    "a_reg_title": ("🔐 <b>Registration of new users</b>\nThe current mode is marked with a tick.",
                    "🔐 <b>Реєстрація нових користувачів</b>\nПоточний режим позначено галочкою."),
    "a_unknown_mode": ("Unknown mode", "Невідомий режим"),
    "a_broadcast_prompt": ("📣 Send the broadcast text for all active users.\n/cancel: cancel",
                           "📣 Надішли текст розсилки для всіх активних користувачів.\n/cancel: скасувати"),
    "a_broadcast_preview": ("📣 <b>Preview</b> (recipients: {n})\n\n{text}", "📣 <b>Попередній перегляд</b> (отримають: {n})\n\n{text}"),
    "a_btn_send_all": ("✅ Send to everyone", "✅ Надіслати всім"),
    "a_broadcast_lost": ("The broadcast text is lost, start again", "Текст розсилки втрачено, почни знову"),
    "a_sending_alert": ("Sending...", "Надсилаю..."),
    "a_sending": ("⏳ Sending the broadcast...", "⏳ Надсилаю розсилку..."),
    "a_broadcast_done": ("✅ Broadcast sent: {ok} of {total}.", "✅ Розсилку надіслано: {ok} з {total}."),
    "a_btn_refresh": ("🔄 Refresh", "🔄 Оновити"),
    "live_title": ("📡 <b>Live state of users</b> ({n})", "📡 <b>Стан користувачів</b> ({n})"),
    "live_user": ("👤 <b>{name}</b> · {plan} ({sec:g} s) · searches: {active}", "👤 <b>{name}</b> · {plan} ({sec:g} с) · пошуків: {active}"),
    "live_no_searches": ("no searches", "немає пошуків"),
    "live_more": ("  …{n} more", "  …ще {n}"),
    "status_not_checked_short": ("not checked yet", "ще не перевірявся"),
    "live_every": (" · once per {sec:.2f} s", " · раз на {sec:.2f} с"),
    "live_page_mode": (" 🐢 page", " 🐢 сторінка"),
    "live_ago": ("{ago} ago", "{ago} тому"),
    "a_backup_creating": ("Creating a backup...", "Створюю копію..."),
    "a_backup_failed": ("❌ Could not create a backup, see the server log.", "❌ Не вдалося створити копію, дивись логи сервера."),
    "lagtest_failed": ("The test failed: {err}", "Тест не вдався: {err}"),
    "lagtest_usage": ("Send the command with a link to a Vinted search where new listings appear often "
                      "(without colour and material):\n/lagtest https://www.vinted.pl/catalog?...",
                      "Надішли команду з ссилкою на пошук Vinted, де нові оголошення з'являються часто "
                      "(без кольору й матеріалу):\n/lagtest https://www.vinted.pl/catalog?..."),
    "lagtest_bad_link": ("The link did not work: {err}", "Ссилка не підійшла: {err}"),
    "lagtest_busy": ("A test is already running, wait for the result.", "Тест уже йде, дочекайся результату."),
    "lagtest_started": ("🧪 The test takes ≈4.5 min and a few MB of traffic. The result will arrive here.",
                        "🧪 Тест іде ≈4,5 хв. Це кілька МБ трафіку. Результат прийде сюди."),
}
