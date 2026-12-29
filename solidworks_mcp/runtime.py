"""One thread for SolidWorks, jobs that outlive a client timeout, and a lease between server processes.

* COM objects belong to the thread that made them, so every SolidWorks call runs in one worker thread.
  Portable tools stay responsive meanwhile.
* MCP clients give up after about 60 s. A call that is not finished after WAIT seconds keeps running as a
  job, and job_result() fetches it.
* Claude Desktop, Claude Code and other clients each start their own server process. A small lease file
  lets one of them drive SolidWorks at a time; a holder that died or went quiet loses it.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import time
import traceback
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from .state import replace_file, state_dir

WAIT = 45.0
KEEP_JOBS = 20


def _init_com():
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass                                                  # portable hosts have no COM


def _alive(pid):
    """Whether a process still runs (os.kill would interrupt it on Windows)."""
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259                              # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Lease:
    """Which server process may drive SolidWorks."""

    IDLE = 60.0                                               # seconds without a call before others may take over

    def __init__(self, path=None, pid=None, clock=time.time):
        self._path, self.pid, self.clock = path, pid or os.getpid(), clock

    @property
    def path(self):
        return self._path or state_dir() / "solidworks.lease.json"

    def _read(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data):
        temp = self.path.with_name(f"{self.path.name}.{self.pid}.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        replace_file(temp, self.path, 0.5)

    def take(self, agent, tool):
        """Become or stay the holder. Returns None, or the present holder when it is in use."""
        if os.environ.get("SOLIDWORKS_MCP_LEASE", "on").strip().lower() in ("off", "0", "no", "false"):
            return None
        lock = self.path.with_name(self.path.name + ".lock")
        for _ in range(50):
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                try:
                    if self.clock() - lock.stat().st_mtime > 5:
                        lock.unlink()                         # left behind by a process that was killed
                        continue
                except OSError:
                    pass
                time.sleep(0.02)
        else:
            return None                                       # never block modelling because of the lock file
        try:
            held, now = self._read(), self.clock()
            if held and held.get("pid") != self.pid and _alive(held["pid"]) and (held.get("busy") or now - held.get("last", 0) < self.IDLE):
                return held
            since = held.get("since", now) if held.get("pid") == self.pid else now
            try:
                self._write({"pid": self.pid, "agent": agent, "tool": tool, "since": since, "last": now, "busy": True})
            except OSError:
                pass                                          # never block modelling because of the lease file
            return None
        finally:
            try:
                lock.unlink()
            except OSError:
                pass

    def done(self):
        held = self._read()
        if held.get("pid") == self.pid:
            try:
                self._write({**held, "last": self.clock(), "busy": False})
            except OSError:
                pass


class Job:
    def __init__(self, number, label):
        self.id, self.label, self.started, self.future, self.running = f"j{number}", label, time.monotonic(), None, None

    @property
    def seconds(self):
        return time.monotonic() - (self.running or self.started)


def _message(success, text, data=None):
    return {"success": success, "message": text, "error_code": 0 if success else 423, "error_name": "swSuccess" if success else "Busy",
            **({"data": data} if data else {})}


class Runtime:
    """around() gives a context manager that every native call runs in."""

    def __init__(self, lease=None, wait=WAIT, around=contextlib.nullcontext):
        self.around = around
        self.pool = ThreadPoolExecutor(1, "solidworks", initializer=_init_com)
        self.lease, self.wait, self.jobs, self.current, self._numbers = lease or Lease(), wait, OrderedDict(), None, itertools.count(1)

    def _run(self, job, work, agent):
        holder = self.lease.take(agent, job.label)
        if holder:
            return _message(False, f"[BUSY] 다른 프로그램({holder.get('agent') or '이름 없음'}, pid {holder['pid']})이 SolidWorks를 쓰는 중이에요: "
                                   f"{holder.get('tool')}, 마지막 호출 {time.time() - holder.get('last', 0):.0f}초 전. "
                                   f"끝난 뒤 다시 부르세요 ({self.lease.IDLE:.0f}초 동안 쓰지 않으면 자동으로 넘어와요).")
        self.current, job.running = job, time.monotonic()
        try:
            with self.around():
                return work()
        except Exception as exc:
            return {"success": False, "message": f"{job.label} error: {type(exc).__name__}: {exc}", "error_code": 999,
                    "error_name": "swUnknownError", "data": {"traceback": traceback.format_exc()[-1200:]}}
        finally:
            self.current = None
            self.lease.done()

    async def call(self, label, work, agent="", wait=None):
        """Run work() in the SolidWorks thread. Returns its result, or a [RUNNING] note with a job id."""
        job = Job(next(self._numbers), label)
        job.future = self.pool.submit(self._run, job, work, agent)
        done, _ = await asyncio.wait({asyncio.wrap_future(job.future)}, timeout=self.wait if wait is None else wait)
        if done:
            return job.future.result()
        if job.future.cancel():                               # it never got its turn
            now = self.current
            return _message(False, f"[BUSY] 앞선 작업 {now.id} ({now.label}, {now.seconds:.0f}초째)가 끝나지 않아 실행하지 않았어요. "
                                   f"job_result(job='{now.id}')로 먼저 결과를 받으세요." if now else "[BUSY] 다시 부르세요.")
        self.jobs[job.id] = job
        while len(self.jobs) > KEEP_JOBS:
            self.jobs.popitem(last=False)
        return self._pending(job)

    def _pending(self, job):
        return _message(True, f"[RUNNING] {job.label} 작업 {job.id}이 {job.seconds:.0f}초째 실행 중이에요. 다시 실행하지 말고 "
                              f"job_result(job='{job.id}')로 결과를 받으세요.", {"job": job.id, "state": "running"})

    async def result(self, job_id, wait=None):
        """Result of a job, waiting up to wait seconds for it."""
        job = self.jobs.get(str(job_id))
        if job is None:
            known = ", ".join(self.jobs) or "없음"
            return _message(False, f"작업 '{job_id}'가 없어요 (남아 있는 작업: {known}).")
        limit = self.wait if wait is None else max(0.0, min(float(wait), self.wait))
        done, _ = await asyncio.wait({asyncio.wrap_future(job.future)}, timeout=limit)
        if not done:
            return self._pending(job)
        return dict(job.future.result())                      # a copy: the caller takes the images out
