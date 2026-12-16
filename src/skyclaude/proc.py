"""Stop a helper process."""
from __future__ import annotations


async def end(proc) -> None:
    """Stop it, wait for it and close its pipes. Windows complains at the end about pipes that stay open."""
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.wait()
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        transport.close()
