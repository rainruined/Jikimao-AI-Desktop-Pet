"""Optional Windows Search accelerator. Only returns untrusted, local path hints."""

from concurrent.futures import Future
from pathlib import Path
import re
from threading import BoundedSemaphore, Thread

# A stopped or wedged system service must not accumulate worker threads.
_SLOTS = BoundedSemaphore(2)


def _statement(drives, leaf):
    """Only drive letters and an alphanumeric, literal name fragment reach SQL."""
    roots = sorted({d.upper() for d in drives if re.fullmatch(r"[a-zA-Z]:\\", d)})
    terms = re.findall(r"[^\W_]+", leaf)
    word = max(terms, key=len, default="")
    if not roots or not 2 <= len(word) <= 128:
        return None
    scope = " OR ".join(f"SCOPE='file:{drive}'" for drive in roots)
    return ("SELECT TOP 96 System.ItemPathDisplay FROM SystemIndex "
            f"WHERE ({scope}) AND System.FileName LIKE '%{word}%'")


def _indexed_paths(statement):
    # The system index may be disabled or omit whole drives. Never install,
    # configure or rebuild it. The calling thread continues normal enumeration.
    import pythoncom
    from win32com.client.dynamic import Dispatch

    pythoncom.CoInitialize()
    try:
        conn = Dispatch("ADODB.Connection")
        conn.ConnectionTimeout = conn.CommandTimeout = 1
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        try:
            records = conn.Execute(statement)[0]
            try:
                rows = () if records.EOF else records.GetRows()[0]
                return tuple(Path(p) for p in rows if isinstance(p, str))
            finally:
                records.Close()
        finally:
            conn.Close()
    finally:
        pythoncom.CoUninitialize()


def probe(drives, leaf):
    """Start a bounded, optional lookup. Never wait for a hung COM provider."""
    sql = _statement(drives, leaf)
    if not sql or not _SLOTS.acquire(blocking=False):
        return None
    result = Future()

    def run():
        try:
            result.set_result(_indexed_paths(sql))
        except Exception:
            # COM import, provider and permission errors all use the normal walk.
            result.set_result(())
        finally:
            _SLOTS.release()

    try:
        Thread(target=run, daemon=True, name="local-filename-search").start()
    except RuntimeError:
        _SLOTS.release()
        return None
    return result
