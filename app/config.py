# Pydantic-модели конфигурации и загрузчик YAML-файла.
# Валидирует все поля при старте и выдаёт понятные ошибки.

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, field_validator, model_validator

from core.types import LogLevel, Mode
from services.underage import MIN_ADULT_AGE


class ProxyConfig(BaseModel):
    """Настройки прокси для подключения к Telegram."""

    enabled: bool = False
    type: str = "socks5"
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""


class TelegramConfig(BaseModel):
    """Параметры подключения к Telegram API (один аккаунт)."""

    api_id: int
    api_hash: str
    phone: str = ""
    session: str = ""
    proxy: ProxyConfig = ProxyConfig()

    @field_validator("api_id")
    @classmethod
    def api_id_must_be_positive(cls, v: int) -> int:
        if v <= 0:
            msg = "api_id должен быть положительным числом"
            raise ValueError(msg)
        return v

    @field_validator("api_hash")
    @classmethod
    def api_hash_not_empty(cls, v: str) -> str:
        if not v.strip():
            msg = "api_hash не может быть пустым"
            raise ValueError(msg)
        return v


class TelegramAccountsConfig(BaseModel):
    """Один или несколько Telegram-аккаунтов.

    Принимает как явный список ``accounts``, так и одиночный словарь
    (обратная совместимость со старым форматом ``telegram: {api_id, ...}``).
    """

    accounts: list[TelegramConfig] = []

    @model_validator(mode="before")
    @classmethod
    def _coerce_accounts(cls, data: object) -> object:
        """Нормализует разные формы задания аккаунтов в ``{accounts: [...]}``.

        Args:
            data: Сырое значение поля ``telegram`` (dict / list / TelegramConfig).

        Returns:
            Словарь с ключом ``accounts`` или исходное значение.
        """
        if isinstance(data, TelegramConfig):
            return {"accounts": [data]}
        if isinstance(data, list):
            return {"accounts": data}
        if isinstance(data, dict):
            if "accounts" in data:
                return data
            if "api_id" in data:
                return {"accounts": [data]}
        return data


class AgeFilterConfig(BaseModel):
    """Настройки фильтра возраста."""

    min: int = 18
    max: int = 19

    @field_validator("min", "max")
    @classmethod
    def age_in_range(cls, v: int) -> int:
        # Только 18+ (владелец, 2026-12-26): меньшее значение в config.yaml
        # или с сайта не ошибка — граница поднимается до 18.
        if v > 100:
            msg = "Возраст должен быть не больше 100"
            raise ValueError(msg)
        return max(int(v), MIN_ADULT_AGE)

    @model_validator(mode="after")
    def max_not_below_min(self) -> "AgeFilterConfig":
        if self.max < self.min:
            self.max = self.min
        return self


class CityFilterConfig(BaseModel):
    """Настройки фильтра города.

    ``allowed`` — список разрешённых городов (нормализованные имена).
    Пустой список = городской фильтр выключен: анкеты из любого города
    проходят городскую проверку (CityRule её просто пропускает).
    """

    allowed: list[str] = []
    # Leo вместо города пишет расстояние («📍2 км») — это человек рядом.
    # При непустом ``allowed`` такая анкета проходит, если ≤ ``nearby_km``.
    nearby_km: int = 50


class FiltersConfig(BaseModel):
    """Фильтры для отбора анкет."""

    age: AgeFilterConfig = AgeFilterConfig()
    city: CityFilterConfig = CityFilterConfig()

    city_allowed: list[str] = []
    age_min: int = 18
    age_max: int = 19

    def model_post_init(self, __context: object) -> None:
        """Инициализирует compat-поля из основных."""
        if not self.city_allowed:
            self.city_allowed = self.city.allowed
        if self.age_min == 18 and self.age.max != 19:
            self.age_min = self.age.min
        if self.age_max == 19 and self.age.max != 19:
            self.age_max = self.age.max
        self.age_min = self.age.min
        self.age_max = self.age.max
        self.city_allowed = self.city.allowed
        # Только 18+: compat-поля тоже не ниже 18.
        self.age_min = max(self.age_min, MIN_ADULT_AGE)
        self.age_max = max(self.age_max, self.age_min)


class LikeActionConfig(BaseModel):
    """Настройка первого шага лайка (отправка ❤️).

    Отдельная от ``like_message``: ❤️ (первый шаг цепочки «Берем)») и само
    сообщение — независимо включаемые возможности (принцип «Decision !=
    Action»). Голого лайка без сообщения не существует: если выключен любой
    из двух флагов (этот или ``like_message``) — лайк не отправляется вовсе.
    """

    enabled: bool = True


class LikeMessageConfig(BaseModel):
    """Настройка действия «LIKE + initial message» (❤️ + «Берем)»).

    Отдельная от ``like``: отправка сообщения после успешного ❤️ — своя
    возможность. Отправляется только если включена и ``like``, и ``like_message``.

    ``text`` — одно сообщение (строка) или пул вариантов (список строк);
    при каждом запуске цепочки выбирается случайный вариант из пула.
    """

    enabled: bool = True
    #: Текст(ы) начального сообщения после лайка: строка или список строк.
    text: str | list[str] = "Берем)"

    @field_validator("text")
    @classmethod
    def text_must_be_str_or_list(cls, v: str | list[str]) -> list[str]:
        """Нормализует text к списку строк (str → [str])."""
        if isinstance(v, str):
            return [v]
        return list(v)


class CaptchaConfig(BaseModel):
    """Настройки «памяти капч» (Stage 7.6).

    Капчу Leo, ответ на которую бот уже выучил (таблица ``captcha_memory``),
    он пробивает автоматически. Неизвестную капчу — выводит в блок
    «Капчи ждут ответа» на главном экране (``/``): владелец пишет ответ,
    бот запоминает его и в следующий раз отвечает сам.

    ``fallback_press_last`` (по умолчанию ВКЛ, владелец 2026-11-01): на
    НЕизвестную капчу бот сам жмёт последнюю (правую) обычную кнопку и
    запоминает её как ответ; ``false`` — капча ждёт ответа на сайте.
    """

    #: Включить капча-память (поиск ответа в БД + вывод неизвестных на сайт).
    enabled: bool = True
    #: Автоматически отвечать на ИЗВЕСТНЫЕ капчи (из памяти).
    auto_answer: bool = True
    #: На НЕизвестную капчу нажимать последнюю обычную кнопку (и запомнить).
    fallback_press_last: bool = True


class MatchGreetingConfig(BaseModel):
    """Приветствие девушке после взаимного лайка («Начинай общаться 👉 …»).

    Вместо текста по умолчанию из ссылки Leo («Привет! Я с Дайвинчика ✨»)
    бот сам пишет ей в личку — только стикер из набора ``sticker_set``.
    Всем девушкам со взаимной симпатией: и когда лайкнул бот, и когда
    владелец сам (в т.ч. в OBSERVE), с того аккаунта, где случился матч.
    Один раз на девушку и аккаунт; если переписка уже есть — не пишет.
    """

    enabled: bool = True
    #: Режимы, в которых приветствие уходит (по умолчанию — все).
    modes: list[str] = ["OBSERVE", "SEMI_AUTO", "AUTO"]
    #: Короткое имя набора (t.me/addstickers/<имя>).
    sticker_set: str = "Flame"
    #: Какой стикер брать: первый, чей эмодзи есть в списке (по порядку).
    sticker_emojis: list[str] = ["👋", "🔥"]
    #: Явный номер стикера в наборе (0 — первый); -1 — выбирать по эмодзи.
    sticker_index: int = -1


class ChatFoldersConfig(BaseModel):
    """Папки Telegram для чатов девушек (владелец, 2026-11-04).

    New — вышла из автоматики, Active — общение устоялось, 50/50 — не идёт,
    но удалять жалко, Auto — ведёт бот. Бот ищет папки по названию (нет —
    создаёт), раскладывает чаты по ``services/chat_folders.py``; чат, который
    владелец перенёс сам, больше не трогает.
    """

    enabled: bool = True
    #: Названия папок (до 12 символов — лимит Telegram).
    new: str = "New"
    active: str = "Active"
    fifty: str = "50/50"
    auto: str = "Auto"
    #: Папка заблокировавших нас (эвристика по статусу и фото, 2026-11-07).
    blocked: str = "ЧС"
    #: Активные чаты Auto бот глушит сам (папка глушит только текущих
    #: участников), при выходе из Auto звук возвращает.
    mute_auto: bool = True
    #: Проверка «заблокировала»: раз в ``block_check_hours`` на чат,
    #: не больше ``block_check_batch`` чатов за проход.
    check_blocked: bool = True
    block_check_hours: float = 6.0
    block_check_batch: int = 50
    #: Active: она писала в столько разных дней и молчит меньше
    #: ``silence_hours``; молчит дольше (или не писала) — 50/50.
    active_days: int = 3
    silence_hours: float = 48.0
    #: Последнее сообщение наше, она не отвечает столько часов → 50/50.
    unanswered_hours: float = 24.0
    #: Auto: привет без ответа считается «бот ведёт» столько часов
    #: (после «АЛООО» — до конца ожидания).
    bot_wait_hours: float = 72.0
    #: Местное время для подсчёта дней (Питер — +3).
    utc_offset_hours: float = 3.0
    #: Лимит чатов в папке у Telegram (без Premium — 100, с Premium — 200).
    max_chats_per_folder: int = 100


class MatchIntroConfig(BaseModel):
    """Начало знакомства после ответа девушки (автопереписка, режим AUTO).

    Бот отправил ей стикер-привет; когда она ответила, через ``delay_min``
    минут он пересылает ей её же анкету из чата Leo и закрепляет её у обоих
    (``pin``). Один раз на девушку и аккаунт. Только в режимах ``modes``.
    """

    enabled: bool = True
    #: Режимы, в которых бот ведёт переписку сам (по умолчанию — только AUTO).
    modes: list[str] = ["AUTO"]
    #: Через сколько минут после её первого ответа слать анкету.
    delay_min: float = 30.0
    #: Закреплять анкету в чате у обоих.
    pin: bool = True
    #: Сверка «ответила ли» по истории чата (если событие пропущено при
    #: рестарте) — только для приветствий не старше этого срока.
    reply_check_hours: float = 72.0
    #: Шапка её карточки «Кому-то понравилась твоя анкета (и ещё N)» — при
    #: отправке ей N заменяется случайным числом из [min, max] (владелец,
    #: 2026-11-04: «накрутить лайки»). Пусто — шапка как у Leo.
    liked_count: list[int] = [20, 30]
    #: Все чаты девушек — в архиве Telegram (один раз на чат; вынул сам —
    #: бот обратно не кладёт), общение — через папки ``folders``
    #: (владелец, 2026-11-04; ``collectors/chat_folders.py``).
    archive_bot_chats: bool = True
    folders: ChatFoldersConfig = ChatFoldersConfig()


class MatchScriptTexts(BaseModel):
    """Фразы сценария знакомства (несколько вариантов — бот берёт случайный,
    номер варианта пишется в ``match_dialogs.script_variant`` для сравнения)."""

    #: Она спросила «что это / зачем» про пересланную анкету.
    card_here: list[str] = ["Это ты) Закрепил чтоб знать с кем общаюсь 🤷‍♂️"]
    #: «А зачем закрепил?» (владелец, 2026-11-03).
    pin_why: list[str] = ["Это ты) Закрепил чтоб знать с кем общаюсь 🤷‍♂️"]
    #: «Много с кем общаешься, чтобы не перепутать?»
    convenient: list[str] = ["Это так-то удобно"]
    #: «Мы знакомы?» / «кто ты?» до анкеты (после стикера) — до карточки.
    know_before: list[str] = ["Лайкнули друг друга в Дайвинчике)"]
    #: «Мы знакомы?» / «кто ты?» после анкеты.
    know_after: list[str] = ["Пока нет, лайкнули друг друга в Дайвинчике)"]
    #: «Что значит берём? / куда берём?» (про «Берем)» из лайка) — до и после
    #: анкеты; один раз, повтор вопроса — владельцу (владелец, 2026-11-10).
    taking: list[str] = ["Анкета понравилась, вот и беру)"]
    #: Молчит / не спрашивает про анкету.
    tell_me: list[str] = ["Рассказывайте, дамочка"]
    #: «Я не дамочка».
    who_then: list[str] = ["А кто? Парнишка?"]
    #: «О чём? / Что?» после «Рассказывайте».
    about_what: list[str] = ["О себе конечно"]
    #: Молчит сутки после стикера-привета или после «Рассказывайте» —
    #: «будильник» вечером (``wake_up_hour``).
    wake_up: list[str] = ["АЛООО ПРОСЫПАЕМСЯ"]


class MatchScriptConfig(BaseModel):
    """Сценарий знакомства после анкеты с закрепом (режим AUTO).

    Бот отвечает её фразами по веткам схемы владельца; на концах веток и на
    ответах не по сценарию переписка передаётся владельцу (уведомление).
    Грубость / «не пиши» — чат удаляется. См. ``collectors/match_script.py``.
    """

    enabled: bool = True
    modes: list[str] = ["AUTO"]
    #: Молчит столько минут после анкеты → «Рассказывайте, дамочка»
    #: (схема владельца 2026-11-02: сутки).
    silence_min: float = 1440.0
    #: Молчит столько часов после стикера-привета или «Рассказывайте» →
    #: «АЛООО ПРОСЫПАЕМСЯ»; столько же после него → бот больше не пишет.
    give_up_hours: float = 24.0
    #: «АЛООО ПРОСЫПАЕМСЯ» — только в окно [час, час + ширина) местного
    #: времени: ближайшие 22:00 после суток тишины.
    wake_up_hour: int = 22
    wake_up_window_hours: int = 2
    #: Пауза перед ответом на её сообщение, секунды [от, до] (случайно).
    reply_delay_sec: list[float] = [60.0, 180.0]
    #: Ночью (местное время, [с, до) часов) бот не пишет по таймеру молчания.
    quiet_hours: list[int] = [1, 9]
    #: Смещение местного времени от UTC (Питер — +3).
    utc_offset_hours: float = 3.0
    #: Удалять чат и у неё (revoke). По умолчанию — у обоих (2026-10-30).
    delete_for_both: bool = True
    #: Молчит и после «АЛООО» на стикер-привет → чат удаляется только у
    #: владельца (владелец, 2026-11-04).
    delete_silent_chat: bool = True
    #: «а твою анкету можно?» → переслать ей анкету владельца из чата Leo
    #: (карточка после сообщения ``own_card_marker``, его шлёт Leo на «Моя
    #: анкета»); не нашлась — переписка владельцу (владелец, 2026-11-07).
    send_own_card: bool = True
    own_card_marker: str = "Так выглядит твоя анкета"
    texts: MatchScriptTexts = MatchScriptTexts()


class DialogLogConfig(BaseModel):
    """Журнал переписок с девушками после взаимного лайка (сбор данных).

    Все сообщения в личке с каждой девушкой-матчем (её, владельца, бота)
    пишутся в ``dialog_messages``; на сайте — страница ``/dialogs``. На
    действия бота не влияет. ``sync`` — сверка с историей Telegram (пропуски
    и старые переписки).
    """

    enabled: bool = True
    sync: bool = True


class AccountControls(BaseModel):
    """Два независимых переключателя аккаунта (шапка сайта).

    ``scroll`` — автоскроллинг ленты Leo: бот сам ставит ❤️/👎 и листает
    дальше (бывший SEMI_AUTO). ``auto`` — автопереписка с девушкой в личке
    после взаимного лайка (``match_intro``). Оба выключены — наблюдение
    (бывший OBSERVE). Стикер-привет после матча от них не зависит
    (``match_greeting.modes``).
    """

    scroll: bool = False
    auto: bool = False

    @classmethod
    def from_mode(cls, mode: "Mode | str") -> "AccountControls":
        """Старый режим → переключатели: SEMI_AUTO = скроллинг, AUTO = оба."""
        value = mode.value if isinstance(mode, Mode) else str(mode)
        return cls(scroll=value in ("SEMI_AUTO", "AUTO"), auto=value == "AUTO")

    @property
    def mode(self) -> "Mode":
        """Режим движка ленты (он знает только про скроллинг)."""
        return Mode.SEMI_AUTO if self.scroll else Mode.OBSERVE

    @property
    def legacy_mode(self) -> "Mode":
        """Ближайший старый режим (для project.mode и логов)."""
        if self.scroll and self.auto:
            return Mode.AUTO
        return Mode.SEMI_AUTO if self.scroll else Mode.OBSERVE


def account_controls_from_raw(raw: dict, session: str) -> AccountControls:
    """Переключатели аккаунта из сырого YAML (сайт читает конфиг без валидации).

    Порядок: ``auto_actions.account_controls`` → устаревший
    ``auto_actions.account_modes`` → у основного аккаунта ``project.mode`` →
    всё выключено.
    """
    auto_actions = (raw or {}).get("auto_actions") or {}
    controls = auto_actions.get("account_controls") or {}
    if session in controls and isinstance(controls[session], dict):
        entry = controls[session]
        return AccountControls(
            scroll=bool(entry.get("scroll")), auto=bool(entry.get("auto")),
        )
    modes = auto_actions.get("account_modes") or {}
    if session in modes:
        return AccountControls.from_mode(modes[session])
    if not session or session == auto_actions.get("account_session", ""):
        return AccountControls.from_mode(
            ((raw or {}).get("project") or {}).get("mode") or "OBSERVE"
        )
    return AccountControls()


class AutoActionsConfig(BaseModel):
    """Настройки авто-действий (Stage 7, SEMI_AUTO).

    Включает отправку ❤️/👎 на анкеты с решением LIKE/DISLIKE. Работает
    только когда ``project.mode >= SEMI_AUTO`` и аккаунт указан в
    ``account_session``. Rate-limiter — интервальный (6/мин по умолчанию),
    без жёсткого дневного лимита (пользователь контролирует вручную).
    """

    enabled: bool = False
    # Сессия аккаунта, от имени которого шлём действия (например "dvai_2").
    account_session: str = ""
    # Переключатели каждого аккаунта ({session: {scroll, auto}}): скроллинг
    # ленты и автопереписка включаются независимо, у каждого аккаунта свои.
    # Нет записи → у основного (account_session) из project.mode, у остальных
    # всё выключено. См. AppConfig.controls_for / persist_account_controls.
    account_controls: dict[str, AccountControls] = {}
    # Перенаправление лички ({session: другой session}): матч на аккаунте
    # session (например, он в спам-блоке) → стикер-привет и автопереписка
    # идут с другого аккаунта. Кнопка-стрелка в шапке сайта.
    account_redirects: dict[str, str] = {}
    # Устаревшее (режим на аккаунт, 2026-10-29 до переключателей): только чтение.
    account_modes: dict[str, Mode] = {}
    # Интервал между действиями в секундах. Держим МАЛЫМ (по умолчанию 2 с):
    # Leo показывает одну карточку и принимает ❤️/👎 только пока она на экране,
    # а ленту листает САМА (~каждые 2–10 с). При 10 с реакция уезжала на
    # 1–3 карточки вперёд (прод: 54 промаха из 60). Точность страхует гейт
    # AutoActionEngine.is_stale_card — устаревшую карточку мы не трогаем.
    interval_sec: float = 2.0
    # Chat ID для уведомлений (user_id владельца). Если >0 — уведомления идут
    # именно туда. Если 0 — авто-режим: уведомление шлётся на «другой» аккаунт
    # из списка (тот, что не является авто-аккаунтом), т.е. с Бармалея на
    # Меланхолика и обратно. Пересылается карточка анкеты + причина.
    notify_chat_id: int = 0
    # Сообщения владельцу в Telegram (пересылки анкет, причины, служебные,
    # «Ошибка бота»). Выключено по умолчанию (владелец, 2026-11-01): аккаунты
    # не пишут друг другу ничего — всё видно на сайте, а лишние отправки
    # упирали аккаунт в FloodWait. Ответы ControlBot на /команды не зависят.
    notify_telegram: bool = False
    # Карточка «Ты понравился N девушке, показать её?» (владелец, 2026-11-03):
    # бот сам жмёт «Показать», её анкету оценивает как обычную, лайк → матч →
    # привет и сценарий; лента не встаёт. False — старое поведение: стоп
    # скроллинга до «Продолжить» на сайте.
    auto_show_likes: bool = True
    # Пересылать ли владельцу анкеты, которым бот поставил 👎. При живой ленте
    # это пересылка + текст каждые ~2 с (шум и лишние вызовы API — риск
    # FloodWait). Лайки и «нужно твоё решение» (REVIEW) приходят всегда.
    notify_dislikes: bool = True
    #: Отдельная настройка «LIKE» (❤️).
    like: LikeActionConfig = LikeActionConfig()
    #: Отдельная настройка «LIKE + сообщение» (❤️ + «Берем)»).
    like_message: LikeMessageConfig = LikeMessageConfig()
    #: Память капч: авто-ответ на известные, вывод неизвестных на сайт.
    captcha: CaptchaConfig = CaptchaConfig()
    #: Стикер-приветствие девушке после взаимного лайка.
    match_greeting: MatchGreetingConfig = MatchGreetingConfig()
    #: Её ответ на привет → через 30 мин её анкета + закреп (режим AUTO).
    match_intro: MatchIntroConfig = MatchIntroConfig()
    #: После анкеты — сценарий знакомства по веткам (режим AUTO).
    match_script: MatchScriptConfig = MatchScriptConfig()
    #: Журнал переписок с матчами (страница сайта /dialogs).
    dialog_log: DialogLogConfig = DialogLogConfig()

    @field_validator("interval_sec")
    @classmethod
    def interval_positive(cls, v: float) -> float:
        if v < 0:
            msg = "interval_sec не может быть отрицательным"
            raise ValueError(msg)
        return v


class ControlConfig(BaseModel):
    """Настройки управляющего Telegram-бота (Stage 7.5).

    ``allowed_user_ids`` — только этим user_id разрешено отправлять команды
    (по умолчанию собственный account-id оператора 8525808108).
    ControlBot регистрируется на всех ``telegram.accounts``.
    """

    enabled: bool = False
    # Разрешённые user_id (команды принимаются только от них).
    allowed_user_ids: list[int] = [8525808108]


class ManualReviewConfig(BaseModel):
    """Настройки ручного ревью анкет REVIEW (Stage 8).

    Когда детерминированный scoring выдаёт REVIEW (не хватает информации/не
    уверен), бот НЕ действует сам: уведомляет владельца, что нужно его решение,
    и ждёт ручного действия в Дайвинчике (❤️/👎/сообщение с того же аккаунта,
    под которым слушает collector). Пойманное ручное действие привязывается к
    REVIEW-анкете и дописывается в файл.

    ``file`` — путь к файлу журнала; ``format`` — ``json`` (по умолчанию) или
    ``md`` (Markdown-таблица/список). ``enabled`` гейтит и запись, и
    «ждать ручное действие» на REVIEW.
    """

    enabled: bool = False
    # Путь к файлу журнала ручных решений.
    file: str = "data/reviews/review_log.json"
    # Формат записи: json | md.
    format: str = "json"

    @field_validator("format")
    @classmethod
    def format_valid(cls, v: str) -> str:
        if v not in {"json", "md"}:
            msg = f"format должен быть json или md, получено: {v}"
            raise ValueError(msg)
        return v


class PhotoCheckConfig(BaseModel):
    """Проверка фото анкеты на сигареты/вейп/алкоголь (CLIP локально, без сети).

    Правило владельца: сигарета или алкоголь на фото → сразу 👎. Проверяются
    ТОЛЬКО анкеты, которые бот собирается лайкнуть (остальные и так получают
    👎), поэтому лента не замедляется. Пороги строгие: zero-shot CLIP уверенно
    ловит только явные случаи, а ложный скип = потерянная подходящая анкета
    (офлайн-проверка 2026-10-22: при этих порогах ~4 из 5 срабатываний верные).
    Нужны пакеты ``torch`` и ``open_clip_torch`` (requirements-ml.txt); без них
    проверка выключается с предупреждением в логе.
    """

    enabled: bool = False
    # Вероятность класса «курит/вейп/кальян», выше которой — скип.
    smoke_threshold: float = 0.99
    # Вероятность класса «алкоголь», выше которой — скип.
    alcohol_threshold: float = 0.97
    # Сколько фото карточки (альбома) проверять максимум.
    max_photos: int = 4
    # Потоков CPU для torch (сервер общий — не занимаем все ядра).
    threads: int = 4


class FriendsConfig(BaseModel):
    """Режим «кенты»: аккаунт ищет парней-друзей, а не девушек.

    На аккаунте ``account_session``: свои фильтры (возраст/город) и правила
    (``preferences_file``), встроенные «девичьи» признаки H/P и фото-модель
    не работают; лайк — 💌 с ``like_message``; после матча бот никому не
    пишет (только журнал + уведомление владельцу). Анкеты помечаются
    ``profiles.audience = 'friends'`` и не идут в /rate и фото-модель.
    """

    enabled: bool = False
    account_session: str = ""
    preferences_file: str = "config/preferences_friends.yaml"
    filters: FiltersConfig = FiltersConfig(
        age=AgeFilterConfig(min=18, max=25),
        city=CityFilterConfig(allowed=["Санкт-Петербург"]),
    )
    like_message: list[str] = ["Здарова! Го знакомиться 🤝"]

    @field_validator("like_message", mode="before")
    @classmethod
    def _text_to_list(cls, v: object) -> object:
        if isinstance(v, str):
            return [v]
        return v

    def is_friends(self, session: str | None) -> bool:
        """Аккаунт ``session`` — в режиме «кенты»."""
        return bool(
            self.enabled and self.account_session
            and session == self.account_session
        )


class PhotoTasteConfig(BaseModel):
    """Модель вкуса владельца по фото (services/photo_taste.py) — ТЕНЕВОЙ режим.

    Для каждой новой анкеты в фоне считается score «во вкусе ли» и зона
    LIKE/REVIEW/DISLIKE; результат пишется в photo_scores и на действия бота
    не влияет — его сравнивают с решениями владельца, прежде чем включать.
    Веса — JSON (``model_path``), обучены на разметке /rate; в git не лежат.
    CLIP общий с photo_check (``photo_check.threads``).
    """

    enabled: bool = False
    model_path: str = "data/ml/taste_model.json"
    # shadow — только пишет вердикт (photo_scores), действия не меняет;
    # decide — решает лайк сам (после текстовых запретов): верхние like_share
    # анкет по вкусу → LIKE, остальные → DISLIKE (одобрено владельцем 2026-10-23).
    mode: str = "shadow"
    # Доля анкет, которые лайкаем в режиме decide (0.20 = верхние 20% по вкусу).
    like_share: float = 0.20
    # Сколько фото карточки (альбома) учитывать (CLIP на CPU ~1.5 с на фото).
    max_photos: int = 3
    # Сколько карточек может ждать фонового расчёта; лишние пропускаются,
    # чтобы очередь не росла при быстром листании.
    max_pending: int = 20
    # Фоновый досчёт старых анкет (вердикт + отпечаток фото для переобучения):
    # фото из кэша media/ или скачиваются аккаунтом-получателем.
    backfill: bool = True
    # Пауза между анкетами досчёта (не грузим Telegram и CPU).
    backfill_pause_sec: float = 2.0

    @field_validator("mode")
    @classmethod
    def mode_valid(cls, v: str) -> str:
        v = (v or "shadow").strip().lower()
        if v not in {"shadow", "decide"}:
            msg = f"photo_taste.mode должен быть shadow или decide, получено: {v}"
            raise ValueError(msg)
        return v

    @property
    def decides(self) -> bool:
        """Модель вкуса сама решает лайк (а не только пишет теневой вердикт)."""
        return self.enabled and self.mode == "decide"


class DecisionConfig(BaseModel):
    """Версия детерминированного скоринга (пишется в каждое решение)."""

    scoring_version: str = "deterministic-v2"


class AIConfig(BaseModel):
    """Настройки scoring-решения (детерминированный, Stage 8)."""

    decision: DecisionConfig = DecisionConfig()


class LoggingConfig(BaseModel):
    """Настройки логирования."""

    level: LogLevel = LogLevel.INFO


class ProjectConfig(BaseModel):
    """Общие настройки проекта."""

    mode: Mode = Mode.OBSERVE


class DvinchikConfig(BaseModel):
    """Настройки определения Дайвинчика."""

    chat_id: int = 1234060895


class SourcesConfig(BaseModel):
    """Allowlist источников, из которых принимаются сообщения.

    Если список пуст, разрешённым считается только dvinchik.chat_id
    (см. AppConfig.model_post_init).
    """

    allowed_chat_ids: list[int] = []


class NektoConfig(BaseModel):
    """Вкладка «Некто» (nekto.me, только 18+): браузер на сервере + подсказки.

    По умолчанию выключена. Сайт читает раздел ``nekto`` из config.yaml сам
    (web/blueprints/nekto.py); модель — для проверки и документации.
    """

    enabled: bool = False
    headless: bool = True


class AppConfig(BaseModel):
    """Корневая модель конфигурации приложения."""

    telegram: TelegramAccountsConfig
    project: ProjectConfig = ProjectConfig()
    nekto: NektoConfig = NektoConfig()
    dvinchik: DvinchikConfig = DvinchikConfig()
    sources: SourcesConfig = SourcesConfig()
    filters: FiltersConfig = FiltersConfig()
    ai: AIConfig = AIConfig()
    auto_actions: AutoActionsConfig = AutoActionsConfig()
    control: ControlConfig = ControlConfig()
    manual_review: ManualReviewConfig = ManualReviewConfig()
    photo_check: PhotoCheckConfig = PhotoCheckConfig()
    photo_taste: PhotoTasteConfig = PhotoTasteConfig()
    friends: FriendsConfig = FriendsConfig()
    logging: LoggingConfig = LoggingConfig()

    def model_post_init(self, __context: object) -> None:
        """Seeds sources.allowed_chat_ids из dvinchik.chat_id, если список пуст."""
        if not self.sources.allowed_chat_ids and self.dvinchik.chat_id:
            self.sources.allowed_chat_ids = [self.dvinchik.chat_id]

    @classmethod
    def load(cls, path: Path) -> AppConfig:
        """Загружает и валидирует YAML-конфиг.

        Args:
            path: Путь к YAML-файлу конфигурации.

        Returns:
            Валидированный AppConfig.

        Raises:
            FileNotFoundError: Если файл не найден.
            ValueError: Если конфиг невалиден.
        """
        if not path.exists():
            msg = f"Файл конфигурации не найден: {path}"
            raise FileNotFoundError(msg)

        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        if raw is None:
            msg = "Файл конфигурации пуст"
            raise ValueError(msg)

        try:
            return cls(**raw)
        except Exception as e:
            msg = f"Ошибка валидации конфигурации: {e}"
            raise ValueError(msg) from e

    def persist_mode(self, path: Path, mode: "Mode") -> None:
        """Сохраняет project.mode в YAML-файл (без перезаписи остального).

        Используется ControlBot для персистентного переключения режима,
        который переживает restart приложения.
        """
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        project = raw.get("project") or {}
        project["mode"] = mode.value
        raw["project"] = project
        # Переключатели основного аккаунта могли уже лежать в account_controls —
        # держим в синхроне, иначе controls_for() вернул бы старое значение.
        primary = self.auto_actions.account_session
        new = AccountControls.from_mode(mode)
        auto_actions = raw.get("auto_actions") or {}
        controls = auto_actions.get("account_controls")
        if primary and isinstance(controls, dict) and primary in controls:
            controls[primary] = new.model_dump()
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        self.project.mode = mode
        if primary and primary in self.auto_actions.account_controls:
            self.auto_actions.account_controls[primary] = new

    def controls_for(self, session: str) -> AccountControls:
        """Переключатели аккаунта ``session`` (скроллинг / авто)."""
        if session in self.auto_actions.account_controls:
            return self.auto_actions.account_controls[session].model_copy()
        if session in self.auto_actions.account_modes:
            return AccountControls.from_mode(self.auto_actions.account_modes[session])
        if not session or session == self.auto_actions.account_session:
            return AccountControls.from_mode(self.project.mode)
        return AccountControls()

    def mode_for(self, session: str) -> "Mode":
        """Ближайший старый режим аккаунта (OBSERVE / SEMI_AUTO / AUTO)."""
        return self.controls_for(session).legacy_mode

    def persist_account_controls(
        self, path: Path, session: str, controls: AccountControls,
    ) -> None:
        """Сохраняет переключатели аккаунта в ``auto_actions.account_controls``.

        Для основного аккаунта заодно пишет ``project.mode`` (ближайший старый
        режим) — его читают старые места (ControlBot /status, логи).
        """
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        auto_actions = raw.get("auto_actions") or {}
        stored = dict(auto_actions.get("account_controls") or {})
        stored[session] = controls.model_dump()
        auto_actions["account_controls"] = stored
        legacy = auto_actions.get("account_modes")
        if isinstance(legacy, dict):
            legacy.pop(session, None)
            if not legacy:
                auto_actions.pop("account_modes", None)
        raw["auto_actions"] = auto_actions
        if session == self.auto_actions.account_session:
            project = raw.get("project") or {}
            project["mode"] = controls.legacy_mode.value
            raw["project"] = project
            self.project.mode = controls.legacy_mode
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        self.auto_actions.account_controls[session] = controls.model_copy()
        self.auto_actions.account_modes.pop(session, None)

    def persist_account_redirect(
        self, path: Path, session: str, target: str,
    ) -> None:
        """Сохраняет перенаправление лички аккаунта ``session`` на ``target``.

        Пустой ``target`` — перенаправление снято (запись удаляется).
        """
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        auto_actions = raw.get("auto_actions") or {}
        stored = dict(auto_actions.get("account_redirects") or {})
        if target and target != session:
            stored[session] = target
        else:
            stored.pop(session, None)
        if stored:
            auto_actions["account_redirects"] = stored
        else:
            auto_actions.pop("account_redirects", None)
        raw["auto_actions"] = auto_actions
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        self.auto_actions.account_redirects = {
            str(k): str(v) for k, v in stored.items()
        }

    def persist_friends_account(self, path: Path, session: str) -> None:
        """Режим «кенты» на аккаунте ``session`` (пусто — у всех девушки).

        Кенты — только на одном аккаунте: включение на другом снимает
        с прежнего. Остальные поля ``friends`` (фильтры, тексты) не трогает.
        """
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        friends = raw.get("friends") or {}
        friends["enabled"] = bool(session)
        friends["account_session"] = session
        raw["friends"] = friends
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        self.friends.enabled = bool(session)
        self.friends.account_session = session

    def persist_account_session(self, path: Path, session: str) -> None:
        """Сохраняет auto_actions.account_session в YAML-файл.

        Используется при переключении авто-аккаунта (с кого шлём ❤️/👎
        в чат Leo) через Веб-панель: переживает restart.
        """
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        auto_actions = raw.get("auto_actions") or {}
        auto_actions["account_session"] = session
        raw["auto_actions"] = auto_actions
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        self.auto_actions.account_session = session
