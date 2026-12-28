"""Bounded execution metadata only; never store prompts, labels, paths or screenshots."""
import json,time
from pathlib import Path
import stat
import file_permissions as permissions

MAX_BYTES=256*1024
EVENTS=permissions.state_root()/"logs"/"events.jsonl"
SAFE={"planning","observing","executing","verifying","waiting","replanning","pausing","paused","verified","unverified","failed","blocked","awaiting_input","draft_ready","cancelled"}

def _plain(path,folder=False):
    if not path.exists() and not path.is_symlink():return
    st=path.lstat()
    if path.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("诊断路径包含链接")
    if not (stat.S_ISDIR(st.st_mode) if folder else stat.S_ISREG(st.st_mode) and st.st_nlink==1):raise ValueError("诊断路径类型不符合要求")

class Recorder:
    def __init__(self,path=None):
        self.path=Path(path or EVENTS);self.last=None
    def record(self,snapshot):
        if snapshot is None or snapshot.phase not in SAFE:return
        key=(snapshot.generation,snapshot.phase,snapshot.current,snapshot.total)
        if self.last==key:return
        path=self.path
        try:
            actual=permissions.require_internal(path)
            if actual!=path:raise ValueError("诊断路径发生重定向")
            _plain(path.parent,True);_plain(path)
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists() and path.stat().st_size>=MAX_BYTES:
                # Rotate only the known private diagnostics log; never delete
                # an arbitrary path or user file.
                _plain(path);path.unlink()
            row={"at":round(time.time()),"task":snapshot.generation,"phase":snapshot.phase,
                 "step":snapshot.current,"total":snapshot.total,"seconds":round(snapshot.elapsed,2)}
            with path.open("a",encoding="utf-8") as handle:handle.write(json.dumps(row,separators=(",",":"))+"\n")
            self.last=key
        except (OSError,ValueError,RuntimeError):pass # optional logging never changes task outcome
