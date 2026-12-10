from conftest import make_image, upload_image


def test_valid_jpeg_png_webp_uploads(client, inspector):
    for fmt, content_type in (("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")):
        slot, put = upload_image(client, inspector, make_image(fmt), content_type)
        assert put.status_code == 200, put.text
        assert put.json()["status"] == "UPLOADED"
        assert slot["upload_url"].startswith("/uploads/")
        assert slot["method"] == "PUT"


def test_upload_url_rejects_unsupported_type(client, inspector):
    response = client.post("/api/inspections/upload-url", json={"content_type": "image/gif"}, headers=inspector)
    assert response.status_code == 422


def test_rejects_non_image_bytes_even_with_image_content_type(client, inspector):
    _, put = upload_image(client, inspector, b"MZ\x90\x00 definitely not an image" * 10)
    assert put.status_code == 415
    assert put.json()["error"]["code"] == "UNSUPPORTED_IMAGE"


def test_rejects_png_bytes_declared_as_jpeg(client, inspector):
    _, put = upload_image(client, inspector, make_image("PNG"), "image/jpeg")
    assert put.status_code == 415
    assert put.json()["error"]["code"] == "CONTENT_TYPE_MISMATCH"


def test_rejects_truncated_image_with_valid_signature(client, inspector):
    data = make_image("PNG")[:40]
    _, put = upload_image(client, inspector, data, "image/png")
    assert put.status_code == 415
    assert put.json()["error"]["code"] == "CORRUPT_IMAGE"


def test_rejects_oversized_upload(client, inspector):
    _, put = upload_image(client, inspector, b"\xff\xd8\xff" + b"0" * 250_000)
    assert put.status_code == 413
    assert put.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_rejects_empty_upload(client, inspector):
    _, put = upload_image(client, inspector, b"")
    assert put.status_code == 400


def test_upload_slot_single_use(client, inspector):
    slot, put = upload_image(client, inspector)
    assert put.status_code == 200
    again = client.put(f"/api{slot['upload_url']}", content=make_image(),
                       headers={**inspector, "Content-Type": "image/jpeg"})
    assert again.status_code == 409


def test_upload_slot_owned_by_requester(client, inspector, settings):
    from conftest import login
    from dusttrack_backend.core.security import hash_password
    from dusttrack_backend.models.domain import Role, User

    client.app.state.container.users.upsert(User("USR-2", "inspector2", "Other", Role.INSPECTOR, hash_password("pw2")))
    other = login(client, "inspector2", "pw2")
    slot = client.post("/api/inspections/upload-url", json={"content_type": "image/jpeg"}, headers=inspector).json()
    put = client.put(f"/api{slot['upload_url']}", content=make_image(), headers={**other, "Content-Type": "image/jpeg"})
    assert put.status_code == 404


def test_stored_file_uses_server_generated_key(client, inspector, settings):
    import os

    slot, put = upload_image(client, inspector)
    assert put.status_code == 200
    path = os.path.join(settings.upload_dir, "inspections", slot["upload_id"], "photo.jpg")
    assert os.path.isfile(path)
