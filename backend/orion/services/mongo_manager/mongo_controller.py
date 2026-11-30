import motor.motor_asyncio
from odmantic import AIOEngine
from typing import Optional

from orion.api.interactive.tenant_manager.tenant_bootstrap import tenant_boostrap
from orion.services.log_manager.log_controller import log
from orion.services.mongo_manager.mongo_enums import MONGO_CONNECTIONS
from orion.services.mongo_manager.shared_model.db_auth_models import db_user_account, user_role
from orion.services.mongo_manager.shared_model.db_system_settings import db_system_model
from orion.services.mongo_manager.shared_model.db_keys import db_keys
from orion.services.mongo_manager.shared_model.db_request_model import ShiftSlotRecord
from orion.services.mongo_manager.shared_model.db_push_token_model import PushTokenRecord, PushTicketRecord
from orion.services.mongo_manager.shared_model.db_tenant_model import db_tenant_model
from orion.services.mongo_manager.shared_views.tenant_admin_view import TenantAdminView
from orion.services.mongo_manager.shared_views.tenant_key_admin_view import TenantKeyAdminView
from orion.services.mongo_manager.shared_views.user_admin_view import UserAdminView


class mongo_controller:
    __instance: Optional["mongo_controller"] = None
    __m_connection = None

    @staticmethod
    def get_instance() -> "mongo_controller":
        if mongo_controller.__instance is None:
            mongo_controller()
        if mongo_controller.__instance is None:
            raise RuntimeError("Failed to initialize mongo_controller singleton")
        return mongo_controller.__instance

    def __init__(self):
        mongo_controller.__instance = self
        self.__m_connection = None
        self.__engine: Optional[AIOEngine] = None

    async def link_connection(self):
        try:
            mongo_client = motor.motor_asyncio.AsyncIOMotorClient(
                MONGO_CONNECTIONS.S_MONGO_DATABASE_IP,
                MONGO_CONNECTIONS.S_MONGO_DATABASE_PORT,
                username=MONGO_CONNECTIONS.S_MONGO_USERNAME,
                password=MONGO_CONNECTIONS.S_MONGO_PASSWORD, )

            self.__m_connection = mongo_client[MONGO_CONNECTIONS.S_MONGO_DATABASE_NAME]
            self.__engine = AIOEngine(client=mongo_client, database=MONGO_CONNECTIONS.S_MONGO_DATABASE_NAME)

        except Exception as ex:
            log.g().e(f"MONGO CONNECTION ERROR: {ex}")

    async def ensure_indexes(self):
        user_collection = self.__engine.get_collection(db_user_account)

        await user_collection.create_index([("username", 1)], unique=True)

        # Email is the identity used by all account types.  The application
        # checks are useful for a friendly response, but this index is what
        # prevents two concurrent requests from creating the same email.
        await user_collection.create_index(
            [("email", 1)],
            unique=True,
            name="unique_user_email",
            collation={"locale": "en", "strength": 2},
            partialFilterExpression={"email": {"$gt": ""}},
        )

        try:
            await user_collection.drop_index("unique_admin_role")
        except Exception:
            pass

        await user_collection.create_index(
            [("role", 1)],
            unique=True,
            partialFilterExpression={"role": user_role.ADMIN.value},
            name="unique_admin_role", )

        await user_collection.create_index(
            [("tenant_uuid", 1)],
            unique=True,
            partialFilterExpression={"licenses": ["maintainer"]},
            name="unique_maintainer_per_company", )

        await self.__engine.get_collection(db_system_model).create_index("key", unique=True)
        await self.__engine.get_collection(ShiftSlotRecord).create_index(
            [("client_tenant_id", 1), ("slot_status", 1), ("arrived_at", 1)],
            name="pending_arrivals_by_client",
        )

        await self.__engine.get_collection(PushTokenRecord).create_index("token", unique=True, name="unique_push_token")
        await self.__engine.get_collection(PushTokenRecord).create_index("user_id", name="push_tokens_by_user")
        await self.__engine.get_collection(PushTicketRecord).create_index("created_at", expireAfterSeconds=86400, name="push_tickets_ttl")

    async def migrate_legacy_admin_role(self):
        user_collection = self.__engine.get_collection(db_user_account)

        await user_collection.update_many(
            {"role": "super_admin"},
            {"$set": {"role": user_role.ADMIN.value}}
        )

    def get_engine(self) -> AIOEngine:
        if self.__engine is None:
            raise RuntimeError("Mongo engine is not initialized. Call link_connection() first.")
        return self.__engine

    async def initialize(self):
        await self.ensure_indexes()
        await self.migrate_legacy_admin_role()

        default_tenant = await self.__engine.find_one(db_tenant_model, db_tenant_model.is_default == True)
        if not default_tenant:
            await tenant_boostrap(self.__engine)

    def get_admin(self):
        from starlette_admin.contrib.odmantic import Admin, ModelView
        admin = Admin(self.__engine, title="Admin Panel")

        admin.add_view(UserAdminView(db_user_account, engine=self.__engine, icon="fa fa-user-circle"))
        admin.add_view(TenantAdminView(db_tenant_model, engine=self.__engine, icon="fa fa-link"))
        admin.add_view(TenantKeyAdminView(db_keys, engine=self.__engine, icon="fa fa-link"))
        admin.add_view(ModelView(db_system_model, icon="fa fa-building"))
        return admin
