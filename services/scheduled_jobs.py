import logging
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.fsm import storage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from config import settings, bot
# from core.dependencies import AppDependencies
from database.dao.pool_dao import DAOPools, PoolDAO
from keyboards.inline_keyboard import create_i_kb_from_dict, generate_inline_keyboard_for_question
from services.EnumPools import PoolCategory
from services.pool_service import PoolService
from services.quiz_broadcast_service import QuizBroadcastService
from services.quiz_service import QuizService
from services.recipients_services import RecipientsService
from services.report_service import ReportService
from services.scheduled_broadcast_service import ScheduledBroadcastService
from services.sending_service import send_message_text_to_user, broadcast_text_all_users, LAST_BROADCAST_MSG_ID
from services.services import _to_chat_id
from utils.cleanup_old_survey_messages import cleanup_old_survey_messages

logger = logging.getLogger(__name__)


async def daily_send_pool_job(uuid: list[str] | None = None, text: str = "") -> None:
    """
    Ежедневная задача 09:00 по Минску.

    test_users=None  → боевой режим, рассылка всем пользователям
    test_users=[...] → тестовый режим, только этим ID
    """
    logger.info("🔔 daily_pool_job start")

    # 1️⃣ СРАЗУ ОПРЕДЕЛЯЕМ ПОЛУЧАТЕЛЕЙ (чтобы знать, у кого чистить экран)
    recipients = uuid if uuid is not None else settings.TEST_USERS
    await cleanup_old_survey_messages(bot=bot, recipients=recipients)
    # 2️⃣ ЭТАП ЗАЧИСТКИ (ВЫПОЛНЯЕТСЯ ВСЕГДА): Удаляем вчерашние висящие опросы с экрана [💡]
    for raw_id in recipients:
        chat_id = _to_chat_id(raw_id)
        if chat_id is None:
            continue

        try:
            from core.dependencies import AppDependencies

            storage_key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id, destiny="default")
            user_state = FSMContext(storage=AppDependencies.storage, key=storage_key)

            user_fsm_data = await user_state.get_data()
            old_message_id = user_fsm_data.get(LAST_BROADCAST_MSG_ID)

            # if old_message_id:
            #     # Стираем вчерашнее сообщение, чат теперь идеально чистый [💡]
            #     await bot.delete_message(chat_id=chat_id, message_id=old_message_id)
            #
            #     # Не забываем стереть этот ID из Redis, так как сообщения больше нет в природе
            #     await user_state.update_data({LAST_BROADCAST_MSG_ID: None})
        except Exception:
            pass

    #     Получаем активный пул если существует
    active_pool_id = await PoolService.get_active_pool_id(pool_category=PoolCategory.NONE)
    if active_pool_id is None:
        await send_message_text_to_user(uuid=str(uuid), text=f"Сегодня активного опроса нет.")
        return
    else:
        data = {}
        data.update({"complete_a_survey": "Пройти опрос"})
        data.update({"exit_complete_a_survey": "Потом"})
        kbd = create_i_kb_from_dict(data=data, adjust=1)
        ok, failed, errors = await broadcast_text_all_users(bot=bot,
                                                            recipients=settings.TEST_USERS,
                                                            text=text,
                                                            reply_markup=kbd,
                                                            save_last_message=True,
                                                            )
        await send_message_text_to_user(uuid=settings.MAIN_ADMIN,
                                        text=f"Отправлен опрос\n"
                                             f"ok - {ok}\n"
                                             f"failed - {failed}\n"
                                             f"pool - {active_pool_id}\n")


async def direct_send_pool_job(recipients: list[int] | None = None, text: str = "") -> None:
    """
    Рассылка первого вопроса активного пула 'прямо в лоб'.

    - Если recipients=None — берём settings.TEST_USERS.
    - Перед рассылкой — чистим вчерашние висящие сообщения.
    - Кнопки — start_pool_click (сразу в сцену, без промежуточного 'Пройти / Потом').
    """
    logger.info("🔔 Запуск direct_send_pool_job")

    # 1. Активный пул
    active_pool_id = await PoolService.get_active_pool_id()
    if active_pool_id is None:
        logger.info("Нет активных опросов на сегодня. Джоб direct_send_pool_job завершен.")
        return

    # 2. Получатели
    # target_users = recipients if recipients is not None else settings.TEST_USERS
    target_users = await RecipientsService.get_recipients(override=recipients,
                                                          pool_id=active_pool_id)

    target_strs = [str(u) for u in target_users]
    logger.warning(
        "🔍 получателей=%d, есть ли 7740157654? %s",
        len(target_users), "7740157654" in target_strs,
    )

    if not target_users:
        logger.warning("direct_send_pool_job: нет получателей")
        return

    # 3. Чистка вчерашних сообщений для всех зарегистрированных пользователей
    all_users = await RecipientsService.get_all_telegram_ids()

    await cleanup_old_survey_messages(recipients=[str(u) for u in all_users])

    # 4. Первый вопрос
    first_q = await PoolService.get_first_question_of_pool(pool_id=active_pool_id)
    if not first_q:
        logger.warning("Пул %s активен, но в нем нет вопросов!", active_pool_id)
        return

    # 5. Клавиатура — одна на всех (не в цикле!)
    kbd = generate_inline_keyboard_for_question(
        buttons=first_q.poolanswer,
        prefix=f"start_pool_click:{active_pool_id}:{first_q.question_number}",
    )

    # 6. Рассылка — broadcast сам обходит получателей (без внешнего for!)
    ok, failed, errors = await broadcast_text_all_users(
        bot=bot,
        recipients=[str(u) for u in target_users],
        text=f"<b>📊 Доступен новый опрос!</b>\n\n{first_q.pool_question}",
        reply_markup=kbd,
        save_last_message=True,  # ← сохранит message_id для завтрашней чистки
    )
    logger.info("direct_send_pool_job: ok=%s, failed=%s", ok, failed)

    # 7. Уведомление админа со списком ошибок
    admin_text = (
        f"📤 direct_send_pool_job завершён\n"
        f"pool={active_pool_id}\n"
        f"получателей={len(target_users)}\n"
        f"ok={ok}\nfailed={failed}"
    )

    if errors:
        # первые 10 ошибок
        admin_text += "\n\n⚠️ Ошибки:\n" + "\n".join(errors[:10])
        if len(errors) > 10:
            admin_text += f"\n... и ещё {len(errors) - 10}"

    await send_message_text_to_user(
        uuid=str(settings.MAIN_ADMIN),
        text=admin_text,
    )


async def process_scheduled_broadcasts() -> None:
    """Проверяет pending-рассылки и отправляет те, что пора."""
    try:
        result = await ScheduledBroadcastService.process_pending()
        if result["sent"] or result["failed"]:
            logger.info("process_scheduled_broadcasts: %s", result)
    except Exception as e:
        logger.exception("process_scheduled_broadcasts: ошибка: %s", e)


async def mark_as_deleted_pool_job() -> None:
    """
    Ежедневная задача 0:01 по Минску.
    Помечает опрос как оконченный, если дата окончания вчера.
    После закрытия — генерирует Excel-отчёт и отправляет админу.
    """
    logger.info("🔔 mark_as_deleted_pool_job start")

    active_pool_id = await PoolService.get_active_pool_end_date_yesterday(
        pool_category=PoolCategory.NONE
    )
    if active_pool_id is None:
        await send_message_text_to_user(
            uuid=settings.MAIN_ADMIN,
            text="Пула для удаления нет",
        )
        return

    await send_message_text_to_user(
        uuid=settings.MAIN_ADMIN,
        text=f"Пул для удаления ID = {active_pool_id}",
    )

    # 1. Помечаем как неактивный
    if not await PoolService.mark_as_deleted_pool(pool_id=active_pool_id):
        await send_message_text_to_user(
            uuid=settings.MAIN_ADMIN,
            text=f"❌ Пул {active_pool_id} не удалось пометить как неактивный",
        )
        return

    await send_message_text_to_user(
        uuid=settings.MAIN_ADMIN,
        text=f"✅ Пул {active_pool_id} успешно помечен как неактивный. Генерирую отчёт...",
    )

    # 2. Генерируем и отправляем отчёт
    try:
        await ReportService.send_pool_report_to_admin(pool_id=active_pool_id)
        logger.info("mark_as_deleted_pool_job: отчёт по пулу %s отправлен", active_pool_id)
    except Exception as e:
        logger.exception("Ошибка отправки отчёта pool=%s: %s", active_pool_id, e)
        await send_message_text_to_user(
            uuid=settings.MAIN_ADMIN,
            text=f"❌ Ошибка генерации отчёта по пулу {active_pool_id}: {e}",
        )


async def update_quizzes_status_job() -> None:
    """
    Cron 0:10: актуализация статусов квизов.

    1. DRAFT с start_date == today → ACTIVE.
    2. ACTIVE с end_date < today → FINISHED + пометить бросивших.
    """
    logger.info("🔔 update_quizzes_status_job start")
    now = date.today()

    # 1. Активация DRAFT с start_date == today
    drafts = await QuizService.get_drafts_starting_today(now=now)
    for draft in drafts:
        await QuizService.activate_quiz(quiz_id=draft.id)
        logger.info("update_quizzes_status_job: активирован квиз id=%s", draft.id)

    # 2. Закрытие ACTIVE с end_date < today
    ended = await QuizService.get_active_ended_yesterday(now=now)
    for quiz in ended:
        abandoned_count = await QuizService.finish_quiz(quiz_id=quiz.id)
        logger.info(
            "update_quizzes_status_job: закрыт квиз id=%s (бросивших=%d)",
            quiz.id, abandoned_count,
        )

    logger.info(
        "update_quizzes_status_job: активировано=%d, закрыто=%d",
        len(drafts), len(ended),
    )


async def send_quizzes_job() -> None:
    """Cron 10:00: рассылка активного квиза + уведомления бросившим."""
    logger.info("🔔 send_quizzes_job start")

    # 1. Рассылка по ACTIVE
    result_send = {"ok": 0, "failed": 0, "errors": []}
    try:
        result_send = await QuizBroadcastService.send_all_active()
        logger.info("send_quizzes_job: send_all_active=%s", result_send)
    except Exception as e:
        logger.exception("send_quizzes_job: ошибка send_all_active: %s", e)

    # 2. Уведомления бросившим
    result_notify = {"ok": 0, "failed": 0, "errors": []}
    try:
        result_notify = await QuizBroadcastService.notify_abandoned()
        logger.info("send_quizzes_job: notify_abandoned=%s", result_notify)
    except Exception as e:
        logger.exception("send_quizzes_job: ошибка notify_abandoned: %s", e)

    # 3. Уведомление админу
    mode_text = "🧪 ТЕСТ" if settings.TEST_MODE else "🚀 ПРОД"
    total_ok = result_send["ok"] + result_notify["ok"]
    total_failed = result_send["failed"] + result_notify["failed"]

    admin_text = (
        f"📤 <b>send_quizzes_job завершён</b>\n"
        f"Режим: {mode_text}\n\n"
        f"✅ Рассылка: ok={result_send['ok']}, failed={result_send['failed']}\n"
        f"✅ Уведомления: ok={result_notify['ok']}, failed={result_notify['failed']}\n"
        f"Итого: ok={total_ok}, failed={total_failed}"
    )

    # Ошибки (первые 10)
    all_errors = result_send["errors"] + result_notify["errors"]
    if all_errors:
        error_lines = "\n".join(
            f"• {e.get('chat_id', e.get('raw_id', '?'))}: {e.get('reason', '?')}"
            for e in all_errors[:10]
        )
        admin_text += f"\n\n⚠️ <b>Ошибки:</b>\n{error_lines}"
        if len(all_errors) > 10:
            admin_text += f"\n... и ещё {len(all_errors) - 10}"

    try:
        await bot.send_message(
            chat_id=settings.MAIN_ADMIN,
            text=admin_text,
            parse_mode="HTML",
        )
        logger.info("send_quizzes_job: уведомление админу отправлено")
    except Exception as e:
        logger.exception("send_quizzes_job: ошибка уведомления админу: %s", e)

    logger.info("🔔 send_quizzes_job done")


def register_jobs(scheduler: AsyncIOScheduler) -> None:
    now_in_minsk = datetime.now(ZoneInfo("Europe/Minsk"))
    """Регистрация всех периодических задач. Вызывать один раз при старте."""
    scheduler.add_job(
        mark_as_deleted_pool_job,
        trigger=CronTrigger(hour=0, minute=1),  # каждый день 0:01 Europe/Minsk
        id="mark_as_deleted_pool_job",
        replace_existing=True,
        misfire_grace_time=3600,  # если бот лежал — догонит в течение часа
        coalesce=True,  # не запускать 10 раз подряд после простоя
        max_instances=1,  # не пересекать запуски
    )

    logger.info("✅ mark_as_deleted_pool_job зарегистрирован (cron 0:01 Europe/Minsk)")

    # scheduler.add_job(daily_send_pool_job,
    #                   "date",
    #                   run_date=now_in_minsk + timedelta(minutes=2),
    #                   kwargs={
    #                       "uuid": settings.TEST_USERS,
    #                       "text": f"Вам необходимо пройти опрос",
    #                   },
    #                   )

    # scheduler.add_job(daily_send_pool_job,
    #                   trigger=CronTrigger(hour=9, minute=30, timezone=ZoneInfo("Europe/Minsk")),
    #                   # каждый день 9:00 Europe/Minsk
    #                   id="daily_send_pool_job",
    #                   kwargs={
    #                       "uuid": settings.TEST_USERS,
    #                       "text": f"Вам необходимо пройти опрос",
    #                   },
    #                   replace_existing=True,
    #                   misfire_grace_time=3600,  # если бот лежал — догонит в течение часа
    #                   coalesce=True,  # не запускать 10 раз подряд после простоя
    #                   max_instances=1, )  # не пересекать запуски

    scheduler.add_job(direct_send_pool_job,
                      trigger=CronTrigger(hour=9, minute=0, timezone=ZoneInfo("Europe/Minsk")),
                      # каждый день 9:00 Europe/Minsk
                      id="direct_send_pool_job",
                      kwargs={
                          "recipients": settings.TEST_USERS,
                          "text": f"Вам необходимо пройти опрос",
                      },
                      replace_existing=True,
                      misfire_grace_time=3600,  # если бот лежал — догонит в течение часа
                      coalesce=True,  # не запускать 10 раз подряд после простоя
                      max_instances=1, )  # не пересекать запуски

    # scheduler.add_job(process_scheduled_broadcasts,
    #                   "interval", minutes=1,
    #                   id="process_scheduled_broadcasts",
    #                   replace_existing=True,
    #                   max_instances=1,
    #                   coalesce=True,
    #                   )

    # scheduler.add_job(direct_send_pool_job,
    #                   "date",
    #                   run_date=datetime.now() + timedelta(minutes=1),
    #                   kwargs={
    #                       "recipients": settings.TEST_USERS,
    #                       "text": "Проверка выполнения задания по рассписани, сообщение только админам",
    #                   },
    #                   )

    # ==================== Квизы ====================

    # 0:10 — актуализация статусов (DRAFT → ACTIVE, ACTIVE → FINISHED)
    scheduler.add_job(
        update_quizzes_status_job,
        trigger=CronTrigger(hour=0, minute=10, timezone=ZoneInfo("Europe/Minsk")),
        id="update_quizzes_status_job",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
        max_instances=1,
    )
    logger.info("✅ update_quizzes_status_job зарегистрирован (cron 0:10 Europe/Minsk)")

    # 10:00 — рассылка ACTIVE + уведомления бросившим
    scheduler.add_job(
        send_quizzes_job,
        trigger=CronTrigger(hour=10, minute=0, timezone=ZoneInfo("Europe/Minsk")),
        id="send_quizzes_job",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
        max_instances=1,
    )
    # logger.info("✅ send_quizzes_job зарегистрирован (cron 10:00 Europe/Minsk)")
    #
    # run_at = datetime.now(ZoneInfo("Europe/Minsk")) + timedelta(minutes=2)
    # scheduler.add_job(
    #     send_quizzes_job,
    #     trigger="date",
    #     run_date=run_at,
    #     id="send_quizzes_job_test",
    #     replace_existing=True,
    #     misfire_grace_time=600,
    # )
    # logger.warning(
    #     "🧪 ТЕСТ: send_quizzes_job запланирован на %s (через 2 минуты)",
    #     run_at.strftime("%H:%M:%S"),
    # )
