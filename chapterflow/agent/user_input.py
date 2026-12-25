"""Checkpoint 提问边界：读状态、幂等保存、只恢复到下一模型调用之前。

写入口由调用方持有 SessionGuard；不拥有额外连接、表或执行队列。
"""

import hashlib
import json
from dataclasses import dataclass

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command, StateSnapshot

from chapterflow.agent.state import MODEL_ENTRY_NODE
from chapterflow.agent.tools.ask_user import AnswerInput, UserInputError


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def answer_hash(answers):
    return hashlib.sha256(canonical(answers).encode("utf-8")).hexdigest()


def receipt_meta(message):
    return message.additional_kwargs.get("user_input", {}) if isinstance(message, ToolMessage) else {}


@dataclass(frozen=True)
class InputState:
    snapshot: StateSnapshot
    question: dict | None
    interrupted: dict | None
    saved_reply: dict | None
    pending: bool


class UserInput:
    def __init__(self, agent, *, session_prefix=None):
        self.agent = agent
        self.session_prefix = session_prefix

    def enabled_for(self, session):
        return self.session_prefix is None or session.startswith(self.session_prefix)

    @staticmethod
    def current_request(info):
        if info.interrupted:
            return info.interrupted["request_id"]
        messages = info.snapshot.values.get("messages", [])
        meta = receipt_meta(messages[-1]) if messages else {}
        return meta.get("request_id") if info.snapshot.next == (MODEL_ENTRY_NODE,) and meta.get("status") == "answered" else None

    async def inspect(self, session):
        config = self.agent._run_config(session)
        snapshot = await self.agent.graph.aget_state(config)
        interrupted = next((dict(i.value, request_id=i.id) for i in snapshot.interrupts
                            if isinstance(i.value, dict) and i.value.get("kind") == "ask_user"), None)
        reply = None
        raw = await self.agent.checkpointer.aget_tuple(config) if interrupted else None
        if interrupted and raw:
            task_ids = {t.id for t in snapshot.tasks if t.name == "tools"}
            for task_id, channel, values in raw.pending_writes or []:
                if task_id in task_ids and channel == "__resume__":
                    for value in values if isinstance(values, list) else [values]:
                        if isinstance(value, dict) and value.get("request_id") == interrupted["request_id"]:
                            reply = value
            # Projected messages can already include a completed node's pending writes.
            for message in snapshot.values.get("messages", []):
                meta = receipt_meta(message)
                if meta.get("request_id") == interrupted["request_id"] and meta.get("status") == "answered":
                    reply = {"request_id": interrupted["request_id"], **json.loads(message.content)}
        return InputState(snapshot, interrupted if reply is None else None, interrupted, reply,
                          bool(snapshot.next) or interrupted is not None)

    async def stabilize(self, session, info=None):
        info = info or await self.inspect(session)
        if info.saved_reply is None:
            return info
        # None reuses already durable resume input / successful node writes. Never
        # re-inject Command here. Both stops prevent crossing the model boundary.
        await self.agent.graph.ainvoke(None, self.agent._run_config(session), durability="sync",
                                      interrupt_after=["tools"], interrupt_before=[self.agent._model_entry_node])
        stable = await self.inspect(session)
        raw = await self.agent.checkpointer.aget_tuple(self.agent._run_config(session))
        rid = info.saved_reply["request_id"]
        saved = raw is not None and any(receipt_meta(m).get("request_id") == rid and receipt_meta(m).get("status") == "answered"
                                       for m in raw.checkpoint["channel_values"].get("messages", []))
        if stable.interrupted is not None or stable.snapshot.next != (self.agent._model_entry_node,) or not saved:
            raise UserInputError("answer_not_stable")
        return stable

    async def save(self, session, request_id, answers):
        answers = AnswerInput(answers=answers).model_dump()["answers"]
        info = await self.inspect(session)
        existing = next((m for m in reversed(info.snapshot.values.get("messages", []))
                         if receipt_meta(m).get("request_id") == request_id), None)
        if existing is not None:
            meta = receipt_meta(existing)
            if meta.get("status") != "answered":
                raise UserInputError("question_closed")
            if meta.get("answer_hash") != answer_hash(answers):
                raise UserInputError("answer_conflict")
            if info.interrupted and info.interrupted["request_id"] == request_id:
                await self.stabilize(session, info)
            return {"request_id": request_id, "saved": True, "replayed": True}
        if not info.interrupted or info.interrupted["request_id"] != request_id:
            raise UserInputError("question_closed")
        if set(answers) != {q["id"] for q in info.interrupted["questions"]}:
            raise UserInputError("invalid_answers")
        if info.saved_reply:
            if answer_hash(info.saved_reply["answers"]) != answer_hash(answers):
                raise UserInputError("answer_conflict")
            await self.stabilize(session, info)
            return {"request_id": request_id, "saved": True, "replayed": True}
        reply = {"request_id": request_id, "answers": answers}
        await self.agent.graph.ainvoke(Command(resume={request_id: reply}), self.agent._run_config(session),
                                      durability="sync", interrupt_after=["tools"], interrupt_before=[self.agent._model_entry_node])
        # Verify the raw checkpoint, not merely a projected ToolMessage.
        stable = await self.inspect(session)
        raw = await self.agent.checkpointer.aget_tuple(self.agent._run_config(session))
        if raw is None or stable.interrupted is not None or stable.snapshot.next != (self.agent._model_entry_node,) or not any(
            receipt_meta(m).get("request_id") == request_id and receipt_meta(m).get("answer_hash") == answer_hash(answers)
            for m in raw.checkpoint["channel_values"].get("messages", [])
        ):
            raise UserInputError("answer_not_stable")
        return {"request_id": request_id, "saved": True, "replayed": False}

    async def cancel(self, session, request_id):
        info = await self.inspect(session)
        current = info.interrupted
        messages = info.snapshot.values.get("messages", [])
        existing = next((m for m in reversed(messages) if receipt_meta(m).get("request_id") == request_id), None)
        if existing is not None and receipt_meta(existing).get("status") == "cancelled":
            return {"request_id": request_id, "cancelled": True}
        if not current or current["request_id"] != request_id:
            # A saved answer may still be waiting for explicit continuation.
            if not (existing and info.snapshot.next == (self.agent._model_entry_node,) and messages[-1] == existing):
                raise UserInputError("question_closed")
        if current is not None:
            call_id = current["tool_call_id"]
        else:
            assert existing is not None
            call_id = existing.tool_call_id
        receipt = ToolMessage(content=existing.content if existing else "Question cancelled by user.",
                              name="ask_user", tool_call_id=call_id, id=existing.id if existing else None,
                              additional_kwargs={"user_input": {"request_id": request_id, "status": "cancelled"}})
        await self.agent.graph.aupdate_state(self.agent._run_config(session),
                                            {"messages": [receipt, AIMessage(content="Task ended by user.")]}, as_node=self.agent._terminal_node)
        return {"request_id": request_id, "cancelled": True}

    @staticmethod
    def history(info):
        messages = info.snapshot.values.get("messages", [])
        latest_ai = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), None)
        result = {}
        for index, message in enumerate(messages):
            if not isinstance(message, AIMessage) or not message.tool_calls:
                continue
            questions = [call for call in message.tool_calls if call["name"] == "ask_user"]
            if not questions:
                continue
            # Providers may reuse a call ID in a later model message. Pair only
            # with the receipts immediately following THIS message.
            receipts = {}
            for pos in range(index + 1, len(messages)):
                following = messages[pos]
                if not isinstance(following, ToolMessage):
                    break
                if receipt_meta(following):
                    receipts[following.tool_call_id] = following
            for call in questions:
                receipt = receipts.get(call["id"])
                active = info.interrupted if index == latest_ai and info.interrupted and info.interrupted["tool_call_id"] == call["id"] else None
                if not receipt and not active:
                    continue  # Rejected/invalid calls are ordinary tool errors.
                meta = receipt_meta(receipt) if receipt else {}
                answered = meta.get("status") == "answered" or active and info.saved_reply is not None
                status = meta.get("status", "answered" if answered else "waiting")
                answers = json.loads(receipt.content)["answers"] if receipt and status == "answered" else (
                    info.saved_reply["answers"] if active and info.saved_reply else None)
                request_id = meta.get("request_id")
                if request_id is None:
                    assert active is not None
                    request_id = active["request_id"]
                result[message.id] = {"kind": "question", "message_id": message.id, "request_id": request_id,
                                      "questions": call["args"]["questions"], "status": status, "answers": answers}
        return result
