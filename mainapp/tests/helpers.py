"""Shared helpers for the main application test suite."""


async def collect_streaming_response(response):
    return b"".join([chunk async for chunk in response.streaming_content]).decode()
