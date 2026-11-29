#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
smart_playlist.py —— 智能歌单下载器（DeepSeek 驱动）

你说「风格 + 要几首」，DeepSeek 生成符合风格的真实歌曲列表，
然后复用已验证的下载链路（ytdlp_flac）逐首下载为带标签的 FLAC。

【能做什么】
  - 按风格/情绪/场景生成歌单：如「适合深夜写代码的后摇」「轻快的中文流行」
  - 指定数量，自动生成候选并下载，直到凑够你要的首数
  - 断点续传：已完整下载的跳过，只补缺的
  - 真实进度条 + 百分比，单行刷新不刷屏
  - 下载后自动从网易云补封面/歌词（enrich_metadata.py，免密钥，--no-enrich 可关）

【密钥安全】
  - 只从环境变量 DEEPSEEK_API_KEY 读取（推荐），或 --api-key 传入
  - 密钥不写入任何文件、不打印到日志；所有输出统一脱敏，异常里的 Bearer 密钥也会被遮盖
  - 自动清理粘贴时混入的换行/命令文本（export 与 python3 粘成一行也能纠正）
  - 可在 https://platform.deepseek.com 申请

【运行前提】在 proot Debian、激活 spotdl-venv 后运行（与 ytdlp_flac.py 同环境）。

【用法】
  export DEEPSEEK_API_KEY="sk-你的密钥"
  python3 smart_playlist.py --style "适合深夜写代码的后摇" --count 10
  python3 smart_playlist.py --style "周杰伦风格中文流行" --count 5 --dry-run   # 只预览歌单

合规提示：仅下载你有权使用的音频；大模型生成的歌名需自行确认版权归属。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional, Tuple

# 复用已验证的下载/标签链路（解析 / 搜索 / 下载 / 转码 / 写标签 / spinner）
try:
    import ytdlp_flac as core
except Exception as exc:  # noqa: BLE001
    print(f"[致命] 无法加载 ytdlp_flac.py，请确保它与本脚本在同一目录：\n{exc}", file=sys.stderr)
    sys.exit(2)

# 补封面/歌词（网易云 API，免密钥）；缺失时不影响主下载流程
try:
    import enrich_metadata as enrich
except Exception:  # noqa: BLE001
    enrich = None

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

SYSTEM_PROMPT = """你是一个音乐歌单策划助手。请根据用户描述的风格，推荐真实存在的歌曲。

严格要求：
1. 只推荐真实存在、能在 YouTube 或主流音乐平台搜索到的歌曲，不要编造不存在的歌名或歌手。
2. 优先推荐广为人知、搜索命中率高的歌曲，避免过于冷门的小众曲目。
3. 歌曲要贴合用户要求的风格、情绪、语言或场景。
4. 严格按 JSON 格式输出，不要输出任何多余文字、解释，也不要用 Markdown 代码块包裹。
5. JSON 结构：{"songs": [{"name": "歌名", "artist": "歌手名"}, ...]}
6. name 只填歌名，artist 只填歌手名，不要填写专辑、年份等其他信息。
7. 同一位歌手最多出现 2 首，尽量让歌单风格多样。
"""


def _mask_secrets(text) -> str:
    """把文本里出现的 sk-xxx 密钥打码，防止异常信息把密钥打印到屏幕。"""
    return re.sub(r"sk-[A-Za-z0-9_-]{6,}", "sk-****(已隐藏)", str(text))


def log(msg: str) -> None:
    # 统一脱敏：本脚本所有输出都经过这里，任何意外打印的密钥都会被遮盖
    core.log(_mask_secrets(msg))


def normalize_key(raw: str) -> str:
    """清洗密钥，去掉粘贴时混入的换行、空格和后续命令文本。

    Termux 里若把 export 和 python3 两条命令粘在一起，环境变量值可能变成
    'sk-xxx\\npython3 /storage/... --style midwest'。这里只保留第一段 sk- 开头的 token。
    """
    if not raw:
        return ""
    text = str(raw)
    quotes = '"\'\u201c\u201d\u2018\u2019'  # 中英文单双引号
    for line in text.splitlines():
        for token in line.split():
            clean = "".join(ch for ch in token if ch.isprintable() and not ch.isspace())
            clean = clean.strip(quotes)
            if clean.startswith("sk-"):
                return clean
    # 兜底：只去掉空白/控制字符和包裹引号
    return "".join(ch for ch in text if ch.isprintable() and not ch.isspace()).strip(quotes)


def get_api_key(cli_key: Optional[str] = None) -> str:
    """读取 DeepSeek 密钥：命令行参数优先，其次环境变量。绝不打印密钥。"""
    raw = cli_key or os.environ.get("DEEPSEEK_API_KEY") or ""
    key = normalize_key(raw)
    if key and key != raw.strip():
        log("[提示] 密钥中混入了多余字符（换行/命令文本），已自动清理。")
    if not key:
        raise RuntimeError(
            "未设置 DeepSeek 密钥。请分开粘贴两条命令、各自回车：\n"
            '  export DEEPSEEK_API_KEY="sk-你的密钥"\n'
            '  python3 smart_playlist.py --style "风格" --count 10\n'
            "或用 --api-key 参数传入（不推荐，会留在命令行历史里）。"
        )
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,}", key):
        raise RuntimeError(
            "DeepSeek 密钥格式看起来不正确（应 sk- 开头 + 一长串字母数字）。"
            "请确认只复制了密钥本身，且两条命令分开执行。"
        )
    return key


def call_deepseek(style: str, count: int, api_key: str, *, model: str = "deepseek-chat",
                  direct: bool = True, proxy: Optional[str] = None,
                  timeout: int = 120) -> str:
    """调用 DeepSeek Chat（OpenAI 兼容接口），返回助手文本。

    direct=True：直连（DeepSeek 是国内服务，默认直连最稳），忽略 https_proxy。
    direct=False：走代理（proxy 或环境变量）。
    """
    import requests

    session = requests.Session()
    session.trust_env = not direct  # 直连时不读 https_proxy
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"风格要求：{style}\n请推荐 {count} 首歌曲。"},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 1.3,
        "stream": False,
    }
    kwargs = {}
    if not direct and proxy:
        kwargs["proxies"] = {"http": proxy, "https": proxy}
    resp = session.post(DEEPSEEK_URL, headers=headers, json=payload,
                        timeout=timeout, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"DeepSeek 返回格式异常：{exc}") from exc


def _first(item: dict, keys: List[str]) -> str:
    for k in keys:
        if k in item and item[k] is not None:
            return str(item[k]).strip()
    return ""


def parse_songs_from_text(text: str) -> List[Tuple[str, str]]:
    """健壮解析模型返回的歌曲列表，兼容多种字段名/包裹格式。"""
    raw = (text or "").strip()
    # 去掉 ```json ... ``` 包裹
    m = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S | re.I)
    if m:
        raw = m.group(1).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # 尝试截取第一个 { 到最后一个 }
        s, e = raw.find("{"), raw.rfind("}")
        if s < 0 or e <= s:
            return []
        try:
            data = json.loads(raw[s:e + 1])
        except json.JSONDecodeError:
            return []

    if isinstance(data, dict):
        for key in ("songs", "tracks", "playlist", "data", "result", "music", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            for v in data.values():
                if isinstance(v, list):
                    data = v
                    break
    if not isinstance(data, list):
        return []

    out: List[Tuple[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = _first(item, ["name", "title", "song", "song_name", "track", "music"])
        artist = _first(item, ["artist", "singer", "artist_name", "author", "musician"])
        if name and artist:
            out.append((name, artist))
    return out


def _norm(s: str) -> str:
    """归一化标题用于模糊比对：小写、去掉标点/常见噪音词。"""
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff ]", " ", s)
    s = re.sub(r"\b(official|audio|video|lyrics?|hd|hq|mv|visualizer|cover|live|remix|4k|full)\b", " ", s)
    return " ".join(s.split())


def validate_candidate(name: str, artist: str, proxy: str | None,
                       timeout: int = 90) -> tuple[bool, str]:
    """下载前校验：yt-dlp 只取元数据（不下载），确认搜到的确实是这首歌。

    防止大模型幻觉出的不存在曲目被下载成无关视频/播客/访谈。
    返回 (是否通过, 说明)。通过条件（满足其一即可）：
      - 视频标题同时包含「歌名关键词」和「歌手关键词」；或
      - 视频标题完整包含歌名（≥4 字符）且时长在 30s~10min 的合理歌曲范围。
    """
    import subprocess
    query = f"{artist} - {name}"
    cmd = ["yt-dlp", "--no-playlist", "--dump-single-json", "--no-warnings",
           "--skip-download", "--extractor-args", "youtube:player_client=all"]
    if proxy:
        cmd += ["--proxy", proxy]
    cmd.append(f"ytsearch1:{query}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "元数据探测超时"
    if r.returncode != 0 or not r.stdout.strip():
        return False, "搜索无结果"
    try:
        info = json.loads(r.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return False, "元数据解析失败"

    title = info.get("title", "") or ""
    channel = info.get("channel", "") or info.get("uploader", "") or ""
    dur = info.get("duration") or 0
    nt, na, nch = _norm(title), _norm(artist), _norm(channel)
    nname = _norm(name)
    # 歌名取前两个实词作为关键词，避免长歌名完全匹配失败
    name_words = [w for w in nname.split() if len(w) >= 3][:2]
    name_hit = bool(nname and nname in nt) or (len(name_words) >= 1 and all(w in nt for w in name_words))
    artist_hit = bool(na and (na in nt or na in nch or (nch and nch in na)))

    # 时长异常：口白/访谈/播客通常 > 10 分钟或 < 20 秒
    if dur and (dur > 600 or dur < 20):
        return False, f"时长异常({int(dur)}s)，疑似非歌曲"
    # 标题与歌手、歌名都不沾边 → 判定为幻觉/错配
    if not name_hit and not artist_hit:
        return False, f"搜索结果不匹配：{title[:40]}"
    if not name_hit:
        return False, f"标题不含歌名：{title[:40]}"
    return True, f"OK ({int(dur)}s, {channel[:20]})"


def dedup(pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """按歌名+歌手去重（大小写/首尾空格不敏感）。"""
    seen = set()
    out = []
    for name, artist in pairs:
        name, artist = name.strip(), artist.strip()
        key = (name.lower(), artist.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append((name, artist))
    return out


def make_song(name: str, artist: str, idx: int, style: str):
    """构造 ytdlp_flac 需要的 song 对象（大模型歌单无专辑/封面元数据）。"""
    return SimpleNamespace(
        name=name,
        artist=artist,
        artists=[artist],
        album_name=f"智能歌单·{style[:24]}",
        album_artist=artist,
        year=None,
        track_number=idx,
        cover_url=None,
    )


def extract_cover(audio: Path, tmp_dir: Path) -> Optional[Path]:
    """从已下载的音频（m4a 常内嵌封面）提取封面，失败返回 None。"""
    cover = tmp_dir / "thumb.jpg"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio),
           "-map", "0:v:0", "-c", "copy", "-frames:v", "1", str(cover)]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
    except Exception:  # noqa: BLE001
        return None
    return cover if cover.exists() and cover.stat().st_size > 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description="智能歌单下载器（DeepSeek 按风格生成歌单）")
    parser.add_argument("-s", "--style", default=None,
                        help="想要的风格/情绪/场景，如「适合深夜写代码的后摇」")
    parser.add_argument("-n", "--count", type=int, default=10, help="要下载多少首（默认 10）")
    parser.add_argument("--extra", type=int, default=5,
                        help="额外生成多少首候选以防部分下载失败（默认 5）")
    parser.add_argument("--output", default="/sdcard/Download/SpotifyFLAC", help="输出目录")
    parser.add_argument("--proxy", default=None, help="下载代理，如 http://127.0.0.1:7890")
    parser.add_argument("--api-key", default=None, help="DeepSeek 密钥（不推荐，建议用环境变量）")
    parser.add_argument("--api-proxy", action="store_true",
                        help="让 DeepSeek API 也走代理（默认直连，国内服务直连更稳）")
    parser.add_argument("--model", default="deepseek-chat", help="模型名（默认 deepseek-chat）")
    parser.add_argument("--no-lyrics", action="store_true", help="跳过歌词")
    parser.add_argument("--no-cover", action="store_true", help="不提取封面")
    parser.add_argument("--no-enrich", action="store_true", help="下载后不补网易云封面/歌词")
    parser.add_argument("--no-validate", action="store_true",
                        help="关闭下载前音源校验（默认开启，挡掉幻觉曲目）")
    parser.add_argument("--seed", nargs="*", default=None,
                        help="种子歌曲，格式 '歌手 - 歌名'，会优先下载并计入数量，如 'Corbon Amodio - lucy~'")
    parser.add_argument("--from-file", default=None,
                        help="从 JSON 文件读取歌单（格式 [{\"artist\":\"..\",\"name\":\"..\"}]），跳过 DeepSeek 与密钥")
    parser.add_argument("--simple", action="store_true", help="关闭动画/进度条")
    parser.add_argument("--dry-run", action="store_true", help="只生成并预览歌单，不下载")
    args = parser.parse_args()

    core._ANIM = not args.simple

    # 密钥（绝不打印）；--from-file 模式不需要密钥
    api_key = None
    if not args.from_file:
        try:
            api_key = get_api_key(args.api_key)
        except RuntimeError as exc:
            log(f"[致命] {exc}")
            return 2

    for bin_name in ("yt-dlp", "ffmpeg"):
        if not core.have(bin_name):
            log(f"[致命] 缺少 {bin_name}，请先安装。")
            return 2

    # 下载代理
    proxy = args.proxy or os.environ.get("https_proxy") or os.environ.get("HTTP_PROXY")
    if proxy:
        os.environ["https_proxy"] = proxy
        os.environ["http_proxy"] = proxy

    # 风格：命令行没给就交互输入（--from-file 时可缺省）
    style = (args.style or "").strip()
    if not style and not args.from_file:
        try:
            style = input("请输入想要的风格/情绪/场景：").strip()
        except EOFError:
            style = ""
    if not style and not args.from_file:
        log("[提示] 没有输入风格，退出。")
        return 1
    if not style:
        style = "lucy~风"

    count = max(1, args.count)
    log("=" * 46)
    log(f"  智能歌单：{style}")
    log(f"  目标下载：{count} 首")
    log("=" * 46)

    # 生成歌单：优先从文件读取（无需 DeepSeek/密钥）
    if args.from_file:
        try:
            with open(args.from_file, encoding="utf-8") as fh:
                data = json.load(fh)
            file_pairs = []
            for item in data:
                if isinstance(item, dict):
                    a = str(item.get("artist", "")).strip()
                    n = str(item.get("name", "")).strip()
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    a, n = str(item[0]).strip(), str(item[1]).strip()
                else:
                    continue
                if a and n:
                    file_pairs.append((n, a))
            pairs = dedup(file_pairs)
            log(f"[歌单] 从文件读取 {len(pairs)} 首：{args.from_file}")
        except Exception as exc:  # noqa: BLE001
            log(f"[致命] 读取歌单文件失败：{exc}")
            return 3
    else:
        log(f"[生成] 正在请 DeepSeek 按风格生成 {count + args.extra} 首候选…")
        try:
            text = call_deepseek(
                style, count + args.extra, api_key,
                model=args.model, direct=not args.api_proxy, proxy=proxy,
            )
        except Exception as exc:  # noqa: BLE001
            # log() 已统一脱敏，异常原文里即使带 Bearer 密钥也不会泄露到屏幕
            log(f"[致命] 调用 DeepSeek 失败：{exc}")
            log("[提示] 若密钥混入换行/命令文本，脚本已自动清理；请确认 export 与 python3 两条命令分开执行。")
            log("[提示] 检查密钥是否正确、账户是否有余额；国内服务一般无需 --api-proxy。")
            return 3
        pairs = dedup(parse_songs_from_text(text))
    # 种子歌曲置顶（如用户指定的 lucy~），确保一定被下载
    seed_pairs = []
    for s in (args.seed or []):
        if " - " in s:
            a, n = s.split(" - ", 1)
            seed_pairs.append((n.strip(), a.strip()))
    pairs = dedup(seed_pairs + pairs)
    if not pairs:
        log("[致命] 未能从 DeepSeek 返回中解析出歌曲，请换一种风格描述重试。")
        return 3
    log(f"[歌单] 得到 {len(pairs)} 首候选（已去重），目标是成功下载 {count} 首")

    if args.dry_run:
        for i, (name, artist) in enumerate(pairs, 1):
            log(f"  {i:2d}. {artist} - {name}")
        log("[dry-run] 仅预览歌单，未下载。去掉 --dry-run 即开始下载。")
        return 0

    out_dir = Path(args.output)
    playlist_dir = out_dir / core.safe_name(f"智能歌单-{style[:30]}")
    playlist_dir.mkdir(parents=True, exist_ok=True)

    min_size = 200 * 1024
    ok, fail = 0, []
    total = min(len(pairs), count)

    for name, artist in pairs:
        if ok >= count:
            break
        song = make_song(name, artist, ok + 1, style)
        dst = playlist_dir / f"{core.safe_name(artist)} - {core.safe_name(name)}.flac"

        if dst.exists() and dst.stat().st_size >= min_size:
            log(f"\n=== [{ok + 1}/{total}] {name} ===")
            log("  → 已存在，跳过")
            ok += 1
            continue

        log(f"\n=== [{ok + 1}/{total}] {name} ===")
        if dst.exists():
            try:
                dst.unlink()
            except OSError:
                pass

        # 下载前校验：挡掉大模型幻觉出的不存在曲目/错配视频
        if not args.no_validate:
            with core.Spinner("  校验音源…"):
                valid, why = validate_candidate(name, artist, proxy)
            if not valid:
                log(f"  ✗ 校验未通过（{why}），跳过该曲目")
                fail.append(f"{artist} - {name}（校验未通过：{why}）")
                continue
            log(f"  ✓ 校验通过：{why}")

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            audio = core.download_audio(song, tmp, proxy, "youtube", ok + 1, total)
            if audio is None:
                fail.append(f"{artist} - {name}（音源未找到/下载失败）")
                continue

            with core.Spinner("  获取歌词…"):
                lyrics = None if args.no_lyrics else core.search_lyrics(song)
            cover = None if args.no_cover else extract_cover(audio, tmp)
            with core.Spinner("  写入标签…"):
                done = core.embed_flac(audio, dst, song, lyrics, cover)

            if done:
                log(f"  ✓ 完成 [{ok + 1}/{total}]：{dst}")
                # 补网易云封面/歌词（音源自带的已有标签不受影响；失败不影响主流程）
                if not args.no_enrich and enrich is not None and (not args.no_cover or not args.no_lyrics):
                    try:
                        es = enrich._session()
                        res = enrich.enrich(dst, es, title=name, artist=artist,
                                            want_cover=not args.no_cover, want_lyric=not args.no_lyrics)
                        if res.startswith("ok"):
                            log("  ✓ 已补封面/歌词")
                    except Exception:  # noqa: BLE001
                        pass
                ok += 1
            else:
                fail.append(f"{artist} - {name}（转码/写标签失败）")

    log(f"\n===== 完成：成功 {ok}/{count}，失败 {len(fail)} =====")
    log(f"输出目录：{playlist_dir}")
    if fail:
        log("以下曲目未成功（可能是歌名有误或音源缺失）：")
        for item in fail:
            log(f"  - {item}")
        if ok < count:
            log("[提示] 可换一种风格描述再运行一次；已下载的会自动跳过。")
        return 4 if ok == 0 else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
