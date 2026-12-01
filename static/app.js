(() => {
  'use strict';
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const root = $('#browser');
  if (!root) return;

  const CSRF = $('meta[name="csrf-token"]').content;
  const cfg = root.dataset;
  const CUR = cfg.path;
  const CHUNK = parseInt(cfg.chunk, 10);
  const MAX = parseInt(cfg.max, 10);
  const PREVIEW_KINDS = new Set(['image', 'video', 'audio', 'pdf', 'text']);
  const items = $$('#items .item[data-rel]');

  // ------------------------------------------------------------ helpers
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const reload = (delay = 0) => setTimeout(() => location.reload(), delay);

  function fmtSize(n) {
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return i ? `${n.toFixed(1)} ${u[i]}` : `${n} B`;
  }

  function toast(msg, type = 'info', ms = 3500) {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  async function api(url, body) {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await r.json(); } catch (_) { /* non-JSON */ }
    if (r.status === 401) reload(1500);
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  }

  function reportErrors(res) {
    if (res.errors && res.errors.length) { toast(res.errors.join('\n'), 'error', 6000); reload(2500); }
    else reload();
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); }
    catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      document.execCommand('copy'); ta.remove();
    }
    toast('Copied to clipboard', 'success');
  }

  function submitZip(paths) {
    const f = document.createElement('form');
    f.method = 'post'; f.action = cfg.zipUrl; f.hidden = true;
    const add = (n, v) => { const i = document.createElement('input'); i.type = 'hidden'; i.name = n; i.value = v; f.appendChild(i); };
    add('csrf_token', CSRF); add('base', CUR);
    paths.forEach(p => add('paths', p));
    document.body.appendChild(f); f.submit(); f.remove();
    toast('Preparing ZIP… the download will start shortly.');
  }

  // ------------------------------------------------------------ dialogs
  function openDialog({ title, message = '', input, select, okText = 'OK', cancelText = 'Cancel', danger = false, readonly = false }) {
    return new Promise(resolve => {
      const d = $('#dialog'), form = $('#dialog-form'), field = $('#dialog-field');
      const ok = $('#dialog-ok'), cancel = $('#dialog-cancel');
      $('#dialog-title').textContent = title;
      $('#dialog-message').textContent = message;
      field.innerHTML = '';
      let ctrl = null;
      if (select) {
        ctrl = document.createElement('select');
        select.options.forEach(([v, l]) => ctrl.add(new Option(l, v)));
        ctrl.value = select.value;
      } else if (input !== undefined) {
        ctrl = document.createElement('input');
        ctrl.type = 'text'; ctrl.value = input; ctrl.readOnly = readonly;
      }
      if (ctrl) field.appendChild(ctrl);
      ok.textContent = okText;
      ok.className = `btn ${danger ? 'danger' : 'primary'}`;
      cancel.textContent = cancelText;
      d.hidden = false;
      setTimeout(() => {
        if (!ctrl) return ok.focus();
        ctrl.focus();
        if (ctrl.tagName === 'INPUT') {
          const dot = ctrl.value.lastIndexOf('.');
          ctrl.setSelectionRange(0, readonly || dot <= 0 ? ctrl.value.length : dot);
        }
      }, 0);
      const close = val => { d.hidden = true; form.onsubmit = cancel.onclick = d.onkeydown = null; resolve(val); };
      form.onsubmit = e => { e.preventDefault(); close(ctrl ? ctrl.value : true); };
      cancel.onclick = () => close(null);
      d.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); close(null); } };
    });
  }

  function openInfo(title, contentNode) {
    $('#info-title').textContent = title;
    const body = $('#info-body');
    body.innerHTML = '';
    body.appendChild(contentNode);
    $('#info').hidden = false;
  }
  $('#info-close').onclick = () => { $('#info').hidden = true; };

  // ------------------------------------------------------------ item actions
  async function shareItem(rel, name) {
    const hours = await openDialog({
      title: `Share "${name}"`,
      message: 'Anyone with the link can view and download this item without logging in, until the link expires.',
      select: { options: [['1', '1 hour'], ['24', '1 day'], ['168', '7 days'], ['720', '30 days']], value: '24' },
      okText: 'Create link',
    });
    if (!hours) return;
    const res = await api(cfg.shareUrl, { path: rel, hours: Number(hours) });
    const copy = await openDialog({
      title: 'Share link created',
      message: `Expires: ${new Date(res.expires * 1000).toLocaleString()}`,
      input: res.url, readonly: true, okText: 'Copy link', cancelText: 'Close',
    });
    if (copy) copyText(res.url);
  }

  async function doAction(act, item) {
    const { rel, name } = item.dataset;
    const isDir = item.dataset.kind === 'dir';
    if (act === 'download') {
      if (isDir) submitZip([rel]); else location.href = `${item.dataset.file}?download=1`;
    } else if (act === 'share') {
      await shareItem(rel, name);
    } else if (act === 'rename') {
      const newName = await openDialog({ title: 'Rename', input: name, okText: 'Rename' });
      if (newName && newName.trim() && newName !== name) { await api(cfg.renameUrl, { path: rel, name: newName.trim() }); reload(); }
    } else if (act === 'delete') {
      const yes = await openDialog({
        title: 'Delete', danger: true, okText: 'Delete',
        message: `Delete "${name}"${isDir ? ' and everything inside it' : ''}? This cannot be undone.`,
      });
      if (yes) reportErrors(await api(cfg.deleteUrl, { paths: [rel] }));
    }
  }

  $('#items').addEventListener('click', async e => {
    const item = e.target.closest('.item[data-rel]');
    if (!item) return;
    if (e.target.classList.contains('sel')) return updateSelection();
    const btn = e.target.closest('[data-act]');
    if (btn) {
      e.preventDefault();
      try { await doAction(btn.dataset.act, item); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const link = e.target.closest('a');
    if (link && PREVIEW_KINDS.has(item.dataset.kind) && e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
      e.preventDefault();
      openPreview(item);
    }
  });

  // ------------------------------------------------------------ selection & bulk actions
  const visibleItems = () => items.filter(i => !i.hidden);
  const selectedItems = () => items.filter(i => $('.sel', i).checked);

  function updateSelection() {
    const sel = selectedItems();
    items.forEach(i => i.classList.toggle('selected', $('.sel', i).checked));
    $('#sel-count').textContent = sel.length ? `${sel.length} selected` : 'Select all';
    $$('.bulk').forEach(b => { b.disabled = !sel.length; });
    const vis = visibleItems();
    $('#select-all').checked = vis.length > 0 && vis.every(i => $('.sel', i).checked);
  }

  $('#select-all').addEventListener('change', e => {
    visibleItems().forEach(i => { $('.sel', i).checked = e.target.checked; });
    updateSelection();
  });

  $('#bulk-zip').addEventListener('click', () => submitZip(selectedItems().map(i => i.dataset.rel)));

  const bulkMove = $('#bulk-move');
  if (bulkMove) bulkMove.addEventListener('click', async () => {
    const paths = selectedItems().map(i => i.dataset.rel);
    const dest = await openDialog({
      title: `Move ${paths.length} item(s)`,
      message: 'Destination folder path, relative to Home (e.g. "photos/2024"). Leave empty for Home.',
      input: CUR, okText: 'Move',
    });
    if (dest === null) return;
    try { reportErrors(await api(cfg.moveUrl, { paths, dest: dest.trim() })); } catch (err) { toast(err.message, 'error'); }
  });

  const bulkDelete = $('#bulk-delete');
  if (bulkDelete) bulkDelete.addEventListener('click', async () => {
    const paths = selectedItems().map(i => i.dataset.rel);
    const yes = await openDialog({
      title: 'Delete selected', danger: true, okText: `Delete ${paths.length}`,
      message: `Permanently delete ${paths.length} item(s), including folder contents? This cannot be undone.`,
    });
    if (!yes) return;
    try { reportErrors(await api(cfg.deleteUrl, { paths })); } catch (err) { toast(err.message, 'error'); }
  });

  // ------------------------------------------------------------ toolbar
  $('#btn-mkdir').addEventListener('click', async () => {
    const name = await openDialog({ title: 'New folder', input: '', okText: 'Create' });
    if (!name || !name.trim()) return;
    try { await api(cfg.mkdirUrl, { path: CUR, name: name.trim() }); reload(); } catch (err) { toast(err.message, 'error'); }
  });

  $('#filter').addEventListener('input', e => {
    const q = e.target.value.trim().toLowerCase();
    items.forEach(i => { i.hidden = !!q && !i.dataset.name.toLowerCase().includes(q); });
    updateSelection();
  });

  $('#sort').addEventListener('change', e => {
    const [sort, order] = e.target.value.split('-');
    location.search = new URLSearchParams({ sort, order }).toString();
  });

  function setView(view) {
    const el = $('#items');
    el.classList.toggle('grid', view === 'grid');
    el.classList.toggle('list', view !== 'grid');
    $('#btn-view').textContent = view === 'grid' ? '☰ List' : '▦ Grid';
    localStorage.setItem('fb-view', view);
    if (view === 'grid') {
      $$('img[data-src]', el).forEach(img => {
        img.onload = () => img.parentElement.classList.add('loaded');
        img.src = img.dataset.src;
        img.removeAttribute('data-src');
      });
    }
  }
  $('#btn-view').addEventListener('click', () => setView($('#items').classList.contains('grid') ? 'list' : 'grid'));
  setView(localStorage.getItem('fb-view') || 'list');

  $('#btn-search').addEventListener('click', async () => {
    const q = await openDialog({
      title: 'Search', message: 'Find files and folders by name in this folder and all subfolders.',
      input: $('#filter').value, okText: 'Search',
    });
    if (!q || !q.trim()) return;
    try {
      const r = await fetch(`${cfg.searchUrl}?${new URLSearchParams({ q: q.trim(), path: CUR })}`);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || 'Search failed');
      const ul = document.createElement('ul');
      ul.className = 'results';
      if (!data.results.length) ul.innerHTML = '<li class="muted">No matches found.</li>';
      data.results.forEach(res => {
        const li = document.createElement('li');
        const a = document.createElement('a');
        a.href = res.url; a.textContent = `${res.icon} ${res.name}`;
        if (!res.is_dir) { a.target = '_blank'; a.rel = 'noopener'; }
        const where = document.createElement('a');
        where.href = res.parent_url; where.className = 'muted small'; where.textContent = `in /${res.parent}`;
        li.append(a, where);
        ul.appendChild(li);
      });
      const title = `${data.results.length}${data.truncated ? '+' : ''} result(s) for "${q.trim()}"`;
      openInfo(title, ul);
    } catch (err) { toast(err.message, 'error'); }
  });

  const activityBtn = $('#btn-activity');
  if (activityBtn) activityBtn.addEventListener('click', async () => {
    try {
      const r = await fetch(cfg.activityUrl);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || 'Failed to load activity');
      const pre = document.createElement('pre');
      pre.textContent = data.lines.join('\n') || 'No activity yet.';
      openInfo('Recent activity (newest first)', pre);
    } catch (err) { toast(err.message, 'error'); }
  });

  // ------------------------------------------------------------ preview
  let pvList = [], pvIdx = -1;
  const pvBody = $('#preview-body');

  function stopMedia() {
    $$('video, audio', pvBody).forEach(m => { m.pause(); m.removeAttribute('src'); m.load(); });
  }

  function previewMessage(text) {
    const div = document.createElement('div');
    div.className = 'preview-msg';
    div.textContent = text;
    return div;
  }

  function renderPreview() {
    const item = pvList[pvIdx];
    const { kind, name } = item.dataset;
    const url = item.dataset.file;
    const size = Number(item.dataset.size);
    stopMedia();
    pvBody.innerHTML = '';
    $('#preview-title').textContent = `${name} · ${fmtSize(size)} (${pvIdx + 1}/${pvList.length})`;
    $('#preview-download').href = `${url}?download=1`;
    $('#preview-open').href = url;
    $('#preview-prev').hidden = $('#preview-next').hidden = pvList.length < 2;

    let el;
    if (kind === 'image') {
      el = document.createElement('img'); el.src = url; el.alt = name;
    } else if (kind === 'video' || kind === 'audio') {
      el = document.createElement(kind);
      el.controls = true; el.autoplay = true; el.playsInline = true; el.src = url;
      el.onerror = () => el.replaceWith(previewMessage(`Your browser can't play this ${kind} format.\nUse Download to save it instead.`));
    } else if (kind === 'pdf') {
      el = document.createElement('iframe'); el.src = url; el.title = name;
    } else if (kind === 'text') {
      if (size > 2 * 1024 * 1024) {
        el = previewMessage('This file is too large to preview. Use Download instead.');
      } else {
        el = document.createElement('pre'); el.textContent = 'Loading…';
        fetch(url).then(r => r.text()).then(t => { el.textContent = t; }).catch(() => { el.textContent = 'Failed to load file.'; });
      }
    }
    pvBody.appendChild(el);
  }

  function openPreview(item) {
    pvList = visibleItems().filter(i => PREVIEW_KINDS.has(i.dataset.kind));
    pvIdx = pvList.indexOf(item);
    renderPreview();
    $('#preview').hidden = false;
  }

  function closePreview() { stopMedia(); pvBody.innerHTML = ''; $('#preview').hidden = true; }
  function stepPreview(d) { pvIdx = (pvIdx + d + pvList.length) % pvList.length; renderPreview(); }

  $('#preview-close').onclick = closePreview;
  $('#preview-prev').onclick = () => stepPreview(-1);
  $('#preview-next').onclick = () => stepPreview(1);
  $('#preview').addEventListener('click', e => { if (e.target === pvBody) closePreview(); });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !$('#info').hidden) { $('#info').hidden = true; return; }
    if ($('#preview').hidden || !$('#dialog').hidden) return;
    const inMedia = ['VIDEO', 'AUDIO'].includes(e.target.tagName);
    if (e.key === 'Escape') closePreview();
    else if (inMedia) return;
    else if (e.key === 'ArrowLeft' && pvList.length > 1) stepPreview(-1);
    else if (e.key === 'ArrowRight' && pvList.length > 1) stepPreview(1);
  });

  // ------------------------------------------------------------ uploads (chunked + resumable)
  const panel = $('#upload-panel'), list = $('#upload-list');
  const queue = [];
  const PARALLEL = 3;
  let active = 0, okCount = 0, failCount = 0;

  function randomId() {
    const a = new Uint8Array(16);
    crypto.getRandomValues(a);
    return Array.from(a, b => b.toString(16).padStart(2, '0')).join('');
  }

  function makeRow(relpath, size) {
    const row = document.createElement('div');
    row.className = 'up-row';
    const name = document.createElement('div');
    name.className = 'ellipsis'; name.textContent = relpath; name.title = relpath;
    const bar = document.createElement('div');
    bar.className = 'up-bar'; bar.appendChild(document.createElement('div'));
    const status = document.createElement('div');
    status.className = 'up-status'; status.textContent = `Waiting… (${fmtSize(size)})`;
    row.append(name, bar, status);
    list.appendChild(row);
    return { row, fill: bar.firstChild, status };
  }

  function updateTitle() {
    const pending = queue.length + active;
    $('#upload-title').textContent = pending
      ? `Uploading ${pending} file(s)…`
      : `Uploads: ${okCount} done${failCount ? `, ${failCount} failed` : ''}`;
  }

  function enqueue(file, relpath) {
    relpath = relpath || file.name;
    panel.hidden = false;
    const ui = makeRow(relpath, file.size);
    if (MAX && file.size > MAX) {
      ui.row.classList.add('error');
      ui.status.textContent = `Too large (limit ${fmtSize(MAX)})`;
      failCount++;
      updateTitle();
      return;
    }
    queue.push({ file, relpath, id: randomId(), ui });
    updateTitle();
    pump();
  }

  function pump() {
    while (active < PARALLEL && queue.length) {
      const job = queue.shift();
      active++;
      runJob(job).finally(() => {
        active--;
        updateTitle();
        pump();
        if (!active && !queue.length) allDone();
      });
    }
  }

  function allDone() {
    if (okCount && !failCount) { toast(`Uploaded ${okCount} file(s)`, 'success'); reload(900); }
    else if (failCount) toast(`${failCount} upload(s) failed. Refresh the page to see uploaded files.`, 'error', 6000);
  }

  function postChunk(fd, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('POST', cfg.uploadUrl);
      x.setRequestHeader('X-CSRF-Token', CSRF);
      x.timeout = 10 * 60 * 1000;
      x.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded); };
      x.onload = () => {
        let data = {};
        try { data = JSON.parse(x.responseText); } catch (_) { /* non-JSON */ }
        resolve({ status: x.status, data });
      };
      x.onerror = () => reject(new Error('Network error'));
      x.ontimeout = () => reject(new Error('Timed out'));
      x.send(fd);
    });
  }

  async function runJob(job) {
    const { file, ui } = job;
    const total = file.size;
    const started = Date.now();
    let offset = 0, retries = 0;
    const show = sent => {
      const pct = total ? Math.min(100, (sent / total) * 100) : 100;
      const secs = (Date.now() - started) / 1000;
      ui.fill.style.width = `${pct}%`;
      ui.status.textContent = `${pct.toFixed(0)}% · ${fmtSize(sent)} / ${fmtSize(total)}${secs > 1 ? ` · ${fmtSize(sent / secs)}/s` : ''}`;
    };
    const fail = msg => { ui.row.classList.add('error'); ui.status.textContent = `Failed: ${msg}`; failCount++; };
    show(0);

    for (;;) {
      const end = Math.min(offset + CHUNK, total);
      const fd = new FormData();
      fd.append('dest', CUR);
      fd.append('relpath', job.relpath);
      fd.append('upload_id', job.id);
      fd.append('offset', String(offset));
      fd.append('total', String(total));
      fd.append('chunk', file.slice(offset, end), 'chunk');
      let res;
      try {
        res = await postChunk(fd, loaded => show(offset + Math.min(loaded, end - offset)));
      } catch (err) {
        if (++retries > 6) return fail(err.message);
        ui.status.textContent = `${err.message} – retrying (${retries}/6)…`;
        await sleep(1500 * retries);
        continue;
      }
      const { status, data } = res;
      if (status === 409 && typeof data.offset === 'number') { offset = data.offset; continue; }
      if (status >= 500 || status === 0) {
        if (++retries > 6) return fail(data.error || `Server error ${status}`);
        await sleep(1500 * retries);
        continue;
      }
      if (status >= 400) return fail(data.error || `Error ${status}`);
      retries = 0;
      if (data.done) {
        ui.fill.style.width = '100%';
        ui.row.classList.add('done');
        ui.status.textContent = `✓ Uploaded ${fmtSize(total)}${data.name !== file.name ? ` as "${data.name}"` : ''}`;
        okCount++;
        return;
      }
      offset = data.offset;
    }
  }

  $('#upload-close').onclick = () => { panel.hidden = true; };
  $('#file-input').addEventListener('change', e => { Array.from(e.target.files).forEach(f => enqueue(f)); e.target.value = ''; });
  $('#folder-input').addEventListener('change', e => {
    Array.from(e.target.files).forEach(f => enqueue(f, f.webkitRelativePath || f.name));
    e.target.value = '';
  });

  window.addEventListener('beforeunload', e => {
    if (active || queue.length) { e.preventDefault(); e.returnValue = ''; }
  });

  // Drag & drop (files and whole folders)
  const overlay = $('#drop-overlay');
  const hasFiles = e => e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files');
  let dragDepth = 0;

  async function walkEntry(entry, prefix, out) {
    if (entry.isFile) {
      const file = await new Promise((res, rej) => entry.file(res, rej));
      out.push({ file, path: prefix + file.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do {
        batch = await new Promise((res, rej) => reader.readEntries(res, rej));
        for (const child of batch) await walkEntry(child, `${prefix}${entry.name}/`, out);
      } while (batch.length);
    }
  }

  async function filesFromDrop(dt) {
    // Entries must be read synchronously, before any await.
    const entries = Array.from(dt.items || [])
      .filter(i => i.kind === 'file')
      .map(i => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
    const plain = Array.from(dt.files);
    const out = [];
    if (entries.length && entries.every(Boolean)) {
      for (const entry of entries) await walkEntry(entry, '', out);
    } else {
      plain.forEach(f => out.push({ file: f, path: f.name }));
    }
    return out;
  }

  window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; overlay.hidden = false; });
  window.addEventListener('dragover', e => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
  window.addEventListener('dragleave', e => {
    if (!hasFiles(e)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) overlay.hidden = true;
  });
  window.addEventListener('drop', async e => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    overlay.hidden = true;
    try {
      const files = await filesFromDrop(e.dataTransfer);
      files.forEach(f => enqueue(f.file, f.path));
    } catch (err) { toast(`Could not read dropped items: ${err.message}`, 'error'); }
  });
})();
