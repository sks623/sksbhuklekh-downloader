const $ = id => document.getElementById(id);
let villages = [], selected = new Set(), current = null, editing = true, viewingHistory = false;
let runBusy = false, exportBusy = false, villageStates = {}, output = null, outputKey = '', completionKey = '', lastVillageUpdate = 0;
const seenLogs = new Set();
const finishedActions = new Set();
let finishTimer = null;
let startupBlocked = false, startupError = '', startupProbe = false, bootstrapError = '';
const key = v => [v.district_code, v.tahasil_code, v.village_code].join('/');
const ist = s => s ? new Intl.DateTimeFormat('en-IN', {timeZone:'Asia/Kolkata', dateStyle:'short', timeStyle:'medium'}).format(new Date(s)) : '';
const mode = () => document.querySelector('input[name="outputMode"]:checked').value;
function setMode(value) { document.querySelector(`input[name="outputMode"][value="${value === 'per_village' ? value : 'combined'}"]`).checked = true; }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw Error(data.detail || 'Request failed');
  return data;
}
function message(text = '', kind = 'error') { $('message').textContent = text; $('message').dataset.kind = kind; $('message').hidden = !text; }
async function action(fn) { try { if (!startupBlocked) message(); await fn(); } catch (error) { message(error.message); } }
function startupState(error = '') {
  startupError = error; startupBlocked = !!error;
  $('startupRecovery').hidden = !startupBlocked;
  if (startupBlocked) {
    message(error); $('startLabel').textContent = 'Application unavailable';
    $('startSpinner').hidden = true; $('startIcon').hidden = false;
  }
  lockControls();
}
async function checkStartup() {
  if (startupProbe) return;
  startupProbe = true;
  try {
    const state = await api('/api/ui/startup'); bootstrapError = '';
    const wasBlocked = startupBlocked;
    startupState(state.ready ? '' : state.error);
    $('startupFolder').textContent = 'Data folder: '+state.data_folder;
    $('openRunning').hidden = true;
    if (!state.ready) {
      const owner = await api('/api/ui/startup/owner');
      if (owner.url) {$('openRunning').href = owner.url; $('openRunning').hidden = false;}
    } else if (wasBlocked) {
      message('Saved data is connected. Your earlier sessions are available.','success');
      $('startLabel').textContent = 'Start scraping';
      await sessionList(); onProgress(await api('/api/progress'));
    }
    return state.ready;
  } catch (error) {
    bootstrapError = 'This dashboard cannot connect to the updated application. Close the earlier Bhulekh window and restart this installation. '+error.message;
    startupState(bootstrapError); return false;
  } finally {startupProbe = false;}
}
$('retryStartup').onclick = () => action(async () => {
  $('retryStartup').disabled = true; $('retryStartup').textContent = 'Connecting…';
  try {await api('/api/ui/startup/retry', {}); await checkStartup();}
  finally {$('retryStartup').disabled = false; $('retryStartup').textContent = 'Retry connection';}
});
function options(id, rows, label) {
  $(id).replaceChildren(new Option(label, ''));
  for (const row of rows) $(id).add(new Option(`${row.name}${row.english_name ? ' (' + row.english_name + ')' : ''} · ${row.code}`, row.code));
}
function highlight(parent, text, query) {
  const index = query ? text.toLocaleLowerCase().indexOf(query) : -1;
  if (index < 0) { parent.append(document.createTextNode(text)); return; }
  parent.append(document.createTextNode(text.slice(0,index)));
  const mark = document.createElement('mark'); mark.textContent = text.slice(index,index+query.length); parent.append(mark, document.createTextNode(text.slice(index+query.length)));
}
function semantic(status) {
  if (['completed','success','done'].includes(status)) return 'success';
  if (status === 'completed_with_unresolved') return 'partial';
  if (['fetching','launching','scraping','saving','running','health_check','retrying'].includes(status)) return 'running';
  if (['failed','unresolved','error'].includes(status)) return 'error';
  return 'idle';
}
function updateVillageRow(row) {
  const summary = villageStates[row.dataset.key], checkbox = row.querySelector('input'), status = row.querySelector('.vstatus');
  let state = checkbox.checked ? 'selected' : 'idle', text = '';
  if (summary) {
    if (summary.workers?.length) {state = 'running'; text = 'Worker ' + summary.workers.join(', ');}
    else if (summary.status === 'unresolved' || summary.unresolved) {state = 'error'; text = 'Unresolved';}
    else if (summary.status === 'discovered' && summary.count !== null && summary.done === summary.count) {state = 'success'; text = 'Completed';}
    else {text = summary.status === 'discovering' ? 'Discovering' : 'Queued';}
  }
  row.dataset.state = state; status.dataset.state = state; status.replaceChildren();
  if (state === 'running') {const dot = document.createElement('span'); dot.className = 'activity-dot'; status.append(dot);}
  status.append(document.createTextNode(state === 'success' ? '✓ ' + text : text));
}
function renderVillages(animate = false) {
  const query = $('search').value.trim().toLocaleLowerCase(), fragment = document.createDocumentFragment();
  const filtered = villages.filter(v => !query || `${v.village_name} ${v.village_name_en || ''} ${v.village_code}`.toLocaleLowerCase().includes(query));
  for (const village of filtered) {
    const row = document.createElement('label'); row.className = 'vrow'; row.dataset.key = key(village);
    const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = selected.has(key(village)); checkbox.disabled = runBusy;
    checkbox.onchange = () => {checkbox.checked ? selected.add(key(village)) : selected.delete(key(village)); updateVillageRow(row); selectionCount();};
    const name = document.createElement('span'); name.className = 'vname'; highlight(name, village.village_name, query);
    if (village.village_name_en) {const english = document.createElement('span'); english.className = 'english-name'; highlight(english, ' ('+village.village_name_en+')', query); name.append(english);}
    const status = document.createElement('span'); status.className = 'vstatus';
    const code = document.createElement('span'); code.className = 'vcode'; highlight(code, village.village_code, query);
    row.append(checkbox, name, status, code); updateVillageRow(row); fragment.append(row);
  }
  if (villages.length && !filtered.length) {const empty = document.createElement('p'); empty.className = 'search-empty'; empty.textContent = 'No villages found'; fragment.append(empty);}
  $('villages').replaceChildren(fragment);
  if (animate) {$('villages').classList.remove('result-enter'); requestAnimationFrame(() => $('villages').classList.add('result-enter'));}
  $('count').textContent = villages.length ? `${filtered.length} of ${villages.length} villages` : '';
  selectionCount();
}
function skeleton() {
  $('villages').replaceChildren(...Array.from({length:5}, () => {const row = document.createElement('div'); row.className = 'skeleton'; return row;}));
}
function selectionCount() {
  $('selected').textContent = `${selected.size} selected`;
  $('start').disabled = startupBlocked || runBusy || exportBusy || !selected.size || !$('district').value || !$('tahasil').value;
}
function lockControls() {
  for (const id of ['district','workers','new','all','clear','sessions']) $(id).disabled = runBusy || exportBusy;
  $('tahasil').disabled = runBusy || exportBusy || !$('district').value;
  $('new').disabled = startupBlocked || runBusy || exportBusy;
  $('sessions').disabled = startupBlocked || runBusy || exportBusy;
  $('resume').disabled = startupBlocked || runBusy || exportBusy || !$('sessions').value;
  $('retry').disabled = startupBlocked || runBusy || exportBusy || !$('sessions').value;
  for (const input of document.querySelectorAll('input[name="outputMode"]')) input.disabled = runBusy || exportBusy;
  for (const input of $('villages').querySelectorAll('input')) input.disabled = runBusy;
  selectionCount();
}
async function sessionList() {
  if (startupBlocked) return;
  const rows = await api('/api/sessions'), old = $('sessions').value;
  $('sessions').replaceChildren(new Option('New session',''));
  for (const session of rows) $('sessions').add(new Option(`${ist(session.created_at)} · ${session.status.replaceAll('_',' ')} · ${session.id.slice(0,8)}`,session.id));
  if (old && rows.some(row => row.id === old)) $('sessions').value = old;
  // Deliberately never select a previous/current session just because it exists.
  lockControls();
}
function resetNew() {
  if (runBusy || exportBusy) return;
  editing = true; viewingHistory = false; current = null; villageStates = {}; output = null; outputKey = ''; completionKey = '';
  $('sessions').value = ''; $('runContent').hidden = true; $('logs').replaceChildren(); seenLogs.clear();
  $('exportFiles').replaceChildren(); $('startLabel').textContent = 'Start scraping'; $('start').dataset.state = 'idle';
  $('startSpinner').hidden = true; $('startIcon').hidden = false; document.body.dataset.jobState = 'idle';
  setMode('combined'); renderVillages(); lockControls(); message();
}
$('new').onclick = resetNew;
$('district').onchange = () => action(async () => {
  const district = $('district').value; villages = []; villageStates = {}; renderVillages(); options('tahasil', [], 'Select tahasil'); lockControls();
  if (!district) return;
  const rows = await api('/api/ui/catalog/tahasils?district_code='+encodeURIComponent(district));
  if ($('district').value !== district) return;
  options('tahasil', rows, 'Select tahasil'); lockControls();
});
$('tahasil').onchange = () => action(async () => {
  const district = $('district').value, tahasil = $('tahasil').value; villages = []; renderVillages();
  if (!tahasil) return;
  skeleton();
  try {
    const rows = await api(`/api/ui/catalog/villages?district_code=${encodeURIComponent(district)}&tahasil_code=${encodeURIComponent(tahasil)}`);
    if ($('district').value !== district || $('tahasil').value !== tahasil) return;
    villages = rows; renderVillages(true);
  } catch (error) {renderVillages(); throw error;}
});
$('search').oninput = () => renderVillages(true);
$('all').onclick = () => {if (runBusy) return; for (const village of villages) selected.add(key(village)); renderVillages();};
$('clear').onclick = () => {if (runBusy) return; selected.clear(); renderVillages();};
$('sessions').onchange = () => action(async () => {
  const id = $('sessions').value;
  if (!id) {resetNew(); return;}
  editing = false; viewingHistory = true; output = null; outputKey = ''; $('logs').replaceChildren(); seenLogs.clear();
  const choice = await api(`/api/ui/exports/${id}/choice`);
  if ($('sessions').value !== id) return;
  setMode(choice.mode);
  const data = await api(`/api/ui/sessions/${id}`);
  if ($('sessions').value !== id) return;
  render(data); await showOutputs(false);
});
$('start').onclick = () => action(async () => {
  if (startupBlocked) {message(startupError); return;}
  runBusy = true; lockControls(); $('startLabel').textContent = 'Preparing…'; $('startSpinner').hidden = false; $('startIcon').hidden = true;
  try {
    const result = await api('/api/sessions/start', {village_keys:[...selected], workers:Number($('workers').value)});
    editing = false; viewingHistory = false; output = null; outputKey = ''; completionKey = ''; villageStates = {}; $('logs').replaceChildren(); seenLogs.clear();
    await api(`/api/ui/exports/${result.session_id}/choice`, {mode:mode()}).catch(error => message('Session started. Could not save the Excel layout: '+error.message));
    render(await api('/api/progress')); await sessionList(); $('sessions').value = result.session_id; lockControls();
  } catch (error) {runBusy = false; lockControls(); $('startLabel').textContent = 'Start scraping'; $('startSpinner').hidden = true; $('startIcon').hidden = false; throw error;}
});
$('pause').onclick = () => action(() => api('/api/sessions/pause', {}));
$('stop').onclick = () => action(() => api('/api/sessions/stop', {}));
async function resume(retry = false) {
  const id = $('sessions').value; if (!id) throw Error('Choose an earlier session first');
  runBusy = true; lockControls();
  try {await api('/api/sessions/resume',{session_id:id,retry_unresolved:retry}); editing = false; viewingHistory = false; completionKey = ''; render(await api('/api/progress'));}
  catch (error) {runBusy = false; lockControls(); throw error;}
}
$('resume').onclick = () => action(() => resume()); $('retry').onclick = () => action(() => resume(true));
for (const input of document.querySelectorAll('input[name="outputMode"]')) input.onchange = () => action(async () => {
  outputKey = ''; output = null; if (!current) return;
  await api(`/api/ui/exports/${current.id}/choice`, {mode:mode()}); await showOutputs(false);
});
function renderOutputs(result) {
  output = result;
  $('exportCaption').textContent = result.mode === 'per_village' ? 'One Excel file per village' : 'All villages in one Excel file';
  $('exportFolder').textContent = result.folder ? 'Saved folder: '+result.folder : '';
  $('openFolder').hidden = !result.folder;
  $('downloadBundle').hidden = !result.bundle;
  if (result.bundle) $('downloadBundle').href = `/api/ui/exports/${current.id}/download/bundle?mode=${result.mode}`;
  const rows = [];
  for (const item of result.files || []) {
    const row = document.createElement('div'); row.className = 'export-file';
    const info = document.createElement('div'), title = document.createElement('div'); title.className = 'export-file-title'; title.textContent = item.label;
    const path = document.createElement('p'); path.className = 'saved-path'; path.textContent = item.path;
    info.append(title,path);
    const actions = document.createElement('div'); actions.className = 'actions';
    const download = document.createElement('a'); download.className = 'secondary button'; download.textContent = 'Download'; download.href = `/api/ui/exports/${current.id}/download/${encodeURIComponent(item.token)}?mode=${result.mode}`;
    const open = document.createElement('button'); open.className = 'secondary'; open.textContent = 'Open file'; open.onclick = () => action(async () => {await api(`/api/ui/exports/${current.id}/open`,{mode:result.mode,token:item.token}); message('Opened '+item.name,'success');});
    actions.append(download,open); row.append(info,actions); rows.push(row);
  }
  $('exportFiles').replaceChildren(...rows);
  $('exportStatus').textContent = result.files?.length ? `${result.files.length} file${result.files.length === 1 ? '' : 's'} saved. Open uses this path; Download makes a browser copy.` : 'Choose Prepare files to create this layout from saved records.';
  $('prepareExport').textContent = result.files?.length ? 'Regenerate files' : 'Prepare files';
}
async function showOutputs(prepare = false) {
  if (!current || runBusy || exportBusy) return;
  const id = current.id, layout = mode(), cacheKey = id + ':' + layout;
  $('exportArea').hidden = false;
  if (!prepare && outputKey === cacheKey) return;
  const existing = await api(`/api/ui/exports/${id}?mode=${layout}`);
  if (!current || current.id !== id || mode() !== layout) return;
  renderOutputs(existing); outputKey = cacheKey;
  if (!prepare || existing.files?.length) return;
  await prepareFiles();
}
async function prepareFiles() {
  if (!current || runBusy || exportBusy) return;
  const id = current.id, layout = mode(); exportBusy = true; lockControls(); $('prepareExport').disabled = true; $('prepareExport').textContent = 'Preparing…';
  $('exportStatus').textContent = 'Preparing Excel from saved records…';
  try {
    const result = await api(`/api/ui/exports/${id}/prepare`,{mode:layout});
    if (current?.id === id) {outputKey = id+':'+layout; renderOutputs(result);}
  } catch (error) {$('exportStatus').textContent = 'Records remain saved. '+error.message; $('prepareExport').textContent = 'Retry files'; throw error;}
  finally {exportBusy = false; $('prepareExport').disabled = false; lockControls();}
}
$('prepareExport').onclick = () => action(prepareFiles);
$('openFolder').onclick = () => action(async () => {if (!output?.folder) return; await api(`/api/ui/exports/${current.id}/open`,{mode:mode(),token:'folder'}); message('Opened the saved export folder.','success');});
function render(data) {
  current = data.session;
  if (!current) {$('runContent').hidden = true; return;}
  runBusy = current.status === 'running' || data.settling;
  $('runContent').hidden = false; lockControls();
  if (data.village_summaries) {villageStates = data.village_summaries; for (const row of $('villages').querySelectorAll('.vrow')) updateVillageRow(row);}
  $('pause').disabled = current.status !== 'running'; $('stop').disabled = current.status !== 'running';
  const state = semantic(current.status), metrics = data.metrics || {};
  document.body.dataset.jobState = state; $('stateDot').dataset.state = state; $('progress').dataset.state = state;
  $('stage').textContent = `${current.stage === 'discovery' ? 'Discovering villages' : 'Processing khatas'} · ${current.status.replaceAll('_',' ')}${data.settling ? ' · finishing durable writes and export' : ''}`;
  for (const id of ['assigned','saved','reused','remaining','unresolved']) $(id).textContent = (metrics[id] || 0).toLocaleString('en-IN');
  const percent = metrics.assigned ? Math.min(100,100*((metrics.saved || 0)+(metrics.reused || 0))/metrics.assigned) : 0;
  $('progressFill').style.width = percent+'%'; $('progress').setAttribute('aria-valuenow',String(Math.round(percent)));
  $('discovery').textContent = `${metrics.villages_discovered || 0} / ${metrics.villages_total || 0} villages discovered · ${metrics.villages_unresolved || 0} discovery failures${metrics.provisional ? ' · total still being discovered' : ''}`;
  const completedFeedback = state === 'success' && !viewingHistory && !finishedActions.has(current.id);
  $('start').dataset.state = runBusy ? 'running' : completedFeedback ? 'success' : state === 'partial' ? 'partial' : 'idle';
  $('startLabel').textContent = runBusy ? 'Scraping…' : completedFeedback ? '✓ Completed' : state === 'partial' ? 'Completed with unresolved records' : 'Start scraping';
  if (completedFeedback && !finishTimer) {
    const sid = current.id;
    finishTimer = setTimeout(() => {
      finishedActions.add(sid); finishTimer = null;
      if (current?.id === sid && !runBusy) {$('start').dataset.state = 'idle'; $('startLabel').textContent = 'Start scraping';}
    },1800);
  }
  $('startSpinner').hidden = !runBusy; $('startIcon').hidden = runBusy;
  const rows = [];
  for (const worker of data.workers || []) {
    const row = document.createElement('tr');
    for (const [index,value] of [worker.id,worker.current ? `${worker.current.village} / ${worker.current.khata}` : '—',worker.phase,worker.assigned,worker.saved,worker.remaining,worker.restarts,ist(worker.last_progress)].entries()) {
      const cell = document.createElement('td'); cell.textContent = value;
      if (index === 2) {cell.className = 'worker-phase'; cell.dataset.state = semantic(value);}
      row.append(cell);
    }
    rows.push(row);
  }
  $('lanes').replaceChildren(...rows);
  for (const log of current.logs || []) {
    const token = `${log.at}:${log.worker || ''}:${log.message}`; if (seenLogs.has(token)) continue; seenLogs.add(token);
    const row = document.createElement('div'); row.className = 'log-row log-new';
    const dot = document.createElement('span'); dot.className = 'log-dot'; dot.dataset.state = log.level === 'ERROR' ? 'error' : log.level === 'WARNING' ? 'warning' : /saved|complete/i.test(log.message) ? 'success' : 'idle';
    const time = document.createElement('time'); time.textContent = ist(log.at);
    const text = document.createElement('span'); text.textContent = `${log.worker ? 'Worker '+log.worker+': ' : ''}${log.message}`;
    row.append(dot,time,text); $('logs').prepend(row);
  }
  while ($('logs').children.length > 200) $('logs').lastChild.remove();
  if (data.initialization_error || current.reason || data.error) message(data.initialization_error || current.reason || data.error);
  $('exportArea').hidden = runBusy;
  if (!runBusy) {
    showOutputs(false).catch(error => message(error.message));
    if (current.status.startsWith('completed') && !viewingHistory && completionKey !== current.id) {completionKey = current.id; action(() => showOutputs(true));}
  }
  if (!viewingHistory && Date.now()-lastVillageUpdate > 3000) {
    lastVillageUpdate = Date.now(); const sid = current.id;
    api(`/api/ui/sessions/${sid}`).then(view => {if (current?.id !== sid) return; villageStates = view.village_summaries || {}; for (const row of $('villages').querySelectorAll('.vrow')) updateVillageRow(row);}).catch(() => {});
  }
}
function onProgress(data) {
  if (bootstrapError) {startupState(bootstrapError); return;}
  if (data.initialization_error) {startupState(data.initialization_error); return;}
  if (startupBlocked) {checkStartup().catch(error => message(error.message)); return;}
  const busy = data.session?.status === 'running' || data.settling;
  if (editing) {runBusy = !!busy; lockControls(); if (!busy) return; editing = false; viewingHistory = false; message('A session is already running.','info');}
  if (viewingHistory && data.session?.id !== current?.id) return;
  render(data);
}
(async () => {
  for (let i=1;i<=15;i++) $('workers').add(new Option(String(i),String(i))); $('workers').value = '7';
  try {
    await checkStartup();
    options('district',await api('/api/ui/catalog/districts'),'Select district');
    onProgress(await api('/api/progress')); await sessionList();
  } catch (error) {message(error.message);}
  // Keep recovery and progress listening alive even when startup/session
  // loading failed. A failed session request must not abort the event stream.
  const events = new EventSource('/api/events'); events.onmessage = event => onProgress(JSON.parse(event.data));
  events.onerror = () => api('/api/progress').then(onProgress).catch(() => message('Connection lost. Reconnecting…'));
  setInterval(() => (startupBlocked ? checkStartup() : sessionList()).catch(error => message(error.message)),15000);
})();
