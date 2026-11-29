# Smart Playlist — AI 智能歌单下载器

按「风格 + 数量」自动生成歌单并下载为 FLAC，自动补全封面、歌词、标签。为 Android / Termux 环境设计，可在手机上直接运行。

继 [`spotify-flac-android`](https://github.com/ta6696972-commits/spotify-flac-android) 之后的进阶工具：前者按 Spotify 链接下载，本项目则由 AI 按风格生成歌单并批量下载。

## 功能特性

- **AI 生成歌单**：接入 DeepSeek（OpenAI 兼容接口），按风格描述生成「歌手 - 歌名」清单，自动去重。
- **离线歌单模式**：`--from-file` 直接读取本地歌单 JSON，无需 API 密钥，也避免大模型幻觉曲目。
- **音源校验**：下载前用 yt-dlp 核对视频标题与时长，挡掉不存在的曲目/无关视频/超长合集。
- **自动补元数据**：下载后从网易云补封面与歌词（LRCLIB 兜底），写入 FLAC 标签。
- **断点续传**：已下载且完整的文件自动跳过。
- **密钥安全**：密钥只从环境变量读取，日志自动脱敏，支持清理粘贴时混入的换行/命令污染。

## 文件说明

| 文件 | 作用 |
|---|---|
| `smart_playlist.py` | 主程序：生成/读取歌单 → 校验 → 下载 → 补元数据 |
| `enrich_metadata.py` | 网易云封面/歌词补全模块 |
| `seed_songs.example.json` | 歌单文件格式示例 |
| `DEEPSEEK_使用说明.md` | DeepSeek 密钥获取与配置说明 |

## 依赖

Python 3.10+、yt-dlp、ffmpeg、mutagen、requests。歌词补全需要联网（网易云/LRCLIB）。AI 生成模式需要 DeepSeek API 密钥。

## 用法

### 方式一：AI 生成歌单（需要 DeepSeek 密钥）

```bash
export DEEPSEEK_API_KEY="sk-你的密钥"

python3 smart_playlist.py \
  --style "轻快洗脑的 indie pop / bedroom pop 英文歌" \
  --count 20 --extra 10
```

参数：
- `--style`：风格/情绪/场景描述（不填则交互输入）
- `--count`：目标成功下载数量
- `--extra`：额外生成的候选数（用于抵消下载失败/校验不通过）
- `--seed "歌手 - 歌名"`：种子歌曲，优先下载并计入数量
- `--api-key`：直接传密钥（推荐用环境变量）
- `--no-validate` / `--no-enrich`：分别关闭音源校验、元数据补全
- `--simple`：简洁输出

### 方式二：离线歌单（无需密钥，推荐）

```bash
python3 smart_playlist.py \
  --from-file seed_songs.json \
  --count 20 --simple
```

歌单文件格式（`seed_songs.example.json`）：

```json
[
  {"artist": "Corbon Amodio", "name": "lucy~"},
  {"artist": "girl in red", "name": "we fell in love in october"}
]
```

## 输出

默认下载到 `/sdcard/Download/SpotifyFLAC/智能歌单-<风格>/`，每首为带完整标签、封面、同步歌词的 FLAC。

## 合规提示

请仅下载你有权使用的音频（自有录音、公有领域、已购无 DRM 内容）。AI 生成的歌单可能包含不存在的曲目，本项目已加校验但请自行核对。音频版权归各权利人所有，请勿用于侵权。
