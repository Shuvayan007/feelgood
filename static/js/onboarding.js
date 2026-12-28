/* ============================================================
   Feel Good — onboarding conversation

   The server owns the questionnaire: it decides which question is next, validates every
   answer and stores it. This script only draws the state the server sends (``ui``) and
   relays explicit choices. Nothing it shows is saved until the server's reply says so, so a
   failed request leaves the conversation exactly as it was.
   ============================================================ */

(function () {
  'use strict';

  var root = document.getElementById('ob-root');
  if (!root) return;

  var urls = {
    chat: root.getAttribute('data-chat-url'),
    state: root.getAttribute('data-state-url'),
    review: root.getAttribute('data-review-url'),
    done: root.getAttribute('data-done-url'),
    intro: root.getAttribute('data-intro-url'),
    login: root.getAttribute('data-login-url'),
    answer: root.getAttribute('data-answer-url'),
  };
  var els = {
    messages: document.getElementById('ob-messages'),
    controls: document.getElementById('ob-controls'),
    form: document.getElementById('ob-form'),
    input: document.getElementById('ob-input'),
    send: document.getElementById('ob-send'),
    steps: document.getElementById('ob-steps'),
    sectionLabel: document.getElementById('ob-section-label'),
    progressLabel: document.getElementById('ob-progress-label'),
    progressFill: document.getElementById('ob-progress-fill'),
    progressBar: document.getElementById('ob-progressbar'),
  };

  var ui = JSON.parse(document.getElementById('ob-ui').textContent);
  var busy = false;
  var notice = null;
  var lastTyped = '';

  // ── helpers ─────────────────────────────────────────────────

  function cookie(name) {
    var parts = document.cookie.split(';');
    for (var i = 0; i < parts.length; i++) {
      var c = parts[i].trim();
      if (c.indexOf(name + '=') === 0) return decodeURIComponent(c.substring(name.length + 1));
    }
    return null;
  }

  function headers() {
    return { 'Content-Type': 'application/json', 'X-CSRFToken': cookie('csrftoken') || '' };
  }

  // Names a turn for the server, so sending it again (a retry, a double click, a dropped
  // connection) can never apply it twice: the server returns the finished turn instead.
  function newKey() {
    var bytes = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('');
  }

  function el(tag, props) {
    var node = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (key) {
        if (key === 'text') node.textContent = props[key];
        else if (key === 'className') node.className = props[key];
        else node.setAttribute(key, props[key]);
      });
    }
    return node;
  }

  function empty(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function scrollDown() {
    els.messages.scrollTop = els.messages.scrollHeight;
  }

  function addMessage(role, text) {
    var node = el('div', { className: 'msg msg-multiline ' + (role === 'user' ? 'msg-user' : 'msg-assistant') });
    node.textContent = text;
    els.messages.appendChild(node);
    scrollDown();
    return node;
  }

  function clearNotice() {
    if (notice && notice.parentNode) notice.parentNode.removeChild(notice);
    notice = null;
  }

  // A line in the conversation that is not part of it: it is never saved.
  function showNotice(text, link) {
    clearNotice();
    notice = el('div', { className: 'msg msg-notice', role: 'status' });
    notice.appendChild(document.createTextNode(text));
    if (link) {
      notice.appendChild(document.createTextNode(' '));
      notice.appendChild(el('a', { href: link.href, text: link.text }));
    }
    els.messages.appendChild(notice);
    scrollDown();
  }

  function formUrl() {
    return urls.answer.replace('FIELD_ID', encodeURIComponent(ui.field_id)) +
      '?next=' + encodeURIComponent(window.location.pathname);
  }

  // ── drawing the state ───────────────────────────────────────

  function renderProgress() {
    var p = ui.progress;
    els.progressFill.style.setProperty('--progress', p.percent + '%');
    els.progressBar.setAttribute('aria-valuenow', String(p.percent));
    els.progressLabel.textContent = p.addressed + ' of ' + p.total + ' covered';

    if (ui.kind === 'question' && ui.section) {
      els.sectionLabel.textContent =
        'Part ' + ui.section.index + ' of ' + ui.section.total + ': ' + ui.section.title;
    } else if (ui.kind === 'eligibility') {
      els.sectionLabel.textContent = 'Before we start';
    } else if (ui.kind === 'review') {
      els.sectionLabel.textContent = 'Ready to review';
    } else {
      els.sectionLabel.textContent = '';
    }

    empty(els.steps);
    (ui.sections || []).forEach(function (s) {
      var current = ui.kind === 'question' && ui.section && ui.section.id === s.id;
      var cls = 'ob-step' + (current ? ' is-current' : '') + (s.status === 'done' ? ' is-done' : '');
      var li = el('li', { className: cls, text: s.title });
      if (current) li.setAttribute('aria-current', 'step');
      els.steps.appendChild(li);
    });
  }

  function chip(label, onClick, quiet) {
    var button = el('button', { type: 'button', className: 'ob-chip' + (quiet ? ' ob-chip-quiet' : '') });
    button.textContent = label;
    button.addEventListener('click', onClick);
    return button;
  }

  function row(className) {
    return el('div', { className: className || 'ob-options' });
  }

  function answer(value, label, unit) {
    var payload = { action: 'answer', field_id: ui.field_id, value: value };
    if (unit) payload.unit = unit;
    return send(payload, label);
  }

  // An offered action names the question or section it is for; sending that back lets the
  // server refuse it if another window has moved the conversation on.
  function actionPayload(action) {
    var payload = { action: action.id };
    if (action.field_id) payload.field_id = action.field_id;
    if (action.section_id) payload.section_id = action.section_id;
    return payload;
  }

  // Pick several options. ``ordered`` questions rank them in the order they are picked.
  function multiSelect(control, allowNone) {
    var selected = [];
    var wrap = row('ob-options');
    wrap.setAttribute('role', 'group');
    wrap.setAttribute('aria-label', control.ordered ? 'Choose in order of importance' : 'Choose all that apply');
    var buttons = [];

    function paint() {
      buttons.forEach(function (entry) {
        var index = selected.indexOf(entry.option.value);
        entry.button.setAttribute('aria-pressed', index >= 0 ? 'true' : 'false');
        entry.button.textContent =
          (control.ordered && index >= 0 ? (index + 1) + '. ' : '') + entry.option.label;
      });
    }

    control.options.forEach(function (option) {
      var button = el('button', { type: 'button', className: 'ob-chip', 'aria-pressed': 'false' });
      button.textContent = option.label;
      button.addEventListener('click', function () {
        var index = selected.indexOf(option.value);
        if (index >= 0) {
          selected.splice(index, 1);
        } else {
          if (control.max && selected.length >= control.max) {
            showNotice('You can choose up to ' + control.max + '.');
            return;
          }
          selected.push(option.value);
        }
        paint();
      });
      buttons.push({ option: option, button: button });
      wrap.appendChild(button);
    });

    var actions = row('ob-options');
    var save = el('button', { type: 'button', className: 'btn btn-primary btn-sm', text: 'Save choice' });
    save.addEventListener('click', function () {
      if (!selected.length) {
        showNotice(allowNone ? 'Pick at least one, or choose "None of these".' : 'Pick at least one option.');
        return;
      }
      var labels = selected.map(function (value) {
        for (var i = 0; i < control.options.length; i++) {
          if (control.options[i].value === value) return control.options[i].label;
        }
        return String(value);
      });
      answer(selected.slice(), labels.join(', '));
    });
    actions.appendChild(save);
    if (allowNone) {
      actions.appendChild(chip('None of these', function () { answer([], 'None of these'); }, true));
    }
    return [wrap, actions];
  }

  function inlineForm(build, onSubmit) {
    var form = el('form', { className: 'ob-inline' });
    build(form);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      onSubmit(form);
    });
    return form;
  }

  function numberControl(control) {
    var input = el('input', {
      type: 'number', className: 'form-control', step: control.type === 'integer' ? '1' : 'any',
      inputmode: control.type === 'integer' ? 'numeric' : 'decimal', 'aria-label': ui.question,
    });
    var select = null;
    // The bounds are in the question's own unit, so the browser may only enforce them while
    // that unit is selected; the server checks the converted value for every other unit.
    function applyRange() {
      var native = !select || select.value === control.unit;
      ['min', 'max'].forEach(function (name) {
        if (native && control[name] !== undefined) input.setAttribute(name, control[name]);
        else input.removeAttribute(name);
      });
    }
    return inlineForm(function (form) {
      form.appendChild(input);
      if (control.units && control.units.length > 1) {
        select = el('select', { className: 'form-control', 'aria-label': 'Unit' });
        control.units.forEach(function (unit) {
          var option = el('option', { value: unit, text: unit });
          if (unit === control.unit) option.selected = true;
          select.appendChild(option);
        });
        select.addEventListener('change', applyRange);
        form.appendChild(select);
      } else if (control.unit) {
        form.appendChild(el('span', { className: 'text-muted', text: control.unit }));
      }
      form.appendChild(el('button', { type: 'submit', className: 'btn btn-primary btn-sm', text: 'Save' }));
      applyRange();
    }, function () {
      var raw = input.value.trim();
      var value = Number(raw);
      if (raw === '' || !isFinite(value)) {
        showNotice('Enter a number.');
        return;
      }
      var unit = select ? select.value : null;
      answer(value, raw + (unit ? ' ' + unit : ''), unit);
    });
  }

  function weekControl(control) {
    var inputs = {};
    return inlineForm(function (form) {
      form.className = 'ob-week';
      control.days.forEach(function (day) {
        var cell = el('div', { className: 'form-group' });
        var id = 'ob-day-' + day.value;
        cell.appendChild(el('label', { 'for': id, text: day.label }));
        var input = el('input', {
          id: id, type: 'number', className: 'form-control', min: '0', max: String(control.max),
          step: '1', inputmode: 'numeric', placeholder: '0',
        });
        inputs[day.value] = input;
        cell.appendChild(input);
        form.appendChild(cell);
      });
      form.appendChild(el('button', { type: 'submit', className: 'btn btn-primary btn-sm', text: 'Save' }));
    }, function () {
      var value = {};
      var any = false;
      for (var i = 0; i < control.days.length; i++) {
        var key = control.days[i].value;
        var raw = inputs[key].value.trim();
        var minutes = raw === '' ? 0 : Number(raw);
        if (raw !== '') any = true;
        if (!isFinite(minutes) || minutes < 0 || minutes > control.max || minutes !== Math.floor(minutes)) {
          showNotice('Use whole minutes between 0 and ' + control.max + ' for each day.');
          return;
        }
        value[key] = minutes;
      }
      if (!any) {
        showNotice('Enter the minutes you could use on at least one day (0 for days you cannot).');
        return;
      }
      var parts = control.days
        .filter(function (d) { return value[d.value] > 0; })
        .map(function (d) { return d.label + ' ' + value[d.value]; });
      answer(value, parts.length ? parts.join(', ') + ' min' : 'No time available on any day');
    });
  }

  function simpleInput(type, label, placeholder) {
    var input = el('input', { type: type, className: 'form-control', 'aria-label': ui.question });
    if (placeholder) input.setAttribute('placeholder', placeholder);
    return inlineForm(function (form) {
      form.appendChild(input);
      form.appendChild(el('button', { type: 'submit', className: 'btn btn-primary btn-sm', text: label || 'Save' }));
    }, function () {
      var raw = input.value.trim();
      if (!raw) {
        showNotice('Enter an answer first.');
        return;
      }
      answer(raw, raw);
    });
  }

  function deviceTimezone() {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch (e) {
      return '';
    }
  }

  function questionControls(parts) {
    var control = ui.control;
    var now = el('div', { className: 'ob-now' });
    now.appendChild(document.createTextNode('Now: '));
    now.appendChild(el('strong', { text: ui.question }));
    if (ui.current) now.appendChild(document.createTextNode(' \u00b7 your answer so far: ' + ui.current));
    parts.push(now);

    if (control.kind === 'buttons') {
      var options = row('ob-options');
      control.options.forEach(function (o) {
        options.appendChild(chip(o.label, function () { answer(o.value, o.label); }));
      });
      parts.push(options);
    } else if (control.kind === 'checkboxes') {
      parts = parts.concat(multiSelect(control, control.allow_none));
    } else if (control.kind === 'goals') {
      if (control.options.length) {
        parts = parts.concat(multiSelect(control, true));
      }
    } else if (control.kind === 'week_grid') {
      parts.push(weekControl(control));
    } else if (control.kind === 'number') {
      parts.push(numberControl(control));
    } else if (control.kind === 'time') {
      parts.push(simpleInput('time', 'Save'));
    } else if (control.kind === 'timezone') {
      var zone = deviceTimezone();
      var zones = row('ob-options');
      if (zone) {
        zones.appendChild(chip('Use my device timezone (' + zone + ')', function () { answer(zone, zone); }));
        parts.push(zones);
      }
      parts.push(simpleInput('text', 'Save', control.placeholder));
    } else if (control.allow_none) {
      var none = row('ob-options');
      none.appendChild(chip('None', function () { answer([], 'None'); }, true));
      parts.push(none);
    }

    var actions = row('ob-options ob-actions-quiet');
    (ui.actions || []).forEach(function (action) {
      actions.appendChild(chip(action.label, function () {
        send(actionPayload(action), action.label);
      }, true));
    });
    if (actions.childNodes.length) parts.push(actions);

    parts.push(el('div', { className: 'text-sm' }));
    var link = el('a', { href: formUrl(), text: 'Prefer a form? Answer this question on its own page.' });
    parts[parts.length - 1].appendChild(link);
    return parts;
  }

  function renderControls() {
    empty(els.controls);
    var parts = [];

    if (ui.kind === 'eligibility') {
      parts.push(el('div', { className: 'ob-now', text: ui.why || '' }));
      var choices = row('ob-options');
      ui.control.options.forEach(function (o) {
        choices.appendChild(chip(o.label, function () {
          send({ action: 'eligibility', adult: o.value }, o.label);
        }));
      });
      parts.push(choices);
    } else if (ui.kind === 'review') {
      var go = row('ob-options');
      go.appendChild(el('a', { href: urls.review, className: 'btn btn-primary', text: 'Review and confirm' }));
      (ui.actions || []).forEach(function (action) {
        go.appendChild(chip(action.label, function () { send(actionPayload(action), action.label); }, true));
      });
      parts.push(go);
    } else if (ui.kind === 'complete') {
      var finished = row('ob-options');
      finished.appendChild(el('a', { href: urls.done, className: 'btn btn-primary', text: 'Continue' }));
      parts.push(finished);
    } else if (ui.kind === 'question') {
      parts = questionControls(parts);
    }

    parts.forEach(function (part) { els.controls.appendChild(part); });
    applyBusy();
  }

  function applyInputState() {
    var typing = ui.kind === 'question';
    els.input.disabled = busy || !typing;
    els.send.disabled = busy || !typing;
    els.input.setAttribute(
      'placeholder',
      typing ? 'Type your reply, or use the options above'
        : ui.kind === 'eligibility' ? 'Please use the buttons above to answer'
        : 'Use the buttons above'
    );
  }

  function applyBusy() {
    var nodes = els.controls.querySelectorAll('button, input, select');
    for (var i = 0; i < nodes.length; i++) nodes[i].disabled = busy;
    els.controls.setAttribute('aria-busy', busy ? 'true' : 'false');
    applyInputState();
  }

  function render() {
    renderProgress();
    renderControls();
  }

  // ── talking to the server ───────────────────────────────────

  function setBusy(flag) {
    busy = flag;
    applyBusy();
  }

  function rebuildMessages(messages) {
    empty(els.messages);
    notice = null;
    messages.forEach(function (m) { addMessage(m.role, m.content); });
  }

  // Re-read the conversation from the server: the single source of truth.
  function refresh() {
    return fetch(urls.state, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (res) {
        if (res.status === 401 || res.status === 403) throw new Error('auth');
        return res.json();
      })
      .then(function (data) {
        if (data.complete) {
          window.location.href = urls.done;
          return;
        }
        if (!data.conversation_id || (data.ui && data.ui.kind === 'ineligible')) {
          window.location.reload();
          return;
        }
        rebuildMessages(data.messages);
        ui = data.ui;
        render();
      });
  }

  function sessionEnded() {
    showNotice('Your session has ended. Your answers so far are saved.', {
      text: 'Sign in to continue',
      href: urls.login + '?next=' + encodeURIComponent(window.location.pathname),
    });
  }

  function onFailure(status, body) {
    var code = body && body.code;
    if (status === 401 || (status === 403 && !code)) return sessionEnded();
    if (status === 403 && code === 'ineligible') return window.location.reload();
    if (status === 409 && code === 'turn_in_progress') {
      // Another window (or an earlier send of this one) is still being handled: let it
      // finish, then show where the conversation got to.
      showNotice((body && body.detail) || 'Still working on your last answer.');
      return window.setTimeout(function () {
        refresh().catch(function () {});
      }, 2500);
    }
    if (status === 409 && (code === 'turn_conflict' || code === 'state_conflict' || code === 'conversation_required')) {
      var detail = (body && body.detail) || 'This conversation changed in another window.';
      // Re-read first: redrawing the conversation clears any notice shown before it.
      return refresh().catch(function () {}).then(function () { showNotice(detail); });
    }
    if (status === 502) {
      showNotice((body && body.detail) || "I couldn't process that just now. Please try again.");
      return offerFallback();
    }
    if (status === 400 && body && body.detail) return showNotice(body.detail);
    return showNotice('Something went wrong. Please try again.');
  }

  // When the language model is unavailable a typed reply can still be saved as written,
  // for the questions where the text itself is the answer.
  function offerFallback() {
    var control = ui.control || {};
    var kind = control.type;
    if (ui.kind !== 'question' || !lastTyped || ['text', 'language_tag', 'tag_list'].indexOf(kind) < 0) return;
    var text = lastTyped;
    var wrap = row('ob-options');
    wrap.appendChild(chip('Save my reply exactly as written', function () {
      var value = kind === 'tag_list'
        ? text.split(',').map(function (s) { return s.trim(); }).filter(Boolean)
        : text;
      answer(value, text).then(function (ok) { if (ok) els.input.value = ''; });
    }));
    els.controls.appendChild(wrap);
    applyBusy();
  }

  function send(payload, label) {
    if (busy) return Promise.resolve(false);
    setBusy(true);
    clearNotice();
    payload.turn_key = newKey();
    var pending = addMessage('user', label);
    var typing = addMessage('assistant', 'One moment\u2026');
    typing.className += ' msg-typing';

    return fetch(urls.chat, {
      method: 'POST', headers: headers(), credentials: 'same-origin', body: JSON.stringify(payload),
    })
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) {
          return { res: res, body: body };
        });
      })
      .then(function (result) {
        pending.remove();
        typing.remove();
        if (result.res.ok) {
          if (result.body.ui && result.body.ui.kind === 'ineligible') {
            // Their chat was deleted with their answers; the introduction page explains why
            // and offers the way to correct a mistaken answer.
            window.location.href = urls.intro;
            return true;
          }
          result.body.messages.forEach(function (m) { addMessage(m.role, m.content); });
          ui = result.body.ui;
          if (result.body.complete) {
            window.location.href = urls.done;
            return true;
          }
          return true;
        }
        onFailure(result.res.status, result.body);
        return false;
      })
      .catch(function () {
        pending.remove();
        typing.remove();
        showNotice("I couldn't reach the server. Checking where we got to\u2026");
        refresh().then(clearNotice).catch(function () {
          showNotice("I couldn't reach the server. Check your connection and try again.");
        });
        return false;
      })
      .then(function (ok) {
        setBusy(false);
        if (ok) {
          render();
          if (!els.input.disabled) els.input.focus();
          else {
            var first = els.controls.querySelector('button, a, input');
            if (first) first.focus();
          }
        }
        return ok;
      });
  }

  els.form.addEventListener('submit', function (event) {
    event.preventDefault();
    var text = els.input.value.trim();
    if (!text || busy || ui.kind !== 'question') return;
    lastTyped = text;
    send({ action: 'message', text: text, field_id: ui.field_id }, text).then(function (ok) {
      if (ok) {
        els.input.value = '';
        lastTyped = '';
      }
    });
  });

  // Coming back through the browser's back/forward cache can show an old page.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) refresh().catch(function () {});
  });

  // The script draws its own controls, so the plain form that stands in for it is not needed.
  var fallback = document.getElementById('ob-fallback');
  if (fallback) fallback.remove();

  render();
  scrollDown();
})();
