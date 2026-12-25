"""Thread-safe process-local Channels layer used by single-machine GAF."""

import asyncio
import contextlib
import logging
import threading

from asgiref.sync import async_to_sync

from config.channel_layer import ThreadSafeInMemoryChannelLayer


def test_group_send_from_multiple_threads_reaches_main_loop_receiver():
    layer = ThreadSafeInMemoryChannelLayer()

    async def scenario():
        channel = await layer.new_channel()
        await layer.group_add("workers", channel)

        async def collect(count: int):
            return [await layer.receive(channel) for _ in range(count)]

        receiver = asyncio.create_task(collect(20))
        errors: list[BaseException] = []

        def send(start: int) -> None:
            try:
                for sequence in range(start, start + 10):
                    async_to_sync(layer.group_send)(
                        "workers",
                        {"type": "task.assign", "sequence": sequence},
                    )
            except BaseException as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [
            threading.Thread(target=send, args=(0,)),
            threading.Thread(target=send, args=(10,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        messages = await asyncio.wait_for(receiver, timeout=5)
        return errors, messages

    errors, messages = asyncio.run(scenario())

    assert errors == []
    assert sorted(message["sequence"] for message in messages) == list(range(20))


def test_receive_can_be_cancelled_without_finishing_the_layer():
    layer = ThreadSafeInMemoryChannelLayer()

    async def scenario():
        channel = await layer.new_channel()
        waiting = asyncio.create_task(layer.receive(channel))
        await asyncio.sleep(0)
        waiting.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await waiting

        await layer.send(channel, {"type": "after.cancel"})
        return await asyncio.wait_for(layer.receive(channel), timeout=2)

    assert asyncio.run(scenario()) == {"type": "after.cancel"}


def test_file_log_handler_broadcasts_from_running_event_loop(tmp_path, monkeypatch):
    from gaf_core.handlers import FileLogHandler

    layer = ThreadSafeInMemoryChannelLayer()
    monkeypatch.setattr(
        "channels.layers.get_channel_layer",
        lambda *args, **kwargs: layer,
    )
    monkeypatch.setattr(FileLogHandler, "_broadcast_disabled_until", 0.0)
    monkeypatch.setattr(FileLogHandler, "_broadcast_retry_interval", 60.0)

    async def scenario():
        channel = await layer.new_channel()
        await layer.group_add("logs", channel)
        receiver = asyncio.create_task(layer.receive(channel))
        await asyncio.sleep(0)

        handler = FileLogHandler(debug_dir=str(tmp_path))
        record = logging.LogRecord(
            "gaf.async-test",
            logging.INFO,
            __file__,
            1,
            "logged inside an event loop",
            (),
            None,
        )
        handler.emit(record)
        return await asyncio.wait_for(receiver, timeout=2)

    message = asyncio.run(scenario())

    assert message["type"] == "log.entry"
    assert message["payload"]["source"] == "gaf.async-test"
    assert message["payload"]["message"] == "logged inside an event loop"
