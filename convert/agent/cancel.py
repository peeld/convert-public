"""Cancel a running tool: a CancelScope holds the cancel flag and the processes the call started.

Cancelling sets the flag and terminates those processes (ffmpeg stops at once). The job queue in
engine/jobs.py does the same thing for the Qt app. Pass a scope to trial.run_trial to be able to
stop that run from another thread.
"""
import threading


class CancelScope:
    def __init__(self):
        self.event = threading.Event()
        self._procs = []
        self._lock = threading.Lock()

    @property
    def cancelled(self):
        return self.event.is_set()

    def track(self, proc):
        """Register a child process. Terminated at once if the scope is already cancelled."""
        with self._lock:
            self._procs.append(proc)
        if self.event.is_set():
            _terminate(proc)

    def cancel(self):
        self.event.set()
        with self._lock:
            procs = list(self._procs)
        for proc in procs:
            _terminate(proc)


def _terminate(proc):
    try:
        if proc.poll() is None:
            proc.terminate()
    except OSError:
        pass
