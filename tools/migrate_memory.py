"""One-time, local import of the original desktop app's default character.

Dry run by default. Operate on a closed installation and empty preview. Never
launch either app, load a provider configuration, or log conversation content.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SERVER = Path("body/jikimao-server")
MEMORY = Path("记忆")
HISTORY = SERVER / "chat_history"
ROLE = "jikimao_001"
CHATS = HISTORY / ROLE
CARDS = MEMORY / "主人的事.md"
DIARY = MEMORY / "一起看过的番.md"
REVIEWS = MEMORY / ".anime_reviews.json"
STATE = (MEMORY / ".daily_summary.json", MEMORY / ".turn_state.json")
VECTOR = MEMORY / "声纹/声纹.npy"
SETTINGS = VECTOR.with_suffix(".json")
MODEL = SERVER / "models/speaker/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
sys.path.insert(0, str(ROOT / SERVER / "src"))


class Refused(RuntimeError):
    """All exception messages are fixed strings, never private filenames or contents."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def safe(root, relative):
    path = root / relative
    require(path.is_relative_to(root) and path.resolve() == path and not path.is_symlink(),
            "目录或文件指向其他位置，停止操作")
    return path


def private_dir(path):
    """Create a new directory with a private inheritable ACL even on pre-3.13 Python."""
    if os.name != "nt":
        path.mkdir(mode=0o700)
        return
    import win32api
    import win32con
    import win32file
    import win32security as ws

    token = ws.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = ws.ConvertSidToStringSid(ws.GetTokenInformation(token, ws.TokenUser)[0])
    finally:
        token.Close()
    attributes = ws.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = ws.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", 1)
    win32file.CreateDirectory(str(path), attributes)


def check_closed():
    # Bind without listening. Fail closed on an occupied or inaccessible port.
    for port in (12393, 12493):
        with socket.socket() as probe:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise Refused("请先关闭原版和开发版并检查对应端口") from None


def empty_target(root):
    require(safe(root, SERVER).is_dir(), "缺少开发版后端")
    for folder in (MEMORY, HISTORY):
        require(not safe(root, folder).exists(), "开发版已有记忆或会话目录，不合并、不覆盖")


def snapshot(source, voiceprint):
    folder = safe(source, CHATS)
    require(folder.is_dir() and not any(folder.glob("*.sqlite*")), "需要旧版 JSON 会话目录")
    selected = [p for p in (CARDS, DIARY, REVIEWS, *STATE) if safe(source, p).exists()]
    sessions = sorted(p.relative_to(source) for p in folder.glob("*.json"))
    require(sessions and len({p.stem.casefold() for p in sessions}) == len(sessions),
            "没有可迁移的会话或存在重名会话")
    if voiceprint:
        require(all(safe(source, p).is_file() for p in (VECTOR, SETTINGS)), "缺少声纹或阈值文件")
        selected.extend((VECTOR, SETTINGS))
    files = {p: safe(source, p).read_bytes() for p in selected + sessions}
    for p in STATE:
        if p in files:
            require(isinstance(json.loads(files[p]), dict), "旧版进度格式无效")
    if REVIEWS in files:
        reviews = json.loads(files[REVIEWS])
        require(isinstance(reviews, list) and all(isinstance(item, dict) for item in reviews),
                "外部评论格式无效")
    if voiceprint:
        import numpy as np
        vec = np.load(io.BytesIO(files[VECTOR]), allow_pickle=False)
        require(vec.shape == (192,) and np.isfinite(vec).all() and 0.99 < np.linalg.norm(vec) < 1.01
                and 0 < float(json.loads(files[SETTINGS])["threshold"]) <= 1, "声纹或阈值无效")
    return files


@contextmanager
def isolated(root):
    from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role

    require(DEFAULT_ROLE == ROLE, "默认角色不匹配")
    env = {k: v for k, v in os.environ.items() if not k.startswith("JIKIMAO_") and not k.endswith("API_KEY")}
    env.update(JIKIMAO_MEMORY_DIR=str(root / MEMORY), JIKIMAO_HISTORY_DIR=str(root / HISTORY),
               JIKIMAO_VOICEPRINT_DIR=str(root / MEMORY / "声纹"), JIKIMAO_DAILY_SUMMARY="0",
               JIKIMAO_TAP_WARMUP="0", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    with patch.dict(os.environ, env, clear=True), bind_role(ROLE):
        yield


def conversations(files):
    from jikimao_server import chat_history_manager as history

    result = {}
    for path, raw in files.items():
        if path.parent != CHATS:
            continue
        history._validate_uid(path.stem)
        items = json.loads(raw.decode("utf-8-sig"))
        require(isinstance(items, list) and items and all(isinstance(row, dict) for row in items)
                and items[0].get("role") == "metadata"
                and all(row.get("role") in ("human", "ai", "system") and "_mid" not in row
                        and isinstance(row.get("content"), str) for row in items[1:]), "旧版会话结构无效")
        result[path.stem] = items
    require(any(len(rows) > 1 for rows in result.values()), "未找到非空会话")
    return result


def build(stage, files, chats):
    from jikimao_server import chat_history_manager as history, history_search

    # Keep the input JSON outside the future live tree. The production importer
    # handles metadata, attributes, full-text indexing and masking legacy names.
    inputs = stage / "original"
    inputs.mkdir()
    private_dir(stage / MEMORY)
    (stage / SERVER).mkdir(parents=True)
    private_dir(stage / HISTORY)
    for rel, data in files.items():
        target = inputs / rel.name if rel.parent == CHATS else stage / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
    with isolated(stage), history._database(ROLE, write=True) as (db, _):
        for uid in sorted(chats, key=lambda key: (chats[key][-1].get("timestamp") or "", key)):
            require(history._session_for_update(db, inputs, uid) is not None, "导入会话失败")
        if history_search.indexed(db):
            db.execute("INSERT INTO history_terms(history_terms) VALUES('integrity-check')")


def search_probe(history, uid, rows, *, from_chat=None, before_id=None, total=0):
    # Pass only a literal substring to the local index, never to a provider.
    for row in rows:
        if not history._owner_quote(row):
            continue
        term = history._fold(row["content"].strip())[:8].strip()
        if len(term) >= 2:
            hits = history.get_matching_history(ROLE, from_chat or uid, [term], limit=total or len(rows),
                                                before_recent=0, human_only=True, owner_quotes=bool(from_chat),
                                                across_sessions=bool(from_chat), before_id=before_id)
            require(row in hits, "旧话检索不完整")
            if from_chat:
                require(all(history._owner_quote(r) for r in hits), "访客或敏感发言混入本人回忆")
            return 1
    return 0


def bullet_count(data):
    return len(re.findall(r"(?m)^[ \t]*-[ \t]*\S", data.decode("utf-8-sig")))


def verify(root, files, chats):
    from jikimao_server import chat_history_manager as history, history_search
    from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts
    from jikimao_server.memory_scope import bind_role

    for path, data in files.items():
        if path.parent != CHATS:
            require(safe(root, path).read_bytes() == data, "记忆文件校验失败")
    expected = {k: v[-1] for k, v in chats.items() if len(v) > 1}
    counts = Counter()
    probes = eligible = previous = guest = 0
    with isolated(root):
        with history._database(ROLE) as (db, _):
            require(db is not None and db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    and db.execute("PRAGMA foreign_key_check").fetchone() is None, "数据库校验失败")
            require({r[0] for r in db.execute("SELECT uid FROM sessions")} == set(chats), "会话集合不一致")
            indexed = history_search.indexed(db)
            total = db.execute("SELECT count(*) FROM messages").fetchone()[0]
            searchable = db.execute("SELECT count(*) FROM messages WHERE folded IS NOT NULL").fetchone()[0]
        summaries = history.get_history_list(ROLE)
        require({s["uid"]: s["latest_message"] for s in summaries} == expected, "会话列表不一致")
        latest = summaries[0]["uid"]
        # The live recall path requires an owner-authored turn as its upper
        # bound. Never fabricate a prompt or grant authority to a guest row.
        with history._database(ROLE) as (db, _):
            anchors = db.execute(
                "SELECT m.* FROM messages m JOIN sessions s USING(sid) "
                "WHERE s.uid=? AND m.role='human' AND m.folded IS NOT NULL ORDER BY m.mid DESC", (latest,)
            )
            anchor = next((m["mid"] for m in anchors if history._owner_entry(history._message(m))), None)
            earlier = {r[0] for r in db.execute(
                "SELECT s.uid FROM messages m JOIN sessions s USING(sid) GROUP BY s.uid HAVING max(m.mid) < ?",
                (anchor,),
            )}
        require(expected[latest].get("timestamp") == max((row.get("timestamp") or "") for row in expected.values())
                and history.resume_history(ROLE) == latest, "重新连接没有接续最新会话")
        for uid, all_rows in chats.items():
            require(json.loads(history.export_history_json(ROLE, uid)) == all_rows, "会话逐条回读不一致")
            rows = all_rows[1:]
            visible = [r for r in rows if r["role"] != "system" and r["content"].strip()]
            require(history.get_recent_history(ROLE, uid) == visible[-24:], "最近对话顺序不一致")
            eligible += len(visible)
            counts.update(row["role"] for row in rows)
            probes += search_probe(history, uid, rows)
            guest += sum(r["role"] == "human" and bool(r["content"].strip()) and not history._owner_entry(r)
                         for r in rows)
            if uid in earlier:
                previous += search_probe(history, uid, rows, from_chat=latest, before_id=anchor, total=total)
        require(sum(counts.values()) == total and eligible == searchable, "数据库记录数不一致")
        sections = {k: len(v) for k, v in facts.load_sections().items()}
        entries = anime.load_entries()
        external = anime.load_reviews()
        require(sum(sections.values()) == bullet_count(files.get(CARDS, b""))
                and len(entries) == bullet_count(files.get(DIARY, b""))
                and external == json.loads(files.get(REVIEWS, b"[]")), "记忆条目回读不一致")
        block = facts.memory_block()
        diary = anime.anime_memory_block("翻翻我们的追番日记")
        report = dict(sessions=len(chats), messages=total, roles=dict(counts), latest_messages=len(chats[latest]) - 1,
                      recent_checked=len(chats), searchable=eligible, fts5=indexed, search_probes=probes,
                      earlier_chats_retrieved=previous, guest_rows=guest,
                      facts=sections, in_default_prompt=sum(text in block for text in facts.load_facts()),
                      diary=len(entries), in_diary_prompt=sum(text in diary for _, text in entries),
                      external_reviews=len(external), voiceprint=VECTOR in files, raw_recordings=0)
        with bind_role("migration_empty_role"):
            require(not facts.load_facts() and not anime.load_entries() and not anime.load_reviews()
                    and not history.get_history_list("migration_empty_role"), "角色数据隔离检查失败")
        return report


def checksums(files):
    return {p.as_posix(): sha256(data).hexdigest() for p, data in files.items()}


def backup(root, files, report):
    folder = safe(root.parent, Path("jikimao-backups"))
    folder.mkdir(exist_ok=True)
    path = folder / ("migration-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    private_dir(path)
    archive = path / "original.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as output:
        for rel, data in files.items():
            output.writestr(rel.as_posix(), data)
    with ZipFile(archive) as saved:
        require(len(saved.namelist()) == len(files) and saved.testzip() is None
                and all(saved.read(p.as_posix()) == data for p, data in files.items()), "备份不完整")
    manifest = dict(format=1, role=ROLE, target_was_empty=True, report=report,
                    archive_sha256=sha256(archive.read_bytes()).hexdigest(), files=checksums(files))
    with (path / "manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, ensure_ascii=False)
    require(json.loads((path / "manifest.json").read_bytes()) == manifest, "备份校验清单回读失败")
    return path


def publish(root, stage, saved, verify_published):
    # Two separate destinations. Never overwrite an existing directory. In case
    # of failure keep any moved data in the private recovery area, not in temp.
    transferred = []
    try:
        for rel in (HISTORY, MEMORY):
            source = safe(stage, rel)
            target = safe(root, rel)
            require(not target.exists(), "目标已变化，停止迁移")
            source.rename(target)
            transferred.append((target, target.stat()))
        verify_published()
        (saved / "verified.txt").write_text("Verified locally.\n", encoding="utf-8")
    except BaseException:
        check_closed()
        for target, original in reversed(transferred):
            require(target.resolve() == target and os.path.samestat(target.stat(), original),
                    "目标已变化，请保留备份和现场")
            target.rename(safe(saved, Path("incomplete-" + target.name)))
        raise


def migrate(source, root=ROOT, *, voiceprint=False, apply=False):
    root, source = root.resolve(strict=True), source.resolve(strict=True)
    require(not root.is_relative_to(source) and not source.is_relative_to(root), "需要独立的原版和开发版目录")
    check_closed()
    empty_target(root)
    if voiceprint:
        require(sha256(safe(source, MODEL).read_bytes()).digest() == sha256(safe(root, MODEL).read_bytes()).digest(),
                "声纹模型版本不一致")
    files = snapshot(source, voiceprint)
    chats = conversations(files)
    temp = safe(root, Path(".runtime/temp"))
    temp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp) as folder:
        stage = safe(temp, Path(folder).relative_to(temp) / "private")
        private_dir(stage)
        build(stage, files, chats)
        report = verify(stage, files, chats)
        if not apply:
            return {"mode": "dry-run", **report}
        saved = backup(root, files, report)
        check_closed()
        empty_target(root)
        require(snapshot(source, voiceprint) == files, "原版数据已变化，请重新试迁移")

        def verify_published():
            require(verify(root, files, chats) == report, "迁移结果与预检不一致")
            require(snapshot(source, voiceprint) == files, "原版在迁移中发生变化")

        publish(root, stage, saved, verify_published)
        return {"mode": "verified", "backup": str(saved), **report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Closed installation containing the original JSON histories")
    parser.add_argument("--voiceprint", action="store_true", help="Include enrolled vector and settings only")
    parser.add_argument("--apply", action="store_true", help="Write a verified backup and publish to the empty preview")
    options = parser.parse_args()
    from loguru import logger
    logger.remove()
    try:
        result = migrate(options.source, voiceprint=options.voiceprint, apply=options.apply)
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"迁移未通过校验，请检查原版、目标与备份。错误类型为 {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
