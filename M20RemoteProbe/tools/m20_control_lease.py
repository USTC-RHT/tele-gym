"""Process-level exclusivity across deployment folders and legacy dog tools."""
from contextlib import ExitStack, contextmanager
import fcntl
from pathlib import Path


@contextmanager
def controller_lease(extra_paths=(), global_path="/tmp/m20-aos-command.lock"):
    paths = [global_path, ".m20_posture_test.lock", *extra_paths]
    seen = set()
    with ExitStack() as stack:
        for path in paths:
            resolved = str(Path(path).resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            handle = stack.enter_context(open(resolved, "a"))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("已有机器狗控制进程持有锁："+resolved)
        yield
