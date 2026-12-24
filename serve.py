"""PLE v1 container entry. One private session for each WebSocket."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from smater_rplm.ple_transport import MAX_FRAME, Cancelled, PLEClient


async def handle(ws, run=None):
    client = PLEClient(ws)
    try:
        if run is None:
            from smater_rplm.autonomous import run_ple as run
        with TemporaryDirectory(prefix="smater-") as folder:
            await run(client, Path(folder))
        if not client.finished and not client.cancelled:
            await client.error("Session ended without an approved deliverable")
    except (Cancelled, ConnectionClosed):
        return
    except Exception as exc:
        # Errors may contain private task content or credentials.
        if not client.finished and not client.cancelled:
            try:
                await client.error(f"Session stopped ({type(exc).__name__})")
            except ConnectionClosed:
                pass


async def main():
    port = int(os.environ["PORT"])
    async with serve(handle, "0.0.0.0", port, max_size=MAX_FRAME,
                     compression=None, ping_interval=None):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
