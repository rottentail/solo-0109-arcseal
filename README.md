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

`GET /arc/status` 返回门代次、当前策略、在途和同步线程状态，各道另带 `streams_active`、`stream_starts`、`stream_drops` 与最近一次 `last_drop`。`POST /arc/lanes/{lane}/gate` 接收 `{"epoch":1,"accepting":false}`，已接纳请求仍会自然收尾。`POST /arc/policy/preview` 和 `/publish` 使用相同请求体 `{"generation":1,"settings":{"group":8,"hold_ms":12,"pending_limit":64}}`。`POST /arc/policy/restore` 接收当前 `generation` 与曾存的 `target`，以新代次发布；保留最近 24 个代次。`GET /arc/flushes?after=0&limit=24` 为有界刷盘历史，结果带 `gap`、`first_retained` 和 `latest`。`GET /arc/proc` 返回进程实例、PID、时间和累计进程 I/O。

## 订阅确认推送

接收端不必反复请求空领取页，可长连 `GET /arc/lanes/{lane}/stream?after=N`（`after` 为开边界）。响应是逐行 NDJSON：先发 `resume` 帧给出接续位置与当时确认尾，之后每条已确认记录一帧（含位置、键、正文与 SHA-256），空闲时每秒一帧 `heartbeat`。只有已同步的记录会被推送，活跃接收方看不到任何尚未刷盘的在途数据。客户端保存最近一帧的位置，断线后用该位置重连即可，位置连续且每个位置只交付一次；位置超过确认尾返回 `409 position_ahead`。

每条订阅连接的应用发送缓冲（outbox）上限 256 KiB。网络写在独立线程进行，慢端只会填满自己的 outbox，不影响同步线程和其他读者；写超时仍腾不出空间时服务端断开该连接并发 `drop` 帧（`reason` 为 `buffer_exceeded`），对端离开记 `client_gone`，两者都进入该道的 `last_drop`。即使被断开，客户端仍可带存下的位置续接收齐。

成功签收会在打开原卷后继续可查。进程可观测状态和策略历史仅在一次运行中有效。介质异常时该道拒绝新写，接收方仍可读取进程已确认的数据。由于真实同步失败的最终磁盘状态可能不确定，回到原卷后用原键复核，保留原始介质证据。

## 运行验证与代表工况

```bash
python3 -m compileall -q arcseal examples
python3 examples/walkthrough.py all
python3 examples/subscribe.py all
python3 examples/traffic.py --waves 12 --width 8 --shape spread
python3 examples/traffic.py --waves 12 --width 8 --shape cluster
```

工作流验证临时使用新卷和随机端口。`subscribe.py` 在同一进程内覆盖四类工况：接收方落后 12 条、读到第 6 条断开并在断线期间切换刷盘策略后续接（按位置核对签收与正文摘要，连续且每位置一次）；进程内用阻塞写出函数确定性验证单连接 outbox 不超过 256 KiB 且慢端断开后可凭位置续接；真实 HTTP 下 4 路并发 512 条、每条 2 KiB 写流量的断线续接收齐；以及相同写流量下订阅推送与领取页轮询的确认与额外交付 p95 对照。`traffic.py` 使用当前 HTTP 服务与唯一键，打印每个请求的时间、状态和签收，同时采集刷盘记录及前后进程样本。`spread` 在一波内打散写道，`cluster` 把一波送到同一道并逐波轮转。并行比较应保留原始客户端输出，确认实例标识和历史窗口覆盖。自动化测试延后建设。
