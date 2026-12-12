# 弧印 Arcseal

构建节点向写道追加事件并取得持久签收。接收节点顺着同一写道的确认位置领取事件。中文工作面可以提交、查签、停接排空、在线调档和核查刷盘记录。

## 启动

需要 Python 3.11 以上与支持独占文件锁和目录同步的文件系统。服务使用标准库。建议在 Linux 中使用独立可写卷，进程 I/O 样本读取 Linux 的 `/proc/self/io`。

```bash
python3 -m arcseal
```

浏览器打开 `http://127.0.0.1:8179/`。默认使用 `.arcseal-volume/`。服务面向隔离的工作网段，写入及控制面共享同一个本地接口。单卷最多一个服务实例。也可以使用 Docker，把工作端口限制在回环地址。

```bash
docker build -t arcseal:local .
docker volume create arcseal-demo
docker run --rm --name arcseal-demo -p 127.0.0.1:8179:8179 -v arcseal-demo:/volume arcseal:local
```

## 核查一次提交

```bash
curl -sS -X POST http://127.0.0.1:8179/arc/lanes/ember/append \
  -H 'Content-Type: application/json' -d '{"key":"piece-17","text":"worker completed"}'
curl -sS 'http://127.0.0.1:8179/arc/lanes/ember/feed?after=0&limit=5'
```

`ember`、`quartz`、`silt` 开箱可用。每道最多存 20,000 条，每条最多 2 KiB 的 UTF-8 字节。签收含道名、位置、键和内容 SHA-256。首次成功返回 `201`。同键同文已确认时返回 `200`；尚未确认时返回 `425`，可用键在 `/receipt?key=...` 查到 `202`。同键不同内容返回 `409`。达并发占额返回 `429`，停接返回 `503`。如果连接中断或返回确认未定，继续用原键查签或重投。读页会给出实际覆盖的位置与当时的确认尾。

`GET /arc/status` 返回门代次、当前策略、在途和同步线程状态。`POST /arc/lanes/{lane}/gate` 接收 `{"epoch":1,"accepting":false}`，已接纳请求仍会自然收尾。`POST /arc/policy/preview` 和 `/publish` 使用相同请求体 `{"generation":1,"settings":{"group":8,"hold_ms":12,"pending_limit":64}}`。`POST /arc/policy/restore` 接收当前 `generation` 与曾存的 `target`，以新代次发布；保留最近 24 个代次。`GET /arc/flushes?after=0&limit=24` 为有界刷盘历史，结果带 `gap`、`first_retained` 和 `latest`。`GET /arc/proc` 返回进程实例、PID、时间和累计进程 I/O。

### 一次提交多道

```bash
curl -sS -X POST http://127.0.0.1:8179/arc/submit -H 'Content-Type: application/json' -d '{
  "submit_key": "build-301",
  "lanes": [
    {"lane": "ember", "key": "piece-17", "text": "worker completed"},
    {"lane": "quartz", "key": "piece-17", "text": "worker completed"}
  ]
}'
curl -sS http://127.0.0.1:8179/arc/submit/build-301
```

整单在同一把锁内做全有或全无的接纳：任一道满额（`429 lane_full`）、停接（`503 intake_closed`）、键在途（`425`）或冲突（`409`）时，错误体带 `rejected` 明细，所有道都不新占额度，拒绝即时返回，被拒键不会进入任何确认页。整单接纳后每道仍按各自的持久组分别签收，响应的 `lanes[]` 给出每道最后状态（`pending`/`confirmed`/`uncertain`）与签收位置。接纳后某道介质结果未定时返回 `503 confirmation_uncertain`：已持久化道的签收仍然有效，故障道标记 `uncertain` 并停接，这与从未占额的接纳拒绝是两类结果。连接中断或只拿到部分结果时，用完全相同的原单（同 `submit_key`、同条目）重投即可补取，已签键和位置保持原样；同单号配不同内容返回 `409 batch_replay_conflict`。整单跟踪仅存当前进程，进程重启后分道签收仍可经各道 `/receipt` 与 `/feed` 复核。

成功签收会在打开原卷后继续可查。进程可观测状态和策略历史仅在一次运行中有效。介质异常时该道拒绝新写，接收方仍可读取进程已确认的数据。由于真实同步失败的最终磁盘状态可能不确定，回到原卷后用原键复核，保留原始介质证据。

## 运行验证与代表工况

```bash
python3 -m compileall -q arcseal examples
python3 examples/walkthrough.py all
python3 examples/walkthrough.py batch
python3 examples/walkthrough.py batch_uncertain
python3 examples/traffic.py --waves 12 --width 8 --shape spread
python3 examples/traffic.py --waves 12 --width 8 --shape cluster
```

工作流验证临时使用新卷和随机端口。`traffic.py` 使用当前 HTTP 服务与唯一键，打印每个请求的时间、状态和签收，同时采集刷盘记录及前后进程样本。`spread` 在一波内打散写道，`cluster` 把一波送到同一道并逐波轮转。`batch` 用两道各至多两条在途的工况对照整单接纳与第二道满额的即时拒绝，并核对原单重投补取及 `silt` 读写在线；`batch_uncertain` 在进程内注入介质异常，区分接纳失败与接纳后某道结果未定。并行比较应保留原始客户端输出，确认实例标识和历史窗口覆盖。自动化测试延后建设。
