"""HTTP 路由：校验请求，调用 Runtime / Turn，返回响应。"""

from fastapi import APIRouter, HTTPException, Query, Request

from chapterflow.api.event_stream import event_response
from chapterflow.api.schemas.turns import CancelledTurn, StartedTurn, StartTurnRequest, TurnView
from chapterflow.runtime.runner import Turn

router = APIRouter()


def _ready(request: Request) -> None:
    if not getattr(request.app.state, "accepting", False):
        raise HTTPException(503, "Service is not ready or is shutting down")


def _find_turn(request: Request, turn_id: str) -> Turn:
    _ready(request)
    turn = request.app.state.turns.get(turn_id)
    if turn is None:
        raise HTTPException(
            404,
            "Turn is unknown or no longer retained; use session_key for conversation continuity",
        )
    return turn


@router.get("/health")
async def health(request: Request):
    _ready(request)
    return {"status": "ok"}


@router.post("/turns", response_model=StartedTurn, status_code=202)
async def start_turn(body: StartTurnRequest, request: Request):
    _ready(request)
    state = request.app.state
    if body.session_key.startswith("livingbook:"):
        return await state.books.start(body.session_key.removeprefix("livingbook:"), body,
                                       lambda input_metadata=None: start_and_retain_turn(state, body, body.session_key, input_metadata=input_metadata))
    async with state.control_lock:
        return start_and_retain_turn(state, body, body.session_key)


def start_and_retain_turn(state, body, session_key, *, input_metadata=None):
    try:
        options = {"input_metadata": input_metadata} if input_metadata is not None else {}
        turn = state.runtime.start(body.message, session_key, resume=body.resume, required_output=body.required_output, **options)
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    while len(state.turns) >= state.max_retained_turns:
        state.turns.popitem(last=False)
    state.turns[turn.id] = turn
    return StartedTurn(
        turn_id=turn.id,
        session_key=turn.session_key,
        status="running",
        events_url=f"/turns/{turn.id}/events",
        result_url=f"/turns/{turn.id}",
        cancel_url=f"/turns/{turn.id}/cancel",
    )


@router.get("/turns", response_model=list[TurnView])
async def list_turns(request: Request):
    _ready(request)
    return [TurnView.from_turn(turn) for turn in request.app.state.turns.values()]


@router.get("/turns/{turn_id}", response_model=TurnView)
async def get_turn(turn_id: str, request: Request):
    return TurnView.from_turn(_find_turn(request, turn_id))


@router.post("/turns/{turn_id}/cancel", response_model=CancelledTurn)
async def cancel_turn(turn_id: str, request: Request):
    turn = _find_turn(request, turn_id)
    async with request.app.state.control_lock:
        cancelled = await request.app.state.runtime.cancel(turn_id)
        await turn.wait()
    return CancelledTurn(cancelled=cancelled, turn=TurnView.from_turn(turn))


@router.get("/turns/{turn_id}/events", responses={200: {"content": {"text/event-stream": {}}}})
async def events(turn_id: str, request: Request, after: int = Query(default=-1, ge=-1)):
    turn = _find_turn(request, turn_id)
    return event_response(request, turn, after)
