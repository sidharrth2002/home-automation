"""Home Assistant's websocket API: authenticate, call, and the subscribed events. Shared by every service."""
import asyncio
import json

import websockets

from .env import ha_ws


class HA:
    def __init__(self, ws, token):
        self.ws, self.token, self._id, self._pending = ws, token, 0, {}

    @classmethod
    async def connect(cls, token):
        ws = await websockets.connect(ha_ws(), max_size=None)
        await ws.recv()  # auth_required
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await ws.recv())["type"] != "auth_ok":
            raise RuntimeError("Home Assistant rejected the token")
        return cls(ws, token)

    async def call(self, **msg):
        self._id += 1
        fut = asyncio.get_running_loop().create_future()
        self._pending[self._id] = fut
        await self.ws.send(json.dumps({"id": self._id, **msg}))
        return await asyncio.wait_for(fut, 10)

    async def events(self):
        """Dispatch results to pending calls and yield subscribed events."""
        async for raw in self.ws:
            m = json.loads(raw)
            if m.get("type") == "result" and m["id"] in self._pending:
                fut = self._pending.pop(m["id"])
                if fut.done():
                    continue  # the caller already timed out
                if m.get("success"):
                    fut.set_result(m.get("result"))
                else:
                    fut.set_exception(RuntimeError(m.get("error")))
            elif m.get("type") == "event":
                yield m["event"]

    async def service(self, domain, service, entity_id, **data):
        return await self.call(type="call_service", domain=domain, service=service,
                               service_data=data, target={"entity_id": entity_id})
