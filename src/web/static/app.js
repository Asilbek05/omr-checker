'use strict';

document.documentElement.classList.add('js');

const OPTIONS = 'ABCD';
const LAYOUT_KEYS = {'ф': 'A', 'и': 'B', 'с': 'C', 'в': 'D', '1': 'A', '2': 'B', '3': 'C', '4': 'D'};
const ICONS = {
  ok: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  updated: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  duplicate: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  review: '<path d="M12 7v6m0 4v.01"/>',
  nokey: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8m-3 3 3 3"/>',
  error: '<path d="M6 6l12 12M18 6 6 18"/>',
};

function svg(name) {
  return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.error}</svg>`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ------------------------------------------------------------ general */

function initFlashes(root) {
  for (const flash of root.querySelectorAll('.flash-success[data-flash]')) {
    setTimeout(() => {
      flash.classList.add('is-gone');
      setTimeout(() => flash.remove(), 450);
    }, 4500);
  }
}

function initConfirm() {
  document.addEventListener('submit', event => {
    const form = event.target.closest('form[data-confirm]');
    if (form && !window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}

function initPasswords(root) {
  for (const box of root.querySelectorAll('[data-password]')) {
    const input = box.querySelector('input');
    const toggle = box.querySelector('.password-toggle');
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      toggle.textContent = show ? 'Yashirish' : 'Ko‘rsatish';
      toggle.setAttribute('aria-pressed', String(show));
    });
  }
}

/* ------------------------------------------------------------ results table */

function initResults(root) {
  for (const row of root.querySelectorAll('tr[data-href]')) {
    row.addEventListener('click', event => {
      if (event.target.closest('a, button, input')) return;
      window.location.href = row.dataset.href;
    });
  }
  const filter = root.querySelector('[data-filter]');
  if (!filter) return;
  const rows = [...root.querySelectorAll('tr[data-search]')];
  const empty = root.querySelector('[data-empty]');
  const apply = () => {
    const query = filter.value.trim().toLocaleLowerCase('uz');
    let shown = 0;
    for (const row of rows) {
      row.hidden = Boolean(query) && !row.dataset.search.includes(query);
      if (!row.hidden) shown += 1;
    }
    empty.hidden = shown > 0;
  };
  filter.addEventListener('input', apply);
  apply();
}

function refreshResults() {
  const box = document.querySelector('[data-results]');
  if (!box) return;
  clearTimeout(refreshResults.timer);
  refreshResults.timer = setTimeout(async () => {
    try {
      const response = await fetch(box.dataset.url, {headers: {Accept: 'text/html'}});
      if (!response.ok) return;
      const query = box.querySelector('[data-filter]')?.value || '';
      box.innerHTML = await response.text();
      const filter = box.querySelector('[data-filter]');
      if (filter) filter.value = query;
      initResults(box);
      document.querySelector('.flow-inline')?.remove();
    } catch { /* keyingi skanerda yangilanadi */ }
  }, 500);
}

/* ------------------------------------------------------------ scanner */

function shrinkImage(file) {
  const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
  if (isPdf || !file.type.startsWith('image/') || !window.createImageBitmap) return Promise.resolve(file);
  return createImageBitmap(file, {imageOrientation: 'from-image'}).then(bitmap => {
    const scale = Math.min(1, 2400 / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size < 2.5e6) return file;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close?.();
    return new Promise(resolve => canvas.toBlob(blob => resolve(blob || file), 'image/jpeg', 0.9));
  }).catch(() => file);
}

function initScanner(root) {
  const log = root.querySelector('[data-log]');
  const drop = root.querySelector('[data-drop]');
  const fileInput = root.querySelector('[data-files]');
  const nativeCamera = root.querySelector('[data-native-camera]');
  const dialog = root.querySelector('[data-camera-dialog]');
  const video = dialog.querySelector('video');
  const counter = root.querySelector('[data-camera-count]');
  const last = root.querySelector('[data-camera-last]');
  const testId = root.dataset.test;
  const queue = [];
  let running = 0;
  let stream = null;
  let shots = 0;

  function entry(label) {
    const item = el('li', 'log-item is-pending');
    const icon = el('span', 'log-icon');
    icon.append(el('span', 'spinner'));
    const main = el('span', 'log-main');
    main.append(el('b', '', label), el('small', '', 'Tekshirilmoqda…'));
    item.append(icon, main);
    log.prepend(item);
    return item;
  }

  function describe(item, result) {
    const node = el('li', `log-item is-${result.status}`);
    const icon = el('span', 'log-icon');
    icon.innerHTML = svg(result.status === 'review' && result.state !== 'review' ? result.state : result.status);
    const main = el('span', 'log-main');
    const info = result.result;
    if (result.status === 'error') {
      main.append(el('b', '', item.dataset.label), el('small', '', result.message));
      node.append(icon, main);
      return node;
    }
    if (info.name || !info.name_image) {
      main.append(el('b', '', info.name || (info.number ? `№${info.number}` : 'Ism yozilmagan')));
    } else {
      const image = el('img', 'log-name');
      image.src = info.name_image;
      image.alt = 'Qo‘lda yozilgan ism';
      main.append(image);
    }
    const parts = [result.message];
    if (info.number && (info.name || info.name_image)) parts.unshift(`№${info.number}`);
    if (!testId || String(result.test.id) !== testId) parts.unshift(result.test.title);
    main.append(el('small', '', parts.join(' · ')));
    node.append(icon, main);
    if (result.state === 'review') {
      const link = el('a', 'btn btn-sm btn-soft', 'Tekshirish');
      link.href = info.url;
      node.append(link);
    } else if (info.percent !== null && info.percent !== undefined) {
      const link = el('a', 'log-score', `${info.percent}%`);
      link.href = info.url;
      node.append(link);
    }
    return node;
  }

  function cameraNote(results) {
    if (!dialog.open || !results.length) return;
    const result = results[results.length - 1];
    last.className = `camera-last is-${result.status === 'updated' || result.status === 'duplicate' ? 'ok' : result.state || result.status}`;
    if (result.status === 'error') last.textContent = result.message;
    else last.textContent = [result.result.name || (result.result.number ? `№${result.result.number}` : 'Varaq'), result.message].join(' · ');
  }

  async function run(job) {
    try {
      const blob = await shrinkImage(job.file);
      const data = new FormData();
      data.append('csrf', root.dataset.csrf);
      data.append('file', blob, job.file.name.replace(/\.(heic|heif|png|webp)$/i, '.jpg'));
      if (testId) data.append('test', testId);
      const response = await fetch(root.dataset.endpoint, {method: 'POST', body: data, headers: {Accept: 'application/json'}});
      const payload = await response.json().catch(() => ({error: 'Server javob bermadi. Qayta urinib ko‘ring.'}));
      if (!response.ok || payload.error) throw new Error(payload.error || 'Yuklashda xatolik.');
      const nodes = payload.items.map(result => describe(job.item, result));
      job.item.replaceWith(...nodes);
      cameraNote(payload.items);
      if (payload.items.some(result => result.status !== 'error')) refreshResults();
    } catch (error) {
      const message = error instanceof TypeError ? 'Internet uzildi. Faylni qayta yuklang.' : error.message;
      job.item.replaceWith(describe(job.item, {status: 'error', message}));
      cameraNote([{status: 'error', message}]);
    }
  }

  function pump() {
    while (running < 2 && queue.length) {
      const job = queue.shift();
      running += 1;
      run(job).finally(() => {
        running -= 1;
        pump();
      });
    }
  }

  function add(files) {
    for (const file of files) {
      const item = entry(file.name);
      item.dataset.label = file.name;
      queue.push({file, item});
    }
    pump();
  }

  fileInput.addEventListener('change', () => {
    add([...fileInput.files]);
    fileInput.value = '';
  });
  nativeCamera.addEventListener('change', () => {
    add([...nativeCamera.files]);
    nativeCamera.value = '';
  });

  drop.addEventListener('dragover', event => {
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    drop.classList.add('is-over');
  });
  drop.addEventListener('dragleave', event => {
    if (!drop.contains(event.relatedTarget)) drop.classList.remove('is-over');
  });
  drop.addEventListener('drop', event => {
    event.preventDefault();
    drop.classList.remove('is-over');
    add([...event.dataTransfer.files]);
  });

  root.querySelector('[data-camera]').addEventListener('click', async () => {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || typeof dialog.showModal !== 'function') {
      nativeCamera.click();
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {facingMode: {ideal: 'environment'}, width: {ideal: 2560}, height: {ideal: 1440}},
      });
    } catch {
      nativeCamera.click();
      return;
    }
    shots = 0;
    counter.textContent = '0 varaq';
    last.className = 'camera-last';
    last.textContent = 'To‘rt burchakdagi kvadrat ko‘rinsin';
    video.srcObject = stream;
    dialog.showModal();
  });

  function shoot() {
    if (!video.videoWidth) return;
    const scale = Math.min(1, 2400 / Math.max(video.videoWidth, video.videoHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    dialog.classList.add('is-flash');
    setTimeout(() => dialog.classList.remove('is-flash'), 120);
    navigator.vibrate?.(25);
    shots += 1;
    counter.textContent = `${shots} varaq`;
    last.className = 'camera-last';
    last.textContent = 'Tekshirilmoqda…';
    canvas.toBlob(blob => {
      if (blob) add([new File([blob], `kamera-${Date.now()}.jpg`, {type: 'image/jpeg'})]);
    }, 'image/jpeg', 0.9);
  }

  dialog.querySelector('[data-shutter]').addEventListener('click', shoot);
  dialog.addEventListener('keydown', event => {
    if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault();
      shoot();
    }
  });
  dialog.querySelector('[data-camera-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
  });

  window.addEventListener('beforeunload', event => {
    if (running || queue.length) event.preventDefault();
  });
}

/* ------------------------------------------------------------ test form */

function parseKey(text, count) {
  const raw = (text || '').toUpperCase().trim();
  const key = Array(count).fill('-');
  if (!raw) return {key};
  if (/\d/.test(raw)) {
    const pattern = /(\d{1,2})\s*[.):\-]?\s*([ABCD])/g;
    let match;
    let found = false;
    while ((match = pattern.exec(raw))) {
      found = true;
      const number = Number(match[1]);
      if (number < 1 || number > count) return {key, error: `${number}-savol yo‘q: testda ${count} ta savol`};
      key[number - 1] = match[2];
    }
    return found ? {key} : {key, error: 'Format: ABCD… yoki 1A 2B 3C'};
  }
  const letters = raw.replace(/[\s,;.|/]+/g, '').replace(/[?_]/g, '-');
  if (!/^[ABCD-]*$/.test(letters)) return {key, error: 'Faqat A, B, C, D harflari'};
  if (letters.replace(/-+$/, '').length > count) return {key, error: `${count} tadan ko‘p javob`};
  [...letters.slice(0, count)].forEach((letter, index) => { key[index] = letter; });
  return {key};
}

function initTestForm(form) {
  const countInput = form.elements.count;
  const presets = [...form.querySelectorAll('[data-count]')];
  const dtm = form.querySelector('[data-dtm]');
  const tabs = [...form.querySelectorAll('[data-tab]')];
  const csrf = form.elements.csrf.value;
  let current = 'A';

  const count = () => Math.min(90, Math.max(1, parseInt(countInput.value, 10) || 1));
  const variantCount = () => Number(form.querySelector('[name=variants]:checked')?.value || 1);

  const editors = [...form.querySelectorAll('[data-pane]')].map(pane => {
    const input = pane.querySelector('input[name^=key_]');
    const grid = pane.querySelector('[data-grid]');
    const status = pane.querySelector('[data-status]');
    const photo = pane.querySelector('[data-key-photo]');
    const editor = {label: pane.dataset.pane, pane, input, active: 0, rows: []};

    function write(key) {
      input.value = key.join('').replace(/-+$/, '');
      render();
    }

    function build() {
      const total = count();
      if (editor.rows.length === total) return;
      editor.rows = Array.from({length: total}, (_, index) => {
        const row = el('div', 'kq');
        row.dataset.index = index;
        row.append(el('span', 'kq-n', String(index + 1)));
        for (const option of OPTIONS) {
          const button = el('button', '', option);
          button.type = 'button';
          button.dataset.option = option;
          button.tabIndex = -1;
          button.setAttribute('aria-label', `${index + 1}-savol ${option}`);
          row.append(button);
        }
        return row;
      });
      grid.replaceChildren(...editor.rows);
    }

    function render() {
      build();
      const {key, error} = parseKey(input.value, count());
      editor.active = Math.min(editor.active, count() - 1);
      editor.rows.forEach((row, index) => {
        row.classList.toggle('is-active', index === editor.active && document.activeElement === grid);
        for (const button of row.querySelectorAll('button')) {
          const on = button.dataset.option === key[index];
          button.classList.toggle('is-on', on);
          button.setAttribute('aria-pressed', String(on));
        }
      });
      const filled = key.filter(letter => OPTIONS.includes(letter)).length;
      const done = !error && filled === count();
      status.classList.toggle('is-done', done);
      status.textContent = error || (done ? `✓ Kalit to‘liq · ${count()} ta javob` : `${filled} / ${count()} kiritildi`);
      tabs.find(tab => tab.dataset.tab === editor.label)?.classList.toggle('is-done', done);
    }

    function choose(index, letter) {
      const {key, error} = parseKey(input.value, count());
      if (error) return;
      key[index] = key[index] === letter ? '-' : letter;
      editor.active = Math.min(count() - 1, index + (key[index] === '-' ? 0 : 1));
      write(key);
    }

    grid.addEventListener('click', event => {
      const button = event.target.closest('button[data-option]');
      if (!button) return;
      grid.focus({preventScroll: true});
      choose(Number(button.parentElement.dataset.index), button.dataset.option);
    });
    grid.addEventListener('focus', render);
    grid.addEventListener('blur', render);
    grid.addEventListener('keydown', event => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const letter = OPTIONS.includes(event.key.toUpperCase()) ? event.key.toUpperCase() : LAYOUT_KEYS[event.key.toLowerCase()];
      const {key, error} = parseKey(input.value, count());
      if (letter && !error) {
        key[editor.active] = letter;
        editor.active = Math.min(count() - 1, editor.active + 1);
        write(key);
      } else if ((event.key === 'Backspace' || event.key === 'Delete') && !error) {
        if (key[editor.active] === '-' && event.key === 'Backspace') editor.active = Math.max(0, editor.active - 1);
        key[editor.active] = '-';
        write(key);
      } else if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
        editor.active = Math.min(count() - 1, editor.active + 1);
        render();
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
        editor.active = Math.max(0, editor.active - 1);
        render();
      } else {
        return;
      }
      event.preventDefault();
      editor.rows[editor.active]?.scrollIntoView({block: 'nearest'});
    });
    input.addEventListener('input', render);
    input.addEventListener('change', () => {
      const {key, error} = parseKey(input.value, count());
      if (!error) write(key);
    });

    photo.addEventListener('change', async () => {
      const file = photo.files[0];
      photo.value = '';
      if (!file) return;
      status.classList.remove('is-done');
      status.textContent = 'Blanka o‘qilmoqda…';
      const data = new FormData();
      data.append('csrf', csrf);
      data.append('count', String(count()));
      data.append('file', await shrinkImage(file), file.name);
      try {
        const response = await fetch('/kalit-skan', {method: 'POST', body: data, headers: {Accept: 'application/json'}});
        const payload = await response.json();
        if (!response.ok || payload.error) throw new Error(payload.error || 'O‘qib bo‘lmadi.');
        editor.active = 0;
        write([...payload.key]);
        if (payload.unclear) status.textContent = `${payload.unclear} ta javob aniqlanmadi. Ularni qo‘lda belgilang.`;
      } catch (error) {
        status.textContent = error instanceof TypeError ? 'Internet uzildi.' : error.message;
      }
    });

    editor.render = () => {
      editor.rows = editor.rows.length === count() ? editor.rows : [];
      render();
    };
    return editor;
  });

  function showVariants() {
    const visible = OPTIONS.slice(0, variantCount());
    if (!visible.includes(current)) current = 'A';
    tabs.forEach(tab => {
      tab.hidden = visible.length < 2 || !visible.includes(tab.dataset.tab);
      tab.setAttribute('aria-selected', String(tab.dataset.tab === current));
    });
    editors.forEach(editor => { editor.pane.hidden = editor.label !== current; });
  }

  function syncCount() {
    presets.forEach(button => button.classList.toggle('is-on', Number(button.dataset.count) === Number(countInput.value)));
    dtm.hidden = Number(countInput.value) !== 90;
    editors.forEach(editor => editor.render());
  }

  presets.forEach(button => button.addEventListener('click', () => {
    if (button.disabled) return;
    countInput.value = button.dataset.count;
    syncCount();
  }));
  countInput.addEventListener('input', syncCount);
  form.addEventListener('change', event => {
    if (event.target.name === 'variants') showVariants();
  });
  tabs.forEach(tab => tab.addEventListener('click', () => {
    current = tab.dataset.tab;
    showVariants();
  }));
  form.addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.matches('input[name^=key_]')) event.preventDefault();
  });

  showVariants();
  syncCount();
}

/* ------------------------------------------------------------ review */

function initReview(form) {
  const rows = [...form.querySelectorAll('[data-q]')];
  const scoreBox = form.querySelector('[data-score]');
  const variantPick = form.querySelector('[data-variant-pick]');
  const max = Number(form.dataset.max);
  const dtm = form.dataset.scoring === 'dtm';
  let key = form.dataset.key;

  const weight = index => (!dtm ? 1 : index < 30 ? 1.1 : index < 60 ? 3.1 : 2.1);
  const format = value => String(Math.round(value * 10) / 10).replace('.', ',');

  function update() {
    if (variantPick) key = variantPick.querySelector('input:checked')?.dataset.key || '';
    const complete = key.length === rows.length && [...key].every(letter => OPTIONS.includes(letter));
    let points = 0;
    let unclear = 0;
    rows.forEach((row, index) => {
      const answer = row.querySelector('input:checked')?.value || (row.dataset.initial === '*' ? '*' : '?');
      const isUnclear = answer === '?';
      if (isUnclear) unclear += 1;
      row.classList.toggle('is-unclear', isUnclear);
      row.classList.toggle('is-right', complete && answer === key[index]);
      row.classList.toggle('is-wrong', complete && answer !== '?' && answer !== '-' && answer !== key[index]);
      for (const label of row.querySelectorAll('label')) {
        label.classList.toggle('is-key', complete && label.querySelector('input').value === key[index]);
      }
      if (complete && answer === key[index]) points += weight(index);
    });
    scoreBox.replaceChildren();
    if (!complete) {
      scoreBox.append(el('span', '', variantPick && !variantPick.querySelector('input:checked') ? 'Variantni tanlang' : 'Kalit kiritilmagan'));
    } else if (unclear) {
      scoreBox.append(el('span', '', `${unclear} ta noaniq javob qoldi`));
    } else {
      scoreBox.append(el('b', '', format(points)), el('span', '', `/ ${format(max / 10)} ball · ${Math.round(points * 1000 / max)}%`));
    }
  }

  form.addEventListener('pointerdown', event => {
    const input = event.target.closest('.aq label')?.querySelector('input');
    if (input) input.dataset.was = input.checked ? '1' : '';
  });
  form.addEventListener('click', event => {
    const input = event.target.closest('.aq label input');
    if (!input || input.dataset.was !== '1') return;
    input.dataset.was = '';
    input.closest('.aq').querySelector('.aq-blank').checked = true;
    update();
  });
  form.addEventListener('change', update);
  update();
}

/* ------------------------------------------------------------ start */

initConfirm();
initFlashes(document);
initPasswords(document);
document.querySelectorAll('[data-results]').forEach(initResults);
document.querySelectorAll('[data-scanner]').forEach(initScanner);
document.querySelectorAll('[data-test-form]').forEach(initTestForm);
document.querySelectorAll('[data-review]').forEach(initReview);
