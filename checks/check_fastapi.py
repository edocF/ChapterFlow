"""FastAPI 接口验收：注入本地假 Agent，存储使用临时 SQLite。"""
import asyncio
import json
import tempfile
import unittest

import httpx

from chapterflow.api.app import create_app
from chapterflow.api.event_stream import stream_events
from chapterflow.api.schemas.turns import TurnView
from chapterflow.config import Config
from chapterflow.errors import UserFacingError
from chapterflow.runtime.runner import AgentRuntime


class FakeAgent:
    def __init__(self):
        self.entered=asyncio.Event()
        self.cancelled=False
        self.closed=False

    async def process_direct(self,content,session_key,*,on_progress=None):
        self.entered.set()
        if on_progress is not None:
            on_progress('model_started')
        if content=='wait':
            try: await asyncio.Event().wait()
            finally: self.cancelled=True
        if content=='fail': raise RuntimeError('private exception detail')
        if content=='safe-fail': raise UserFacingError('Explicitly reset the expired sandbox')
        if content=='flood':
            for i in range(400):
                if on_progress is not None:
                    on_progress('message',text=str(i))
        return f'完整回复：{content}\n会话：{session_key}'

    async def resume_direct(self,session_key,*,on_progress=None):
        return await self.process_direct('resumed',session_key,on_progress=on_progress)

    async def close(self): self.closed=True


class ApiChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.agent=FakeAgent()
        self.runtime=AgentRuntime(self.agent)
        self.storage=tempfile.TemporaryDirectory()
        self.app=create_app(runtime=self.runtime,max_retained_turns=2,config=Config(storage={"root": self.storage.name},_env_file=None))
        self.life=self.app.router.lifespan_context(self.app)
        await self.life.__aenter__()
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://127.0.0.1')

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.life.__aexit__(None,None,None)
        self.storage.cleanup()

    async def start(self,message='hello',session='api:a',**kwargs):
        response=await self.client.post('/turns',json={'message':message,'session_key':session,**kwargs})
        self.assertEqual(response.status_code,202,response.text)
        return response.json()['turn_id']

    async def finished(self,ident):
        for _ in range(100):
            response=await self.client.get('/turns/'+ident)
            self.assertEqual(response.status_code,200)
            data=response.json()
            if data['status']!='running': return data
            await asyncio.sleep(.01)
        self.fail('Turn did not finish')

    async def test_start_result_and_sse_replay(self):
        self.assertEqual((await self.client.get('/health')).json(),{'status':'ok'})
        ident=await self.start('你好')
        data=await self.finished(ident)
        self.assertEqual(data['status'],'completed')
        self.assertEqual(data['result'],'完整回复：你好\n会话：api:a')
        first=await self.client.get(f'/turns/{ident}/events')
        self.assertIn('text/event-stream',first.headers['content-type'])
        self.assertIn('event: turn_started',first.text)
        self.assertIn('event: turn_finished',first.text)
        repeated=await self.client.get(f'/turns/{ident}/events',headers={'Last-Event-ID':'0'})
        self.assertNotIn('event: turn_started',repeated.text)
        self.assertIn('event: turn_finished',repeated.text)
        self.assertEqual((await self.client.get('/turns')).json()[0]['turn_id'],ident)

    async def test_busy_cancel_stale_id_and_next_turn(self):
        first=await self.start('wait')
        await self.agent.entered.wait()
        busy=await self.client.post('/turns',json={'session_key':'other','message':'hello'})
        self.assertEqual(busy.status_code,409)
        response=await self.client.post(f'/turns/{first}/cancel')
        self.assertTrue(response.json()['cancelled'])
        self.assertEqual(response.json()['turn']['status'],'cancelled')
        self.assertTrue(self.agent.cancelled)
        self.agent.entered.clear()
        second=await self.start('wait')
        await self.agent.entered.wait()
        stale=await self.client.post(f'/turns/{first}/cancel')
        self.assertFalse(stale.json()['cancelled'])
        self.assertEqual((await self.client.get('/turns/'+second)).json()['status'],'running')
        await self.client.post(f'/turns/{second}/cancel')

    async def test_validation_missing_and_failed_turn(self):
        for payload in ({'message':'','session_key':'a'},{'message':'x','session_key':''},
                        {'message':'x','session_key':'a','resume':True},
                        {'session_key':'a'},{'message':'x','session_key':'a','unknown':1}):
            response=await self.client.post('/turns',json=payload)
            self.assertEqual(response.status_code,422,response.text)
        self.assertEqual((await self.client.get('/turns/missing')).status_code,404)
        ident=await self.start('fail')
        data=await self.finished(ident)
        self.assertEqual(data['status'],'failed')
        self.assertNotIn('private exception detail',data['error'])
        ident=await self.start('safe-fail')
        self.assertIn('reset',(await self.finished(ident))['error'])
        ident=await self.start(None,resume=True)
        self.assertIn('resumed',(await self.finished(ident))['result'])

    async def test_history_capacity_gaps_and_cursor_validation(self):
        first=await self.start();await self.finished(first)
        second=await self.start('second');await self.finished(second)
        third=await self.start('flood');await self.finished(third)
        self.assertEqual((await self.client.get('/turns/'+first)).status_code,404)
        self.assertEqual(len((await self.client.get('/turns')).json()),2)
        response=await self.client.get(f'/turns/{third}/events')
        self.assertIn('event: stream_gap',response.text)
        self.assertIn('event: turn_started',response.text)
        self.assertIn('event: turn_finished',response.text)
        self.assertEqual((await self.client.get(f'/turns/{third}/events',headers={'Last-Event-ID':'bad'})).status_code,422)

    async def test_local_host_and_origin_boundaries(self):
        response=await self.client.post('/turns',json={'message':'hello','session_key':'a'},headers={'Origin':'https://other.example'})
        self.assertEqual(response.status_code,403)
        self.assertIsNone(self.runtime.active_turn)
        self.assertEqual((await self.client.get('/health',headers={'Host':'other.example'})).status_code,400)
        self.assertEqual((await self.client.get('/health',headers={'Origin':'http://127.0.0.1'})).status_code,200)

    async def test_shutdown_cancels_active_work_and_closes_agent(self):
        await self.start('wait')
        await self.agent.entered.wait()
        await self.life.__aexit__(None,None,None)
        self.assertTrue(self.agent.cancelled and self.agent.closed)


class EventStreamChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.agent=FakeAgent()
        self.runtime=AgentRuntime(self.agent)
        self.addAsyncCleanup(self.runtime.close)

    async def test_disconnected_subscriber_does_not_cancel_work(self):
        turn=self.runtime.start('wait','record:a')
        stream=stream_events(turn)
        await anext(stream)
        await self.agent.entered.wait()
        await stream.aclose()
        self.assertFalse(turn.done)
        await self.runtime.cancel(turn.id)
        await turn.wait()
        self.assertTrue(turn.done)
        self.assertEqual(TurnView.from_turn(turn).status,'cancelled')
        replay=''.join([frame async for frame in stream_events(turn)])
        self.assertIn('event: turn_started',replay)
        self.assertIn('event: turn_finished',replay)

    async def test_turn_owns_result_and_allows_independent_replay_readers(self):
        turn=self.runtime.start('你好','record:a')
        await turn.wait()
        self.assertTrue(turn.done)
        self.assertEqual(TurnView.from_turn(turn).result,'完整回复：你好\n会话：record:a')
        async def replay():
            return ''.join([frame async for frame in stream_events(turn,after=0)])
        first,second=await asyncio.gather(replay(),replay())
        self.assertEqual(first,second)
        self.assertNotIn('event: turn_started',first)
        self.assertIn('event: turn_finished',first)

    async def test_heartbeat_and_disconnect_only_close_subscription(self):
        turn=self.runtime.start('wait','heartbeat:a')
        stream=stream_events(turn,heartbeat_seconds=.01)
        self.assertEqual(await anext(stream),': connected\n\n')
        async def next_event():
            while True:
                frame=await anext(stream)
                if 'event:' in frame:
                    return frame
        self.assertIn('event: turn_started',await asyncio.wait_for(next_event(),2))
        self.assertIn('event: model_started',await asyncio.wait_for(next_event(),2))
        self.assertEqual(await asyncio.wait_for(anext(stream),1),': keep-alive\n\n')
        await stream.aclose()
        self.assertFalse(turn.done)
        await self.runtime.cancel(turn.id)
        replay=''.join([frame async for frame in stream_events(turn,after=1)])
        self.assertIn('event: turn_finished',replay)

    async def test_subscription_receives_terminal_after_multiple_heartbeats(self):
        turn=self.runtime.start('wait','heartbeat:b')
        stream=stream_events(turn,after=1,heartbeat_seconds=.01)
        await anext(stream)
        self.assertEqual(await asyncio.wait_for(anext(stream),2),': keep-alive\n\n')
        self.assertEqual(await asyncio.wait_for(anext(stream),2),': keep-alive\n\n')
        await self.runtime.cancel(turn.id)
        remaining=''.join([frame async for frame in stream])
        self.assertIn('event: turn_finished',remaining)


if __name__=='__main__': unittest.main(verbosity=2)
