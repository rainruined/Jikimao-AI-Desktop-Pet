"""Find local targets by name. No file contents or on-disk index are collected."""
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import islice
import os
from pathlib import Path
import stat
from threading import Lock
from time import monotonic

from . import search_index
from .known_folders import known_folders, folder_key
from .name_match import Query, is_copy
from .locations import _FILES, _candidate, _valid_part

_SKIP = frozenset({"node_modules", "__pycache__", "windowsapps", "msocache", "perflogs",
                   "site-packages", "venv", "cache", "caches", "recycler", "recovery",
                   "config.msi", "system32", "temp", "tmp", "efi"})
_SPECIAL = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_HIDDEN
_MAX_FRONTIER = 4096


class SearchSession:
    """One resumable search per owner connection. No open handles or saved hits."""
    def __init__(self):
        self._lock = Lock()
        self._revision = 0
        self._resume = None

    def take(self, key):
        with self._lock:
            self._revision += 1
            record, self._resume = self._resume, None
            if record and record[0] == key and record[1] > monotonic():
                return self._revision, record[2]
            return self._revision, None

    def save(self, revision, key, queue):
        with self._lock:
            if revision == self._revision:
                self._resume = key, monotonic() + 90, queue


search_session = ContextVar("search_session", default=None)


@dataclass(frozen=True)
class Hit:
    score: int
    path: Path
    directory: bool


def _folders(roots, parts, parents, known):
    """An explicit shell folder is a scope, including both Windows desktops."""
    key = folder_key(parts[0]) if parents else None
    if key in known:
        for path in known[key]:
            yield path, 1
        return
    for root in roots:
        path = Path(root)
        index = 0
        try:
            _candidate(root, [], True)
            for i in range(1, len(parts)):
                try:
                    path = _candidate(root, parts[:i], True)[0]
                    if path.lstat().st_file_attributes & _SPECIAL:
                        raise ValueError
                    index = i
                except FileNotFoundError:
                    break
        except (ValueError, OSError):
            continue
        if index == 0:
            for folders in known.values():
                for folder in folders:
                    if folder.anchor.casefold() == str(root).casefold():
                        yield folder, int(bool(parents and parents[0].score(folder.name)))
        yield path, index


def _best(found):
    ordered = sorted(found.values(), key=lambda h: (-h.score, len(h.path.parts), str(h.path).casefold()))
    selected = []
    for h in ordered:
        if selected and h.score < selected[0].score - 8:
            break
        if any(h.directory == other.directory and h.path.parent == other.path.parent
               and h.path.suffix.casefold() == other.path.suffix.casefold()
               and is_copy(h.path.stem, other.path.stem) for other in selected):
            continue
        selected.append(h)
        if len(selected) == 3:
            break
    return selected


class _Target:
    def __init__(self, parts, command):
        ext = os.path.splitext(parts[-1])[1].casefold()
        self.ext = ext if ext in _FILES and not command.folder else ""
        self.only_files = bool(self.ext or command.file_only)
        self.folder = command.folder
        self.leaf = parts[-1][:-len(self.ext)] if self.ext else parts[-1]
        drive = ":\\" in command.location
        self.query = Query(self.leaf, scoped=drive or len(parts) > 1, spoken_drive=command.spoken and drive)
        self.parents = [Query(part) for part in parts[:-1]]
        self.found = {}

    def record(self, name, path, info, index):
        if index != len(self.parents):
            return
        directory = stat.S_ISDIR(info.st_mode)
        if directory:
            if self.only_files:
                return
            label = name
        else:
            if self.folder or not stat.S_ISREG(info.st_mode):
                return
            label, suffix = os.path.splitext(name)
            if (suffix.casefold() not in _FILES or (self.ext and self.ext != suffix.casefold())
                    or not _valid_part(name)):
                return
        score = self.query.score(label)
        if score and len(str(path)) <= 260:
            path = Path(path)
            self.found[path] = Hit(score, path, directory)
            if len(self.found) > 64:
                self.found = {h.path: h for h in _best(self.found)}

    def descend(self, path, index):
        if index < len(self.parents) and self.parents[index].score(path.name):
            return index + 1
        if path.name.casefold() in _SKIP or (path.name.casefold() == "users" and path.parent == Path(path.anchor)):
            return None
        return index

    def indexed(self, paths, seeds, allowed):
        """Treat every indexed path as stale and untrusted. Verify its whole branch."""
        for path in paths:
            if not allowed():
                return
            if not path.is_absolute() or len(str(path)) > 260:
                continue
            for base, index in seeds:
                if path == base or not path.is_relative_to(base):
                    continue
                parts = path.relative_to(base).parts
                if not all(_valid_part(part) and not part.startswith("$") for part in parts):
                    break
                try:
                    _candidate(base.anchor, base.parts[1:], True)
                    candidate = base
                    for part in parts:
                        candidate /= part
                        info = candidate.lstat()
                        if info.st_file_attributes & _SPECIAL:
                            break
                        if candidate == path:
                            self.record(part, candidate, info, index)
                            break
                        if not stat.S_ISDIR(info.st_mode):
                            break
                        index = self.descend(candidate, index)
                        if index is None:
                            break
                except (OSError, ValueError):
                    pass
                break


def lookup(roots, parts, command, still_allowed, *, seconds=2.75, max_entries=110000):
    """Search the shell folders and named parent, then the local index and disk.

    A bounded time slice can be continued by the same request in the same
    character's connection. At no point does search open a result itself.
    """
    if not parts:
        return [], False
    if not still_allowed() or seconds <= 0 or max_entries <= 0:
        return [], True
    end = monotonic() + seconds
    known = known_folders(roots)
    target = _Target(parts, command)
    if not target.parents and not target.only_files:
        folder = known.get(folder_key(target.leaf))
        if folder:
            return [Hit(120, folder[0], True)], False
    q = target.query
    if not q.key or (len(q.key) < 2 and not target.ext and not target.parents and not q.single):
        return [], False

    seeds = dict(_folders(roots, parts, target.parents, known))
    key = (tuple(seeds.items()), command.location, tuple(parts), command.folder, command.file_only, command.spoken)
    session = search_session.get()
    revision, resume = session.take(key) if session else (None, None)
    queue = resume or deque((path, i, 0) for path, i in seeds.items())
    # Recheck every resumed branch before visiting it. A parent may have
    # become a junction while waiting for the next owner request.
    resumed = {p for p, _, _ in queue} if resume else set()
    probe = None
    drives = [p.anchor for p in seeds if p == Path(p.anchor)]
    index_scopes = sorted(seeds.items(), key=lambda seed: -len(seed[0].parts))

    def collect_index():
        nonlocal probe
        if probe and probe.done():
            target.indexed(probe.result(), index_scopes,
                           lambda: still_allowed() and monotonic() < end)
            probe = None

    def pause():
        collect_index()
        if not still_allowed():
            return [], True
        if session and not target.found:
            queue.extend(following)
            session.save(revision, key, queue)
        return _best(target.found), True

    if drives and resume:
        probe = search_index.probe(drives, target.leaf)
        drives = []
    while queue:
        following = deque()
        while queue:
            if not still_allowed():
                return [], True
            if monotonic() >= end or max_entries <= 0:
                return pause()
            if probe and probe.done():
                collect_index()
                if any(h.score >= 120 for h in target.found.values()):
                    return _best(target.found), False
            path, i, offset = queue.popleft()
            try:
                if path in resumed:
                    _candidate(path.anchor, path.parts[1:], True)
                info = path.lstat()
                # PublicDesktop has the Hidden bit by default. Only validated
                # shell locations and drive roots can start a hidden branch.
                if info.st_file_attributes & _SPECIAL and path not in seeds:
                    continue
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISDIR(info.st_mode):
                    continue
                children = []
                with os.scandir(path) as entries:
                    for pos, item in enumerate(islice(entries, offset, None), offset):
                        if max_entries <= 0 or (max_entries % 64 == 0 and monotonic() >= end):
                            queue.appendleft((path, i, pos))
                            following.extend(children)
                            return pause()
                        if max_entries % 64 == 0 and not still_allowed():
                            return [], True
                        max_entries -= 1
                        name = item.name
                        if name.startswith((".", "$")):
                            continue
                        try:
                            info = item.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if info.st_file_attributes & _SPECIAL:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            if not _valid_part(name):
                                continue
                            child = Path(item.path)
                            next_i = target.descend(child, i)
                            if next_i is not None and child not in seeds:
                                children.append((child, next_i, 0))
                        target.record(name, item.path, info, i)
                        # Keep the breadth-first frontier small in giant trees.
                        # Drain a batch before resuming this directory.
                        if len(children) >= 128 and len(queue) + len(following) + len(children) > _MAX_FRONTIER:
                            queue.appendleft((path, i, pos + 1))
                            queue.extendleft(reversed(children))
                            children.clear()
                            break
                for child in children:
                    if child[1] > i:
                        following.appendleft(child)
                    else:
                        following.append(child)
            except (OSError, ValueError):
                continue
        collect_index()
        if any(h.score >= 83 for h in target.found.values()):
            break
        queue = following
        if drives and queue and still_allowed() and monotonic() < end:
            probe = search_index.probe(drives, target.leaf)
            drives = []
    return _best(target.found), False
