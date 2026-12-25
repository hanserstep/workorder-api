from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.main import create_app
from scripts.seed_demo import seed_demo


def main() -> None:
    with TemporaryDirectory(prefix="workorder-demo-") as directory:
        app = create_app(f"sqlite:///{Path(directory) / 'demo.db'}")
        with TestClient(app) as client:
            password = token_urlsafe(16)
            seed_demo(app.state.engine, password)
            reporter = login(client, "reporter", password)
            agent = login(client, "agent", password)

            assets = client.get("/assets", headers=reporter).raise_for_status().json()
            ticket = client.post(
                "/tickets",
                json={"asset_id": assets[0]["id"], "title": "演示：服务响应超时"},
                headers=reporter,
            ).raise_for_status().json()
            print(f"创建工单 #{ticket['id']}，状态 {ticket['status']}")
            path = f"/tickets/{ticket['id']}"
            for action, headers, note in [
                ("claim", agent, ""),
                ("resolve", agent, "复核监控，服务响应恢复"),
                ("close", reporter, "复核通过"),
            ]:
                body = {"action": action, "note": note}
                result = client.post(
                    f"{path}/transitions", json=body, headers=headers
                ).raise_for_status().json()
                print(f"{action}: {result['status']}")
                if action == "claim":
                    repeat = client.post(f"{path}/transitions", json=body, headers=agent)
                    if repeat.status_code != 409:
                        raise RuntimeError(f"Expected 409 for repeated claim: {repeat.text}")
                    print("重复领取返回 409")

            events = client.get(f"{path}/events", headers=reporter).raise_for_status().json()
            history = [event["action"] for event in events]
            if history != ["create", "claim", "resolve", "close"]:
                raise RuntimeError(f"Unexpected ticket history: {history}")
            print(f"审计记录：{' → '.join(history)}")


def login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/auth/token", json={"username": username, "password": password})
    token = response.raise_for_status().json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


if __name__ == "__main__":
    main()
