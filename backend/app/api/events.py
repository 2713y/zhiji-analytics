import asyncio
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from backend.app.core.events import event_bus

router = APIRouter(prefix="/api/v1/events", tags=["events"])
HEARTBEAT_SECONDS = 15.0


@router.get("/stream")
async def events_stream(request: Request) -> StreamingResponse:
    subscription = event_bus.subscribe()

    async def generate() -> AsyncGenerator[str, None]:
        get_task = asyncio.create_task(asyncio.to_thread(subscription.get))
        try:
            yield ": connected\n\n"
            while not await request.is_disconnected():
                done, _ = await asyncio.wait({get_task}, timeout=HEARTBEAT_SECONDS)
                if not done:
                    yield ": heartbeat\n\n"
                    continue
                event = get_task.result()
                if event is None:
                    break
                yield event.to_sse()
                get_task = asyncio.create_task(asyncio.to_thread(subscription.get))
        finally:
            subscription.close()
            if not get_task.done():
                await get_task

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
