# dws-adapter

[English](README.md)

独立的钉钉命令行适配器，用于监听群聊和单聊、增量获取会议听记、发送 Webhook 通知。仅依赖 Python 标准库和 [dws CLI](https://github.com/DingTalk-Real-AI/dws)。

## 安装

使用 macOS 或 Linux 和 Python 3.9 及以上版本。开始监听前先安装并登录 `dws`。

```bash
git clone https://github.com/sien75/dws-adapter.git
cd dws-adapter
python3 -m pip install -e .
dws-adapter --version
```

## 快速开始

在两个终端中分别启动群聊和单聊监听。标准输出每行一条 JSON，可接入任意消费程序。诊断日志输出到 stderr。

```bash
dws-adapter stream --kind group
dws-adapter stream --kind direct
```

运行一次 `dws-adapter minutes` 检查新增听记，也可以定时执行。

使用 `DWS_ADAPTER_CONFIG_DIR` 和 `DWS_ADAPTER_STATE_DIR` 隔离不同账号或部署，默认目录为 `./config` 和 `./state`。命令行选项 `--config-dir` 和 `--state-dir` 优先。升级时沿用原状态目录即可保留去重记录。未设置新环境变量时，仍兼容旧变量 `BOBBER_CONFIG_DIR`、`BOBBER_STATE_DIR` 和 `BOBBER_DWS_DOWNLOAD_MEDIA`。

## 子命令说明

### `dws-adapter stream`

基于 `dws event +listen-im --kind <all-group|all-direct> -f ndjson` 的长驻 IM 事件流适配器：

- **消息去重**：使用带文件锁的 `seen-message-ids.txt` 记录已处理消息 ID
- **防抖合并**：普通群聊 5 秒突发消息合并（可通过 `--debounce` 调整；单聊、`from_me`、`@我` 消息跳过防抖立即下发）
- **群名解析与缓存**：自动查询并缓存群名称至 `chat-names.json`
- **静音群过滤**：跳过匹配 `muted-groups.json` 的普通群消息（单聊、`from_me`、`@我` 仍会放行）
- **图片自动下载**：自动调用 `dws chat +messages-resource-download` 将 `[图片消息](mediaId=...)` 下载并缓存至 `$DWS_ADAPTER_STATE_DIR/media/YYYY-MM-DD/<hash>/`，在事件文本中替换为 `[图片: <local_path>]`；可通过 `--no-download-media` 或 `DWS_ADAPTER_DOWNLOAD_MEDIA=0` 关闭
- **休眠/断流自愈与兜底轮询**：检测系统休眠或 `dws` 总线失活，每 20 秒通过 `+recent-conversations` 补漏。监听进程退出后，适配器自动重连，重试间隔从 1 秒开始逐次加倍，最长 60 秒。使用 `--external-supervisor` 可在单次监听结束后退出，由外部进程管理器重启。
- IM 监听报错退出时，适配器会在重连前执行 `dws auth status --format json`，让 DWS 尝试修复当前登录态。同一实例的群聊和单聊每分钟合计最多检查一次。若 DWS 明确要求登录，适配器会记录提示，并尝试在 macOS 或 Linux 上发送本机桌面通知。问题持续期间每小时最多提醒一次。收到提示后请执行 `dws auth login`。适配器不会自动发起交互登录。
- **标准输出格式**：向 `stdout` 输出单行 `{"content": "...", "summary": "..."}` JSON envelope

### `dws-adapter minutes`

基于 `dws minutes +list-all --format json` 的钉钉 AI 听记增量轮询器：

- 在 `state/.minutes-seen` 中记录已处理的听记 UUID
- 仅在发现新听记时向 `stdout` 输出事件文本（无新增时静默退出）

### `dws-adapter notify`

可选的钉钉 Webhook 通知发送器（底层调用 `dws chat +messages-send --as webhook`）：

```bash
dws-adapter notify --title "构建完成" --text "已部署至 dev 环境。"
```

## 配置文件（`$DWS_ADAPTER_CONFIG_DIR`）

所有配置文件均为可选：

- `me.txt`：每行一个自己的名字/花名（用于识别 `from_me` 和 `mentions_me`）
- `muted-groups.json`：`{"groups": ["需要静音的群名", ...]}`
- `notify-bot.json`：`{"webhook_token": "...", "keyword": "..."}`（仅 `dws-adapter notify` 需要）
