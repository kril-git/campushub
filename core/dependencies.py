# dependencies.py
from datetime import timedelta, datetime
from typing import ClassVar, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from redis.asyncio import Redis
from aiogram.fsm.storage.redis import RedisStorage, DefaultKeyBuilder

from config import settings
from core.storage import AppStorage
from infrastructure.tunnelmanager import TunnelManager
# from database.helper import db_helper
import logging

from database.db_helper import DatabaseHelper, db_helper
from services.scheduled_jobs import register_jobs

# from services.sending_service import send_message_text_to_user, send_message_io_and_mio_moglie

logger = logging.getLogger(__name__)


class AppDependencies:
    """
    Контейнер зависимостей — все атрибуты класса.
    Инициализируется один раз при старте.
    """

    tunnel_manager: ClassVar[Optional[TunnelManager]] = None
    db_helper: ClassVar[DatabaseHelper] = db_helper
    redis_client: ClassVar[Optional[Redis]] = None
    storage: ClassVar[Optional[RedisStorage]] = None
    use_tunnel: ClassVar[bool] = True
    _initialized: ClassVar[bool] = False
    # Создаем планировщик, можно указать часовой пояс
    # scheduler: AsyncIOScheduler() = None
    scheduler: ClassVar[Optional[AsyncIOScheduler]] = None
    # fastapi_app: ClassVar[Optional[uvicorn.Server]] = None  # ← новое поле

    tz = ZoneInfo("Europe/Minsk")

    # core/dependencies.py — полный initialize()

    @classmethod
    async def initialize(cls):
        """Инициализация всех зависимостей (вызывается один раз)"""
        if cls._initialized:
            return

        logger.info("🔧 Инициализация зависимостей...")

        # ==================== 1. SSH-туннели (только в тесте) ====================
        if settings.USE_TUNNEL:
            cls.tunnel_manager = TunnelManager(
                ssh_host=settings.DB_HOST_VDS,
                ssh_user=settings.SSH_USERNAME,
                ssh_key_path=settings.SSH_PKEY_PATH,
                ssh_port=settings.SSH_PORT,
            )

            await cls.tunnel_manager.forward_port(
                name="postgres",
                local_port=settings.DB_PORT,
                remote_host="localhost",
                remote_port=settings.DB_PORT,
            )

            if settings.USE_REDIS:
                await cls.tunnel_manager.forward_port(
                    name="redis",
                    local_port=settings.REDIS_PORT,
                    remote_host="localhost",
                    remote_port=settings.REDIS_PORT,
                )

            cls.use_tunnel = True
        else:
            cls.tunnel_manager = None
            cls.use_tunnel = False

        # ==================== 2. Redis клиент ====================
        if settings.TEST_MODE:
            cls.redis_client = await Redis.from_url(
                url=f"redis://{settings.get_redis_url}:{str(settings.REDIS_PORT)}/1",
                decode_responses=True,
            )
        else:
            cls.redis_client = await Redis.from_url(
                url=f"redis://{settings.get_redis_url}:{str(settings.REDIS_PORT)}",
                decode_responses=True,
            )

        # ==================== 3. Storage ====================
        AppStorage.setup(cls.redis_client)
        cls.storage = AppStorage.storage

        # ==================== 4. Scheduler ====================
        cls.scheduler = AsyncIOScheduler(timezone=cls.tz)
        cls.scheduler.start()
        logger.info("Scheduler running: %s", cls.scheduler.running)
        register_jobs(cls.scheduler)

        # ==================== 5. FastAPI (uvicorn) ====================

        # ==================== 6. Флаг инициализации ====================
        cls._initialized = True
        logger.info(
            "✅ Зависимости инициализированы %s",
            "(туннель)" if cls.use_tunnel else "(локально)",
        )

    @classmethod
    async def close(cls):
        """Закрытие всех зависимостей"""
        if not cls._initialized:
            return

        logger.info("🔄 Закрытие зависимостей...")

        if cls.db_helper:
            await cls.db_helper.close()

        if cls.storage:
            await cls.storage.close()

        await AppStorage.close()  # закрывает storage + redis_client
        cls.storage = None
        cls.redis_client = None

        if cls.tunnel_manager:
            await cls.tunnel_manager.close()

        cls._initialized = False
        logger.info("✅ Все зависимости закрыты")
