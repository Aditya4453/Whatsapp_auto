/**
 * Main UI controller for the ATW WhatsApp Lab local dashboard.
 * Uses window.LabApi (loaded from /api.js).
 */
'use strict';

(() => {
  const {
    $,
    setBanner,
    setDot,
    setChip,
    toast,
    getJson,
    sendJson,
    request,
    uploadFile,
    download,
    withLoading,
    formatTimestamp,
  } = window.LabApi;

  const VIEWS = ['status', 'connect', 'contacts', 'conversations', 'logs'];
  let activeChatId = null;

  /* -------------------- Navigation -------------------- */

  function showView(name, updateHash = true) {
    const view = VIEWS.includes(name) ? name : 'status';

    document.querySelectorAll('.view').forEach((el) => {
      el.classList.toggle('is-active', el.dataset.view === view);
    });
    document.querySelectorAll('.nav-item').forEach((el) => {
      el.classList.toggle('is-active', el.dataset.nav === view);
    });

    if (updateHash && window.location.hash !== '#' + view) {
      history.replaceState(null, '', '#' + view);
    }

    // Refresh view-specific data when opening the tab.
    if (view === 'contacts') loadContacts().catch(() => {});
    if (view === 'conversations') loadConversations().catch(() => {});
    if (view === 'logs') loadLogs().catch(() => {});
    if (view === 'connect') loadSession().catch(() => {});
  }

  function initNavigation() {
    document.querySelectorAll('[data-nav]').forEach((el) => {
      el.addEventListener('click', () => showView(el.dataset.nav));
    });
    window.addEventListener('hashchange', () => {
      showView(window.location.hash.slice(1), false);
    });
    showView(window.location.hash.slice(1) || 'status', false);
  }

  /* -------------------- 01 · Status -------------------- */

  function sessionTone(status) {
    if (status === 'WORKING') return 'ok';
    if (status === 'SCAN_QR_CODE' || status === 'STARTING') return 'warn';
    return 'error';
  }

  async function loadHealth() {
    setBanner('statusError', '');
    try {
      const data = await getJson('/health');
      const waha = data.waha || {};
      const session = waha.session || {};
      const n8n = data.n8n || {};
      const contacts = data.contacts || {};
      const logs = data.logs || {};

      // WAHA indicator
      if (waha.reachable) {
        const tone = sessionTone(session.status);
        setDot('topWahaDot', tone);
        $('topWahaText').textContent = `WAHA: ${session.status}`;
        setDot('cardWahaDot', tone);
        $('cardWahaValue').textContent = session.status;
        $('cardWahaMeta').textContent = `${session.engine || 'Unknown engine'} · v${waha.version || '?'}`;
      } else {
        setDot('topWahaDot', 'error');
        $('topWahaText').textContent = 'WAHA: Offline';
        setDot('cardWahaDot', 'error');
        $('cardWahaValue').textContent = 'Offline';
        $('cardWahaMeta').textContent = waha.error || 'Could not reach WAHA.';
      }

      // n8n indicator
      if (n8n.reachable) {
        setDot('topN8nDot', 'ok');
        $('topN8nText').textContent = 'n8n: Online';
        setDot('cardN8nDot', 'ok');
        $('cardN8nValue').textContent = 'Online';
        $('cardN8nMeta').textContent =
          n8n.executions_api === 'configured'
            ? 'REST API key configured'
            : 'Executions API key not set';
      } else {
        setDot('topN8nDot', 'error');
        $('topN8nText').textContent = 'n8n: Offline';
        setDot('cardN8nDot', 'error');
        $('cardN8nValue').textContent = 'Offline';
        $('cardN8nMeta').textContent = 'Check container on port 5678';
      }

      // Contacts & Logs
      const totalContacts = contacts.total || 0;
      $('cardContactsValue').textContent = String(totalContacts);
      $('cardContactsMeta').textContent =
        `${contacts.local_opt_outs || 0} local opt-out(s) · not enforced by bot`;
      $('navContactBadge').textContent = String(totalContacts);
      $('navContactBadge').hidden = totalContacts === 0;

      $('cardLogsValue').textContent = String(logs.entries || 0);
      const kb = ((logs.size_bytes || 0) / 1024).toFixed(1);
      $('cardLogsMeta').textContent = `${logs.file || 'activity.log.jsonl'} · ${kb} KB`;

      if (data.links) {
        $('linkWahaDashboard').href = data.links.waha_dashboard;
        $('linkN8n').href = data.links.n8n;
      }
    } catch (err) {
      setBanner('statusError', err.message);
    }
  }

  /* -------------------- 02 · Connect / QR -------------------- */

  function renderSession(session) {
    const status = session.status || 'UNKNOWN';
    const tone = sessionTone(status);
    $('sessionName').textContent = session.session || 'default';
    setChip('sessionStateChip', status, tone);
    $('sessionEngine').textContent = session.engine || '—';
    $('sessionAccount').textContent = session.account
      ? session.account.push_name || session.account.id || 'Connected'
      : 'Not linked';

    setDot('topWahaDot', tone);
    $('topWahaText').textContent = `WAHA: ${status}`;

    if (status === 'WORKING') {
      $('qrPanel').hidden = true;
      setBanner('connectInfo', 'Session is WORKING. No need to scan the QR code again.');
    } else if (status === 'SCAN_QR_CODE') {
      setBanner('connectInfo', 'Session is waiting for a QR scan. Click "Show / refresh QR" below.');
    } else {
      setBanner('connectInfo', '');
    }
  }

  async function loadSession() {
    setBanner('connectError', '');
    try {
      const session = await getJson('/session');
      renderSession(session);
    } catch (err) {
      setBanner('connectError', err.message);
      setChip('sessionStateChip', 'Unavailable', 'error');
    }
  }

  function initConnect() {
    $('checkSessionBtn').addEventListener('click', () =>
      withLoading($('checkSessionBtn'), 'Checking…', loadSession)
    );

    $('startSessionBtn').addEventListener('click', () =>
      withLoading($('startSessionBtn'), 'Starting…', async () => {
        setBanner('connectError', '');
        try {
          const result = await sendJson('/session/start', 'POST', {});
          renderSession(result);
          toast(
            result.action === 'already_working'
              ? 'Session is already connected.'
              : 'Session start requested.'
          );
        } catch (err) {
          setBanner('connectError', err.message);
        }
      })
    );

    $('showQrBtn').addEventListener('click', () =>
      withLoading($('showQrBtn'), 'Loading QR…', async () => {
        setBanner('connectError', '');
        try {
          const res = await request('/session/qr', { method: 'GET' });
          const blob = await res.blob();
          const img = $('qrImage');
          if (img.src.startsWith('blob:')) URL.revokeObjectURL(img.src);
          img.src = URL.createObjectURL(blob);
          $('qrPanel').hidden = false;
        } catch (err) {
          $('qrPanel').hidden = true;
          setBanner('connectError', err.message);
        }
      })
    );
  }

  /* -------------------- 03 · Contacts -------------------- */

  function renderImportSummary(result) {
    const box = $('importSummary');
    box.replaceChildren();
    const summary = document.createElement('div');
    summary.textContent =
      `Imported ${result.accepted} row(s) (${result.added} added, ${result.updated} updated). ` +
      `${result.rejected.length} row(s) rejected.`;
    box.append(summary);

    if (result.rejected.length) {
      const list = document.createElement('ul');
      result.rejected.slice(0, 20).forEach((item) => {
        const li = document.createElement('li');
        const prefix = item.row ? `Row ${item.row}: ` : '';
        li.textContent = `${prefix}${item.reason}`;
        list.append(li);
      });
      box.append(list);
    }
    box.hidden = false;
  }

  async function loadContacts() {
    setBanner('contactsError', '');
    try {
      const data = await getJson('/contacts');
      const items = data.items || [];
      $('contactCountText').textContent = String(items.length);
      $('navContactBadge').textContent = String(items.length);
      $('navContactBadge').hidden = items.length === 0;
      $('clearContactsBtn').hidden = items.length === 0;

      if (!items.length) {
        $('contactsEmpty').hidden = false;
        $('contactsTableWrap').hidden = true;
        return;
      }

      $('contactsEmpty').hidden = true;
      $('contactsTableWrap').hidden = false;
      const tbody = $('contactsTbody');
      tbody.replaceChildren();

      for (const c of items) {
        const tr = document.createElement('tr');

        const tdName = document.createElement('td');
        tdName.textContent = c.name;

        const tdPhone = document.createElement('td');
        tdPhone.textContent = `+${c.phone}`;

        const tdRole = document.createElement('td');
        tdRole.textContent = c.role;

        const tdSource = document.createElement('td');
        tdSource.textContent = c.source;

        const tdPref = document.createElement('td');
        const chip = document.createElement('span');
        chip.className = c.local_opt_out ? 'status-chip warn' : 'status-chip ok';
        chip.textContent = c.local_opt_out ? 'Local opt-out (not bot-enforced)' : 'Local active';
        tdPref.append(chip);

        const tdActions = document.createElement('td');
        const wrap = document.createElement('div');
        wrap.className = 'cell-actions';

        const toggleBtn = document.createElement('button');
        toggleBtn.type = 'button';
        toggleBtn.className = 'secondary small-btn';
        toggleBtn.textContent = c.local_opt_out ? 'Set active' : 'Mark local opt-out';
        toggleBtn.onclick = () =>
          withLoading(toggleBtn, 'Saving…', async () => {
            try {
              await sendJson(`/contacts/${encodeURIComponent(c.phone)}/toggle-opt-out`, 'POST', {});
              await loadContacts();
              loadHealth().catch(() => {});
              toast('Local preference updated (live bot is unaffected).');
            } catch (err) {
              setBanner('contactsError', err.message);
            }
          });

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'ghost danger-text small-btn';
        delBtn.textContent = 'Remove';
        delBtn.onclick = async () => {
          if (!confirm(`Remove ${c.name} (+${c.phone}) from the local list?`)) return;
          try {
            await request(`/contacts/${encodeURIComponent(c.phone)}`, { method: 'DELETE' });
            await loadContacts();
            loadHealth().catch(() => {});
            toast('Contact removed locally.');
          } catch (err) {
            setBanner('contactsError', err.message);
          }
        };

        wrap.append(toggleBtn, delBtn);
        tdActions.append(wrap);
        tr.append(tdName, tdPhone, tdRole, tdSource, tdPref, tdActions);
        tbody.append(tr);
      }
    } catch (err) {
      setBanner('contactsError', err.message);
    }
  }

  function initContacts() {
    $('uploadForm').addEventListener('submit', async (event) => {
      event.preventDefault();
      const file = $('contactFile').files[0];
      if (!file) {
        setBanner('contactsError', 'Select a .csv or .xlsx file first.');
        return;
      }
      await withLoading($('uploadBtn'), 'Importing…', async () => {
        setBanner('contactsError', '');
        try {
          const result = await uploadFile('/contacts/upload', file);
          renderImportSummary(result);
          $('contactFile').value = '';
          await loadContacts();
          loadHealth().catch(() => {});
          toast(`Imported ${result.accepted} contact(s).`);
        } catch (err) {
          setBanner('contactsError', err.message);
        }
      });
    });

    $('importPasteBtn').addEventListener('click', () =>
      withLoading($('importPasteBtn'), 'Importing…', async () => {
        setBanner('contactsError', '');
        const text = $('pasteCsv').value;
        if (!text.trim()) {
          setBanner('contactsError', 'Paste CSV rows before importing.');
          return;
        }
        try {
          const result = await sendJson('/contacts/import', 'POST', { text });
          renderImportSummary(result);
          $('pasteCsv').value = '';
          await loadContacts();
          loadHealth().catch(() => {});
          toast(`Imported ${result.accepted} contact(s).`);
        } catch (err) {
          setBanner('contactsError', err.message);
        }
      })
    );

    $('clearContactsBtn').addEventListener('click', async () => {
      if (!confirm('Clear all locally stored test contacts? This does not affect WhatsApp or n8n.')) {
        return;
      }
      try {
        await request('/contacts', { method: 'DELETE' });
        await loadContacts();
        loadHealth().catch(() => {});
        toast('Local contacts cleared.');
      } catch (err) {
        setBanner('contactsError', err.message);
      }
    });

    $('templateLink').addEventListener('click', async (event) => {
      event.preventDefault();
      try {
        await download('/contacts/template', 'contacts_template.csv');
      } catch (err) {
        setBanner('contactsError', err.message);
      }
    });

    $('exportCsvBtn').addEventListener('click', () =>
      download('/contacts/export?format=csv', 'atw-local-contacts.csv').catch((err) =>
        setBanner('contactsError', err.message)
      )
    );

    $('exportJsonBtn').addEventListener('click', () =>
      download('/contacts/export?format=json', 'atw-local-contacts.json').catch((err) =>
        setBanner('contactsError', err.message)
      )
    );
  }

  /* -------------------- 04 · Conversations -------------------- */

  async function loadChatMessages(chatId) {
    activeChatId = chatId;
    const thread = $('chatThread');
    thread.replaceChildren();

    const loading = document.createElement('p');
    loading.className = 'muted';
    loading.textContent = 'Loading messages…';
    thread.append(loading);

    try {
      const data = await getJson(`/conversations/${encodeURIComponent(chatId)}/messages`);
      thread.replaceChildren();
      if (data.status !== 'available') {
        const msg = document.createElement('p');
        msg.className = 'muted';
        msg.textContent = data.reason || 'Messages unavailable.';
        thread.append(msg);
        return;
      }
      if (!data.messages.length) {
        const empty = document.createElement('p');
        empty.className = 'muted';
        empty.textContent = 'No messages found in this chat.';
        thread.append(empty);
        return;
      }
      for (const m of data.messages) {
        const bubble = document.createElement('div');
        bubble.className = m.direction === 'outgoing' ? 'bubble outgoing' : 'bubble';
        const meta = document.createElement('div');
        meta.className = 'bubble-meta';
        meta.textContent = `${m.direction} · ${formatTimestamp(m.timestamp)}`;
        const body = document.createElement('div');
        body.textContent = m.body || (m.has_media ? '[Media message]' : '[Empty message]');
        bubble.append(meta, body);
        thread.append(bubble);
      }
    } catch (err) {
      thread.replaceChildren();
      const errEl = document.createElement('p');
      errEl.className = 'muted';
      errEl.textContent = err.message;
      thread.append(errEl);
    }
  }

  async function loadConversations() {
    setBanner('convError', '');
    try {
      const data = await getJson('/conversations');
      const waha = data.waha || {};
      const n8n = data.n8n || {};

      // WAHA chats source
      if (waha.status === 'available') {
        setChip('wahaSourceBadge', `Available (${waha.count})`, 'ok');
        $('wahaSourceReason').hidden = true;
        if (waha.chats.length) {
          $('wahaChatsArea').hidden = false;
          $('wahaChatsEmpty').hidden = true;
          const list = $('chatList');
          list.replaceChildren();
          for (const chat of waha.chats) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = chat.id === activeChatId ? 'chat-item is-selected' : 'chat-item';
            const name = document.createElement('span');
            name.className = 'chat-name';
            name.textContent = chat.name;
            const preview = document.createElement('span');
            preview.className = 'chat-preview';
            preview.textContent = chat.last_message || chat.id;
            btn.append(name, preview);
            btn.onclick = () => {
              document.querySelectorAll('.chat-item').forEach((el) => el.classList.remove('is-selected'));
              btn.classList.add('is-selected');
              loadChatMessages(chat.id);
            };
            list.append(btn);
          }
        } else {
          $('wahaChatsArea').hidden = true;
          $('wahaChatsEmpty').hidden = false;
        }
      } else {
        setChip('wahaSourceBadge', 'Unavailable', 'warn');
        $('wahaSourceReason').textContent = waha.reason || 'WAHA chat history is unavailable.';
        $('wahaSourceReason').hidden = false;
        $('wahaChatsArea').hidden = true;
        $('wahaChatsEmpty').hidden = true;
      }

      // n8n executions source
      if (n8n.status === 'available') {
        setChip('n8nSourceBadge', `Available (${n8n.count})`, 'ok');
        $('n8nSourceReason').hidden = true;
        $('n8nOpenWrap').hidden = true;
        $('n8nExecWrap').hidden = false;
        const tbody = $('n8nExecBody');
        tbody.replaceChildren();
        for (const exec of n8n.executions) {
          const tr = document.createElement('tr');
          const idTd = document.createElement('td');
          idTd.textContent = exec.id;
          const statusTd = document.createElement('td');
          statusTd.textContent = exec.status;
          const modeTd = document.createElement('td');
          modeTd.textContent = exec.mode;
          const timeTd = document.createElement('td');
          timeTd.textContent = formatTimestamp(exec.started_at);
          tr.append(idTd, statusTd, modeTd, timeTd);
          tbody.append(tr);
        }
      } else if (n8n.status === 'not_configured') {
        setChip('n8nSourceBadge', 'Not configured', '');
        $('n8nSourceReason').textContent = n8n.reason;
        $('n8nSourceReason').hidden = false;
        $('n8nOpenWrap').hidden = false;
        $('n8nExecWrap').hidden = true;
      } else {
        setChip('n8nSourceBadge', 'Unavailable', 'error');
        $('n8nSourceReason').textContent = n8n.reason || 'n8n executions unavailable.';
        $('n8nSourceReason').hidden = false;
        $('n8nOpenWrap').hidden = false;
        $('n8nExecWrap').hidden = true;
      }
    } catch (err) {
      setBanner('convError', err.message);
    }
  }

  function initConversations() {
    $('refreshConvBtn').addEventListener('click', () =>
      withLoading($('refreshConvBtn'), 'Refreshing…', loadConversations)
    );
  }

  /* -------------------- 05 · Logs -------------------- */

  async function loadLogs() {
    setBanner('logsError', '');
    try {
      const level = $('logLevelFilter').value;
      const query = level ? `?limit=120&level=${encodeURIComponent(level)}` : '?limit=120';
      const data = await getJson(`/logs${query}`);
      const stats = data.stats || {};
      const items = data.items || [];

      const kb = ((stats.size_bytes || 0) / 1024).toFixed(1);
      $('logsMeta').textContent =
        `${stats.entries || 0} persisted entries · ${kb} KB · showing newest ${items.length}`;

      if (!items.length) {
        $('logsEmpty').hidden = false;
        $('logsTableWrap').hidden = true;
        return;
      }

      $('logsEmpty').hidden = true;
      $('logsTableWrap').hidden = false;
      const tbody = $('logsTbody');
      tbody.replaceChildren();

      for (const entry of items) {
        const tr = document.createElement('tr');
        const tdTs = document.createElement('td');
        tdTs.textContent = entry.ts || '—';

        const tdLvl = document.createElement('td');
        const chip = document.createElement('span');
        const tone = entry.level === 'error' ? 'error' : entry.level === 'warn' ? 'warn' : 'ok';
        chip.className = `status-chip ${tone}`;
        chip.textContent = entry.level || 'info';
        tdLvl.append(chip);

        const tdEvent = document.createElement('td');
        tdEvent.textContent = entry.event || '';

        const tdDetails = document.createElement('td');
        tdDetails.className = 'detail-cell';
        tdDetails.textContent = entry.details ? JSON.stringify(entry.details) : '—';

        tr.append(tdTs, tdLvl, tdEvent, tdDetails);
        tbody.append(tr);
      }
    } catch (err) {
      setBanner('logsError', err.message);
    }
  }

  function initLogs() {
    $('refreshLogsBtn').addEventListener('click', () =>
      withLoading($('refreshLogsBtn'), 'Refreshing…', loadLogs)
    );
    $('logLevelFilter').addEventListener('change', () => loadLogs().catch(() => {}));
  }

  /* -------------------- Bootstrap -------------------- */

  function bootstrap() {
    $('refreshHealthBtn').addEventListener('click', () =>
      withLoading($('refreshHealthBtn'), 'Refreshing…', loadHealth)
    );

    initNavigation();
    initConnect();
    initContacts();
    initConversations();
    initLogs();

    loadHealth().catch(() => {});
  }

  bootstrap();
})();
