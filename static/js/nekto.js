// Вкладка «Некто» (18+): опрос состояния, экран, подсказки, отправка владельцем.
(() => {
    const root = document.getElementById('nekto');
    if (!root) return;
    let csrf = root.dataset.csrf;
    const $ = id => document.getElementById(id);
    const status = $('nk-status'), alertBox = $('nk-alert'), list = $('nk-messages');
    const hintsBox = $('nk-hints'), text = $('nk-text'), sendBtn = $('nk-send-btn');
    const img = $('nk-screen'), empty = $('nk-screen-empty');
    let lastScreen = 0, lastMessages = '';

    async function post(url, data = {}) {
        const body = new URLSearchParams({...data, csrf_token: csrf});
        const resp = await fetch(url, {method: 'POST', body, headers: {'X-Requested-With': 'fetch'}});
        const json = await resp.json().catch(() => ({ok: false, error: 'Ошибка сервера'}));
        if (json.csrf_token) csrf = json.csrf_token;
        if (!json.ok && json.error) status.textContent = json.error;
        return json;
    }

    function render(v) {
        $('nk-start').hidden = v.running || v.starting;
        $('nk-stop').hidden = !(v.running || v.starting);
        $('nk-end').hidden = !v.open;
        if (v.error) status.textContent = v.error;
        else if (v.starting) status.textContent = 'Запускаю браузер…';
        else if (!v.running) status.textContent = 'Браузер выключен.';
        else if (!v.profile_ok) status.textContent = 'Заполни «Обо мне»: возраст 18+.';
        else if (!v.open) status.textContent = v.filter_ok
            ? 'Фильтр 18+ стоит. Нажми «Начать чат» на экране справа.'
            : (v.filter_reason || '') + ' Выбери на экране справа свой пол, свой возраст и возраст собеседника от 18.';
        else status.textContent = v.state === 'ADULT' ? 'Возраст 18+ назван.' : 'Возраст собеседницы пока неизвестен — спроси.';

        const blocked = v.open && (!v.filter_ok || v.state === 'BLOCKED');
        alertBox.hidden = !blocked;
        if (blocked) alertBox.textContent = (v.state === 'BLOCKED' ? v.reason : v.filter_reason)
            + ' Подсказки и отправка выключены. Заверши этот чат.';

        const sig = JSON.stringify(v.messages);
        if (sig !== lastMessages) {
            lastMessages = sig;
            list.textContent = '';
            for (const m of v.messages) {
                const div = document.createElement('div');
                div.className = 'nekto__msg' + (m.own ? ' nekto__msg--own' : '');
                div.textContent = m.text;
                list.appendChild(div);
            }
            list.scrollTop = list.scrollHeight;
        }

        hintsBox.textContent = '';
        for (const option of v.options) {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'nekto__hint';
            b.textContent = option;
            b.title = 'Вставить в поле';
            b.addEventListener('click', () => { text.value = option; text.focus(); });
            hintsBox.appendChild(b);
        }
        text.disabled = sendBtn.disabled = !v.can_send;

        if (v.running && v.screen_at && v.screen_at !== lastScreen) {
            lastScreen = v.screen_at;
            img.src = 'screen.jpg?t=' + encodeURIComponent(v.screen_at);
            img.hidden = false;
            empty.hidden = true;
        } else if (!v.running) {
            img.hidden = true;
            empty.hidden = false;
        }
    }

    async function poll() {
        try {
            const resp = await fetch('state', {headers: {'X-Requested-With': 'fetch'}});
            if (resp.ok) render(await resp.json());
        } catch (e) { /* сеть моргнула — следующий опрос */ }
        setTimeout(poll, document.hidden ? 5000 : 1200);
    }

    $('nk-start').addEventListener('click', () => post('start'));
    $('nk-stop').addEventListener('click', () => post('stop'));
    $('nk-end').addEventListener('click', () => {
        if (confirm('Завершить чат на Некто?')) post('end');
    });
    img.addEventListener('click', e => {
        const r = img.getBoundingClientRect();
        post('click', {x: ((e.clientX - r.left) / r.width).toFixed(4), y: ((e.clientY - r.top) / r.height).toFixed(4)});
    });
    let wheelAcc = 0, wheelTimer = null;
    img.addEventListener('wheel', e => {
        e.preventDefault();
        wheelAcc += e.deltaY;
        clearTimeout(wheelTimer);
        wheelTimer = setTimeout(() => { post('scroll', {dy: Math.round(wheelAcc)}); wheelAcc = 0; }, 150);
    }, {passive: false});
    $('nk-send').addEventListener('submit', async e => {
        e.preventDefault();
        const value = text.value.trim();
        if (!value) return;
        const res = await post('send', {text: value});
        if (res.ok) text.value = '';
    });
    text.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('nk-send').requestSubmit(); }
    });
    $('nk-profile').addEventListener('submit', async e => {
        e.preventDefault();
        const res = await post('profile', Object.fromEntries(new FormData(e.target)));
        if (res.ok) status.textContent = 'Профиль сохранён.';
    });
    poll();
})();
