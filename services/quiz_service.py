import logging
from datetime import datetime, date

from database.connection import connection, readonly
from database.dao.quiz_dao import (
    QuizDAO, QuizQuestionDAO, QuizAnswerDAO,
    QuizResponseDAO, QuizUserDAO,
)
from models import Quiz, QuizQuestion, QuizAnswer, QuizUser, QuizResponse
from services.EnumQuizStatus import QuizStatus
from services.services import get_timestamp

logger = logging.getLogger(__name__)


class ValidationError(ValueError):
    """Ошибка валидации JSON квиза."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


class QuizService:

    # ==================== Валидация ====================

    @staticmethod
    @readonly
    async def validate_full(
            session,
            data: dict,
            exclude_quiz_id: int | None = None,
    ) -> list[str]:
        """Полная валидация: JSON + пересечение дат."""
        errors = QuizService.validate_json(data)
        if errors:
            return errors

        try:
            start_date = datetime.strptime(data["start_date"], "%Y-%m-%d").date()
            end_date = datetime.strptime(data["end_date"], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return errors

        conflict = await QuizService.check_date_conflict(
            session=session,
            start_date=start_date,
            end_date=end_date,
            exclude_quiz_id=exclude_quiz_id,
        )
        if conflict:
            errors.append(
                f"❌ Квиз пересекается с квизом ID={conflict.id} "
                f"({conflict.start_date:%d.%m.%Y}—{conflict.end_date:%d.%m.%Y})"
            )

        return errors

    @staticmethod
    @readonly
    async def get_user(
            session, user_uuid: str, quiz_id: int,
    ) -> QuizUser | None:
        """Прогресс пользователя по квизу."""
        return await QuizUserDAO.get_by_user_and_quiz(
            session=session, user_uuid=user_uuid, quiz_id=quiz_id,
        )

    @staticmethod
    @readonly
    async def get_next_question(
            session, user_uuid: str, quiz_id: int,
    ) -> QuizQuestion | None:
        """
        Следующий вопрос для пользователя.
        - QuizUser нет → вопрос 1.
        - QuizUser.step=N → вопрос N+1.
        - Вопросов больше нет → None.
        """
        quiz_user = await QuizUserDAO.get_by_user_and_quiz(
            session=session, user_uuid=user_uuid, quiz_id=quiz_id,
        )
        current_step = quiz_user.step if quiz_user else 0

        return await QuizQuestionDAO.get_by_quiz_and_after_number(
            session=session,
            quiz_id=quiz_id,
            after_number=current_step,
        )

    @staticmethod
    def validate_json(data: dict) -> list[str]:
        """Валидирует JSON квиза. Возвращает список ошибок (пусто = ок)."""
        errors: list[str] = []

        if not isinstance(data, dict):
            return ["❌ JSON должен быть объектом"]

        # ===== Корень =====

        title = data.get("title")
        if not title or not isinstance(title, str) or not title.strip():
            errors.append("❌ Поле title обязательно")
        elif len(title) > 200:
            errors.append("❌ title длиннее 200 символов")

        description = data.get("description")
        if description is not None and not isinstance(description, str):
            errors.append("❌ description должен быть строкой")

        # Даты
        start_date_str = data.get("start_date")
        end_date_str = data.get("end_date")
        start_date = end_date = None

        if not start_date_str:
            errors.append("❌ Поле start_date обязательно")
        else:
            try:
                start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("❌ start_date: неверный формат (YYYY-MM-DD)")

        if not end_date_str:
            errors.append("❌ Поле end_date обязательно")
        else:
            try:
                end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("❌ end_date: неверный формат (YYYY-MM-DD)")

        if start_date and end_date and start_date > end_date:
            errors.append("❌ start_date не может быть позже end_date")

        # Булевы настройки
        for field in ("show_correct_after_answer", "show_result_to_user"):
            if field in data and not isinstance(data[field], bool):
                errors.append(f"❌ {field} должен быть bool")

        # ===== Вопросы =====

        questions = data.get("questions")
        if not questions or not isinstance(questions, list):
            errors.append("❌ Список questions пуст")
            return errors

        seen_question_numbers: set[int] = set()

        for idx, q in enumerate(questions, start=1):
            if not isinstance(q, dict):
                errors.append(f"❌ Вопрос #{idx}: должен быть объектом")
                continue

            q_num = q.get("number")
            if not isinstance(q_num, int):
                errors.append(f"❌ Вопрос #{idx}: number обязателен (int)")
                q_label = f"#{idx}"
            else:
                if q_num in seen_question_numbers:
                    errors.append(f"❌ Вопрос #{idx}: дубль номера вопроса {q_num}")
                seen_question_numbers.add(q_num)
                q_label = f"#{idx} (number={q_num})"

            q_text = q.get("text")
            if not q_text or not isinstance(q_text, str) or not q_text.strip():
                errors.append(f"❌ Вопрос {q_label}: text обязателен")
            elif len(q_text) > 500:
                errors.append(f"❌ Вопрос {q_label}: text длиннее 500 символов")

            q_comment = q.get("comment")
            if q_comment is not None and not isinstance(q_comment, str):
                errors.append(f"❌ Вопрос {q_label}: comment должен быть строкой")

            answers = q.get("answers")
            if not answers or not isinstance(answers, list):
                errors.append(f"❌ Вопрос {q_label}: answers должен быть списком (≥2)")
                continue

            if len(answers) < 2:
                errors.append(f"❌ Вопрос {q_label}: нужно минимум 2 ответа (найдено {len(answers)})")
                continue

            seen_answer_numbers: set[int] = set()
            correct_count = 0

            for a_idx, a in enumerate(answers, start=1):
                if not isinstance(a, dict):
                    errors.append(f"❌ Вопрос {q_label}: ответ #{a_idx} должен быть объектом")
                    continue

                a_num = a.get("number")
                if not isinstance(a_num, int):
                    errors.append(f"❌ Вопрос {q_label}: ответ #{a_idx} — number обязателен (int)")
                    a_label = f"#{a_idx}"
                else:
                    if a_num in seen_answer_numbers:
                        errors.append(f"❌ Вопрос {q_label}: дубль номера ответа {a_num}")
                    seen_answer_numbers.add(a_num)
                    a_label = f"#{a_idx} (number={a_num})"

                a_text = a.get("text")
                if not a_text or not isinstance(a_text, str) or not a_text.strip():
                    errors.append(f"❌ Вопрос {q_label}: ответ {a_label} — text обязателен")
                elif len(a_text) > 300:
                    errors.append(f"❌ Вопрос {q_label}: ответ {a_label} — text длиннее 300 символов")

                is_correct = a.get("is_correct")
                if not isinstance(is_correct, bool):
                    errors.append(f"❌ Вопрос {q_label}: ответ {a_label} — is_correct обязателен (bool)")
                elif is_correct:
                    correct_count += 1

            if correct_count == 0:
                errors.append(f"❌ Вопрос {q_label}: нужен ровно 1 правильный ответ (найдено 0)")
            elif correct_count > 1:
                errors.append(f"❌ Вопрос {q_label}: нужен ровно 1 правильный ответ (найдено {correct_count})")

        return errors

    @staticmethod
    @readonly
    async def get_drafts_starting_today(
            session,
            now: date | None = None,
    ) -> list[Quiz]:
        """
        DRAFT-квизы, у которых start_date == today.
        Для cron 0:10 (активация).
        """
        if now is None:
            now = date.today()
        return await QuizDAO.get_drafts_starting_today(session=session, now=now)

    @staticmethod
    @readonly
    async def get_active_ended_yesterday(
            session,
            now: date | None = None,
    ) -> list[Quiz]:
        """
        ACTIVE-квизы, у которых end_date < today (просрочены).
        Для cron 0:10 (закрытие).
        """
        if now is None:
            now = date.today()
        return await QuizDAO.get_active_ended_yesterday(session=session, now=now)

    @staticmethod
    @readonly
    async def get_abandoned_by_quiz(
            session,
            quiz_id: int,
    ) -> list[QuizUser]:
        """
        QuizUser с end_quiz=False для квиза (бросившие).
        Для finish_quiz (пометить бросивших).
        """
        return await QuizUserDAO.get_abandoned_by_quiz(
            session=session, quiz_id=quiz_id,
        )

    @staticmethod
    @connection
    async def finish_quiz(session, quiz_id: int) -> int:
        """
        Закрыть квиз (ACTIVE → FINISHED) + пометить бросивших.

        Возвращает:
        - int — сколько бросивших помечено.
        """
        # 1. Закрыть квиз
        await QuizDAO.set_status(
            session=session, quiz_id=quiz_id, status=QuizStatus.FINISHED,
        )
        logger.info("QuizService.finish_quiz: quiz_id=%s → FINISHED", quiz_id)

        # 2. Найти бросивших (end_quiz=False)
        abandoned = await QuizUserDAO.get_abandoned_by_quiz(
            session=session, quiz_id=quiz_id,
        )

        # 3. Пометить их: end_quiz=True, completed_at=None (бросил)
        for quiz_user in abandoned:
            quiz_user.end_quiz = True
            quiz_user.completed_at = None  # ← бросил
            # date_update обновится автоматически (onupdate=func.now())

        logger.info(
            "QuizService.finish_quiz: quiz_id=%s, помечено бросивших=%d",
            quiz_id, len(abandoned),
        )
        return len(abandoned)

    # ==================== Загрузка ====================

    @staticmethod
    @connection
    async def load_from_json(
            session, data: dict, created_by: str,
    ) -> int:
        """Загружает квиз в БД (валидация — в validate_full, до вызова)."""
        # Даты (уже провалидированы)
        start_date = datetime.strptime(data["start_date"], "%Y-%m-%d").date()
        end_date = datetime.strptime(data["end_date"], "%Y-%m-%d").date()

        # Создание квиза
        quiz = Quiz(
            uuid=get_timestamp(),
            title=data["title"].strip(),
            description=(data.get("description") or "").strip() or None,
            start_date=start_date,
            end_date=end_date,
            status=QuizStatus.DRAFT,
            show_correct_after_answer=data.get("show_correct_after_answer", True),
            show_result_to_user=data.get("show_result_to_user", True),
            created_by=created_by,
        )
        quiz = await QuizDAO.add(session=session, data=quiz)

        # Вопросы + ответы
        for q in data["questions"]:
            question = QuizQuestion(
                quiz_id=quiz.id,
                number=q["number"],
                text=q["text"].strip(),
                type="single",
                comment=(q.get("comment") or "").strip() or None,
            )
            question = await QuizQuestionDAO.add(session=session, data=question)
            answers = [
                QuizAnswer(
                    question_id=question.id,
                    number=a["number"],
                    text=a["text"].strip(),
                    is_correct=a["is_correct"],
                )
                for a in q["answers"]
            ]
            await QuizAnswerDAO.add_many(session=session, data=answers)

        logger.info("QuizService.load_from_json: quiz_id=%s, ...", quiz.id)
        return quiz.id

    # services/quiz_service.py

    @staticmethod
    @readonly
    async def check_date_conflict(
            session,
            start_date: date,
            end_date: date,
            exclude_quiz_id: int | None = None,
    ) -> Quiz | None:
        """Проверяет пересечение дат с активными/DRAFT квизами."""
        return await QuizDAO.get_conflicting(
            session=session,
            start_date=start_date,
            end_date=end_date,
            exclude_quiz_id=exclude_quiz_id,
        )

    @staticmethod
    @readonly
    async def get_recent(session, limit: int = 5) -> list[Quiz]:
        """Последние N квизов (для админки)."""
        return await QuizDAO.get_recent(session=session, limit=limit)

    @staticmethod
    @connection
    async def activate_quiz(session, quiz_id: int) -> None:
        """Активировать квиз (DRAFT → ACTIVE)."""
        await QuizDAO.set_status(
            session=session, quiz_id=quiz_id, status=QuizStatus.ACTIVE,
        )
        logger.info("QuizService.activate_quiz: quiz_id=%s → ACTIVE", quiz_id)

    @staticmethod
    @readonly
    async def get_quiz(session, quiz_id: int) -> Quiz | None:
        """Получить квиз с вопросами и ответами."""
        return await QuizDAO.get_with_questions(session=session, quiz_id=quiz_id)

        # ==================== Прохождение ====================

        @staticmethod
        @readonly
        async def get_next_question(
                session, user_uuid: str, quiz_id: int,
        ) -> QuizQuestion | None:
            """
            Следующий вопрос для пользователя.
            - QuizUser нет → вопрос 1.
            - QuizUser.step=N → вопрос N+1.
            - Вопросов больше нет → None.
            """
            quiz_user = await QuizUserDAO.get_by_user_and_quiz(
                session=session, user_uuid=user_uuid, quiz_id=quiz_id,
            )
            current_step = quiz_user.step if quiz_user else 0

            return await QuizQuestionDAO.get_by_quiz_and_after_number(
                session=session,
                quiz_id=quiz_id,
                after_number=current_step,
            )

        @staticmethod
        @readonly
        async def get_user(
                session, user_uuid: str, quiz_id: int,
        ) -> QuizUser | None:
            """Прогресс пользователя по квизу."""
            return await QuizUserDAO.get_by_user_and_quiz(
                session=session, user_uuid=user_uuid, quiz_id=quiz_id,
            )

        @staticmethod
        @connection
        async def save_answer(
                session,
                user_uuid: str,
                quiz_id: int,
                question_id: int,
                answer_id: int,
        ) -> dict:
            """
            Сохраняет ответ пользователя.
            Возвращает:
            - {"is_correct": bool, "correct_text": str | None, "comment": str | None}
            """
            # 1. Правильный ли ответ
            answer = await QuizAnswerDAO.get_by_id(session=session, id_=answer_id)
            if not answer:
                raise ValueError(f"Ответ id={answer_id} не найден")
            is_correct = answer.is_correct

            # 2. Текущий QuizUser (или создаём)
            quiz_user = await QuizUserDAO.get_by_user_and_quiz(
                session=session, user_uuid=user_uuid, quiz_id=quiz_id,
            )
            if quiz_user is None:
                quiz_user = QuizUser(
                    quiz_id=quiz_id,
                    user_uuid=user_uuid,
                    step=0,
                    correct_count=0,
                    total_count=0,
                )
                quiz_user = await QuizUserDAO.add(session=session, data=quiz_user)

            # 3. Сохраняем QuizResponse
            response = QuizResponse(
                quiz_id=quiz_id,
                user_uuid=user_uuid,
                question_id=question_id,
                answer_id=answer_id,
                is_correct=is_correct,
                step=quiz_user.step + 1,
            )
            await QuizResponseDAO.add(session=session, data=response)

            # 4. Обновляем QuizUser
            quiz_user.step += 1
            quiz_user.total_count += 1
            if is_correct:
                quiz_user.correct_count += 1
            quiz_user.last_activity_at = datetime.now()

            # 5. Если это последний вопрос — end_quiz=True
            total_questions = await QuizQuestionDAO.count_by_quiz(
                session=session, quiz_id=quiz_id,
            )
            if quiz_user.step >= total_questions:
                quiz_user.end_quiz = True
                quiz_user.completed_at = datetime.now()

            # 6. Правильный ответ (для показа, если неправильно)
            correct_answer = None
            if not is_correct:
                correct_answer = await QuizAnswerDAO.get_correct(
                    session=session, question_id=question_id,
                )

            # 7. Комментарий к вопросу
            question = await QuizQuestionDAO.get_by_id(
                session=session, id_=question_id,
            )
            comment = question.comment if question else None

            logger.info(
                "save_answer: user=%s, quiz=%s, question=%s, is_correct=%s",
                user_uuid, quiz_id, question_id, is_correct,
            )
            return {
                "is_correct": is_correct,
                "correct_text": correct_answer.text if correct_answer else None,
                "comment": comment,
            }

    @staticmethod
    @readonly
    async def get_completed_user_uuids(session, quiz_id: int) -> set[str]:
        """Кто уже завершил квиз."""
        return await QuizUserDAO.get_completed_user_uuids(
            session=session, quiz_id=quiz_id,
        )

    @staticmethod
    @readonly
    async def get_all_active(session, now=None) -> list[Quiz]:
        """Все активные квизы на сейчас."""
        if now is None:
            now = date.today()
        return await QuizDAO.get_all_active(session=session, now=now)

    # ==================== Чтение (для будущего) ====================

    @staticmethod
    @readonly
    async def get_quiz(session, quiz_id: int) -> Quiz | None:
        """Получить квиз с вопросами и ответами (selectinload)."""
        return await QuizDAO.get_with_questions(session=session, quiz_id=quiz_id)

    @staticmethod
    @readonly
    async def get_active_quiz(session, now=None) -> Quiz | None:
        """Активный квиз на сейчас."""
        if now is None:
            now = datetime.now()
        return await QuizDAO.get_active_with_questions(session=session, now=now)


#========

    @staticmethod
    @connection
    async def save_answer(
        session,
        user_uuid: str,
        quiz_id: int,
        question_id: int,
        answer_id: int,
    ) -> dict:
        """
        Сохраняет ответ пользователя.
        Возвращает {"is_correct", "correct_text", "comment"}.
        """
        # 1. Правильный ли ответ
        answer = await QuizAnswerDAO.get_by_id(session=session, id_=answer_id)
        if not answer:
            raise ValueError(f"Ответ id={answer_id} не найден")
        is_correct = answer.is_correct

        # 2. QuizUser (или создаём)
        quiz_user = await QuizUserDAO.get_by_user_and_quiz(
            session=session, user_uuid=user_uuid, quiz_id=quiz_id,
        )
        if quiz_user is None:
            quiz_user = QuizUser(
                quiz_id=quiz_id,
                user_uuid=user_uuid,
                step=0,
                correct_count=0,
                total_count=0,
            )
            quiz_user = await QuizUserDAO.add(session=session, data=quiz_user)

        # 3. QuizResponse
        response = QuizResponse(
            quiz_id=quiz_id,
            user_uuid=user_uuid,
            question_id=question_id,
            answer_id=answer_id,
            is_correct=is_correct,
            step=quiz_user.step + 1,
        )
        await QuizResponseDAO.add(session=session, data=response)

        # 4. Обновляем QuizUser
        quiz_user.step += 1
        quiz_user.total_count += 1
        if is_correct:
            quiz_user.correct_count += 1
        quiz_user.last_activity_at = datetime.now()

        # 5. Если последний вопрос — end_quiz=True
        total_questions = await QuizQuestionDAO.count_by_quiz(
            session=session, quiz_id=quiz_id,
        )
        if quiz_user.step >= total_questions:
            quiz_user.end_quiz = True
            quiz_user.completed_at = datetime.now()

        # 6. Правильный ответ (для показа)
        correct_answer = None
        if not is_correct:
            correct_answer = await QuizAnswerDAO.get_correct(
                session=session, question_id=question_id,
            )

        # 7. Комментарий
        question = await QuizQuestionDAO.get_by_id(
            session=session, id_=question_id,
        )
        comment = question.comment if question else None

        logger.info(
            "save_answer: user=%s, quiz=%s, question=%s, is_correct=%s",
            user_uuid, quiz_id, question_id, is_correct,
        )
        return {
            "is_correct": is_correct,
            "correct_text": correct_answer.text if correct_answer else None,
            "comment": comment,
        }

    @staticmethod
    @readonly
    async def get_users_data(session, quiz_id: int) -> list[dict]:
        """Все QuizUser по квизу (dict)."""
        users = await QuizUserDAO.get_by_quiz(session=session, quiz_id=quiz_id)
        return [
            {
                "user_uuid": u.user_uuid,
                "end_quiz": u.end_quiz,
                "step": u.step,
                "correct_count": u.correct_count,
                "total_count": u.total_count,
                "completed_at": u.completed_at,
                "last_activity_at": u.last_activity_at,
            }
            for u in users
        ]

    @staticmethod
    @readonly
    async def get_answers_data(session, quiz_id: int) -> list[dict]:
        """Все ответы по квизу (JOIN)."""
        return await QuizResponseDAO.get_with_question_answer_by_quiz(
            session=session, quiz_id=quiz_id,
        )

    @staticmethod
    @readonly
    async def get_abandoned_after_date(
            session,
            after_date: date,
    ) -> list[QuizUser]:
        """QuizUser, бросившие и обновлённые после after_date."""
        return await QuizUserDAO.get_abandoned_after_date(
            session=session, after_date=after_date,
        )

    @staticmethod
    @readonly
    async def count_questions(session, quiz_id: int) -> int:
        """Количество вопросов в квизе."""
        return await QuizQuestionDAO.count_by_quiz(session=session, quiz_id=quiz_id)