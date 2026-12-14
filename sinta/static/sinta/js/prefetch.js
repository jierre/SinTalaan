(function () {
    'use strict';

    var controllers = window.sintaPollControllers || new Set();
    window.sintaPollControllers = controllers;

    window.sintaAbortPolls = function () {
        controllers.forEach(function (ctrl) {
            try { ctrl.abort(); } catch (e) {}
        });
        controllers.clear();
    };

    function isInternalNavLink(link) {
        if (!link) return false;
        var href = link.getAttribute('href') || '';
        if (!href || href.charAt(0) !== '/' || href.indexOf('//') === 0) return false;
        if (link.target === '_blank' || link.hasAttribute('download')) return false;
        if (href.indexOf('#') === 0) return false;
        return true;
    }

    function showTopProgress() {
        var bar = document.getElementById('sintaNavProgress');
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'sintaNavProgress';
            bar.className = 'sinta-nav-progress';
            bar.setAttribute('aria-hidden', 'true');
            document.body.appendChild(bar);
        }
        bar.classList.remove('is-active');
        void bar.offsetWidth;
        bar.classList.add('is-active');
    }

    function setActiveSidebarLink(clickedLink) {
        var sidebarLinks = document.querySelectorAll('.sd-nav a, .portal-nav a');
        for (var i = 0; i < sidebarLinks.length; i++) {
            sidebarLinks[i].classList.remove('is-active');
            sidebarLinks[i].removeAttribute('aria-current');
        }
        clickedLink.classList.add('is-active');
        clickedLink.setAttribute('aria-current', 'page');
    }

    document.addEventListener('pointerdown', function (e) {
        var link = e.target.closest('a[href^="/"]');
        if (isInternalNavLink(link)) {
            window.sintaAbortPolls();
        }
    }, true);

    document.addEventListener('click', function (e) {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        var link = e.target.closest('a[href^="/"]');
        if (!isInternalNavLink(link)) return;
        window.sintaAbortPolls();

        if (link.closest('.sd-nav, .portal-nav')) {
            setActiveSidebarLink(link);
            showTopProgress();
        }
    }, true);

    window.addEventListener('beforeunload', function () {
        window.sintaAbortPolls();
    });
})();
