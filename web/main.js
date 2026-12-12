import {get, info, request} from './client.js';
import {bindEvidence, resetEvidence, showFlushes} from './evidence.js';
import {bindIntake, showLanes} from './intake.js';
import {bindPolicy, showPolicy} from './policy.js';

let instance;
let refreshing;
const phases = {idle: '等候请求', collecting: '开组收集', syncing: '同步写入'};

function refresh() {
  if (refreshing) return refreshing;
  refreshing = (async () => {
    try {
      const {data} = await request('/status');
      if (instance && instance !== data.process.instance) resetEvidence();
      instance = data.process.instance;
      info('connection', '服务在线');
      info('process', `PID ${data.process.pid} · ${instance.slice(0, 8)}`);
      const worker = data.worker;
      info('worker', worker.lane
        ? `${phases[worker.phase]} · ${worker.lane} · 道代次 ${worker.lane_generation} · 组 ${worker.maximum} / ${worker.hold_ms} ms`
        : phases[worker.phase]);
      showLanes(data.lanes, refresh);
      showPolicy(data.policy);
      await showFlushes();
    } catch (error) {
      info('connection', '读取现场失败');
      info('worker', error.message);
    }
  })().finally(() => {refreshing = undefined;});
  return refreshing;
}

bindIntake(refresh);
bindPolicy(refresh);
bindEvidence();
await refresh();
setInterval(refresh, 1800);
