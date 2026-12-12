import {get, info, lanePath, request} from './client.js';

export const gateNames = {open: '接纳中', draining: '排空中', closed: '已停接', faulted: '介质待复核'};
const cards = new Map();

function laneCard(lane, refresh) {
  const card = document.createElement('article');
  card.className = 'lane';
  const title = document.createElement('h3');
  title.textContent = lane;
  const detail = document.createElement('p');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'secondary';
  card.append(title, detail, button);
  get('lanes').append(card);
  get('lane').add(new Option(lane, lane));
  const entry = {card, detail, button, row: null, changing: false};
  button.addEventListener('click', async () => {
    const row = entry.row;
    entry.changing = button.disabled = true;
    try {
      await request(`/lanes/${lane}/gate`, {epoch: row.gate_epoch, accepting: row.gate !== 'open'});
      await refresh();
    } catch (error) {
      info('write-result', error.message, true);
    } finally {
      entry.changing = false;
      button.disabled = entry.row.gate === 'faulted';
    }
  });
  return entry;
}

export function showLanes(rows, refresh) {
  for (const row of rows) {
    if (!cards.has(row.lane)) cards.set(row.lane, laneCard(row.lane, refresh));
    const entry = cards.get(row.lane);
    entry.row = row;
    entry.card.dataset.gate = row.gate;
    entry.detail.textContent = `${gateNames[row.gate]} · 确认至 ${row.committed} · 在途 ${row.unsettled}`;
    entry.button.textContent = row.gate === 'open' ? '停接并排空' : '恢复接纳';
    entry.button.setAttribute('aria-label', `${row.lane} ${entry.button.textContent}`);
    entry.button.disabled = entry.changing || row.gate === 'faulted';
  }
}

export function bindIntake(refresh) {
  get('write').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    const destination = lanePath('append');
    info('write-result', '正在等待刷盘签收');
    try {
      const {status, data} = await request(destination, {key: get('key').value, text: get('text').value});
      info('write-result', `${status === 201 ? '已签收' : '原签收'} · ${data.lane} #${data.position} · ${data.sha256}`);
      await refresh();
    } catch (error) {
      info('write-result', error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  get('lookup').addEventListener('click', async () => {
    try {
      const {status, data} = await request(`${lanePath('receipt')}?${new URLSearchParams({key: get('key').value})}`);
      info('write-result', status === 202 ? `${data.lane} · 等待刷盘` : `原签收 · ${data.lane} #${data.position} · ${data.sha256}`);
    } catch (error) {
      info('write-result', error.message, true);
    }
  });
  get('batch-submit').addEventListener('click', async () => {
    const lanes = [...document.querySelectorAll('input[name="batch-lane"]:checked')].map(input => input.value);
    if (!lanes.length) {
      info('write-result', '整单至少选择一道', true);
      return;
    }
    const button = get('batch-submit');
    button.disabled = true;
    const submitKey = get('submit-key').value;
    const body = {
      submit_key: submitKey,
      lanes: lanes.map(lane => ({lane, key: get('key').value, text: get('text').value})),
    };
    info('write-result', '正在整单接纳并等待各道签收');
    try {
      const {status, data} = await request('/submit', body);
      info('write-result', describeBatch(status, data));
      await refresh();
    } catch (error) {
      info('write-result', error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  get('batch-lookup').addEventListener('click', async () => {
    try {
      const {status, data} = await request(`/submit/${encodeURIComponent(get('submit-key').value)}`);
      info('write-result', describeBatch(status, data));
    } catch (error) {
      info('write-result', error.message, true);
    }
  });
}

function describeBatch(status, data) {
  const headline = `整单 ${data.submit_key} · ${status === 202 ? '待处理' : data.state} · ${data.accepted ? '已整单接纳' : '未整单接纳'}`;
  const lanes = data.lanes.map(row => {
    if (row.state === 'confirmed') {
      return `${row.lane} #${row.receipt.position}`;
    }
    return `${row.lane} ${row.state === 'uncertain' ? '结果未定' : '等待中'}`;
  }).join('；');
  return `${headline} · ${lanes}`;
}
