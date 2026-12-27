# Авто-действия (Stage 7, SEMI_AUTO): реакция «💌 📹 🎤»(лайк)/👎 на анкеты.
# Telegram-bound слой — работает только здесь (имеет доступ к клиентам).
# Решение (LIKE/DISLIKE/REVIEW) принимает DecisionService; этот модуль лишь
# выполняет действие (лайк — композер + «Берем)», дизлайк — 👎) от имени
# настроенного аккаунта. ❤️ больше НЕ шлём: он упирается в дневной лимит Leo.

from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime, timedelta, timezone
from collections.abc import Callable
from typing import TYPE_CHECKING

from loguru import logger
from rich.console import Console
from telethon.errors import FloodWaitError
from rich.panel import Panel
from rich.table import Table

from collectors.match_greeter import flood_pause_sec
from core.types import Mode
from models.action import ActionPolicy
from models.decision import AIDecision
from services.action_policy import ActionPolicyResolver
from services.reason_labels import describe_reasons

if TYPE_CHECKING:
    from telethon import TelegramClient

    from app.config import AutoActionsConfig
    from database.database import Database

#: Запас к сроку FloodWait уведомлений (сек).
NOTIFY_FLOOD_EXTRA_SEC: float = 5.0
#: Сколько служебных уведомлений копить на время FloodWait (старые выпадают).
NOTIFY_BACKLOG_MAX: int = 20


console = Console(force_terminal=True)

# Текст команд Дайвинчика (реверс механики):
LIKE_TEXT: str = "\u2764\ufe0f"      # ❤️ — лайк
DISLIKE_TEXT: str = "\U0001F44E"     # 👎 — дизлайк
# Открытие композера у карточки Дайвинчика — текстом ВСЕЙ строки кнопок
# «💌 📹 🎤»: по прод-логам (tm=722860, 722895) именно такая отправка
# открывала композер, на который Leo отвечал «Отправь текст, видео или
# голосовое(до 15сек)». Одиночный «💌» Leo не распознаёт.
MESSAGE_BUTTON_TEXT: str = "\U0001F48C \U0001F4F9 \U0001F3A4"
# Маркеры композера Leo («Отправь текст…»): по ним цепочка LIKE_AND_MESSAGE
# (§30) досылает «Берем)». Сравнение регистронезависимое.
MESSAGE_PROMPT_MARKERS: tuple[str, ...] = (
    "отправь текст",
    "отправьте текст",
    "видео или голосовое",
)

# Дневной лимит ❤️ у Leo: когда он отвечает «Слишком много ❤️ за сегодня»,
# лайки исчерпаны до ближайших 07:00 (см. _compute_like_limit_reset). Состояние
# хранится в app_state и переживает рестарт. Лимит у КАЖДОГО аккаунта свой:
# ключ ``likes_exhausted_until:<account_session>`` (без сессии — общий ключ).
# Раньше ключ был один на всех — лимит dvai_2 блокировал лайки и на dvai.
LIKE_LIMIT_STATE_KEY: str = "likes_exhausted_until"
#: Час локального времени, когда сбрасывается дневной лимит лайков.
LIKE_LIMIT_RESET_HOUR: int = 7

# Стадии цепочки LIKE_AND_MESSAGE.
_STAGE_AWAIT_PROMPT = "AWAIT_PROMPT"       # ждём композер от Leo

#: Сообщение в композер («Берем)») уходит вне общего rate-limit: окно, пока
#: Leo ждёт текст, короткое — при прежнем interval_sec (10 с) «Берем)»
#: уходило уже после «👎» (реакция на следующую карточку) и Leo отвечал
#: «Сообщение слишком короткое».
_COMPOSER_SEND_GAP_SEC: float = 1.5
#: Сколько ждём композер, прежде чем отпустить отложенную реакцию на карточку
#: (Leo мог не ответить — тогда не блокируем ленту).
_COMPOSER_WAIT_SEC: float = 20.0


class AutoActionError(Exception):
    """Ошибка выполнения авто-действия."""


class AutoActionPaused(AutoActionError):
    """Аккаунт на паузе после FloodWait: отправка пропущена (не сбой)."""


class AutoActionEngine:
    """Выполняет действия (лайк/дизлайк) на анкетах от имени аккаунта.

    Гарантии:
    - Работает ТОЛЬКО если ``mode >= SEMI_AUTO`` и ``enabled`` в конфиге.
    - Интервальный rate-limiter по ``interval_sec`` (по умолчанию 2 сек),
      без жёсткого дневного лимита. Интервал МАЛЫЙ не из «этикета», а из
      механики: Leo принимает ❤️/👎 только пока карточка на экране.
    - Реакция уходит ТОЛЬКО в свою карточку (``is_stale_card``): если Leo
      уже показал следующую, действие пропускается (возврат ``"STALE"``),
      потому что иначе лайк/дизлайк уедут на чужую анкету.
    - Ошибки отправки не роняют pipeline: перехватываются и логируются,
      RAW-сообщения не теряются.
    - REVIEW → 👎 (двигаем ленту Leo): Leo не продолжает поток, пока на
      показанную анкету не отправлена реакция. Чтобы лента не замирала,
      неоднозначные REVIEW-анкеты получают 👎 (действие DISLIKE), при этом
      сам AI-результат и сам профиль остаются в БД.
    """

    def __init__(
        self,
        client: TelegramClient | None,
        config: AutoActionsConfig,
        mode: Mode,
        chat_id: int,
        notify_client: TelegramClient | None = None,
        db: Database | None = None,
        account_session: str | None = None,
        like_texts: list[str] | None = None,
    ) -> None:
        self._client = client
        # Свой пул текстов 💌 (режим «кенты»: «Здарова! Го знакомиться»);
        # None — общий ``like_message.text`` («Берем)»).
        self._like_texts = list(like_texts) if like_texts else None
        self._config = config
        self._mode = mode
        self._chat_id = chat_id
        self._notify_chat_id = config.notify_chat_id
        # БД нужна для пересылки ВСЕХ фото анкеты (PROFILE + связанные
        # MEDIA_ONLY) владельцу, а не только одного PROFILE-сообщения.
        self._db = db
        # Клиент «другого» аккаунта для авто-уведомлений (0 в конфиге): движок
        # сам определяет его user_id и шлёт уведомления туда. Так пересылка
        # идёт с Бармалея на Меланхолика и обратно, независимо от того, какой
        # аккаунт — авто.
        self._notify_client = notify_client
        # Аккаунт-исполнитель (session). Нужен, чтобы не пересылать владельцу
        # сообщения анкеты из ЧУЖОГО пространства id: у каждого аккаунта свои
        # номера сообщений в одном чате Leo, и id, сохранённые другим аккаунтом,
        # при пересылке резолвятся в посторонние сообщения (прод-баг 2026-10-19).
        self._account_session = account_session or ""
        self._notify_user_id: int | None = None
        # FloodWait на уведомлениях (Telegram: «A wait of N seconds is
        # required»): до этого срока владельцу не пишем — пересылки анкет
        # пропускаем, служебные тексты копим и шлём одним сообщением после.
        # Прод 2026-11-01: ERROR «ошибка служебного уведомления» ×3 подряд.
        self._notify_paused_until: float = 0.0
        self._notify_backlog: list[str] = []
        # FloodWait на действиях в чат Leo (реакции/кнопки): до срока этот
        # аккаунт ничего не шлёт. Прод 2026-11-06: «A wait of 330 seconds is
        # required (caused by SendMessageRequest)» → ERROR на сайте.
        self._flood_until: float = 0.0
        #: Колбэк коллектора: запланировать продолжение ленты после паузы.
        self.on_flood: Callable[[], None] | None = None
        self._last_action_at: float = 0.0
        self._actions: list[float] = []
        self._lock = asyncio.Lock()
        # Отдельный лок+таймер для сообщения в композер: общий rate-limit
        # (interval_sec) не должен задерживать его на десятки секунд.
        self._composer_lock = asyncio.Lock()
        self._last_composer_send_at: float = 0.0
        # Пока композер открыт, реакция на НОВУЮ карточку откладывается
        # (см. _defer_reaction): иначе «👎» уходит в композер вместо текста.
        self._deferred: dict | None = None
        self._flush_task: asyncio.Task | None = None
        # Decision != Action (§30): резолвер сопоставляет Decision (LIKE/REVIEW/
        # DISLIKE) с ActionPolicy (LIKE_AND_MESSAGE / DISLIKE_ONLY /
        # NO_ACTION), затем применяет конфиг-гейты (like / like_message
        # отдельно). Голого лайка без сообщения (LIKE_ONLY) больше нет.
        self._resolver = ActionPolicyResolver()
        # Незавершённые цепочки LIKE_AND_MESSAGE: карточка → {stage, profile_id,
        # chat_id, decision, opened_at}. Прогрессирует из step_pending() по
        # ответам Leo.
        self._pending_chains: dict[int, dict] = {}
        # Кэш сущности ЛЕО-чата (PeerUser) на авто-клиенте: каждый аккаунт
        # имеет свой access_hash, без кэша Telethon не находит entity.
        self._peer: object | None = None
        # Последняя показанная карточка по chat_id (telegram_message_id),
        # в порядке ПРИХОДА сообщений (её проставляет коллектор из хендлера,
        # до worker'а — иначе гейт не увидит отставание). Нужна для запрета
        # реакции на устаревшую карточку: Leo принимает ❤️/👎 только пока
        # карточка на экране, а лента листается САМА (~каждые 2–10 с).
        self._latest_card: dict[int, int] = {}
        # Дневной лимит ❤️: timestamp, до которого лайки исчерпаны (0.0 —
        # не исчерпаны). Лениво подгружается из app_state (переживает рестарт).
        self._likes_exhausted_until: float = 0.0
        self._like_limit_loaded: bool = False

    @property
    def account_session(self) -> str:
        """Аккаунт-исполнитель (session) движка авто-действий."""
        return self._account_session

    @property
    def mode(self) -> Mode:
        """Режим работы движка (OBSERVE/SEMI_AUTO/AUTO)."""
        return self._mode

    @mode.setter
    def mode(self, value: Mode) -> None:
        """Динамически меняет режим на лету (управление через ControlBot)."""
        self._mode = value

    @property
    def enabled(self) -> bool:
        """Гейт: авто-действия активны только при SEMI_AUTO/AUTO + enabled."""
        if self._mode not in (Mode.SEMI_AUTO, Mode.AUTO):
            return False
        if not self._config.enabled:
            return False
        if self._client is None:
            return False
        return True

    @property
    def client(self) -> TelegramClient | None:
        """Клиент, от имени которого выполняются действия."""
        return self._client

    def note_card(self, chat_id: int, message_id: int) -> None:
        """Отмечает карточку как последнюю показанную Leo (в порядке прихода).

        Вызывается коллектором из Telegram-хендлера (сразу после RAW-save, до
        worker'а), поэтому отметка отражает РЕАЛЬНЫЙ порядок показа карточек,
        даже если pipeline отстал. Номер только растёт: поздняя доставка
        старой карточки указатель назад не двигает.
        """
        prev = self._latest_card.get(chat_id)
        if prev is None or message_id > prev:
            self._latest_card[chat_id] = message_id

    def is_stale_card(self, chat_id: int, message_id: int | None) -> bool:
        """Устарела ли карточка: Leo уже показал более новую.

        Leo держит ОДНУ активную карточку и принимает реакцию (❤️/👎) только
        пока она на экране; лента при этом листается САМА (~каждые 2–10 с).
        Если решение считается дольше, чем живёт карточка, отправка попадает
        на ЧУЖУЮ анкету (прод-замеры: 54 промаха из 60 действий).
        Поэтому лучше пропустить карточку, чем лайкнуть/задизлайкать не ту.

        ``message_id is None`` или неизвестная карточка — гейт не включаем
        (напр. ручная отправка из Web UI, тесты без хендлера).
        """
        latest = self._latest_card.get(chat_id)
        if latest is None or message_id is None:
            return False
        return message_id < latest

    @staticmethod
    def _compute_like_limit_reset(now: float | None = None) -> float:
        """Возвращает timestamp ближайших 07:00 локального времени.

        Leo отвечает «Слишком много ❤️ за сегодня» — до сброса (утро
        следующего дня, 07:00) лайки слать бессмысленно (все отклоняются).
        Если сейчас ещё до 07:00, сброс — сегодня; иначе — завтра.
        """
        now_dt = datetime.fromtimestamp(now if now is not None else time.time())
        reset = now_dt.replace(
            hour=LIKE_LIMIT_RESET_HOUR, minute=0, second=0, microsecond=0
        )
        if reset <= now_dt:
            reset += timedelta(days=1)
        return reset.timestamp()

    def like_limit_key(self) -> str:
        """Ключ app_state лимита ❤️ текущего аккаунта-исполнителя."""
        if self._account_session:
            return f"{LIKE_LIMIT_STATE_KEY}:{self._account_session}"
        return LIKE_LIMIT_STATE_KEY

    async def _ensure_like_limit_loaded(self) -> None:
        """Один раз подгружает состояние лимита ❤️ из БД (переживает рестарт)."""
        if self._like_limit_loaded:
            return
        self._like_limit_loaded = True
        if self._db is None:
            return
        try:
            raw = await self._db.get_state(self.like_limit_key())
            if raw:
                self._likes_exhausted_until = float(raw)
        except Exception as e:
            logger.error(f"AutoAction: не удалось прочитать состояние лимита ❤️: {e}")

    def likes_exhausted(self) -> bool:
        """Исчерпан ли сейчас дневной лимит ❤️ (по загруженному состоянию)."""
        return bool(
            self._likes_exhausted_until
            and time.time() < self._likes_exhausted_until
        )

    async def like_limit_until(self) -> float | None:
        """Время сброса лимита ❤️, если он сейчас исчерпан, иначе None.

        Подгружает состояние из БД (переживает рестарт). Нужен для запрета
        включать SEMI_AUTO/AUTO, пока лимит исчерпан.
        """
        await self._ensure_like_limit_loaded()
        return self._likes_exhausted_until if self.likes_exhausted() else None

    async def mark_likes_exhausted(self) -> None:
        """Помечает лайки исчерпанными до ближайших 07:00 и сохраняет в БД."""
        reset = self._compute_like_limit_reset()
        self._likes_exhausted_until = reset
        self._like_limit_loaded = True
        if self._db is not None:
            try:
                await self._db.set_state(self.like_limit_key(), str(reset))
            except Exception as e:
                logger.error(f"AutoAction: не удалось сохранить лимит ❤️: {e}")

    def abort_like_chains(self, chat_id: int | None = None) -> None:
        """Снимает незавершённые цепочки «Берем)» (композер больше не открываем).

        Вызывается при исчерпании лимита: лайк отклонён, поэтому шаг с кнопкой
        композера «💌 📹 🎤» и «Берем)» слать нельзя (Leo отвечает «Нет такого
        варианта ответа»). Отложенная реакция тоже сбрасывается.
        """
        removed = 0
        for card_id, chain in list(self._pending_chains.items()):
            if chat_id is None or chain.get("chat_id") == chat_id:
                self._pending_chains.pop(card_id, None)
                removed += 1
        if self._deferred is not None:
            self._deferred = None
        if removed:
            logger.info(
                f"AutoAction: лимит ❤️ — снято цепочек «Берем)»: {removed}"
            )

    async def handle_like_rejection(self, chat_id: int | None = None) -> None:
        """Реакция на отказ Leo по дневному лимиту ❤️ (см. «Слишком много ❤️»).

        Помечает лайки исчерпанными (в БД — переживает рестарт), снимает
        незавершённые цепочки «Берем)» и уведомляет владельца РОВНО ОДИН раз
        (только на переходе «было не исчерпано» → «исчерпано»). Дизлайки (👎)
        продолжают уходить — иначе лента Leo замирает.
        """
        await self._ensure_like_limit_loaded()
        first = not self.likes_exhausted()
        await self.mark_likes_exhausted()
        self.abort_like_chains(chat_id if chat_id is not None else self._chat_id)
        if first:
            await self.notify_like_limit()

    async def notify_like_limit(self) -> None:
        """Сообщает владельцу, что дневной лимит ❤️ исчерпан и лайки приостановлены."""
        if not self.enabled:
            return
        until = time.strftime(
            "%H:%M", time.localtime(self._likes_exhausted_until)
        )
        await self.notify_owner(
            "⚠️ Дневной лимит ❤️ в Дайвинчике исчерпан — лайки не отправляю "
            f"до {until}. Дизлайки (👎) продолжаю слать."
        )

    @property
    def mode_label(self) -> str:
        return self._mode.value

    async def maybe_act(
        self,
        decision: AIDecision | None,
        profile_id: int | None = None,
        *,
        message_id: int | None = None,
        reasons: list[str] | None = None,
        card_text: str | None = None,
        informative: bool = False,
    ) -> str:
        """Выполняет действие по решению (LIKE/DISLIKE), если он enabled.

        Возвращает строку-описание совершённого действия ("SKIP", "LIKE",
        "DISLIKE") либо слово "GATE" если авто-действия выключены.

        ``"STALE"`` — карточка уже не на экране (Leo показал более новую), реакция
        пропущена: отправка попала бы на чужую анкету (``is_stale_card``).
        ``"DEFERRED"`` — композер открыт, реакция ждёт закрытия цепочки.

        ``card_text`` — сырой текст ТЕКУЩЕЙ карточки (сообщения). Используется
        в уведомлении: текст-свидетель из причин цитируется только если он
        реально присутствует в показанной карточке (иначе это вводит в
        заблуждение — причину мог найти прошлый повторный показ с описанием,
        а сейчас карточка усечённая).

        ``informative`` — информативность анкеты (из детерминированного
        DecisionService). Учитывается в логике/логах, но политику уже не
        разводит: LIKE — всегда цепочка «Берем)», голый ❤️ удалён (§30).

        Идемпотентность по ``telegram_message_id`` обеспечивается на уровне
        collector'а (``has_reaction_for_message`` в БД), а не движка.
        """
        if not self.enabled:
            return "GATE"
        if decision is None:
            return "SKIP"
        if self.flood_paused():
            return "FLOOD_PAUSE"
        if decision == AIDecision.REVIEW:
            # REVIEW → НЕ действуем сами: бот «не справляется», ждём решение
            # владельца. Анкета остаётся активной, владельцу отправляется
            # уведомление, что нужно его ручное действие (❤️/👎/сообщение) в
            # Дайвинчике. Пойманное действие фиксируется в журнале ручных
            # решений. Возврат "REVIEW" — сигнал, что действие не отправлено.
            logger.info(
                "AutoAction: REVIEW → жду ручное решение владельца "
                "(авто-👎 не отправляю, анкета остаётся активной)"
            )
            await self._notify_needs_action(
                profile_id=profile_id,
                message_id=message_id,
                reasons=reasons,
                card_text=card_text,
            )
            return "REVIEW"

        # Decision != Action (§30): решаем, какое Telegram-действие выполнить.
        policy = self._resolver.resolve(decision, informative=bool(informative))
        policy = self._resolver.resolve_config(
            policy,
            like_enabled=self._config.like.enabled,
            like_message_enabled=self._config.like_message.enabled,
        )

        notify_action = "LIKE" if decision == AIDecision.LIKE else "DISLIKE"

        # Дневной лимит лайков исчерпан (Leo: «Слишком много ❤️/💌 за сегодня»):
        # цепочку «Берем)» (композер) НЕ шлём — Leo её тоже отклоняет. 👎
        # продолжает уходить, иначе лента Leo замирает (он ждёт реакцию).
        if policy == ActionPolicy.LIKE_AND_MESSAGE:
            await self._ensure_like_limit_loaded()
            if self.likes_exhausted():
                until = time.strftime(
                    "%H:%M", time.localtime(self._likes_exhausted_until)
                )
                logger.info(
                    f"AutoAction: дневной лимит лайков исчерпан — лайк по карточке "
                    f"{message_id} не отправляю (сброс до {until})"
                )
                return "LIKE_LIMIT"

        # Гейт «реакция — в СВОЮ карточку». Leo держит одну активную карточку
        # и принимает ❤️/👎 только пока она на экране, а лента листается сама
        # (~каждые 2–10 с). Если пока мы считали решение успела показаться
        # следующая карточка — отправка уйдёт на ЧУЖУЮ анкету (прод: 54
        # промаха из 60). Лучше пропустить карточку: лента всё равно живёт.
        if policy != ActionPolicy.NO_ACTION and self.is_stale_card(
            self._chat_id, message_id
        ):
            logger.info(
                f"AutoAction: карточка {message_id} устарела (на экране "
                f"{self._latest_card.get(self._chat_id)}) — реакцию "
                f"{notify_action} пропускаю, чтобы не попасть не туда"
            )
            return "STALE"

        # Композер открыт (ждём «Отправь текст…» от Leo) — реакцию на новую
        # карточку откладываем, иначе «👎»/«❤️» уйдут в композер вместо текста.
        if policy != ActionPolicy.NO_ACTION and self._has_open_composer():
            self._defer_reaction(
                decision=decision,
                profile_id=profile_id,
                message_id=message_id,
                reasons=reasons,
                card_text=card_text,
                informative=bool(informative),
                chat_id=self._chat_id,
            )
            return "DEFERRED"

        # Эту карточку разбираем сейчас — её отложенная копия больше не нужна.
        if (
            policy != ActionPolicy.NO_ACTION
            and self._deferred is not None
            and message_id is not None
            and self._deferred.get("message_id") == message_id
        ):
            self._deferred = None

        if policy == ActionPolicy.DISLIKE_ONLY:
            await self._send_locked(DISLIKE_TEXT)
            logger.info(
                f"AutoAction: отправил {DISLIKE_TEXT!r} (DISLIKE) на chat={self._chat_id}"
            )
            self._print_action("DISLIKE", DISLIKE_TEXT)
            await self._notify(
                "DISLIKE",
                profile_id=profile_id,
                message_id=message_id,
                reasons=reasons,
                card_text=card_text,
            )
            return "DISLIKE"

        if policy == ActionPolicy.LIKE_AND_MESSAGE:
            # Лайк БЕЗ ❤️ (сердечко упирается в дневной лимит «Слишком много
            # ❤️ за сегодня»). Вместо него сразу открываем композер строкой
            # кнопок «💌 📹 🎤» — Leo отвечает «Отправь текст…», после чего
            # шлём «Берем)». Без привязки к message_id цепочку завести нельзя.
            if message_id is None:
                logger.info(
                    "AutoAction: LIKE без message_id — цепочку «Берем)» "
                    "завести нельзя, лайк не шлю (chat="
                    f"{self._chat_id}, profile_id={profile_id})"
                )
                return "GATE"
            chain = {
                "profile_id": profile_id,
                "chat_id": self._chat_id,
                "decision": decision.value,
                "stage": _STAGE_AWAIT_PROMPT,
                "opened_at": time.time(),
            }
            self._pending_chains[message_id] = chain
            # Шаг 1/2: сразу открываем композер. Не удалось — цепочку снимаем,
            # ничего не отправлено (ретрая по ack больше нет: ❤️ не шлём).
            try:
                await self._send_locked(MESSAGE_BUTTON_TEXT)
            except Exception as e:
                self._pending_chains.pop(message_id, None)
                logger.error(
                    f"AutoAction: «Берем)» шаг 1/2 — не удалось отправить "
                    f"{MESSAGE_BUTTON_TEXT!r}: {e}"
                )
                return "GATE"
            logger.info(
                f"AutoAction: отправил {MESSAGE_BUTTON_TEXT!r} (LIKE, шаг 1/2 "
                f"«Берем)») на chat={self._chat_id}"
            )
            self._print_action("LIKE", MESSAGE_BUTTON_TEXT)
            await self._notify(
                "LIKE",
                profile_id=profile_id,
                message_id=message_id,
                reasons=reasons,
                card_text=card_text,
            )
            return "LIKE"

        # NO_ACTION (напр. OBSERVE/выключенные like) — ничего не шлём.
        return "GATE"

    async def step_pending(self, text: str, chat_id: int) -> None:
        """Продвигает незавершённые цепочки «Берем)» по ответам Leo (§30).

        Вызывается коллектором на входящих сообщениях чата Дайвинчика
        (НЕ PROFILE). Цепочка LIKE_AND_MESSAGE (без ❤️):
          «💌 📹 🎤» (открытие композера, сразу в ``maybe_act``) →
          (Leo: «Отправь текст, видео или голосовое…») → «Берем)».
        Кнопка композера отправляется сразу в ``maybe_act``; цепочки живут
        только в памяти (после рестарта композер добивает
        ``recover_open_composer``).
        Идемпотентность: каждый шаг выполняется ровно один раз, потому что
        стадия переводится вперёд сразу после отправки.
        """
        if not self.enabled:
            return
        if not self._pending_chains:
            return
        low = (text or "").lower()
        for card_id, chain in list(self._pending_chains.items()):
            if chain.get("chat_id") != chat_id:
                continue
            stage = chain.get("stage")
            if stage == _STAGE_AWAIT_PROMPT and any(
                m in low for m in MESSAGE_PROMPT_MARKERS
            ):
                # Leo открыл композер → отправляем текст «Берем)» и завершаем.
                # Отправка вне общего rate-limit: окно, пока Leo ждёт текст,
                # короткое (иначе «👎» на следующую карточку успевал уйти
                # раньше и Leo ругался «Сообщение слишком короткое»).
                msg_text = self._pick_message_text()
                await self._send_composer_text(msg_text)
                logger.info(
                    f"AutoAction: «Берем)» шаг 3/3 — отправлено {msg_text!r} "
                    f"(chat={chat_id}, карточка={card_id})"
                )
                if self._db is not None and chain.get("profile_id") is not None:
                    try:
                        await self._db.record_auto_action(
                            chain["profile_id"],
                            "MESSAGE",
                            chain.get("decision") or "LIKE",
                            chat_id,
                            card_id,
                            message_text=msg_text,
                        )
                    except Exception as e:
                        logger.error(f"AutoAction: сообщение отправлено, но не записано: {e}")
                self._pending_chains.pop(card_id, None)
                # Композер закрыт — отпускаем отложенную реакцию на карточку.
                await self._flush_deferred()

    @staticmethod
    def is_composer_prompt(last_text: str) -> bool:
        """Похоже ли последнее сообщение Leo на запрос текста (композер открыт).

        Leo после нажатия кнопки-композера отвечает «Отправь текст, видео или
        голосовое…». Такой текст означает, что лента стоит, пока владелец/бот не
        пришлёт сообщение.
        """
        low = (last_text or "").lower()
        return any(marker in low for marker in MESSAGE_PROMPT_MARKERS)

    async def recover_open_composer(self, last_text: str) -> bool:
        """Закрывает «зависший» композер Leo, если он ждёт текст.

        Сценарий: цепочка LIKE_AND_MESSAGE была прервана (рестарт бота) — Leo
        уже открыл композер («Отправь текст, видео или голосовое…») и ждёт
        текст, а незавершённой цепочки в памяти нет, поэтому бот молча стоит и
        лента не двигается. Если последнее сообщение Leo — именно запрос текста,
        досылаем «Берем)» (``like_message.text``), чтобы закрыть композер.
        Возврат True — текст отправлен (лента разблокирована).
        """
        if not self.enabled:
            return False
        if not self._config.like_message.enabled:
            return False
        low = (last_text or "").lower()
        if not any(marker in low for marker in MESSAGE_PROMPT_MARKERS):
            return False
        try:
            await self._send_composer_text(self._pick_message_text())
        except Exception as e:
            logger.error(f"AutoAction: не удалось закрыть зависший композер: {e}")
            return False
        logger.info(
            "AutoAction: зависший композер Leo закрыт сообщением «Берем)»"
        )
        return True

    def _has_open_composer(self) -> bool:
        """Открыт ли композер: есть цепочка, ждущая «Отправь текст…» от Leo."""
        return any(
            chain.get("stage") == _STAGE_AWAIT_PROMPT
            for chain in self._pending_chains.values()
        )

    async def _send_composer_text(self, text: str) -> None:
        """Отправка текста в открытый композер — вне общего rate-limit.

        Leo ждёт текст недолго: при прежнем ``interval_sec`` (10 с) успевала
        вклиниться между лайком и сообщением реакция «👎» на следующую
        карточку, и Leo отвечал «Сообщение слишком короткое». Поэтому у
        композера свой минимальный интервал (``_COMPOSER_SEND_GAP_SEC``) и
        свой лок.
        """
        async with self._composer_lock:
            now = time.time()
            elapsed = now - self._last_composer_send_at
            if self._last_composer_send_at and elapsed < _COMPOSER_SEND_GAP_SEC:
                await asyncio.sleep(_COMPOSER_SEND_GAP_SEC - elapsed)
            self._last_composer_send_at = time.time()
            await self._send(text)
            # Учитываем в общем rate-limiter: сразу после текста в композер
            # реакцию на следующую карточку лучше не слать (Leo ещё закрывает
            # композер) — пусть пройдёт interval_sec.
            self._last_action_at = self._last_composer_send_at

    def _defer_reaction(
        self,
        decision: AIDecision,
        profile_id: int | None,
        message_id: int | None,
        reasons: list[str] | None,
        card_text: str | None,
        informative: bool,
        chat_id: int,
    ) -> None:
        """Откладывает реакцию на карточку, пока открыт композер.

        Leo показывает одну активную карточку, поэтому в слоте хранится
        ПОСЛЕДНЯЯ (остальные просто пролистываются). Отправка произойдёт, как
        только цепочка «Берем)» закроется (``_flush_deferred``), либо по
        таймауту ``_COMPOSER_WAIT_SEC``, если Leo так и не ответил.
        """
        self._deferred = {
            "decision": decision,
            "profile_id": profile_id,
            "message_id": message_id,
            "reasons": reasons,
            "card_text": card_text,
            "informative": informative,
        }
        logger.info(
            "AutoAction: композер открыт — реакция по карточке "
            f"{message_id} отложена ( ждём «Отправь текст…» )"
        )
        self._schedule_flush()

    def _schedule_flush(self) -> None:
        """Планирует отложенный сброс: сразу по закрытию цепочки или по таймауту."""
        if self._flush_task is None or self._flush_task.done():
            try:
                self._flush_task = asyncio.get_running_loop().create_task(
                    self._flush_after_timeout()
                )
            except RuntimeError:
                # Вне цикла событий (тесты) — отложенный сброс не запускаем.
                self._flush_task = None

    async def _flush_after_timeout(self) -> None:
        """Ждёт ``_COMPOSER_WAIT_SEC``; если композер так и не открылся/не закрылся — отпускает ленту."""
        await asyncio.sleep(_COMPOSER_WAIT_SEC)
        self._drop_stale_chains()
        await self._flush_deferred()

    def _drop_stale_chains(self) -> None:
        """Снимает цепочки, по которым Leo не ответил за ``_COMPOSER_WAIT_SEC``."""
        now = time.time()
        for card_id, chain in list(self._pending_chains.items()):
            if chain.get("stage") != _STAGE_AWAIT_PROMPT:
                continue
            opened_at = chain.get("opened_at") or 0.0
            if now - opened_at < _COMPOSER_WAIT_SEC:
                continue
            logger.warning(
                f"AutoAction: «Берем)» карточка {card_id} — Leo не ответил на "
                f"кнопку композера за {_COMPOSER_WAIT_SEC:.0f} с, цепочка снята"
            )
            self._pending_chains.pop(card_id, None)

    async def _flush_deferred(self) -> None:
        """Выполняет отложенную реакцию (после закрытия композера или по таймауту)."""
        payload = self._deferred
        if payload is None:
            return
        if not self.enabled:
            return
        # Композер всё ещё открыт (Leo ответил, но текст не отправлен) — ждём.
        if self._has_open_composer():
            return
        self._deferred = None
        mid = payload.get("message_id")
        if mid is not None and self._db is not None:
            try:
                if await self._db.has_reaction_for_message(self._chat_id, mid):
                    # Карточку уже разобрал другой проход — второй 👎/«💌»
                    # ушёл бы на следующую анкету.
                    logger.info(
                        f"AutoAction: отложенная реакция по карточке {mid} "
                        "не нужна — карточка уже в журнале"
                    )
                    return
            except Exception as e:
                logger.error(f"AutoAction: не проверил журнал карточки {mid}: {e}")
        logger.info(
            "AutoAction: композер закрыт — отправляю отложенную реакцию "
            f"по карточке {payload.get('message_id')}"
        )
        try:
            action = await self.maybe_act(**payload)
        except Exception as e:
            logger.error(f"AutoAction: отложенная реакция не выполнена: {e}")
            return
        # Collector не записал действие (на момент отсрочки вернули DEFERRED).
        if action in ("LIKE", "DISLIKE") and self._db is not None:
            try:
                await self._db.record_auto_action(
                    payload.get("profile_id"),
                    action,
                    (payload.get("decision").value),
                    self._chat_id,
                    payload.get("message_id"),
                )
            except Exception as e:
                logger.error(
                    f"AutoAction: отложенное действие отправлено, но не записано: {e}"
                )

    def _pick_message_text(self) -> str:
        """Выбирает текст сообщения «Берем)» из пула (or единственный).

        ``LikeMessageConfig.text`` нормализуется к списку строк; берём
        случайный вариант — чтобы лайки не выглядели одинаково.
        """
        texts = self._like_texts or self._config.like_message.text
        if isinstance(texts, str):
            return texts
        if not texts:
            return "Берем)"
        return random.choice(texts)

    async def ensure_peer(self) -> bool:
        """Резолвит сущность ЛЕО-чата в сессии авто-клиента.

        Чат Дайвинчика — PeerUser (личный чат с Leo), и у каждого аккаунта свой
        access_hash. Без кэша сущности Telethon не находит entity
        («Could not find the input entity...»). Итерация по диалогам кэширует её;
        если чата в диалогах нет — действия невозможны, сообщаем явно.
        """
        if self._peer is not None:
            return True
        if self._client is None:
            return False
        try:
            async for dialog in self._client.iter_dialogs():
                if dialog.id == self._chat_id:
                    self._peer = dialog.entity
                    logger.info(
                        f"AutoAction: чат {dialog.id} найден в диалогах авто-аккаунта"
                    )
                    return True
        except Exception as e:
            logger.error(f"AutoAction: ошибка резолва чата {self._chat_id}: {e}")
        logger.warning(
            f"AutoAction: чат {self._chat_id} НЕ найден в диалогах авто-аккаунта "
            f"— открой Дайвинчика (Leo) с этого аккаунта"
        )
        return False

    @property
    def can_press(self) -> bool:
        """Кнопку Leo можно нажать и при выключенном «Скроллинге».

        Нужно для показа лайкнувших при «Авто» (владелец, 2026-11-04):
        режим ленты не важен, только общий выключатель и клиент.
        """
        return bool(self._config.enabled) and self._client is not None

    async def send_text(self, text: str, *, any_mode: bool = False) -> bool:
        """Отправляет произвольный текст в чат (нажатие reply-кнопки Leo).

        Используется для кнопки «🚀 Смотреть анкеты»: Leo при исчерпании ленты
        шлёт промо-сообщение с кнопкой, нажатие продолжает поток. Нажатие
        reply-кнопки = отправка её текста обычным сообщением. ``any_mode`` —
        нажать и при выключенном «Скроллинге» (показ лайкнувших при «Авто»).
        """
        if not (self.enabled or (any_mode and self.can_press)):
            return False
        if self.flood_paused():
            return False
        try:
            await self._send(text)
        except AutoActionPaused:
            return False
        logger.info(f"AutoAction: нажата кнопка {text!r} на chat={self._chat_id}")
        return True

    async def manual_reaction(self, text: str) -> bool:
        """Отправляет реакцию владельца (❤️/👎) в чат Leo.

        Используется Web UI (кнопки на ленте): человек решает по активной
        анкете, движок отправляет реакцию как «нажатие кнопки» — Leo
        переключает ленту на следующую карточку. Применяет rate-limit и
        кэш сущности чата (ensure_peer). Возвращает True если отправлено.
        """
        if not self.enabled:
            return False
        await self._send_locked(text)
        logger.info(
            f"AutoAction: ручная реакция {text!r} отправлена на chat={self._chat_id}"
        )
        return True

    def flood_paused(self) -> bool:
        """Аккаунт на паузе после FloodWait?"""
        return time.time() < self._flood_until

    @property
    def flood_until(self) -> float:
        return self._flood_until

    def pause_for_flood(self, error: BaseException) -> float | None:
        """FloodWait/«Too many requests» → пауза аккаунта (WARNING, не ERROR).

        Возвращает секунды паузы или None, если ошибка — не флуд.
        """
        wait = flood_pause_sec(error)
        if wait is None:
            return None
        self._flood_until = max(self._flood_until, time.time() + wait)
        if self.on_flood is not None:
            self.on_flood()
        logger.warning(
            f"AutoAction: Telegram просит подождать ({error}) — "
            f"{self._account_session or 'аккаунт'} на паузе {wait // 60} мин"
        )
        return float(wait)

    async def _send(self, text: str) -> None:
        """Отправляет текст в чат от имени сконфигурированного клиента."""
        if self._client is None:
            msg = "AutoAction: клиент не задан"
            logger.warning(msg)
            raise AutoActionError(msg)
        if self.flood_paused():
            raise AutoActionPaused("пауза после FloodWait")
        try:
            await self.ensure_peer()
            sent = await self._client.send_message(
                self._peer or self._chat_id, text
            )
        except Exception as e:
            if self.pause_for_flood(e) is not None:
                raise AutoActionPaused(str(e)) from e
            logger.error(f"AutoAction: ошибка отправки {text!r}: {e}")
            raise AutoActionError(str(e)) from e
        await self._persist_outgoing(sent, text)

    async def _persist_outgoing(self, message: object, text: str) -> None:
        """Сохраняет НАШЕ исходящее сообщение в raw_messages (is_outgoing=True).

        Лента на сайте — прямое дублирование Telegram-чата, поэтому каждое наше
        сообщение (👎/❤️/кнопки/«Берем)») должно быть в ``raw_messages`` с тем
        же ``telegram_message_id``, что и в Telegram. Коллектор полагается на
        эхо-событие Telethon (``NewMessage(outgoing=True)``), но оно приходит не
        всегда (прод-замер: 311 действий за день, 7 сохранённых исходящих) —
        наши реакции пропадали из ленты и порядок «карточка → реакция →
        сообщение» разъезжался. Движок знает, что и с каким id отправил, поэтому
        пишет это сам; дубликат с эхо-событием схлопывает UNIQUE-индекс
        ``raw_messages``. Ошибки БД не роняют отправку (сообщение уже ушло).
        """
        if self._db is None:
            return
        tm_id = getattr(message, "id", None)
        if not tm_id:
            return
        msg_date = getattr(message, "date", None)
        try:
            await self._db.save_raw_message(
                telegram_message_id=tm_id,
                chat_id=self._chat_id,
                sender_id=getattr(message, "sender_id", 0) or 0,
                sender_username="",
                sender_name="",
                message_date=(
                    msg_date.isoformat()
                    if msg_date
                    else datetime.now(timezone.utc).isoformat()
                ),
                text=text,
                raw_entities="[]",
                reply_markup="[]",
                media_type="",
                reply_to_message_id=None,
                received_at=datetime.now(timezone.utc).isoformat(),
                is_outgoing=True,
                account_session=self._account_session,
            )
        except Exception as e:
            logger.error(f"AutoAction: не удалось сохранить исходящее в RAW: {e}")

    async def _send_locked(self, text: str) -> None:
        """Отправляет текст под блокировкой движка с применением rate-limit."""
        async with self._lock:
            await self._rate_limit_locked()
            await self._send(text)

    async def _rate_limit_locked(self) -> None:
        """Применяет rate-limit при уже взятой блокировке движка."""
        now = time.time()
        if self._last_action_at:
            elapsed = now - self._last_action_at
            if elapsed < self._config.interval_sec:
                wait = self._config.interval_sec - elapsed
                logger.info(f"AutoAction: rate-limit, жду {wait:.1f} сек")
                await asyncio.sleep(wait)
        self._last_action_at = time.time()
        self._actions.append(self._last_action_at)

    def _print_action(self, action: str, text: str) -> None:
        color = "green" if action == "LIKE" else "red"
        table = Table(show_header=False, border_style="dim", padding=(0, 1))
        table.add_column("Key", style="bold magenta", width=14)
        table.add_column("Value")
        table.add_row("Chat ID", str(self._chat_id))
        table.add_row("Action", f"[bold {color}]{action}[/bold {color}]")
        table.add_row("Sent", repr(text))
        table.add_row("Mode", self.mode_label)
        console.print(Panel(
            table,
            title=f"[bold {color}]AUTO ACTION[/]",
            border_style=color,
        ))

    async def _notify(
        self,
        action: str,
        profile_id: int | None = None,
        message_id: int | None = None,
        reasons: list[str] | None = None,
        card_text: str | None = None,
    ) -> None:
        """Пересылает карточку анкеты владельцу с объяснением причины.

        Получатель: если ``notify_chat_id > 0`` — явный user_id; если 0 —
        авто-режим: user_id «другого» аккаунта (``notify_client``), чтобы
        уведомления шли с Бармалея на Меланхолика и обратно.
        Пересылаются ВСЕ сообщения анкеты (PROFILE + связанные MEDIA_ONLY
        фото через ``_profile_message_ids``), а не только одно.
        Ошибки пересылки не ломают основной пайплайн.
        """
        if self._client is None or message_id is None:
            return
        if not self._telegram_notify_on():
            return
        if action == "DISLIKE" and not self._config.notify_dislikes:
            return
        if self._notify_paused():
            return  # FloodWait: пересылки анкет пропускаем, лента важнее
        if await self._has_prior_action(profile_id):
            # Реакция уже отправлена (лента движется), но владельца повторно
            # не дёргаем — он уже получил уведомление по этой анкете.
            logger.info(
                "AutoAction: профиль уже обработан ранее, "
                "повторное уведомление пропущено"
            )
            return
        target = await self._resolve_notify_target()
        if target is None:
            return
        try:
            ids = await self._profile_message_ids(profile_id, message_id)
            await self._client.forward_messages(
                target, ids, from_peer=self._chat_id,
            )
            text = self._format_reason(action, reasons, card_text=card_text)
            if text:
                await self._client.send_message(target, text)
            logger.info(
                f"AutoAction: уведомление отправлено в chat={target}"
            )
        except Exception as e:
            if not self._notify_flood(e, "пересылка анкеты"):
                logger.error(f"AutoAction: ошибка уведомления: {e}")

    async def _has_prior_action(self, profile_id: int | None) -> bool:
        """Есть ли уже зафиксированное авто-действие по профилю.

        Повторная карточка той же личности (новый ``telegram_message_id``)
        получает реакцию, чтобы лента Leo не замирала, но уведомление
        владельцу не дублируется — иначе повтор одной анкеты заваливал бы его
        пересылками («несколько анкет разом» из истории повторов).
        """
        if profile_id is None or self._db is None:
            return False
        try:
            return await self._db.has_auto_action(profile_id)
        except Exception as e:
            logger.error(f"AutoAction: не удалось проверить авто-действия профиля: {e}")
            return False

    async def _notify_needs_action(
        self,
        profile_id: int | None = None,
        message_id: int | None = None,
        reasons: list[str] | None = None,
        card_text: str | None = None,
    ) -> None:
        """Уведомляет владельца, что нужно его РУЧНОЕ решение по REVIEW-анкете.

        REVIEW → бот не действует сам; владельцу пересылается карточка анкеты
        (все фото + текст) и сообщение, что нужно поставить лайк/дизлайк (или
        написать) в Дайвинчике с того же аккаунта. Пересылаем даже без причины
        — главное, что владельцу нужно действие.
        """
        if self._client is None or message_id is None:
            return
        if not self._telegram_notify_on():
            return
        if self._notify_paused():
            self._queue_notice(
                "⚠️ Была REVIEW-анкета — нужно твоё решение в Дайвинчике "
                "(пересылка не ушла: пауза Telegram)."
            )
            return
        if await self._has_prior_action(profile_id):
            # Повторное появление REVIEW-анкеты уже не требует нового действия
            # владельца: уведомление по ней уже было отправлено ранее.
            logger.info(
                "AutoAction: REVIEW-профиль уже обработан ранее, "
                "повторное уведомление пропущено"
            )
            return
        target = await self._resolve_notify_target()
        if target is None:
            return
        try:
            ids = await self._profile_message_ids(profile_id, message_id)
            await self._client.forward_messages(
                target, ids, from_peer=self._chat_id,
            )
            lines = ["⚠️ Нужно твоё решение (REVIEW)", ""]
            if reasons:
                reason_text = self._format_reason("REVIEW", reasons, card_text=card_text)
                if reason_text:
                    lines.append(reason_text)
                    lines.append("")
            lines.append(
                "Зайди в Дайвинчик и поставь лайк (❤️), дизлайк (👎) "
                "или напиши сообщение этой анкете — я запишу твой выбор."
            )
            await self._client.send_message(target, "\n".join(lines))
            logger.info(
                f"AutoAction: уведомление «нужно действие» отправлено в chat={target}"
            )
        except Exception as e:
            if not self._notify_flood(e, "REVIEW-анкета"):
                logger.error(f"AutoAction: ошибка уведомления «нужно действие»: {e}")

    def _notify_paused(self) -> bool:
        """Уведомления на паузе после FloodWait?"""
        return time.time() < self._notify_paused_until

    def _telegram_notify_on(self) -> bool:
        """Писать ли владельцу в Telegram (``auto_actions.notify_telegram``).

        Выключено — аккаунты не шлют друг другу ничего, вся информация на сайте.
        """
        return bool(getattr(self._config, "notify_telegram", False))

    def _notify_flood(self, error: BaseException, what: str) -> bool:
        """FloodWait на уведомлении → пауза (WARNING, не ERROR). True — это он."""
        if not isinstance(error, FloodWaitError):
            return False
        wait = float(getattr(error, "seconds", 0) or 0) + NOTIFY_FLOOD_EXTRA_SEC
        self._notify_paused_until = max(
            self._notify_paused_until, time.time() + wait,
        )
        logger.warning(
            f"AutoAction: Telegram просит подождать {wait:.0f} с ({what}) — "
            "уведомления владельцу на паузе"
        )
        return True

    def _queue_notice(self, text: str) -> None:
        """Служебный текст — в очередь до конца паузы (без дублей)."""
        if text and text not in self._notify_backlog:
            self._notify_backlog.append(text)
            del self._notify_backlog[:-NOTIFY_BACKLOG_MAX]

    async def _flush_notice_backlog(self, client: object, target: int) -> None:
        """После паузы — накопленные служебные тексты одним сообщением."""
        if not self._notify_backlog or self._notify_paused():
            return
        backlog, self._notify_backlog = self._notify_backlog, []
        text = "⏳ Пока Telegram держал паузу:\n\n" + "\n\n— — —\n\n".join(backlog)
        try:
            await client.send_message(target, text[:4000])
        except Exception as e:
            if not self._notify_flood(e, "очередь уведомлений"):
                logger.error(f"AutoAction: ошибка отправки очереди уведомлений: {e}")
            self._notify_backlog = backlog + self._notify_backlog
            del self._notify_backlog[:-NOTIFY_BACKLOG_MAX]

    async def notify_owner(self, text: str, *, force: bool = False) -> bool:
        """Шлёт владельцу служебное сообщение (напр. о сбое автопотока).

        Получатель — тот же, что у обычных уведомлений
        (``_resolve_notify_target``: явный ``notify_chat_id`` либо «другой»
        аккаунт при ``notify_chat_id == 0``). Шлём с авто-аккаунта. Ошибки
        доставки не роняют pipeline — только логируются.
        """
        client = self._client
        if client is None or not text:
            return False
        # force — отдельные уведомления, которые владелец просил слать в
        # Telegram даже при notify_telegram: false (2026-12-27).
        if not force and not self._telegram_notify_on():
            return False
        if self._notify_paused():
            self._queue_notice(text)
            return False
        target = await self._resolve_notify_target()
        if target is None:
            return False
        await self._flush_notice_backlog(client, target)
        try:
            await client.send_message(target, text)
            logger.info(
                f"AutoAction: служебное уведомление отправлено в chat={target}"
            )
            return True
        except Exception as e:
            if self._notify_flood(e, "служебное уведомление"):
                self._queue_notice(text)
            else:
                logger.error(f"AutoAction: ошибка служебного уведомления: {e}")
            return False

    async def _resolve_notify_target(self) -> int | None:
        """Определяет chat_id получателя уведомления.

        Приоритет:
        1. ``notify_chat_id > 0`` — явный user_id из конфига.
        2. ``notify_client`` — другой аккаунт: берём его ``get_me().id``
           (кешируем, чтобы не дёргать сеть на каждое действие).
        """
        if self._notify_chat_id:
            return self._notify_chat_id
        if self._notify_user_id is not None:
            return self._notify_user_id
        if self._notify_client is None:
            return None
        try:
            me = await self._notify_client.get_me()
            if me is not None and getattr(me, "id", None):
                self._notify_user_id = me.id
                return self._notify_user_id
        except Exception as e:
            logger.error(f"AutoAction: не удалось определить user_id получателя: {e}")
        return None

    async def _profile_message_ids(
        self,
        profile_id: int | None,
        fallback: int | None,
    ) -> list[int] | int:
        """Возвращает список telegram_message_id анкеты для пересылки.

        Профиль приходит от Дайвинчика как минимум одним PROFILE-сообщением,
        а дополнительные фото — отдельными MEDIA_ONLY-сообщениями, привязанными
        к профилю через ``profile_messages``. Чтобы владелец увидел ВСЕ фото
        (1–3), а не только одно, пересылаем все связанные сообщения.

        Если по profile_id нельзя получить доп. сообщения (нет БД / нет
        профиля / связан только сам fallback) — возвращаем fallback как есть,
        чтобы сохранить прежнее поведение.

        Сообщения фильтруются по аккаунту-исполнителю (``account_session``):
        у каждого аккаунта СВОЁ пространство ``telegram_message_id`` в одном
        чате Leo, поэтому id, сохранённые ДРУГИМ аккаунтом, пересылать нельзя —
        Telethon резолвит их в посторонние сообщения (прод-баг 2026-10-19:
        владельцу переслало чужие переписки). Строки с пустой сессией
        (legacy/неизвестно) не отбрасываем.
        """
        if profile_id is None or self._db is None:
            return fallback if fallback is not None else []
        try:
            rows = await self._db.get_profile_messages(profile_id)
        except Exception as e:
            logger.error(f"AutoAction: не удалось получить сообщения профиля: {e}")
            return fallback if fallback is not None else []
        session = self._account_session
        if session:
            rows = [
                row for row in rows
                if not row.get("account_session")
                or row.get("account_session") == session
            ]
        if not rows:
            return fallback if fallback is not None else []
        msg_ids = [
            row["telegram_message_id"]
            for row in rows
            if row.get("telegram_message_id") is not None
        ]
        # Помимо связанных сообщений из БД всегда включаем сам PROFILE-месседж
        # (fallback), если его там вдруг нет — чтобы карточка не потерялась.
        if fallback is not None and fallback not in msg_ids:
            msg_ids.append(fallback)
        if len(msg_ids) <= 1:
            return msg_ids[0] if msg_ids else (fallback if fallback is not None else [])
        return msg_ids

    @staticmethod
    def _format_reason(
        action: str,
        reasons: list[str] | None,
        card_text: str | None = None,
    ) -> str:
        """Формирует человеко-читаемое объяснение причины лайка/дизлайка.

        Поддерживает как старый формат (HARD_NEGATIVE:..., POSITIVE:...),
        так и legacy формат (USER_SKIP:..., FILTER_REJECTED и т.д.).
        Коды решений пропускаются — показываются только смысловые причины.

        ``card_text`` — сырой текст текущей карточки (необязательно). Если
        передан, текст-свидетель для HARD_NEGATIVE/POSITIVE цитируется ТОЛЬКО
        когда он реально присутствует в показанной карточке. Иначе цитата
        опускается (остаётся только смысловой ярлык) — иначе уведомление
        цитирует текст из старого повторного показа, которого в текущей
        усечённой карточке нет.
        """
        if not reasons:
            return ""
        if action == "REVIEW":
            label = "👎 На ревью"
        elif action == "LIKE":
            label = "❤️ Лайк"
        else:
            label = "👎 Дизлайк"
        lines = [label] + [
            f"• {line}" for line in describe_reasons(reasons, card_text)
        ]
        return "\n".join(lines)

