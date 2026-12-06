const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const fmt = n => n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(2) + ' MB';
const el = (t, props = {}, ...kids) => { const e = Object.assign(document.createElement(t), props); kids.forEach(k => e.append(k)); return e; };

// ---------- navigation
function nav() {
  const id = (location.hash || '#pdf-compress').slice(1);
  $$('.tool').forEach(s => s.classList.toggle('on', s.id === id));
  $$('nav a').forEach(a => a.classList.toggle('on', a.getAttribute('href') === '#' + id));
}
addEventListener('hashchange', nav); nav();
$$('.tabs').forEach(t => t.addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  $$('button', t).forEach(x => x.classList.toggle('on', x === b));
  $$('.pane', t.parentElement).forEach(p => p.classList.toggle('on', p.id === b.dataset.pane));
}));

// ---------- server calls
async function call(url, fd) {
  const r = await fetch(url, { method: 'POST', body: fd });
  if (!r.ok) { let m = 'Request failed'; try { m = (await r.json()).error } catch { } throw new Error(m); }
  const blob = await r.blob();
  return {
    blob, size: blob.size, orig: +r.headers.get('X-Original-Size') || 0,
    name: decodeURIComponent(r.headers.get('X-Filename') || 'result'), notes: decodeURIComponent(r.headers.get('X-Notes') || '')
  };
}
async function json(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json(); if (!r.ok) throw new Error(j.error); return j;
}
function showRes(box, res, preview) {
  box.replaceChildren();
  const url = URL.createObjectURL(res.blob);
  const ok = el('div', { className: 'ok' }, el('div', { className: 'big', textContent: res.orig ? `${fmt(res.orig)} → ${fmt(res.size)}` : `Ready (${fmt(res.size)})` }));
  const parts = res.notes.split(/(?=WARNING:)/).filter(Boolean);
  const nt = el('div', { className: 'nt' });
  parts.forEach(p => nt.append(el('span', { className: p.startsWith('WARNING') ? 'wn' : '', textContent: p + ' ' })));
  ok.append(nt, el('a', { className: 'dl', href: url, download: res.name, textContent: 'Download ' + res.name }));
  if (preview) ok.append(el('img', { src: url }));
  box.append(ok);
}
const showErr = (box, e) => box.replaceChildren(el('div', { className: 'er', textContent: e.message }));
function run(btn, box, fn, preview) {
  btn.addEventListener('click', async () => {
    const t = btn.textContent; btn.disabled = true; btn.textContent = 'Working…'; box.replaceChildren();
    try { const r = await fn(); if (r) showRes(box, r, preview); } catch (e) { showErr(box, e); }
    btn.disabled = false; btn.textContent = t;
  });
}

// ---------- drop zones
function dropzone(root, onFiles) {
  const lab = $('.drop', root), inp = $('input', lab);
  const take = fl => { fl = [...fl]; if (fl.length) onFiles(fl); inp.value = ''; };
  inp.addEventListener('change', () => take(inp.files));
  ['dragenter', 'dragover'].forEach(ev => lab.addEventListener(ev, e => { e.preventDefault(); lab.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => lab.addEventListener(ev, e => { e.preventDefault(); lab.classList.remove('over'); }));
  lab.addEventListener('drop', e => take(e.dataTransfer.files));
}
function singleFile(root, cb) {
  const st = { file: null };
  dropzone(root, fl => { st.file = fl[0]; $('.picked', root).textContent = `${fl[0].name}  (${fmt(fl[0].size)})`; cb && cb(st.file); });
  return st;
}
const need = f => { if (!f) throw new Error('Choose a file first.'); return f; };

// ---------- ordered list (mergers)
function orderList(root, name) {
  let items = [];
  const box = $('.files', root);
  const draw = () => {
    box.replaceChildren(...items.map((f, i) => {
      const mv = (d) => () => { const j = i + d; if (j < 0 || j >= items.length) return;[items[i], items[j]] = [items[j], items[i]]; draw(); };
      return el('div', { className: 'frow' }, el('span', { className: 'n', textContent: i + 1 }), el('span', { className: 'nm', textContent: f.name }),
        el('span', { className: 'sz', textContent: fmt(f.size) }),
        Object.assign(el('button', { className: 'sm', textContent: '↑' }), { onclick: mv(-1) }),
        Object.assign(el('button', { className: 'sm', textContent: '↓' }), { onclick: mv(1) }),
        Object.assign(el('button', { className: 'sm', textContent: '✕' }), { onclick: () => { items.splice(i, 1); draw(); } }));
    }));
  };
  dropzone(root, fl => {
    const top = $(`input[name="${name}"]:checked`).value === 'top';
    items = top ? [...fl, ...items] : [...items, ...fl]; draw();
  });
  $('.rev', root).onclick = () => { items.reverse(); draw(); };
  $('.clr', root).onclick = () => { items = []; draw(); };
  return () => items;
}

// ---------- page / picture picker
function picker(grid, spec, count, thumbUrl, labelPfx) {
  grid.hidden = false; grid.replaceChildren();
  const cells = [];
  for (let i = 0; i < count; i++) {
    const c = el('div', { className: 'cell' }, el('img', { src: thumbUrl(i), loading: 'lazy', alt: '' }), `${labelPfx} ${i + 1}`);
    c.onclick = () => { c.classList.toggle('sel'); spec.value = compress(cells.map((x, k) => x.classList.contains('sel') ? k + 1 : 0).filter(Boolean)); };
    cells.push(c); grid.append(c);
  }
  const sync = () => {
    const set = new Set(); spec.value.split(/[,;\s]+/).filter(Boolean).forEach(p => {
      const m = p.match(/^(\d*|last)-(\d*|last)$/i);
      const v = x => /last/i.test(x) ? count : +x;
      if (m) { const a = m[1] ? v(m[1]) : 1, b = m[2] ? v(m[2]) : count; for (let k = Math.min(a, b); k <= Math.max(a, b); k++) set.add(k); }
      else if (/^(\d+|last)$/i.test(p)) set.add(v(p));
    });
    cells.forEach((c, k) => c.classList.toggle('sel', set.has(k + 1)));
  };
  spec.oninput = sync; spec.value = ''; 
}
function compress(a) {
  const out = []; for (let i = 0; i < a.length; i++) { let j = i; while (a[j + 1] === a[j] + 1) j++; out.push(j > i + 1 ? `${a[i]}-${a[j]}` : j > i ? `${a[i]},${a[j]}` : `${a[i]}`); i = j; }
  return out.join(',');
}
async function makeSession(files, kind) {
  const fd = new FormData(); files.forEach(f => fd.append('files', f)); fd.append('kind', kind);
  const r = await fetch('/api/session', { method: 'POST', body: fd }); const j = await r.json();
  if (!r.ok) throw new Error(j.error); return j;
}

// ---------- PDF compress
{
  const root = $('#pdf-compress'), f = singleFile(root);
  $$('[data-kb]', root).forEach(b => b.onclick = () => $('#pc-kb').value = b.dataset.kb);
  run($('#pc-go'), $('#pc-res'), () => {
    const fd = new FormData(); fd.append('file', need(f.file)); fd.append('target_kb', $('#pc-kb').value);
    fd.append('preset', $('#pc-preset').value); fd.append('raster', $('#pc-raster').checked ? 1 : 0);
    return call('/api/pdf/compress', fd);
  });
}
// ---------- PDF merge
{
  const root = $('#pdf-merge'), get = orderList(root, 'pm-pos');
  run($('#pm-go'), $('#pm-res'), () => {
    const fd = new FormData(); get().forEach(f => fd.append('files', f)); return call('/api/pdf/merge', fd);
  });
}
// ---------- PDF split
{
  const root = $('#pdf-split'); let sid = null; const spec = $('#ps-spec');
  singleFile(root, async file => {
    try { const s = await makeSession([file], 'pdf'); sid = s.id; picker($('#ps-grid'), spec, s.pages, i => `/api/session/${sid}/thumb/${i}`, 'Page'); $('.picked', root).textContent += `  -  ${s.pages} pages`; }
    catch (e) { showErr($('#ps-res'), e); }
  });
  run($('#ps-go'), $('#ps-res'), () => {
    if (!sid) throw new Error('Choose a PDF first.');
    const fd = new FormData(); fd.append('id', sid); fd.append('spec', spec.value); fd.append('mode', $('input[name=ps-mode]:checked').value);
    return call('/api/pdf/split', fd);
  });
}
// ---------- PDF edit: signature
{
  const root = $('#pe-sign'); let sid = null, page = 0, info = null, sigFile = null, sigUrl = null, placements = [];
  const img = $('#pe-img'), box = $('#pe-box'), stage = $('#pe-stage');
  const load = () => { img.src = `/api/session/${sid}/thumb/${page}?zoom=1.6`; $('#pe-pg').textContent = `Page ${page + 1} of ${info.pages}`; $('#pe-pages').value = page + 1; };
  singleFile(root, async file => {
    try {
      info = await makeSession([file], 'pdf'); sid = info.id; page = 0; placements = []; drawList(); $('#pe-work').hidden = false; load();
      const fr = $('#pe-fieldrow'); fr.hidden = !info.sig_fields; $('span', fr).textContent = `Also place it in the ${info.sig_fields} signature field(s) found in this PDF`;
    } catch (e) { showErr($('#pe-res'), e); }
  });
  $('#pe-prev').onclick = () => { if (sid && page > 0) { page--; load(); } };
  $('#pe-next').onclick = () => { if (sid && page < info.pages - 1) { page++; load(); } };
  const setSig = url => {
    sigUrl = url; $('img', box).src = url; box.hidden = false;
    const t = new Image(); t.onload = () => {
      const w = stage.clientWidth * .3; box.style.width = w + 'px'; box.style.height = w * t.naturalHeight / t.naturalWidth + 'px';
      box.style.left = stage.clientWidth * .55 + 'px'; box.style.top = stage.clientHeight * .8 + 'px';
    }; t.src = url;
  };
  $('#pe-sigfile').onchange = e => { sigFile = e.target.files[0]; if (sigFile) setSig(URL.createObjectURL(sigFile)); };
  // drawing pad
  const pad = $('#pe-pad'), ctx = pad.getContext('2d'); let drawing = false;
  ctx.lineWidth = 3; ctx.lineCap = ctx.lineJoin = 'round'; ctx.strokeStyle = '#0b1f8f';
  const pos = e => { const r = pad.getBoundingClientRect(); return [(e.clientX - r.left) * pad.width / r.width, (e.clientY - r.top) * pad.height / r.height]; };
  pad.onpointerdown = e => { drawing = true; pad.setPointerCapture(e.pointerId); ctx.beginPath(); ctx.moveTo(...pos(e)); };
  pad.onpointermove = e => { if (drawing) { ctx.lineTo(...pos(e)); ctx.stroke(); } };
  pad.onpointerup = () => drawing = false;
  $('#pe-clear').onclick = () => ctx.clearRect(0, 0, pad.width, pad.height);
  $('#pe-use').onclick = () => {
    const d = ctx.getImageData(0, 0, pad.width, pad.height).data; let x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1;
    for (let y = 0; y < pad.height; y++) for (let x = 0; x < pad.width; x++) if (d[(y * pad.width + x) * 4 + 3] > 10) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    if (x1 < 0) return showErr($('#pe-res'), new Error('Draw your signature first.'));
    const c = el('canvas', { width: x1 - x0 + 12, height: y1 - y0 + 12 }); c.getContext('2d').drawImage(pad, x0 - 6, y0 - 6, c.width, c.height, 0, 0, c.width, c.height);
    sigFile = null; setSig(c.toDataURL('image/png'));
  };
  // drag / resize
  let mode = null, sx, sy, bx, by, bw, bh;
  box.onpointerdown = e => { mode = e.target.tagName === 'I' ? 'rs' : 'mv'; box.setPointerCapture(e.pointerId); sx = e.clientX; sy = e.clientY; bx = box.offsetLeft; by = box.offsetTop; bw = box.offsetWidth; bh = box.offsetHeight; e.preventDefault(); };
  box.onpointermove = e => {
    if (!mode) return; const dx = e.clientX - sx, dy = e.clientY - sy;
    if (mode === 'mv') { box.style.left = Math.max(0, Math.min(stage.clientWidth - bw, bx + dx)) + 'px'; box.style.top = Math.max(0, Math.min(stage.clientHeight - bh, by + dy)) + 'px'; }
    else { const w = Math.max(30, Math.min(stage.clientWidth - bx, bw + dx)); box.style.width = w + 'px'; box.style.height = w * bh / bw + 'px'; }
  };
  box.onpointerup = () => mode = null;
  const current = () => {
    const k = info.sizes[page][0] / stage.clientWidth;
    return { pages: $('#pe-pages').value.trim() || String(page + 1), x: box.offsetLeft * k, y: box.offsetTop * k, w: box.offsetWidth * k, h: box.offsetHeight * k };
  };
  const drawList = () => { $('#pe-list').textContent = placements.length ? 'Placements: ' + placements.map(p => 'page ' + p.pages).join(' | ') : ''; };
  $('#pe-add').onclick = () => { if (box.hidden) return showErr($('#pe-res'), new Error('Add a signature first.')); placements.push(current()); drawList(); };
  run($('#pe-go'), $('#pe-res'), () => {
    if (!sid) throw new Error('Choose a PDF first.');
    if (box.hidden) throw new Error('Upload or draw a signature first.');
    const ps = [...placements]; if (!ps.length && !$('#pe-fields').checked) ps.push(current());
    const fd = new FormData(); fd.append('id', sid); fd.append('placements', JSON.stringify(ps)); fd.append('use_fields', $('#pe-fields').checked ? 1 : 0);
    if (sigFile) fd.append('signature', sigFile); else fd.append('signature_data', sigUrl);
    return call('/api/pdf/sign', fd);
  });
}
// ---------- PDF -> Word / Text
{
  const root = $('#pe-conv');
  const sel = $('#pv-font'), info = $('#pv-fontinfo');
  const f = singleFile(root, async file => {
    sel.length = 2; info.textContent = 'Detecting fonts…';
    try {
      const fd = new FormData(); fd.append('file', file);
      const r = await fetch('/api/pdf/fonts', { method: 'POST', body: fd });
      const j = await r.json(); if (!r.ok) throw new Error(j.error);
      const opt = (v, t) => { const o = document.createElement('option'); o.value = v; o.textContent = t; return o; };
      if (j.recommended.length) { const g = document.createElement('optgroup'); g.label = 'Recommended for this text'; j.recommended.forEach(n => g.append(opt(n, n))); sel.append(g); }
      const g2 = document.createElement('optgroup'); g2.label = 'All installed fonts'; j.installed.forEach(n => g2.append(opt(n, n))); sel.append(g2);
      const lines = j.fonts.map(x => `${x.name}${x.scripts.length ? ' [' + x.scripts.join(', ') + ']' : ''}${x.legacy ? ' - legacy font: install it on this PC and choose "Keep the PDF own font"' : (x.installed ? '' : ' - not installed here')}`);
      info.textContent = 'Fonts in PDF: ' + lines.join(' | ') + (j.scripts.length ? '. Auto will use: ' + Object.entries(j.suggested).map(([k, v]) => `${k} → ${v}`).join(', ') + '.' : '.');
    } catch (e) { info.textContent = 'Could not detect fonts: ' + e.message; }
  });
  const go = (url) => () => { const fd = new FormData(); fd.append('file', need(f.file)); fd.append('spec', $('#pv-spec').value); fd.append('ocr', $('#pv-ocr').checked ? 1 : 0); fd.append('font', sel.value); return call(url, fd); };
  run($('#pv-word'), $('#pv-res'), go('/api/pdf/to-word')); run($('#pv-text'), $('#pv-res'), go('/api/pdf/to-text'));
}
// ---------- OCR
{
  const root = $('#pdf-ocr'), f = singleFile(root);
  run($('#po-go'), $('#po-res'), () => {
    const fd = new FormData(); fd.append('file', need(f.file)); fd.append('spec', $('#po-spec').value);
    fd.append('dpi', $('#po-dpi').value); fd.append('redo', $('#po-redo').checked ? 1 : 0);
    return call('/api/pdf/ocr', fd);
  });
}
// ---------- security
{
  const [r1, r2] = $$('#pdf-sec .card'), f1 = singleFile(r1), f2 = singleFile(r2);
  run($('#pu-go'), $('#pu-res'), () => { const fd = new FormData(); fd.append('file', need(f1.file)); fd.append('password', $('#pu-pw').value); return call('/api/pdf/remove-password', fd); });
  run($('#pp-go'), $('#pp-res'), () => {
    const fd = new FormData(); fd.append('file', need(f2.file)); fd.append('password', $('#pp-pw').value);
    fd.append('allow_print', $('#pp-print').checked ? 1 : 0); fd.append('allow_copy', $('#pp-copy').checked ? 1 : 0); fd.append('allow_edit', $('#pp-edit').checked ? 1 : 0);
    return call('/api/pdf/protect', fd);
  });
}
// ---------- PDF <-> PPT
{
  const [c1, c2] = $$('#pdf-ppt .card'), f1 = singleFile(c1), f2 = singleFile(c2);
  run($('#pt-go'), $('#pt-res'), () => { const fd = new FormData(); fd.append('file', need(f1.file)); fd.append('mode', $('input[name=pt-mode]:checked').value); return call('/api/pdf/to-pptx', fd); });
  run($('#tp-go'), $('#tp-res'), () => { const fd = new FormData(); fd.append('file', need(f2.file)); return call('/api/pptx/to-pdf', fd); });
}
// ---------- image compress
{
  const root = $('#img-compress'), f = singleFile(root);
  $$('[data-kb]', root).forEach(b => b.onclick = () => $('#ic-kb').value = b.dataset.kb);
  $('#ic-q').oninput = e => $('#ic-qv').textContent = e.target.value;
  run($('#ic-go'), $('#ic-res'), () => {
    const fd = new FormData(); fd.append('file', need(f.file)); fd.append('target_kb', $('#ic-kb').value); fd.append('quality', $('#ic-q').value);
    fd.append('width', $('#ic-w').value); fd.append('height', $('#ic-h').value); fd.append('fit', $('#ic-fit').value);
    return call('/api/image/compress', fd);
  }, true);
}
// ---------- image merge
{
  const root = $('#img-merge'), get = orderList(root, 'im-pos');
  $('#im-out').onchange = e => { const v = e.target.value; $('#im-pagel').hidden = v !== 'pdf'; $('#im-dirl').hidden = $('#im-fmtl').hidden = v !== 'stitch'; };
  run($('#im-go'), $('#im-res'), () => {
    const fd = new FormData(); get().forEach(f => fd.append('files', f));
    fd.append('output', $('#im-out').value); fd.append('page', $('#im-page').value); fd.append('direction', $('#im-dir').value); fd.append('fmt', $('#im-fmt').value);
    return call('/api/image/merge', fd);
  });
}
// ---------- image split
{
  const root = $('#img-split'); let sid = null; const spec = $('#is-spec');
  dropzone(root, async files => {
    try { const s = await makeSession(files, 'img'); sid = s.id; picker($('#is-grid'), spec, s.pages, i => `/api/session/${sid}/thumb/${i}`, 'Picture'); $('.picked', root).textContent = `${files.length} file(s) - ${s.pages} picture(s)`; }
    catch (e) { showErr($('#is-res'), e); }
  });
  $('#is-mode').onchange = e => $('#is-fmtl').hidden = e.target.value !== 'separate';
  run($('#is-go'), $('#is-res'), () => {
    if (!sid) throw new Error('Choose image(s) first.');
    const fd = new FormData(); fd.append('id', sid); fd.append('spec', spec.value); fd.append('mode', $('#is-mode').value); fd.append('fmt', $('#is-fmt').value);
    return call('/api/image/split', fd);
  });
}
// ---------- crypto
{
  const out = $('#cm-out');
  $('#cm-enc').onclick = async () => {
    const b = $('#cm-eres'); b.replaceChildren(); out.hidden = $('#cm-copy').hidden = true;
    try { const j = await json('/api/crypto/encode', { password: $('#cm-pw').value, keyword: $('#cm-kw').value }); out.textContent = j.word; out.hidden = $('#cm-copy').hidden = false; }
    catch (e) { showErr(b, e); }
  };
  $('#cm-copy').onclick = () => navigator.clipboard.writeText(out.textContent);
  $('#cm-dec').onclick = async () => {
    const b = $('#cd-res'), o = $('#cd-out'); b.replaceChildren(); o.hidden = true;
    try { const j = await json('/api/crypto/decode', { word: $('#cd-word').value, keyword: $('#cd-kw').value }); o.textContent = j.password; o.hidden = false; }
    catch (e) { showErr(b, e); }
  };
}

// ---------- app lifecycle + updates
setInterval(() => fetch('/api/ping', { method: 'POST' }).catch(() => { }), 4000); fetch('/api/ping', { method: 'POST' });
addEventListener('pagehide', () => navigator.sendBeacon('/api/bye'));
fetch('/api/version').then(r => r.json()).then(j => { $('#ver').textContent = 'Version ' + j.version; $('#dev-ver').textContent = j.version; });
{
  const st = $('#up-status'), inst = $('#up-install'), pg = $('#up-page');
  async function check() {
    st.textContent = 'Checking…'; inst.hidden = pg.hidden = true; $('#up-notes').textContent = ''; $('#up-res').replaceChildren();
    try {
      const j = await (await fetch('/api/update/check')).json().then(x => { if (x.error) throw new Error(x.error); return x; });
      if (!j.newer) { st.textContent = `You are up to date (version ${j.current}).`; return; }
      st.textContent = `Version ${j.latest} is available (you have ${j.current}).`; $('#up-notes').textContent = j.notes;
      if (j.can_install) inst.hidden = false; else { pg.href = j.page; pg.hidden = false; pg.textContent = 'Open release page to download'; }
    } catch (e) { st.textContent = ''; showErr($('#up-res'), e); }
  }
  $('#up-check').onclick = check; addEventListener('hashchange', () => location.hash === '#updates' && check());
  inst.onclick = async () => {
    inst.disabled = true; st.textContent = 'Downloading update…';
    try {
      const r = await fetch('/api/update/install', { method: 'POST' }), j = await r.json(); if (!r.ok) throw new Error(j.error);
      st.textContent = `Installing version ${j.version}. The app will close and reopen by itself in a few seconds.`;
    } catch (e) { st.textContent = ''; showErr($('#up-res'), e); inst.disabled = false; }
  };
}
