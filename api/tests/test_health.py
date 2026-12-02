import asyncio
import unittest

import anyio
import httpx
from fastapi import FastAPI

from app.routers import health


class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_health_responds_when_worker_pool_is_full(self):
        app = FastAPI()
        app.include_router(health.router)
        # A saturated sync endpoint pool must not block this cheap cached check.
        limiter = anyio.to_thread.current_default_thread_limiter()
        old_tokens = limiter.total_tokens
        limiter.total_tokens = 1
        worker = object()
        await limiter.acquire_on_behalf_of(worker)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test") as client:
                try:
                    response = await asyncio.wait_for(client.get("/health"), 0.3)
                except TimeoutError:
                    self.fail("Health check waited for a saturated worker pool")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "ok")
        finally:
            limiter.release_on_behalf_of(worker)
            limiter.total_tokens = old_tokens
