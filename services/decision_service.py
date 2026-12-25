# DecisionService: детерминированный Decision Engine.
# Заменяет LLM-зависимую версию. Полностью детерминированная.
#
# Pipeline: normalize → extract features → evaluate rules → calculate score → decision
#
# КРИТИЧЕСКИЙ ИНВАРИАНТ (NO_HARD_NEGATIVE_MUST_NOT_BECOME_DISLIKE):
# DISLIKE возможен ТОЛЬКО при:
#   1. Подтверждённом hard-negative (извлечённом из текста).
#   2. Hard filter reject (age/city вне диапазона).
#   3. User SKIP из preferences.yaml.
# Низкий score, отсутствие текста, пустая анкета, нет интересов —
# это всегда REVIEW, а не DISLIKE.
#
# Telegram-free: не импортирует Telethon.

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from loguru import logger

from app.preferences import PreferencesEngine
from models.decision import AIDecision, AIDecisionResult
from models.features import SCORING_VERSION
from models.filter import FilterDecision
from services.feature_extractor import FeatureExtractor
from services.score_engine import ScoreEngine

if TYPE_CHECKING:
    from app.config import AppConfig
    from database.database import Database
    from models.profile import Profile
    from services.filter_service import FilterService
    from services.profile_service import ProfileService



#: Причина «с ней уже был взаимный лайк» (``apply_already_matched``).
ALREADY_MATCHED_REASON: str = "ALREADY_MATCHED"

class DecisionService:
    """Сервис принятия детерминированных решений по профилям.

    Заменяет LLM-based DecisionService. Использует:
    1. PreferencesEngine (SKIP/LIKE из config/preferences.yaml).
    2. FeatureExtractor (детерминированное извлечение признаков).
    3. ScoreEngine (числовой score из признаков).
    4. Decision logic (LIKE/REVIEW/DISLIKE по порогам и правилам).
    """

    def __init__(
        self,
        db: Database,
        config: AppConfig,
        profile_service: ProfileService,
        filter_service: FilterService,
        preferences: PreferencesEngine | None = None,
        builtin_features: bool = True,
    ) -> None:
        """``builtin_features=False`` — режим «кенты»: встроенные признаки
        H01–H12 / P01–P04 написаны про девушек («ищу друга», «есть парень»…)
        и для парней-друзей не применяются; решают только ``preferences``,
        фильтр и информативность.
        """
        self._db = db
        self._config = config
        self._profile_service = profile_service
        self._filter_service = filter_service
        self._prefs = preferences if preferences is not None else PreferencesEngine()
        self._extractor = FeatureExtractor()
        self._score_engine = ScoreEngine()
        self._builtin_features = builtin_features

    async def evaluate(
        self,
        profile_id: int,
        filter_result=None,
    ) -> AIDecisionResult | None:
        """Оценивает профиль по ID и сохраняет решение.

        Args:
            profile_id: ID профиля.
            filter_result: Уже вычисленный результат фильтра (опционально).

        Returns:
            AIDecisionResult или None, если профиль не найден.
        """
        profile = await self._profile_service.get_profile(profile_id)
        if profile is None:
            logger.warning(f"Decision: profile {profile_id} не найден")
            return None
        return await self.evaluate_profile(profile, filter_result=filter_result)

    async def evaluate_profile(
        self,
        profile: Profile,
        filter_result=None,
    ) -> AIDecisionResult:
        """Принимает решение по объекту Profile и сохраняет его.

        Полностью детерминированный pipeline:
        1. PreferencesEngine (user SKIP/LIKE).
        2. FeatureExtractor (hard negatives / positive factors).
        3. ScoreEngine (числовой score).
        4. Decision logic (LIKE/REVIEW/DISLIKE).
        """
        if filter_result is None:
            filter_result = await self._filter_service.evaluate(profile)
        filter_decision = filter_result.decision if filter_result else None

        # 1. Preferences: user SKIP/LIKE
        skip_labels: list[str] = []
        like_labels: list[str] = []
        hard_like_labels: list[str] = []
        text = profile.description or ""
        if self._prefs.enabled and text:
            skip_labels, like_labels = self._prefs.evaluate(text)
            hard_like_labels = self._prefs.evaluate_forced_like(text)

        # 2. Feature Extraction (детерминированно)
        extraction = self._extractor.extract(
            name=profile.name,
            age=profile.age,
            city=profile.normalized_city,
            description=profile.description or "",
        )

        hard_negatives = extraction.hard_negatives
        positive_factors = extraction.positive_factors
        if not self._builtin_features:
            hard_negatives, positive_factors = [], []

        # 3. Score Engine (детерминированно): score + информативность.
        scoring = self._score_engine.compute(
            profile_id=profile.id,
            hard_negatives=hard_negatives,
            positive_factors=positive_factors,
            description=profile.description or "",
        )

        # 4. Decision Logic
        filter_reason_codes = (
            [r.value for r in filter_result.reasons] if filter_result else []
        )
        decision, combined, reasons = self._decide(
            filter_decision=filter_decision,
            filter_reasons=filter_reason_codes,
            score=scoring.score,
            informative=scoring.informative,
            meaningful_words=scoring.meaningful_words,
            skip_labels=skip_labels,
            like_labels=like_labels,
            hard_like_labels=hard_like_labels,
            hard_negatives=scoring.hard_negatives,
            positive_factors=scoring.positive_factors,
        )

        now = datetime.now(timezone.utc).isoformat()

        result = AIDecisionResult(
            profile_id=profile.id,
            decision=decision,
            combined_score=combined,
            confidence=scoring.score,
            reasons=reasons,
            evaluated_at=now,
            scoring_version=SCORING_VERSION,
            informative=scoring.informative,
            meaningful_words=scoring.meaningful_words,
        )

        await self._save(result)
        self._log(result, profile)
        return result

    # ── Decision Logic ───────────────────────────────────────────────

    def _decide(
        self,
        filter_decision: FilterDecision | None,
        filter_reasons: list[str],
        score: float,
        informative: bool,
        meaningful_words: int = 0,
        skip_labels: list[str] | None = None,
        like_labels: list[str] | None = None,
        hard_like_labels: list[str] | None = None,
        hard_negatives: list | None = None,
        positive_factors: list | None = None,
    ) -> tuple[AIDecision, float, list[str]]:
        """Вычисляет решение по правилам (бизнес-политика §13).

        Приоритет:
        1. HARD USER SKIP (из preferences.yaml) → DISLIKE.
        2. HARD NEGATIVE (извлечён из текста) → DISLIKE.
        3. HARD FILTER REJECT (age/city) → DISLIKE.
        4. HARD LIKE (like_hard из preferences.yaml, напр. «политех») → LIKE.
        5. FILTER REVIEW → REVIEW.
        6. PASS: информативная И чистая анкета → LIKE.
        7. Всё остальное (короткая/неинформативная, но чистая):
           по умолчанию → REVIEW; если в preferences.yaml задано
           ``low_info.action: skip`` → DISLIKE (скипаем пустые анкеты).

        HARD LIKE (шаг 4) стоит ПОСЛЕ hard-negative/filter REJECT, но ДО
        информативности: упоминание жёсткого признака (напр. «политех»)
        превращает короткую/неинформативную анкету в LIKE, однако
        NO_HARD_NEGATIVE-инвариант и явный SKIP/reject его перебивают.

        КЛЮЧЕВОЙ ИНВАРИАНТ: без hard-negative/скипа/reject НИКОГДА не DISLIKE.
        Единственное исключение — явно разрешённое владельцем правило
        ``low_info.action: skip`` (мало информации → скип).
        Информативность — только объём информации, а не оценка личности.
        """
        hard_negatives = list(hard_negatives or [])
        positive_factors = list(positive_factors or [])
        hard_like_labels = list(hard_like_labels or [])
        reasons: list[str] = []

        # 1. HARD USER SKIP
        if skip_labels and self._prefs.scoring.skip_is_hard:
            reasons.append(f"USER_SKIP:{skip_labels[0]}")
            for hn in hard_negatives:
                reasons.append(f"HARD_NEGATIVE:{hn.name}:{hn.evidence}")
            for pf in positive_factors:
                reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
            return AIDecision.DISLIKE, score, reasons

        # 2. HARD NEGATIVE (from FeatureExtractor) — побеждает информативность
        if hard_negatives:
            hn = hard_negatives[0]
            reasons.append(f"HARD_NEGATIVE:{hn.name}:{hn.evidence}")
            if like_labels:
                reasons.append(f"USER_LIKE:{like_labels[0]}")
            for pf in positive_factors:
                reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
            return AIDecision.DISLIKE, score, reasons

        # 3. HARD FILTER REJECT
        if filter_decision == FilterDecision.REJECT:
            reasons.append("FILTER_REJECTED")
            for fr in filter_reasons:
                if fr in ("AGE_OUT_OF_RANGE", "CITY_OUT_OF_RANGE", "AGE_UNKNOWN"):
                    reasons.append(fr)
            if like_labels:
                reasons.append(f"USER_LIKE:{like_labels[0]}")
            return AIDecision.DISLIKE, score, reasons

        # 4. HARD LIKE (like_hard): жёсткий положительный признак (напр.
        # «политех») поднимает решение до LIKE даже для короткой анкеты.
        # Стоит ПОСЛЕ hard-negative (шаг 2) и filter REJECT (шаг 3) — те
        # перебивают его (NO_HARD_NEGATIVE-инвариант сохраняется).
        if hard_like_labels:
            reasons.append(f"USER_LIKE_HARD:{hard_like_labels[0]}")
            for fr in filter_reasons:
                reasons.append(fr)
            for pf in positive_factors:
                reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
            return AIDecision.LIKE, score, reasons

        # 5. FILTER REVIEW
        if filter_decision == FilterDecision.REVIEW:
            reasons.append("FILTER_REVIEW")
            if like_labels:
                reasons.append(f"USER_LIKE:{like_labels[0]}")
            for pf in positive_factors:
                reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
            return AIDecision.REVIEW, score, reasons

        # 6. PASS: информативная И чистая анкета → LIKE
        # (достаточно значимых слов ИЛИ известных признаков, и нет
        # ни одного противопоказания — проверено шагами 2-4).
        for pf in positive_factors:
            reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
        if like_labels:
            reasons.append(f"USER_LIKE:{like_labels[0]}")
        if informative:
            reasons.append("INFORMATIVE_CLEAN")
            return AIDecision.LIKE, score, reasons

        # 7. Короткая/неинформативная, но чистая анкета.
        # По умолчанию → REVIEW (ждём ручного решения владельца).
        # Если владелец в preferences.yaml задал low_info.action: skip —
        # скипаем (DISLIKE → авто-👎), чтобы лента Leo не замирала.
        if self._prefs.low_info.skip:
            reasons.append(
                f"LOW_INFO_SKIP:words={meaningful_words}"
            )
            for pf in positive_factors:
                reasons.append(f"POSITIVE:{pf.name}:{pf.evidence}")
            return AIDecision.DISLIKE, score, reasons
        reasons.append("NO_FEATURES_FOUND")
        return AIDecision.REVIEW, score, reasons

    # ── Фото: сигарета/алкоголь (правило владельца) ──────────────────

    async def apply_already_matched(
        self, result: AIDecisionResult,
    ) -> AIDecisionResult:
        """LIKE → DISLIKE: с этой девушкой уже был взаимный лайк.

        Правило владельца (2026-11-01): с кем уже совпали и общались — второй
        раз не лайкаем (тратит лимит, снова «Берем)» и снова матч). Свой лайк
        без ответа — не причина, её можно лайкать дальше. Факт матча
        коллектор берёт из БД (``Database.was_profile_matched``) — это явный
        признак, инвариант NO_HARD_NEGATIVE_MUST_NOT_BECOME_DISLIKE цел.
        """
        return await self.apply_photo_vice(result, ALREADY_MATCHED_REASON)

    async def apply_photo_vice(
        self, result: AIDecisionResult, reason: str,
    ) -> AIDecisionResult:
        """Переводит LIKE в DISLIKE из-за сигареты/алкоголя на фото.

        Фото проверяет коллектор (``services/photo_vice.py``) и только для
        анкет с решением LIKE; сюда приходит готовый код причины
        ``PHOTO_VICE:<smoke|alcohol>:<p>``. Это явный найденный признак, как
        hard-negative в тексте, поэтому инвариант
        NO_HARD_NEGATIVE_MUST_NOT_BECOME_DISLIKE не нарушается. Решение
        сохраняется НОВОЙ записью ai_decisions (история не переписывается).
        """
        overridden = AIDecisionResult(
            profile_id=result.profile_id,
            decision=AIDecision.DISLIKE,
            combined_score=result.combined_score,
            confidence=result.confidence,
            reasons=[reason, *result.reasons],
            evaluated_at=datetime.now(timezone.utc).isoformat(),
            scoring_version=result.scoring_version,
            informative=result.informative,
            meaningful_words=result.meaningful_words,
        )
        await self._save(overridden)
        logger.info(
            f"DECISION: profile #{result.profile_id} LIKE → DISLIKE ({reason})"
        )
        return overridden

    # ── Фото: модель вкуса решает лайк (photo_taste.mode = decide) ──────

    #: Причины, после которых решение НЕ отдаётся модели фото: явные запреты
    #: в тексте, стоп-слова владельца, возраст/город — и его сильный плюс.
    PHOTO_TASTE_KEEP_PREFIXES = (
        "USER_SKIP", "HARD_NEGATIVE", "FILTER_REJECTED", "USER_LIKE_HARD", "PHOTO_VICE",
    )

    def photo_taste_applies(self, result: AIDecisionResult) -> bool:
        """Можно ли отдать решение модели фото (нет запретов/сильного плюса)."""
        return not any(
            str(r).startswith(self.PHOTO_TASTE_KEEP_PREFIXES) for r in result.reasons
        )

    async def apply_photo_taste(
        self, result: AIDecisionResult, score: float, like: bool, version: str,
    ) -> AIDecisionResult:
        """Решение по модели вкуса: LIKE (верхние like_share анкет) или DISLIKE.

        Вызывается коллектором в режиме decide и только когда
        ``photo_taste_applies`` (текстовые запреты главнее). Сохраняется НОВОЙ
        записью ai_decisions с причиной ``PHOTO_TASTE:<like|dislike>:<score>``;
        прежние причины (текстовые) остаются следом для истории.
        """
        decision = AIDecision.LIKE if like else AIDecision.DISLIKE
        tag = "like" if like else "dislike"
        overridden = AIDecisionResult(
            profile_id=result.profile_id,
            decision=decision,
            combined_score=score,
            confidence=score,
            reasons=[f"PHOTO_TASTE:{tag}:{score:.3f}", *result.reasons],
            evaluated_at=datetime.now(timezone.utc).isoformat(),
            scoring_version=f"photo-taste/{version}" if version else result.scoring_version,
            informative=result.informative,
            meaningful_words=result.meaningful_words,
        )
        await self._save(overridden)
        logger.info(
            f"DECISION: profile #{result.profile_id} {result.decision.value} → "
            f"{decision.value} (модель фото, score {score:.2f})"
        )
        return overridden

    # ── Сохранение и чтение ──────────────────────────────────────────

    async def _save(self, result: AIDecisionResult) -> None:
        """Сохраняет решение в ai_decisions."""
        row_id = await self._db.save_ai_decision(
            profile_id=result.profile_id,
            decision=result.decision.value,
            combined_score=result.combined_score,
            confidence=result.confidence,
            reasons=result.reasons_json(),
            scoring_version=result.scoring_version,
            evaluated_at=result.evaluated_at,
        )
        result.id = row_id

    async def get_latest(self, profile_id: int) -> AIDecisionResult | None:
        """Получает последнее решение для профиля."""
        row = await self._db.get_latest_ai_decision(profile_id)
        if row is None:
            return None
        return self._row_to_result(row)

    async def get_history(self, profile_id: int) -> list[AIDecisionResult]:
        """Получает историю решений для профиля."""
        rows = await self._db.get_ai_decision_history(profile_id)
        return [self._row_to_result(row) for row in rows]

    @staticmethod
    def _row_to_result(row: dict) -> AIDecisionResult:
        """Преобразует dict из БД в AIDecisionResult."""
        reasons_raw = row.get("reasons", "[]")
        reasons = json.loads(reasons_raw) if isinstance(reasons_raw, str) else reasons_raw
        return AIDecisionResult(
            id=row.get("id", 0),
            profile_id=row["profile_id"],
            decision=AIDecision(row["decision"]),
            combined_score=row.get("combined_score", 0.0),
            confidence=row.get("confidence", 0.0),
            reasons=reasons,
            evaluated_at=row.get("evaluated_at", ""),
            scoring_version=row.get("scoring_version", "v1"),
        )

    def _log(self, result: AIDecisionResult, profile: Profile) -> None:
        """Логирует решение."""
        logger.info(
            f"DECISION: profile={profile.name} (#{result.profile_id}), "
            f"decision={result.decision}, score={result.combined_score:.2f}, "
            f"reasons={result.reasons[:3]}, "
            f"scoring_version={result.scoring_version}"
        )
