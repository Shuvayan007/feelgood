/* ============================================================
   Feel Good — Frontend JavaScript
   ============================================================ */

(function () {
  'use strict';

  // ── CSRF helper ─────────────────────────────────────────────
  function getCookie(name) {
    var cookies = document.cookie.split(';');
    for (var i = 0; i < cookies.length; i++) {
      var c = cookies[i].trim();
      if (c.startsWith(name + '=')) {
        return decodeURIComponent(c.substring(name.length + 1));
      }
    }
    return null;
  }

  var csrfToken = getCookie('csrftoken');

  function apiHeaders() {
    return {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken || '',
    };
  }

  // ── Mobile sidebar toggle ───────────────────────────────────
  var hamburger = document.getElementById('hamburger');
  var sidebar = document.getElementById('sidebar');
  var overlay = document.getElementById('sidebar-overlay');

  function closeSidebar() {
    if (sidebar) sidebar.classList.remove('open');
    if (overlay) overlay.classList.remove('open');
    if (hamburger) hamburger.setAttribute('aria-expanded', 'false');
  }

  if (hamburger) {
    hamburger.addEventListener('click', function () {
      var open = sidebar.classList.toggle('open');
      overlay.classList.toggle('open', open);
      hamburger.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }
  if (overlay) {
    overlay.addEventListener('click', closeSidebar);
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeSidebar();
  });

  // ── Collapsible sidebar groups, such as Wellness ────────────
  document.querySelectorAll('[data-nav-group]').forEach(function (group) {
    var toggle = group.querySelector('.nav-group-toggle');
    if (!toggle) return;
    var storageKey = 'nav-open:' + group.getAttribute('data-nav-group');
    // The server already opens it while one of its own pages is showing; a person's own
    // choice, remembered here, overrides that default on every other page.
    var remembered = localStorage.getItem(storageKey);
    if (remembered !== null) {
      var open = remembered === 'true';
      group.classList.toggle('open', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    toggle.addEventListener('click', function () {
      var nowOpen = group.classList.toggle('open');
      toggle.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
      localStorage.setItem(storageKey, nowOpen ? 'true' : 'false');
    });
  });

  // ── Forms that take a while ────────────────────────────────
  // data-wait holds what to say while the server works. The button goes quiet so that nobody
  // presses it twice; the server refuses a second request as well.
  document.querySelectorAll('form[data-wait]').forEach(function (form) {
    form.addEventListener('submit', function () {
      var button = form.querySelector('button[type="submit"]');
      var status = form.querySelector('[role="status"]');
      if (button) button.disabled = true;
      if (status) status.textContent = form.getAttribute('data-wait');
      form.setAttribute('aria-busy', 'true');
    });
  });
  // Coming back with the browser's back button can show the page as it was left: still waiting.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted && document.querySelector('form[data-wait][aria-busy]')) window.location.reload();
  });

  // ── Alert auto-dismiss ──────────────────────────────────────
  document.querySelectorAll('.alert').forEach(function (alert) {
    var btn = alert.querySelector('.dismiss');
    if (btn) {
      btn.addEventListener('click', function () {
        alert.remove();
      });
    }
    // Warnings and errors stay until they are dismissed: they should not vanish unread.
    if (alert.classList.contains('alert-error') || alert.classList.contains('alert-warning')) return;
    setTimeout(function () {
      if (alert.parentNode) {
        alert.style.transition = 'opacity 0.3s';
        alert.style.opacity = '0';
        setTimeout(function () { alert.remove(); }, 300);
      }
    }, 5000);
  });

  // ── Chat ────────────────────────────────────────────────────
  var chatForm = document.getElementById('chat-form');
  var chatMessages = document.getElementById('chat-messages');
  var chatInput = document.getElementById('chat-input');
  var chatSend = document.getElementById('chat-send');
  var chatStatus = document.getElementById('chat-status');
  var turnNotice = document.getElementById('turn-notice');
  var conversationId = null;
  var sending = false;

  // Grab conversation id from the page if set
  var convIdEl = document.getElementById('conversation-id');
  if (convIdEl) {
    conversationId = convIdEl.value || null;
  }

  // Keys the server uses to make a request safe to repeat. A creation key stands for this
  // page's "new conversation"; a turn key stands for one message. Sending the same key again
  // (a retry, a double submit, a reconnect) gets the same result instead of a second one.
  function newKey() {
    var bytes = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('');
  }
  var creationKey = newKey();

  function timeLabel() {
    return new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  }

  // Short, polite announcements for the state of a send. Also shown on screen.
  function say(text) {
    if (chatStatus) chatStatus.textContent = text || '';
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function appendMessage(role, content) {
    if (!chatMessages) return null;

    var empty = document.getElementById('chat-empty');
    if (empty) empty.remove();

    var div = document.createElement('div');
    div.className = 'msg ' + (role === 'user' ? 'msg-user' : 'msg-assistant');
    // Who said it, for screen readers: the log announces each message as it is added.
    var who = document.createElement('span');
    who.className = 'sr-only';
    who.textContent = role === 'user' ? 'You said: ' : 'Mentor said: ';
    div.appendChild(who);
    div.appendChild(document.createTextNode(content));
    var meta = document.createElement('div');
    meta.className = 'msg-time';
    meta.textContent = timeLabel();
    div.appendChild(meta);
    chatMessages.appendChild(div);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return div;
  }

  // Sends people to where they can continue when the server says onboarding is not done,
  // or to sign in again when the session has ended. Returns true if it redirected.
  function leaveIfBlocked(res, data) {
    if (res.status === 401) {
      window.location.href = '/login/?next=' + encodeURIComponent(window.location.pathname);
      return true;
    }
    if (res.status === 403 && data && (data.code === 'onboarding_required' || data.code === 'ineligible')) {
      var links = (data.onboarding && data.onboarding.links) || {};
      window.location.href = links['continue'] || '/onboarding/';
      return true;
    }
    return false;
  }

  function readJson(res) {
    return res.json().catch(function () { return {}; }).then(function (data) {
      return { res: res, data: data };
    });
  }

  function ensureConversation() {
    if (conversationId) return Promise.resolve(conversationId);
    return fetch('/api/mentor/conversations/', {
      method: 'POST',
      headers: apiHeaders(),
      body: JSON.stringify({ creation_key: creationKey, purpose: 'general' }),
    })
      .then(readJson)
      .then(function (result) {
        if (leaveIfBlocked(result.res, result.data)) throw new Error('redirected');
        if (!result.res.ok) throw new Error('create');
        conversationId = String(result.data.conversation_id);
        window.history.replaceState(null, '', '/chat/' + conversationId + '/');
        // The greeting is the first message of every conversation.
        (result.data.messages || []).forEach(function (m) { appendMessage(m.role, m.content); });
        return conversationId;
      });
  }

  function setBusy(flag) {
    sending = flag;
    // Read-only rather than disabled: the field keeps focus and its text while a send is out.
    if (chatInput) chatInput.readOnly = flag;
    if (chatSend) chatSend.disabled = flag;
    if (chatForm) chatForm.setAttribute('aria-busy', flag ? 'true' : 'false');
  }

  function removeNode(node) {
    if (node && node.parentNode) node.parentNode.removeChild(node);
  }

  // The state of one sent message, shown under it: sending, sent (its time), or why it needs
  // another try. Returns the retry button when there is one so focus can go to it.
  function setState(bubble, state, label, onRetry) {
    if (!bubble) return null;
    var meta = bubble.querySelector('.msg-time');
    bubble.setAttribute('data-state', state);
    while (meta.firstChild) meta.removeChild(meta.firstChild);
    if (state === 'sending') {
      meta.textContent = 'Sending\u2026';
    } else if (state === 'failed') {
      meta.appendChild(document.createTextNode(label + ' '));
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'msg-retry';
      button.textContent = 'Try again';
      button.addEventListener('click', onRetry);
      meta.appendChild(button);
      return button;
    } else {
      meta.textContent = timeLabel();
    }
    return null;
  }

  function lastUserBubble() {
    var all = chatMessages ? chatMessages.querySelectorAll('.msg-user') : [];
    return all.length ? all[all.length - 1] : null;
  }

  // While the mentor is writing. Not announced (the status line already said "Sending").
  function showTyping() {
    var node = document.createElement('div');
    node.className = 'msg msg-assistant msg-typing';
    node.setAttribute('aria-hidden', 'true');
    node.textContent = 'Mentor is replying\u2026';
    chatMessages.appendChild(node);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return node;
  }

  function turnUrl(turn) {
    return '/api/mentor/conversations/' + turn.conversation + '/turns/' + encodeURIComponent(turn.key) + '/';
  }

  function delivered(turn, data) {
    setState(turn.bubble, 'sent');
    if (data.message && typeof data.message.content === 'string') {
      appendMessage('assistant', data.message.content);
    }
    say('');
    return true;
  }

  // The message is saved (or not) but has no reply: say so and offer the retry, which sends
  // the same key, so it can never produce a second message or a second reply.
  function failed(turn, label, quiet) {
    var button = setState(turn.bubble, 'failed', label, function () { retry(turn); });
    say(label + ' Use \u201cTry again\u201d to send it again.');
    if (button && !quiet) button.focus();
    return false;
  }

  // The message could not be accepted at all (too long, the conversation is gone, ...): it
  // is not in the conversation, so it goes back into the box.
  function rejected(turn, data) {
    removeNode(turn.bubble);
    if (chatInput) chatInput.value = turn.text;
    say((data && data.detail) || 'That message could not be sent.');
    return false;
  }

  // The outcome of a send is not known (the connection dropped, or another window is working
  // on it): ask the server instead of guessing, and offer a retry only if it did not finish.
  function settle(turn, tries, quiet) {
    return fetch(turnUrl(turn), { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(readJson)
      .then(function (result) {
        if (leaveIfBlocked(result.res, result.data)) return false;
        if (result.res.status === 404) return failed(turn, 'Not sent.', quiet);
        if (!result.res.ok) return failed(turn, 'No reply yet.', quiet);
        var state = result.data.turn && result.data.turn.status;
        if (state === 'completed' && result.data.message) return delivered(turn, result.data);
        if (state === 'pending' && tries < 30) {
          say('Still waiting for your mentor\u2026');
          return sleep(2000).then(function () { return settle(turn, tries + 1, quiet); });
        }
        return failed(turn, 'No reply yet.', quiet);
      }, function () {
        return failed(turn, 'Not sent. Check your connection.', quiet);
      });
  }

  // Resolves true when the reply arrived.
  function deliver(turn) {
    var typing = showTyping();
    return fetch('/api/mentor/chat/', {
      method: 'POST',
      headers: apiHeaders(),
      credentials: 'same-origin',
      body: JSON.stringify({ content: turn.text, conversation_id: turn.conversation, turn_key: turn.key }),
    })
      .then(readJson)
      .then(function (result) {
        removeNode(typing);
        if (leaveIfBlocked(result.res, result.data)) return false;
        if (result.res.ok) return delivered(turn, result.data);
        var data = result.data || {};
        if (result.res.status === 409 && data.code === 'turn_in_progress') {
          say('Still working on your last message\u2026');
          return sleep(2000).then(function () { return settle(turn, 0); });
        }
        if (result.res.status >= 500) return failed(turn, 'No reply yet.');
        return rejected(turn, data);
      }, function () {
        // No response: it may or may not have arrived. Find out.
        removeNode(typing);
        return settle(turn, 0);
      });
  }

  function finish(ok) {
    setBusy(false);
    if (ok && chatInput) chatInput.focus();
  }

  function retry(turn) {
    if (sending) return;
    setBusy(true);
    say('Sending\u2026');
    setState(turn.bubble, 'sending');
    deliver(turn).then(finish);
  }

  if (chatForm) {
    chatForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var text = chatInput.value.trim();
      if (!text || sending) return;
      setBusy(true);
      say('Sending\u2026');

      ensureConversation()
        .then(function (id) {
          var turn = { key: newKey(), text: text, conversation: id, bubble: null };
          turn.bubble = appendMessage('user', text);
          setState(turn.bubble, 'sending');
          chatInput.value = '';
          return deliver(turn);
        })
        .catch(function (error) {
          // Nothing was sent: the text stays in the box.
          if (!(error && error.message === 'redirected')) {
            say('Could not start the conversation. Please try again.');
          }
          return false;
        })
        .then(finish);
    });
  }

  // A message that had no reply when the page was built: pick it up where it left off.
  if (turnNotice && conversationId) {
    var resumed = {
      key: turnNotice.getAttribute('data-turn-key'),
      text: turnNotice.getAttribute('data-turn-text') || '',
      conversation: conversationId,
      bubble: lastUserBubble(),
    };
    var wasPending = turnNotice.getAttribute('data-turn-status') === 'pending';
    removeNode(turnNotice);
    if (wasPending) {
      setBusy(true);
      say('Your last message is still being answered\u2026');
      setState(resumed.bubble, 'sending');
      settle(resumed, 0, true).then(finish);
    } else {
      failed(resumed, 'No reply yet.', true);
    }
  }

  // Scroll chat to bottom on load
  if (chatMessages) {
    chatMessages.scrollTop = chatMessages.scrollHeight;
  }

  // ── Conversation list on small screens ──────────────────────
  var convToggle = document.getElementById('conv-toggle');
  var convSidebar = document.getElementById('chat-sidebar');
  if (convToggle && convSidebar) {
    convToggle.addEventListener('click', function () {
      var open = convSidebar.classList.toggle('open');
      convToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // ── Delete conversation from history ────────────────────────
  var convEmpty = document.getElementById('conv-empty');
  var deleteDialog = document.getElementById('delete-dialog');
  var deleteBody = document.getElementById('delete-dialog-body');

  // The confirmation spells out what deleting removes and what stays. The server renders that
  // text for each conversation into a <template>; resolves true only if the person confirms.
  function confirmDelete(id) {
    var info = document.querySelector('template[data-delete-info="' + id + '"]');
    if (!deleteDialog || !deleteBody || typeof deleteDialog.showModal !== 'function' || !info) {
      // No <dialog> support: the browser's own confirmation, with the same words.
      var text = info ? info.content.textContent.replace(/\s+/g, ' ').trim() : '';
      return Promise.resolve(window.confirm('Delete this conversation? ' + text));
    }
    return new Promise(function (resolve) {
      while (deleteBody.firstChild) deleteBody.removeChild(deleteBody.firstChild);
      deleteBody.appendChild(info.content.cloneNode(true));
      deleteDialog.returnValue = 'cancel'; // Escape closes without choosing
      deleteDialog.addEventListener('close', function onClose() {
        deleteDialog.removeEventListener('close', onClose);
        resolve(deleteDialog.returnValue === 'delete');
      });
      deleteDialog.showModal();
    });
  }

  document.querySelectorAll('[data-delete-conversation]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var id = btn.getAttribute('data-delete-conversation');
      confirmDelete(id).then(function (confirmed) {
        if (!confirmed) return;

        btn.disabled = true;
        fetch('/api/mentor/conversations/' + id + '/', {
          method: 'DELETE',
          headers: apiHeaders(),
        })
          .then(function (res) {
            // 404 means it is already gone, so the row should disappear either way
            if (!res.ok && res.status !== 404) throw new Error('Delete failed');

            if (String(conversationId) === id) {
              window.location.href = '/chat/';
              return;
            }

            var row = btn.closest('.conv-row');
            var list = row.parentNode;
            row.remove();
            if (convEmpty && !list.querySelector('.conv-row')) {
              convEmpty.hidden = false;
            }
          })
          .catch(function () {
            btn.disabled = false;
            say('Could not delete the conversation. Please try again.');
          });
      });
    });
  });

  // ── Habit log toggle ────────────────────────────────────────
  document.querySelectorAll('[data-habit-log]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var habitId = btn.getAttribute('data-habit-log');
      btn.disabled = true;
      btn.textContent = 'Logging...';

      fetch('/api/habits/' + habitId + '/log/', {
        method: 'POST',
        headers: apiHeaders(),
        body: JSON.stringify({ count: 1 }),
      })
        .then(function (res) { return res.json(); })
        .then(function () {
          btn.textContent = 'Logged';
          btn.classList.remove('btn-primary');
          btn.classList.add('btn-secondary');
        })
        .catch(function () {
          btn.disabled = false;
          btn.textContent = 'Log';
        });
    });
  });

  // ── Dark mode toggle ────────────────────────────────────────
  var themeToggle = document.getElementById('theme-toggle');
  if (themeToggle) {
    var currentTheme = localStorage.getItem('theme');
    if (currentTheme === 'dark') {
      document.documentElement.style.colorScheme = 'dark';
    }

    themeToggle.addEventListener('click', function () {
      var isDark = localStorage.getItem('theme') === 'dark';
      if (isDark) {
        localStorage.removeItem('theme');
        document.documentElement.style.colorScheme = '';
      } else {
        localStorage.setItem('theme', 'dark');
        document.documentElement.style.colorScheme = 'dark';
      }
    });
  }
})();
