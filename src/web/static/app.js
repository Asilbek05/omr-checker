const choices = 'ABCD';

function readKey(text) {
  const raw = text.trim().toUpperCase();
  if (!raw) return [];
  if (/^[A-D\s,;-]+$/.test(raw)) return [...raw.replace(/[\s,;]+/g, '')];
  const lines = raw.split(/\r?\n/).map(line => line.match(/^\s*Q?(\d{1,3})[\s.,;:)\-]+([A-D])\s*$/));
  return lines.every((row, i) => row && Number(row[1]) === i + 1) ? lines.map(row => row[2]) : null;
}

function mapCell(number, go) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = number;
  button.addEventListener('click', go);
  return button;
}

function setCell(cell, index, active, state) {
  cell.dataset.state = state;
  if (index === active) cell.setAttribute('aria-current', 'step');
  else cell.removeAttribute('aria-current');
  const note = state === 'done' ? ', javob kiritildi' : state === 'uncertain' ? ', aniqlashtirish kerak' : ', bo‘sh';
  cell.setAttribute('aria-label', `${index + 1}-savol${note}`);
}

function enableEditor(form) {
  const usesCustom = () => form.elements.question_count.value === 'custom';
  const count = () => usesCustom()
    ? Math.min(60, Math.max(5, Number(form.elements.custom_count.value) || 5))
    : Number(form.elements.question_count.value) || 30;
  const custom = form.querySelector('[data-custom-count]');
  const editors = new Map();
  const variantList = form.querySelector('[data-variant-list]');
  const add = form.querySelector('[data-add-variant]');
  const group = form.elements.group_id;
  const summary = form.querySelector('[data-editor-status]');
  const groupSize = () => Number(group?.selectedOptions[0]?.dataset.students || 0);

  function refresh() {
    if (custom) {
      custom.hidden = !usesCustom();
      form.elements.custom_count.disabled = !usesCustom();
      form.elements.custom_count.required = usesCustom();
    }
    for (const editor of editors.values()) editor.render();
    if (!add) return;
    const size = groupSize();
    add.disabled = Boolean(size && editors.size >= size);
    summary.textContent = `${editors.size} ta variant${size ? ` · ${size} ta blanka` : ''}`;
    for (const remove of form.querySelectorAll('[data-remove-variant]')) remove.hidden = editors.size === 1;
  }

  function bind(editor) {
    const text = editor.querySelector('textarea');
    const controls = editor.querySelector('[data-key-controls]');
    const map = editor.querySelector('[data-key-map]');
    const buttons = [...editor.querySelectorAll('[data-key-choice]')];
    const status = editor.querySelector('[data-key-status]');
    const current = editor.querySelector('[data-key-current]');
    const paste = editor.querySelector('details');
    let cells = [];
    let active = 0;
    controls.hidden = false;
    text.required = false;
    paste.open = Boolean(text.value && readKey(text.value) === null);

    function go(index) {
      active = Math.max(0, Math.min(count() - 1, index));
      render();
    }

    function render() {
      const total = count();
      active = Math.min(active, total - 1);
      const values = readKey(text.value);
      if (cells.length !== total) {
        cells = Array.from({length: total}, (_, i) => mapCell(i + 1, () => go(i)));
        map.replaceChildren(...cells);
      }
      current.textContent = `${active + 1}-savol`;
      const filled = (values || []).slice(0, total).filter(letter => choices.includes(letter)).length;
      status.textContent = values === null ? 'Kiritilgan matnni tekshiring' : values.length > total ? `Eng ko‘pi ${total} ta javob` : `${filled} / ${total} kiritildi`;
      for (const [i, cell] of cells.entries()) setCell(cell, i, active, choices.includes(values?.[i] || ' ') ? 'done' : 'empty');
      for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.keyChoice === values?.[active]));
    }

    function choose(letter) {
      const values = readKey(text.value);
      if (values === null || values.length > count()) {
        paste.open = true;
        text.focus();
        return;
      }
      while (values.length <= active) values.push('-');
      values[active] = letter;
      text.value = values.join('').replace(/-+$/, '');
      go(letter === '-' ? active : active + 1);
    }

    for (const button of buttons) button.addEventListener('click', () => choose(button.dataset.keyChoice));
    text.addEventListener('input', render);
    controls.addEventListener('keydown', event => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (/^[a-d]$/i.test(event.key)) choose(event.key.toUpperCase());
      else if (event.key === 'Backspace' || event.key === 'Delete') choose('-');
      else if (event.key === 'ArrowLeft') go(active - 1);
      else if (event.key === 'ArrowRight') go(active + 1);
      else return;
      event.preventDefault();
    });
    editors.set(editor, {render, text, paste, status});
  }

  for (const editor of form.querySelectorAll('[data-key-editor]')) bind(editor);
  if (add) {
    add.hidden = false;
    add.addEventListener('click', () => {
      const fragment = form.querySelector('[data-variant-template]').content.cloneNode(true);
      const label = fragment.querySelector('[name=variant_label]');
      const labels = new Set([...form.querySelectorAll('[name=variant_label]')].map(input => input.value.trim().toUpperCase()));
      let serial = 0;
      const code = index => index < 26 ? String.fromCharCode(65 + index) : `V${index + 1}`;
      while (labels.has(code(serial))) serial += 1;
      label.value = code(serial);
      bind(fragment.querySelector('[data-key-editor]'));
      variantList.append(fragment);
      refresh();
      label.focus();
    });
    variantList.addEventListener('click', event => {
      const remove = event.target.closest('[data-remove-variant]');
      if (!remove || editors.size < 2) return;
      const variant = remove.closest('[data-variant]');
      editors.delete(variant.querySelector('[data-key-editor]'));
      variant.remove();
      refresh();
      (add.disabled ? variantList.querySelector('[name=variant_label]') : add).focus();
    });
  }
  form.addEventListener('change', event => {
    if (['question_count', 'group_id', 'custom_count'].includes(event.target.name)) refresh();
  });
  form.addEventListener('submit', event => {
    if (groupSize() && editors.size > groupSize()) {
      event.preventDefault();
      summary.textContent = 'Variantlar o‘quvchilar sonidan ko‘p. Guruhni almashtiring yoki variantni olib tashlang.';
      group.focus();
      return;
    }
    for (const {text, paste, status} of editors.values()) {
      const values = readKey(text.value);
      if (values && values.length === count() && values.every(letter => choices.includes(letter))) continue;
      event.preventDefault();
      paste.open = true;
      status.textContent = `Kalitda ${count()} ta to‘liq A–D javobi bo‘lsin.`;
      text.focus();
      return;
    }
  });
  refresh();
}

function enableWizard(form) {
  const stages = [...form.querySelectorAll('[data-wizard-stage]')];
  const labels = [...form.querySelectorAll('[data-wizard-label]')];
  const next = form.querySelector('[data-wizard-next]');
  const back = form.querySelector('[data-wizard-back]');
  const save = form.querySelector('[data-wizard-save]');
  let step = 0;
  function show(value, scroll = false) {
    step = value;
    for (const [index, stage] of stages.entries()) {
      stage.hidden = index !== step;
      if (index === step) labels[index].setAttribute('aria-current', 'step');
      else labels[index].removeAttribute('aria-current');
    }
    next.hidden = step !== 0;
    back.hidden = save.hidden = step === 0;
    if (scroll) stages[step].scrollIntoView({block: 'start'});
  }
  function advance() {
    for (const input of stages[0].querySelectorAll('input,select')) {
      if (!input.reportValidity()) return;
    }
    show(1, true);
  }
  next.addEventListener('click', advance);
  back.addEventListener('click', () => show(0, true));
  form.addEventListener('invalid', event => {
    if (step && stages[0].contains(event.target)) show(0);
  }, true);
  form.addEventListener('keydown', event => {
    if (step === 0 && event.key === 'Enter' && event.target.matches('input:not([type=radio])')) {
      event.preventDefault();
      advance();
    }
  });
  show(Number(form.dataset.initialStep) === 1 ? 1 : 0);
}

function enableReview(review) {
  const form = review.querySelector('form');
  const blocks = [...form.querySelectorAll('[data-question]')];
  const previous = form.querySelector('[data-review-prev]');
  const next = form.querySelector('[data-review-next]');
  const status = form.querySelector('[data-review-status]');
  const mapPanel = review.querySelector('[data-review-map-panel]');
  const preview = review.querySelector('[data-review-preview]');
  const compact = window.matchMedia('(max-width: 820px)').matches;
  const selection = i => blocks[i].querySelector('input:checked')?.value;
  const pending = () => blocks.findIndex((_, i) => !selection(i));
  let active = Math.max(0, pending());
  const cells = blocks.map((_, i) => mapCell(i + 1, () => {
    go(i);
    if (compact) {
      mapPanel.open = false;
      blocks[i].querySelector('input').focus();
    }
  }));
  review.querySelector('[data-review-map]').replaceChildren(...cells);
  mapPanel.hidden = false;
  mapPanel.open = !compact;
  if (preview) preview.open = !compact;
  form.querySelector('[data-review-nav]').hidden = false;

  function go(index) {
    active = Math.max(0, Math.min(blocks.length - 1, index));
    for (const [i, block] of blocks.entries()) {
      block.hidden = i !== active;
      const answer = selection(i);
      setCell(cells[i], i, active, !answer ? 'uncertain' : answer === 'blank' ? 'empty' : 'done');
    }
    status.textContent = `${active + 1} / ${blocks.length}`;
    previous.disabled = active === 0;
    next.disabled = active === blocks.length - 1;
  }
  previous.addEventListener('click', () => go(active - 1));
  next.addEventListener('click', () => go(active + 1));
  form.addEventListener('submit', event => {
    const unresolved = pending();
    if (unresolved < 0) return;
    event.preventDefault();
    go(unresolved);
    blocks[unresolved].querySelector('input').focus();
  });
  form.addEventListener('change', () => go(active));
  review.addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches('input')) return;
    const key = event.key.toUpperCase();
    if (/^[A-D0]$/.test(key)) {
      const value = key === '0' ? 'blank' : key;
      blocks[active].querySelector(`input[value="${value}"]`).checked = true;
      go(active + 1);
    } else if (event.key === 'ArrowLeft') go(active - 1);
    else if (event.key === 'ArrowRight') go(active + 1);
    else return;
    event.preventDefault();
  });
  go(active);
}

function enableFilters(results) {
  const search = results.querySelector('[data-result-search]');
  const select = results.querySelector('[data-result-status]');
  const rows = [...results.querySelectorAll('[data-result-row]')];
  results.querySelector('[data-result-filters]').hidden = false;

  function apply() {
    const text = search.value.trim().toLocaleLowerCase('uz');
    let matches = 0;
    for (const row of rows) {
      const name = row.cells[0].textContent.toLocaleLowerCase('uz');
      row.hidden = !name.includes(text) || Boolean(select.value && row.dataset.resultRow !== select.value);
      if (!row.hidden) matches += 1;
    }
    results.querySelector('[data-result-empty]').hidden = matches > 0;
  }
  search.addEventListener('input', apply);
  select.addEventListener('change', apply);
  apply();
}

function enableUpload(form) {
  const inputs = [...form.querySelectorAll('input[type=file]')];
  const notes = form.querySelector('[data-scan-selection]');
  const alert = form.querySelector('[data-scan-error]');
  const submit = form.querySelector('button[type=submit]');
  const zone = form.closest('.scan-panel');
  const retry = Boolean(form.elements.retry_code);
  const instructions = notes.textContent;
  let files = [];
  let busy = false;
  submit.disabled = true;

  function showError(message) {
    alert.hidden = false;
    alert.querySelector('p').textContent = message;
  }

  function updateSelection(selection) {
    if (busy) return;
    alert.hidden = true;
    files = selection;
    if (selection.length > (retry ? 1 : 60)) {
      showError(retry ? 'Qayta skanerlash uchun bitta fayl tanlang.' : '60 tagacha fayl tanlang.');
      files = [];
    } else if (selection.reduce((size, file) => size + file.size, 0) >= 32 * 1024 * 1024) {
      showError('Yuklama 32 MB dan kichik bo‘lsin.');
      files = [];
    }
    notes.textContent = files.length === 1 ? files[0].name : files.length ? `${files.length} ta fayl tanlandi` : instructions;
    submit.disabled = !files.length;
  }

  async function upload() {
    if (busy || !files.length) return;
    const data = new FormData(form);
    data.delete('photo');
    data.delete('scan');
    for (const file of files) data.append('scan', file);
    alert.hidden = true;
    notes.textContent = `${files.length} ta fayl tekshirilmoqda…`;
    busy = true;
    form.setAttribute('aria-busy', 'true');
    for (const control of form.querySelectorAll('button, input[type=file]')) control.disabled = true;
    try {
      const response = await fetch(form.action, {method: 'POST', body: data});
      if (response.redirected) {
        window.location.assign(response.url);
        return;
      }
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const receipt = page.querySelector('[data-scan-receipt]');
      if (!response.ok || !receipt) throw new Error(page.querySelector('.standalone-card p')?.textContent || 'Yuklashda xato yuz berdi.');
      for (const selector of ['#exam-header', '#exam-workflow', '#exam-metrics', '[data-scan-area]', '[data-scan-receipt]', '#natijalar']) {
        document.querySelector(selector).replaceWith(page.querySelector(selector));
      }
      const newForm = document.querySelector('[data-scan-form]');
      if (retry && !newForm?.elements.retry_code) {
        const url = new URL(window.location.href);
        url.searchParams.delete('qayta');
        window.history.replaceState(null, '', url);
      }
      if (newForm) enableUpload(newForm);
      const results = document.querySelector('[data-results]');
      enableFilters(results);
      enableCopy(results);
      openScheduledDialogs(receipt);
    } catch (error) {
      showError(error instanceof TypeError ? 'Ulanish uzildi. Tekshirish tugmasini qayta bosing.' : error.message);
      notes.textContent = files.length === 1 ? files[0].name : `${files.length} ta fayl tanlandi`;
    } finally {
      busy = false;
      form.removeAttribute('aria-busy');
      for (const control of form.querySelectorAll('button, input[type=file]')) control.disabled = false;
    }
  }

  for (const input of inputs) input.addEventListener('change', () => {
    if (!input.files.length) return;
    for (const other of inputs) if (other !== input) other.value = '';
    updateSelection([...input.files]);
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    upload();
  });
  zone.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    zone.classList.add('dragging');
  });
  zone.addEventListener('dragleave', event => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove('dragging');
  });
  zone.addEventListener('drop', event => {
    if (!event.dataTransfer.files.length) return;
    event.preventDefault();
    zone.classList.remove('dragging');
    if (busy) return;
    for (const input of inputs) input.value = '';
    updateSelection([...event.dataTransfer.files]);
  });
  if (window.isSecureContext && navigator.mediaDevices?.getUserMedia) {
    enableCamera(zone, showError, files => {
      for (const input of inputs) input.value = '';
      updateSelection(files);
    });
  }
}

function enableCamera(zone, showError, selectPhoto) {
  const dialog = zone.querySelector('[data-camera-dialog]');
  const launch = zone.querySelector('[data-live-camera]');
  const camera = dialog.querySelector('video');
  const capture = dialog.querySelector('[data-camera-capture]');
  let stream;
  launch.hidden = false;
  const nativeCamera = zone.querySelector('[data-device-photo]');
  nativeCamera.hidden = true;
  launch.addEventListener('click', async () => {
    launch.disabled = true;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: {facingMode: {ideal: 'environment'}, width: {ideal: 1920}, height: {ideal: 1440}}, audio: false
      });
      camera.srcObject = stream;
      dialog.showModal();
      capture.disabled = !camera.videoWidth;
    } catch {
      stream?.getTracks().forEach(track => track.stop());
      launch.hidden = true;
      nativeCamera.hidden = false;
      showError('Jonli kamera ochilmadi. Telefon kamerasi yoki fayl tanlashdan foydalaning.');
    } finally {
      launch.disabled = false;
    }
  });
  camera.addEventListener('loadedmetadata', () => { capture.disabled = false; });
  dialog.querySelector('[data-camera-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    stream?.getTracks().forEach(track => track.stop());
    camera.srcObject = null;
    capture.disabled = true;
  });
  capture.addEventListener('click', () => {
    if (!camera.videoWidth) return;
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 2200 / Math.max(camera.videoWidth, camera.videoHeight));
    canvas.width = Math.round(camera.videoWidth * scale);
    canvas.height = Math.round(camera.videoHeight * scale);
    canvas.getContext('2d').drawImage(camera, 0, 0, canvas.width, canvas.height);
    dialog.close();
    canvas.toBlob(blob => {
      if (blob) selectPhoto([new File([blob], 'kamera.jpg', {type: 'image/jpeg'})]);
      else showError('Surat olinmadi. Qayta urinib ko‘ring.');
    }, 'image/jpeg', .92);
  });
}

function openScheduledDialogs(root) {
  for (const dialog of root.querySelectorAll('[data-auto-dialog]')) {
    if (typeof dialog.showModal !== 'function') continue;
    dialog.removeAttribute('open');
    dialog.showModal();
  }
}

function enableDialogs() {
  document.addEventListener('click', event => {
    const launch = event.target.closest('[data-dialog-open]');
    if (launch && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      const dialog = document.getElementById(launch.dataset.dialogOpen);
      if (typeof dialog?.showModal !== 'function') return;
      event.preventDefault();
      if (!dialog.open) dialog.showModal();
    }
    const close = event.target.closest('[data-dialog-close]');
    const dialog = close?.closest('dialog');
    if (typeof dialog?.close === 'function') {
      if (close.getAttribute('href')?.startsWith('/') && dialog.matches(':modal')) event.preventDefault();
      dialog.close();
    }
    event.target.closest('[data-alert-close]')?.closest('[data-alert]').remove();
  });

  const dialog = document.querySelector('[data-confirm-dialog]');
  if (typeof dialog?.showModal !== 'function') return;
  let pendingForm;
  let confirmedForm;
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!form.matches('[data-confirm]') || form === confirmedForm) return;
    event.preventDefault();
    pendingForm = form;
    const label = (event.submitter || form.querySelector('[type=submit]')).textContent.trim();
    dialog.querySelector('[data-confirm-title]').textContent = label;
    dialog.querySelector('[data-confirm-message]').textContent = form.dataset.confirm;
    dialog.querySelector('[data-confirm-submit]').textContent = label;
    dialog.returnValue = '';
    dialog.showModal();
  });
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'confirm' && pendingForm?.isConnected) {
      confirmedForm = pendingForm;
      confirmedForm.requestSubmit();
      confirmedForm = null;
    }
    pendingForm = null;
  });
}

function enableCopy(root) {
  if (!navigator.clipboard) return;
  for (const link of root.querySelectorAll('[data-copy]')) {
    link.addEventListener('click', async event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      try {
        await navigator.clipboard.writeText(link.href);
        link.querySelector('span').textContent = 'Nusxalandi';
      } catch {
        window.location.assign(link.href);
      }
    });
  }
}

function init(root) {
  for (const close of root.querySelectorAll('[data-alert-close]')) close.hidden = false;
  for (const form of root.querySelectorAll('[data-key-form]')) enableEditor(form);
  for (const form of root.querySelectorAll('[data-wizard]')) enableWizard(form);
  for (const review of root.querySelectorAll('[data-review]')) enableReview(review);
  for (const results of root.querySelectorAll('[data-results]')) enableFilters(results);
  for (const form of root.querySelectorAll('[data-scan-form]')) enableUpload(form);
  for (const roster of root.querySelectorAll('[data-roster]')) {
    const textarea = roster.querySelector('textarea');
    const count = roster.querySelector('[data-roster-count]');
    const sync = () => { count.textContent = `${textarea.value.split(/\r?\n/).filter(line => line.trim()).length} ta ism`; };
    textarea.addEventListener('input', sync);
    sync();
  }
  for (const catalog of root.querySelectorAll('[data-catalog]')) {
    const search = catalog.querySelector('[data-catalog-search]');
    const rows = [...catalog.querySelectorAll('[data-catalog-row]')];
    search.addEventListener('input', () => {
      const key = search.value.trim().toLocaleLowerCase('uz');
      for (const row of rows) row.hidden = !row.querySelector('.row-copy').textContent.toLocaleLowerCase('uz').includes(key);
      catalog.querySelector('[data-catalog-empty]').hidden = !key || rows.some(row => !row.hidden);
    });
  }
  for (const field of root.querySelectorAll('[data-password-field]')) {
    const input = field.querySelector('input');
    const button = field.querySelector('[data-password-visibility]');
    button.hidden = false;
    button.addEventListener('click', () => {
      const visible = input.type === 'password';
      input.type = visible ? 'text' : 'password';
      button.textContent = visible ? 'Yashirish' : 'Ko‘rsatish';
      button.setAttribute('aria-pressed', String(visible));
    });
  }
  enableCopy(root);
  openScheduledDialogs(root);
  const anchor = window.location.hash;
  if (anchor === '#savollar' || anchor === '#taqsimot') {
    const details = root.querySelector(anchor);
    if (details) details.open = true;
  }
}

enableDialogs();
init(document);
