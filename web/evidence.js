import {addCells, get, info, lanePath, request} from './client.js';

let next = 0;
let latest = 0;
let priorSample;
let readRequest = 0;
const flushes = [];

function millis(value) {
  return value === null ? '—' : `${value.toFixed(2)} ms`;
}

export async function showFlushes() {
  const {data} = await request(`/flushes?after=${latest}&limit=256`);
  if (data.gap) flushes.length = 0;
  if (data.rows.length) latest = data.rows.at(-1).flush;
  flushes.push(...data.rows);
  flushes.splice(0, Math.max(0, flushes.length - 9));
  addCells(get('flush-body'), [...flushes].reverse().map(row => [row.flush, row.lane, row.lane_generation,
    `${row.maximum} / ${row.hold_ms} ms`,
    row.first === null ? '—' : `${row.first}–${row.last}`, row.count, millis(row.oldest_ms),
    millis(row.sync_ms), row.state === 'durable' ? '已同步' : '结果未定']));
}

export function resetEvidence() {
  latest = 0;
  priorSample = undefined;
  flushes.length = 0;
  addCells(get('flush-body'), []);
  info('io', '进程实例有变化，请重新取样');
}

export function bindEvidence() {
  async function read(after) {
    const serial = ++readRequest;
    try {
      const {data} = await request(`${lanePath('feed')}?after=${after}`);
      if (serial !== readRequest) return;
      next = data.next;
      info('feed-info', `${data.lane} · 确认尾 ${data.committed} · 返回 ${data.rows.length} 条 · 下次从 ${next} 后领取`);
      addCells(get('feed-body'), data.rows.map(row => [row.position, row.key, row.text, row.sha256]));
    } catch (error) {
      if (serial === readRequest) info('feed-info', error.message, true);
    }
  }
  get('read').addEventListener('click', () => read(get('cursor').valueAsNumber));
  get('next').addEventListener('click', () => {get('cursor').value = next; read(next);});
  get('lane').addEventListener('change', () => {get('cursor').value = 0; next = 0; read(0);});
  get('sample').addEventListener('click', async () => {
    try {
      const {data} = await request('/proc');
      if (data.io === null) {
        info('io', `PID ${data.pid} · 本机无 Linux 进程 I/O 读数`);
        return;
      }
      const io = data.io;
      const diff = priorSample?.instance === data.instance ? ` · 与上次相隔 ${Math.round((data.sample_ns - priorSample.sample_ns) / 1e6)} ms，写调用 +${io.syscw - priorSample.io.syscw}` : '';
      info('io', `PID ${data.pid} · 写调用 ${io.syscw} · 写入介质 ${io.write_bytes} 字节${diff}`);
      priorSample = data;
    } catch (error) {
      info('io', error.message, true);
    }
  });
}
