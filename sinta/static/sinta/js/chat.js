(function () {
  var stageEl = document.querySelector('[data-chat-stage]');
  var chatCardEl = document.querySelector('.cc-chat-card');
  var threadSearch = document.querySelector('[data-thread-search]');
  var threadCards = Array.prototype.slice.call(document.querySelectorAll('.cc-thread-row[data-search], .cc-thread-card[data-search]'));
  var threadCounter = document.querySelector('[data-thread-counter]');
  var threadsEmpty = document.querySelector('[data-threads-empty]');

  if (threadSearch) {
    threadSearch.addEventListener('input', function () {
      var q = (this.value || '').trim().toLowerCase();
      var visible = 0;
      for (var i = 0; i < threadCards.length; i++) {
        var card = threadCards[i];
        var hay = (card.getAttribute('data-search') || '').toLowerCase();
        var show = !q || hay.indexOf(q) !== -1;
        card.hidden = !show;
        if (show) visible++;
      }
      if (threadCounter) threadCounter.textContent = visible + '/' + threadCards.length;
      if (threadsEmpty) threadsEmpty.hidden = (visible > 0 || threadCards.length === 0);
    });
  }

  var activeCleanup = null;

  function bindActiveChatPane() {
    if (activeCleanup) {
      activeCleanup();
      activeCleanup = null;
    }

    var streamEl = document.querySelector('[data-chat-stream]');
    var composerForm = document.querySelector('[data-chat-composer]');
    var msgSearch = document.querySelector('[data-chat-search]');

    function filterMessages() {
      if (!streamEl) return;
      var q = (msgSearch ? msgSearch.value : '').trim().toLowerCase();
      var rows = streamEl.querySelectorAll('.cc-msg-row');
      for (var i = 0; i < rows.length; i++) {
        var text = (rows[i].getAttribute('data-msg-text') || '').toLowerCase();
        rows[i].hidden = Boolean(q && text.indexOf(q) === -1);
      }
    }

    if (msgSearch) {
      msgSearch.addEventListener('input', filterMessages);
    }

    if (!streamEl || !composerForm) return;

    var pollUrl = streamEl.getAttribute('data-poll-url') || '';
    var sendUrl = streamEl.getAttribute('data-send-url') || '';
    var lastId = parseInt(streamEl.getAttribute('data-last-id') || '0', 10) || 0;

    var messageInput = composerForm.querySelector('[data-chat-input]');
    var fileInput = composerForm.querySelector('[data-chat-file]');
    var attachBtn = composerForm.querySelector('[data-chat-attach]');
    var filePreviewRow = composerForm.querySelector('[data-chat-file-preview]');
    var fileNameText = composerForm.querySelector('[data-chat-file-name]');
    var clearFileBtn = composerForm.querySelector('[data-chat-file-clear]');
    var sendBtn = composerForm.querySelector('[data-chat-send]');
    var errorEl = composerForm.querySelector('[data-chat-error]');

    function getCsrfToken() {
      var input = composerForm.querySelector('input[name="csrfmiddlewaretoken"]');
      return input ? input.value : '';
    }

    function isNearBottom() {
      return (streamEl.scrollHeight - streamEl.scrollTop - streamEl.clientHeight) <= 80;
    }

    function scrollToBottom(smooth) {
      if (smooth && typeof streamEl.scrollTo === 'function') {
        streamEl.scrollTo({ top: streamEl.scrollHeight, behavior: 'smooth' });
      } else {
        streamEl.scrollTop = streamEl.scrollHeight;
      }
    }

    function removeEmptyState() {
      var emptyEl = streamEl.querySelector('[data-chat-empty]');
      if (emptyEl) emptyEl.remove();
    }

    function createAttachmentLink(msg) {
      var link = document.createElement('a');
      link.className = 'cc-attachment-card';
      link.href = msg.attachment_url;

      var svgNS = 'http://www.w3.org/2000/svg';
      var svg = document.createElementNS(svgNS, 'svg');
      svg.setAttribute('width', '15');
      svg.setAttribute('height', '15');
      svg.setAttribute('viewBox', '0 0 24 24');
      svg.setAttribute('fill', 'none');
      svg.setAttribute('stroke', 'currentColor');
      svg.setAttribute('stroke-width', '1.5');
      svg.setAttribute('stroke-linecap', 'round');
      svg.setAttribute('stroke-linejoin', 'round');
      svg.setAttribute('aria-hidden', 'true');

      var p = document.createElementNS(svgNS, 'path');
      p.setAttribute('d', 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z');
      var poly = document.createElementNS(svgNS, 'polyline');
      poly.setAttribute('points', '14 2 14 8 20 8');
      svg.appendChild(p);
      svg.appendChild(poly);

      var nameSpan = document.createElement('span');
      nameSpan.className = 'cc-attachment-name';
      nameSpan.textContent = msg.attachment_name || 'Attachment';

      link.appendChild(svg);
      link.appendChild(nameSpan);
      return link;
    }

    function appendMessageBubble(msg) {
      if (!msg || typeof msg.id !== 'number') return;
      if (msg.id <= lastId) return;
      if (streamEl.querySelector('.cc-msg-row[data-msg-id="' + msg.id + '"]')) {
        lastId = Math.max(lastId, msg.id);
        return;
      }

      removeEmptyState();

      var isMine = Boolean(msg.is_mine !== undefined ? msg.is_mine : msg.is_outgoing);
      var row = document.createElement('div');
      row.className = 'cc-msg-row ' + (isMine ? 'is-outgoing' : 'is-incoming') + ' is-new';
      row.setAttribute('data-msg-id', String(msg.id));
      row.setAttribute('data-msg-text', ((msg.body || '') + ' ' + (msg.attachment_name || '')).trim());

      var bubble = document.createElement('div');
      bubble.className = 'cc-bubble';

      if (!isMine && msg.sender_name) {
        var senderEl = document.createElement('div');
        senderEl.className = 'cc-bubble-sender';
        senderEl.textContent = msg.sender_name;
        bubble.appendChild(senderEl);
      }

      if (msg.body) {
        var bodyEl = document.createElement('div');
        bodyEl.className = 'cc-bubble-body';
        bodyEl.textContent = msg.body;
        bubble.appendChild(bodyEl);
      }

      if (msg.attachment_url) {
        bubble.appendChild(createAttachmentLink(msg));
      }

      var timeEl = document.createElement('div');
      timeEl.className = 'cc-bubble-time';
      timeEl.textContent = msg.timestamp || '';
      bubble.appendChild(timeEl);

      row.appendChild(bubble);
      streamEl.appendChild(row);
      lastId = Math.max(lastId, msg.id);
      streamEl.setAttribute('data-last-id', String(lastId));

      var activeThreadRow = document.querySelector('.cc-thread-row.is-active');
      if (activeThreadRow) {
        var activeRefId = activeThreadRow.getAttribute('data-ref-id') || activeThreadRow.getAttribute('data-thread-id');
        if (activeRefId && typeof syncMessageIntoCache === 'function') {
          syncMessageIntoCache(activeRefId, msg);
        }
        var previewEl = activeThreadRow.querySelector('[data-thread-preview]');
        var threadTimeEl = activeThreadRow.querySelector('[data-thread-time]');
        if (previewEl) {
          var previewText = (msg.body || '').trim() || (msg.attachment_name || 'Attachment');
          previewEl.textContent = (isMine ? 'You: ' : '') + previewText;
        }
        if (threadTimeEl && msg.timestamp) {
          threadTimeEl.textContent = msg.timestamp;
        }
      }

      filterMessages();
    }

    function syncAttachedFile(file) {
      if (!filePreviewRow || !fileNameText) return;
      if (!file) {
        filePreviewRow.hidden = true;
        fileNameText.textContent = '';
        return;
      }
      fileNameText.textContent = file.name;
      filePreviewRow.hidden = false;
    }

    if (attachBtn && fileInput) {
      attachBtn.addEventListener('click', function () { fileInput.click(); });
      fileInput.addEventListener('change', function () {
        syncAttachedFile(this.files && this.files[0] ? this.files[0] : null);
      });
    }

    if (clearFileBtn && fileInput) {
      clearFileBtn.addEventListener('click', function () {
        fileInput.value = '';
        syncAttachedFile(null);
      });
    }

    var quickChips = composerForm.querySelectorAll('[data-insert-text]');
    for (var q = 0; q < quickChips.length; q++) {
      quickChips[q].addEventListener('click', function () {
        if (!messageInput) return;
        var snippet = this.getAttribute('data-insert-text') || '';
        messageInput.value = messageInput.value ? (messageInput.value.trim() + ' ' + snippet) : snippet;
        messageInput.focus();
      });
    }

    scrollToBottom(false);

    composerForm.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!sendUrl) return;
      if (errorEl) {
        errorEl.hidden = true;
        errorEl.textContent = '';
      }

      var textVal = messageInput ? messageInput.value.trim() : '';
      var hasFile = fileInput && fileInput.files && fileInput.files.length > 0;
      if (!textVal && !hasFile) return;

      var formData = new FormData(composerForm);
      if (sendBtn) sendBtn.disabled = true;

      fetch(sendUrl, {
        method: 'POST',
        headers: {
          'X-CSRFToken': getCsrfToken(),
          'X-Requested-With': 'XMLHttpRequest'
        },
        body: formData
      })
        .then(function (resp) {
          return resp.json().then(function (data) {
            return { ok: resp.ok, status: resp.status, data: data };
          });
        })
        .then(function (res) {
          if (!res.ok || !res.data || !res.data.message) {
            if (errorEl) {
              errorEl.textContent = (res.data && res.data.error) ? res.data.error : 'Failed to send message.';
              errorEl.hidden = false;
            }
            return;
          }
          appendMessageBubble(res.data.message);
          if (messageInput) messageInput.value = '';
          if (fileInput) fileInput.value = '';
          syncAttachedFile(null);
          scrollToBottom(true);
        })
        .catch(function () {
          if (errorEl) {
            errorEl.textContent = 'Network error while sending message.';
            errorEl.hidden = false;
          }
        })
        .finally(function () {
          if (sendBtn) sendBtn.disabled = false;
        });
    });

    var pollTimer = null;
    var pollingActive = false;
    var pollController = null;
    var disposed = false;

    function abortInFlightPoll() {
      if (pollController) {
        if (window.sintaPollControllers) window.sintaPollControllers.delete(pollController);
        try { pollController.abort(); } catch (e) {}
        pollController = null;
      }
      if (typeof window.sintaAbortPolls === 'function') {
        window.sintaAbortPolls();
      }
      pollingActive = false;
    }

    function schedulePoll() {
      if (pollTimer) clearTimeout(pollTimer);
      if (disposed || document.hidden || !pollUrl) return;
      pollTimer = setTimeout(runPoll, 5000);
    }

    function runPoll() {
      if (disposed || document.hidden || !pollUrl || pollingActive) return;
      pollingActive = true;
      pollController = typeof AbortController === 'function' ? new AbortController() : null;
      if (pollController && window.sintaPollControllers) {
        window.sintaPollControllers.add(pollController);
      }
      var sep = pollUrl.indexOf('?') === -1 ? '?' : '&';
      var fetchOpts = {
        method: 'GET',
        headers: { 'X-Requested-With': 'XMLHttpRequest' }
      };
      if (pollController) fetchOpts.signal = pollController.signal;

      fetch(pollUrl + sep + 'after_id=' + encodeURIComponent(String(lastId)), fetchOpts)
        .then(function (resp) {
          if (!resp.ok) return null;
          return resp.json();
        })
        .then(function (data) {
          if (disposed || !data || !Array.isArray(data.messages) || data.messages.length === 0) return;
          var shouldScroll = isNearBottom();
          for (var i = 0; i < data.messages.length; i++) {
            appendMessageBubble(data.messages[i]);
          }
          if (shouldScroll) scrollToBottom(true);
        })
        .catch(function () {})
        .finally(function () {
          if (pollController && window.sintaPollControllers) {
            window.sintaPollControllers.delete(pollController);
          }
          pollController = null;
          pollingActive = false;
          schedulePoll();
        });
    }

    function onVisibilityChange() {
      if (document.hidden) {
        if (pollTimer) {
          clearTimeout(pollTimer);
          pollTimer = null;
        }
        abortInFlightPoll();
      } else {
        runPoll();
      }
    }

    document.addEventListener('visibilitychange', onVisibilityChange);
    schedulePoll();

    activeCleanup = function () {
      disposed = true;
      if (pollTimer) clearTimeout(pollTimer);
      abortInFlightPoll();
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }

  function bindSlipModal() {
    var openBtn = document.getElementById('ccOpenSlipBtn') || document.getElementById('pmOpenSlipBtn');
    var modal = document.getElementById('ccSlipModal') || document.getElementById('pmSlipModal');
    var closeBtn = document.getElementById('ccCloseSlipBtn') || document.getElementById('pmCloseSlipBtn');
    var printBtn = document.getElementById('ccPrintSlipBtn') || document.getElementById('pmPrintSlipBtn');
    if (openBtn && modal) {
      openBtn.addEventListener('click', function () { modal.hidden = false; });
    }
    if (closeBtn && modal) {
      closeBtn.addEventListener('click', function () { modal.hidden = true; });
    }
    if (modal) {
      modal.addEventListener('click', function (e) {
        if (e.target === modal) modal.hidden = true;
      });
    }
    if (printBtn) {
      printBtn.addEventListener('click', function () { window.print(); });
    }
  }

  function openMobileChatStage() {
    if (!stageEl || window.innerWidth > 900) return;
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        stageEl.classList.add('is-chat-open');
      });
    });
  }

  var threadStore = new Map();
  var threadAbortController = null;

  function syncMessageIntoCache(refId, msg) {
    if (!refId || !msg || typeof msg.id !== 'number') return;
    var entry = threadStore.get(refId);
    if (!entry) {
      entry = { messages: [], lastMessageId: 0 };
      threadStore.set(refId, entry);
    }
    for (var i = 0; i < entry.messages.length; i++) {
      if (entry.messages[i].id === msg.id) return;
    }
    entry.messages.push(msg);
    entry.lastMessageId = Math.max(entry.lastMessageId || 0, msg.id);
  }

  function seedInitialThreadCache() {
    var scriptEl = document.getElementById('sinta-threads-data');
    if (scriptEl) {
      try {
        var preloaded = JSON.parse(scriptEl.textContent || '{}');
        var keys = Object.keys(preloaded);
        for (var k = 0; k < keys.length; k++) {
          var key = keys[k];
          var item = preloaded[key] || {};
          threadStore.set(key, {
            messages: Array.isArray(item.messages) ? item.messages : [],
            lastMessageId: parseInt(item.last_message_id || '0', 10) || 0
          });
        }
        return;
      } catch (e) {}
    }

    var activeRow = document.querySelector('.cc-thread-row.is-active');
    var streamEl = document.querySelector('[data-chat-stream]');
    if (!activeRow || !streamEl) return;
    var refId = activeRow.getAttribute('data-ref-id') || activeRow.getAttribute('data-thread-id');
    if (!refId) return;

    var rows = streamEl.querySelectorAll('.cc-msg-row');
    var msgs = [];
    var maxId = parseInt(streamEl.getAttribute('data-last-id') || '0', 10) || 0;
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      var id = parseInt(r.getAttribute('data-msg-id') || '0', 10) || 0;
      if (!id) continue;
      maxId = Math.max(maxId, id);
      var senderEl = r.querySelector('.cc-bubble-sender');
      var bodyEl = r.querySelector('.cc-bubble-body');
      var attEl = r.querySelector('.cc-attachment-card');
      var attNameEl = r.querySelector('.cc-attachment-name');
      var timeEl = r.querySelector('.cc-bubble-time');
      var isMine = r.classList.contains('is-outgoing');
      msgs.push({
        id: id,
        is_mine: isMine,
        is_outgoing: isMine,
        sender_name: senderEl ? senderEl.textContent : '',
        body: bodyEl ? bodyEl.textContent : '',
        attachment_url: attEl ? attEl.getAttribute('href') : '',
        attachment_name: attNameEl ? attNameEl.textContent : '',
        timestamp: timeEl ? timeEl.textContent : ''
      });
    }
    threadStore.set(refId, { messages: msgs, lastMessageId: maxId });
  }

  function renderEmptyStream(streamEl) {
    streamEl.innerHTML = '';
    var empty = document.createElement('div');
    empty.className = 'cc-stream-empty';
    empty.setAttribute('data-chat-empty', '');
    var p = document.createElement('p');
    p.textContent = 'No messages in this thread yet.';
    empty.appendChild(p);
    streamEl.appendChild(empty);
  }

  function renderMessageBubbleNode(msg) {
    var isMine = Boolean(msg.is_mine !== undefined ? msg.is_mine : msg.is_outgoing);
    var row = document.createElement('div');
    row.className = 'cc-msg-row ' + (isMine ? 'is-outgoing' : 'is-incoming');
    row.setAttribute('data-msg-id', String(msg.id));
    row.setAttribute('data-msg-text', ((msg.body || '') + ' ' + (msg.attachment_name || '')).trim());

    var bubble = document.createElement('div');
    bubble.className = 'cc-bubble';

    if (!isMine && msg.sender_name) {
      var senderEl = document.createElement('div');
      senderEl.className = 'cc-bubble-sender';
      senderEl.textContent = msg.sender_name;
      bubble.appendChild(senderEl);
    }
    if (msg.body) {
      var bodyEl = document.createElement('div');
      bodyEl.className = 'cc-bubble-body';
      bodyEl.textContent = msg.body;
      bubble.appendChild(bodyEl);
    }
    if (msg.attachment_url) {
      var link = document.createElement('a');
      link.className = 'cc-attachment-card';
      link.href = msg.attachment_url;
      var svgNS = 'http://www.w3.org/2000/svg';
      var svg = document.createElementNS(svgNS, 'svg');
      svg.setAttribute('width', '15');
      svg.setAttribute('height', '15');
      svg.setAttribute('viewBox', '0 0 24 24');
      svg.setAttribute('fill', 'none');
      svg.setAttribute('stroke', 'currentColor');
      svg.setAttribute('stroke-width', '1.5');
      svg.setAttribute('stroke-linecap', 'round');
      svg.setAttribute('stroke-linejoin', 'round');
      svg.setAttribute('aria-hidden', 'true');
      var p = document.createElementNS(svgNS, 'path');
      p.setAttribute('d', 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z');
      var poly = document.createElementNS(svgNS, 'polyline');
      poly.setAttribute('points', '14 2 14 8 20 8');
      svg.appendChild(p);
      svg.appendChild(poly);
      var nameSpan = document.createElement('span');
      nameSpan.className = 'cc-attachment-name';
      nameSpan.textContent = msg.attachment_name || 'Attachment';
      link.appendChild(svg);
      link.appendChild(nameSpan);
      bubble.appendChild(link);
    }
    var timeEl = document.createElement('div');
    timeEl.className = 'cc-bubble-time';
    timeEl.textContent = msg.timestamp || '';
    bubble.appendChild(timeEl);

    row.appendChild(bubble);
    return row;
  }

  function hydrateThreadChromeFromRow(row) {
    if (!row || !chatCardEl) return;
    var d = row.dataset;

    var headerAvatar = chatCardEl.querySelector('.cc-chat-header .cc-avatar--sm');
    if (headerAvatar) headerAvatar.textContent = d.initials || '';

    var headerDot = chatCardEl.querySelector('.cc-chat-header .cc-status-dot');
    if (headerDot) headerDot.className = 'cc-status-dot is-' + (d.statusDot || 'pending');

    var headerName = chatCardEl.querySelector('.cc-chat-header .cc-chat-advisor');
    if (headerName) headerName.textContent = d.counterpartName || '';

    var headerMeta = chatCardEl.querySelector('.cc-chat-header .cc-chat-meta');
    if (headerMeta) {
      headerMeta.textContent = '';
      headerMeta.appendChild(document.createTextNode(
        (d.dateShort || '') + ' \u00b7 ' + (d.timeRange || '') + ' \u00b7 ' + (d.status || '')
      ));
      if (d.isOnline === '1') {
        headerMeta.appendChild(document.createTextNode(' \u00b7 '));
        if (d.meetingLink) {
          var meetLink = document.createElement('a');
          meetLink.href = d.meetingLink;
          meetLink.target = '_blank';
          meetLink.rel = 'noopener noreferrer';
          meetLink.className = 'cc-inline-meet-link';
          meetLink.textContent = 'Join Online Meeting';
          headerMeta.appendChild(meetLink);
        } else {
          headerMeta.appendChild(document.createTextNode('Online \u2022 Meeting link pending from advisor'));
        }
      }
    }

    var detailBtn = chatCardEl.querySelector('.cc-chat-header-actions a.cc-slip-btn');
    if (detailBtn && d.detailUrl) detailBtn.href = d.detailUrl;

    var streamEl = chatCardEl.querySelector('[data-chat-stream]');
    if (streamEl) {
      streamEl.setAttribute('data-poll-url', d.messagesUrl || '');
      streamEl.setAttribute('data-send-url', d.sendUrl || '');
    }

    var composerForm = chatCardEl.querySelector('[data-chat-composer]');
    if (composerForm) {
      if (d.formAction) composerForm.setAttribute('action', d.formAction);
      var msgSearch = chatCardEl.querySelector('[data-chat-search]');
      if (msgSearch) msgSearch.value = '';
      var msgInput = composerForm.querySelector('[data-chat-input]');
      var sendBtn = composerForm.querySelector('[data-chat-send]');
      var canSend = d.canSend !== '0';
      if (msgInput) msgInput.disabled = !canSend;
      if (sendBtn) sendBtn.disabled = !canSend;
    }

    var slipModal = document.getElementById('ccSlipModal') || document.getElementById('pmSlipModal');
    if (slipModal) {
      var slipHeading = slipModal.querySelector('.ma-modal-title');
      if (slipHeading) slipHeading.textContent = d.refId || '';
      var slipVals = slipModal.querySelectorAll('.ma-slip-row strong');
      if (slipVals.length >= 6) {
        slipVals[0].textContent = d.status || '';
        slipVals[1].textContent = d.topic || '';
        slipVals[2].textContent = d.counterpartMeta || '';
        slipVals[3].textContent = (d.dateLong || '') + ' \u2022 ' + (d.timeRange || '');
        slipVals[4].textContent = (d.meetingLocation || '') + ' (' + (d.modality || '') + ')';
        slipVals[5].textContent = d.roster || '';
      }
      var slipDetailLink = slipModal.querySelector('.ma-modal-actions a.ma-outline-btn');
      if (slipDetailLink && d.detailUrl) slipDetailLink.href = d.detailUrl;
    }
  }

  function renderMessagesIntoStream(streamEl, msgs, lastMessageId) {
    if (!streamEl) return;
    streamEl.classList.remove('is-loading');
    streamEl.setAttribute('data-last-id', String(lastMessageId || 0));
    if (!msgs || msgs.length === 0) {
      renderEmptyStream(streamEl);
    } else {
      streamEl.innerHTML = '';
      var frag = document.createDocumentFragment();
      for (var i = 0; i < msgs.length; i++) {
        frag.appendChild(renderMessageBubbleNode(msgs[i]));
      }
      streamEl.appendChild(frag);
    }
    streamEl.scrollTop = streamEl.scrollHeight;
  }

  function markRowActive(row) {
    var currentRows = stageEl ? stageEl.querySelectorAll('.cc-thread-row, .cc-thread-card') : threadCards;
    for (var i = 0; i < currentRows.length; i++) {
      currentRows[i].classList.remove('is-active');
    }
    row.classList.add('is-active');
    var badge = row.querySelector('.cc-unread-badge');
    if (badge) badge.remove();
  }

  function extractThreadRef(row, opts) {
    if (opts && opts.refId) return opts.refId;
    var ref = row.getAttribute('data-ref-id');
    if (ref) return ref;
    try {
      var u = new URL(row.href, window.location.origin);
      var q = u.searchParams.get('thread');
      if (q) return q;
    } catch (e) {}
    return row.getAttribute('data-thread-id') || row.getAttribute('href') || '';
  }

  function switchThread(row, opts) {
    var href = row.getAttribute('href');
    if (!href || !chatCardEl) return;
    var skipPushState = Boolean(opts && opts.skipPushState);

    var refId = extractThreadRef(row, opts);
    var messagesUrl = row.getAttribute('data-messages-url') || '';
    var isSame = row.classList.contains('is-active');
    if (!skipPushState && isSame && window.innerWidth <= 900 && stageEl) {
      if (window.history && window.history.pushState) {
        window.history.pushState({ threadRef: refId, mobileChatOpen: true }, '', href);
      }
      openMobileChatStage();
      return;
    }

    if (activeCleanup) {
      activeCleanup();
      activeCleanup = null;
    }
    if (typeof window.sintaAbortPolls === 'function') {
      window.sintaAbortPolls();
    }
    if (threadAbortController) {
      try { threadAbortController.abort(); } catch (e) {}
      threadAbortController = null;
    }

    markRowActive(row);
    hydrateThreadChromeFromRow(row);
    openMobileChatStage();

    if (!skipPushState && window.history && window.history.pushState) {
      window.history.pushState({ threadRef: refId, mobileChatOpen: window.innerWidth <= 900 }, '', href);
    }

    var streamEl = chatCardEl.querySelector('[data-chat-stream]');
    var cached = threadStore.get(refId);

    if (cached) {
      renderMessagesIntoStream(streamEl, cached.messages, cached.lastMessageId);
      bindActiveChatPane();
      return;
    }

    if (!messagesUrl) {
      window.location.href = href;
      return;
    }

    if (streamEl) streamEl.classList.add('is-loading');

    threadAbortController = typeof AbortController === 'function' ? new AbortController() : null;
    var fetchOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' } };
    if (threadAbortController) fetchOpts.signal = threadAbortController.signal;

    fetch(messagesUrl + '?after_id=0', fetchOpts)
      .then(function (resp) {
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        return resp.json();
      })
      .then(function (data) {
        var msgs = (data && Array.isArray(data.messages)) ? data.messages : [];
        var maxId = msgs.length ? msgs[msgs.length - 1].id : 0;
        threadStore.set(refId, { messages: msgs, lastMessageId: maxId });
        if (row.classList.contains('is-active')) {
          renderMessagesIntoStream(streamEl, msgs, maxId);
          bindActiveChatPane();
        }
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        window.location.href = href;
      });
  }

  document.addEventListener('click', function (e) {
    var threadLink = e.target.closest('a[href*="thread="]');
    if (threadLink) {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
      e.preventDefault();
      var refId = '';
      try {
        refId = threadLink.dataset.refId || new URL(threadLink.href, window.location.origin).searchParams.get('thread') || threadLink.dataset.threadId || '';
      } catch (err) {
        refId = threadLink.getAttribute('data-ref-id') || threadLink.getAttribute('data-thread-id') || '';
      }
      switchThread(threadLink, { refId: refId });
      return;
    }

    var navLink = e.target.closest('.sd-nav a, .portal-nav a');
    if (navLink) {
      if (activeCleanup) {
        activeCleanup();
        activeCleanup = null;
      }
      if (threadAbortController) {
        try { threadAbortController.abort(); } catch (err) {}
        threadAbortController = null;
      }
    }
  });

  if (stageEl) {
    stageEl.addEventListener('click', function (e) {
      var backBtn = e.target.closest('.cc-mobile-back');
      if (backBtn) {
        if (window.innerWidth > 900) return;
        e.preventDefault();
        stageEl.classList.remove('is-chat-open');
        var baseUrl = stageEl.getAttribute('data-base-url') || backBtn.getAttribute('href') || window.location.pathname;
        setTimeout(function () {
          if (!stageEl.classList.contains('is-chat-open') && window.history && window.history.pushState) {
            window.history.pushState({ mobileChatOpen: false }, '', baseUrl);
          }
        }, 280);
      }
    });
  }

  if (stageEl && stageEl.getAttribute('data-initial-open') === 'true' && window.innerWidth <= 900) {
    openMobileChatStage();
  }

  window.addEventListener('popstate', function () {
    var params = new URLSearchParams(window.location.search);
    var ref = params.get('thread');
    if (ref) {
      var targetRow = document.querySelector('.cc-thread-row[data-ref-id="' + ref + '"], .cc-thread-row[data-thread-id="' + ref + '"]');
      if (targetRow && !targetRow.classList.contains('is-active')) {
        switchThread(targetRow, { skipPushState: true });
      }
    }
    if (!stageEl || window.innerWidth > 900) return;
    var hasThread = window.location.search.indexOf('thread=') !== -1;
    if (hasThread) stageEl.classList.add('is-chat-open');
    else stageEl.classList.remove('is-chat-open');
  });

  seedInitialThreadCache();
  bindActiveChatPane();
})();
