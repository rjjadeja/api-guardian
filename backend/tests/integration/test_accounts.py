"""Sign up, sessions, roles and users of a workspace."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.context import AppContext
from app.core.clock import FrozenClock

from .conftest import PASSWORD, Account, Api


async def login(api: Api, email: str, password: str = PASSWORD) -> tuple[int, Account | None]:
    body = {"email": email, "password": password}
    response = await api.client.post("/api/v1/auth/login", json=body)
    return response.status_code, api.account(response.json()) if response.status_code == 200 else None


async def member(api: Api, owner: Account, role: str) -> Account:
    body = {"email": f"{role.lower()}@example.com", "display_name": role, "role": role, "password": PASSWORD}
    created = await owner.post("/users", body)
    assert created.status_code == 201, created.text
    _, account = await login(api, body["email"])
    assert account is not None
    return account


async def refresh(api: Api, token: str) -> tuple[int, str]:
    response = await api.client.post("/api/v1/auth/refresh", json={"refresh_token": token})
    return response.status_code, response.json().get("refresh_token", "")


class TestSessions:
    async def test_signup_login_and_profile(self, api: Api) -> None:
        owner = await api.signup("Person@Example.com")
        me = (await owner.get("/me")).json()
        assert (me["user"]["email"], me["user"]["role"]) == ("person@example.com", "ADMIN")
        assert "password" not in str(me)
        assert (await login(api, "PERSON@example.com"))[0] == 200

    async def test_same_address_twice(self, api: Api) -> None:
        await api.signup("a@example.com")
        body = {"email": "A@example.com", "password": PASSWORD, "display_name": "x", "tenant_name": "y"}
        assert (await api.client.post("/api/v1/auth/signup", json=body)).status_code == 409

    async def test_wrong_password_and_unknown_address_look_the_same(self, api: Api) -> None:
        await api.signup("a@example.com")
        answers = []
        for email in ("a@example.com", "b@example.com"):
            body = {"email": email, "password": "wrong password"}
            answers.append((await api.client.post("/api/v1/auth/login", json=body)).json())
        assert answers[0] == answers[1]

    async def test_eleventh_attempt_is_refused(self, api: Api) -> None:
        codes = [(await login(api, "x@example.com", "nothing"))[0] for _ in range(11)]
        assert codes == [401] * 10 + [429]

    async def test_token_is_needed_and_expires(self, api: Api, owner: Account, clock: FrozenClock) -> None:
        for headers in ({}, {"Authorization": "Bearer x"}, {"Authorization": f"Basic {owner.token}"}):
            response = await api.client.get("/api/v1/me", headers=headers)
            assert (response.status_code, response.headers["www-authenticate"]) == (401, "Bearer")
        clock.advance(timedelta(minutes=16))
        assert (await owner.get("/me")).status_code == 401
        status, token = await refresh(api, owner.refresh_token)
        assert status == 200
        assert token != owner.refresh_token

    async def test_a_stolen_refresh_token_ends_the_session(
        self, api: Api, owner: Account, clock: FrozenClock
    ) -> None:
        _, newer = await refresh(api, owner.refresh_token)
        assert (await refresh(api, owner.refresh_token))[0] == 200, "two tabs may refresh at the same time"
        clock.advance(timedelta(seconds=31))
        assert (await refresh(api, owner.refresh_token))[0] == 401
        assert (await refresh(api, newer))[0] == 401

    async def test_logout(self, api: Api, owner: Account) -> None:
        body = {"refresh_token": owner.refresh_token}
        assert (await api.client.post("/api/v1/auth/logout", json=body)).status_code == 204
        assert (await refresh(api, owner.refresh_token))[0] == 401


class TestRoles:
    @pytest.mark.parametrize(("role", "may_triage"), [("ANALYST", True), ("VIEWER", False)])
    async def test_permissions(self, api: Api, owner: Account, role: str, may_triage: bool) -> None:
        service = await api.service(owner)
        person = await member(api, owner, role)
        assert (await person.get(f"/services/{service.id}")).status_code == 200
        for method, path, body in (
            ("POST", "/services", {"name": "x"}),
            ("PATCH", f"/services/{service.id}", {"name": "x"}),
            ("DELETE", f"/services/{service.id}", None),
            ("POST", f"/services/{service.id}/keys", {"name": "x"}),
            ("PATCH", "/tenant", {"name": "x"}),
            ("GET", "/users", None),
            (
                "POST",
                "/users",
                {"email": "n@example.com", "display_name": "n", "role": "ADMIN", "password": PASSWORD},
            ),
        ):
            response = await person.request(method, path, json=body)
            assert (response.status_code, response.json()["code"]) == (403, "forbidden"), path
        changed = await person.patch(f"/services/{service.id}/detectors/TRAFFIC_SPIKE", {"manual_value": 7})
        assert changed.status_code == (200 if may_triage else 403)

    async def test_change_of_role_applies_at_once(self, api: Api, owner: Account) -> None:
        person = await member(api, owner, "VIEWER")
        assert (await person.get("/users")).status_code == 403
        assert (await owner.patch(f"/users/{person.user_id}", {"role": "ADMIN"})).status_code == 200
        assert (await person.get("/users")).json()["total"] == 2

    async def test_deactivated_person_is_signed_out(self, api: Api, owner: Account) -> None:
        person = await member(api, owner, "ANALYST")
        await owner.patch(f"/users/{person.user_id}", {"is_active": False})
        assert (await person.get("/me")).status_code == 401
        assert (await refresh(api, person.refresh_token))[0] == 401
        assert (await login(api, "analyst@example.com"))[0] == 401

    async def test_last_administrator_stays(self, api: Api, owner: Account) -> None:
        path = f"/users/{owner.user_id}"
        for response in (
            await owner.patch(path, {"role": "VIEWER"}),
            await owner.patch(path, {"is_active": False}),
            await owner.delete(path),
        ):
            assert (response.status_code, response.json()["code"]) == (409, "last-admin")
        other = await member(api, owner, "ADMIN")
        assert (await owner.delete(path)).status_code == 204
        assert (await other.get("/users")).json()["total"] == 1
        assert (await owner.get("/me")).status_code == 401


async def test_workspace_can_be_renamed(owner: Account) -> None:
    assert (await owner.patch("/tenant", {"name": " New name "})).json()["name"] == "New name"
    assert (await owner.get("/me")).json()["tenant"]["name"] == "New name"


async def test_a_burst_gets_no_extra_attempts(ctx: AppContext) -> None:
    results = await asyncio.gather(*(ctx.counter.hit("burst", 10) for _ in range(60)))
    assert sum(result.allowed for result in results) == 10
