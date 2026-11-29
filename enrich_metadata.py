#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
enrich_metadata.py —— 给 FLAC 补封面和歌词（网易云音乐 API，免密钥）。

用途：smart_playlist.py 生成的歌单只有基本标签，没有封面/歌词。
本脚本按「歌手 - 歌名」或文件名从网易云搜索，拿到封面和 LRC 歌词，
用 mutagen 嵌入 FLAC。已带封面和歌词的会自动跳过（可 --force 覆盖）。

用法：
  python3 enrich_metadata.py "/sdcard/Download/SpotifyFLAC/智能歌单-midwest emo"
  python3 enrich_metadata.py <文件或目录> [--force] [--dry-run] [--no-cover] [--no-lyrics]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

try:
    import requests
    from mutagen.flac import FLAC, Picture
except Exception as exc:  # noqa: BLE001
    print(f"[致命] 缺少依赖：{exc}。请在 spotdl-venv 中运行。", file=sys.stderr)
    sys.exit(2)

API_SEARCH = "https://music.163.com/api/search/get"
API_DETAIL = "https://music.163.com/api/song/detail"
API_LYRIC = "https://music.163.com/api/song/lyric"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com"}


def log(msg: str) -> None:
    print(msg, flush=True)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    s.trust_env = False  # 网易云国内直连，无视 https_proxy（走海外节点会失败）
    return s


def search_song(s, title: str, artist: str = ""):
    """返回 (song_id, matched_name, matched_artist) 或 None。"""
    q = f"{artist} {title}".strip() if artist else title
    try:
        r = s.get(API_SEARCH, params={"s": q, "type": 1, "limit": 6, "offset": 0}, timeout=15)
        songs = r.json().get("result", {}).get("songs", [])
    except Exception:  # noqa: BLE001
        return None
    if not songs:
        return None
    t, a = title.lower().strip(), artist.lower().strip()
    # 优先选歌名和歌手都吻合的
    for x in songs:
        n, ar = x.get("name", ""), ""
        artists = x.get("artists") or []
        if artists:
            ar = artists[0].get("name", "")
        if t and t in n.lower() and (not a or a in ar.lower()):
            return x["id"], n, ar
    # 退而求其次：歌名吻合
    for x in songs:
        if t and t in x.get("name", "").lower():
            artists = x.get("artists") or []
            ar = artists[0].get("name", "") if artists else ""
            return x["id"], x.get("name", ""), ar
    # 实在没有就取第一个
    x = songs[0]
    artists = x.get("artists") or []
    return x["id"], x.get("name", ""), (artists[0].get("name", "") if artists else "")


def get_cover(s, song_id: int) -> bytes | None:
    try:
        d = s.get(API_DETAIL, params={"ids": f"[{song_id}]"}, timeout=15).json()
        url = d["songs"][0]["album"]["picUrl"]
        pic = s.get(url, timeout=20).content
        return pic if pic[:2] == b"\xff\xd8" or pic[:4] == b"\x89PNG" else None
    except Exception:  # noqa: BLE001
        return None


def get_lyric(s, song_id: int) -> str | None:
    try:
        d = s.get(API_LYRIC, params={"id": song_id, "lv": 1, "kv": 1, "tv": -1}, timeout=15).json()
        lyric = d.get("lrc", {}).get("lyric", "")
        return lyric.strip() or None
    except Exception:  # noqa: BLE001
        return None


def parse_filename(path: Path) -> tuple[str, str]:
    """从 '歌手 - 歌名.flac' 解析出 (歌名, 歌手)。"""
    stem = path.stem
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return title.strip(), artist.strip()
    return stem, ""


def enrich(path: Path, s, force=False, want_cover=True, want_lyric=True, dry=False,
           title: str | None = None, artist: str | None = None) -> str:
    if title is None or artist is None:
        ft, fa = parse_filename(path)
        title = ft if title is None else title
        artist = fa if artist is None else artist
    flac = FLAC(path)
    has_cover = len(flac.pictures) > 0
    has_lyric = bool(flac.get("LYRICS"))

    if not force and (not want_cover or has_cover) and (not want_lyric or has_lyric):
        return "skip-already"

    if dry:
        return "would-enrich"

    hit = search_song(s, title, artist)
    if not hit:
        return "no-match"
    song_id, mname, martist = hit
    changed = False

    if want_cover and (force or not has_cover):
        pic = get_cover(s, song_id)
        if pic:
            p = Picture()
            p.type = 3
            p.mime = "image/jpeg" if pic[:2] == b"\xff\xd8" else "image/png"
            p.data = pic
            flac.clear_pictures()
            flac.add_picture(p)
            changed = True

    if want_lyric and (force or not has_lyric):
        lyric = get_lyric(s, song_id)
        if lyric:
            flac["LYRICS"] = lyric
            changed = True

    if changed:
        flac.save()
        return f"ok ({mname} - {martist})"
    return "no-data"


def main() -> int:
    ap = argparse.ArgumentParser(description="给 FLAC 补封面和歌词")
    ap.add_argument("target", help="FLAC 文件或目录")
    ap.add_argument("--force", action="store_true", help="覆盖已有封面/歌词")
    ap.add_argument("--dry-run", action="store_true", help="只预览不修改")
    ap.add_argument("--no-cover", action="store_true", help="不补封面")
    ap.add_argument("--no-lyrics", action="store_true", help="不补歌词")
    args = ap.parse_args()

    target = Path(args.target)
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(target.rglob("*.flac"))
    else:
        log(f"[致命] 路径不存在：{target}")
        return 2

    s = _session()
    stats = {}
    log(f"[补元数据] 共 {len(files)} 个 FLAC，开始…")
    for i, f in enumerate(files, 1):
        try:
            res = enrich(f, s, force=args.force, want_cover=not args.no_cover,
                         want_lyric=not args.no_lyrics, dry=args.dry_run)
        except Exception as exc:  # noqa: BLE001
            res = f"error: {exc}"
        stats[res.split(" ")[0]] = stats.get(res.split(" ")[0], 0) + 1
        log(f"  [{i}/{len(files)}] {f.name[:40]:40s} -> {res}")
        time.sleep(0.3)  # 轻微限速，避免被 API 拦
    log(f"[完成] {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
