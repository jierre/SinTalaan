(function () {
  if (window.__sintaNotifyInit) return;
  window.__sintaNotifyInit = true;

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var wraps = Array.prototype.slice.call(document.querySelectorAll('.sd-notify-wrap'));
  if (!wraps.length) return;

  var lastOpenedBtn = null;
  var lastPayloadKey = '';

  function isSafeRelativeUrl(url) {
    return typeof url === 'string' && url.length > 0 && url.charAt(0) === '/' && url.charAt(1) !== '/';
  }

  function svgEl(tag, attrs) {
    var el = document.createElementNS(SVG_NS, tag);
    for (var k in attrs) {
      if (Object.prototype.hasOwnProperty.call(attrs, k)) {
        el.setAttribute(k, attrs[k]);
      }
    }
    return el;
  }

  function buildKindIcon(kind) {
    var svg = svgEl('svg', {
      width: '15',
      height: '15',
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round'
    });
    if (kind === 'consultation') {
      svg.appendChild(svgEl('rect', { x: '3', y: '4', width: '18', height: '18', rx: '2' }));
      svg.appendChild(svgEl('line', { x1: '16', y1: '2', x2: '16', y2: '6' }));
      svg.appendChild(svgEl('line', { x1: '8', y1: '2', x2: '8', y2: '6' }));
      svg.appendChild(svgEl('line', { x1: '3', y1: '10', x2: '21', y2: '10' }));
    } else if (kind === 'message') {
      svg.appendChild(svgEl('path', { d: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z' }));
    } else {
      svg.appendChild(svgEl('path', { d: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z' }));
      svg.appendChild(svgEl('polyline', { points: '14 2 14 8 20 8' }));
      svg.appendChild(svgEl('line', { x1: '16', y1: '13', x2: '8', y2: '13' }));
      svg.appendChild(svgEl('line', { x1: '16', y1: '17', x2: '8', y2: '17' }));
    }
    return svg;
  }

  function buildChevronSvg() {
    var svg = svgEl('svg', {
      width: '14',
      height: '14',
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.75',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.setAttribute('class', 'sd-notify-chevron');
    svg.appendChild(svgEl('polyline', { points: '9 18 15 12 9 6' }));
    return svg;
  }

  function buildEmptyState() {
    var wrap = document.createElement('div');
    wrap.className = 'sd-notify-empty';
    var svg = svgEl('svg', {
      width: '22',
      height: '22',
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('path', { d: 'M22 11.08V12a10 10 0 1 1-5.93-9.14' }));
    svg.appendChild(svgEl('polyline', { points: '22 4 12 14.01 9 11.01' }));
    wrap.appendChild(svg);

    var title = document.createElement('div');
    title.className = 'sd-notify-empty-title';
    title.textContent = 'All caught up';
    wrap.appendChild(title);

    var copy = document.createElement('p');
    copy.className = 'sd-notify-empty-copy';
    copy.textContent = 'No pending actions or unread messages.';
    wrap.appendChild(copy);
    return wrap;
  }

  function renderNotifications(data) {
    var serialized = JSON.stringify(data);
    if (serialized === lastPayloadKey) return;
    lastPayloadKey = serialized;

    var totalCount = typeof data.total_count === 'number' ? data.total_count : 0;
    var badgeText = data.badge_text || '';
    var groups = Array.isArray(data.groups) ? data.groups : [];
    var footerLinks = Array.isArray(data.footer_links) ? data.footer_links : [];

    for (var w = 0; w < wraps.length; w++) {
      var wrap = wraps[w];
      var badge = wrap.querySelector('.js-notify-badge');
      if (badge) {
        badge.textContent = badgeText;
        badge.hidden = totalCount <= 0;
      }

      var headCount = wrap.querySelector('.js-notify-head-count');
      if (headCount) {
        headCount.textContent = totalCount > 0 ? String(totalCount) : 'All caught up';
      }

      var body = wrap.querySelector('.js-notify-body');
      if (body) {
        while (body.firstChild) body.removeChild(body.firstChild);
        if (!groups.length) {
          body.appendChild(buildEmptyState());
        } else {
          for (var g = 0; g < groups.length; g++) {
            var group = groups[g];
            var band = document.createElement('div');
            band.className = 'sd-notify-band';
            var dot = document.createElement('span');
            dot.className = 'sd-notify-band-dot sd-notify-band-dot--' + (group.dot_color || 'amber');
            dot.setAttribute('aria-hidden', 'true');
            band.appendChild(dot);
            var bandLabel = document.createElement('span');
            bandLabel.textContent = group.label || '';
            band.appendChild(bandLabel);
            body.appendChild(band);

            var items = Array.isArray(group.items) ? group.items : [];
            for (var i = 0; i < items.length; i++) {
              var item = items[i];
              var row = document.createElement('a');
              row.className = 'sd-notify-row sd-notify-row--' + (item.kind || 'consultation');
              row.href = isSafeRelativeUrl(item.url) ? item.url : '#';

              var iconWrap = document.createElement('span');
              iconWrap.className = 'sd-notify-icon sd-notify-icon--' + (group.dot_color || 'amber');
              iconWrap.setAttribute('aria-hidden', 'true');
              iconWrap.appendChild(buildKindIcon(item.kind));
              row.appendChild(iconWrap);

              var main = document.createElement('span');
              main.className = 'sd-notify-main';

              var top = document.createElement('span');
              top.className = 'sd-notify-row-top';
              var title = document.createElement('span');
              title.className = 'sd-notify-row-title';
              title.textContent = item.title || '';
              top.appendChild(title);
              if (item.timestamp) {
                var time = document.createElement('span');
                time.className = 'sd-notify-row-time';
                time.textContent = item.timestamp;
                top.appendChild(time);
              }
              main.appendChild(top);

              var sub = document.createElement('span');
              sub.className = 'sd-notify-row-sub';
              var ctx = document.createElement('span');
              ctx.className = 'sd-notify-row-context';
              ctx.textContent = item.context || '';
              sub.appendChild(ctx);
              var metaVal = item.badge || item.ref_code || '';
              if (metaVal) {
                var meta = document.createElement('span');
                meta.className = 'sd-notify-row-meta';
                meta.textContent = metaVal;
                sub.appendChild(meta);
              }
              main.appendChild(sub);

              row.appendChild(main);
              row.appendChild(buildChevronSvg());
              body.appendChild(row);
            }

            if (group.overflow_text && isSafeRelativeUrl(group.overflow_url)) {
              var overflow = document.createElement('a');
              overflow.className = 'sd-notify-overflow';
              overflow.href = group.overflow_url;
              overflow.textContent = group.overflow_text;
              body.appendChild(overflow);
            }
          }
        }
      }

      var footer = wrap.querySelector('.js-notify-footer');
      if (footer) {
        while (footer.firstChild) footer.removeChild(footer.firstChild);
        for (var f = 0; f < footerLinks.length; f++) {
          var fl = footerLinks[f];
          if (!isSafeRelativeUrl(fl.url)) continue;
          var link = document.createElement('a');
          link.className = 'sd-notify-footer-link';
          link.href = fl.url;
          link.textContent = fl.label || '';
          footer.appendChild(link);
        }
      }
    }
  }

  function fetchFeed() {
    if (!window.fetch) return;
    fetch('/notifications/feed/', {
      method: 'GET',
      credentials: 'same-origin',
      headers: { 'Accept': 'application/json' }
    })
      .then(function (res) {
        if (!res.ok) return null;
        return res.json();
      })
      .then(function (data) {
        if (data && typeof data === 'object') renderNotifications(data);
      })
      .catch(function () {});
  }

  function closeAll(exceptPanel) {
    for (var i = 0; i < wraps.length; i++) {
      var btn = wraps[i].querySelector('.js-notify-btn');
      var panel = wraps[i].querySelector('.js-notify-panel');
      if (panel && panel !== exceptPanel) {
        panel.hidden = true;
        if (btn) btn.setAttribute('aria-expanded', 'false');
      }
    }
  }

  for (var i = 0; i < wraps.length; i++) {
    (function (wrap) {
      var btn = wrap.querySelector('.js-notify-btn');
      var panel = wrap.querySelector('.js-notify-panel');
      if (!btn || !panel) return;
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        var willOpen = panel.hidden;
        closeAll(panel);
        panel.hidden = !willOpen;
        btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
        if (willOpen) {
          lastOpenedBtn = btn;
          fetchFeed();
        }
      });
    })(wraps[i]);
  }

  document.addEventListener('click', function (ev) {
    for (var i = 0; i < wraps.length; i++) {
      var btn = wraps[i].querySelector('.js-notify-btn');
      var panel = wraps[i].querySelector('.js-notify-panel');
      if (panel && !panel.hidden && !panel.contains(ev.target) && (!btn || !btn.contains(ev.target))) {
        panel.hidden = true;
        if (btn) btn.setAttribute('aria-expanded', 'false');
      }
    }
  });

  document.addEventListener('keydown', function (ev) {
    if (ev.key !== 'Escape') return;
    var anyOpen = false;
    for (var i = 0; i < wraps.length; i++) {
      var panel = wraps[i].querySelector('.js-notify-panel');
      if (panel && !panel.hidden) anyOpen = true;
    }
    if (anyOpen) {
      closeAll(null);
      if (lastOpenedBtn && typeof lastOpenedBtn.focus === 'function') {
        lastOpenedBtn.focus();
      }
    }
  });
})();
