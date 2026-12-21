"""The brain over the real Voqalize wire, driven by the SDK's conformance driver."""

import pytest

from app.brain import CoPilotBrain
from app.store import Store
from voqalize.conformance import DirectConnection, VoqalizeDriver, brain_server


@pytest.mark.asyncio
async def test_driver_call_greets_starts_trip_and_sends_route():
    store = Store()
    async with brain_server(lambda: CoPilotBrain(store), allow_unverified=True) as srv:
        driver = VoqalizeDriver(DirectConnection(srv.url, "s1", token=None), session_id="s1")
        await driver.open()
        greeting = await driver.start_session(init={"role": "driver", "truck_id": "T2", "lang": "hi"})
        assert greeting is not None and "नमस्ते" in greeting.text
        # The brain set both language legs before greeting.
        assert driver.requests, "expected a configure request"
        turn = await driver.user_says("सफ़र शुरू करो", language="hi")
        assert "सफ़र शुरू" in turn.text
        cmds = await driver.collect_ui_commands(min_count=2)
        assert any(c["command"] == "show_route" for c in cmds)
        turn = await driver.user_says("speak in English", language="en")
        assert "English" in turn.text
        await driver.end_session()
        await driver.aclose()


@pytest.mark.asyncio
async def test_manager_call():
    store = Store()
    async with brain_server(lambda: CoPilotBrain(store), allow_unverified=True) as srv:
        driver = VoqalizeDriver(DirectConnection(srv.url, "s2", token=None), session_id="s2")
        await driver.open()
        await driver.start_session(init={"role": "manager", "lang": "en"})
        turn = await driver.user_says("which trucks had warnings", language="en")
        assert "warnings" in turn.text
        cmds = await driver.collect_ui_commands(min_count=1)
        assert any(c["command"] == "fleet_filter" for c in cmds)
        await driver.end_session()
        await driver.aclose()
