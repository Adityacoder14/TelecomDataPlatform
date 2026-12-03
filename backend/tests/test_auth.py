"""Login, roles and user accounts."""

from conftest import ADMIN, CUSTOMER, bearer

import auth


def test_public_endpoints_need_no_login(client):
    assert client.get("/health").status_code == 200
    assert client.get("/auth/status").json() == {"needsSetup": True}


def test_everything_else_needs_login(client):
    for path in ["/customers", "/simcards", "/bills", "/payments", "/plans", "/dashboard/summary", "/users"]:
        assert client.get(path).status_code == 401, path


def test_first_admin_setup_only_once(client):
    assert client.post("/auth/setup", json={"Username": "ad", "Password": "AdminPass123"}).status_code == 400
    assert client.post("/auth/setup", json={"Username": "admin", "Password": "short"}).status_code == 400

    first = client.post("/auth/setup", json=ADMIN)
    assert first.status_code == 200
    assert first.json()["user"]["Role"] == "Admin"
    assert client.get("/auth/status").json() == {"needsSetup": False}

    again = client.post("/auth/setup", json={"Username": "hacker", "Password": "HackerPass123"})
    assert again.status_code == 409


def test_login_and_wrong_password(client, admin_headers):
    ok = client.post("/auth/login", json={"Username": "ADMIN ", "Password": ADMIN["Password"]})
    assert ok.status_code == 200          # usernames are not case-sensitive

    wrong = client.post("/auth/login", json={"Username": "admin", "Password": "nope-nope"})
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "Wrong username or password"

    unknown = client.post("/auth/login", json={"Username": "ghost", "Password": "whatever1"})
    assert unknown.json()["detail"] == "Wrong username or password"


def test_lockout_after_too_many_wrong_passwords(client, admin_headers):
    for _ in range(auth.MAX_FAILED_LOGINS):
        client.post("/auth/login", json={"Username": "admin", "Password": "wrong-pass"})

    locked = client.post("/auth/login", json=ADMIN)
    assert locked.status_code == 429


def test_passwords_are_hashed_not_stored(client, admin_headers):
    with auth.engine.connect() as connection:
        stored = connection.execute(
            auth.select(auth.users_table.c.PasswordHash)
        ).scalar_one()

    assert ADMIN["Password"] not in stored
    assert stored.startswith("pbkdf2_sha256$")
    assert auth.verify_password(ADMIN["Password"], stored)


def test_fake_or_changed_token_is_rejected(client, admin_headers):
    token = admin_headers["Authorization"].split()[1]
    data, signature = token.split(".")

    tampered = data[:-2] + ("AA" if data[-2:] != "AA" else "BB") + "." + signature
    assert client.get("/customers", headers=bearer(tampered)).status_code == 401
    assert client.get("/customers", headers=bearer("garbage")).status_code == 401


def test_admin_creates_customer_login(client, admin_headers):
    base = {"Username": "rahul", "Password": "RahulPass123", "Role": "Customer"}

    assert client.post("/users", json=base, headers=admin_headers).status_code == 400            # no customer chosen
    assert client.post("/users", json={**base, "CustomerID": 999}, headers=admin_headers).status_code == 404

    created = client.post("/users", json={**base, "CustomerID": 3}, headers=admin_headers)
    assert created.status_code == 200

    duplicate_name = client.post("/users", json={**base, "CustomerID": 1}, headers=admin_headers)
    assert duplicate_name.status_code == 409

    second_login = client.post("/users", json={**base, "Username": "rahul2", "CustomerID": 3}, headers=admin_headers)
    assert second_login.status_code == 409

    users = client.get("/users", headers=admin_headers).json()
    assert {u["Username"] for u in users} == {"admin", "rahul"}
    assert [u for u in users if u["Username"] == "rahul"][0]["CustomerName"] == "Rahul Mehta"


def test_customer_cannot_use_admin_endpoints(client, customer_headers):
    for path in ["/customers", "/simcards", "/bills", "/payments", "/users", "/dashboard/summary"]:
        assert client.get(path, headers=customer_headers).status_code == 403, path

    assert client.get("/plans", headers=customer_headers).status_code == 200


def test_change_own_password(client, customer_headers):
    wrong = client.post("/auth/change-password",
                        json={"CurrentPassword": "bad-password", "NewPassword": "BrandNew123"},
                        headers=customer_headers)
    assert wrong.status_code == 400

    ok = client.post("/auth/change-password",
                     json={"CurrentPassword": CUSTOMER["Password"], "NewPassword": "BrandNew123"},
                     headers=customer_headers)
    assert ok.status_code == 200

    assert client.post("/auth/login", json=CUSTOMER).status_code == 401
    assert client.post("/auth/login", json={**CUSTOMER, "Password": "BrandNew123"}).status_code == 200


def test_admin_reset_and_delete_user(client, admin_headers, customer_headers):
    users = client.get("/users", headers=admin_headers).json()
    neha = [u for u in users if u["Username"] == "neha"][0]
    me = [u for u in users if u["Username"] == "admin"][0]

    reset = client.put(f"/users/{neha['UserID']}/password", json={"NewPassword": "ResetPass123"}, headers=admin_headers)
    assert reset.status_code == 200
    assert client.post("/auth/login", json={**CUSTOMER, "Password": "ResetPass123"}).status_code == 200

    assert client.delete(f"/users/{me['UserID']}", headers=admin_headers).status_code == 400   # not yourself

    assert client.delete(f"/users/{neha['UserID']}", headers=admin_headers).status_code == 200
    # The deleted user's old token stops working immediately
    assert client.get("/me/bills", headers=customer_headers).status_code == 401


def test_customer_with_login_cannot_be_deleted(client, admin_headers, customer_headers):
    response = client.delete("/customers/2", headers=admin_headers)
    assert response.status_code == 409
