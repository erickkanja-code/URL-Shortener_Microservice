"""Tests for request validation and the rules around deleted URLs."""

from datetime import datetime, timedelta, timezone

from tests.helpers import URLS_ENDPOINT, create_url, url_detail


def in_one_day() -> str:
    return (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()


def one_day_ago() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()


# ---------- Deleted URLs can no longer be changed ----------

def test_deleted_url_cannot_be_updated(client, user_headers):
    created = create_url(client, user_headers, title="Original")
    client.delete(url_detail(created["short_code"]), headers=user_headers)

    response = client.put(url_detail(created["short_code"]), json={"title": "New"}, headers=user_headers)

    assert response.status_code == 410
    assert response.json()["detail"] == "This URL has been deleted"
    body = client.get(url_detail(created["short_code"]), headers=user_headers).json()
    assert body["title"] == "Original"


def test_deleted_url_cannot_be_deleted_again(client, user_headers):
    created = create_url(client, user_headers)
    client.delete(url_detail(created["short_code"]), headers=user_headers)

    response = client.delete(url_detail(created["short_code"]), headers=user_headers)

    assert response.status_code == 410


def test_deleted_url_can_still_be_read(client, user_headers):
    created = create_url(client, user_headers)
    client.delete(url_detail(created["short_code"]), headers=user_headers)

    response = client.get(url_detail(created["short_code"]), headers=user_headers)

    assert response.status_code == 200
    assert response.json()["is_active"] is False


def test_update_cannot_undelete_a_url(client, user_headers):
    created = create_url(client, user_headers)

    response = client.put(url_detail(created["short_code"]), json={"is_active": False}, headers=user_headers)

    assert response.status_code == 422


# ---------- Expiry dates ----------

def test_create_url_rejects_an_expiry_in_the_past(client, user_headers):
    response = client.post(
        URLS_ENDPOINT,
        json={"original_url": "https://example.com", "expires_at": one_day_ago()},
        headers=user_headers,
    )

    assert response.status_code == 422


def test_update_url_rejects_an_expiry_in_the_past(client, user_headers):
    created = create_url(client, user_headers)

    response = client.put(
        url_detail(created["short_code"]), json={"expires_at": one_day_ago()}, headers=user_headers
    )

    assert response.status_code == 422


def test_create_url_accepts_an_expiry_in_the_future(client, user_headers):
    body = create_url(client, user_headers, expires_at=in_one_day())

    assert body["expires_at"] is not None


def test_expiry_without_a_timezone_is_treated_as_utc(client, user_headers):
    tomorrow_without_timezone = (datetime.now(timezone.utc) + timedelta(days=1)).replace(tzinfo=None)

    body = create_url(client, user_headers, expires_at=tomorrow_without_timezone.isoformat())

    assert body["expires_at"].startswith(tomorrow_without_timezone.isoformat()[:16])


def test_update_url_can_remove_the_expiry(client, user_headers):
    created = create_url(client, user_headers, expires_at=in_one_day())

    body = client.put(
        url_detail(created["short_code"]), json={"expires_at": None}, headers=user_headers
    ).json()

    assert body["expires_at"] is None


# ---------- Updating the address ----------

def test_update_url_rejects_a_null_original_url(client, user_headers):
    created = create_url(client, user_headers)

    response = client.put(
        url_detail(created["short_code"]), json={"original_url": None}, headers=user_headers
    )

    assert response.status_code == 422


def test_update_url_rejects_an_address_the_user_already_shortened(client, user_headers):
    create_url(client, user_headers, "https://first.com")
    second = create_url(client, user_headers, "https://second.com")

    response = client.put(
        url_detail(second["short_code"]), json={"original_url": "https://first.com"}, headers=user_headers
    )

    assert response.status_code == 409


def test_update_url_can_keep_its_own_address(client, user_headers):
    created = create_url(client, user_headers, "https://same.com")

    response = client.put(
        url_detail(created["short_code"]),
        json={"original_url": "https://same.com", "title": "Renamed"},
        headers=user_headers,
    )

    assert response.status_code == 200


def test_update_url_changes_the_address(client, user_headers):
    created = create_url(client, user_headers, "https://old.com")

    body = client.put(
        url_detail(created["short_code"]), json={"original_url": "https://new.com"}, headers=user_headers
    ).json()

    assert body["original_url"] == "https://new.com/"


# ---------- Unknown fields ----------

def test_create_url_rejects_unknown_fields(client, user_headers):
    response = client.post(
        URLS_ENDPOINT,
        json={"original_url": "https://example.com", "titel": "typo"},
        headers=user_headers,
    )

    assert response.status_code == 422


def test_update_url_rejects_unknown_fields(client, user_headers):
    created = create_url(client, user_headers)

    response = client.put(url_detail(created["short_code"]), json={"titel": "typo"}, headers=user_headers)

    assert response.status_code == 422