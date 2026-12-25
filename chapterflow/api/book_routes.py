"""客户端书本入口；执行继续使用现有 Turn/SSE。"""

from fastapi import APIRouter, HTTPException, Query, Request

from chapterflow.api.routes import _ready, start_and_retain_turn
from chapterflow.api.schemas.books import (
    AnswerInput,
    BookTurnRequest,
    CreateBookRequest,
    UpdateGoalRequest,
)
from chapterflow.api.schemas.learning_events import LearningEventBatchRequest
from chapterflow.api.schemas.turns import StartedTurn

router = APIRouter(prefix="/books", tags=["books"])


def _books(request: Request):
    if not getattr(request.app.state, "storage_ready", False):
        raise HTTPException(503, "Storage is not ready or is shutting down")
    return request.app.state.books


@router.post("", status_code=201)
async def create(body: CreateBookRequest, request: Request):
    return await _books(request).create(body.title, body.goal)


@router.get("")
async def shelf(request: Request):
    return await _books(request).list()


@router.get("/{book_id}")
async def view(book_id: str, request: Request):
    return await _books(request).view(book_id)


@router.get("/{book_id}/files")
async def file(book_id: str, request: Request, path: str = Query(min_length=1, max_length=1024)):
    return await _books(request).read_file(book_id, path)


@router.get("/{book_id}/chapters/{chapter_id}")
async def chapter(book_id: str, chapter_id: str, request: Request, version: int | None = Query(default=None, ge=1, le=2**63 - 1)):
    return await _books(request).chapter(book_id, chapter_id, version)


@router.get("/{book_id}/messages")
async def messages(book_id: str, request: Request, limit: int = Query(default=100, ge=1, le=200),
                   before_message_id: str | None = Query(default=None, max_length=255)):
    return await _books(request).messages(book_id, limit=limit, before_message_id=before_message_id)


@router.get("/{book_id}/execution")
async def execution(book_id: str, request: Request):
    return await _books(request).execution(book_id, can_execute=request.app.state.accepting)


@router.post("/{book_id}/turns", status_code=202, response_model=StartedTurn)
async def start(book_id: str, body: BookTurnRequest, request: Request):
    service = _books(request)
    _ready(request)
    return await service.start(book_id, body, lambda input_metadata=None: start_and_retain_turn(request.app.state, body, f"livingbook:{book_id}", input_metadata=input_metadata))


@router.get("/{book_id}/learning-feedback")
async def learning_feedback(book_id: str, request: Request, chapter_id: str = Query(min_length=1, max_length=128),
                            chapter_version: int = Query(ge=1, le=2**63 - 1)):
    await _books(request).resolve(book_id)
    raise HTTPException(410, "Learning feedback has been retired")


@router.patch("/{book_id}/goal")
async def goal(book_id: str, body: UpdateGoalRequest, request: Request):
    return await _books(request).update_goal(book_id, body)


@router.post("/{book_id}/questions/{request_id}/answer")
async def answer(book_id: str, request_id: str, body: AnswerInput, request: Request):
    return await _books(request).answer(book_id, request_id, body.model_dump()["answers"])


@router.post("/{book_id}/questions/{request_id}/cancel")
async def cancel_question(book_id: str, request_id: str, request: Request):
    return await _books(request).cancel_question(book_id, request_id)


@router.post("/{book_id}/events")
async def append_events(book_id: str, body: LearningEventBatchRequest, request: Request):
    await _books(request).resolve(book_id)
    raise HTTPException(410, "Learning event recording has been retired")


@router.post("/{book_id}/authoring/cancel")
async def cancel_authoring(book_id: str, request: Request):
    service = _books(request)
    await service.resolve(book_id)
    cancelled = await service.cancel_authoring(book_id)
    return {"cancelled": cancelled}


@router.get("/{book_id}/events")
async def events(book_id: str, request: Request, after: int = Query(default=0, ge=0, le=2**63 - 1), limit: int = Query(default=100, ge=1, le=200),
                 chapter_id: str | None = Query(default=None, max_length=128)):
    service = _books(request)
    await service.resolve(book_id)
    return await service.library.list_learning_events(book_id, after=after, limit=limit, chapter_id=chapter_id)
