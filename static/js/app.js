/* DvAI — единый экран: polling ленты, drawer настроек, подсказки капч. */
(function () {
    'use strict';

    var POLL_MS = 3000;
    var app = document.getElementById('app');
    var feed = document.getElementById('feed');
    var feedMore = document.getElementById('feed-more');
    var drawer = document.getElementById('drawer');
    var backdrop = document.getElementById('drawer-backdrop');

    var reloading = false;
    function handleAuth(r) {
        if (r.status === 401 && !reloading) {
            reloading = true;
            window.location.reload();
            throw new Error('auth');
        }
        return r;
    }

    /* ── Переключатель темы ──────────────────────────────────────── */
    /* Тема применена инлайном ДО отрисовки (partials/theme_boot.html);
       здесь только переключаем и запоминаем выбор. */
    var THEME_KEY = 'dvai.theme';

    function currentTheme() {
        return document.documentElement.getAttribute('data-theme') === 'light'
            ? 'light' : 'dark';
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute('data-theme', theme);
        try {
            localStorage.setItem(THEME_KEY, theme);
        } catch (e) { /* приватный режим — просто не запоминаем */ }
    }

    var themeBtn = document.getElementById('theme-toggle');
    if (themeBtn) {
        themeBtn.addEventListener('click', function () {
            applyTheme(currentTheme() === 'light' ? 'dark' : 'light');
        });
    }

    /* ── Сводка за сутки (в настройках): короткий подсчёт от нуля ──── */
    /* Только украшение: число уже стоит в разметке (без JS — оно же).
       Запускается при открытии панели, чтобы подсчёт было видно. */
    var reduceMotion = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    function animateCounts(root) {
        if (reduceMotion || !window.requestAnimationFrame || !root) return;
        root.querySelectorAll('.stats__value[data-count]').forEach(function (el) {
            var target = parseInt(el.dataset.count, 10);
            if (!target || isNaN(target)) return;
            var start = null;
            var DURATION = 700;
            el.textContent = '0';
            function step(ts) {
                if (start === null) start = ts;
                var k = Math.min(1, (ts - start) / DURATION);
                var eased = 1 - Math.pow(1 - k, 3);
                el.textContent = String(Math.round(target * eased));
                if (k < 1) window.requestAnimationFrame(step);
            }
            window.requestAnimationFrame(step);
        });
    }

    /* ── Аккаунт-исполнитель: переключение сразу по выбору ────────── */
    document.querySelectorAll('select[data-auto-submit]').forEach(function (sel) {
        sel.addEventListener('change', function () {
            if (sel.form) sel.form.submit();
        });
    });

    /* ── Drawer настроек ─────────────────────────────────────────── */
    var lastFocused = null;

    function openDrawer() {
        if (!drawer) return;
        lastFocused = document.activeElement;
        drawer.hidden = false;
        if (backdrop) backdrop.hidden = false;
        document.body.style.overflow = 'hidden';
        if (openBtn) openBtn.setAttribute('aria-expanded', 'true');
        animateCounts(drawer);
        var close = document.getElementById('drawer-close');
        if (close) close.focus();
    }

    function closeDrawer() {
        if (!drawer) return;
        drawer.hidden = true;
        if (backdrop) backdrop.hidden = true;
        document.body.style.overflow = '';
        if (openBtn) openBtn.setAttribute('aria-expanded', 'false');
        if (lastFocused && lastFocused.focus) lastFocused.focus();
    }

    var openBtn = document.getElementById('settings-open');
    if (openBtn) openBtn.addEventListener('click', openDrawer);
    var closeBtn = document.getElementById('drawer-close');
    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
    if (backdrop) backdrop.addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            if (typeof limitOverlay !== 'undefined' && limitOverlay && !limitOverlay.hidden) {
                hideLimitOverlay(true);
            } else if (debugDrawer && !debugDrawer.hidden) {
                closeDebug();
            } else {
                closeDrawer();
            }
        }
    });

    /* ── Тосты живут 5 секунд ────────────────────────────────────── */
    document.querySelectorAll('.toast').forEach(function (t) {
        setTimeout(function () { t.remove(); }, 5000);
    });

    /* ── Битые фото не оставляют дыру в строке ───────────────────── */
    /* Ошибка загрузки не всплывает (error не bubble), поэтому ловим
       в фазе захвата. Пустая .thumbs при этом схлопывается (нет детей). */
    function dropBrokenImage(img) {
        if (img.dataset.broken) return;
        img.dataset.broken = '1';
        img.remove();
    }
    /* Только миниатюры ленты и анкеты в переписке: фото на /rate rate.js
       обрабатывает сам (раньше и его молча удаляли — пустая карточка). */
    var DROPPABLE_IMG = 'img.thumbs__img, .dialogs__photos img';
    document.addEventListener('error', function (e) {
        var t = e.target;
        if (t && t.tagName === 'IMG' && t.matches(DROPPABLE_IMG)) dropBrokenImage(t);
    }, true);
    function sweepBrokenImages(root) {
        (root || document).querySelectorAll('img.thumbs__img').forEach(function (img) {
            if (img.complete && img.naturalWidth === 0) dropBrokenImage(img);
        });
    }
    sweepBrokenImages(document);

    /* ── Подсказки капч подставляют текст в поле ответа ──────────── */
    function bindSuggestions(root) {
        (root || document).querySelectorAll('.chip[data-suggest]').forEach(function (chip) {
            if (chip.dataset.bound) return;
            chip.dataset.bound = '1';
            chip.addEventListener('click', function () {
                var box = chip.closest('.pending__item, .row--captcha');
                var input = box && box.querySelector('input[name="answer"]');
                if (input) {
                    input.value = chip.dataset.suggest || chip.textContent.trim();
                    input.focus();
                }
            });
        });
    }
    bindSuggestions(document);

    /* ── Фильтр по решению + поиск по имени/городу ───────────────── */
    /* Работают по data-атрибутам строк (проставлены в app_feed.html),
       поэтому перерисовка ленты не сбрасывает выбранный фильтр. */
    var filter = 'ALL';
    var query = '';

    function rowMatches(row) {
        if (filter !== 'ALL' && row.dataset.decision !== filter) return false;
        if (query) {
            var name = (row.dataset.name || '').toLowerCase();
            if (name.indexOf(query) === -1) return false;
        }
        return true;
    }

    function applyFilter() {
        if (!feed) return;
        var shown = 0;
        var total = 0;
        feed.querySelectorAll('.row').forEach(function (row) {
            total += 1;
            var ok = rowMatches(row);
            row.hidden = !ok;
            if (ok) shown += 1;
        });
        var counter = document.getElementById('feed-count');
        if (counter) counter.textContent = (query || filter !== 'ALL')
            ? shown + ' из ' + total
            : total + ((app && app.dataset.view === 'smart') ? ' решений' : ' событий');
    }

    var seg = document.getElementById('filter-seg');
    if (seg) {
        seg.addEventListener('click', function (e) {
            var btn = e.target.closest('.seg__btn');
            if (!btn) return;
            filter = btn.dataset.filter || 'ALL';
            seg.querySelectorAll('.seg__btn').forEach(function (b) {
                var on = b === btn;
                b.classList.toggle('is-active', on);
                b.setAttribute('aria-pressed', on ? 'true' : 'false');
            });
            applyFilter();
        });
    }

    var search = document.getElementById('feed-search');
    if (search) {
        search.addEventListener('input', function () {
            query = search.value.trim().toLowerCase();
            applyFilter();
        });
    }

    /* ── Лента ───────────────────────────────────────────────────── */
    /* Свежие сообщения — СВЕРХУ (сразу под панелью управления). «У верха» —
       значит, пользователь смотрит на свежее и новые строки можно показать. */
    function atTop() {
        return window.scrollY < 200;
    }

    /* Сколько страниц ленты сейчас показано (1 = только свежие). Храним в
       dataset — перерисовка по polling НЕ должна схлопывать загруженную
       историю обратно к первой странице. */
    function loadedPages() {
        var n = parseInt((app && app.dataset.pagesLoaded) || '1', 10);
        return (!n || isNaN(n) || n < 1) ? 1 : n;
    }
    function setLoadedPages(n) {
        if (app) app.dataset.pagesLoaded = String(Math.max(1, n || 1));
    }
    setLoadedPages(loadedPages());

    /* Время сообщений хранится в UTC (message_date Telegram). Telegram
       показывает местное время — переводим, иначе лента «отстаёт» на часы. */
    function localizeTimes(root) {
        (root || document).querySelectorAll('time.row__time[datetime]').forEach(function (t) {
            var d = new Date(t.getAttribute('datetime'));
            if (isNaN(d.getTime())) return;
            t.textContent = ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
            t.title = d.toLocaleString();
        });
    }
    localizeTimes(feed);

    /* Открываемся сверху — на самом свежем (лента идёт от новых к старым).
       Браузер не должен восстанавливать прежнюю позицию прокрутки. */
    if (feed) {
        if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
        window.scrollTo(0, 0);
    }

    function fetchPage(page) {
        return fetch('/chat/feed?page=' + page, {headers: {'X-Requested-With': 'fetch'}})
            .then(handleAuth)
            .then(function (r) { return r.json(); });
    }

    function setLoadMoreState(pagesLoaded, totalPages) {
        if (!feedMore) return;
        var btn = feedMore.querySelector('#load-older');
        if (!btn) {
            if (pagesLoaded >= 1 && totalPages > pagesLoaded) {
                feedMore.innerHTML = '<button type="button" class="btn btn--ghost" id="load-older" ' +
                    'data-page="' + (pagesLoaded + 1) + '">Показать более ранние</button>';
                bindLoadMore();
            }
            return;
        }
        btn.dataset.page = pagesLoaded + 1;
        btn.hidden = pagesLoaded >= totalPages;
    }

    function bindLoadMore() {
        var btn = feedMore && feedMore.querySelector('#load-older');
        if (!btn || btn.dataset.bound) return;
        btn.dataset.bound = '1';
        btn.addEventListener('click', function () {
            var next = parseInt(btn.dataset.page || '2', 10);
            if (!next || isNaN(next)) return;
            fetchPage(next)
                .then(function (data) {
                    // Страница 1 = свежие, дальше — более ранние → дописываем вниз.
                    feed.insertAdjacentHTML('beforeend', data.feed);
                    localizeTimes(feed);
                    setLoadedPages(next);
                    setLoadMoreState(next, data.total_pages || 1);
                    bindSuggestions(feed);
                    sweepBrokenImages(feed);
                    applyFilter();
                })
                .catch(function () { /* следующая попытка */ });
        });
    }
    bindLoadMore();

    /* Полная перерисовка ВСЕХ загруженных страниц. Раньше polling заменял
       ленту только первой страницей — вся подгруженная история исчезала, а
       позиция скролла сбрасывалась («лента съезжает»). Теперь тянем страницы
       1..N одним срезом: сверху — самые свежие. */
    function refreshFeed() {
        var wasAtTop = atTop();
        var before = document.body.offsetHeight;
        var n = loadedPages();
        // Один срез на все загруженные страницы: параллельные запросы по
        // OFFSET разъезжались, если между ними приходило новое сообщение.
        return fetch('/chat/feed?page=1&pages=' + n, {headers: {'X-Requested-With': 'fetch'}})
            .then(handleAuth)
            .then(function (r) { return r.json(); })
            .then(function (first) {
                var totalPages = first.total_pages || 1;
                if (n > totalPages) n = totalPages;
                setLoadedPages(n);
                var banner = document.getElementById('stream-banner');
                if (banner && typeof first.banner === 'string') {
                    banner.innerHTML = first.banner;
                }
                if (first.bot_error) showBotError(first.bot_error);
                // Капчи — целиком в своём контейнере. Раньше удалялся только
                // #pending, а блоки «бот нажал…» (без id) копились при каждом
                // обновлении и вставались под панель фильтров.
                var captchas = document.getElementById('captchas');
                if (captchas && typeof first.pending === 'string') {
                    captchas.innerHTML = first.pending;
                }
                feed.innerHTML = first.feed || '';
                localizeTimes(feed);
                if (app) {
                    app.dataset.page = String(first.page || 1);
                    app.dataset.totalPages = String(totalPages);
                }
                setLoadMoreState(n, totalPages);
                bindSuggestions(document);
                sweepBrokenImages(feed);
                applyFilter();
                if (wasAtTop) {
                    window.scrollTo(0, 0);
                } else {
                    // Пользователь читает историю ниже — новые строки встают
                    // СВЕРХУ и сдвигают её; держим позицию по дельте высоты.
                    window.scrollTo(
                        0, window.scrollY + (document.body.offsetHeight - before)
                    );
                }
            })
            .catch(function () { /* не сеть — ждём следующий тик */ });
    }

    /* ── Всплывающее окно ошибки бота ───────────────────────────────── */
    /* Ошибку пишет бот (app_state.bot_error); показываем, пока владелец не
       нажал «Понятно» — тогда её время запоминается в localStorage и та же
       ошибка больше не всплывает, новая — всплывёт. Только textContent. */
    var BOT_ERROR_SEEN = 'dvai.botErrorSeen';
    var botErrorBox = document.getElementById('bot-error');

    function botErrorSeen() {
        try { return localStorage.getItem(BOT_ERROR_SEEN) || ''; } catch (e) { return ''; }
    }

    function showBotError(err) {
        if (!botErrorBox || !err || !err.at || err.at === botErrorSeen()) return;
        document.getElementById('bot-error-text').textContent = err.message || '';
        var when = new Date(err.at);
        var meta = isNaN(when) ? err.at : when.toLocaleString();
        if (err.count > 1) meta += ' · повторов: ' + err.count;
        if (err.where) meta += ' · ' + err.where;
        document.getElementById('bot-error-meta').textContent = meta;
        botErrorBox.dataset.at = err.at;
        botErrorBox.hidden = false;
    }

    if (botErrorBox) {
        document.getElementById('bot-error-close').addEventListener('click', function () {
            try { localStorage.setItem(BOT_ERROR_SEEN, botErrorBox.dataset.at || ''); } catch (e) { /* приватный режим */ }
            botErrorBox.hidden = true;
        });
        try { showBotError(JSON.parse(botErrorBox.dataset.error || '{}')); } catch (e) { /* пусто */ }
    }

    /* ── Лимит ❤️ — окно на весь экран ─────────────────────────── */
    var LIMIT_SEEN_PREFIX = 'dvai.likeLimitSeen:';
    var limitOverlay = document.getElementById('limit-overlay');
    var limitFirstCheck = true;

    function showLimitOverlay(text, keys) {
        if (!limitOverlay) return;
        var textEl = document.getElementById('limit-overlay-text');
        if (textEl) textEl.textContent = text;
        limitOverlay.dataset.seenKeys = keys.join('|');
        limitOverlay.hidden = false;
        var ok = document.getElementById('limit-overlay-ok');
        if (ok) ok.focus();
    }

    function hideLimitOverlay(markSeen) {
        if (!limitOverlay) return;
        if (markSeen && limitOverlay.dataset.seenKeys) {
            var keys = limitOverlay.dataset.seenKeys.split('|');
            for (var i = 0; i < keys.length; i++) {
                if (!keys[i]) continue;
                try { localStorage.setItem(keys[i], '1'); } catch (e) { /* приватный режим */ }
            }
        }
        limitOverlay.hidden = true;
    }

    if (limitOverlay) {
        var limitOk = document.getElementById('limit-overlay-ok');
        if (limitOk) limitOk.addEventListener('click', function () { hideLimitOverlay(true); });
    }

    function checkLikeLimits(list) {
        if (!limitOverlay || !list || !list.length) { limitFirstCheck = false; return; }
        var unseen = [];
        var keys = [];
        for (var i = 0; i < list.length; i++) {
            var item = list[i] || {};
            var key = LIMIT_SEEN_PREFIX + (item.account || '') + ':' + Math.round(Number(item.until) || 0);
            var seen = false;
            try { seen = localStorage.getItem(key) === '1'; } catch (e) { seen = false; }
            if (!seen) {
                unseen.push(item);
                keys.push(key);
            }
        }
        var first = limitFirstCheck;
        limitFirstCheck = false;
        if (!unseen.length) return;
        if (first && limitOverlay.dataset.server === '1') {
            for (var j = 0; j < keys.length; j++) {
                try { localStorage.setItem(keys[j], '1'); } catch (e) { /* приватный режим */ }
            }
            return;
        }
        if (!limitOverlay.hidden) return;
        var parts = [];
        for (var k = 0; k < unseen.length; k++) {
            var it = unseen[k];
            var d = new Date((Number(it.until) || 0) * 1000);
            var hh = String(d.getHours());
            var mm = String(d.getMinutes());
            if (hh.length < 2) hh = '0' + hh;
            if (mm.length < 2) mm = '0' + mm;
            parts.push('У аккаунта «' + (it.label || it.account || 'общий') + '» закончились ❤️ на сегодня. Лайки вернутся в ' + hh + ':' + mm + '. Скроллинг выключен — включи его снова после этого времени.');
        }
        showLimitOverlay(parts.join(' '), keys);
    }

    function poll() {
        if (!app) return;
        fetch('/chat/new-count', {headers: {'X-Requested-With': 'fetch'}})
            .then(handleAuth)
            .then(function (r) { return r.json(); })
            .then(function (sig) {
                if (sig && sig.like_limits) checkLikeLimits(sig.like_limits);
                if (sig && sig.signature && sig.signature !== app.dataset.sig) {
                    app.dataset.sig = sig.signature;
                    return refreshFeed();
                }
            })
            .catch(function () { /* тихо */ });
    }

    /* ── Debug-консоль (Stage 9) ─────────────────────────────────── */
    /* Снимок состояния + последние логи из памяти (/chat/debug).
       Обновляется, пока панель открыта, — чтобы ловить «прямо сейчас». */
    var debugDrawer = document.getElementById('debug-drawer');
    var debugBackdrop = document.getElementById('debug-backdrop');
    var debugStateBox = document.getElementById('debug-state');
    var debugLogsBox = document.getElementById('debug-logs');
    var debugOpenBtn = document.getElementById('debug-open');
    var debugTimer = null;

    function openDebug() {
        if (!debugDrawer) return;
        debugDrawer.hidden = false;
        if (debugBackdrop) debugBackdrop.hidden = false;
        document.body.style.overflow = 'hidden';
        if (debugOpenBtn) debugOpenBtn.setAttribute('aria-expanded', 'true');
        refreshDebug();
        if (debugTimer) clearInterval(debugTimer);
        debugTimer = setInterval(refreshDebug, POLL_MS);
        var close = document.getElementById('debug-close');
        if (close) close.focus();
    }

    function closeDebug() {
        if (!debugDrawer) return;
        debugDrawer.hidden = true;
        if (debugBackdrop) debugBackdrop.hidden = true;
        document.body.style.overflow = '';
        if (debugOpenBtn) debugOpenBtn.setAttribute('aria-expanded', 'false');
        if (debugTimer) { clearInterval(debugTimer); debugTimer = null; }
    }

    function fmtTs(state) {
        return (state && state.generated_at) ? ' снимок ' + state.generated_at : '';
    }

    /* Лимит ❤️ — на аккаунт: {session: unix-ts}. Истёкшие не показываем. */
    function fmtLikeLimits(limits) {
        if (!limits || typeof limits !== 'object') return limits || '—';
        var now = Date.now() / 1000;
        var parts = Object.keys(limits).filter(function (k) {
            return parseFloat(limits[k]) > now;
        }).map(function (k) {
            var d = new Date(parseFloat(limits[k]) * 1000);
            return (k || 'общий') + ' ' + ('0' + d.getHours()).slice(-2) + ':' +
                ('0' + d.getMinutes()).slice(-2);
        });
        return parts.length ? parts.join(', ') : '—';
    }

    function renderDebugState(state) {
        if (!debugStateBox) return;
        state = state || {};
        var counts = state.counts || {};
        var signals = state.signals || {};
        var err = state.stream_error;
        var lines = [
            'режим: ' + (state.mode || '—') + '   аккаунт: ' + (state.account_session || '—'),
            'сбой потока: ' + (err ? (err.reason || err.message || 'да') + ' @ ' + (err.at || '') : 'нет'),
            '❤️ лимит до: ' + fmtLikeLimits(state.likes_exhausted_until),
            'счётчики: raw=' + (counts.raw_messages || 0) +
                ' sent=' + (counts.sent_messages || 0) +
                ' auto=' + (counts.auto_actions || 0) +
                ' profiles=' + (counts.profiles || 0) +
                ' pm=' + (counts.profile_messages || 0) +
                ' капчи=' + (counts.pending_captchas || 0),
            'сигналы: raw=' + (signals.max_raw || '—') +
                ' sent=' + (signals.max_sent || '—') +
                ' auto=' + (signals.max_auto || '—')
        ];
        var actions = state.last_auto_actions || [];
        if (actions.length) {
            lines.push('', 'последние авто-действия:');
            actions.forEach(function (a) {
                lines.push('  ' + (a.sent_at || '') + '  ' + (a.action || '') +
                    ' / ' + (a.decision || '') + '  #' + (a.profile_id == null ? '?' : a.profile_id) +
                    '  ' + (a.message_text || ''));
            });
        }
        debugStateBox.textContent = fmtTs(state) + '\n' + lines.join('\n');
    }

    function renderDebugLogs(logs) {
        if (!debugLogsBox) return;
        debugLogsBox.textContent = '';
        if (!logs || !logs.length) {
            var empty = document.createElement('div');
            empty.className = 'debug__empty';
            empty.textContent = 'Нет записей (поднимите уровень или подождите).';
            debugLogsBox.appendChild(empty);
            return;
        }
        logs.forEach(function (entry) {
            var row = document.createElement('div');
            row.className = 'debug__log debug__log--' + (entry.level || 'info').toLowerCase();
            var meta = document.createElement('span');
            meta.className = 'debug__log-meta';
            var lvl = document.createElement('span');
            lvl.className = 'debug__log-level';
            lvl.textContent = (entry.level || '').padEnd(8);
            var ts = document.createTextNode((entry.ts || '').slice(-8) + ' ');
            meta.appendChild(ts);
            meta.appendChild(lvl);
            var msg = document.createElement('span');
            msg.className = 'debug__log-msg';
            msg.textContent = entry.message || '';
            row.appendChild(meta);
            row.appendChild(msg);
            debugLogsBox.appendChild(row);
        });
        debugLogsBox.scrollTop = debugLogsBox.scrollHeight;
    }

    function refreshDebug() {
        if (!debugDrawer || debugDrawer.hidden) return;
        var levelSel = document.getElementById('debug-level');
        var level = levelSel ? levelSel.value : '';
        var url = '/chat/debug?limit=300' + (level ? '&level=' + encodeURIComponent(level) : '');
        fetch(url, {headers: {'X-Requested-With': 'fetch'}})
            .then(handleAuth)
            .then(function (r) { return r.json(); })
            .then(function (data) {
                renderDebugState(data.state);
                renderDebugLogs(data.logs);
            })
            .catch(function () { /* тихо: следующий тик */ });
    }

    if (debugOpenBtn) debugOpenBtn.addEventListener('click', openDebug);
    var debugCloseBtn = document.getElementById('debug-close');
    if (debugCloseBtn) debugCloseBtn.addEventListener('click', closeDebug);
    if (debugBackdrop) debugBackdrop.addEventListener('click', closeDebug);
    var debugRefreshBtn = document.getElementById('debug-refresh');
    if (debugRefreshBtn) debugRefreshBtn.addEventListener('click', refreshDebug);
    var debugLevelSel = document.getElementById('debug-level');
    if (debugLevelSel) debugLevelSel.addEventListener('change', refreshDebug);

    /* ── Просмотр фото поверх ленты ─────────────────────────────────
       Клик по миниатюре открывает <dialog> вместо новой вкладки; ← → листают
       фото этой же анкеты (альбом), Esc / клик по фону закрывают. Ctrl/Cmd/
       средняя кнопка — как раньше, новая вкладка. */
    var lightbox = null;
    var lbImg, lbCount, lbPrev, lbNext;
    var lbUrls = [];
    var lbIndex = 0;

    function buildLightbox() {
        lightbox = document.createElement('dialog');
        lightbox.className = 'lightbox';
        lightbox.id = 'lightbox';
        lightbox.setAttribute('aria-label', 'Просмотр фото');
        var bar = document.createElement('div');
        bar.className = 'lightbox__bar';
        lbCount = document.createElement('span');
        lbCount.className = 'lightbox__count';
        var close = document.createElement('button');
        close.type = 'button';
        close.className = 'icon-btn';
        close.setAttribute('aria-label', 'Закрыть');
        close.title = 'Закрыть (Esc)';
        close.textContent = '✕';
        close.addEventListener('click', function () { lightbox.close(); });
        bar.appendChild(lbCount);
        bar.appendChild(close);
        lbPrev = document.createElement('button');
        lbPrev.type = 'button';
        lbPrev.className = 'lightbox__nav';
        lbPrev.setAttribute('aria-label', 'Предыдущее фото');
        lbPrev.textContent = '‹';
        lbPrev.addEventListener('click', function () { showPhoto(lbIndex - 1); });
        lbNext = document.createElement('button');
        lbNext.type = 'button';
        lbNext.className = 'lightbox__nav';
        lbNext.setAttribute('aria-label', 'Следующее фото');
        lbNext.textContent = '›';
        lbNext.addEventListener('click', function () { showPhoto(lbIndex + 1); });
        lbImg = document.createElement('img');
        lbImg.className = 'lightbox__img';
        lbImg.alt = 'фото';
        lightbox.appendChild(bar);
        lightbox.appendChild(lbPrev);
        lightbox.appendChild(lbImg);
        lightbox.appendChild(lbNext);
        // Клик мимо фото и кнопок (по самому dialog) — закрыть.
        lightbox.addEventListener('click', function (e) {
            if (e.target === lightbox) lightbox.close();
        });
        lightbox.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowLeft') { e.preventDefault(); showPhoto(lbIndex - 1); }
            if (e.key === 'ArrowRight') { e.preventDefault(); showPhoto(lbIndex + 1); }
        });
        document.body.appendChild(lightbox);
    }

    function showPhoto(i) {
        if (i < 0 || i >= lbUrls.length) return;
        lbIndex = i;
        lbImg.src = lbUrls[i];
        lbCount.textContent = lbUrls.length > 1 ? (i + 1) + ' / ' + lbUrls.length : '';
        lbPrev.disabled = i === 0;
        lbNext.disabled = i === lbUrls.length - 1;
    }

    function openLightbox(link) {
        if (typeof HTMLDialogElement === 'undefined') return false;
        if (!lightbox) buildLightbox();
        var group = link.closest('.thumbs');
        var links = group ? group.querySelectorAll('a.thumbs__item') : [link];
        lbUrls = [];
        var start = 0;
        for (var i = 0; i < links.length; i++) {
            if (links[i] === link) start = i;
            lbUrls.push(links[i].href);
        }
        showPhoto(start);
        lightbox.showModal();
        return true;
    }

    document.addEventListener('click', function (e) {
        if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
        var link = e.target.closest && e.target.closest('a.thumbs__item');
        if (!link) return;
        if (openLightbox(link)) e.preventDefault();
    });

    if (app) {
        setInterval(poll, POLL_MS);
        applyFilter();
        window.dvai = {
            refreshFeed: refreshFeed, openDrawer: openDrawer, closeDrawer: closeDrawer,
            openDebug: openDebug, closeDebug: closeDebug
        };
    }
})();
