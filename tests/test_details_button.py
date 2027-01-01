"""The Details button of an alert, from the Telegram button press to the answer: fake Telegram API, fake model, no lab."""
import asyncio, os, sqlite3, sys, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from _toy import toy_tools
from pve_assistant import gate as G
from pve_assistant.telegram import Telegram
try:
    from pve_assistant import service
except ModuleNotFoundError as e:          # the service needs the MCP SDK (uvicorn, starlette); CI installs it
    service, MISSING = None, str(e)

CHAT, ALERT = "42", 7


def press(data, ask, chat=CHAT):
    """Press one button and wait for everything it starts. Returns (questions asked, Telegram API calls)."""
    if service is None:
        raise unittest.SkipTest(f"needs the MCP SDK: {MISSING}")
    questions, calls = [], []

    async def fake_ask(text, **_kw):
        questions.append(text)
        return ask(text)

    async def fake_api(method, params=None, timeout=60):
        calls.append((method, params))
        return {"result": {"message_id": 100 + len(calls)}}

    async def go():
        db = sqlite3.connect(":memory:")
        agent = types.SimpleNamespace(ask=fake_ask, last_tools=[], dry_run=False, audit=types.SimpleNamespace(db=db))
        svc = service.Service.__new__(service.Service)
        svc.agent, svc.reg = agent, types.SimpleNamespace(failures={}, tools={})
        svc.lock, svc.waiting, svc.memory, svc.infra_errors, svc.served = asyncio.Lock(), 0, {}, 0, 0
        svc.alerts, svc.log = None, service.log
        svc.tg = Telegram("token", CHAT, svc.telegram_handler, lambda _m: None, svc.alert_callback)
        svc.tg.api = fake_api
        await svc.tg._handle_callback({"callback_query": {"id": "cb1", "data": data, "message": {"message_id": ALERT, "chat": {"id": int(chat)}}}})
        rest = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.wait_for(asyncio.gather(*rest), 5)
        assert svc.memory == {}, "a button press must not become part of the owner's conversation"

    asyncio.run(go())
    return questions, calls


def sent(calls):
    return [p for m, p in calls if m == "sendMessage"]


def test_details_asks_about_that_event_and_replies_to_the_alert():
    questions, calls = press("why:4321", lambda _q: "The disk of web01 is 95% full. Check /var/log first.")
    assert len(questions) == 1 and "event id 4321" in questions[0], questions
    (toast,) = [p for m, p in calls if m == "answerCallbackQuery"]
    assert toast == {"callback_query_id": "cb1", "text": "Looking into it..."}
    (answer,) = sent(calls)
    assert answer["text"].startswith("The disk of web01") and answer["reply_parameters"]["message_id"] == ALERT


def test_details_failure_is_said_not_swallowed():
    def broken(_q):
        raise RuntimeError("model gone")
    _, calls = press("why:4321", broken)
    (answer,) = sent(calls)
    assert "could not answer" in answer["text"] and answer["reply_parameters"]["message_id"] == ALERT


def test_details_ignores_other_chats_and_bad_event_ids():
    for data, chat in (("why:4321", "666"), ("why:1; drop", CHAT), ("why:", CHAT), ("nope:4321", CHAT)):
        questions, calls = press(data, lambda _q: "should not happen", chat)
        assert not questions and not sent(calls), (data, chat)


def test_details_question_reads_zabbix_and_offers_no_change():
    questions, _ = press("why:4321", lambda _q: "ok")
    tools = toy_tools()
    picked, hinted, action = G.Gate(tools).select(questions[0])
    assert hinted == ["zabbix"] and not action
    assert "problem_get" in picked and all(tools[k].read_only for k in picked), picked
