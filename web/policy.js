import {get, info, request} from './client.js';

let current;
let editGeneration;
let dirty = false;

export function showPolicy(policy) {
  current = policy.generation;
  get('generation').textContent = dirty && editGeneration !== current ? `现场 ${current} / 编辑自 ${editGeneration}` : `代次 ${current}`;
  const selector = get('restore');
  const selected = selector.value;
  selector.replaceChildren(...policy.restorable.map(value => new Option(value, value)));
  if (policy.restorable.includes(Number(selected))) selector.value = selected;
  if (!dirty) {
    editGeneration = current;
    for (const [name, value] of Object.entries(policy.settings)) get('policy').elements[name].value = value;
  }
}

export function bindPolicy(refresh) {
  const form = get('policy');
  form.addEventListener('input', event => {
    if (event.target !== get('restore')) dirty = true;
  });
  async function act(command) {
    if (editGeneration === undefined || (command !== 'restore' && !form.reportValidity())) return;
    const settings = Object.fromEntries(['group', 'hold_ms', 'pending_limit'].map(name => [name, form.elements[name].valueAsNumber]));
    try {
      const payload = command === 'restore' ? {generation: current, target: Number(get('restore').value)} : {generation: editGeneration, settings};
      const {data} = await request(`/policy/${command}`, payload);
      if (command === 'preview') {
        const over = data.lanes.filter(lane => lane.unsettled >= data.candidate.pending_limit);
        info('policy-result', over.length ? `预检通过 · ${over.map(row => row.lane).join('、')} 当前在途已达拟定上限` : '预检通过 · 当前各道仍有接纳余量');
      } else {
        dirty = false;
        showPolicy(data);
        await refresh();
        info('policy-result', `已${command === 'restore' ? '复原为' : '发布'}代次 ${data.generation} · 已开组继续收尾`);
      }
    } catch (error) {
      if (editGeneration !== current) editGeneration = current;
      info('policy-result', error.message, true);
    }
  }
  form.addEventListener('submit', event => {event.preventDefault(); act('publish');});
  get('preview').addEventListener('click', () => act('preview'));
  get('restore-button').addEventListener('click', () => act('restore'));
}
