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
}
