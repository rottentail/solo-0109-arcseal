const errors = {
  key_conflict: '相同幂等键已经用于其他内容', key_in_progress: '该事件仍在等待刷盘',
  unknown_key: '未找到该键', stale_policy: '策略代次已变化，请复核后重试',
  stale_preview: '预检单已过时，请重新预检后再提交',
  stale_gate: '接纳门状态已变化，请重试', lane_full: '该道在途额度已满',
  intake_closed: '该道暂不接纳新键', position_ahead: '起始位置超出现行确认尾',
  confirmation_uncertain: '持久结果未定，请保留原键并复核', invalid_text: '事件须为 1 字节至 2 KiB',
  invalid_pending_limit: '每道在途上限须不小于每组上限', volume_record_cap: '该道达到记录上限',
  faulted_gate: '该道需要离线复核介质', confirmation_pending: '确认仍未完成，可继续查签',
  invalid_lane: '未找到该调档写道', unknown_generation: '未找到该历史代次',
};

export async function request(path, body) {
  const options = {signal: AbortSignal.timeout(19000)};
  if (body !== undefined) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(`/arc${path}`, options);
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(errors[data.error] ?? `操作未完成 · ${data.error}`);
    error.code = data.error;
    throw error;
  }
  return {status: response.status, data};
}

export const get = id => document.getElementById(id);
export const lanePath = action => `/lanes/${get('lane').value}/${action}`;
export function info(id, text, error = false) {
  const element = get(id);
  element.textContent = text;
  element.dataset.error = String(error);
}
export function addCells(table, rows) {
  table.replaceChildren(...rows.map(values => {
    const row = document.createElement('tr');
    for (const value of values) {
      const cell = row.insertCell();
      cell.textContent = value;
    }
    return row;
  }));
}
