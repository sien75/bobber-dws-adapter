# bobber-dws-adapter

English: [README.md](README.md)

面向 [Bobber](https://github.com/sien75/Bobber) 的通用钉钉（`dws`）适配器 CLI（`bobber-dws`）。

零外部 Python 依赖（仅使用标准库），通过 `BOBBER_CONFIG_DIR` 和 `BOBBER_STATE_DIR` 环境变量按 Bobber 实例隔离配置与运行时状态。

## 安装

```bash
git clone https://github.com/sien75/bobber-dws-adapter.git
cd bobber-dws-adapter
pip3 install -e .
```

验证安装：

```bash
bobber-dws --version
```

> 前置要求：本机已安装并登录 [`dws`](https://github.com/DingTalk-Real-AI/dws) CLI。

## 配合 Bobber 使用

在 `bobber up <instance>` 启动实例后，注册对应的 trigger：

```bash
bobber trigger add dws-group  --type stream   --command "bobber-dws stream --kind group"  --instance <instance>
bobber trigger add dws-direct --type stream   --command "bobber-dws stream --kind direct" --instance <instance>
bobber trigger add minutes    --type interval --every 5m --command "bobber-dws minutes"     --instance <instance>
```

Bobber 的 trigger runner 会自动注入 `BOBBER_CONFIG_DIR` 与 `BOBBER_STATE_DIR`，因此 `bobber-dws` 无需硬编码路径，即可为不同实例隔离配置和去重状态。

## 子命令说明

### `bobber-dws stream`

基于 `dws event +listen-im --kind <all-group|all-direct> -f ndjson` 的长驻 IM 事件流适配器：

- **消息去重**：使用带文件锁的 `seen-message-ids.txt` 记录已处理消息 ID
- **防抖合并**：普通群聊 5 秒突发消息合并（可通过 `--debounce` 调整；单聊、`from_me`、`@我` 消息跳过防抖立即下发）
- **群名解析与缓存**：自动查询并缓存群名称至 `chat-names.json`
- **静音群过滤**：跳过匹配 `muted-groups.json` 的普通群消息（单聊、`from_me`、`@我` 仍会放行）
- **图片自动下载**：自动调用 `dws chat +messages-resource-download` 将 `[图片消息](mediaId=...)` 下载并缓存至 `$BOBBER_STATE_DIR/media/YYYY-MM-DD/<hash>/`，在事件文本中替换为 `[图片: <local_path>]`；可通过 `--no-download-media` 或 `BOBBER_DWS_DOWNLOAD_MEDIA=0` 关闭
- **休眠/断流自愈与兜底轮询**：检测系统休眠时钟跳变或 `dws` bus 失活并退出，由 Bobber 自动拉起；同时每 20 秒通过 `+recent-conversations` 兜底补漏
- IM 监听报错退出时，适配器会在 Bobber 重启监听前执行 `dws auth status --format json`，让 DWS 尝试修复当前登录态。同一实例的群聊和单聊每分钟合计最多检查一次。若 DWS 明确要求登录，适配器会记录提示，并尝试在 macOS 或 Linux 上发送本机桌面通知。问题持续期间每小时最多提醒一次。收到提示后请执行 `dws auth login`。适配器不会自动发起交互登录。
- **标准输出格式**：向 `stdout` 输出单行 `{"content": "...", "summary": "..."}` JSON envelope

### `bobber-dws minutes`

基于 `dws minutes +list-all --format json` 的钉钉 AI 听记增量轮询器：

- 在 `state/.minutes-seen` 中记录已处理的听记 UUID
- 仅在发现新听记时向 `stdout` 输出事件文本（无新增时静默退出）

### `bobber-dws notify`

可选的钉钉 Webhook 通知发送器（底层调用 `dws chat +messages-send --as webhook`）：

```bash
bobber-dws notify --title "构建完成" --text "已部署至 dev 环境。"
```

## 实例配置文件（`$BOBBER_CONFIG_DIR`）

所有配置文件均为可选：

- `me.txt`：每行一个自己的名字/花名（用于识别 `from_me` 和 `mentions_me`）
- `muted-groups.json`：`{"groups": ["需要静音的群名", ...]}`
- `notify-bot.json`：`{"webhook_token": "...", "keyword": "..."}`（仅 `bobber-dws notify` 需要）
