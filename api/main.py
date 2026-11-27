# api/main.py
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from telegram_init_data import validate, parse

from config import settings
from services.quiz_service import QuizService

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Quiz Mini App API",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)


# ==================== Глобальный обработчик ошибок ====================

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


# ==================== Схемы ====================

class InitDataPayload(BaseModel):
    initData: str


class AnswerPayload(BaseModel):
    initData: str
    quiz_id: int
    question_id: int
    answer_id: int


# ==================== Валидация initData ====================

def get_user_uuid(init_data: str) -> str:
    """
    Валидирует initData от Telegram и возвращает user_uuid.
    В боте user_uuid = str(message.from_user.id), поэтому здесь то же самое.
    """
    try:
        validate(init_data, settings.BOT_TOKEN)
        user = parse(init_data)["user"]
        return str(user["id"])
    except Exception as e:
        logger.warning("Invalid initData: %s", e)
        raise HTTPException(status_code=401, detail="Invalid init data")


# ==================== Эндпоинты ====================

@app.get("/")
async def root():
    return {"message": "Quiz Mini App API. Откройте /api/docs для документации."}


@app.post("/api/hello")
async def hello(payload: InitDataPayload):
    """Проверочный эндпоинт: валидирует initData и возвращает приветствие."""
    user_uuid = get_user_uuid(payload.initData)
    return {"message": f"Привет, user_uuid={user_uuid}!"}


@app.get("/api/quiz/{quiz_id}/next")
async def get_next_question(quiz_id: int, init_data: str):
    """
    Следующий вопрос для пользователя.
    init_data передаётся как query-параметр.
    """
    user_uuid = get_user_uuid(init_data)

    question = await QuizService.get_next_question(
        user_uuid=user_uuid, quiz_id=quiz_id,
    )
    if question is None:
        return {"status": "finished"}

    return {
        "id": question.id,
        "number": question.number,
        "text": question.text,
        "comment": question.comment,
        "answers": [
            {"id": a.id, "text": a.text}
            for a in question.answers
        ],
    }


@app.post("/api/quiz/answer")
async def save_answer(payload: AnswerPayload):
    """
    Сохраняет ответ пользователя.
    Возвращает {"is_correct": bool, "correct_text": str | None, "comment": str | None}.
    """
    user_uuid = get_user_uuid(payload.initData)

    try:
        result = await QuizService.save_answer(
            user_uuid=user_uuid,
            quiz_id=payload.quiz_id,
            question_id=payload.question_id,
            answer_id=payload.answer_id,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/quiz/{quiz_id}/progress")
async def get_progress(quiz_id: int, init_data: str):
    """Прогресс пользователя по квизу."""
    user_uuid = get_user_uuid(init_data)

    quiz_user = await QuizService.get_user(
        user_uuid=user_uuid, quiz_id=quiz_id,
    )
    if quiz_user is None:
        return {"step": 0, "correct_count": 0, "total_count": 0, "end_quiz": False}

    return {
        "step": quiz_user.step,
        "correct_count": quiz_user.correct_count,
        "total_count": quiz_user.total_count,
        "end_quiz": quiz_user.end_quiz,
        "completed_at": quiz_user.completed_at,
    }


@app.get("/api/quiz/active")
async def get_active_quiz(init_data: str):
    """Активный квиз на сейчас (для отображения на главной)."""
    get_user_uuid(init_data)  # только валидация, результат не нужен

    quiz = await QuizService.get_active_quiz()
    if quiz is None:
        return {"status": "no_active_quiz"}

    return {
        "id": quiz.id,
        "title": quiz.title,
        "description": quiz.description,
        "start_date": quiz.start_date,
        "end_date": quiz.end_date,
    }
