import {get, info, request} from './client.js';

const ALL = '';
let latest;
let current;
let baseline;
let token;
let dirty = false;

function selectedLane() {
  const value = get('policy-lane').value;
  return value === ALL ? null : value;
}

function settingsFor(policy, lane) {
  return lane === null ? policy.settings : policy.lanes[lane];
}

function laneFields() {
  return ['group', 'hold_ms', 'pending_limit'];
}

function fillLanes(policy) {
  const select = get('policy-lane');
  const chosen = select.value || ALL;
  if (select.options.length !== Object.keys(policy.lanes).length + 1) {
    select.replaceChildren(new Option('全部道', ALL),
      ...Object.keys(policy.lanes).map(lane => new Option(lane, lane)));
  }
  select.value = [...select.options].some(option => option.value === chosen) ? chosen : ALL;
}

function fillSettings(policy) {
  if (dirty || token !== undefined) return;
  for (const [name, value] of Object.entries(settingsFor(policy, selectedLane()))) {
    get('policy').elements[name].value = value;
  }
}

function label() {
  if (token !== undefined) {
    return baseline === current ? `已预检 · 现场 ${current}` : `预检已过时 · 现场 ${current}`;
  }
  if (dirty) return `现场 ${current} / 编辑自 ${baseline}`;
  return `代次 ${current}`;
}

export function showPolicy(policy) {
  latest = policy;
  current = policy.generation;
  if (baseline === undefined) baseline = current;
  get('generation').textContent = label();
  const selector = get('restore');
  const chosen = selector.value;
  selector.replaceChildren(...policy.restorable.map(value => new Option(value, value)));
  if (policy.restorable.includes(Number(chosen))) selector.value = chosen;
  fillLanes(policy);
  // A background refresh must not overwrite a draft or a checkout's fields.
  if (token === undefined && !dirty) fillSettings(policy);
}

function draft() {
  return Object.fromEntries(laneFields().map(
    name => [name, get('policy').elements[name].valueAsNumber]));
}

function clearCheckout() {
  token = undefined;
  baseline = current;
}

export function bindPolicy(refresh) {
  const form = get('policy');
  form.addEventListener('input', event => {
    if (event.target === get('restore') || event.target === get('policy-lane')) return;
    dirty = true;
    token = undefined;
    get('generation').textContent = label();
  });
  get('policy-lane').addEventListener('change', () => {
    dirty = false;
    clearCheckout();
    if (latest) {
      fillSettings(latest);
      get('generation').textContent = label();
    }
  });
  async function act(command) {
    if (baseline === undefined || (command !== 'restore' && !form.reportValidity())) return;
    const lane = selectedLane();
    try {
      if (command === 'restore') {
        const {data} = await request('/policy/restore',
          {generation: current, target: Number(get('restore').value), lane});
        await settled(data, '复原为', lane);
        return;
      }
      const proposed = draft();
      // Preview checks against the live generation and returns a token. The
      // publish carries the generation and the token captured at preview, so
      // a checkout that drifted is refused rather than silently rewriting a
      // newer live generation.
      const {data} = await request(`/policy/${command}`, {
        generation: token === undefined ? current : baseline, lane, settings: proposed,
        ...(token === undefined ? {} : {preview: token})});
      if (command === 'preview') {
        token = data.preview;
        baseline = data.generation;
        dirty = true;
        get('generation').textContent = label();
        const crowded = data.lanes.filter(row => row.unsettled >= data.candidate_lanes[row.lane].pending_limit);
        const scope = lane === null ? '全部道' : lane;
        info('policy-result', crowded.length
          ? `预检通过 · ${scope} · ${crowded.map(row => row.lane).join('、')} 当前在途已达拟定上限`
          : `预检通过 · ${scope} · 当前各道仍有接纳余量`);
      } else {
        await settled(data, '发布', lane);
      }
    } catch (error) {
      if (error.code === 'stale_preview' || error.code === 'stale_policy') {
        token = undefined;
        info('policy-result', `${error.message} · 草稿仍在，重新预检即可提交`, true);
      } else {
        info('policy-result', error.message, true);
      }
      get('generation').textContent = label();
    }
  }
  async function settled(data, verb, lane) {
    dirty = false;
    token = undefined;
    baseline = data.generation;
    showPolicy(data);
    await refresh();
    info('policy-result', `已${verb}代次 ${data.generation} · ${lane === null ? '全部道' : lane} · 已开组继续收尾`);
  }
  form.addEventListener('submit', event => {event.preventDefault(); act('publish');});
  get('preview').addEventListener('click', () => act('preview'));
  get('restore-button').addEventListener('click', () => act('restore'));
}
