from getpass import getpass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.auth import passwords
from app.db import Asset, Base, User, database_url, open_database

DEMO_USERS = {
    "reporter": "reporter",
    "reporter2": "reporter",
    "agent": "agent",
    "agent2": "agent",
}
DEMO_ASSETS = ("web-01", "db-01", "worker-01")


def seed_demo(engine: Engine, password: str) -> None:
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        users = set(session.scalars(select(User.username)))
        assets = set(session.scalars(select(Asset.name)))
        session.add_all(
            User(username=username, role=role, password_hash=passwords.hash(password))
            for username, role in DEMO_USERS.items()
            if username not in users
        )
        session.add_all(Asset(name=name) for name in DEMO_ASSETS if name not in assets)
        session.commit()


def main() -> None:
    password = getpass("设置演示账号密码（8 到 128 个字符）: ")
    if not 8 <= len(password) <= 128:
        raise SystemExit("密码长度须为 8 到 128 个字符")
    engine = open_database(database_url())
    try:
        seed_demo(engine, password)
    finally:
        engine.dispose()
    print("演示账号：reporter、reporter2、agent、agent2。已有账号的密码保留。")


if __name__ == "__main__":
    main()
