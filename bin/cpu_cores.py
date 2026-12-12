#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Whether every CPU core of this Mac takes work (brunna doctor).

Seen on 12-12, and on 12-01..04 before it: a Mac's performance cores stopped taking work until the machine restarted.
They sat at 0% while the efficiency cores ran everything, so the whole machine ran several times slower (the full test
tier ran out of its 30 minutes) while looking idle. Nothing reports that state, so doctor looks for it: it offers one
busy process per core for a moment and reads each core's busy share from the kernel (mach host_processor_info, no
root). A core that takes none of the work is reported. No cause is claimed; restarting the machine is what fixed it.

A process held at background priority (darwin background, or a QoS clamp at background or below) is kept off the
performance cores on purpose and would see the same picture on a healthy machine. Under it nothing is judged and the
check says why; doctor never lifts its own priority to get round that.

macOS only: the state was seen there, and the counters come from mach. Elsewhere check() returns None (no row).

    bin/py bin/cpu_cores.py     # the check's result as JSON
"""
import ctypes
import ctypes.util
import json
import subprocess
import sys
import time

BUSY_FLOOR = 0.05     # a core busy less than this while every core was offered work took none of it
WARMUP = 0.25         # seconds for the workers to start before the window opens
WINDOW = 0.5          # seconds the cores are read over

PRIO_DARWIN_PROCESS = 4
QOS_BACKGROUND = 0x09                  # QOS_CLASS_BACKGROUND; MAINTENANCE (0x05) is below it, UNSPECIFIED is 0
PROCESSOR_CPU_LOAD_INFO = 2
CPU_STATES = 4                         # user, system, idle, nice


def _libc():
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    libc.qos_class_self.restype = ctypes.c_uint
    return libc


def held(darwin_bg: int, qos: int) -> str | None:
    """Why this process can't judge the cores (it is kept off the performance cores itself), or None."""
    if darwin_bg == 1:
        return "darwin background"
    if 0 < qos <= QOS_BACKGROUND:
        return f"QoS {qos:#x}"
    return None


def idle(busy: list[float]) -> list[int]:
    """The cores that took no work while one busy process per core was offered."""
    return [i for i, b in enumerate(busy) if b < BUSY_FLOOR]


def ticks(libc) -> list[tuple[int, int]]:
    """Each core's (busy, total) ticks since boot."""
    n, info, count = ctypes.c_uint(), ctypes.POINTER(ctypes.c_int)(), ctypes.c_uint()
    r = libc.host_processor_info(libc.mach_host_self(), PROCESSOR_CPU_LOAD_INFO, ctypes.byref(n), ctypes.byref(info),
                                 ctypes.byref(count))
    if r != 0:
        raise OSError(f"host_processor_info: {r}")
    try:
        out = []
        for i in range(n.value):
            user, system, idle_, nice = (info[i * CPU_STATES + j] for j in range(CPU_STATES))
            out.append((user + system + nice, user + system + idle_ + nice))
        return out
    finally:
        libc.vm_deallocate(libc.mach_task_self(), ctypes.cast(info, ctypes.c_void_p),
                           ctypes.c_size_t(count.value * ctypes.sizeof(ctypes.c_int)))


def busy_between(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> list[float]:
    return [(b1 - a1) / (t2 - t1) if t2 > t1 else 0.0 for (a1, t1), (b1, t2) in zip(a, b)]


def probe(libc) -> list[float]:
    """Each core's busy share while one busy process per core runs."""
    cores = len(ticks(libc))
    spin = f"import time\nend = time.monotonic() + {WARMUP + WINDOW + 0.3}\nwhile time.monotonic() < end: pass"
    workers = []
    try:
        for _ in range(cores):
            workers.append(subprocess.Popen([sys.executable, "-I", "-S", "-c", spin],
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL))
        time.sleep(WARMUP)
        a = ticks(libc)
        time.sleep(WINDOW)
        return busy_between(a, ticks(libc))
    finally:
        for w in workers:
            w.kill()
            w.wait()


def check() -> dict | None:
    """None off macOS; {"held": why} when this process is at background priority; {"error": …} when the kernel's
    counters can't be read; otherwise {"cores": n, "idle": [core, …]}. Never raises."""
    if sys.platform != "darwin":
        return None
    try:
        libc = _libc()
        if (why := held(libc.getpriority(PRIO_DARWIN_PROCESS, 0), libc.qos_class_self())):
            return {"held": why}
        busy = probe(libc)
        return {"cores": len(busy), "idle": idle(busy)}
    except Exception as e:   # noqa: BLE001 (a doctor row, never a traceback)
        return {"error": str(e)[:200]}


if __name__ == "__main__":
    print(json.dumps(check()))
