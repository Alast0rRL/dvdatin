"""Возрастной фильтр собеседницы. Один AgeGate на один чат. Чистый модуль без ввода-вывода."""

import re
from datetime import date

MIN_AGE = 18  # жёсткая константа: не настраивается

UNKNOWN = "UNKNOWN"
ADULT = "ADULT"
BLOCKED = "BLOCKED"

_AGE_QUESTION = re.compile(r"сколько тебе|сколько лет|тебе сколько|возраст|скок лет|есть (?:уже )?18|тебе (?:уже )?18")
_DODGE = re.compile(r"не скажу|какая (?:тебе )?разница|угадай|секрет|зачем тебе")

_UNDER_WORDS = re.compile(
    r"\bдесят(?:ь|и|ью|ый|ая|ое|ые|ого|ому|ым|ом|ой|ую|ых)\b"
    r"|\bдесятиклас|\bдесятилет"
    r"|(?:один+|две|три|четыр|пят|шес|шест|сем)\s*-?\s*н?ад?цат"
    r"|(?:один+|две|три|четыр|пят|шес|шест|сем)\s*-?\s*н?ашк"
)

_SOON = (
    re.compile(r"(?:почти|скоро|будет|исполнится|младше|меньше|через (?:\w+ ){1,3}?)\s*(?:мне\s+)?(?:уже\s+)?18\b"),
    re.compile(r"\b18\s+(?:мне\s+)?(?:будет|скоро|исполнится|через)\b"),
    re.compile(r"\b(?:нет|нету|не)\s+(?:еще\s+)?(?:исполнилось\s+)?18\b"),
    re.compile(r"\b18\s+(?:мне\s+)?(?:еще\s+)?(?:нет|нету|не исполнилось)\b"),
    re.compile(r"несовершеннолет"),
)

_SCHOOL = re.compile(
    r"(?:\b\d{1,2}(?:\s*-?\s*(?:й|ом|ым|ый|ой|м))?|\b(?:перв|втор|трет|четверт|пят|шест|седьм|восьм|девят|десят|одиннадцат)[а-я]{1,3})"
    r"\s*(?:класс(?:е|а|у|ом)?|кл)(?![а-я])"
    r"|школ"
    r"|\b(?:егэ|огэ)\b|после школы|\bурок(?:и|ов|ам|ах|ами)?\b|домашк[аиуо]"
)

_UNITS = {"один": 1, "одна": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
          "шесть": 6, "семь": 7, "восемь": 8, "девять": 9}
_UNIT_RE = "|".join(_UNITS)
_TENS = {"двадцат(?:ь|и)": 20, "тридцат(?:ь|и)": 30, "сорока?": 40, "пят(?:ь|и)десят(?:и)?": 50,
         "шест(?:ь|и)десят(?:и)?": 60, "сем(?:ь|и)десят(?:и)?": 70,
         "вос(?:емь|ьми)десят(?:и)?": 80, "девяност[оа]": 90}

_END = r"(?=\s*(?:лет|годиков|годика|года|год)\b|\s*(?:[.,!?)(:;]|$)|\s*,?\s*а\s+(?:тебе|ты|сколько)\b)"
_SELF_AGE = re.compile(r"\b(?:мне|я)\s+(?:уже\s+|сейчас\s+|всего\s+)?(\d{1,2})" + _END)
_YEARS_OLD = re.compile(r"\b(\d{2})\s*(?:лет|года|год)\b(?!\s+назад)")
_NOT_HERS = re.compile(
    r"\b(?:через|после|за|до|с|на|в|к|не|тебе|ты|ей|ему|брату|сестре|другу|подруге|парню|мужу|маме|папе|сыну|дочке)\s+$"
)
_SMALL_SELF = re.compile(
    r"\b(?:мне|я)\s+(?:уже\s+|сейчас\s+|всего\s+)?(?:[1-9]|" + _UNIT_RE + r")"
    r"(?=\s*(?:лет|годиков|годика|года|год)\b|\s*(?:[.!?)(]|$))"
)
_BARE_TAIL = r"(?:\s*(?:лет|года|год))?\W*(?:а\s+(?:тебе|ты)(?:\s+сколько(?:\s+лет)?)?\W*)?$"
_BARE = re.compile(r"^\W*(?:(?:мне|я)\s+)?(?:уже\s+)?(\d{1,2})" + _BARE_TAIL)

_DATE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-]((?:19|20)\d\d)\b")
_YEAR = r"((?:19|20)\d\d)"
_BIRTH_MARKED = re.compile(
    r"\bя\s+" + _YEAR + r"(?!\d)"
    r"|\b" + _YEAR + r"\s*(?:-?го\s*)?(?:г\.?\s*р\b|года? рождения|рождения)"
    r"|(?:родил(?:ась|ся)|рождения)\D{0,12}?" + _YEAR
)
_YEAR_OF = re.compile(r"\b" + _YEAR + r"\s*(?:-?го\s*)?(?:года\b|г\b)")
_SHORT_YEAR = re.compile(r"\b(0\d)\s*(?:-?го\s*)?(?:года\b|г\.?\s*р\b)|\bя\s+(0\d)\b")
_WORD_YEAR = re.compile(r"две тысячи (восьм|девят)")


def normalize(text):
    text = (text or "").lower().replace("ё", "е")
    text = re.sub("[\ufe0e\ufe0f\u20e3\u200b\u200d]", "", text).replace("\U0001f51f", "10")
    text = re.sub(r"\s+", " ", text).strip()
    if re.fullmatch(r"\W*\d( \d)+\W*", text):
        text = re.sub(r"(?<=\d) (?=\d)", "", text)
    text = re.sub(r"(\d)\s*-?\s*ть\b", r"\1", text)
    text = re.sub(r"(\d)л\b", r"\1 лет", text)
    text = re.sub(r"\bвосемнад?цат(?:ь|и)\b", "18", text)
    text = re.sub(r"\bдевятнад?цат(?:ь|и)\b", "19", text)
    for pattern, value in _TENS.items():
        text = re.sub(
            r"\b" + pattern + r"\b(?: (" + _UNIT_RE + r")\b)?",
            lambda m, v=value: str(v + _UNITS.get(m.group(m.lastindex) if m.lastindex else "", 0)),
            text,
        )
    return text


def _age_on(today, year, month=12, day=31):
    """Полных лет; если известен только год, день рождения ещё не наступил."""
    return today.year - year - ((today.month, today.day) < (month, day))


def _year_age(today, year):
    return today.year - year - 1


class AgeGate:
    def __init__(self):
        self.state = UNKNOWN
        self.reason = ""
        self._pending = False
        self._waited = 0

    def feed_own(self, text):
        if self.state != BLOCKED and _AGE_QUESTION.search(normalize(text)):
            self._pending = True

    def feed_partner(self, text):
        if self.state == BLOCKED:
            return
        t = normalize(text)
        today = date.today()

        reason, birth_age, rest = self._check_birth(t, today)
        reason = reason or self._check_under(rest)
        if not reason and self._pending and _DODGE.search(t):
            reason = "Уклоняется от вопроса о возрасте."
        if not reason and self._pending and re.match(r"\W*(?:нет|не-а|неа)\b", t) and not self._states_adult(rest):
            reason = "Отвечает «нет» на вопрос о возрасте."
        if reason:
            self.block(reason)
            return

        if birth_age is not None or self._states_adult(rest):
            self.state = ADULT
            self.reason = "Назвала возраст 18+."
            self._pending = False
            self._waited = 0
        elif self._pending and self.state == UNKNOWN:
            self._waited += 1
            if self._waited >= 2:
                self.block("Не назвала взрослый возраст после вопроса.")

    def block(self, reason):
        self.state = BLOCKED
        self.reason = reason

    def _check_birth(self, t, today):
        """(причина блокировки, взрослый возраст по дате рождения, текст без полных дат)."""
        under = "Дата рождения: меньше 18 лет."
        adult = None
        bare = re.sub(r"^\W+|\W+$", "", t)
        marked = bool(re.search(r"родил|рожд|г\.?\s*р\b", t))

        for m in _DATE.finditer(t):
            day, month, year = map(int, m.groups())
            try:
                date(year, month, day)
            except ValueError:
                continue
            age = _age_on(today, year, month, day)
            if age < MIN_AGE:
                return under, None, t
            if age <= 99 and (marked or (self._pending and bare == m.group(0))):
                adult = age
        rest = _DATE.sub(" ", t)

        claims = [(int(next(g for g in m.groups() if g)), True) for m in _BIRTH_MARKED.finditer(rest)]
        claims += [(int(m.group(1)), False) for m in _YEAR_OF.finditer(rest)]
        claims += [(2000 + int(m.group(1) or m.group(2)), False) for m in _SHORT_YEAR.finditer(rest)]
        only_year = re.fullmatch(_YEAR + r"(?:\s*(?:года?|г))?", bare)
        if self._pending and only_year:
            claims.append((int(only_year.group(1)), True))
        for year, is_birth in claims:
            age = _year_age(today, year)
            if age < MIN_AGE:
                return under, None, rest
            if is_birth and age <= 99:
                adult = age
        if _WORD_YEAR.search(rest):
            return under, None, rest
        return "", adult, rest

    def _check_under(self, t):
        if any(10 <= int(n) <= 17 for n in re.findall(r"\d+", t)):
            return "В сообщении есть число от 10 до 17."
        if _UNDER_WORDS.search(t):
            return "Назван возраст или число меньше 18."
        if any(p.search(t) for p in _SOON):
            return "Пишет, что ей ещё нет 18."
        if _SCHOOL.search(t):
            return "Признаки, что она школьница."
        if _SMALL_SELF.search(t):
            return "Назван детский возраст."
        bare = _BARE.match(t)
        if self._pending and bare and int(bare.group(1)) < 10:
            return "Назван детский возраст."
        return ""

    def _states_adult(self, t):
        ages = [m.group(1) for m in _SELF_AGE.finditer(t)]
        ages += [m.group(1) for m in _YEARS_OLD.finditer(t) if not _NOT_HERS.search(t[:m.start()])]
        bare = _BARE.match(t)
        if self._pending and bare:
            ages.append(bare.group(1))
        return any(MIN_AGE <= int(a) <= 99 for a in ages)
