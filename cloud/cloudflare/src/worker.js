import catalog from './catalog_index.js';
import { cloudRunEnabled, jobCommand } from './jobs.js';
export { CloudJobs } from './cloud_jobs.js';
import { formatCard, jobButton } from './telegram_ui.js';
export { Jobs } from './jobs.js';

const DEFAULT_WORKERS = 10;
const VILLAGE_PAGE_SIZE = 10;
const TAHASIL_PAGE_SIZE = 16;
const SEARCH_PAGE_SIZE = 10;
const STATE_TTL_SECONDS = 7 * 24 * 60 * 60;
const MEMORY_FALLBACK = new Map();

export function defaultState() {
  return {
    district: null,
    tahasil: null,
    selected: [],
    workers: DEFAULT_WORKERS,
    workersDefault: DEFAULT_WORKERS,
    exportMode: 'per_village',
    searchQuery: '',
    awaitingSearchFor: null,
    page: 0,
  };
}

function publicAccess(env) {
  return env.TELEGRAM_PUBLIC_ACCESS === 'true';
}

function canDownload(owner, env) {
  return publicAccess(env) || (Boolean(env.TELEGRAM_ALLOWED_CHAT_IDS?.trim()) && isAuthorized(owner, env));
}

export function isAuthorized(chatId, env) {
  if (publicAccess(env)) return true;
  const raw = (env?.TELEGRAM_ALLOWED_CHAT_IDS || '').trim();
  if (!raw) return true;
  const allowed = new Set(raw.split(',').map(s => s.trim()).filter(Boolean));
  return allowed.has(String(chatId));
}

export function formatPlaceLabel(code, odia, english, showCode = false) {
  const base = english ? `${english} (${odia})` : odia;
  return showCode ? `${base} [${code}]` : base;
}

export function getDistrict(code) {
  return catalog.districts.find(d => d[0] === String(code)) || null;
}

export function getTahasil(dCode, tCode) {
  const list = catalog.tahasils[String(dCode)] || [];
  return list.find(t => t[0] === String(tCode)) || null;
}

export function searchVillagesInTahasil(dCode, tCode, query) {
  const dt = `${dCode}/${tCode}`;
  const list = catalog.villages[dt] || [];
  const terms = String(query || '')
    .split(/[,;\n]+/)
    .map(s => s.trim().toLocaleLowerCase())
    .filter(Boolean);
  if (!terms.length) return list;
  const seen = new Set();
  const hits = [];
  for (const term of terms) {
    const exact = [];
    const partial = [];
    for (const row of list) {
      const [vCode, odia, english] = row;
      const key = String(vCode);
      if (seen.has(key)) continue;
      const codeL = key.toLocaleLowerCase();
      const odiaL = String(odia).toLocaleLowerCase();
      const engL = String(english || '').toLocaleLowerCase();
      if (codeL === term || odiaL === term || engL === term) {
        exact.push(row);
      } else if (codeL.includes(term) || odiaL.includes(term) || engL.includes(term)) {
        partial.push(row);
      }
    }
    for (const row of [...exact, ...partial]) {
      const key = String(row[0]);
      if (!seen.has(key)) {
        seen.add(key);
        hits.push(row);
      }
    }
  }
  return hits;
}

export function searchGlobalVillages(query, limit = 25) {
  const q = String(query || '').trim();
  if (!q) return [];
  const parts = q.split(/\s+/);
  const dtMatch = parts[0].match(/^(\d+)\/(\d+)$/);
  if (dtMatch) {
    const [, dCode, tCode] = dtMatch;
    const subQuery = parts.slice(1).join(' ');
    const rows = searchVillagesInTahasil(dCode, tCode, subQuery).slice(0, limit);
    const d = getDistrict(dCode);
    const t = getTahasil(dCode, tCode);
    return rows.map(([vCode, odia, english]) => ({
      key: `${dCode}/${tCode}/${vCode}`,
      vCode,
      odia,
      english,
      context: `${d ? (d[2] || d[1]) : dCode} / ${t ? (t[2] || t[1]) : tCode}`,
    }));
  }
  const needle = q.toLocaleLowerCase();
  const hits = [];
  for (const [dt, list] of Object.entries(catalog.villages)) {
    const [dCode, tCode] = dt.split('/');
    for (const [vCode, odia, english] of list) {
      if (
        String(vCode).toLocaleLowerCase().includes(needle) ||
        String(odia).toLocaleLowerCase().includes(needle) ||
        String(english || '').toLocaleLowerCase().includes(needle)
      ) {
        const d = getDistrict(dCode);
        const t = getTahasil(dCode, tCode);
        hits.push({
          key: `${dt}/${vCode}`,
          vCode,
          odia,
          english,
          context: `${d ? (d[2] || d[1]) : dCode} / ${t ? (t[2] || t[1]) : tCode}`,
        });
        if (hits.length >= limit) return hits;
      }
    }
  }
  return hits;
}

function isVillageSelected(state, dCode, tCode, vCode) {
  const vKey = `${dCode}/${tCode}/${vCode}`;
  const tToken = `TAHASIL:${dCode}/${tCode}`;
  return state.selected.includes(vKey) || state.selected.includes(tToken);
}

function selectionCount(state) {
  let count = 0;
  for (const item of state.selected) {
    if (item.startsWith('TAHASIL:')) {
      const dt = item.slice('TAHASIL:'.length);
      count += (catalog.villages[dt] || []).length;
    } else {
      count += 1;
    }
  }
  return count;
}

function selectionSummaryText(state) {
  const count = selectionCount(state);
  const modeLabel = state.exportMode === 'per_village' ? 'Per-Village (default)' : 'Combined (1 Excel)';
  return `Selected: ${count} village(s) | Workers: ${state.workers} | Export: ${modeLabel}`;
}

export function buildDistrictsView(state) {
  const rows = [];
  for (let i = 0; i < catalog.districts.length; i += 2) {
    const pair = catalog.districts.slice(i, i + 2).map(([code, odia, english]) => ({
      text: formatPlaceLabel(code, odia, english),
      callback_data: `d:${code}:0`,
    }));
    rows.push(pair);
  }
  if (selectionCount(state) > 0) {
    rows.push([
      { text: `🚀 Start Download (${selectionCount(state)})`, callback_data: 'go', style: 'success' },
      { text: '🧹 Clear', callback_data: 'clr', style: 'danger' },
    ]);
  }
  const text =
    `🗺️ Bhulekh Odisha\n` +
    `${selectionSummaryText(state)}\n\n` +
    `Select a District (30 available):`;
  return { text, reply_markup: { inline_keyboard: rows } };
}

export function buildTahasilsView(state, dCode, page = 0) {
  const district = getDistrict(dCode);
  const list = catalog.tahasils[String(dCode)] || [];
  const totalPages = Math.max(1, Math.ceil(list.length / TAHASIL_PAGE_SIZE));
  const safePage = Math.max(0, Math.min(page, totalPages - 1));
  const slice = list.slice(safePage * TAHASIL_PAGE_SIZE, (safePage + 1) * TAHASIL_PAGE_SIZE);

  const rows = [];
  for (let i = 0; i < slice.length; i += 2) {
    rows.push(
      slice.slice(i, i + 2).map(([code, odia, english]) => ({
        text: formatPlaceLabel(code, odia, english),
        callback_data: `t:${dCode}:${code}:0`,
      }))
    );
  }
  if (totalPages > 1) {
    const nav = [];
    if (safePage > 0) nav.push({ text: '◀️ Prev', callback_data: `d:${dCode}:${safePage - 1}` });
    nav.push({ text: `${safePage + 1}/${totalPages}`, callback_data: 'noop' });
    if (safePage < totalPages - 1) nav.push({ text: 'Next ▶️', callback_data: `d:${dCode}:${safePage + 1}` });
    rows.push(nav);
  }
  rows.push([{ text: '⬅️ All Districts', callback_data: 'm:d:0' }]);

  const dName = district ? formatPlaceLabel(district[0], district[1], district[2]) : dCode;
  const text =
    `📍 ${dName}\n` +
    `${selectionSummaryText(state)}\n\n` +
    `Select a Tahasil (${list.length} available):`;
  return { text, reply_markup: { inline_keyboard: rows } };
}

export function buildVillagesView(state, dCode, tCode, page = 0, searchQuery = '') {
  const district = getDistrict(dCode);
  const tahasil = getTahasil(dCode, tCode);
  const allInTahasil = catalog.villages[`${dCode}/${tCode}`] || [];
  const filtered = searchQuery
    ? searchVillagesInTahasil(dCode, tCode, searchQuery)
    : allInTahasil;

  const totalPages = Math.max(1, Math.ceil(filtered.length / VILLAGE_PAGE_SIZE));
  const safePage = Math.max(0, Math.min(page, totalPages - 1));
  const slice = filtered.slice(safePage * VILLAGE_PAGE_SIZE, (safePage + 1) * VILLAGE_PAGE_SIZE);

  const rows = [];
  for (const [vCode, odia, english] of slice) {
    const checked = isVillageSelected(state, dCode, tCode, vCode);
    const mark = checked ? '✅' : '⬜';
    rows.push([
      {
        text: `${mark} ${formatPlaceLabel(vCode, odia, english, true)}`,
        callback_data: `v:${dCode}/${tCode}/${vCode}`,
        ...(checked ? { style: 'success' } : {}),
      },
    ]);
  }

  if (totalPages > 1) {
    const nav = [];
    const prefix = searchQuery ? `sp:${dCode}/${tCode}` : `t:${dCode}:${tCode}`;
    if (safePage > 0) nav.push({ text: '◀️ Prev', callback_data: `${prefix}:${safePage - 1}` });
    nav.push({ text: `Page ${safePage + 1}/${totalPages}`, callback_data: 'noop' });
    if (safePage < totalPages - 1) nav.push({ text: 'Next ▶️', callback_data: `${prefix}:${safePage + 1}` });
    rows.push(nav);
  }

  rows.push([
    { text: '🔍 Search in Chat', callback_data: `srch:${dCode}/${tCode}`, style: 'primary' },
    { text: '🔎 Inline Search', switch_inline_query_current_chat: `${dCode}/${tCode} `, style: 'primary' },
  ]);

  if (searchQuery) {
    const searchActions = [];
    if (filtered.length > 0) {
      searchActions.push({
        text: `✅ Select Matches (${filtered.length})`,
        callback_data: `sm:${dCode}/${tCode}`,
        style: 'success',
      });
    }
    searchActions.push({ text: '✖️ Clear Search Filter', callback_data: `t:${dCode}:${tCode}:0` });
    rows.push(searchActions);
  }

  const tahasilAllSelected = state.selected.includes(`TAHASIL:${dCode}/${tCode}`);
  rows.push([
    {
      text: tahasilAllSelected ? '☑️ Tahasil Selected (Tap to Undo)' : `☑️ Select All (${allInTahasil.length})`,
      callback_data: `sa:${dCode}/${tCode}`,
      style: tahasilAllSelected ? 'success' : 'primary',
    },
    { text: '🧹 Clear All', callback_data: 'clr', style: 'danger' },
  ]);

  rows.push([
    {
      text: state.exportMode === 'per_village' ? '📄 Mode: Per-Village' : '📄 Mode: Combined',
      callback_data: 'cfg:m',
    },
    { text: `⚙️ Workers: ${state.workers}`, callback_data: 'cfg:w' },
  ]);

  const count = selectionCount(state);
  rows.push([
    { text: '⬅️ Tahasils', callback_data: `d:${dCode}:0` },
    { text: count > 0 ? `🚀 Start Download (${count})` : '🚀 Start Download', callback_data: 'go', style: 'success' },
  ]);

  const dName = district ? formatPlaceLabel(district[0], district[1], district[2]) : dCode;
  const tName = tahasil ? formatPlaceLabel(tahasil[0], tahasil[1], tahasil[2]) : tCode;
  const queryPreview = searchQuery.length > 60 ? `${searchQuery.slice(0, 57)}…` : searchQuery;
  const filterLine = searchQuery
    ? `Search "${queryPreview}": ${filtered.length} match(es) out of ${allInTahasil.length}`
    : `Villages: ${allInTahasil.length} total`;

  const text =
    `📍 ${dName} › ${tName}\n` +
    `${filterLine}\n` +
    `${selectionSummaryText(state)}`;

  return { text, reply_markup: { inline_keyboard: rows } };
}

function buildWorkersView(state) {
  const choices = [1, 3, 5, 7, 10, 12, 15];
  const rows = [
    choices.slice(0, 4).map(n => ({
      text: state.workers === n ? `✅ ${n}` : `${n}`,
      callback_data: `w:${n}`,
      ...(state.workers === n ? { style: 'success' } : {}),
    })),
    choices.slice(4).map(n => ({
      text: state.workers === n ? `✅ ${n}` : `${n}`,
      callback_data: `w:${n}`,
      ...(state.workers === n ? { style: 'success' } : {}),
    })),
    [{ text: '⬅️ Back to Villages', callback_data: `t:${state.district}:${state.tahasil}:${state.page || 0}` }],
  ];
  return {
    text: `⚙️ Browser workers\nCurrent: ${state.workers} · Default: ${DEFAULT_WORKERS} · Maximum: 15`,
    reply_markup: { inline_keyboard: rows },
  };
}

async function loadState(env, chatId) {
  const key = `chat:${chatId}`;
  let raw = null;
  if (env?.BOT_STATE) {
    raw = await env.BOT_STATE.get(key);
  } else {
    raw = MEMORY_FALLBACK.get(key) || null;
  }
  let state = defaultState();
  if (raw) {
    try {
      const saved = JSON.parse(raw);
      state = { ...state, ...saved, workersDefault: DEFAULT_WORKERS };
      if (saved.workersDefault === undefined && saved.workers === 7) {
        // The previous menu stored its default even if the user never changed it.
        state.workers = DEFAULT_WORKERS;
      }
    } catch {
      // Recover a corrupt menu state using the defaults.
    }
  }
  if (env.JOBS) {
    const selection = await jobCommand(env, { action: 'selection', chat: String(chatId) });
    state.selected = selection.villages;
    state.selectionRevision = selection.revision;
    state.loadedSelection = JSON.stringify(selection.villages);
  }
  return state;
}

async function saveState(env, chatId, state) {
  const key = `chat:${chatId}`;
  const { selectionRevision, loadedSelection, ...menu } = state;
  if (env.JOBS) {
    if (JSON.stringify(state.selected) !== loadedSelection) {
      const result = await jobCommand(env, {
        action: 'select', chat: String(chatId), villages: state.selected, revision: selectionRevision,
      });
      if (result.error) return false;
    }
    delete menu.selected;
  }
  const serialized = JSON.stringify(menu);
  if (env.BOT_STATE) {
    await env.BOT_STATE.put(key, serialized, { expirationTtl: STATE_TTL_SECONDS });
  } else {
    MEMORY_FALLBACK.set(key, serialized);
  }
  return true;
}

function activeControls(id, generation, env) {
  return { inline_keyboard: [[
    jobButton('stop', 'Stop', id),
    ...(!cloudRunEnabled(env) ? [jobButton('force', 'Force stop', id, generation)] : []),
  ]] };
}

async function tg(env, method, payload) {
  if (['sendMessage', 'editMessageText'].includes(method) && !payload.parse_mode) {
    payload = { ...payload, text: formatCard(payload.text), parse_mode: 'HTML' };
  }
  const resp = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!data.ok && !String(data.description || '').includes('message is not modified')) {
    console.error(`Telegram ${method} error:`, data);
  }
  return data;
}

async function renderCurrentView(env, chatId, messageId, state, asNewMessage = false) {
  let view;
  if (state.district && state.tahasil) {
    view = buildVillagesView(state, state.district, state.tahasil, state.page || 0, state.searchQuery || '');
  } else if (state.district) {
    view = buildTahasilsView(state, state.district, state.page || 0);
  } else {
    view = buildDistrictsView(state);
  }
  if (asNewMessage || !messageId) {
    return tg(env, 'sendMessage', { chat_id: chatId, ...view });
  }
  return tg(env, 'editMessageText', { chat_id: chatId, message_id: messageId, ...view });
}

async function handleCallback(env, query) {
  const chatId = query.message?.chat?.id || query.from.id;
  const messageId = query.message?.message_id;

  if (publicAccess(env) && query.message?.chat?.type !== 'private') {
    await tg(env, 'answerCallbackQuery', {
      callback_query_id: query.id, text: 'Open a private chat with the bot to download.', show_alert: true,
    });
    return;
  }
  if (!isAuthorized(chatId, env)) {
    await tg(env, 'answerCallbackQuery', {
      callback_query_id: query.id,
      text: 'This bot is restricted to authorized users.',
      show_alert: true,
    });
    return;
  }

  const data = query.data || '';
  const jobAction = /^job:(stop|force|resume|restart|new|retry|files):([a-f0-9]{32})(?::(\d{1,9}))?$/.exec(data);
  if (jobAction) {
    const [, action, id, generation] = jobAction;
    const owner = String(query.from.id);
    if (!canDownload(owner, env)) {
      await tg(env, 'answerCallbackQuery', { callback_query_id: query.id, text: 'Operator access required.' });
      return;
    }
    const command = { id, owner, chat: String(chatId) };
    const result = await jobCommand(env, { ...command, action, generation: Number(generation) });
    await tg(env, 'answerCallbackQuery', { callback_query_id: query.id,
      show_alert: Boolean(result.error),
      text: result.error || (['stop', 'force'].includes(action) ? 'Stop requested.' : undefined) });
    if (result.error) return;
    if (action === 'new') {
      const menu = await loadState(env, chatId);
      await renderCurrentView(env, chatId, null, menu, true);
    } else if (['resume', 'restart', 'retry', 'files'].includes(action) && messageId) {
      await tg(env, 'editMessageText', {
        chat_id: chatId, message_id: messageId, text: cloudRunEnabled(env) ? '⏳ Bhulekh · Queued on Cloud Run' : '⏳ Bhulekh · Queued on GitHub',
        reply_markup: activeControls(id, result.generation, env),
      });
    }
    return;
  }
  if (data === 'noop') {
    await tg(env, 'answerCallbackQuery', { callback_query_id: query.id });
    return;
  }

  const state = await loadState(env, chatId);

  if (data.startsWith('m:d:')) {
    state.district = null;
    state.tahasil = null;
    state.searchQuery = '';
    state.awaitingSearchFor = null;
    state.page = 0;
  } else if (data.startsWith('d:')) {
    const [, dCode, pageStr] = data.split(':');
    state.district = dCode;
    state.tahasil = null;
    state.searchQuery = '';
    state.awaitingSearchFor = null;
    state.page = Number(pageStr || 0);
  } else if (data.startsWith('t:')) {
    const [, dCode, tCode, pageStr] = data.split(':');
    state.district = dCode;
    state.tahasil = tCode;
    state.searchQuery = '';
    state.awaitingSearchFor = null;
    state.page = Number(pageStr || 0);
  } else if (data.startsWith('sp:')) {
    const [, dt, pageStr] = data.split(':');
    const [dCode, tCode] = dt.split('/');
    state.district = dCode;
    state.tahasil = tCode;
    state.page = Number(pageStr || 0);
  } else if (data.startsWith('v:')) {
    const vKey = data.slice(2);
    const [dCode, tCode] = vKey.split('/');
    const tToken = `TAHASIL:${dCode}/${tCode}`;
    if (state.selected.includes(tToken)) {
      state.selected = state.selected.filter(x => x !== tToken);
      const allKeys = (catalog.villages[`${dCode}/${tCode}`] || []).map(([v]) => `${dCode}/${tCode}/${v}`);
      for (const k of allKeys) {
        if (k !== vKey && !state.selected.includes(k)) state.selected.push(k);
      }
    } else if (state.selected.includes(vKey)) {
      state.selected = state.selected.filter(x => x !== vKey);
    } else {
      state.selected.push(vKey);
    }
  } else if (data.startsWith('sm:')) {
    const dt = data.slice(3);
    const [dCode, tCode] = dt.split('/');
    const tToken = `TAHASIL:${dt}`;
    if (state.searchQuery && !state.selected.includes(tToken)) {
      const matches = searchVillagesInTahasil(dCode, tCode, state.searchQuery);
      for (const [vCode] of matches) {
        const vKey = `${dt}/${vCode}`;
        if (!state.selected.includes(vKey)) state.selected.push(vKey);
      }
    }
  } else if (data.startsWith('sa:')) {
    const dt = data.slice(3);
    const tToken = `TAHASIL:${dt}`;
    if (state.selected.includes(tToken)) {
      state.selected = state.selected.filter(x => x !== tToken);
    } else {
      state.selected = state.selected.filter(x => !x.startsWith(`${dt}/`));
      state.selected.push(tToken);
    }
  } else if (data === 'clr') {
    state.selected = [];
  } else if (data === 'cfg:m') {
    state.exportMode = state.exportMode === 'per_village' ? 'combined' : 'per_village';
  } else if (data === 'cfg:w') {
    await saveState(env, chatId, state);
    await tg(env, 'answerCallbackQuery', { callback_query_id: query.id });
    await tg(env, 'editMessageText', { chat_id: chatId, message_id: messageId, ...buildWorkersView(state) });
    return;
  } else if (data.startsWith('w:')) {
    const n = Number(data.slice(2));
    if (n >= 1 && n <= 15) state.workers = n;
  } else if (data.startsWith('srch:')) {
    const dt = data.slice(5);
    const [dCode, tCode] = dt.split('/');
    state.district = dCode;
    state.tahasil = tCode;
    state.awaitingSearchFor = dt;
    await saveState(env, chatId, state);
    await tg(env, 'answerCallbackQuery', { callback_query_id: query.id });
    const tahasil = getTahasil(dCode, tCode);
    const tLabel = tahasil ? formatPlaceLabel(tahasil[0], tahasil[1], tahasil[2]) : dt;
    await tg(env, 'sendMessage', {
      chat_id: chatId,
      text: `Send one or more village names (English or Odia) or codes, separated by commas, to search in ${tLabel}:\nExample: Medinipur, 503, Agadhupur`,
      reply_markup: { force_reply: true, selective: true },
    });
    return;
  } else if (data === 'go') {
    if (selectionCount(state) === 0) {
      await tg(env, 'answerCallbackQuery', {
        callback_query_id: query.id,
        text: 'Select at least one village first.',
        show_alert: true,
      });
      return;
    }
    const owner = String(query.from.id);
    if (!canDownload(owner, env)) {
      await tg(env, 'answerCallbackQuery', { callback_query_id: query.id, text: 'Operator access required.' });
      return;
    }
    await tg(env, 'answerCallbackQuery', { callback_query_id: query.id, text: 'Submitting download…' });
    const id = crypto.randomUUID().replaceAll('-', '');
    const statusMsg = await tg(env, 'sendMessage', {
      chat_id: chatId, text: `⏳ Bhulekh · Queued\n${selectionCount(state)} villages · ${state.workers} workers`,
      reply_markup: activeControls(id, 1, env),
    });
    const statusMsgId = statusMsg?.result?.message_id;
    if (!statusMsgId) return;
    const result = await jobCommand(env, { action: 'start', id, owner, chat: String(chatId),
      revision: state.selectionRevision, inputs: { workers: String(state.workers), export_mode: state.exportMode,
      chat_id: String(chatId), status_message_id: String(statusMsgId),
    } });
    if (result.error) {
      await tg(env, 'editMessageText', {
        chat_id: chatId, message_id: statusMsgId, text: result.error, reply_markup: { inline_keyboard: [] },
      });
    } else if (result.attached) {
      await tg(env, 'editMessageText', {
        chat_id: chatId,
        message_id: statusMsgId,
        text: `⏳ Bhulekh · Downloading is in progress\n${result.message || 'You will receive the file as soon as it finishes.'}`,
        reply_markup: { inline_keyboard: [[jobButton('stop', 'Stop', result.job_id)]] },
      });
    }
    await renderCurrentView(env, chatId, messageId, await loadState(env, chatId));
    return;
  }

  const saved = await saveState(env, chatId, state);
  await tg(env, 'answerCallbackQuery', { callback_query_id: query.id,
    text: saved ? undefined : 'Selection changed. Please tap again.' });
  await renderCurrentView(env, chatId, messageId, saved ? state : await loadState(env, chatId));
}

async function handleMessage(env, msg) {
  const chatId = msg.chat?.id;
  if (!chatId) return;
  if (publicAccess(env) && msg.chat.type !== 'private') return;
  if (!isAuthorized(chatId, env)) {
    await tg(env, 'sendMessage', { chat_id: chatId, text: 'Access denied for this chat.' });
    return;
  }

  const text = (msg.text || '').trim();
  if (text.toUpperCase() === 'SKS') {
    const state = await loadState(env, chatId);
    state.district = null;
    state.tahasil = null;
    state.searchQuery = '';
    state.awaitingSearchFor = null;
    state.page = 0;
    await saveState(env, chatId, state);
    await renderCurrentView(env, chatId, null, state, true);
    return;
  }

  if (text.startsWith('/pick ')) {
    const key = text.slice(6).trim();
    const parts = key.split('/');
    if (parts.length === 3 && (catalog.villages[`${parts[0]}/${parts[1]}`] || []).some(([v]) => v === parts[2])) {
      const state = await loadState(env, chatId);
      state.district = parts[0];
      state.tahasil = parts[1];
      state.awaitingSearchFor = null;
      if (!state.selected.includes(key) && !state.selected.includes(`TAHASIL:${parts[0]}/${parts[1]}`)) {
        state.selected.push(key);
      }
      const saved = await saveState(env, chatId, state);
      if (!saved) await tg(env, 'sendMessage', { chat_id: chatId, text: 'Selection changed. Please pick the village again.' });
      await renderCurrentView(env, chatId, null, saved ? state : await loadState(env, chatId), true);
      return;
    }
  }

  const state = await loadState(env, chatId);
  if (state.awaitingSearchFor || (state.district && state.tahasil && text && !text.startsWith('/'))) {
    const targetDt = state.awaitingSearchFor || `${state.district}/${state.tahasil}`;
    const [dCode, tCode] = targetDt.split('/');
    state.district = dCode;
    state.tahasil = tCode;
    state.searchQuery = text;
    state.awaitingSearchFor = null;
    state.page = 0;
    await saveState(env, chatId, state);
    await renderCurrentView(env, chatId, null, state, true);
    return;
  }

  // Only "SKS" opens the menu; ignore /start and other stray text outside village search.
  return;
}

async function handleInlineQuery(env, inlineQuery) {
  if (!isAuthorized(inlineQuery.from?.id, env)) {
    await tg(env, 'answerInlineQuery', { inline_query_id: inlineQuery.id, results: [], cache_time: 1 });
    return;
  }
  const hits = searchGlobalVillages(inlineQuery.query, 25);
  const results = hits.map((hit, idx) => ({
    type: 'article',
    id: `${idx}_${hit.key}`,
    title: formatPlaceLabel(hit.vCode, hit.odia, hit.english, true),
    description: hit.context,
    input_message_content: {
      message_text: `/pick ${hit.key}`,
    },
  }));
  await tg(env, 'answerInlineQuery', {
    inline_query_id: inlineQuery.id,
    results,
    cache_time: 5,
    is_personal: true,
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/cloud-runner') {
      if (request.method !== 'POST' || !cloudRunEnabled(env) || !env.BHULEKH_CLOUD_RUN_TOKEN ||
          request.headers.get('Authorization') !== `Bearer ${env.BHULEKH_CLOUD_RUN_TOKEN}`) {
        return new Response('Unauthorized', { status: 401 });
      }
      const body = await request.json();
      if (!['claim', 'poll', 'acquire', 'release', 'checkpoint', 'finish'].includes(body.action) ||
          !/^[a-f0-9]{32}$/.test(body.id || '')) {
        return new Response('Invalid operation', { status: 400 });
      }
      const result = await jobCommand(env, { ...body, runner: true });
      return Response.json(result, { status: result.error ? 409 : 200 });
    }
    if (url.pathname === '/runner') {
      if (cloudRunEnabled(env)) return new Response('GitHub runner disabled', { status: 410 });
      if (request.method !== 'POST' || !env.BHULEKH_CONTROL_TOKEN ||
          request.headers.get('Authorization') !== `Bearer ${env.BHULEKH_CONTROL_TOKEN}`) {
        return new Response('Unauthorized', { status: 401 });
      }
      const body = await request.json();
      if (!['claim', 'poll', 'checkpoint', 'continue', 'finish'].includes(body.action)) {
        return new Response('Invalid operation', { status: 400 });
      }
      const result = await jobCommand(env, { ...body, runner: true });
      return Response.json(result, { status: result.error ? 409 : 200 });
    }
    if (request.method === 'GET' && url.pathname === '/health') {
      return new Response(JSON.stringify({ ok: true, districts: catalog.districts.length, download_controls: 2, public_downloads: publicAccess(env), backend: cloudRunEnabled(env) ? 'cloud-run' : 'github' }), {
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (request.method !== 'POST') {
      return new Response('Method Not Allowed', { status: 405 });
    }
    if (publicAccess(env) && !env.TELEGRAM_WEBHOOK_SECRET) {
      return new Response('Webhook authentication is required for public downloads', { status: 503 });
    }
    if (env.TELEGRAM_WEBHOOK_SECRET) {
      const secret = request.headers.get('X-Telegram-Bot-Api-Secret-Token');
      if (secret !== env.TELEGRAM_WEBHOOK_SECRET) {
        return new Response('Unauthorized', { status: 401 });
      }
    }
    const update = await request.json();
    if (update.callback_query) {
      await handleCallback(env, update.callback_query);
    } else if (update.inline_query) {
      await handleInlineQuery(env, update.inline_query);
    } else if (update.message) {
      await handleMessage(env, update.message);
    }
    return new Response('OK', { status: 200 });
  },
};
