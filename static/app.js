// ===== STATE =====
let folderCount = 2;
let folders = ['', '', '', ''];
let videoCounts = [0, 0, 0, 0];
let videoLists = [[], [], [], []];
let folderModes = ['random', 'random', 'random', 'random']; // per-folder mode: 'random' or 'sequential'
let mergerMode = 'multi';
let currentJobId = null;
let progressInterval = null;
const SETUP_STORAGE_KEY = 'video-merger-pro-setup-v2';

const FOLDER_COLORS = ['#7c3aed', '#06b6d4', '#10b981', '#f59e0b'];
const FOLDER_EMOJIS = ['📁', '📂', '🗂️', '📋'];

// ===== INIT =====
document.addEventListener('DOMContentLoaded', () => {
  loadSetup();
  checkFFmpeg();
  bindSetupPersistence();
  updateMergerModeUI();
  onFadeToggle();
  renderFolders();
  fetchOutputPath();
});

function getSetupSnapshot() {
  const outputNameInput = document.getElementById('output-name');
  return {
    mergerMode,
    folderCount,
    folders,
    folderModes,
    numOutputs: document.getElementById('num-outputs')?.value || '1',
    outputName: mergerMode === 'single'
      ? (outputNameInput?.value || 'merged_video')
      : (outputNameInput?.dataset.singleValue || 'merged_video'),
    outputFolderPath: document.getElementById('output-folder-path')?.value || '',
    useThumbnail: !!document.getElementById('use-thumbnail')?.checked,
    useFade: !!document.getElementById('use-fade')?.checked,
    fadeType: document.getElementById('fade-type')?.value || 'fade',
    fadeDuration: document.getElementById('fade-duration')?.value || '1.0'
  };
}

function saveSetup() {
  try {
    localStorage.setItem(SETUP_STORAGE_KEY, JSON.stringify(getSetupSnapshot()));
  } catch {}
}

function loadSetup() {
  try {
    const raw = localStorage.getItem(SETUP_STORAGE_KEY);
    if (!raw) return;
    const setup = JSON.parse(raw);

    mergerMode = setup.mergerMode === 'single' ? 'single' : 'multi';
    folderCount = [2, 3, 4].includes(parseInt(setup.folderCount)) ? parseInt(setup.folderCount) : 2;
    folders = Array.isArray(setup.folders) ? setup.folders.slice(0, 4).concat(['', '', '', '']).slice(0, 4) : folders;
    folderModes = Array.isArray(setup.folderModes) ? setup.folderModes.slice(0, 4).concat(['random', 'random', 'random', 'random']).slice(0, 4) : folderModes;

    const numOutputs = document.getElementById('num-outputs');
    if (numOutputs && setup.numOutputs) numOutputs.value = setup.numOutputs;

    const outputName = document.getElementById('output-name');
    if (outputName && setup.outputName) {
      outputName.dataset.singleValue = setup.outputName;
      outputName.value = setup.outputName;
    }

    const outputFolderPath = document.getElementById('output-folder-path');
    if (outputFolderPath && setup.outputFolderPath) outputFolderPath.value = setup.outputFolderPath;

    const useThumbnail = document.getElementById('use-thumbnail');
    if (useThumbnail && typeof setup.useThumbnail === 'boolean') useThumbnail.checked = setup.useThumbnail;

    const useFade = document.getElementById('use-fade');
    if (useFade && typeof setup.useFade === 'boolean') useFade.checked = setup.useFade;

    const fadeType = document.getElementById('fade-type');
    if (fadeType && setup.fadeType) fadeType.value = setup.fadeType;

    const fadeDuration = document.getElementById('fade-duration');
    if (fadeDuration && setup.fadeDuration) fadeDuration.value = setup.fadeDuration;

    document.querySelectorAll('.count-btn').forEach(btn => {
      btn.classList.toggle('active', parseInt(btn.dataset.count) === folderCount);
    });
  } catch {}
}

function bindSetupPersistence() {
  ['num-outputs', 'output-name', 'output-folder-path', 'use-thumbnail', 'use-fade', 'fade-type', 'fade-duration'].forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('input', saveSetup);
    el.addEventListener('change', saveSetup);
  });
}

function setMergerMode(mode) {
  const outputInput = document.getElementById('output-name');
  if (outputInput && mergerMode === 'single') {
    outputInput.dataset.singleValue = outputInput.value.trim() || 'merged_video';
  }
  mergerMode = mode === 'single' ? 'single' : 'multi';
  videoCounts = [0, 0, 0, 0];
  videoLists = [[], [], [], []];
  updateMergerModeUI();
  renderFolders();
  saveSetup();
}

function updateMergerModeUI() {
  document.querySelectorAll('.mode-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.mode === mergerMode);
  });

  const outputInput = document.getElementById('output-name');
  if (outputInput) {
    outputInput.disabled = mergerMode === 'multi';
    outputInput.value = mergerMode === 'multi' ? 'Tự động theo tên thư mục con' : (outputInput.dataset.singleValue || 'merged_video');
    if (mergerMode === 'single') outputInput.dataset.singleValue = outputInput.value;
  }

  const folderTitle = document.getElementById('folder-section-title');
  if (folderTitle) folderTitle.textContent = mergerMode === 'multi' ? 'Chọn thư mục cha' : 'Chọn thư mục video';
}

async function checkFFmpeg() {
  const badge = document.getElementById('ffmpeg-badge');
  const status = document.getElementById('ffmpeg-status');
  try {
    const res = await fetch('/api/check-ffmpeg');
    const data = await res.json();
    if (data.available) {
      badge.className = 'badge badge-ok';
      status.textContent = data.encoder_label ? 'FFmpeg ✓ ' + data.encoder_label : 'FFmpeg ✓';
    } else {
      badge.className = 'badge badge-err';
      status.textContent = 'FFmpeg chưa cài!';
    }
  } catch (e) {
    badge.className = 'badge badge-err';
    status.textContent = 'Lỗi kết nối';
  }
}

async function fetchOutputPath() {
  try {
    const res = await fetch('/api/output-path');
    const data = await res.json();
    const label = document.getElementById('output-path-info');
    if (label) label.textContent = '📂 ' + data.path;
    const inp = document.getElementById('output-folder-path');
    if (inp && !inp.value) inp.value = data.path;
    if (inp && inp.value && inp.value !== data.path) await setOutputFolderFromInput(true);
  } catch {}
}

async function browseOutputFolder() {
  try {
    const res = await fetch('/api/browse-output-folder', { method: 'POST' });
    const data = await res.json();
    if (data.success) {
      document.getElementById('output-folder-path').value = data.path;
      saveSetup();
      showOutputStatus('✔ Đã chọn: ' + data.path, 'ok');
      const label = document.getElementById('output-path-info');
      if (label) label.textContent = '📂 ' + data.path;
    }
  } catch (e) {
    showOutputStatus('❌ Lỗi: ' + e.message, 'err');
  }
}

async function setOutputFolderFromInput(silent = false) {
  const inp = document.getElementById('output-folder-path');
  const path = inp ? inp.value.trim() : '';
  if (!path) return;
  try {
    const res = await fetch('/api/set-output-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path })
    });
    const data = await res.json();
    if (data.success) {
      saveSetup();
      if (!silent) showOutputStatus('✔ Đã đặt: ' + data.path, 'ok');
      const label = document.getElementById('output-path-info');
      if (label) label.textContent = '📂 ' + data.path;
    } else {
      if (!silent) showOutputStatus('❌ ' + (data.error || 'Lỗi không xác định'), 'err');
    }
  } catch (e) {
    if (!silent) showOutputStatus('❌ Lỗi: ' + e.message, 'err');
  }
}

function showOutputStatus(msg, type) {
  const el = document.getElementById('output-folder-status');
  if (!el) return;
  el.textContent = msg;
  el.className = 'output-folder-status ' + (type || '');
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.textContent = ''; el.className = 'output-folder-status'; }, 4000);
}


// ===== FOLDER COUNT =====
function setFolderCount(n) {
  folderCount = n;
  document.querySelectorAll('.count-btn').forEach(btn => {
    btn.classList.toggle('active', parseInt(btn.dataset.count) === n);
  });
  renderFolders();
  saveSetup();
}

// ===== FOLDER MODE =====
function setFolderMode(index, mode) {
  folderModes[index] = mode;
  // Update button styles
  const btns = document.querySelectorAll(`#folder-mode-${index} .folder-mode-btn`);
  btns.forEach(btn => {
    btn.classList.remove('active-random', 'active-sequential');
    if (btn.dataset.mode === mode) {
      btn.classList.add(mode === 'random' ? 'active-random' : 'active-sequential');
    }
  });
  // Update auto output info
  updateAutoOutputInfo();
  saveSetup();
}

function hasSequentialFolder() {
  for (let i = 0; i < folderCount; i++) {
    if (folderModes[i] === 'sequential' && videoCounts[i] > 0) return true;
  }
  return false;
}

function getAutoOutputCount() {
  if (mergerMode === 'multi') return 0;
  // If any folder is sequential, output count = min of all sequential folders' video counts
  let minCount = Infinity;
  let hasSeq = false;
  for (let i = 0; i < folderCount; i++) {
    if (folderModes[i] === 'sequential' && videoCounts[i] > 0) {
      hasSeq = true;
      if (videoCounts[i] < minCount) minCount = videoCounts[i];
    }
  }
  if (!hasSeq) return 0;
  return minCount;
}

function updateAutoOutputInfo() {
  const infoEl = document.getElementById('auto-output-info');
  if (!infoEl) return;
  const autoCount = getAutoOutputCount();
  if (autoCount > 0) {
    infoEl.classList.remove('hidden');
    infoEl.innerHTML = '<span class="auto-icon">📋</span> Tự động tạo <strong>' + autoCount + '</strong> video (dựa trên thư mục "Ghép tất cả" có ít video nhất)';
    // Disable manual output count
    const numInput = document.getElementById('num-outputs');
    if (numInput) {
      numInput.value = autoCount;
      numInput.disabled = true;
      numInput.style.opacity = '0.5';
    }
  } else {
    infoEl.classList.add('hidden');
    // Enable manual output count
    const numInput = document.getElementById('num-outputs');
    if (numInput) {
      numInput.disabled = false;
      numInput.style.opacity = '1';
    }
  }
}

// ===== RENDER FOLDERS =====
function renderFolders() {
  const container = document.getElementById('folders-container');
  container.innerHTML = '';

  for (let i = 0; i < folderCount; i++) {
    const item = document.createElement('div');
    item.className = 'folder-item' + (folders[i] ? ' has-path' : '');
    item.id = 'folder-item-' + i;

    const countBadgeClass = videoCounts[i] > 0 ? 'folder-count-badge has-videos' : 'folder-count-badge';
    const countText = videoCounts[i] > 0
      ? videoCounts[i] + (mergerMode === 'multi' ? ' thư mục con' : ' video')
      : 'Chưa chọn';

    const mode = folderModes[i];
    const randomActiveClass = mode === 'random' ? 'active-random' : '';
    const sequentialActiveClass = mode === 'sequential' ? 'active-sequential' : '';

    item.innerHTML = `
      <div class="folder-header">
        <div class="folder-label">
          <div class="folder-num" style="background: linear-gradient(135deg, ${FOLDER_COLORS[i]}, ${FOLDER_COLORS[(i+1)%4]})">${i+1}</div>
          ${mergerMode === 'multi' ? 'Thư mục cha' : 'Thư mục'} ${i + 1}
        </div>
        <span class="${countBadgeClass}" id="count-badge-${i}">${countText}</span>
      </div>
      <div class="folder-path-row">
        <input
          type="text"
          class="folder-path"
          id="folder-path-${i}"
          placeholder="${mergerMode === 'multi' ? 'Chưa chọn thư mục cha...' : 'Chưa chọn thư mục video...'}"
          value="${folders[i]}"
          oninput="onPathInput(${i}, this.value)"
          onblur="loadVideosFromPath(${i})"
        />
        <button class="browse-btn" onclick="browseFolder(${i})">Chọn</button>
      </div>
      <div class="folder-mode-row" id="folder-mode-${i}">
        <span class="folder-mode-label">Chế độ:</span>
        <div class="folder-mode-toggle">
          <button class="folder-mode-btn ${randomActiveClass}" data-mode="random" onclick="setFolderMode(${i}, 'random')">Ngẫu nhiên</button>
          <button class="folder-mode-btn ${sequentialActiveClass}" data-mode="sequential" onclick="setFolderMode(${i}, 'sequential')">Theo thứ tự</button>
        </div>
      </div>
      <div class="folder-preview" id="folder-preview-${i}">
        <div class="folder-preview-list" id="preview-list-${i}"></div>
      </div>
    `;
    container.appendChild(item);

    // Restore preview if already loaded
    if (videoLists[i].length > 0) {
      setTimeout(() => showPreview(i, videoLists[i]), 0);
    }
  }

  // Add auto output info element
  const autoInfo = document.createElement('div');
  autoInfo.id = 'auto-output-info';
  autoInfo.className = 'auto-output-info hidden';
  container.appendChild(autoInfo);

  // Update auto output info
  updateAutoOutputInfo();
}

function onPathInput(index, value) {
  folders[index] = value;
  saveSetup();
}

async function loadVideosFromPath(index) {
  const path = folders[index];
  if (!path) return;
  try {
    const endpoint = mergerMode === 'multi' ? '/api/get-subfolders' : '/api/get-videos';
    const res = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder: path })
    });
    const data = await res.json();
    videoCounts[index] = data.count;
    videoLists[index] = mergerMode === 'multi'
      ? (data.subfolders || []).map(name => ({ name }))
      : (data.videos || []);
    updateBadge(index, data.count);
    showPreview(index, videoLists[index]);

    const item = document.getElementById('folder-item-' + index);
    if (item) item.classList.toggle('has-path', path.length > 0);

    // Update auto output info when video count changes
    updateAutoOutputInfo();
  } catch (e) {}
}

async function browseFolder(index) {
  try {
    const res = await fetch('/api/browse-folder', { method: 'POST' });
    const data = await res.json();
    if (data.success && data.path) {
      folders[index] = data.path;
      saveSetup();
      const input = document.getElementById('folder-path-' + index);
      if (input) input.value = data.path;
      await loadVideosFromPath(index);
    }
  } catch (e) {
    alert('Lỗi khi mở hộp thoại chọn thư mục: ' + e.message);
  }
}

function updateBadge(index, count) {
  const badge = document.getElementById('count-badge-' + index);
  if (!badge) return;
  if (mergerMode === 'multi') {
    badge.textContent = count > 0 ? count + ' thư mục con' : 'Không có thư mục con';
  } else {
    badge.textContent = count > 0 ? count + ' video' : 'Không có video';
  }
  badge.className = count > 0 ? 'folder-count-badge has-videos' : 'folder-count-badge';
}

function showPreview(index, videos) {
  const preview = document.getElementById('folder-preview-' + index);
  const list = document.getElementById('preview-list-' + index);
  if (!preview || !list) return;

  if (videos.length === 0) {
    preview.classList.remove('visible');
    return;
  }

  const shown = videos.slice(0, 6);
  list.innerHTML = shown.map(v =>
    '<span class="folder-preview-item" title="' + v.name + '">' + v.name + '</span>'
  ).join('') + (videos.length > 6 ? '<span class="folder-preview-item">+' + (videos.length - 6) + ' nữa...</span>' : '');
  preview.classList.add('visible');
}

// ===== ADJUST OUTPUT =====
function adjustOutput(delta) {
  const input = document.getElementById('num-outputs');
  let val = parseInt(input.value) + delta;
  if (val < 1) val = 1;
  if (val > 999) val = 999;
  input.value = val;
  saveSetup();
}

// ===== FADE CONTROLS =====
function onFadeToggle() {
  const useFade = document.getElementById('use-fade').checked;
  const fadeSettings = document.getElementById('fade-settings');
  const thumbnailCheckbox = document.getElementById('use-thumbnail');

  if (useFade) {
    fadeSettings.classList.remove('hidden');
    // Disable thumbnail when fade is on (they don't work together)
    if (thumbnailCheckbox) {
      thumbnailCheckbox.checked = false;
      thumbnailCheckbox.disabled = true;
      thumbnailCheckbox.parentElement.style.opacity = '0.4';
    }
  } else {
    fadeSettings.classList.add('hidden');
    // Re-enable thumbnail
    if (thumbnailCheckbox) {
      thumbnailCheckbox.disabled = false;
      thumbnailCheckbox.parentElement.style.opacity = '1';
    }
  }
  saveSetup();
}

function adjustFadeDuration(delta) {
  const input = document.getElementById('fade-duration');
  let val = parseFloat(input.value) + delta;
  if (val < 0.5) val = 0.5;
  if (val > 5.0) val = 5.0;
  input.value = val.toFixed(1);
  saveSetup();
}

// ===== MERGE =====
async function startMerge() {
  saveSetup();
  // Validate
  const validFolders = [];
  for (let i = 0; i < folderCount; i++) {
    const p = folders[i];
    if (!p) {
      showToast('❌ Hãy chọn ' + (mergerMode === 'multi' ? 'thư mục cha ' : 'thư mục ') + (i + 1) + '!');
      return;
    }
    if (videoCounts[i] === 0) {
      await loadVideosFromPath(i);
      if (videoCounts[i] === 0) {
        showToast('❌ ' + (mergerMode === 'multi'
          ? 'Thư mục cha ' + (i + 1) + ' không có thư mục con!'
          : 'Thư mục ' + (i + 1) + ' không có video!'));
        return;
      }
    }
    validFolders.push(p);
  }

  // Determine number of outputs
  const autoCount = getAutoOutputCount();
  let numOutputs;
  if (autoCount > 0) {
    numOutputs = autoCount;
  } else {
    numOutputs = parseInt(document.getElementById('num-outputs').value) || 1;
  }

  const outputName = document.getElementById('output-name').value.trim() || 'merged_video';
  const useThumbnail = document.getElementById('use-thumbnail').checked;
  const useFade = document.getElementById('use-fade').checked;
  const fadeType = document.getElementById('fade-type').value;
  const fadeDuration = parseFloat(document.getElementById('fade-duration').value) || 1.0;
  const jobId = 'job_' + Date.now();

  // Build folder modes array (only for active folders)
  const activeFolderModes = [];
  for (let i = 0; i < folderCount; i++) {
    activeFolderModes.push(folderModes[i]);
  }

  // UI
  const btn = document.getElementById('merge-btn');
  btn.disabled = true;
  btn.classList.add('running');
  btn.querySelector('.merge-btn-icon').textContent = '⚙️';
  btn.querySelector('.merge-btn-text').textContent = 'Đang xử lý...';
  setStopButton(true, false);

  showSection('progress-section', true);
  showSection('results-section', false);
  setProgress(0, 'Đang gửi yêu cầu...');

  try {
    const res = await fetch('/api/merge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        folders: validFolders,
        output_name: outputName,
        job_id: jobId,
        num_outputs: numOutputs,
        use_thumbnail: useThumbnail,
        folder_modes: activeFolderModes,
        merger_mode: mergerMode,
        use_fade: useFade,
        fade_type: fadeType,
        fade_duration: fadeDuration
      })
    });
    const data = await res.json();

    if (!data.success) {
      showToast('❌ ' + data.error);
      resetMergeBtn();
      setStopButton(false, false);
      return;
    }

    currentJobId = jobId;
    startPolling(jobId);

  } catch (e) {
    showToast('❌ Lỗi kết nối server: ' + e.message);
    resetMergeBtn();
    setStopButton(false, false);
  }
}

async function stopMerge() {
  if (!currentJobId) return;
  setStopButton(true, true);
  setProgress(parseInt(document.getElementById('progress-pct').textContent) || 0, 'Đang dừng...');
  try {
    const res = await fetch('/api/stop/' + currentJobId, { method: 'POST' });
    const data = await res.json();
    if (!data.success) {
      showToast('❌ ' + (data.error || 'Không dừng được job'));
      setStopButton(true, false);
    }
  } catch (e) {
    showToast('❌ Lỗi khi dừng: ' + e.message);
    setStopButton(true, false);
  }
}

function setStopButton(visible, stopping) {
  const btn = document.getElementById('stop-btn');
  if (!btn) return;
  btn.classList.toggle('hidden', !visible);
  btn.disabled = !!stopping;
  btn.textContent = stopping ? 'Đang dừng...' : 'Stop';
}

function startPolling(jobId) {
  clearInterval(progressInterval);
  progressInterval = setInterval(async () => {
    try {
      const res = await fetch('/api/progress/' + jobId);
      const data = await res.json();

      setProgress(data.progress || 0, data.message || '');

      if (data.status === 'done' || data.status === 'cancelled') {
        clearInterval(progressInterval);
        progressInterval = null;
        setProgress(100, data.message);
        showResults(data.outputs || [], data.errors || []);
        resetMergeBtn();
        setStopButton(false, false);
        if (data.status === 'cancelled') showToast('Đã dừng ghép video');
      }
    } catch (e) {}
  }, 600);
}

function setProgress(pct, msg) {
  document.getElementById('progress-fill').style.width = pct + '%';
  document.getElementById('progress-pct').textContent = pct + '%';
  document.getElementById('progress-message').textContent = msg;
}

function showResults(outputs, errors) {
  showSection('results-section', true);
  fetchOutputPath();

  const list = document.getElementById('results-list');
  list.innerHTML = '';

  outputs.forEach((out, i) => {
    const item = document.createElement('div');
    item.className = 'result-item';
    item.style.animationDelay = (i * 0.1) + 's';

    const sources = (out.selected || []).map((s, si) =>
      '<span class="result-src-item" title="' + s + '">' + s + '</span>' +
      (si < out.selected.length - 1 ? '<span class="result-arrow">+</span>' : '')
    ).join('');

    item.innerHTML = `
      <div class="result-icon">🎬</div>
      <div class="result-info">
        <div class="result-filename">${out.name}</div>
        <div class="result-sources">${sources}</div>
      </div>
    `;
    list.appendChild(item);
  });

  const errList = document.getElementById('errors-list');
  if (errors.length > 0) {
    errList.classList.remove('hidden');
    errList.innerHTML = errors.map(e =>
      '<div class="error-item">⚠️ ' + e + '</div>'
    ).join('');
  } else {
    errList.classList.add('hidden');
  }
}

function resetMergeBtn() {
  const btn = document.getElementById('merge-btn');
  btn.disabled = false;
  btn.classList.remove('running');
  btn.querySelector('.merge-btn-icon').textContent = '⚡';
  btn.querySelector('.merge-btn-text').textContent = 'Bắt đầu Ghép Video';
  currentJobId = null;
}

async function openOutput() {
  await fetch('/api/open-output');
}

function showSection(id, visible) {
  document.getElementById(id).classList.toggle('hidden', !visible);
}

// ===== TOAST =====
function showToast(msg) {
  const existing = document.getElementById('toast');
  if (existing) existing.remove();

  const toast = document.createElement('div');
  toast.id = 'toast';
  toast.style.cssText = `
    position: fixed; bottom: 32px; left: 50%; transform: translateX(-50%);
    background: rgba(15,15,25,0.95); border: 1px solid rgba(239,68,68,0.4);
    border-radius: 12px; padding: 14px 24px;
    color: #f87171; font-family: Inter,sans-serif; font-size: 0.9rem; font-weight: 600;
    box-shadow: 0 8px 32px rgba(0,0,0,0.4); z-index: 9999;
    backdrop-filter: blur(20px);
    animation: slideUp 0.3s ease;
  `;
  toast.textContent = msg;

  const style = document.createElement('style');
  style.textContent = '@keyframes slideUp { from { opacity:0; transform: translateX(-50%) translateY(20px); } to { opacity:1; transform: translateX(-50%) translateY(0); } }';
  document.head.appendChild(style);

  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 4000);
}
