/**
 * Shared frontend helpers for ATW WhatsApp Lab.
 * Handles authenticated localhost API requests, error banners, toasts, and DOM helpers.
 */
'use strict';

window.LabApi = (() => {
  const meta = document.querySelector('meta[name="lab-token"]');
  const TOKEN = meta ? meta.content : '';

  const $ = (id) => document.getElementById(id);

  function setBanner(id, message = '') {
    const el = $(id);
    if (!el) return;
    el.textContent = message;
    el.hidden = !message;
  }

  function setDot(id, tone = '') {
    const el = $(id);
    if (!el) return;
    el.className = tone ? `dot ${tone}` : 'dot';
  }

  function setChip(id, text, tone = '') {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.className = tone ? `status-chip ${tone}` : 'status-chip';
  }

  let toastTimer = null;
  function toast(message, isError = false) {
    const el = $('toast');
    if (!el) return;
    el.textContent = message;
    el.className = isError ? 'toast error' : 'toast';
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 5500);
  }

  async function request(path, options = {}) {
    const headers = { 'X-Lab-Token': TOKEN, ...(options.headers || {}) };
    const res = await fetch('/api' + path, { ...options, headers });
    if (!res.ok) {
      let detail = res.statusText || 'Request failed';
      try {
        const payload = await res.json();
        if (payload && typeof payload.detail === 'string') {
          detail = payload.detail;
        }
      } catch {
        // Keep statusText when response is not JSON.
      }
      throw new Error(detail);
    }
    return res;
  }

  async function getJson(path) {
    const res = await request(path, { method: 'GET' });
    return res.json();
  }

  async function sendJson(path, method, body) {
    const res = await request(path, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return res.json();
  }

  async function uploadFile(path, file) {
    const form = new FormData();
    form.append('file', file);
    const res = await request(path, { method: 'POST', body: form });
    return res.json();
  }

  async function download(path, fallbackName) {
    const res = await request(path, { method: 'GET' });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = fallbackName;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function withLoading(button, label, fn) {
    if (!button) return fn();
    const originalText = button.textContent;
    button.disabled = true;
    if (label) button.textContent = label;
    try {
      return await fn();
    } finally {
      button.disabled = false;
      if (label) button.textContent = originalText;
    }
  }

  function formatTimestamp(value) {
    if (!value) return '—';
    const num = Number(value);
    const date = Number.isFinite(num) && num > 0
      ? new Date(num > 1e12 ? num : num * 1000)
      : new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
  }

  return {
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
  };
})();
