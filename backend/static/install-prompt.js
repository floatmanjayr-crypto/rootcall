/* "Add RootCaller to your Home Screen" prompt. Shown only on phones and tablets that have not installed it yet. */
(function () {
    var DISMISS_KEY = 'rc_install_dismissed';
    var HIDE_DAYS = 30;
    var deferred = null;

    window.addEventListener('beforeinstallprompt', function (event) {
        event.preventDefault();
        deferred = event;
        document.querySelectorAll('[data-rc-install-native]').forEach(function (b) { b.hidden = false; });
        document.querySelectorAll('[data-rc-install-steps]').forEach(function (s) { s.hidden = true; });
    });
    window.addEventListener('appinstalled', function () {
        document.querySelectorAll('.rc-install').forEach(function (n) { n.remove(); });
    });

    function platform() {
        var ua = navigator.userAgent || '';
        if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'ios';
        if (/Android/.test(ua)) return 'android';
        return '';
    }
    function installed() {
        return window.navigator.standalone === true ||
            (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches);
    }
    function dismissedRecently() {
        try {
            var at = Number(localStorage.getItem(DISMISS_KEY) || 0);
            return at && Date.now() - at < HIDE_DAYS * 86400000;
        } catch (e) { return false; }
    }
    function el(tag, attrs, children) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            if (k === 'text') node.textContent = attrs[k];
            else node.setAttribute(k, attrs[k]);
        });
        (children || []).forEach(function (c) { node.append(c); });
        return node;
    }
    function addStyles() {
        if (document.getElementById('rc-install-style')) return;
        var style = document.createElement('style');
        style.id = 'rc-install-style';
        style.textContent =
            '.rc-install{border:1.5px solid #bcd8c8;background:#e7f2eb;border-radius:12px;padding:1rem 1.1rem;color:#14201a;font:inherit;max-width:44rem}' +
            '.rc-install h2{margin:0 0 .25rem;font-size:1.05rem;color:#0c3b2e}' +
            '.rc-install p{margin:.25rem 0;line-height:1.45}' +
            '.rc-install ol{margin:.5rem 0 .25rem 1.2rem;padding:0;line-height:1.55}' +
            '.rc-install .rc-row{display:flex;gap:.6rem;flex-wrap:wrap;margin-top:.7rem}' +
            '.rc-install button{min-height:44px;padding:.55rem 1.1rem;border-radius:10px;font:inherit;font-weight:700;cursor:pointer;border:1.5px solid #0c3b2e}' +
            '.rc-install .rc-primary{background:#0c3b2e;color:#fff}' +
            '.rc-install .rc-quiet{background:transparent;color:#0c3b2e}' +
            '.rc-install button:focus-visible{outline:3px solid rgba(31,138,91,.45);outline-offset:2px}';
        document.head.appendChild(style);
    }

    function render(container, options) {
        options = options || {};
        if (!container) return false;
        container.textContent = '';
        var os = platform();
        if (!os || installed() || (options.respectDismiss !== false && dismissedRecently())) return false;
        addStyles();

        var steps;
        if (os === 'ios') {
            steps = el('ol', { 'data-rc-install-steps': '' }, [
                el('li', { text: 'Open this page in Safari.' }),
                el('li', { text: 'Tap the Share button (the square with an arrow).' }),
                el('li', { text: 'Scroll down and tap Add to Home Screen, then Add.' }),
                el('li', { text: 'Open RootCaller from your Home Screen.' })
            ]);
        } else {
            steps = el('ol', { 'data-rc-install-steps': '' }, [
                el('li', { text: 'Tap the menu button (three dots) in Chrome.' }),
                el('li', { text: 'Tap Install app, or Add to Home screen.' }),
                el('li', { text: 'Open RootCaller from your Home screen.' })
            ]);
        }
        var install = el('button', { type: 'button', class: 'rc-primary', 'data-rc-install-native': '', text: 'Install RootCaller' });
        install.hidden = !deferred;
        if (deferred) steps.hidden = true;
        install.addEventListener('click', function () {
            if (!deferred) return;
            deferred.prompt();
            deferred.userChoice.finally(function () { deferred = null; });
        });
        var notNow = el('button', { type: 'button', class: 'rc-quiet', text: 'Not now' });
        notNow.addEventListener('click', function () {
            try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (e) { /* private mode */ }
            container.textContent = '';
        });
        var row = el('div', { class: 'rc-row' }, [install]);
        if (options.dismissible !== false) row.append(notNow);

        container.append(el('section', { class: 'rc-install', role: 'region', 'aria-label': 'Add RootCaller to your Home Screen' }, [
            el('h2', { text: 'Add RootCaller to your Home Screen' }),
            el('p', { text: 'Open it in one tap and get a notification when RootCaller screens a call.' }),
            steps,
            row
        ]));
        return true;
    }

    window.RootCallerInstall = { render: render, _reset: function () { deferred = null; } };
})();
