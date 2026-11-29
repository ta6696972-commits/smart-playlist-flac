# smart_playlist.py 使用说明（智能歌单下载器）

你说「要什么风格 + 几首」，DeepSeek 生成歌单，脚本自动下载成带标签的 FLAC。

## 一、准备密钥（一次性）

1. 打开 https://platform.deepseek.com 注册并充值（几块钱能生成很多歌单）。
2. 在控制台创建 API Key，形如 `sk-xxxxxxxx`。
3. 在 proot Debian 里设置环境变量（**密钥不写进任何文件、不打印**）：

```bash
export DEEPSEEK_API_KEY="sk-你的密钥"
```

> ⚠️ **必须单独一行、单独回车**。不要把 `export` 和 `python3 ...` 一起粘贴——
> Termux 会把换行吞掉，导致密钥后面粘上下一条命令，报错
> `Invalid leading whitespace ... in header value: 'Bearer sk-xxx\npython3 ...'`。
> 正确做法：粘贴 `export` 这一行 → 回车 → 等提示符回来 → 再粘贴 `python3` 那一行 → 回车。
>
> 脚本已做双保险：即使粘错也会**自动清理**混入的换行/命令文本，并且任何报错里的密钥都会被**打码**，不会泄露到屏幕。

> 想长期生效，把上面这行加到 `~/.bashrc`。密钥只存在环境变量里，脚本运行完不会留下痕迹。

## 二、运行

```bash
# 进入环境（和 ytdlp_flac.py 同一个环境）
proot-distro login debian -- sh -c ". /root/spotdl-venv/bin/activate && bash"

# 设置下载代理（Clash）
export https_proxy=http://127.0.0.1:7890 && export http_proxy=http://127.0.0.1:7890

# 先设密钥
export DEEPSEEK_API_KEY="sk-你的密钥"

# 下载：风格 + 数量
python3 /storage/emulated/0/MT2/smart_playlist.py --style "适合深夜写代码的后摇" --count 10
```

## 三、几个例子

| 想要什么 | 命令里的 `--style` |
|---------|------------------|
| 中文流行 | `"周杰伦风格的中文流行情歌"` |
| 学习专注 | `"适合专注学习的轻音乐 钢琴 后摇"` |
| 运动 | `"适合跑步的欧美电子舞曲"` |
| 雨天 | `"下雨天适合听的慵懒爵士"` |
| 日语 | `"治愈系日语民谣 坂本龙一风格"` |

## 四、参数

| 参数 | 说明 |
|------|------|
| `-s/--style` | 风格描述（不填会交互提示输入） |
| `-n/--count` | 要下载几首（默认 10） |
| `--extra` | 多生成几首候选以防部分下不到（默认 5） |
| `--output` | 输出目录（默认 `/sdcard/Download/SpotifyFLAC`） |
| `--proxy` | 下载代理（默认读 `https_proxy`） |
| `--api-key` | 密钥（**不推荐**，会留在命令行历史；优先用环境变量） |
| `--api-proxy` | 让 DeepSeek 也走代理（默认直连，国内服务直连更稳） |
| `--model` | 模型名（默认 `deepseek-chat`） |
| `--no-lyrics` | 不获取歌词 |
| `--no-cover` | 不提取封面 |
| `--simple` | 关闭动画，简洁输出 |
| `--dry-run` | **只预览歌单不下载**，先看生成得好不好 |

建议第一次用 `--dry-run` 看看歌单质量：

```bash
python3 smart_playlist.py --style "适合深夜写代码的后摇" --count 10 --dry-run
```

满意了再去掉 `--dry-run` 正式下载。

## 五、输出

```
/sdcard/Download/SpotifyFLAC/智能歌单-<风格>/歌手 - 歌名.flac
```

每首歌已嵌入：标题、歌手、专辑（标为智能歌单）、曲目号、歌词、封面（若音源含封面）。

## 六、断点续传与失败处理

- 已完整下载（≥200KB）的曲目会自动跳过，不重复下。
- 大模型偶尔会编造不存在的歌，导致某首搜不到——脚本会跳过并在结尾列出失败清单。
- 若凑不够数量，换一种风格描述再跑一次即可，已下的不会重复。

## 七、合规

- 仅下载你有权使用的音频；大模型生成的歌名请自行确认版权归属。
- 本项目不破解 DRM、不绕过付费墙。密钥仅用于调用 DeepSeek 生成歌单文本。

## 八、和原脚本的关系

本脚本**复用** `ytdlp_flac.py` 的下载/转码/写标签能力，需放在同一目录。
两者可共存：`ytdlp_flac.py` 用于指定 Spotify 链接下载，`smart_playlist.py` 用于按风格智能生成歌单下载。
