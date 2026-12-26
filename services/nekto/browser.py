"""Браузер nekto.me на сервере для вкладки «Некто» сайта DvAI (только 18+).

Chromium без окна живёт в своём потоке (sync Playwright нельзя трогать из
других потоков). Сайт DvAI шлёт команды через очередь и читает снимок:
переписку, фильтр поиска и картинку экрана.

На странице Некто браузер делает только то, что владелец сам нажал на сайте
DvAI: клик в точку экрана (настройка поиска, «Начать чат», капча), ввод и
отправка ЕГО текста (кнопка «Отправить»), «Завершить». Сам браузер ничего не
пишет и не отправляет. Переписка не сохраняется и не пишется в лог.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

URL = "https://nekto.me/chat/#/"
VIEWPORT = {"width": 1000, "height": 900}
#: Нет запросов от страницы дольше — браузер закрывается сам.
IDLE_STOP_SEC = 20 * 60
#: Как часто обновлять снимок экрана.
SCREEN_EVERY_SEC = 1.5

INPUT_FIELD = ".emojionearea-editor"
STOP_SELECTORS = (
    "button.talk_over_button:has-text('Завершить')",
    "button:has-text('Завершить')",
)
CONFIRM = ".swal2-confirm"

READ_PAGE = """() => {
    const visible = el => !!el && el.getClientRects().length > 0
        && getComputedStyle(el).visibility !== 'hidden';
    const ended = [...document.querySelectorAll('button')]
        .some(b => b.textContent.includes('Начать новый чат') && visible(b));
    const open = [...document.querySelectorAll('.emojionearea-editor')].some(visible)
        && !ended && !document.querySelector('#searchCompanyBtn');
    const messages = [...document.querySelectorAll('.window_chat_dialog_text')].map(el => {
        const block = el.closest('.mess_block');
        return {own: !!block && block.classList.contains('self'), text: el.textContent};
    });
    let params = null;
    try { params = JSON.parse(localStorage.getItem('storage_v2')).user.searchParams; } catch (e) {}
    return {open, ended, messages, params};
}"""


@dataclass
class Snapshot:
    running: bool = False
    starting: bool = False
    error: str = ""
    open: bool = False
    ended: bool = False
    messages: list[dict[str, Any]] = field(default_factory=list)
    params: Any = None
    screen: bytes = b""
    screen_at: float = 0.0


class NektoBrowser:
    """Один браузер на процесс DvAI (владелец один)."""

    def __init__(self, user_data_dir: str | Path = "data/nekto_browser",
                 headless: bool = True) -> None:
        self._user_data_dir = str(user_data_dir)
        self._headless = headless
        self._lock = threading.Lock()
        self._snap = Snapshot()
        self._commands: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._touched = time.time()

    # ── Из потоков сайта ───────────────────────────────────────────────

    def snapshot(self) -> Snapshot:
        self._touched = time.time()
        with self._lock:
            s = self._snap
            return Snapshot(
                running=s.running, starting=s.starting, error=s.error,
                open=s.open, ended=s.ended, messages=list(s.messages),
                params=s.params, screen=s.screen, screen_at=s.screen_at,
            )

    def start(self) -> None:
        self._touched = time.time()
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            self._snap = Snapshot(starting=True)
        self._commands = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="nekto-browser", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._commands.put(("stop", None))

    def click(self, x: float, y: float) -> None:
        """Клик владельца по картинке экрана (доли 0..1 от ширины/высоты)."""
        self._touched = time.time()
        self._commands.put(("click", (float(x), float(y))))

    def scroll(self, dy: float) -> None:
        """Прокрутка экрана Некто колесом мыши на картинке."""
        self._touched = time.time()
        self._commands.put(("scroll", max(-2000.0, min(2000.0, float(dy)))))

    def send_text(self, text: str) -> None:
        """Текст, который владелец сам написал и сам отправил на сайте DvAI."""
        self._touched = time.time()
        self._commands.put(("send", text))

    def end_chat(self) -> None:
        self._touched = time.time()
        self._commands.put(("end", None))

    # ── Поток браузера ─────────────────────────────────────────────────

    def _set(self, **kw: Any) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self._snap, k, v)

    def _run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self._set(starting=False, error="На сервере нет Playwright")
            return
        try:
            with sync_playwright() as p:
                Path(self._user_data_dir).mkdir(parents=True, exist_ok=True)
                ctx = p.chromium.launch_persistent_context(
                    self._user_data_dir, headless=self._headless,
                    viewport=VIEWPORT, locale="ru-RU",
                )
                try:
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
                    self._set(running=True, starting=False, error="")
                    logger.info("Некто: браузер запущен")
                    self._loop(page)
                finally:
                    ctx.close()
        except Exception as e:  # noqa: BLE001 — показать владельцу и выйти
            logger.error(f"Некто: браузер упал: {type(e).__name__}")
            self._set(error=f"Браузер остановился: {type(e).__name__}")
        finally:
            self._set(running=False, starting=False, open=False, messages=[])
            logger.info("Некто: браузер закрыт")

    def _loop(self, page: Any) -> None:
        last_screen = 0.0
        while True:
            if time.time() - self._touched > IDLE_STOP_SEC:
                logger.info("Некто: страницу давно не открывали — закрываю браузер")
                return
            try:
                cmd, arg = self._commands.get(timeout=0.4)
            except queue.Empty:
                cmd, arg = "", None
            if cmd == "stop":
                return
            try:
                if cmd == "click":
                    x, y = arg
                    page.mouse.click(
                        max(0.0, min(1.0, x)) * VIEWPORT["width"],
                        max(0.0, min(1.0, y)) * VIEWPORT["height"],
                    )
                    last_screen = 0.0
                elif cmd == "scroll":
                    page.mouse.wheel(0, arg)
                    last_screen = 0.0
                elif cmd == "send":
                    self._type_and_send(page, arg)
                elif cmd == "end":
                    self._end_chat(page)
                    last_screen = 0.0
                data = page.evaluate(READ_PAGE)
                self._set(
                    open=bool(data.get("open")), ended=bool(data.get("ended")),
                    messages=[
                        {"own": bool(m.get("own")), "text": str(m.get("text") or "")}
                        for m in data.get("messages") or []
                    ],
                    params=data.get("params"),
                )
                now = time.time()
                if now - last_screen >= SCREEN_EVERY_SEC:
                    shot = page.screenshot(type="jpeg", quality=60)
                    self._set(screen=shot, screen_at=now)
                    last_screen = now
            except Exception as e:  # noqa: BLE001 — страница перезагружается
                logger.debug(f"Некто: шаг пропущен ({type(e).__name__})")

    @staticmethod
    def _type_and_send(page: Any, text: str) -> None:
        editor = page.query_selector(INPUT_FIELD)
        if editor is None or not editor.is_visible():
            return
        page.click(INPUT_FIELD)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.keyboard.insert_text(text)
        page.keyboard.press("Enter")

    @staticmethod
    def _end_chat(page: Any) -> None:
        for selector in STOP_SELECTORS:
            button = page.query_selector(selector)
            if button is not None and button.is_visible():
                button.click(timeout=3000)
                break
        else:
            return
        page.wait_for_timeout(500)
        confirm = page.query_selector(CONFIRM)
        if confirm is not None and confirm.is_visible():
            confirm.click(timeout=3000)
