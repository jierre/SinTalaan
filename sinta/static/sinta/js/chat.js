(function () {
  var streamEl = document.querySelector('[data-chat-stream]');
  var composerForm = document.querySelector('[data-chat-composer]');
  var msgSearch = document.querySelector('[data-chat-search]');

  // Left thread list live search (shared if present)
  var threadSearch = document.querySelector('[data-thread-search]');
  var threadCards = Array.prototype.slice.call(document.querySelectorAll('.cc-thread-card[data-search]'));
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

  function scrollToBottom() {
    streamEl.scrollTop = streamEl.scrollHeight;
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

  // Initial scroll to bottom
  scrollToBottom();

  // Async POST Send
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
        scrollToBottom();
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

  // Chained setTimeout Incremental Polling (3500ms)
  var pollTimer = null;
  var pollingActive = false;

  function schedulePoll() {
    if (pollTimer) clearTimeout(pollTimer);
    if (document.hidden || !pollUrl) return;
    pollTimer = setTimeout(runPoll, 3500);
  }

  function runPoll() {
    if (document.hidden || !pollUrl || pollingActive) return;
    pollingActive = true;
    var sep = pollUrl.indexOf('?') === -1 ? '?' : '&';
    fetch(pollUrl + sep + 'after_id=' + encodeURIComponent(String(lastId)), {
      method: 'GET',
      headers: { 'X-Requested-With': 'XMLHttpRequest' }
    })
      .then(function (resp) {
        if (!resp.ok) return null;
        return resp.json();
      })
      .then(function (data) {
        if (!data || !Array.isArray(data.messages) || data.messages.length === 0) return;
        var shouldScroll = isNearBottom();
        for (var i = 0; i < data.messages.length; i++) {
          appendMessageBubble(data.messages[i]);
        }
        if (shouldScroll) scrollToBottom();
      })
      .catch(function () {})
      .finally(function () {
        pollingActive = false;
        schedulePoll();
      });
  }

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) {
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    } else {
      runPoll();
    }
  });

  schedulePoll();
})();
