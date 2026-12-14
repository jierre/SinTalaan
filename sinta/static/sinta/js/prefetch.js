(function () {
    'use strict';

    const prefetched = new Set();
    const skipTextRe = /sign\s*out|log\s*out|download|print/i;
    const skipHrefRe = /logout|signout|sign-out|download|print/i;

    function shouldPrefetch(link) {
        if (!link || !link.href) return false;
        if (link.hasAttribute('download')) return false;
        if (link.getAttribute('aria-current') === 'page') return false;
        const rawHref = link.getAttribute('href') || '';
        if (!rawHref || rawHref.startsWith('#') || rawHref.startsWith('javascript:')) return false;
        if (link.origin !== window.location.origin) return false;
        if (link.href === window.location.href) return false;
        if (skipHrefRe.test(link.pathname) || skipTextRe.test(link.textContent || '')) return false;
        return true;
    }

    function prefetchUrl(url) {
        if (prefetched.has(url)) return;
        prefetched.add(url);
        const hint = document.createElement('link');
        hint.rel = 'prefetch';
        hint.as = 'document';
        hint.href = url;
        document.head.appendChild(hint);
    }

    function bindSidebarPrefetch() {
        const links = document.querySelectorAll('.sd-nav a, .portal-nav a');
        links.forEach(function (link) {
            if (!shouldPrefetch(link)) return;
            const trigger = function () { prefetchUrl(link.href); };
            link.addEventListener('pointerenter', trigger, { once: true });
            link.addEventListener('touchstart', trigger, { once: true, passive: true });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', bindSidebarPrefetch);
    } else {
        bindSidebarPrefetch();
    }
})();
