"""Spawning a provider's child process so that no cancellation cuts the spawn short.

asyncio.create_subprocess_exec forks the child first and connects its pipes after. Cancelled in between, it closes the
transport, which SIGKILLs a child that still runs, or reaps one that has already exited behind the child watcher's back
(which then warns that the exit status was already read, and reports 255). So the spawn runs in a task of its own,
which a cancelled caller leaves running, and the child is adopted all the same.
"""
import asyncio
from collections.abc import Callable, Sequence
from typing import Any

Process = asyncio.subprocess.Process


class ShieldedSpawn:
    """asyncio.create_subprocess_exec(*argv, **options), in a task of its own that starts at once (built inside the
    running loop).

    adopt(proc) runs inside that task as soon as the child is spawned, so a spawn that has ended has either adopted its
    child or failed. result() awaits the task shielded. When its caller is cancelled first, the spawn goes on, and once
    adopted the child also goes to abandon(proc), which should make it exit on its own; a spawn that fails then ends
    quietly, since nobody waits for it. failed() runs inside the task when the spawn fails, whether or not anyone still
    waits for it: no child runs then.
    """

    def __init__(self, argv: Sequence[str], *, adopt: Callable[[Process], None], abandon: Callable[[Process], None],
                 failed: Callable[[], None] | None = None, **options: Any) -> None:
        self._adopt = adopt
        self._abandon = abandon
        self._failed = failed
        self._abandoned = False
        self._task = asyncio.get_running_loop().create_task(self._spawn(list(argv), options))

    @property
    def pending(self) -> bool:
        """Whether the spawn hasn't ended yet."""
        return not self._task.done()

    async def result(self) -> Process:
        """Wait for the spawn and return the adopted child. A failed spawn raises its error (OSError and the like).

        A cancel leaves the spawn running, and its child goes to abandon once adopted.
        """
        try:
            return await asyncio.shield(self._task)
        except asyncio.CancelledError:
            self._give_up()
            raise

    async def wait(self) -> None:
        """Wait until the spawn has ended, with its child adopted or none spawned. A cancel leaves the spawn running."""
        if not self._task.done():
            await asyncio.wait([self._task])

    def _give_up(self) -> None:
        if self._abandoned:
            return
        self._abandoned = True
        # Done already: then the child was adopted before the cancel came, or the spawn failed (its error is read here,
        # so that it isn't logged as never retrieved).
        if self._task.done() and not self._task.cancelled() and self._task.exception() is None:
            self._abandon(self._task.result())

    async def _spawn(self, argv: list[str], options: dict[str, Any]) -> Process | None:
        try:
            proc = await asyncio.create_subprocess_exec(*argv, **options)
        except BaseException as e:
            if self._failed is not None:
                self._failed()
            # Nobody waits for an abandoned spawn, so its failure ends here: raised, asyncio.shield would log it.
            if self._abandoned and not isinstance(e, asyncio.CancelledError):
                return None
            raise
        self._adopt(proc)
        if self._abandoned:
            self._abandon(proc)
        return proc
